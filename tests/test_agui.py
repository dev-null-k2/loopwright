"""AG-UI: a recorded or live turn as the event stream AG-UI front ends read, checked against the protocol's shapes."""

import json

from loopwright import agui, cli
from loopwright.events import read_trace

REQUIRED = {   # from docs.ag-ui.com/concepts/events: the fields each event type must carry
    "RUN_STARTED": {"threadId", "runId"}, "RUN_FINISHED": {"threadId", "runId"}, "RUN_ERROR": {"message"},
    "STEP_STARTED": {"stepName"}, "STEP_FINISHED": {"stepName"},
    "TEXT_MESSAGE_START": {"messageId", "role"}, "TEXT_MESSAGE_CONTENT": {"messageId", "delta"}, "TEXT_MESSAGE_END": {"messageId"},
    "TOOL_CALL_START": {"toolCallId", "toolCallName"}, "TOOL_CALL_ARGS": {"toolCallId", "delta"}, "TOOL_CALL_END": {"toolCallId"},
    "TOOL_CALL_RESULT": {"messageId", "toolCallId", "content"}, "MESSAGES_SNAPSHOT": {"messages"},
    "REASONING_START": {"messageId"}, "REASONING_MESSAGE_START": {"messageId", "role"},
    "REASONING_MESSAGE_CONTENT": {"messageId", "delta"}, "REASONING_MESSAGE_END": {"messageId"}, "REASONING_END": {"messageId"},
    "SUBAGENT_STARTED": {"subagentRunId", "name"}, "SUBAGENT_FINISHED": {"subagentRunId"}, "CUSTOM": {"name", "value"},
}


def check_stream(events):
    """The rules a front end relies on: known types with their fields, a run that opens and closes once, every tool
    call opened, given arguments and closed before its result, text that is not empty, steps that pair up."""
    assert events[0]["type"] == "RUN_STARTED" and events[-1]["type"] in ("RUN_FINISHED", "RUN_ERROR")
    assert [e["type"] for e in events].count("RUN_STARTED") == 1
    calls, opened_text, steps = {}, set(), []
    for e in events:
        assert e["type"] in REQUIRED and REQUIRED[e["type"]] <= set(e) and isinstance(e["timestamp"], int), e
        if e["type"] == "TOOL_CALL_START":
            calls[e["toolCallId"]] = ["start"]
        elif e["type"] in ("TOOL_CALL_ARGS", "TOOL_CALL_END", "TOOL_CALL_RESULT"):
            calls[e["toolCallId"]].append(e["type"])
        elif e["type"] == "TEXT_MESSAGE_START":
            opened_text.add(e["messageId"])
        elif e["type"] == "TEXT_MESSAGE_CONTENT":
            assert e["messageId"] in opened_text and e["delta"]
        elif e["type"] == "TEXT_MESSAGE_END":
            opened_text.remove(e["messageId"])
        elif e["type"] == "STEP_STARTED":
            steps.append(e["stepName"])
        elif e["type"] == "STEP_FINISHED":
            assert steps.pop() == e["stepName"]
    assert not opened_text and not steps
    for seq in calls.values():
        assert seq[:3] == ["start", "TOOL_CALL_ARGS", "TOOL_CALL_END"]
    return calls


def test_a_recorded_turn_becomes_a_valid_ag_ui_stream(agent, opts):
    result = agent.run_turn("What's 18% of 2450, and save that as a note", options=opts)
    events = agui.from_trace(read_trace(result.trace_path))
    calls = check_stream(events)
    assert [c for c in calls.values() if c[-1] == "TOOL_CALL_RESULT"] and len(calls) == 2
    names = [e["toolCallName"] for e in events if e["type"] == "TOOL_CALL_START"]
    assert names == ["calculator", "save_note"]
    text = "".join(e["delta"] for e in events if e["type"] == "TEXT_MESSAGE_CONTENT")
    assert text == result.reply and events[-1]["result"]["loopwright_turn_id"] == result.turn_id
    customs = [e for e in events if e["type"] == "CUSTOM"]
    assert len(customs) == len(result.events) - 1 and customs[0]["value"]["kind"] == "gateway.receive"   # all but the reply


def test_refused_and_declined_calls_still_get_a_result(agent):
    from loopwright.config import Options
    result = agent.run_turn("What's 18% of 2450, and send that to Priya", options=Options(provider="scripted", fast=True, approvals="ask"))
    events = agui.from_trace(read_trace(result.trace_path))
    calls = check_stream(events)
    declined = [e for e in events if e["type"] == "TOOL_CALL_RESULT" and "declined" in e["content"]]
    assert declined and all(c[-1] == "TOOL_CALL_RESULT" for c in calls.values())


def test_workers_become_subagents(agent, opts):
    result = agent.run_turn("Compare RAG and memory in agents", options=opts)
    events = agui.from_trace(read_trace(result.trace_path))
    check_stream(events)
    started = [e for e in events if e["type"] == "SUBAGENT_STARTED"]
    assert len(started) == 2 and {e["subagentRunId"] for e in started} == {e["subagentRunId"] for e in events if e["type"] == "SUBAGENT_FINISHED"}


def test_a_failed_turn_ends_in_run_error(fake_agent):
    from loopwright.config import Options
    from loopwright.models.base import ModelError
    agent, _ = fake_agent(ModelError("down"), ModelError("down"), ModelError("down"), ModelError("down"))
    result = agent.run_turn("hi", options=Options(provider="fake", fast=True, retries=0, fallback=False))
    events = agui.from_trace(read_trace(result.trace_path))
    check_stream(events)
    assert events[-1]["type"] == "RUN_ERROR" and "RUN_FINISHED" not in [e["type"] for e in events]


def test_streamed_text_that_the_guard_changed_is_put_right_with_a_snapshot():
    stream = agui.Stream("t", "r", "hi")
    events = stream.start() + stream.delta({"type": "delta", "stream": 1, "text": "my key is sk-"})
    events += stream.delta({"type": "delta", "stream": 1, "replace": "my key is "})
    events += stream.finish("my key is [secret removed]", True)
    check_stream(events)
    assert events[-2]["type"] == "MESSAGES_SNAPSHOT" and events[-2]["messages"][1]["content"] == "my key is [secret removed]"


def test_the_live_endpoint_takes_a_run_agent_input_and_streams(server):
    app, call, _ = server
    body = {"threadId": "thread-1", "runId": "run-1", "state": {}, "tools": [], "context": [], "forwardedProps": {},
            "messages": [{"id": "m1", "role": "user", "content": "What's 18% of 2450?"}]}
    status, text = call("/api/agui", body)
    events = [json.loads(line[6:]) for line in text.split("\n\n") if line.startswith("data: ")]
    check_stream(events)
    assert status == 200 and events[0]["runId"] == "run-1" and events[-1]["type"] == "RUN_FINISHED"
    reply = events[-1]["result"]["reply"]
    assert "441" in reply and "".join(e["delta"] for e in events if e["type"] == "TEXT_MESSAGE_CONTENT") == reply
    assert any(e["type"] == "TOOL_CALL_RESULT" for e in events)
    turn = events[-1]["result"]["loopwright_turn_id"]
    recorded = json.loads(call(f"/api/agui/{turn}")[1])["events"]
    check_stream(recorded)
    assert json.loads(call(f"/api/runs/{turn}")[1])["events"][0]["data"]["channel"] == "ag-ui"
    status, text = call("/api/agui", {"messages": []})
    assert status == 400 and "user message" in json.loads(text)["error"]


def test_outside_effects_are_declined_unless_the_app_asks_for_a_policy(server):
    app, call, _ = server
    ask = {"messages": [{"id": "1", "role": "user", "content": "What's 18% of 2450, and send that to Priya"}]}
    call("/api/agui", ask)
    assert app.agent.store.outbox() == []
    call("/api/agui", {**ask, "forwardedProps": {"loopwright": {"approvals": "approve"}}})
    assert len(app.agent.store.outbox()) == 1


def test_export_from_the_terminal(agent, opts, monkeypatch, capsys):
    monkeypatch.setenv("LOOPWRIGHT_HOME", str(agent.home))
    agent.run_turn("What is a harness?", options=opts)
    assert cli.main(["export", "last", "--format", "agui"]) == 0
    events = [json.loads(line) for line in capsys.readouterr().out.splitlines() if line.strip()]
    check_stream(events)


def test_last_is_the_newest_run_even_when_two_ran_in_the_same_second(tmp_path):
    import os

    from loopwright.events import list_traces, trace_dir
    folder = trace_dir(tmp_path)
    for name, when in (("20261211-120000-ffffff", 1), ("20261211-120000-000000", 2), ("20261211-115959-aaaaaa", 3)):
        (folder / f"{name}.jsonl").write_text(json.dumps({"type": "turn", "turn_id": name}) + '\n{"type": "end"}\n')
        os.utime(folder / f"{name}.jsonl", ns=(when * 10**9, when * 10**9))
    assert [r["turn_id"] for r in list_traces(tmp_path)] == ["20261211-120000-000000", "20261211-120000-ffffff", "20261211-115959-aaaaaa"]
