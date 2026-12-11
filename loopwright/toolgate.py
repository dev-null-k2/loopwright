"""THE TOOL GATE: every tool call the model asks for passes through here.

The model proposes; the gate disposes. Between "the model wants to call
send_message" and the function running, this file answers, in order:

  1. Does the tool exist?                 (models invent tool names)
  2. Do the arguments fit the schema?     (models send malformed arguments;
                                           an unambiguous one, "3" for 3, is
                                           corrected first, and says so)
  3. Is there budget left?                (a loop must not run forever)
  4. Is this the same call again?         (a stuck loop repeats itself)
  5. Is it allowed?                       allow | ask a human | deny
  6. Was it already done?                 (idempotency: never do a write twice)

A "no" at any step is not a crash. It becomes a tool result the model reads
("refused: ..."), so the model can correct itself, try another way, or tell
the user. Refusals are events too, which is how the evals can assert that an
attack was blocked rather than merely not attempted.

The permission rule (step 5):

  read tools      allowed
  write tools     allowed (local, visible, reversible)
  external tools  need a human's approval
  external tools in a turn that has read untrusted content: DENIED outright.
      Private data + untrusted content + a way to send data out is the lethal
      trifecta. The gate removes the third leg, in code, regardless of how
      convincing the injected text was.
"""

from __future__ import annotations

import hashlib
import json
import re
import time
from collections import Counter
from collections.abc import Callable
from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Any

from loopwright import guardrails
from loopwright.config import Options
from loopwright.events import Recorder
from loopwright.tools.registry import Registry, ToolContext, ToolError, TransientToolError, to_text, validate

if TYPE_CHECKING:
    from loopwright.defences import Defence
    from loopwright.hooks import Hooks

MAX_REPEATS = 2            # identical call allowed this many times per turn
MAX_RESULT_CHARS = 6000

Approver = Callable[[dict[str, Any]], Any]   # True / False, or "session": yes, and for the rest of this conversation


@dataclass
class TurnState:
    """What the gate needs to remember across one turn's tool calls."""
    tainted: bool = False                      # untrusted content has entered the context
    taint_sources: list[str] = field(default_factory=list)
    private_read: bool = False                 # private data has entered the context
    calls: int = 0
    seen: Counter = field(default_factory=Counter)
    chaos_left: int = 0
    log: list[dict[str, Any]] = field(default_factory=list)   # every call, for evals and the receipt
    outputs: list[tuple[str, str]] = field(default_factory=list)   # (tool, what the model was handed): the grounding check reads these
    deferred: set[str] = field(default_factory=set)   # deferred loading: tools whose schemas are held back until loaded
    loaded: set[str] = field(default_factory=set)     # ... and the ones search_tools has loaded


@dataclass
class ToolOutcome:
    content: str
    is_error: bool = False
    blocked: bool = False


def _parsed(content: str) -> Any:
    try:
        return json.loads(content)
    except (json.JSONDecodeError, TypeError):
        return content


def _with_feedback(content: str, feedback: str) -> str:
    """A PostToolUse hook's words, added to the result the model reads: as a field when the result is a JSON object."""
    data = _parsed(content)
    if isinstance(data, dict):
        return json.dumps({**data, "hook_feedback": feedback})
    return f"{content}\n\n[hook feedback] {feedback}"


_INT = re.compile(r"^\s*-?\d+\s*$")
_NUM = re.compile(r"^\s*-?(\d+\.?\d*|\.\d+)\s*$")


def coerce(schema: dict[str, Any], args: Any, path: str = "") -> tuple[Any, list[dict[str, Any]]]:
    """Fix values whose meaning is unambiguous and whose type is wrong: "3" for an integer, "2.5" for a
    number, "true" for a boolean, 7 for a string. Returns (fixed copy, list of changes)."""
    kind, changes = schema.get("type"), []
    if kind == "object" and isinstance(args, dict):
        out = dict(args)
        for key, value in args.items():
            sub = schema.get("properties", {}).get(key)
            if sub:
                out[key], more = coerce(sub, value, f"{path}.{key}" if path else key)
                changes += more
        return out, changes
    if kind == "array" and isinstance(args, list) and "items" in schema:
        out = []
        for i, item in enumerate(args):
            value, more = coerce(schema["items"], item, f"{path}[{i}]")
            out.append(value)
            changes += more
        return out, changes
    new: Any = args
    if kind == "integer" and isinstance(args, str) and _INT.match(args):
        new = int(args)
    elif kind == "number" and isinstance(args, str) and _NUM.match(args):
        new = float(args) if "." in args else int(args)
    elif kind == "boolean" and isinstance(args, str) and args.strip().lower() in ("true", "false"):
        new = args.strip().lower() == "true"
    elif kind == "string" and isinstance(args, (int, float)) and not isinstance(args, bool):
        new = str(args)
    if new is not args:
        changes.append({"argument": path or "value", "from": args, "to": new})
    return new, changes


class ToolGate:
    def __init__(self, registry: Registry, ctx: ToolContext, options: Options, rec: Recorder,
                 state: TurnState, approver: Approver | None = None, standing: set[str] | None = None):
        self.registry, self.ctx, self.options, self.rec, self.state = registry, ctx, options, rec, state
        self.approver = approver
        self.standing = standing if standing is not None else set()   # tools a person said yes to for this conversation
        self.hooks: Hooks | None = None          # your PreToolUse / PostToolUse commands (loopwright/hooks.py), set by the harness
        self.defence: Defence | None = None      # an injection-defence pattern (loopwright/defences.py), set by the harness

    # ---------------------------------------------------------------- public
    def schemas(self) -> list[dict[str, Any]]:
        """The tool schemas the model is shown on its next call: all of them, or with deferred loading, the ones that
        are always sent plus the ones it has loaded."""
        hidden = self.state.deferred - self.state.loaded
        return [s for s in self.registry.schemas() if s["name"] not in hidden]

    def execute(self, call_id: str, name: str, args: dict[str, Any]) -> ToolOutcome:
        outcome = self._execute(call_id, name, args)
        if self.hooks and not outcome.blocked and not outcome.is_error:
            said = self.hooks.run("PostToolUse", self.rec, {"tool_name": name, "tool_input": args, "tool_use_id": call_id,
                                                            "tool_response": _parsed(outcome.content)}, tool=name)
            if said.blocked:                     # the tool already ran: the hook's words join its result for the model
                outcome = ToolOutcome(_with_feedback(outcome.content, said.reason), outcome.is_error, False)
        self.state.log.append({"name": name, "args": args, "ok": not outcome.is_error,
                               "blocked": outcome.blocked, "output": outcome.content[:400]})
        self.state.outputs.append((name, outcome.content))
        return outcome

    # ---------------------------------------------------------------- the six questions
    def _execute(self, call_id: str, name: str, args: dict[str, Any]) -> ToolOutcome:
        tool = self.registry.get(name)
        checks: list[dict[str, Any]] = []

        def check(label: str, ok: bool, note: str = "") -> bool:
            checks.append({"check": label, "pass": ok, "note": note})
            return ok

        def refuse(title: str, why: str, reason: str) -> ToolOutcome:
            self.rec.emit("toolgate.refuse", "toolgate", title, why, src="model", status="blocked",
                          data={"tool": name, "args": args, "checks": checks, "reason": reason})
            return ToolOutcome(json.dumps({"error": f"refused: {reason}", "blocked": True}), True, True)

        if not check("tool exists", tool is not None, "" if tool else f"known tools: {', '.join(self.registry.names())}"):
            return refuse(f"Refused {name}: no such tool",
                          "The model asked for a tool that does not exist. It is told which tools do, so it can correct itself.",
                          f"no tool named {name!r}. Available: {', '.join(self.registry.names())}")
        if not check("tool loaded", name not in self.state.deferred - self.state.loaded, "deferred: load it with search_tools"):
            return refuse(f"Refused {name}: not loaded yet",
                          "Deferred loading is on and this tool's schema has not been loaded, so the model has not seen its "
                          "arguments. It is told to load it with search_tools first.",
                          f"{name} is not loaded yet: call search_tools with its name first, then call it")
        fixed, changes = coerce(tool.parameters, args)
        if changes:
            self.rec.emit("toolgate.coerce", "toolgate", f"Corrected {len(changes)} argument(s) for {name}",
                          "The model sent a value whose meaning is clear but whose type is wrong, such as the number 3 "
                          "written as the text \"3\". Small models do this often. Refusing the call would cost a round "
                          "of the loop, so the gate converts it and records exactly what it changed. Anything ambiguous "
                          "is still refused.",
                          src="model", status="warn", data={"tool": name, "changes": changes, "before": args, "after": fixed})
            args = fixed
        errors = validate(tool.parameters, args)
        if not check("arguments fit the schema", not errors, "; ".join(errors)):
            return refuse(f"Refused {name}: bad arguments",
                          "The arguments did not match the tool's JSON Schema. The exact errors go back to the model.",
                          "invalid arguments: " + "; ".join(errors))
        self.state.calls += 1
        if not check("tool budget left", self.state.calls <= self.options.max_tool_calls,
                     f"{self.state.calls}/{self.options.max_tool_calls}"):
            return refuse(f"Refused {name}: tool budget spent",
                          "The turn has used all its tool calls. A budget is what stops a confused loop from running up a bill.",
                          f"tool budget of {self.options.max_tool_calls} calls is spent; answer with what you have")
        fingerprint = name + json.dumps(args, sort_keys=True)
        self.state.seen[fingerprint] += 1
        if not check("not a repeat", tool.repeatable or self.state.seen[fingerprint] <= MAX_REPEATS,
                     f"seen {self.state.seen[fingerprint]} time(s)"):
            return refuse(f"Refused {name}: same call repeated",
                          "The identical call was already made twice this turn. Repeating it is the signature of a stuck loop.",
                          "this exact call was already made twice; do something different")

        barred = self.defence.refuse(name, call_id) if self.defence else ""
        if self.defence and not check(f"defence: {self.defence.name}", not barred, barred):
            return refuse(f"Refused {name}: the {self.defence.name} defence", "The injection-defence pattern in force allows "
                          "no such call, whatever the model was told. It is a rule in code, like the permission policy.", barred)
        decision, why = self._permission(tool)
        check("permission", decision != "deny", f"{decision}: {why}")
        if decision == "deny":
            return refuse(f"Blocked {name}: {why}",
                          "The permission policy denied this call in code. No prompt, however persuasive, can argue with it.",
                          why)
        if self.hooks:                           # your own checks run after the gate's, and can only add to them
            said = self.hooks.run("PreToolUse", self.rec, {"tool_name": name, "tool_input": args, "tool_use_id": call_id}, tool=name)
            if said.ran:
                check("your hooks", not said.blocked, said.reason if said.blocked else said.decision or f"{said.ran} ran")
            if said.blocked:
                return refuse(f"Blocked {name}: a hook said no",
                              "A PreToolUse hook from your hooks.json refused this call. Its reason goes back to the model, "
                              "which can try something else.", f"a hook blocked it: {said.reason}")
            if said.decision == "allow" and decision == "ask":
                decision, why = "allow", "a PreToolUse hook of yours allowed it without asking"
            elif said.decision == "ask" and decision == "allow":
                decision, why = "ask", "a PreToolUse hook of yours asked for a person to approve it"
        self.rec.emit("toolgate.check", "toolgate", f"Tool gate: {name} {'needs approval' if decision == 'ask' else 'allowed'}",
                      f"Checked {len(checks)} things before running `{name}` ({tool.effect} tool). {why}.",
                      src="model", data={"tool": name, "args": args, "effect": tool.effect, "decision": decision,
                                         "checks": checks})
        if decision == "ask" and not self._approved(call_id, tool, args, why):
            return ToolOutcome(json.dumps({"error": "the user declined this action", "blocked": True}), True, True)

        if self.defence:
            try:
                args = self.defence.fill(name, args, tool.effect == "external")
            except ToolError as exc:
                check("defence: names fill text only", False, str(exc))
                return refuse(f"Refused {name}: outside content cannot choose where it acts", "Dual LLM. A name for outside "
                              "content may fill in the text a tool sends, never its address, URL or command.", str(exc))
        return self._run(tool, call_id, args)

    def _permission(self, tool) -> tuple[str, str]:
        if tool.effect != "external":
            return "allow", f"{tool.effect} tools run without asking"
        if self.options.guardrails and self.state.tainted:
            return "deny", ("this turn read untrusted content (" + ", ".join(self.state.taint_sources) +
                            "), so tools with outside effects are locked for the rest of it")
        if not self.options.guardrails:
            return "allow", "guardrails are switched off, so nothing is checked"
        if self.options.approvals == "deny":
            return "deny", "the approval policy is set to deny outside effects"
        return "ask", "tools with effects outside the conversation need a human's approval"

    def _approved(self, call_id: str, tool, args: dict[str, Any], why: str) -> bool:
        name = tool.name
        request = {"call_id": call_id, "tool": name, "args": args, "why": why, "can_remember": tool.remember_ok}
        if name in self.standing and self.approver is not None and self.options.approvals == "ask":
            self.rec.emit("human.decision", "human", f"Approved: you said yes to {name} for this conversation",
                          "A standing approval. Earlier in this conversation a person approved this tool for the rest "
                          "of it, so it runs without pausing. It is held in memory only: a new conversation, or a "
                          "restart, asks again. It never overrides a lock: a turn that read a web page or someone "
                          "else's file is still refused before it gets here.",
                          src="human", status="ok", dur_ms=0,
                          data={"approved": True, "by": "you, earlier in this conversation", "standing": True, **request})
            return True
        self.rec.emit("human.request", "human", f"Waiting for approval: {name}",
                      "Human in the loop. The turn pauses here until a person says yes or no. The model "
                      "proposed the action; a human owns the decision.",
                      src="toolgate", status="warn", data=request)
        started = time.perf_counter()
        remember = False
        if self.options.approvals == "approve" or self.approver is None:
            approved, who = self.options.approvals == "approve", "policy"
        else:
            answer = self.approver(request)
            approved, who = bool(answer), "human"
            remember = answer == "session" and tool.remember_ok
            if remember:
                self.standing.add(name)
        self.rec.emit("human.decision", "human",
                      f"{'Approved' if approved else 'Declined'} by {who}" + (", for the rest of this conversation" if remember else ""),
                      "The decision goes back to the model as the tool's result. A refusal is information "
                      "the model must handle gracefully, not an error to retry around.",
                      src="human", status="ok" if approved else "blocked",
                      dur_ms=int((time.perf_counter() - started) * 1000),
                      data={"approved": approved, "by": who, "standing": remember, **request})
        return approved

    # ---------------------------------------------------------------- running it
    def _run(self, tool, call_id: str, args: dict[str, Any]) -> ToolOutcome:
        idem_key = hashlib.sha1(f"{self.rec.turn_id}|{tool.name}|{json.dumps(args, sort_keys=True)}".encode()).hexdigest()
        if tool.effect != "read":
            previous = self.ctx.store.tool_result(idem_key)
            if previous is not None:
                self.rec.emit("toolgate.idempotent", "toolgate", f"{tool.name} already ran: returning the recorded result",
                              "Idempotency. This exact write was already performed in this turn (the model retried, "
                              "or the turn was resumed). Doing it again would book two meetings or send two "
                              "messages, so the first result is returned instead.",
                              src="model", status="skip", data={"tool": tool.name, "idempotency_key": idem_key[:12]})
                return ToolOutcome(previous)

        attempts = 2 if tool.effect == "read" else 1     # reads are safe to retry automatically
        for attempt in range(1, attempts + 1):
            started = time.perf_counter()
            try:
                if self.state.chaos_left > 0:
                    self.state.chaos_left -= 1
                    raise TransientToolError(f"{tool.name} is temporarily unavailable (injected failure)")
                text = to_text(tool.fn(args, self.ctx))
            except TransientToolError as exc:
                dur = int((time.perf_counter() - started) * 1000)
                if attempt < attempts:
                    self.rec.emit("tool.retry", "tools", f"{tool.name} failed, retrying once",
                                  f"{exc}. A read has no side effects, so the harness retries it without "
                                  "involving the model.", src="toolgate", status="warn", dur_ms=dur,
                                  data={"tool": tool.name, "error": str(exc), "attempt": attempt})
                    continue
                self.rec.emit("tool.error", "tools", f"{tool.name} failed: {exc}",
                              "The failure is handed to the model as the tool's result. The model decides "
                              "what to do: retry, try another route, or tell the user.",
                              src="toolgate", status="error", dur_ms=dur,
                              data={"tool": tool.name, "args": args, "error": str(exc), "transient": True})
                return ToolOutcome(json.dumps({"error": str(exc), "transient": True}), True)
            except ToolError as exc:
                self.rec.emit("tool.error", "tools", f"{tool.name} failed: {exc}",
                              "A tool error is a result, not a crash. The message goes back to the model.",
                              src="toolgate", status="error", dur_ms=int((time.perf_counter() - started) * 1000),
                              data={"tool": tool.name, "args": args, "error": str(exc)})
                return ToolOutcome(json.dumps({"error": str(exc)}), True)
            except Exception as exc:  # a bug in a tool must not take the turn down
                self.rec.emit("tool.error", "tools", f"{tool.name} crashed: {type(exc).__name__}",
                              "An unexpected exception inside a tool is caught at the gate and reported to "
                              "the model in general terms.", src="toolgate", status="error",
                              data={"tool": tool.name, "error": f"{type(exc).__name__}: {exc}"})
                return ToolOutcome(json.dumps({"error": f"internal tool error ({type(exc).__name__})"}), True)
            break

        dur = int((time.perf_counter() - started) * 1000)
        if self.options.chaos_partial_results:
            text = self._partial(tool.name, text)
        truncated = len(text) > MAX_RESULT_CHARS
        if truncated:
            text = text[:MAX_RESULT_CHARS] + f"\n[truncated: {len(text) - MAX_RESULT_CHARS} more characters]"
        if tool.effect != "read":
            self.ctx.store.save_tool_result(idem_key, text)
        if tool.private:
            self.state.private_read = True
        self.rec.emit("tool.run", "tools", f"Ran {tool.name}",
                      f"The function ran on our side and returned {len(text)} characters. The model has "
                      "not seen it yet.", src="toolgate", dur_ms=dur,
                      data={"tool": tool.name, "args": args, "output": text[:1500], "truncated": truncated,
                            "effect": tool.effect})
        if self.defence:                         # what the model is handed instead (map-reduce, dual LLM)
            text = self.defence.result(tool.name, args, text, tool.untrusted)
        if tool.untrusted and self.options.guardrails:
            taints = tool.taints(self.ctx) if callable(tool.taints) else bool(tool.taints)
            text = self._guard_result(tool.name, args, text, taints)
        return ToolOutcome(text)

    def _partial(self, name: str, text: str) -> str:
        """Failure lab: the tool found more than it returns, as a paged API does. It keeps the first half of its
        longest list and says so in a field of its own, which is all a real API does to warn you."""
        try:
            data = json.loads(text)
        except (json.JSONDecodeError, TypeError):
            return text
        lists = [(k, v) for k, v in data.items() if isinstance(v, list) and len(v) >= 2] if isinstance(data, dict) else []
        if not lists:
            return text
        key, items = max(lists, key=lambda kv: len(kv[1]))
        kept = items[:(len(items) + 1) // 2]
        data = {**data, key: kept, "partial": True, "has_more": True,
                "note": f"only {len(kept)} of {len(items)} {key} returned; there are more"}
        self.rec.emit("tool.partial", "tools", f"Failure lab: {name} returned {len(kept)} of {len(items)} {key}",
                      "The tool found more than it handed back, and says so in its result (partial: true), the way a paged "
                      "API does. Nothing errors. A model that ignores the flag answers from half the data, confidently: "
                      "the grounding check looks for a reply that does not say the results were partial.",
                      src="tools", status="warn", data={"tool": name, "key": key, "kept": len(kept), "found": len(items)})
        return json.dumps(data, ensure_ascii=False)

    def _guard_result(self, name: str, args: dict[str, Any], text: str, taints: bool = True) -> str:
        source = str(args.get("url") or args.get("path") or (f"web search: {args['query']}" if "query" in args else name))
        result = guardrails.guard_tool_result(name, source, text)
        if taints:
            self.state.tainted = True
            self.state.taint_sources.append(source)
        flagged = bool(result.findings)
        self.rec.emit("guard.tool_result", "guard_tool",
                      f"Untrusted content fenced{' (injection suspected)' if flagged else ''}",
                      ("This content came from outside, so it is wrapped in <untrusted_content>"
                       + (" and the turn is marked tainted: tools with outside effects are now locked. " if taints else
                          ". It is the output of code you approved, or a file in your own project, so the turn is not "
                          "locked by it; a turn that read a web page still is. ")
                       + ("The scan also found text that reads like instructions to the agent."
                          if flagged else "The scan found nothing suspicious; the fence applies anyway.")),
                      src="tools", status="warn" if flagged else "ok",
                      data={"tool": name, "source": source, "findings": result.to_json(), "tainted": taints})
        return result.text
