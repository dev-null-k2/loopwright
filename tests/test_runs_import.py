"""Other agents' runs on the board: Claude Code sessions, Codex rollouts and OpenTelemetry GenAI traces."""

import json
import shutil

from loopwright import cli, otel, runs_import, share
from loopwright.config import PACKAGE_DIR
from loopwright.events import STAGES, list_traces, read_trace

SAMPLES = PACKAGE_DIR / "fixtures" / "runs"


def _sample(name):
    return runs_import.parse(name, (SAMPLES / name).read_text(encoding="utf-8"))


def _kinds(trace, span="main"):
    return [e["kind"] for e in trace["events"] if e["span"] == span]


def test_a_claude_code_session_becomes_one_run_per_prompt():
    first, second = _sample("claude-code-session.jsonl")
    assert first["turn"]["message"] == "test_total is failing. Find out why and fix it."      # the /clear meta line is not a prompt
    assert second["turn"]["message"].startswith("Go ahead") and first["turn"]["turn_id"] < second["turn"]["turn_id"]
    assert _kinds(first)[:3] == ["import.source", "gateway.receive", "model.call"] and _kinds(first)[-1] == "reply.send"
    calls = [e for e in first["events"] if e["kind"] == "model.call"]
    assert [c["data"]["tool_calls"][0]["name"] for c in calls if c["data"]["tool_calls"]] == ["Bash", "Read", "Edit"]
    assert calls[0]["data"]["thought"].startswith("Run the failing test")            # thinking and the tool call: one response
    declined = next(e for e in first["events"] if e["kind"] == "human.decision")
    assert declined["status"] == "blocked" and declined["data"]["tool"] == "Edit"       # "the user doesn't want to proceed"
    assert next(e for e in first["events"] if e["kind"] == "tool.error")["data"]["tool"] == "Bash"
    receipt = first["end"]["receipt"]
    assert receipt["model_calls"] == 4 and receipt["cached_in"] == 4 * 15800 and receipt["tool_calls"] == 3
    assert "Summing `Decimal`" in first["end"]["reply"]
    worker = [e for e in second["events"] if e["span"] == "sub:1"]                    # the Task subagent's own steps
    assert [e["kind"] for e in worker] == ["model.call", "tool.run", "loop.observe", "model.call"]
    assert worker[1]["data"]["tool"] == "Grep" and "4 passed" in json.dumps(second["events"])


def test_a_codex_rollout_keeps_reasoning_tokens_and_failed_commands():
    (run,) = _sample("codex-rollout.jsonl")
    assert run["turn"]["message"].startswith("List the TODOs") and run["turn"]["model"] == "gpt-5-codex"   # not the environment block
    calls = [e for e in run["events"] if e["kind"] == "model.call"]
    assert [c["data"]["tool_calls"][0]["name"] if c["data"]["tool_calls"] else None for c in calls] == ["shell", "apply_patch", "shell", None]
    assert calls[0]["data"]["thought"].startswith("**Searching") and calls[0]["data"]["tokens_in"] == 4210
    failed = next(e for e in run["events"] if e["kind"] == "tool.error")
    assert "DID NOT RAISE" in failed["data"]["error"]                                  # exit code 1
    assert run["end"]["receipt"]["tokens_out"] == 64 + 180 + 40 + 95 and run["end"]["reply"].startswith("Two TODOs")


def test_any_agent_that_exports_opentelemetry_genai_spans_can_be_replayed():
    (run,) = _sample("otel-agent.json")
    assert run["turn"]["message"] == "Where is my order 5531?"
    assert [e["title"] for e in run["events"] if e["kind"] == "model.call"] == \
        ["Round 1. Model asks for: lookup_order", "Round 2. Model answers"]          # the tool span after a chat span is its call
    tool = next(e for e in run["events"] if e["kind"] == "tool.run")
    assert tool["data"]["args"] == {"order_id": "5531"} and "1Z999" in tool["data"]["output"] and tool["dur_ms"] == 390
    assert run["end"]["receipt"]["tokens_in"] == 812 + 903 and "Dec 1" in run["end"]["reply"]


def test_loopwrights_own_export_comes_back_as_the_same_run(agent, opts):
    """Round trip: a turn exported as OTLP and imported again keeps its model calls, tools, tokens and reply."""
    result = agent.run_turn("What's 18% of 2450, and save that as a note", options=opts)
    (back,) = runs_import.from_otlp(otel.to_otlp(read_trace(result.trace_path)))
    assert back["end"]["reply"] == result.reply and back["turn"]["message"] == "What's 18% of 2450, and save that as a note"
    assert [e["data"]["tool"] for e in back["events"] if e["kind"] == "tool.run"] == ["calculator", "save_note"]
    assert back["end"]["receipt"]["model_calls"] == result.receipt["model_calls"]
    assert "441" in json.dumps(back["events"])                                        # the tool's result travels in the span


def test_every_imported_step_lands_on_a_real_box_and_files_play_like_any_run(agent):
    for name in ("claude-code-session.jsonl", "codex-rollout.jsonl", "otel-agent.json"):
        rows = runs_import.import_file(agent.home, SAMPLES / name)
        for row in rows:
            trace = read_trace(agent.home / "traces" / f"{row['turn_id']}.jsonl")
            assert all(e["stage"] in STAGES and e["src"] in STAGES for e in trace["events"])
            assert [e["seq"] for e in trace["events"]] == list(range(1, len(trace["events"]) + 1))
            assert "</script>" not in share.render(trace).split('id="run">')[1].split("</script>")[0]
    again = runs_import.import_file(agent.home, SAMPLES / "codex-rollout.jsonl")         # the same file twice: no duplicate
    listed = list_traces(agent.home)
    assert len(listed) == 4 and {r["imported"] for r in listed} == {"claude-code", "codex", "otel"}
    assert again[0]["turn_id"] in {r["turn_id"] for r in listed}


def test_anything_else_is_refused_with_a_reason():
    for text in ("hello", '{"just": "json"}', "not\njson\nat all"):
        try:
            runs_import.parse("x", text)
        except ValueError as exc:
            assert "Claude Code" in str(exc)
        else:
            raise AssertionError(f"accepted {text!r}")


def test_the_cli_finds_sessions_in_their_usual_places_and_imports_them(tmp_path, monkeypatch, capsys):
    fake_home = tmp_path / "me"
    (fake_home / ".claude" / "projects" / "-home-sam-invoices").mkdir(parents=True)
    shutil.copyfile(SAMPLES / "claude-code-session.jsonl", fake_home / ".claude" / "projects" / "-home-sam-invoices" / "s.jsonl")
    (fake_home / ".codex" / "sessions" / "2026" / "11" / "21").mkdir(parents=True)
    shutil.copyfile(SAMPLES / "codex-rollout.jsonl", fake_home / ".codex" / "sessions" / "2026" / "11" / "21" / "rollout-x.jsonl")
    monkeypatch.setenv("HOME", str(fake_home))
    found = runs_import.detect(fake_home)
    assert {f["source"] for f in found} == {"claude-code", "codex"}
    assert cli.main(["runs", "found"]) == 0 and "Claude Code" in capsys.readouterr().out
    assert cli.main(["runs", "import", found[0]["path"]]) == 0
    assert "imported" in capsys.readouterr().out
    assert cli.main(["runs", "import", str(tmp_path / "nope.jsonl")]) == 1


def test_the_cockpit_imports_a_file_and_keeps_its_numbers_out_of_your_agents(server):
    app, call, chat = server
    chat("What's 18% of 2450?")
    status, body = call("/api/runs/import", {"name": "s.jsonl", "text": (SAMPLES / "claude-code-session.jsonl").read_text()})
    assert status == 200 and len(json.loads(body)["runs"]) == 2
    runs = json.loads(call("/api/runs")[1])["runs"]
    assert sorted(r["imported"] for r in runs) == ["", "claude-code", "claude-code"]
    overview = json.loads(call("/api/overview")[1])
    assert overview["turns"] == 1 and "Bash" not in {t["name"] for t in overview["tools"]}
    assert call("/api/runs/import", {"detected": "/etc/passwd"})[0] == 400              # only files the scan itself found
    assert call("/api/runs/import", {"name": "x", "text": "nonsense"})[0] == 400
