"""OTHER AGENTS' RUNS, ON THIS BOARD: Claude Code, Codex and OpenTelemetry traces, replayed step by step.

    loopwright runs import ~/.claude/projects/<project>/<session>.jsonl
    loopwright runs import ~/.codex/sessions/2026/11/21/rollout-<...>.jsonl
    loopwright runs import trace.otlp.json            (any agent that exports OpenTelemetry GenAI spans)
    loopwright runs found                             (the sessions those two keep on this computer)

The agents you already use keep a record of every run. Claude Code writes one
JSON line per message under ~/.claude/projects; Codex writes "rollout" files
under ~/.codex/sessions; frameworks that follow OpenTelemetry's GenAI
conventions export an `invoke_agent` span with `chat` and `execute_tool`
spans under it. Each of those is turned into a Loopwright trace here: one
trace per prompt you typed, written beside your own runs, so the board, the
step list, sharing and the evals' graders all work on it.

What maps, and what does not:

  your prompt                  gateway.receive        (Gateway)
  one response from the model  model.call             (Model), with its tokens, its thinking or
                                                      reasoning summary, and the tools it asked for
  a tool it ran                tool.run / tool.error  (Tools), with arguments, output and time
  "the user doesn't want to    human.decision         (You): a refusal you gave in that agent
  proceed with this tool use"
  results going back           loop.observe           (Model)
  a compaction                 context.compact        (Context)
  a subagent's own steps       the same kinds, on a worker span
  the last answer              reply.send             (Reply)

Those agents do not record their harness internals (how the prompt was
assembled, which guard ran, why a tool was allowed), so no step is invented
for them: the board lights only the boxes the record supports. Each step says
what the other agent did, and where useful, what Loopwright does at that
point, which is the comparison worth making.
"""

from __future__ import annotations

import datetime as dt
import hashlib
import json
import re
from pathlib import Path
from typing import Any

from loopwright.events import trace_dir

SOURCES = {"claude-code": "Claude Code", "codex": "Codex", "otel": "OpenTelemetry"}
PREFIX = {"claude-code": "cc", "codex": "cx", "otel": "ot"}         # in the turn id, after the time: 20261120-100000-cc1a2b3c
MAX_OUTPUT = 1500
REFUSED = re.compile(r"doesn't want to proceed with this tool use|tool use was rejected|permission to use \w+ has been denied|"
                     r"user denied|was blocked by", re.I)


# ------------------------------------------------------------------ building a trace

class _Run:
    """One prompt and everything after it, collected as Loopwright events."""

    def __init__(self, source: str, session: str, message: str, started: str, model: str = ""):
        self.source, self.session, self.message, self.started, self.model = source, session, message, started, model
        self.events: list[dict[str, Any]] = []
        self.reply, self.ok = "", True
        self.tokens_in = self.tokens_out = self.cached = self.calls = self.tools = 0
        self.t0 = _ts(started)
        self.last_stage = "user"

    def ms(self, when: str) -> int:
        at = _ts(when)
        return max(0, int((at - self.t0) * 1000)) if at and self.t0 else (self.events[-1]["t_ms"] if self.events else 0)

    def emit(self, kind: str, stage: str, title: str, detail: str, when: str = "", *, src: str = "", status: str = "ok",
             data: dict[str, Any] | None = None, span: str = "main", dur_ms: int | None = None) -> None:
        self.events.append({"seq": len(self.events) + 1, "t_ms": self.ms(when), "kind": kind, "stage": stage,
                            "src": src or self.last_stage, "title": title, "detail": detail, "status": status, "concept": "",
                            "span": span, "dur_ms": dur_ms, "data": data or {}, "code": ""})
        self.last_stage = stage

    def trace(self, file: str) -> dict[str, Any]:
        name = SOURCES[self.source]
        stamp = dt.datetime.fromtimestamp(self.t0 or 0, dt.UTC).strftime("%Y%m%d-%H%M%S")
        digest = hashlib.sha1(f"{self.session}|{self.started}|{self.message}".encode()).hexdigest()[:6]
        turn_id = f"{stamp}-{PREFIX[self.source]}{digest}"
        duration = self.events[-1]["t_ms"] if self.events else 0
        line = (f"{self.model or name} · {self.calls} model call(s) · {self.tokens_in:,} in / {self.tokens_out:,} out"
                + (f" ({self.cached:,} read from cache)" if self.cached else "") + f" · {self.tools} tool call(s) · {duration:,} ms"
                + f" · imported from {name}")
        receipt = {"provider": self.source, "model": self.model, "model_calls": self.calls, "tool_calls": self.tools,
                   "tokens_in": self.tokens_in, "tokens_out": self.tokens_out, "cached_in": self.cached, "estimated": False,
                   "cost_usd": None, "duration_ms": duration, "line": line, "stop": "answered" if self.reply else "unknown",
                   "tools": [], "iterations": self.calls}
        source = f"Imported from {name}" + (f": {file}" if file else "")
        return {"turn": {"turn_id": turn_id, "session": f"{self.source}:{self.session}", "message": self.message,
                         "started": dt.datetime.fromtimestamp(self.t0 or 0).isoformat(timespec="seconds"),
                         "provider": self.source, "model": self.model, "options": {}, "imported": self.source, "source": source},
                "events": self.events, "end": {"reply": self.reply, "ok": self.ok, "receipt": receipt, "checks": []},
                "source": source}


def _ts(when: str) -> float:
    if not when:
        return 0.0
    try:
        return dt.datetime.fromisoformat(str(when).replace("Z", "+00:00")).timestamp()
    except ValueError:
        return 0.0


def _text(content: Any) -> str:
    if isinstance(content, str):
        return content
    if isinstance(content, list):
        return "\n".join(_text(c.get("text", c.get("content", ""))) if isinstance(c, dict) else str(c) for c in content)
    return "" if content is None else str(content)


def _clip(text: str, n: int = MAX_OUTPUT) -> str:
    return text if len(text) <= n else text[:n] + f"\n[{len(text) - n} more characters]"


def _start(run: _Run, when: str, door: str) -> None:
    run.emit("import.source", "trace", f"Imported from {SOURCES[run.source]}",
             f"These steps were recorded by {SOURCES[run.source]}, not by Loopwright, and converted so they play on this "
             "board. Only what its record holds is shown: the prompt, each model response with its tokens, each tool it ran "
             "and its result. Steps that agent keeps to itself (how it built the prompt, which checks it ran) have no box "
             "lit, and none is invented.", when, src="trace", data={"source": run.source, "session": run.session})
    run.emit("gateway.receive", "gateway", f"Message received in {door}",
             f"You typed this into {door}. In Loopwright the same moment is the gateway: every door ends in the same harness.",
             when, src="user", data={"message": run.message, "session": run.session, "channel": run.source, "model": run.model})


def _model_step(run: _Run, when: str, n: int, text: str, thought: str, calls: list[dict[str, Any]], usage: dict[str, int],
                span: str, dur_ms: int | None = None) -> None:
    run.calls += 1
    run.tokens_in += usage.get("in", 0)
    run.tokens_out += usage.get("out", 0)
    run.cached += usage.get("cached", 0)
    wants = ", ".join(c["name"] for c in calls)
    run.emit("model.call", "model", f"Round {n}. " + (f"Model asks for: {wants}" if wants else "Model answers"),
             ("The model read the conversation and chose its next move: "
              + (f"{len(calls)} tool call(s). It has not run anything; the agent runs them next." if calls
                 else "an answer, with no tool calls, which ends the loop."))
             + (f" {usage['cached']:,} of its input tokens were read from the prompt cache." if usage.get("cached") else ""),
             when, src="context" if n == 1 else "tools", span=span, dur_ms=dur_ms,
             data={"provider": run.source, "model": run.model, "tokens_in": usage.get("in", 0), "tokens_out": usage.get("out", 0),
                   "cached_in": usage.get("cached", 0), "iteration": n, "purpose": "loop" if span == "main" else "subagent",
                   "text": text[:2000], "thought": thought[:1500], "tool_calls": calls, "estimated": False})


def _tool_step(run: _Run, when: str, name: str, args: Any, output: str, error: bool, span: str, dur_ms: int | None,
               door: str) -> None:
    run.tools += 1
    if error and REFUSED.search(output):
        run.emit("human.decision", "human", f"Declined: {name}",
                 f"{door} asked for permission to run {name} and the answer was no. The refusal went back to the model as the "
                 "tool's result. Loopwright's tool gate does the same: a person owns any action with outside effects.",
                 when, src="tools", status="blocked", span=span,
                 data={"approved": False, "by": "human", "tool": name, "args": args, "output": _clip(output, 600)})
        return
    if error:
        run.emit("tool.error", "tools", f"{name} failed", f"{door} ran {name} and it reported an error. The error went back "
                 "to the model as the result, which is the same rule Loopwright follows: a failure is information, not a crash.",
                 when, src="model", status="error", span=span, dur_ms=dur_ms,
                 data={"tool": name, "args": args, "error": _clip(output, 600), "output": _clip(output)})
        return
    run.emit("tool.run", "tools", f"Ran {name}",
             f"{door} ran {name} and got {len(output):,} characters back. In Loopwright this call would have passed the tool "
             "gate first (does the tool exist, do the arguments fit, is there budget, is it allowed).",
             when, src="model", span=span, dur_ms=dur_ms, data={"tool": name, "args": args, "output": _clip(output)})


def _observe(run: _Run, when: str, n: int, span: str) -> None:
    run.emit("loop.observe", "model", f"{n} result(s) added to the context",
             "The tool results join the conversation, and the model reads them on its next call. That is the whole loop.",
             when, src="tools", span=span, data={"results": n})


def _finish(run: _Run, when: str, door: str) -> None:
    if run.reply:
        run.emit("reply.send", "reply", "Reply sent", f"{door}'s last answer for this prompt.", when, src="model",
                 data={"reply": run.reply})


# ------------------------------------------------------------------ Claude Code

def from_claude_code(lines: list[dict[str, Any]], file: str = "") -> list[dict[str, Any]]:
    """One session file -> one trace per prompt typed. Assistant lines that share a message id are one model response
    (Claude Code writes each content block on its own line). Lines marked isSidechain are a subagent's."""
    runs: list[_Run] = []
    run: _Run | None = None
    rounds = {"main": 0}
    pending: dict[str, tuple[str, Any, str, str]] = {}        # tool_use id -> (name, input, span, when)
    current: dict[str, Any] | None = None                     # the model response being assembled
    session = next((str(r.get("sessionId")) for r in lines if r.get("sessionId")), Path(file).stem or "session")

    def flush() -> None:
        nonlocal current
        if current and run:
            usage = current["usage"]
            _model_step(run, current["when"], rounds.setdefault(current["span"], 0) + 1, current["text"].strip(),
                        current["thought"].strip(), current["calls"],
                        {"in": int(usage.get("input_tokens") or 0) + int(usage.get("cache_creation_input_tokens") or 0)
                         + int(usage.get("cache_read_input_tokens") or 0),
                         "out": int(usage.get("output_tokens") or 0), "cached": int(usage.get("cache_read_input_tokens") or 0)},
                        current["span"])
            rounds[current["span"]] += 1
            if current["span"] == "main" and current["text"].strip():
                run.reply = current["text"].strip()
        current = None

    for row in lines:
        kind, when = row.get("type"), str(row.get("timestamp") or "")
        message = row.get("message") or {}
        span = "sub:1" if row.get("isSidechain") else "main"
        if kind == "user":
            content = message.get("content")
            results = [c for c in content if isinstance(c, dict) and c.get("type") == "tool_result"] if isinstance(content, list) else []
            if results and run:
                flush()
                for result in results:
                    name, args, where, began = pending.pop(str(result.get("tool_use_id")), ("tool", {}, span, when))
                    dur = int((_ts(when) - _ts(began)) * 1000) if _ts(when) and _ts(began) else None
                    _tool_step(run, when, name, args, _text(result.get("content")), bool(result.get("is_error")), where, dur,
                               "Claude Code")
                _observe(run, when, len(results), span)
                continue
            text = _text(content).strip()
            if row.get("isMeta") or not text or text.startswith(("<command-", "<local-command", "Caveat:")):
                continue
            if row.get("isCompactSummary") and run:
                run.emit("context.compact", "context", "Conversation compacted",
                         "Claude Code summarised the conversation so far to make room in the context window. Loopwright does "
                         "the same past a share of its context budget (context.py).", when, src="working",
                         data={"summary": _clip(text, 1200)})
                continue
            if span != "main":
                continue                                 # a subagent's task prompt: its steps follow on the worker span
            flush()
            if run:
                _finish(run, "", "Claude Code")
            run = _Run("claude-code", session, text, when)
            runs.append(run)
            rounds = {"main": 0}
            _start(run, when, "Claude Code")
        elif kind == "assistant" and run:
            mid = str(message.get("id") or row.get("uuid"))
            run.model = run.model or str(message.get("model") or "")
            if current is None or current["id"] != mid:
                flush()
                current = {"id": mid, "when": when, "span": span, "text": "", "thought": "", "calls": [], "usage": {}}
            for block in message.get("content") or []:
                if not isinstance(block, dict):
                    continue
                if block.get("type") == "text":
                    current["text"] += block.get("text", "") + "\n"
                elif block.get("type") == "thinking":
                    current["thought"] += block.get("thinking", "") + "\n"
                elif block.get("type") == "tool_use":
                    call = {"id": block.get("id", ""), "name": block.get("name", "tool"), "arguments": block.get("input") or {}}
                    current["calls"].append(call)
                    pending[call["id"]] = (call["name"], call["arguments"], span, when)
            current["usage"] = message.get("usage") or current["usage"]
    flush()
    if run:
        _finish(run, "", "Claude Code")
    return [r.trace(file) for r in runs]


# ------------------------------------------------------------------ Codex

def _codex_rows(lines: list[dict[str, Any]]) -> list[tuple[str, str, dict[str, Any]]]:
    """(kind, when, payload) for the wrapped format ({"type", "payload"}) and the older bare one."""
    rows = []
    for row in lines:
        if "payload" in row and isinstance(row["payload"], dict):
            rows.append((str(row.get("type")), str(row.get("timestamp") or ""), row["payload"]))
        elif row.get("type"):
            rows.append(("response_item", str(row.get("timestamp") or ""), row))
    return rows


def from_codex(lines: list[dict[str, Any]], file: str = "") -> list[dict[str, Any]]:
    """A rollout file -> one trace per prompt. A model response is everything the model emitted (reasoning, text,
    tool calls) up to the next tool output or token count."""
    runs: list[_Run] = []
    run: _Run | None = None
    model, session, n = "", Path(file).stem or "session", 0
    current: dict[str, Any] | None = None
    pending: dict[str, tuple[str, Any, str]] = {}

    def flush(usage: dict[str, Any] | None = None) -> None:
        nonlocal current, n
        if current and run:
            n += 1
            u = usage or {}
            _model_step(run, current["when"], n, current["text"].strip(), current["thought"].strip(), current["calls"],
                        {"in": int(u.get("input_tokens") or 0), "out": int(u.get("output_tokens") or 0),
                         "cached": int(u.get("cached_input_tokens") or 0)}, "main")
            if current["text"].strip():
                run.reply = current["text"].strip()
        current = None

    def open_response(when: str) -> dict[str, Any]:
        nonlocal current
        if current is None:
            current = {"when": when, "text": "", "thought": "", "calls": []}
        return current

    for kind, when, p in _codex_rows(lines):
        if kind == "session_meta":
            session = str(p.get("id") or session)
            continue
        if kind == "turn_context":
            model = str(p.get("model") or model)
            continue
        if kind == "event_msg":
            if p.get("type") == "token_count" and current is not None:
                flush((p.get("info") or {}).get("last_token_usage"))
            continue
        if kind == "compacted" and run:
            run.emit("context.compact", "context", "Conversation compacted",
                     "Codex replaced the conversation so far with a summary to make room in the context window.", when,
                     src="working", data={"summary": _clip(str(p.get("message", "")), 1200)})
            continue
        if kind != "response_item":
            continue
        item = p.get("type")
        if item == "message" and p.get("role") == "user":
            text = _text(p.get("content")).strip()
            if not text or text.startswith(("<environment_context>", "<user_instructions>", "# AGENTS.md")):
                continue
            flush()
            if run:
                _finish(run, "", "Codex")
            run, n = _Run("codex", session, text, when, model), 0
            runs.append(run)
            _start(run, when, "Codex")
        elif not run:
            continue
        elif item == "reasoning":
            summary = " ".join(s.get("text", "") for s in p.get("summary") or [] if isinstance(s, dict))
            open_response(when)["thought"] += summary + "\n"
        elif item == "message" and p.get("role") == "assistant":
            open_response(when)["text"] += _text(p.get("content")) + "\n"
        elif item in ("function_call", "custom_tool_call", "local_shell_call", "web_search_call"):
            raw = p.get("arguments") if item == "function_call" else p.get("input") if item == "custom_tool_call" else p.get("action")
            try:
                args = json.loads(raw) if isinstance(raw, str) and raw.strip().startswith("{") else raw
            except json.JSONDecodeError:
                args = raw
            name = p.get("name") or {"local_shell_call": "shell", "web_search_call": "web_search"}.get(item, "tool")
            call_id = str(p.get("call_id") or p.get("id") or len(pending))
            open_response(when)["calls"].append({"id": call_id, "name": name,
                                                 "arguments": args if isinstance(args, dict) else {"input": args}})
            pending[call_id] = (name, args, when)
            if item == "web_search_call":          # runs on OpenAI's side: no output item follows
                flush()
                _tool_step(run, when, name, args, json.dumps(p.get("action") or {}), False, "main", None, "Codex")
                pending.pop(call_id, None)
        elif item in ("function_call_output", "custom_tool_call_output"):
            flush()
            name, args, began = pending.pop(str(p.get("call_id")), ("tool", {}, when))
            raw = p.get("output")
            output, failed = (raw if isinstance(raw, str) else json.dumps(raw)), False
            try:
                parsed = json.loads(output) if output.strip().startswith("{") else None
            except json.JSONDecodeError:
                parsed = None
            if isinstance(parsed, dict):
                code = (parsed.get("metadata") or {}).get("exit_code")
                failed = code not in (None, 0)
                output = str(parsed.get("output", output))
            dur = int((_ts(when) - _ts(began)) * 1000) if _ts(when) and _ts(began) else None
            _tool_step(run, when, name, args, output, failed, "main", dur, "Codex")
            _observe(run, when, 1, "main")
    flush()
    if run:
        _finish(run, "", "Codex")
    for r in runs:
        r.model = r.model or model
    return [r.trace(file) for r in runs]


# ------------------------------------------------------------------ OpenTelemetry (GenAI semantic conventions)

def _attrs(span: dict[str, Any]) -> dict[str, Any]:
    out = {}
    for a in span.get("attributes") or []:
        v = a.get("value") or {}
        out[a.get("key")] = next((v[k] for k in ("stringValue", "intValue", "doubleValue", "boolValue") if k in v), None)
    return out


def from_otlp(data: dict[str, Any], file: str = "") -> list[dict[str, Any]]:
    """OTLP/JSON -> one trace per trace id. `invoke_agent` is the turn, `chat` a model call, `execute_tool` a tool."""
    spans = [s for rs in data.get("resourceSpans") or [] for ss in rs.get("scopeSpans") or [] for s in ss.get("spans") or []]
    by_trace: dict[str, list[dict[str, Any]]] = {}
    for s in spans:
        by_trace.setdefault(s.get("traceId", ""), []).append(s)
    out = []
    for trace_id, group in by_trace.items():
        group.sort(key=lambda s: int(s.get("startTimeUnixNano") or 0))
        root = next((s for s in group if _attrs(s).get("gen_ai.operation.name") == "invoke_agent"), group[0])
        ra = _attrs(root)
        t0 = int(root.get("startTimeUnixNano") or 0) / 1e9
        iso = lambda nanos: dt.datetime.fromtimestamp(int(nanos or 0) / 1e9, dt.UTC).isoformat()  # noqa: E731
        message = str(ra.get("input.value") or ra.get("gen_ai.prompt") or ra.get("gen_ai.agent.name") or root.get("name", "an agent run"))
        run = _Run("otel", str(ra.get("gen_ai.conversation.id") or trace_id[:12]), message,
                   dt.datetime.fromtimestamp(t0, dt.UTC).isoformat(), str(ra.get("gen_ai.request.model") or ""))
        door = str(ra.get("gen_ai.agent.name") or "the agent")
        _start(run, iso(root.get("startTimeUnixNano")), door)
        n, waiting = 0, 0
        for s in group:
            a, when = _attrs(s), iso(s.get("startTimeUnixNano"))
            op = a.get("gen_ai.operation.name") or ("chat" if str(s.get("name", "")).startswith("chat") else
                                                    "execute_tool" if str(s.get("name", "")).startswith("execute_tool") else "")
            dur = int((int(s.get("endTimeUnixNano") or 0) - int(s.get("startTimeUnixNano") or 0)) / 1e6) or None
            failed = (s.get("status") or {}).get("code") == 2
            if op == "chat":
                if waiting:
                    _observe(run, when, waiting, "main")
                    waiting = 0
                n += 1
                run.model = run.model or str(a.get("gen_ai.response.model") or a.get("gen_ai.request.model") or "")
                _model_step(run, iso(s.get("endTimeUnixNano")), n, str(a.get("gen_ai.completion") or ""), "", [],
                            {"in": int(a.get("gen_ai.usage.input_tokens") or 0), "out": int(a.get("gen_ai.usage.output_tokens") or 0)},
                            "main", dur)
            elif op == "execute_tool":
                name = str(a.get("gen_ai.tool.name") or str(s.get("name", "")).replace("execute_tool ", "") or "tool")
                raw = a.get("gen_ai.tool.call.arguments") or "{}"
                try:
                    args = json.loads(raw) if isinstance(raw, str) else raw
                except json.JSONDecodeError:
                    args = {"input": raw}
                asked = next((e for e in reversed(run.events) if e["kind"] == "model.call"), None)
                if asked is not None:                  # the spans do not list the calls a model asked for: the tools after it did
                    asked["data"]["tool_calls"].append({"id": s.get("spanId", ""), "name": name, "arguments": args})
                    asked["title"] = f"Round {asked['data']['iteration']}. Model asks for: " + ", ".join(c["name"] for c in asked["data"]["tool_calls"])
                _tool_step(run, iso(s.get("endTimeUnixNano")), name, args, str(a.get("gen_ai.tool.call.result") or ""), failed,
                           "main", dur, door)
                waiting += 1
        run.reply = str(ra.get("output.value") or ra.get("gen_ai.completion") or "")
        run.ok = (root.get("status") or {}).get("code") != 2
        _finish(run, iso(root.get("endTimeUnixNano")), door)
        out.append(run.trace(file))
    return out


# ------------------------------------------------------------------ files

def parse(name: str, text: str) -> list[dict[str, Any]]:
    """Recognise the format from the content and convert. Raises ValueError for anything else."""
    text = text.strip()
    if text.startswith("{") and '"resourceSpans"' in text[:2000]:
        return from_otlp(json.loads(text), name)
    lines = []
    for raw in text.splitlines():
        raw = raw.strip()
        if raw:
            try:
                lines.append(json.loads(raw))
            except json.JSONDecodeError:
                continue
    if any("sessionId" in r or (r.get("type") in ("user", "assistant") and "message" in r) for r in lines):
        return from_claude_code(lines, name)
    if any(r.get("type") in ("session_meta", "response_item", "turn_context") or "payload" in r for r in lines):
        return from_codex(lines, name)
    raise ValueError("not a Claude Code session, a Codex rollout or OpenTelemetry (OTLP/JSON) trace")


def save(home: Path, traces: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Write each trace beside your own runs. Importing the same file twice overwrites, never duplicates."""
    rows = []
    for trace in traces:
        turn = trace["turn"]
        path = trace_dir(home) / f"{turn['turn_id']}.jsonl"
        with path.open("w", encoding="utf-8") as fh:
            fh.write(json.dumps({"type": "turn", **turn}, ensure_ascii=False) + "\n")
            for event in trace["events"]:
                fh.write(json.dumps({"type": "event", **event}, ensure_ascii=False) + "\n")
            fh.write(json.dumps({"type": "end", **trace["end"]}, ensure_ascii=False) + "\n")
        rows.append({"turn_id": turn["turn_id"], "message": turn["message"], "source": turn["source"],
                     "steps": len(trace["events"]), "model": turn["model"]})
    return rows


def detect(home: Path | None = None, limit: int = 12) -> list[dict[str, Any]]:
    """The newest session files Claude Code and Codex keep on this computer, in their usual places only."""
    base = Path(home) if home else Path.home()
    found = []
    for source, pattern in (("claude-code", ".claude/projects/*/*.jsonl"), ("codex", ".codex/sessions/*/*/*/rollout-*.jsonl")):
        for path in base.glob(pattern):
            try:
                found.append({"source": source, "label": SOURCES[source], "path": str(path), "size": path.stat().st_size,
                              "modified": path.stat().st_mtime, "project": path.parent.name if source == "claude-code" else ""})
            except OSError:
                continue
    found.sort(key=lambda f: -f["modified"])
    return found[:limit]


def import_file(home: Path, path: Path) -> list[dict[str, Any]]:
    text = Path(path).expanduser().read_text(encoding="utf-8", errors="replace")
    return save(home, parse(Path(path).name, text))
