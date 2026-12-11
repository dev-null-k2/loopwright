"""AG-UI: a Loopwright turn as the event stream agent front ends speak.

AG-UI (docs.ag-ui.com) is an open protocol between an agent and the app a
person uses: the agent sends a stream of typed JSON events (a run started, a
piece of text, a tool call and its result, a sub-agent, a step) and any
AG-UI front end (CopilotKit and others) can draw them. Loopwright's own
events are richer, so the mapping is one way and keeps both:

  model.call       ->  REASONING_* (its stated reason), TOOL_CALL_START /
                       TOOL_CALL_ARGS / TOOL_CALL_END for each call it asks for,
                       inside a STEP_STARTED / STEP_FINISHED per round
  tool.run         ->  TOOL_CALL_RESULT (and a refusal, a failure or a
                       declined approval as a result that says so)
  the reply        ->  TEXT_MESSAGE_START / _CONTENT / _END, piece by piece
                       when it is streamed live
  subagent.*       ->  SUBAGENT_STARTED / SUBAGENT_FINISHED
  every event      ->  CUSTOM "loopwright.event" (kind, stage, title, status),
                       so a front end that knows Loopwright can draw the board
  the turn         ->  RUN_STARTED ... RUN_FINISHED, or RUN_ERROR

Two ways to get it: `loopwright export <turn> --format agui` (or GET
/api/agui/<turn>) converts a recorded turn, and POST /api/agui runs a new
turn from an AG-UI RunAgentInput and streams the events as server-sent
events while it runs. A reply the output guard changed after it was streamed
(a masked secret, a grounding note) is put right with a MESSAGES_SNAPSHOT,
since AG-UI text can only be appended to.

Outside effects need a person to approve them, and an AG-UI client has no way
to answer Loopwright's approval question, so they are declined unless the
client sends forwardedProps.loopwright.approvals = "approve".
"""

from __future__ import annotations

import datetime as dt
import json
import re
import time
from typing import Any

from loopwright.config import Options

TYPES = ("RUN_STARTED", "RUN_FINISHED", "RUN_ERROR", "STEP_STARTED", "STEP_FINISHED",
         "TEXT_MESSAGE_START", "TEXT_MESSAGE_CONTENT", "TEXT_MESSAGE_END",
         "TOOL_CALL_START", "TOOL_CALL_ARGS", "TOOL_CALL_END", "TOOL_CALL_RESULT",
         "MESSAGES_SNAPSHOT", "REASONING_START", "REASONING_MESSAGE_START", "REASONING_MESSAGE_CONTENT",
         "REASONING_MESSAGE_END", "REASONING_END", "SUBAGENT_STARTED", "SUBAGENT_FINISHED", "CUSTOM")
RESULT_CHARS = 4000


def _get(e: Any, key: str, default: Any = None) -> Any:
    return e.get(key, default) if isinstance(e, dict) else getattr(e, key, default)


class Stream:
    """Turns Loopwright events (live or from a trace) into AG-UI events, in order."""

    def __init__(self, thread_id: str, run_id: str, message: str, clock: Any = None):
        self.thread, self.run, self.message = thread_id, run_id, message
        self.clock = clock or (lambda e=None: int(time.time() * 1000))
        self.pending: list[tuple[str, str]] = []          # (tool call id, tool name) asked for and not answered yet
        self.round: str = ""                              # the open step
        self.text_id, self.streamed, self.diverged, self.texts = "", "", False, 0
        self.subagents: list[str] = []                    # workers started and not yet finished

    def _ev(self, kind: str, src: Any = None, **fields: Any) -> dict[str, Any]:
        return {"type": kind, "timestamp": self.clock(src), **fields}

    def start(self) -> list[dict[str, Any]]:
        return [self._ev("RUN_STARTED", threadId=self.thread, runId=self.run, input={
            "threadId": self.thread, "runId": self.run, "state": {}, "tools": [], "context": [], "forwardedProps": {},
            "messages": [{"id": f"{self.run}-user", "role": "user", "content": self.message}]})]

    # ------------------------------------------------------------ one Loopwright event
    def event(self, e: Any) -> list[dict[str, Any]]:
        kind, span, d = _get(e, "kind"), _get(e, "span", "main") or "main", _get(e, "data", {}) or {}
        out: list[dict[str, Any]] = []
        main = span == "main"
        if kind == "model.call" and main and d.get("purpose") in ("loop", None) and d.get("iteration"):
            out += self._close_text(e)
            out += self._close_round(e)
            self.round = f"round {d['iteration']}"
            out.append(self._ev("STEP_STARTED", e, stepName=self.round))
            if d.get("thought"):
                rid = f"{self.run}-reason-{d['iteration']}"
                out += [self._ev("REASONING_START", e, messageId=rid),
                        self._ev("REASONING_MESSAGE_START", e, messageId=rid, role="reasoning"),
                        self._ev("REASONING_MESSAGE_CONTENT", e, messageId=rid, delta=str(d["thought"])),
                        self._ev("REASONING_MESSAGE_END", e, messageId=rid), self._ev("REASONING_END", e, messageId=rid)]
            for call in d.get("tool_calls", []):
                cid = str(call.get("id") or f"{self.run}-call-{len(self.pending)}")
                self.pending.append((cid, call["name"]))
                out += [self._ev("TOOL_CALL_START", e, toolCallId=cid, toolCallName=call["name"],
                                 parentMessageId=f"{self.run}-msg-{d['iteration']}"),
                        self._ev("TOOL_CALL_ARGS", e, toolCallId=cid, delta=json.dumps(call.get("arguments", {}), ensure_ascii=False)),
                        self._ev("TOOL_CALL_END", e, toolCallId=cid)]
        elif kind == "tool.run" and main:
            out += self._result(e, d.get("tool", ""), str(d.get("output", "")))
        elif kind in ("tool.error", "toolgate.refuse") and main:
            why = d.get("error") or d.get("reason") or "refused"
            out += self._result(e, d.get("tool", ""), json.dumps({"error": str(why)}))
        elif kind == "human.decision" and main and not d.get("approved"):
            out += self._result(e, d.get("tool", ""), json.dumps({"error": f"declined by {d.get('by', 'a person')}"}))
        elif kind in ("loop.observe", "loop.stop") and main:
            out += self._close_round(e)
        elif kind == "subagent.start":
            self.subagents.append(span)
            out.append(self._ev("SUBAGENT_STARTED", e, subagentRunId=span, name=span.split(":", 1)[-1],
                                description=str(d.get("task", ""))[:500]))
        elif kind == "subagent.return":           # the orchestrator's record of what each worker sent back
            for i, worker in enumerate(d.get("results", []), 1):
                out += self._end_subagent(e, f"sub:{i}", str(worker.get("summary", "")))
        elif kind in ("browser.return", "workflow.node") and span == "main":
            for open_span in [x for x in self.subagents if not x[4:].isdigit()]:
                out += self._end_subagent(e, open_span, str(d.get("summary") or d.get("output") or ""))
        step = {"seq": _get(e, "seq"), "kind": kind, "stage": _get(e, "stage"), "title": _get(e, "title"),
                "status": _get(e, "status"), "span": span}
        out.append(self._ev("CUSTOM", e, name="loopwright.event", value=step, **({} if main else {"subagentRunId": span})))
        return out

    def _end_subagent(self, e: Any, span: str, result: str) -> list[dict[str, Any]]:
        if span not in self.subagents:
            return []
        self.subagents.remove(span)
        return [self._ev("SUBAGENT_FINISHED", e, subagentRunId=span, result=result[:RESULT_CHARS])]

    def _result(self, e: Any, tool: str, content: str) -> list[dict[str, Any]]:
        match = next((p for p in self.pending if p[1] == tool), None)
        if match is None:                 # a call made inside a script, or by the gate itself: no model call asked for it
            return []
        self.pending.remove(match)
        return [self._ev("TOOL_CALL_RESULT", e, messageId=f"{match[0]}-result", toolCallId=match[0],
                         content=content[:RESULT_CHARS], role="tool")]

    def _close_round(self, e: Any) -> list[dict[str, Any]]:
        if not self.round:
            return []
        done, self.round = self.round, ""
        return [self._ev("STEP_FINISHED", e, stepName=done)]

    # ------------------------------------------------------------ the reply, while it is written
    def delta(self, message: dict[str, Any]) -> list[dict[str, Any]]:
        if message.get("type") != "delta":
            return []
        if "replace" in message:          # the stream guard took back something already shown: put right at the end
            self.diverged = True
            return []
        text = str(message.get("text", ""))
        if not text:
            return []
        out = []
        if not self.text_id:
            self.texts += 1
            self.text_id, self.streamed = f"{self.run}-reply-{self.texts}", ""
            out.append(self._ev("TEXT_MESSAGE_START", None, messageId=self.text_id, role="assistant"))
        self.streamed += text
        out.append(self._ev("TEXT_MESSAGE_CONTENT", None, messageId=self.text_id, delta=text))
        return out

    def _close_text(self, e: Any) -> list[dict[str, Any]]:
        if not self.text_id:
            return []
        done, self.text_id = self.text_id, ""
        return [self._ev("TEXT_MESSAGE_END", e, messageId=done)]

    # ------------------------------------------------------------ the end
    def finish(self, reply: str, ok: bool, receipt: dict[str, Any] | None = None, turn_id: str = "") -> list[dict[str, Any]]:
        out = [x for span in list(self.subagents) for x in self._end_subagent(None, span, "")]
        out += self._close_round(None)
        streamed, sent = self.streamed, bool(self.texts)
        out += self._close_text(None)
        if not sent and reply:
            rid = f"{self.run}-reply"
            out += [self._ev("TEXT_MESSAGE_START", None, messageId=rid, role="assistant"),
                    self._ev("TEXT_MESSAGE_CONTENT", None, messageId=rid, delta=reply),
                    self._ev("TEXT_MESSAGE_END", None, messageId=rid)]
        elif sent and (self.diverged or streamed != reply):     # the guards changed the reply after it was streamed
            out.append(self._ev("MESSAGES_SNAPSHOT", None, messages=[
                {"id": f"{self.run}-user", "role": "user", "content": self.message},
                {"id": f"{self.run}-reply-{self.texts}", "role": "assistant", "content": reply}]))
        if not ok:
            out.append(self._ev("RUN_ERROR", None, message=reply or "the turn failed", code="turn_failed"))
            return out
        out.append(self._ev("RUN_FINISHED", None, threadId=self.thread, runId=self.run, outcome={"type": "success"},
                            result={"reply": reply, "loopwright_turn_id": turn_id,
                                    "receipt": {k: (receipt or {}).get(k) for k in ("line", "model_calls", "tokens_in",
                                                                                    "tokens_out", "cost_usd")}}))
        return out


def from_trace(trace: dict[str, Any]) -> list[dict[str, Any]]:
    """A recorded turn as the AG-UI events it would have streamed (without the reply's pieces: it comes whole)."""
    turn, end = trace.get("turn", {}), trace.get("end", {})
    try:
        t0 = int(dt.datetime.fromisoformat(str(turn.get("started", ""))).timestamp() * 1000)
    except ValueError:
        t0 = 0
    last = [0]                                   # the time of the newest event: what the closing events are stamped with
    stream = Stream(str(turn.get("session", "default")), str(turn.get("turn_id", "run")), str(turn.get("message", "")),
                    clock=lambda e=None: t0 + (int(_get(e, "t_ms", 0) or 0) if e is not None else last[0]))
    out = stream.start()
    for e in trace.get("events", []):
        last[0] = int(e.get("t_ms", 0) or 0)
        if e.get("kind") == "reply.send":
            continue
        out += stream.event(e)
    return out + stream.finish(str(end.get("reply", "")), bool(end.get("ok", True)), end.get("receipt"), str(turn.get("turn_id", "")))


def parse_input(body: dict[str, Any]) -> tuple[str, str, str, Options]:
    """An AG-UI RunAgentInput -> (the newest user message, a session, a run id, options)."""
    messages = body.get("messages") or []
    user = next((m for m in reversed(messages) if isinstance(m, dict) and m.get("role") == "user"), None)
    content = user.get("content") if user else None
    if isinstance(content, list):              # multimodal content: keep the text parts
        content = " ".join(str(p.get("text", "")) for p in content if isinstance(p, dict) and p.get("type") == "text")
    if not isinstance(content, str) or not content.strip():
        raise ValueError("RunAgentInput needs a user message with text")
    clean = lambda v, fallback: (re.sub(r"[^\w\-]", "", str(v or ""))[:64] or fallback)  # noqa: E731
    props = (body.get("forwardedProps") or {}).get("loopwright") or {}
    options = Options.from_dict({"approvals": "ask", **(props if isinstance(props, dict) else {})})
    return content.strip(), clean(body.get("threadId"), "ag-ui"), clean(body.get("runId"), f"run-{int(time.time())}"), options
