"""HOOKS: your own scripts, run at fixed points of every turn, able to stop it.

    ~/.loopwright/hooks.json
    {"hooks": {
      "PreToolUse":       [{"matcher": "run_command|send_message", "hooks": [{"type": "command", "command": "python3 ~/check.py"}]}],
      "PostToolUse":      [{"matcher": "*", "hooks": [{"type": "command", "command": "~/log-tool.sh"}]}],
      "UserPromptSubmit": [{"hooks": [{"type": "command", "command": "~/add-context.sh"}]}],
      "Stop":             [{"hooks": [{"type": "command", "command": "~/did-it-finish.sh"}]}]}}

A hook is a command. It gets one JSON object on stdin (what is happening:
the tool and its arguments, the prompt, the reply) and answers with its exit
code, and optionally JSON on stdout:

  exit 0      fine. For UserPromptSubmit, what it prints is added to the
              prompt as context.
  exit 2      stop. PreToolUse: the call is refused, and stderr goes back to
              the model as the reason. PostToolUse: stderr is added to the
              tool's result. UserPromptSubmit: the turn ends without running.
              Stop: the agent is not allowed to stop yet; stderr is its next
              instruction (once per turn, so a hook cannot keep it looping).
  other       the hook itself failed: recorded, and the turn carries on.

The event names, the stdin fields and these rules follow Claude Code's hooks,
which Codex and Gemini CLI also adopted, so a hook written for one runs here.
JSON on stdout can say the same things more precisely: {"decision": "block",
"reason": "..."}, or for PreToolUse {"hookSpecificOutput": {"permissionDecision":
"allow" | "deny" | "ask", "permissionDecisionReason": "..."}}.

Two limits are in code. A hook's "allow" can skip the approval question, but
never lifts a refusal the tool gate made for safety (the taint lock, a deny
policy): those calls are refused before any hook runs. And hooks come only
from this file, which no tool of the agent's writes (the shell tool could, so
it asks you first on every call and runs sandboxed where it can). Hooks do
not run in a browser tab (the in-browser demo), where there is no shell.
"""

from __future__ import annotations

import json
import os
import re
import shlex
import subprocess
import sys
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from loopwright.events import Recorder

EVENTS = {"UserPromptSubmit": "gateway", "PreToolUse": "toolgate", "PostToolUse": "tools", "Stop": "model"}
DEFAULT_TIMEOUT = 10


@dataclass
class Outcome:
    blocked: bool = False
    reason: str = ""
    context: str = ""                 # UserPromptSubmit: text added to the prompt
    decision: str = ""                # PreToolUse: allow | deny | ask, when a hook said so
    ran: int = 0
    notes: list[str] = field(default_factory=list)


VERDICT = {"UserPromptSubmit": "stopped the message", "PreToolUse": "blocked the call",
           "PostToolUse": "sent feedback to the model", "Stop": "kept the turn going"}


def load(home: Path) -> dict[str, list[dict[str, Any]]]:
    """The hooks in ~/.loopwright/hooks.json, by event. A broken file is ignored (and `loopwright hooks` says why)."""
    path = Path(home) / "hooks.json"
    if sys.platform == "emscripten" or not path.is_file():
        return {}
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return {}
    table = data.get("hooks", {}) if isinstance(data, dict) else {}
    return {k: v for k, v in table.items() if k in EVENTS and isinstance(v, list)}


def problems(home: Path) -> list[str]:
    path = Path(home) / "hooks.json"
    if not path.is_file():
        return []
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except json.JSONDecodeError as exc:
        return [f"hooks.json is not valid JSON: {exc}"]
    out = []
    for name in (data.get("hooks") or {}):
        if name not in EVENTS:
            out.append(f"{name} is not a hook event Loopwright runs ({', '.join(EVENTS)})")
    return out


def _matches(matcher: str, tool: str) -> bool:
    if not matcher or matcher == "*" or not tool:
        return True
    try:
        return re.fullmatch(matcher, tool) is not None
    except re.error:
        return matcher == tool


class Hooks:
    def __init__(self, home: Path, session: str = "", cwd: str = ""):
        self.home, self.session, self.cwd = Path(home), session, cwd or str(Path(home) / "workspace")
        self.table = load(home)

    def __bool__(self) -> bool:
        return bool(self.table)

    def run(self, event: str, rec: Recorder, payload: dict[str, Any], tool: str = "") -> Outcome:
        """Run every hook registered for `event` (whose matcher fits `tool`), in order. The first block wins."""
        out = Outcome()
        for group in self.table.get(event, []):
            if not _matches(str(group.get("matcher", "")), tool):
                continue
            for hook in group.get("hooks", []):
                if hook.get("type", "command") != "command" or not hook.get("command"):
                    continue
                out.ran += 1
                self._one(event, rec, payload, tool, str(group.get("matcher", "") or "*"), hook, out)
                if out.blocked:
                    return out
        return out

    def _one(self, event: str, rec: Recorder, payload: dict[str, Any], tool: str, matcher: str, hook: dict[str, Any], out: Outcome) -> None:
        stdin = json.dumps({"session_id": self.session, "turn_id": rec.turn_id, "hook_event_name": event, "cwd": self.cwd,
                            "transcript_path": "", **payload}, default=str)
        command = os.path.expanduser(str(hook["command"]))
        started = time.perf_counter()
        try:
            done = subprocess.run(command, input=stdin, capture_output=True, text=True, errors="replace", shell=True,
                                  cwd=self._cwd(), env={**os.environ, "LOOPWRIGHT_HOME": str(self.home)},
                                  timeout=float(hook.get("timeout") or DEFAULT_TIMEOUT))
            code, stdout, stderr = done.returncode, done.stdout.strip(), done.stderr.strip()
        except subprocess.TimeoutExpired:
            code, stdout, stderr = -1, "", f"timed out after {hook.get('timeout') or DEFAULT_TIMEOUT}s"
        except OSError as exc:                      # no shell (a browser tab), or the command cannot start
            code, stdout, stderr = -1, "", f"could not start: {exc}"
        ms = int((time.perf_counter() - started) * 1000)
        parsed: dict[str, Any] = {}
        if code == 0 and stdout.startswith("{"):
            try:
                parsed = json.loads(stdout)
            except json.JSONDecodeError:
                parsed = {}
        specific = parsed.get("hookSpecificOutput") or {}
        decision = str(specific.get("permissionDecision") or "")
        block = code == 2 or parsed.get("decision") == "block" or decision == "deny"
        reason = (stderr if code == 2 else str(parsed.get("reason") or specific.get("permissionDecisionReason") or "")) or "a hook said no"
        if block:
            out.blocked, out.reason = True, reason
        if decision in ("allow", "ask") and not out.decision:
            out.decision = decision
        if event == "UserPromptSubmit" and code == 0 and not block:
            extra = str(specific.get("additionalContext") or ("" if parsed else stdout))
            out.context = (out.context + "\n" + extra).strip() if extra else out.context
        if code not in (0, 2):
            out.notes.append(f"{command}: {stderr or f'exit code {code}'}")
        verdict = VERDICT[event] if block else ("failed" if code not in (0, 2) else
                                              f"said {decision}" if decision else "ran")
        rec.emit("hook.run", EVENTS[event], f"Hook ({event}{f' {tool}' if tool else ''}): {verdict}",
                 "A command from your hooks.json ran at this point of the turn, given what is happening as JSON on stdin. "
                 "Exit code 2 (or a JSON 'block') stops the step it is attached to; any other failure is recorded and the "
                 "turn carries on. Hooks are yours: the agent cannot write or change them.",
                 src=EVENTS[event], status="blocked" if block else "warn" if code not in (0, 2) else "ok", dur_ms=ms,
                 data={"event": event, "matcher": matcher, "command": command, "tool": tool, "exit_code": code,
                       "decision": decision or ("block" if block else ""), "reason": reason if block else "",
                       "stdout": stdout[:1500], "stderr": stderr[:1500]})

    def _cwd(self) -> str:
        path = Path(self.cwd)
        path.mkdir(parents=True, exist_ok=True)
        return str(path)


def python_command(code: str) -> str:
    """A hook command that runs a line of Python with this interpreter (used by the tests and the evals)."""
    return f"{shlex.quote(sys.executable)} -c {shlex.quote(code)}"
