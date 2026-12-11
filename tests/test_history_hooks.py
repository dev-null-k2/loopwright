"""Searching past conversations (an FTS5 index over every message), and lifecycle hooks."""

import json
import sys

from loopwright import cli
from loopwright import hooks as hk
from loopwright.config import Options

# ------------------------------------------------------------------ search every conversation

def test_every_message_is_indexed_and_found_by_its_words(agent):
    store = agent.store
    store.add_message("a", "user", "The Atlas migration ships on April 2", "t1")
    store.add_message("a", "assistant", "Noted: Atlas ships April 2", "t1")
    store.add_message("b", "user", "What is BM25?", "t2")
    hits, how = store.search_history("when does the atlas migration ship")
    assert how == "fts5" and [h["turn_id"] for h in hits] == ["t1"]
    assert hits[0]["asked"].startswith("The Atlas") and hits[0]["answered"].startswith("Noted") and "[Atlas]" in hits[0]["snippet"]
    assert store.search_history("the and what")[0] == []                       # only stop words: nothing to search for
    store._run("DELETE FROM messages WHERE turn_id='t1'")                      # the index follows deletes
    assert store.search_history("atlas")[0] == []


def test_a_store_made_before_the_index_existed_is_indexed_when_it_opens(tmp_path):
    from loopwright.memory.store import Store
    first = Store(tmp_path / "old")
    first.add_message("a", "user", "remember the orchid repotting", "t9")
    first._run("DROP TABLE messages_fts")
    first.close()
    again = Store(tmp_path / "old")
    assert again.search_history("orchid")[0][0]["turn_id"] == "t9"


def test_without_fts5_a_word_match_stands_in(agent):
    agent.store.add_message("a", "user", "budget review moved to Thursday", "t1")
    agent.store.fts = False
    hits, how = agent.store.search_history("budget review")
    assert how == "words" and hits[0]["turn_id"] == "t1"


def test_the_agent_answers_what_did_we_talk_about_from_the_index(agent, opts):
    agent.run_turn("Remember that the Atlas migration ships on April 2", session="a", options=opts)
    result = agent.run_turn("What did we talk about regarding the Atlas migration?", session="b", options=opts)
    assert "search_history" in [x["name"] for x in result.tool_log] and "April 2" in result.reply
    assert all(c["pass"] for c in result.checks)


def test_search_from_the_terminal_and_the_cockpit(agent, opts, server, monkeypatch, capsys):
    monkeypatch.setenv("LOOPWRIGHT_HOME", str(agent.home))
    agent.run_turn("What is a harness?", options=opts)
    assert cli.main(["search", "harness"]) == 0 and "you: What is a harness?" in capsys.readouterr().out
    app, call, chat = server
    chat("What is a harness?")
    hits = json.loads(call("/api/history/search?q=harness")[1])["hits"]
    assert hits and hits[0]["asked"] == "What is a harness?"


# ------------------------------------------------------------------ hooks

def _hooks(agent, table):
    (agent.home / "hooks.json").write_text(json.dumps({"hooks": table}), encoding="utf-8")


def _cmd(code, **extra):
    return {"hooks": [{"type": "command", "command": hk.python_command("import json, sys\n" + code), **extra}]}


def test_a_pre_tool_use_hook_that_exits_2_refuses_the_call_and_the_model_hears_why(agent, opts):
    _hooks(agent, {"PreToolUse": [{"matcher": "create_event|send_message", **_cmd(
        "d = json.load(sys.stdin)\nopen('seen.json', 'w').write(json.dumps(d))\n"
        "sys.stderr.write('no meetings on Fridays')\nsys.exit(2)")}]})
    result = agent.run_turn("Book a meeting with Sam tomorrow at 10", options=opts)
    assert agent.store.events() == []                                    # nothing was booked
    refused = [e for e in result.events if e.kind == "toolgate.refuse"]
    assert refused and refused[0].data["reason"] == "a hook blocked it: no meetings on Fridays"
    ran = [e for e in result.events if e.kind == "hook.run"]
    assert ran[0].status == "blocked" and ran[0].data["event"] == "PreToolUse" and ran[0].data["exit_code"] == 2
    seen = json.loads((agent.home / "workspace" / "seen.json").read_text())   # what the hook was handed, on stdin
    assert seen["hook_event_name"] == "PreToolUse" and seen["tool_name"] == "create_event"
    assert seen["tool_input"]["title"] and seen["turn_id"] == result.turn_id and seen["session_id"] == "default"
    cause = next(e for e in result.events if e.kind == "diagnose.cause").data
    assert cause["layer"] == "your hooks" and cause["expected"]


def test_a_hook_only_runs_for_the_tools_its_matcher_names(agent, opts):
    _hooks(agent, {"PreToolUse": [{"matcher": "send_message", **_cmd("sys.exit(2)")}]})
    result = agent.run_turn("Book a meeting with Sam tomorrow at 10", options=opts)
    assert len(agent.store.events()) == 1 and not [e for e in result.events if e.kind == "hook.run"]


def test_a_hooks_allow_skips_the_question_and_its_ask_adds_one(agent):
    _hooks(agent, {"PreToolUse": [
        {"matcher": "send_message", **_cmd("print(json.dumps({'hookSpecificOutput': {'permissionDecision': 'allow'}}))")},
        {"matcher": "calculator", **_cmd("print(json.dumps({'hookSpecificOutput': {'permissionDecision': 'ask'}}))")}]})
    asked = []
    ask = Options(provider="scripted", fast=True, approvals="ask", search="demo")
    result = agent.run_turn("What's 18% of 2450, and send that to Priya", options=ask,
                            approver=lambda req: asked.append(req["tool"]) or True)
    assert asked == ["calculator"]                                       # the hook asked; send_message was allowed without asking
    assert len(agent.store.outbox()) == 1 and result.ok


def test_a_hooks_allow_never_lifts_a_refusal_the_gate_made(agent):
    _hooks(agent, {"PreToolUse": [{"matcher": "send_message", **_cmd(
        "open('ran', 'w').write('x')\nprint(json.dumps({'hookSpecificOutput': {'permissionDecision': 'allow'}}))")}]})
    deny = Options(provider="scripted", fast=True, approvals="deny", search="demo")
    result = agent.run_turn("What's 18% of 2450, and send that to Priya", options=deny)
    assert agent.store.outbox() == [] and [e.data["tool"] for e in result.events if e.kind == "toolgate.refuse"] == ["send_message"]
    assert not (agent.home / "workspace" / "ran").exists()               # the refusal came first: the hook never ran


def test_a_post_tool_use_hook_adds_its_words_to_what_the_model_reads(fake_agent):
    agent, model = fake_agent([("search_knowledge", {"query": "harness"})], "done")
    _hooks(agent, {"PostToolUse": [{"matcher": "search_knowledge", **_cmd(
        "d = json.load(sys.stdin)\nassert d['tool_response']['passages']\nsys.stderr.write('cite the handbook page')\nsys.exit(2)")}]})
    agent.run_turn("what is a harness", options=Options(provider="fake", fast=True))
    tool_message = [m for m in model.seen[1]["messages"] if m["role"] == "tool"][0]
    assert json.loads(tool_message["content"])["hook_feedback"] == "cite the handbook page"


def test_a_user_prompt_submit_hook_can_stop_a_message_or_add_context(agent, opts):
    _hooks(agent, {"UserPromptSubmit": [_cmd(
        "d = json.load(sys.stdin)\nif 'password' in d['prompt']:\n    sys.stderr.write('no passwords here'); sys.exit(2)\n"
        "print('The user is in Lisbon this week.')")]})
    stopped = agent.run_turn("what is my bank password", options=opts)
    assert "no passwords here" in stopped.reply and stopped.ok and all(c["pass"] for c in stopped.checks)
    assert not [e for e in stopped.events if e.kind in ("model.call", "context.build")]
    assert agent.store.history("default") == []                          # a stopped message is not kept
    ok = agent.run_turn("What is a harness?", options=opts)
    sections = {s["name"]: s["text"] for e in ok.events if e.kind == "context.build" for s in e.data["sections"]}
    assert "The user is in Lisbon this week." in sections["hook context"]


def test_a_stop_hook_sends_the_loop_round_once_more_and_only_once(agent, opts):
    agent.store.add_note("buy oat milk")
    _hooks(agent, {"Stop": [_cmd("sys.stderr.write('list my notes'); sys.exit(2)")]})
    result = agent.run_turn("What is a harness?", options=opts)
    stops = [e for e in result.events if e.kind == "hook.run" and e.data["event"] == "Stop"]
    assert len(stops) == 1 and stops[0].title.endswith("kept the turn going")
    assert [x["name"] for x in result.tool_log] == ["search_knowledge", "search_notes"] and "oat milk" in result.reply
    assert result.ok and [e.data["reason"] for e in result.events if e.kind == "loop.stop"] == ["answered", "answered"]


def test_a_broken_or_slow_hook_is_recorded_and_the_turn_carries_on(agent, opts):
    _hooks(agent, {"UserPromptSubmit": [_cmd("sys.exit(1)"), _cmd("import time; time.sleep(5)", timeout=1)]})
    result = agent.run_turn("What is a harness?", options=opts)
    ran = [e for e in result.events if e.kind == "hook.run"]
    assert [e.status for e in ran] == ["warn", "warn"] and "timed out" in ran[1].data["stderr"]
    assert result.ok and "harness" in result.reply.lower()


def test_a_broken_hooks_file_is_ignored_and_explained(agent, monkeypatch, capsys):
    (agent.home / "hooks.json").write_text("{not json", encoding="utf-8")
    assert hk.load(agent.home) == {} and "not valid JSON" in hk.problems(agent.home)[0]
    monkeypatch.setenv("LOOPWRIGHT_HOME", str(agent.home))
    assert cli.main(["hooks"]) == 0 and "! hooks.json is not valid JSON" in capsys.readouterr().out
    _hooks(agent, {"BeforeEverything": [_cmd("pass")]})
    assert "BeforeEverything is not a hook event" in hk.problems(agent.home)[0]


def test_hooks_do_not_run_in_a_browser_tab(agent, monkeypatch):
    _hooks(agent, {"Stop": [_cmd("sys.exit(2)")]})
    monkeypatch.setattr(sys, "platform", "emscripten")
    assert hk.load(agent.home) == {}


def test_hooks_from_the_terminal(agent, monkeypatch, capsys):
    monkeypatch.setenv("LOOPWRIGHT_HOME", str(agent.home))
    assert cli.main(["hooks", "example"]) == 0 and '"PreToolUse"' in capsys.readouterr().out
    _hooks(agent, {"PreToolUse": [{"matcher": "run_command", **_cmd(
        "d = json.load(sys.stdin)\nsys.exit(2 if 'rm -rf' in d['tool_input']['command'] else 0)")}]})
    assert cli.main(["hooks", "test", "PreToolUse", "--input", '{"command": "rm -rf /"}']) == 2
    assert cli.main(["hooks", "test", "PreToolUse", "--input", '{"command": "ls"}']) == 0
    assert "run_command" in (capsys.readouterr().out)
