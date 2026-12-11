"""FORK: re-run a recorded turn from any round of its loop, with one thing changed.

    loopwright fork <turn> --at 2 --result '{"error": "the calendar is down"}'
    loopwright fork <turn> --at 1 --message "Book it for Friday instead"
    loopwright fork <turn> --at 3 --note "Answer in one sentence" --set provider=anthropic

Debugging an agent is mostly asking "what if": what if the tool had failed,
what if a stronger model took over here, what if the user had put it another
way. Running the whole turn again changes everything at once (the retrieval,
the earlier rounds, the model's earlier choices). A fork keeps everything
before the chosen round exactly as it was recorded, and changes only what you
name.

How. A trace keeps the conversation as it stood at the end of the turn
(`end.conversation`), and every model call records how many messages it was
sent and a copy of the newest ones. The messages before round N are the first
`message_count` of the final conversation, with those copies laid over them,
so a long tool result the loop trimmed later is back as the model read it.
The loop then resumes from round N, the way `loopwright resume` continues a
turn that crashed, with your change applied; `fork.start` records the change.

Where. In a scratch copy of your state (memory, settings, skills, hooks,
workspace), so a fork books nothing on your real calendar, sends nothing from
your outbox and remembers nothing. It is a copy of your state now, not as it
was when the turn ran: a tool the fork runs again sees today's calendar. Tools
you added (plugins and MCP servers) are left out: they reach other systems,
and a fork must not. Only the fork's trace is kept, among your runs, marked as
a fork of the original.
"""

from __future__ import annotations

import datetime as dt
import json
import shutil
import sqlite3
import tempfile
from collections.abc import Callable
from pathlib import Path
from typing import Any

from loopwright.config import Options
from loopwright.events import Live, Sink, new_id, read_trace, trace_dir

COPY_FILES = ("settings.json", "IDENTITY.md", "hooks.json")
COPY_DIRS = ("skills", "workflows")
WORKSPACE_LIMIT = 50_000_000            # bytes: a larger workspace is left out of the copy, and the fork is told so
SETTABLE = ("provider", "model", "pattern", "max_iterations", "max_tool_calls", "token_budget", "guardrails",
            "approvals", "tool_search", "code_mode", "memory", "defence", "chaos_tool_failures", "chaos_fabricate")


class ForkError(ValueError):
    pass


def rounds(trace: dict[str, Any]) -> list[dict[str, Any]]:
    """The rounds of the turn's loop that a fork can start from."""
    out = []
    for e in trace.get("events", []):
        d = e.get("data") or {}
        if e.get("kind") == "model.call" and e.get("span", "main") == "main" and d.get("purpose") in ("loop", None) \
                and d.get("iteration") and d.get("prompt"):
            out.append({"step": d["iteration"], "seq": e["seq"], "title": e.get("title", ""),
                        "tool_calls": [c["name"] for c in d.get("tool_calls", [])],
                        "message_count": d["prompt"].get("message_count", 0),
                        "result_before": _last_tool(d["prompt"].get("messages", []))})
    return out


def _last_tool(messages: list[dict[str, Any]]) -> str:
    """The tool result the model read last before this call, if the call came after one."""
    for m in reversed(messages):
        if m.get("role") == "tool":
            return str(m.get("name", ""))
        if m.get("role") == "user":
            return ""
    return ""


def state_at(trace: dict[str, Any], step: int) -> dict[str, Any]:
    """What the model was sent at round `step`: the prompt and every message, as a checkpoint the loop can resume from."""
    turn = trace.get("turn", {})
    if turn.get("imported"):
        raise ForkError("this run was imported from another agent: Loopwright did not run it, so it cannot run it again")
    found = rounds(trace)
    if not found:
        raise ForkError("this turn has no rounds of the loop to fork from (a workflow, or a turn that stopped before the model)")
    call = next((r for r in found if r["step"] == step), None)
    if call is None:
        raise ForkError(f"round {step} is not in this turn: it has round(s) {', '.join(str(r['step']) for r in found)}")
    event = next(e for e in trace["events"] if e["seq"] == call["seq"])
    prompt = event["data"]["prompt"]
    count, tail = int(prompt.get("message_count", 0)), list(prompt.get("messages", []))
    if count <= len(tail):
        messages = tail[-count:] if count else []
    else:
        whole = (trace.get("end") or {}).get("conversation")
        if not whole or len(whole) < count:
            raise ForkError("this trace keeps only the newest messages of each call (it was recorded by an older version), "
                            "so round " + str(step) + " cannot be rebuilt exactly")
        messages = [dict(m) for m in whole[:count - len(tail)]] + tail
    return {"message": turn.get("message", ""), "session": turn.get("session", "default"), "options": turn.get("options", {}),
            "system": prompt.get("system", ""), "messages": [dict(m) for m in messages]}


def apply(state: dict[str, Any], *, message: str | None = None, result: str | None = None,
          note: str | None = None) -> list[dict[str, Any]]:
    """Change one thing (or a few) in the state, and say exactly what changed."""
    changes: list[dict[str, Any]] = []
    messages = state["messages"]
    if message is not None:
        users = [i for i, m in enumerate(messages) if m.get("role") == "user" and not str(m.get("content", "")).startswith(("[critic]", "[hook]"))]
        if not users:
            raise ForkError("there is no message of yours in this round's prompt to change")
        i = users[-1]
        changes.append({"what": "your message", "before": messages[i]["content"], "after": message})
        messages[i] = {**messages[i], "content": message}
        state["message"] = message
    if result is not None:
        i = next((j for j in range(len(messages) - 1, -1, -1) if messages[j].get("role") == "tool"), None)
        last_user = max((j for j, m in enumerate(messages) if m.get("role") == "user"), default=-1)
        if i is None or i < last_user:
            raise ForkError("no tool ran just before this round: pick a later round to change a tool's result")
        changes.append({"what": f"the result of {messages[i].get('name', 'the tool')}", "before": messages[i]["content"], "after": result})
        messages[i] = {**messages[i], "content": result, "is_error": _looks_like_error(result)}
    if note:
        changes.append({"what": "an instruction added to the prompt", "before": "", "after": note})
        state["system"] += f"\n\n## Added for this fork\n{note}"
    return changes


def _looks_like_error(text: str) -> bool:
    try:
        data = json.loads(text)
    except (json.JSONDecodeError, TypeError):
        return False
    return isinstance(data, dict) and "error" in data


def scratch_home(home: Path) -> tuple[Path, list[str]]:
    """A throwaway copy of the state a turn reads, without anything that reaches other systems."""
    home, notes = Path(home), []
    scratch = Path(tempfile.mkdtemp(prefix="loopwright-fork-"))
    db = home / "state.db"
    if db.is_file():
        src, dst = sqlite3.connect(db), sqlite3.connect(scratch / "state.db")
        try:
            src.backup(dst)                     # a consistent copy even while the real store is open
        finally:
            src.close()
            dst.close()
    for name in COPY_FILES:
        if (home / name).is_file():
            shutil.copy2(home / name, scratch / name)
    for name in COPY_DIRS:
        if (home / name).is_dir():
            shutil.copytree(home / name, scratch / name)
    (scratch / "SCRATCH").write_text("a fork's scratch copy: never the project folder itself\n", encoding="utf-8")
    from loopwright import workspace as ws
    workspace = ws.project(home) or home / "workspace"
    if workspace.is_dir():
        size = sum(p.stat().st_size for p in workspace.rglob("*")
                   if p.is_file() and not set(p.relative_to(workspace).parts) & ws.SKIP_DIRS)
        if size <= WORKSPACE_LIMIT:
            shutil.copytree(workspace, scratch / "workspace", symlinks=True, ignore=shutil.ignore_patterns(*ws.SKIP_DIRS))
        else:
            notes.append(f"the workspace ({size // 1_000_000} MB) was too large to copy, so the fork starts with an empty one")
    if (home / "mcp.json").is_file() or (home / "tools").is_dir():
        notes.append("tools you added (plugins and MCP servers) are left out of a fork, because they reach other systems")
    return scratch, notes


def settings(pairs: list[str]) -> dict[str, Any]:
    """--set key=value, for the options a fork may change."""
    out: dict[str, Any] = {}
    for pair in pairs:
        key, _, value = pair.partition("=")
        key = key.strip().replace("-", "_")
        if key not in SETTABLE:
            raise ForkError(f"{key!r} cannot be changed in a fork; these can: {', '.join(SETTABLE)}")
        out[key] = value.strip()
    return out


def run(home: Path, turn_id: str, step: int, *, message: str | None = None, result: str | None = None,
        note: str | None = None, overrides: dict[str, Any] | None = None, sinks: list[Sink] | None = None,
        live: list[Live] | None = None, approver: Any = None, now: Callable[[], dt.datetime] | None = None) -> Any:
    """Fork the turn at round `step` and run it. Returns the fork's TurnResult; its trace is saved among your runs."""
    from loopwright.harness import Agent
    from loopwright.share import find

    home = Path(home)
    try:
        source = find(home, turn_id)
    except FileNotFoundError as exc:
        raise ForkError(str(exc)) from exc
    trace = read_trace(source)
    original = trace["turn"]["turn_id"]
    state = state_at(trace, step)
    changes = apply(state, message=message, result=result, note=note)
    overrides = {k: v for k, v in (overrides or {}).items() if k in SETTABLE}
    if overrides:
        changes.append({"what": "settings", "before": {k: state["options"].get(k) for k in overrides}, "after": overrides})
    options = Options.from_dict({**state["options"], **overrides})
    state["options"] = options.to_dict()
    scratch, notes = scratch_home(home)
    agent = Agent(home=scratch, now=now)
    try:
        fork_id = new_id()
        agent.store.save_checkpoint(fork_id, step - 1, state)
        info = {"from": original, "step": step, "changes": changes, "notes": notes, "approvals": options.approvals}
        outcome = agent.resume(fork_id, options, sinks=sinks, approver=approver, live=live, fork=info)
        made = read_trace(Path(outcome.trace_path))
        made["turn"]["forked_from"] = info
        target = trace_dir(home) / f"{fork_id}.jsonl"
        with target.open("w", encoding="utf-8") as fh:
            fh.write(json.dumps({"type": "turn", **made["turn"]}, ensure_ascii=False) + "\n")
            for e in made["events"]:
                fh.write(json.dumps({"type": "event", **e}, ensure_ascii=False) + "\n")
            fh.write(json.dumps({"type": "end", **made["end"]}, ensure_ascii=False) + "\n")
        outcome.trace_path = str(target)
        return outcome
    finally:
        agent.store.close()
        shutil.rmtree(scratch, ignore_errors=True)
