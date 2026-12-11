"""Forking a recorded turn from any round: the rebuilt state is exactly what the model read, the change is the only
change, and nothing the fork does reaches your real state."""

import json
from pathlib import Path

import pytest

import loopwright
from loopwright import fork, share
from loopwright.config import Options
from loopwright.events import read_trace
from loopwright.runs_import import import_file

BOOK = "Book a meeting with Sam tomorrow at 10 and then what's on my calendar tomorrow?"


def _seen(messages):
    return [(m["role"], m.get("name", ""), m.get("content", "")) for m in messages]


def test_every_round_is_rebuilt_exactly_as_the_model_read_it(fake_agent):
    long = "x" * 3000                                       # long enough to be trimmed once the model has read it
    agent, model = fake_agent([("search_knowledge", {"query": "harness"})], [("calculator", {"expression": "2+2"})],
                              [("calculator", {"expression": "3+3"})], "done")
    agent.registry.get("calculator").fn = lambda args, ctx: {"result": long if args["expression"] == "2+2" else 6}
    for i in range(16):                                     # more history than any one call keeps a copy of
        agent.store.add_message("default", "user" if i % 2 == 0 else "assistant", f"earlier message {i}")
    result = agent.run_turn("what is a harness", options=Options(provider="fake", fast=True))
    trace = read_trace(result.trace_path)
    assert [r["step"] for r in fork.rounds(trace)] == [1, 2, 3, 4]
    for step in (1, 2, 3, 4):
        state = fork.state_at(trace, step)
        assert _seen(state["messages"]) == _seen(model.seen[step - 1]["messages"]) and state["system"] == model.seen[step - 1]["system"]
    assert long in fork.state_at(trace, 3)["messages"][-1]["content"]          # whole, as round 3 read it
    assert "[trimmed" in fork.state_at(trace, 4)["messages"][-3]["content"]    # and trimmed by round 4, as round 4 read it


def test_a_changed_tool_result_runs_in_a_scratch_copy_and_is_kept_as_a_fork(agent, opts):
    original = agent.run_turn(BOOK, options=opts)
    result = fork.run(agent.home, original.turn_id, 2, result='{"error": "the calendar is down"}')
    assert "could not" in result.reply.lower() and "calendar is down" in result.reply
    started = next(e for e in result.events if e.kind == "fork.start")
    assert started.data["from"] == original.turn_id and started.data["changes"][0]["what"] == "the result of create_event"
    assert [e.data["iteration"] for e in result.events if e.kind == "model.call"] == [2, 3]   # rounds before 2 are not run again
    header = read_trace(result.trace_path)["turn"]
    assert header["forked_from"]["step"] == 2 and result.trace_path.startswith(str(agent.home))
    assert len(agent.store.events()) == 1 and len(agent.store.history("default")) == 2       # your real state is untouched


def test_a_changed_message_is_the_only_change(agent, opts):
    original = agent.run_turn("Book a meeting with Sam tomorrow at 10", options=opts)
    result = fork.run(agent.home, original.turn_id, 1, message="Book a meeting with Priya tomorrow at 11")
    booked = [x["args"] for x in result.tool_log if x["name"] == "create_event"][0]
    assert "Priya" in booked["title"] and booked["time"] == "11:00"
    assert [e["title"] for e in agent.store.events()] == ["Meeting with Sam"]       # the fork booked nothing real
    assert agent.store.outbox() == []


def test_a_note_and_a_setting_can_change_too(agent, opts):
    original = agent.run_turn(BOOK, options=opts)
    result = fork.run(agent.home, original.turn_id, 2, note="Stop after one more step.", overrides={"max_iterations": "2"})
    started = next(e for e in result.events if e.kind == "fork.start").data
    assert [c["what"] for c in started["changes"]] == ["an instruction added to the prompt", "settings"]
    assert "Added for this fork" in next(e for e in result.events if e.kind == "model.call").data["prompt"]["system"]
    assert any(e.kind == "loop.stop" and e.data["reason"] == "max_iterations" for e in result.events)
    with pytest.raises(fork.ForkError, match="cannot be changed"):
        fork.settings(["home=/etc"])


def test_a_fork_refuses_what_it_cannot_rebuild(agent, opts, tmp_path):
    original = agent.run_turn(BOOK, options=opts)
    trace = read_trace(original.trace_path)
    with pytest.raises(fork.ForkError, match="round 9 is not in this turn"):
        fork.state_at(trace, 9)
    with pytest.raises(fork.ForkError, match="no tool ran just before"):
        fork.apply(fork.state_at(trace, 1), result="{}")
    old = json.loads(json.dumps(trace))                     # a trace from before forks: only the newest messages, no conversation
    old["end"].pop("conversation")
    for e in old["events"]:
        if e["kind"] == "model.call":
            e["data"]["prompt"]["message_count"] += 20
    with pytest.raises(fork.ForkError, match="older version"):
        fork.state_at(old, 2)
    row = import_file(agent.home, Path(loopwright.__file__).parent / "fixtures" / "runs" / "codex-rollout.jsonl")[0]
    with pytest.raises(fork.ForkError, match="imported from another agent"):
        fork.state_at(read_trace(share.find(agent.home, row["turn_id"])), 1)


def test_a_model_calls_copy_of_the_prompt_is_not_changed_by_later_trimming(fake_agent):
    agent, _ = fake_agent([("calculator", {"expression": "2+2"})], [("calculator", {"expression": "3+3"})], "done")
    agent.registry.get("calculator").fn = lambda args, ctx: {"result": "y" * 3000}
    result = agent.run_turn("go", options=Options(provider="fake", fast=True))
    second = [e for e in result.events if e.kind == "model.call"][1]
    assert "y" * 3000 in second.data["prompt"]["messages"][-1]["content"]     # trimmed in place later, but not in this copy


def test_the_conversation_stays_out_of_shared_pages_and_the_cockpit(agent, opts, server):
    original = agent.run_turn(BOOK, options=opts)
    trace = read_trace(original.trace_path)
    assert trace["end"]["conversation"] and "conversation" not in share.slim(trace)["end"]
    app, call, chat = server
    _, done = chat(BOOK)
    assert "conversation" not in json.loads(call(f"/api/runs/{done['turn_id']}")[1])["end"]
    _, text = call("/api/fork", {"turn_id": done["turn_id"], "step": 2, "result": '{"error": "the calendar is down"}'})
    rows = [json.loads(line[6:]) for line in text.split("\n\n") if line.startswith("data: ")]
    finished = next(r for r in rows if r["type"] == "done")
    assert finished["ok"] and "calendar is down" in finished["reply"]
    assert any(r.get("kind") == "fork.start" for r in rows)
    assert json.loads(call(f"/api/runs/{finished['turn_id']}")[1])["turn"]["forked_from"]["from"] == done["turn_id"]
    status, text = call("/api/fork", {"turn_id": done["turn_id"], "step": 7})
    assert status == 400 and "round 7" in json.loads(text)["error"]
