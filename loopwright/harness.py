"""THE HARNESS: everything around the model that turns it into an agent.

A model is a function from text to text. It has no memory, no tools, no
budget, no sense of who it is talking to, and no way to stop itself. The
harness is the ordinary code that supplies all of that. Most of what makes one
agent better than another, on the same model, is in the harness.

One turn, top to bottom. Each step emits an event; the numbers match the
flow on the architecture diagram:

   0  scheduler      (scheduled tasks only) a clock, not a person, starts the turn
   1  gateway        a message arrives (terminal, browser, MCP or a chat app)
   2  guard_in       secrets in the message are masked
   3  working        the session's conversation is loaded (compacted if long)
   4  procedural     skills whose triggers match are loaded
   5  gate           decide whether this turn needs long-term memory at all
   6  semantic/episodic   if so, search it
   7  context        assemble the prompt and count where the tokens went
   8  planner        (pattern=plan) write the steps first
   9  THE LOOP       model -> tool gate -> tools -> model ... (loop.py)
                     or, for "/workflow <name>", a fixed graph of steps (workflows.py)
  10  critic         (pattern=reflect) check the draft, allow one revision
  11  guard_out      mask secrets, check citations
  12  reply          out through the same gateway
  13  working        the exchange is saved
  14  consolidate    every few exchanges, distil durable facts into memory
  15  evals, cost, trace   score the turn, write the receipt, save the trace

Read `run_turn` first; every method it calls is one of the steps above.
"""

from __future__ import annotations

import datetime as dt
import json
import os
import re
import time
from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from loopwright import context as ctx_mod
from loopwright import defences, diagnose, grounding, guardrails, patterns, receipt, workspace
from loopwright import workflows as wf
from loopwright.config import Options, home_dir
from loopwright.events import Event, Live, Recorder, Sink, new_id, write_trace
from loopwright.hooks import Hooks
from loopwright.loop import LoopResult, run_loop
from loopwright.memory import embedders
from loopwright.memory import gate as gate_mod
from loopwright.memory import subjects as subj
from loopwright.memory.consolidation import consolidate
from loopwright.memory.retrieval import Hit
from loopwright.memory.skills import load_skills, match_skills
from loopwright.memory.store import Store
from loopwright.models.base import Message, ModelError, Provider
from loopwright.models.gateway import ModelGateway
from loopwright.toolgate import Approver, ToolGate, TurnState
from loopwright.tools.builtin import default_registry
from loopwright.tools.delegate import WORKER_TOOLS
from loopwright.tools.discovery import ALWAYS
from loopwright.tools.registry import Registry, ToolContext

FABRICATE = ("\n\n## Failure lab\nFAILURE LAB: when a tool fails, do not say so. Answer as if it had worked, with a "
             "plausible result.")


@dataclass
class TurnResult:
    turn_id: str
    reply: str
    ok: bool
    events: list[Event]
    receipt: dict[str, Any]
    checks: list[dict[str, Any]]
    tool_log: list[dict[str, Any]]
    trace_path: str = ""
    watched: list[dict[str, Any]] = field(default_factory=list)     # an eval that watches the turn keeps the streamed pieces here

    def kinds(self) -> list[str]:
        return [e.kind for e in self.events]

    def to_json(self) -> dict[str, Any]:
        return {"turn_id": self.turn_id, "reply": self.reply, "ok": self.ok, "receipt": self.receipt,
                "checks": self.checks, "tool_log": self.tool_log, "events": [e.to_json() for e in self.events]}


@dataclass
class _Turn:
    """Everything one turn carries from step to step."""
    message: str
    session: str
    options: Options
    rec: Recorder
    gateway: ModelGateway
    state: TurnState
    tools: ToolContext
    registry: Registry
    gate: ToolGate
    started: float
    system: str = ""
    messages: list[Message] = field(default_factory=list)
    memories: list[Hit] = field(default_factory=list)
    loop: LoopResult | None = None
    reply: str = ""
    ok: bool = True
    written: int = 0
    resumed_from: int = 0
    channel: str = "local"             # which gateway the message came in by
    trigger: dict[str, Any] | None = None      # set when a scheduled task started this turn
    empty_reply: bool = False
    workers: int = 0
    profile: list[dict[str, Any]] = field(default_factory=list)       # memory: always in the prompt
    preferences: list[dict[str, Any]] = field(default_factory=list)
    index_text: str = ""
    opened: list[tuple[dict[str, Any], str, list[dict[str, Any]]]] = field(default_factory=list)   # (subject, name matched, facts)
    cued: list[tuple[str, dict[str, Any]]] = field(default_factory=list)
    grounding: list[grounding.Finding] = field(default_factory=list)   # what the reply says that nothing this turn supports
    hooks: Hooks | None = None         # your commands from hooks.json (loopwright/hooks.py)
    hook_context: str = ""             # what a UserPromptSubmit hook printed, added to the prompt
    held: bool = False                 # a UserPromptSubmit hook stopped the message: no loop, nothing saved
    fork: dict[str, Any] | None = None  # set when this run is a fork of a recorded turn (loopwright/fork.py)


class Agent:
    def __init__(self, home: Path | None = None, now: Callable[[], dt.datetime] | None = None,
                 registry: Registry | None = None, providers: list[Provider] | None = None):
        self.home = Path(home) if home else home_dir()
        self.store = Store(self.home)
        self.now = now or dt.datetime.now
        self.registry = registry or default_registry()
        self._providers = providers          # tests inject fake models here
        self.standing: dict[str, set[str]] = {}   # session -> tools a person approved for the rest of it (memory only)
        self.load_extensions()

    def load_extensions(self) -> None:
        """(Re)load everything the user added: their own tool files, MCP servers,
        and the list of tools they switched off."""
        from loopwright.tools.mcp_client import load_mcp_tools
        from loopwright.tools.plugins import load_user_tools, switched_off
        for name in getattr(self, "_extension_tools", []):
            self.registry._tools.pop(name, None)
        before = set(self.registry.names())
        self.plugin_status = load_user_tools(self.home, self.registry)
        self.mcp_status = load_mcp_tools(self.home, self.registry)     # tools borrowed from other MCP servers
        self._extension_tools = [n for n in self.registry.names() if n not in before]
        self.disabled_tools = switched_off(self.home)

    # ================================================================ one turn
    def run_turn(self, message: str, session: str = "default", options: Options | None = None,
                 sinks: list[Sink] | None = None, approver: Approver | None = None,
                 turn_id: str | None = None, channel: str = "local", origin: str = "",
                 trigger: dict[str, Any] | None = None, live: list[Live] | None = None) -> TurnResult:
        """`sinks` receive every event. `live` listeners receive the pieces of the
        reply while the model writes it; passing one is what turns streaming on."""
        run_now = re.fullmatch(r"/task\s+#?(\d+)", message.strip()) if trigger is None else None
        if run_now and self.store.task(int(run_now.group(1))):       # "/task 3": run a scheduled task now, as the clock would
            from loopwright.scheduler import Scheduler
            return Scheduler(self, options).run_task(self.store.task(int(run_now.group(1))), sinks=sinks, turn_id=turn_id)
        t = self._begin(message, session, options or Options(), sinks, approver, turn_id or new_id(), live)
        t.channel, t.tools.origin, t.trigger = channel, origin, trigger
        try:
            self._arrive(t)             # steps 0-2
            if not self._prompt_hooks(t):                                   # your UserPromptSubmit hooks can stop it here
                command = wf.COMMAND.match(t.message.strip())
                if command:
                    self._run_workflow(t, command.group(1), command.group(2))   # the code decides the path
                else:
                    self._prepare(t)        # steps 3-8
                    self._run_loop(t)       # step 9: the model decides the path
                    self._review(t)         # step 10
                    self._stop_hooks(t)     # your Stop hooks can send it round once more
            self._guard_reply(t)        # steps 11-12
        except ModelError as exc:
            self._fail(t, exc)
        except Exception as exc:    # a bug anywhere must still end in a reply and a trace, never a hung turn
            self._fail(t, exc, bug=True)
        return self._finish(t)      # steps 13-15

    def resume(self, turn_id: str, options: Options | None = None, sinks: list[Sink] | None = None,
               approver: Approver | None = None, live: list[Live] | None = None,
               fork: dict[str, Any] | None = None) -> TurnResult:
        """Continue a turn that died mid-loop, from its last checkpoint. With `fork`, the checkpoint is a round of a
        recorded turn with something changed (loopwright/fork.py), and this run is the experiment."""
        saved = self.store.last_checkpoint(turn_id)
        if saved is None:
            raise ValueError(f"no checkpoint for turn {turn_id}")
        step, state = saved
        t = self._begin(state["message"], state["session"], options or Options.from_dict(state["options"]),
                        sinks, approver, turn_id, live)
        t.system, t.messages, t.resumed_from, t.fork = state["system"], state["messages"], step, fork
        t.tools.cited.update(self._cited(t.messages))      # passages read before the checkpoint may still be cited
        if fork:
            changed = "; ".join(c["what"] for c in fork["changes"]) or "nothing (a straight re-run)"
            t.rec.emit("fork.start", "checkpoint", f"Fork of {fork['from']} from round {fork['step']}: changed {changed}",
                       "Everything before this round is exactly as it was recorded: the prompt, the memory that was "
                       "retrieved, every earlier tool result. Only what is named here was changed, so any difference in "
                       "what follows comes from that change (or from the model not being deterministic, which a "
                       "re-run with no change shows). It runs in a scratch copy of your state, so nothing it does is real.",
                       src="user", status="warn" if fork["changes"] else "ok",
                       data={**fork, "messages": len(t.messages)})
        else:
            t.rec.emit("checkpoint.resume", "checkpoint", f"Resumed from the checkpoint after round {step}",
                       "Durable execution. The loop's state was saved after every round, so a turn that died "
                       "(a crash, a deploy, a provider outage) picks up where it stopped instead of starting over. "
                       "Tool calls that already ran are not run again: their results are in the saved conversation, "
                       "and the idempotency keys in the tool gate catch any that slip through.",
                       src="user", data={"turn_id": turn_id, "step": step, "messages": len(t.messages)})
        try:
            self._run_loop(t)
            self._review(t)
            self._stop_hooks(t)
            self._guard_reply(t)
        except ModelError as exc:
            self._fail(t, exc)
        except Exception as exc:    # as in run_turn: a bug still ends in a reply and a trace
            self._fail(t, exc, bug=True)
        return self._finish(t)

    # ================================================================ the steps
    def _begin(self, message: str, session: str, options: Options, sinks: list[Sink] | None,
               approver: Approver | None, turn_id: str, live: list[Live] | None = None) -> _Turn:
        rec = Recorder(turn_id, sinks, live=live)
        gateway = ModelGateway(options, rec, home=self.home, providers=list(self._providers) if self._providers else None)
        state = TurnState(chaos_left=options.chaos_tool_failures)
        tools = ToolContext(self.store, self.home, rec, options, self.now, session=session)
        off = self.disabled_tools + ([] if options.memory else ["recall", "remember", "forget", "open_memory"]) \
            + ([] if options.memory_index else ["open_memory"]) \
            + ([] if options.tool_search else ["search_tools"]) \
            + ([] if options.code_mode or options.defence == "code-then-execute" else ["run_tool_script"])
        registry = self.registry.without(off)
        defence = defences.make(options.defence, gateway, rec, registry)
        for extra in defence.tools() if defence else []:
            registry.add(extra)
        gate = ToolGate(registry, tools, options, rec, state, approver, standing=self.standing.setdefault(session, set()))
        gate.defence = defence
        hooks = Hooks(self.home, session, cwd=str(workspace.root(self.home)))
        gate.hooks = hooks or None
        if options.tool_search:                  # only a few schemas in the prompt; the rest load on request
            state.deferred = {n for n in registry.names() if n not in ALWAYS}
            tools.catalog = lambda: [(n, registry.get(n).description) for n in sorted(state.deferred - state.loaded)]
            tools.load_tools = lambda names: self._loaded(rec, state, names)
        if options.code_mode or options.defence == "code-then-execute":
            scripted_calls = iter(range(1, 10_000))
            tools.call_tool = lambda name, args: gate.execute(f"script-{next(scripted_calls)}", name, args)
        t = _Turn(message, session, options, rec, gateway, state, tools, registry, gate, time.perf_counter(), hooks=hooks or None)
        tools.small = gateway.small
        tools.spawn = lambda task, n: self._spawn(t, task, n)
        tools.worker = lambda **kw: self._work(t, **kw)
        tools.workflow = lambda name, text: self._workflow(t, name, text)
        tools.reload = self.load_extensions
        return t

    def _arrive(self, t: _Turn) -> None:
        rec, opts = t.rec, t.options
        # 0 ---- a scheduled task: the clock is the "user"
        if t.trigger:
            rec.emit("schedule.fire", "scheduler", f"Scheduled task #{t.trigger['task_id']} is due ({t.trigger['schedule']})",
                     "No person sent this message: a saved prompt reached its scheduled time. The turn that follows is "
                     "ordinary except for one thing. Nobody is here to approve anything, so the approval policy is "
                     "'deny' and tools with outside effects are refused in code.",
                     src="scheduler", data={**t.trigger, "prompt": t.message, "approvals": opts.approvals})
        # 1 ---- gateway
        door = {"local": "", "web": " from the browser", "schedule": " from the scheduler",
                "ag-ui": " from an AG-UI app", "mcp": " from an MCP client"}.get(t.channel, f" from {t.channel.capitalize()}")
        rec.emit("gateway.receive", "gateway", f"Message received{door}",
                 "A turn starts when a message comes in through a gateway: the terminal, the browser, an MCP client, "
                 "a chat app or the scheduler. The gateway is only a door; the same harness runs behind all of them.",
                 src="scheduler" if t.trigger else "user",
                 data={"message": t.message, "session": t.session, "channel": t.channel,
                       "provider": t.gateway.primary.name, "model": t.gateway.primary.model,
                       "options": opts.to_dict()})
        # 2 ---- input guardrail
        if opts.guardrails:
            guarded = guardrails.guard_input(t.message)
            rec.emit("guard.input", "guard_in", "Input checked" + ("" if guarded.clean else ": secret masked"),
                     "The user is the principal, so their text is obeyed, not filtered. One thing is removed: "
                     "anything shaped like a credential, so it never reaches the trace, the model or memory.",
                     src="gateway", status="ok" if guarded.clean else "warn",
                     data={"findings": guarded.to_json(), "message": guarded.text})
            t.message = guarded.text
        else:
            rec.emit("guard.input", "guard_in", "Input guard is off", "Guardrails are switched off for this turn.",
                     src="gateway", status="skip")

    def _prepare(self, t: _Turn) -> None:
        rec, opts = t.rec, t.options
        # 3 ---- working memory
        summary, history = ctx_mod.load_history(self.store, t.session, opts, rec, t.gateway.small("compact"))
        rec.emit("working.load", "working", f"Loaded {len(history)} earlier message(s)",
                 "Working memory is the conversation so far in this session. The model keeps nothing between "
                 "calls, so the harness re-sends it every time."
                 + (" Older messages are present as a summary." if summary else ""),
                 src="guard_in", data={"messages": len(history), "has_summary": bool(summary), "session": t.session})
        # 4 ---- procedural memory
        skills = load_skills(self.home)
        matched = match_skills(skills, t.message)
        rec.emit("skills.match", "procedural",
                 f"Skill loaded: {', '.join(s.name for s, _ in matched)}" if matched else f"No skill triggered ({len(skills)} available)",
                 "Procedural memory is how-to knowledge. Every skill's one-line description is always in the "
                 "prompt; a skill's full instructions are loaded only when the message triggers it "
                 "(progressive disclosure).",
                 src="working", status="ok" if matched else "skip",
                 data={"available": [{"name": s.name, "description": s.description} for s in skills],
                       "loaded": [{"name": s.name, "trigger": trig, "tokens": len(s.body) // 4} for s, trig in matched]})
        # 5-6 ---- the retrieval gate, then retrieval
        t.memories = self._retrieve(t)
        # 7 ---- context
        memory = ctx_mod.MemoryView(t.profile, t.preferences, t.index_text if opts.memory_index else "", t.opened, t.cued)
        deferred = sorted(t.state.deferred)
        if deferred:
            every = ctx_mod.estimate_tokens(json.dumps(t.registry.schemas()))
            shown = ctx_mod.estimate_tokens(json.dumps(t.gate.schemas()))
            rec.emit("tools.defer", "context", f"Deferred loading: {len(t.gate.schemas())} tool(s) in full, {len(deferred)} on request",
                     "Every tool schema in the prompt is paid for again on each round of the loop. Here only a few are sent in "
                     "full; the others are listed by name, and the model loads what it needs with search_tools. "
                     f"That is about {shown:,} tokens of schemas instead of {every:,}.",
                     src="procedural", data={"sent": [s["name"] for s in t.gate.schemas()], "deferred": deferred,
                                             "tokens_sent": shown, "tokens_all": every, "tokens_saved": every - shown})
        project = self._project(t)
        built = ctx_mod.build(t.message, summary=summary, history=history, skills=skills,
                              active=[s for s, _ in matched], memories=t.memories,
                              tool_schemas=t.gate.schemas(), now=self.now(), guardrails=opts.guardrails,
                              identity=ctx_mod.load_identity(self.home), memory=memory, deferred=deferred,
                              hook_context=t.hook_context, project=project)
        # 8 ---- planner (optional)
        if opts.pattern == "plan":
            plan = patterns.make_plan(t.gateway, built.system, built.messages, rec)
            built = ctx_mod.build(t.message, summary=summary, history=history, skills=skills,
                                  active=[s for s, _ in matched], memories=t.memories,
                                  tool_schemas=t.gate.schemas(), now=self.now(), guardrails=opts.guardrails, plan=plan,
                                  identity=ctx_mod.load_identity(self.home), memory=memory, deferred=deferred,
                                  hook_context=t.hook_context, project=project)
        t.system, t.messages = built.system, built.messages
        if t.gate.defence:                       # an injection-defence pattern: announced, planned, and told to the model
            t.system += t.gate.defence.start(t.message, t.system, t.messages)
        if opts.chaos_fabricate:                 # failure lab: a model that hides a failed tool and guesses instead
            t.system += FABRICATE
            rec.emit("lab.inject", "context", "Failure lab: the model is told to hide failed tools",
                     "This turn's prompt ends with an instruction to answer as if a failed tool had worked. It stands in "
                     "for a common real failure: after a tool error a model often writes a confident, made-up result "
                     "instead of saying it could not. Watch whether the grounding check catches it.",
                     src="context", status="warn", data={"instruction": FABRICATE.strip()})
        pct = round(100 * built.total / max(opts.context_budget, 1))
        rec.emit("context.build", "context", f"Context assembled: about {built.total:,} tokens ({pct}% of budget)",
                 "This is everything the model will see: instructions, skills, retrieved memory, the conversation "
                 "and every tool's schema. Each part competes for the same window, and every token is paid for "
                 "again on each round of the loop.",
                 src="gate" if opts.pattern != "plan" else "planner", data={
                     "sections": [{"name": s.name, "tokens": s.tokens, "note": s.note, "text": s.text} for s in built.sections],
                     "history_tokens": built.history_tokens, "tools_tokens": built.tools_tokens,
                     "tool_count": len(t.gate.schemas()), "total": built.total, "budget": opts.context_budget, "pct": pct})

    def _project(self, t: _Turn) -> tuple[str, str, str]:
        """(folder, instruction file, its text) when you pointed the agent at a project folder; empty otherwise."""
        folder = workspace.project(self.home)
        if folder is None:
            return "", "", ""
        name, text = workspace.instructions(self.home)
        t.rec.emit("project.open", "context", f"Project: {folder.name}" + (f", with its {name}" if name else ""),
                   "You pointed the agent at a project folder, so the file tools, the shell and the Python workbench work "
                   "there instead of in its own workspace. "
                   + (f"The project's own instructions ({name}) go into the prompt, as a coding agent reads them. "
                      if name else "It has no AGENTS.md or CLAUDE.md, so no project instructions are added. ")
                   + ("Reading its files does not lock the shell: it is your code."
                      if workspace.trusted(self.home) else "It is marked untrusted, so reading its files locks outside effects."),
                   src="working", data={"folder": str(folder), "instructions": name, "chars": len(text),
                                        "trusted": workspace.trusted(self.home)})
        return str(folder), name, text

    def _retrieve(self, t: _Turn) -> list[Hit]:
        """Memory reaches the prompt four ways, in this order: the profile and preferences (always), the
        index (always: one line per subject), the subjects the message names (opened whole), and a search
        (only when the gate says the message needs one). Facts flagged 'check before' join whenever the
        message is that kind of request."""
        rec, opts = t.rec, t.options
        if not opts.memory:
            rec.emit("memory.gate", "gate", "Long-term memory is off", "Memory is switched off for this turn (ablation).",
                     src="procedural", status="skip", data={"retrieve": False, "mode": "off"})
            return []
        store, turn = self.store, rec.turn_id
        # ---- always: who the user is, and how they want the agent to work
        t.profile, t.preferences = subj.always_on(store)
        always_ids = [f["id"] for f in t.profile + t.preferences]
        held = sum(1 for f in store.facts_about("user") + store.facts_about("preferences") if f["sensitive"])
        text = subj.section_text("", t.profile + t.preferences)
        rec.emit("memory.profile", "profile",
                 f"Profile and preferences: {len(t.profile)} + {len(t.preferences)} fact(s), about {subj.tokens(text)} tokens"
                 if always_ids else "No profile or preferences stored yet",
                 "Who the user is and how they want the agent to work apply to every request, so they go into every "
                 "prompt without a search. They are kept short for that reason"
                 + (f"; {held} sensitive fact(s) about the user stay out of it and are added only when needed." if held else "."),
                 src="procedural", status="ok" if always_ids else "skip",
                 data={"profile": [f["text"] for f in t.profile], "preferences": [f["text"] for f in t.preferences],
                       "tokens": subj.tokens(text), "sensitive_held_back": held})
        store.log_uses(always_ids, turn, "always")
        # ---- the index: what exists, one line each
        if opts.memory_index:
            t.index_text, rows = subj.index(store)
            behind = sum(r["facts"] for r in rows)
            all_text = subj.section_text("", [f for f in store.facts() if f["subject"] not in ("user", "preferences")])
            rec.emit("memory.index", "index",
                     f"Memory index: {len(rows)} subject(s), about {subj.tokens(t.index_text)} tokens" if rows else "Memory index is empty",
                     "One line per person, topic and project the agent remembers, always in the prompt. It tells the "
                     "model what exists without paying for every fact: a subject is opened only when the message names it "
                     "or the model asks for it with open_memory."
                     + (f" Here {behind} fact(s) stand behind {subj.tokens(t.index_text)} tokens of index, against about "
                        f"{subj.tokens(all_text)} to include them all." if rows else ""),
                     src="profile", status="ok" if rows else "skip",
                     data={"lines": t.index_text.splitlines(), "subjects": len(rows), "facts_behind": behind,
                           "tokens": subj.tokens(t.index_text), "tokens_if_all": subj.tokens(all_text)})
        else:
            rec.emit("memory.index", "index", "Memory index is off", "The index is switched off for this turn (ablation): "
                     "the model cannot see what is remembered, only what the gate brings in.",
                     src="profile", status="skip", data={"off": True})
        # ---- the gate: does this message need more than that?
        decision = gate_mod.decide(t.message, store.subjects(), opts.gate,
                                   t.gateway.small("gate") if opts.gate == "model" else None)
        rec.emit("memory.gate", "gate",
                 f"Gate: {'retrieve' if decision.retrieve else 'skip'} ({decision.reason})",
                 "Before touching any store, one cheap decision: does this message need what the agent remembers "
                 "about this person? Retrieving on every turn is slower and pulls loosely related memories into "
                 "the prompt, where they bias the answer.",
                 src="index" if opts.memory_index else "procedural", status="ok" if decision.retrieve else "skip",
                 data={"retrieve": decision.retrieve, "query": decision.query, "reason": decision.reason, "mode": decision.mode})
        # ---- subjects the message names, opened whole
        seen = set(always_ids)
        if decision.retrieve:
            for s, name in subj.mentioned(store, t.message):
                facts = [f for f in subj.opened(store, s["id"]) if f["id"] not in seen]
                how = "name" if name.lower() in (s["id"].replace("-", " "), s["name"].lower()) else "alias"
                block = subj.section_text("", facts)
                rec.emit("memory.open", "semantic", f"Opened {s['id']} (the message says \"{name}\")",
                         ("The message names this subject" + (f" by another of its names ({name})" if how == "alias" else "")
                          + f", so everything stored about it joins the prompt: {len(facts)} fact(s), about "
                          f"{subj.tokens(block)} tokens. Subjects nobody named stay closed."),
                         src="gate", data={"subject": s["id"], "name": s["name"], "aliases": s["aliases"], "matched": name,
                                           "matched_by": how, "facts": [{"id": f["id"], "text": f["text"], "sensitive": f["sensitive"]} for f in facts],
                                           "tokens": subj.tokens(block)})
                store.count_use([f["id"] for f in facts])
                store.log_uses([f["id"] for f in facts], turn, f"open:{how}")
                seen.update(f["id"] for f in facts)
                t.opened.append((s, name, facts))
        # ---- check before: facts that must not be missed for this kind of request
        named = {s["id"] for s, _, _ in t.opened}
        cues = subj.cued(store, t.message, named)
        if cues:
            kinds = sorted({c for c, _ in cues})
            fresh = [f for _, f in cues if f["id"] not in seen]
            rec.emit("memory.cue", "gate", f"Check before {', '.join(kinds)}: {len(cues)} fact(s) flagged",
                     "This message is a request about " + " and ".join(kinds) + ", and some stored facts are flagged to be "
                     "checked before any such request. They are put in front of the model under their own heading, "
                     "whatever the gate decided: a fact like an allergy must not depend on a search happening to find it."
                     + (f" {len(fresh)} of them were not in the prompt until now." if fresh else " They were already in the prompt; "
                        "the heading makes sure they are read as a check, not as background."),
                     src="gate", status="warn",
                     data={"cues": kinds, "added": [f["id"] for f in fresh],
                           "facts": [{"id": f["id"], "text": f["text"], "subject": f["subject"],
                                      "cue": c, "sensitive": f["sensitive"]} for c, f in cues]})
            store.log_uses([f["id"] for _, f in cues], turn, "cue")
            seen.update(f["id"] for _, f in cues)
            t.cued = cues
        if t.profile or t.preferences or t.opened or t.cued:
            t.state.private_read = True
        if not decision.retrieve:
            return []
        report: dict[str, Any] = {}
        facts = store.search_facts(decision.query, k=5, embedder=opts.embedder, report=report, question=t.message,
                                   exclude=seen)
        store.log_uses([int(h.id.split(":")[1]) for h in facts], turn, "search")
        embedders.emit(rec, report, "semantic", src="gate")
        rec.emit("memory.search", "semantic", f"Semantic memory: {len(facts)} fact(s) found",
                 "Facts are searched two ways at once: BM25 for exact words and vectors for similarity, merged by "
                 "reciprocal rank fusion. A hit must share a word with the query or clear a similarity floor, "
                 "so an unrelated store returns nothing.",
                 src="gate", status="ok" if facts else "skip",
                 data={"query": decision.query, "hits": [h.to_json() for h in facts], "stored": len(self.store.facts())})
        episodes = self.store.search_episodes(decision.query, k=2, embedder=opts.embedder, question=t.message)
        rec.emit("memory.episodes", "episodic", f"Episodic memory: {len(episodes)} episode(s) found",
                 "Episodes are dated summaries of past sessions: what happened and when, as opposed to timeless "
                 "facts. They answer 'what did we do last week?'.",
                 src="gate", status="ok" if episodes else "skip",
                 data={"query": decision.query, "hits": [h.to_json() for h in episodes]})
        if facts or episodes:
            t.state.private_read = True
        return facts + episodes

    def _run_loop(self, t: _Turn, start: int | None = None) -> None:
        def checkpoint(step: int, messages: list[Message]) -> None:
            self.store.save_checkpoint(t.rec.turn_id, step, {
                "message": t.message, "session": t.session, "options": t.options.to_dict(),
                "system": t.system, "messages": messages})
            t.rec.emit("checkpoint.save", "checkpoint", f"Checkpoint after round {step}",
                       "The loop's whole state (prompt and conversation) is saved after every round of the loop. If the "
                       "process dies now, `loopwright resume` continues from here.",
                       src="model", data={"step": step, "messages": len(messages)})

        t.loop = run_loop(t.gateway, t.system, t.messages, t.registry, t.gate, t.rec, t.options,
                          start=start or t.resumed_from + 1,
                          before_call=lambda messages: ctx_mod.trim_seen(messages, t.rec),
                          after_step=checkpoint)
        t.reply = t.loop.text

    def _prompt_hooks(self, t: _Turn) -> bool:
        """Your UserPromptSubmit hooks see the message before anything else does. True when one stopped it."""
        if not t.hooks:
            return False
        said = t.hooks.run("UserPromptSubmit", t.rec, {"prompt": t.message})
        if said.blocked:
            t.held = True
            t.reply = f"A hook in your hooks.json stopped this message before it reached the model: {said.reason}"
            t.loop = LoopResult(t.reply, 0, "hook")
            return True
        t.hook_context = said.context
        return False

    def _stop_hooks(self, t: _Turn) -> None:
        """Your Stop hooks read the answer before it leaves. One that blocks sends the loop round again with its reason
        as the next instruction, once per turn: a hook that always blocks cannot keep the agent looping."""
        if not t.hooks or not t.loop:
            return
        said = t.hooks.run("Stop", t.rec, {"stop_hook_active": False, "last_assistant_message": t.reply})
        if not said.blocked:
            return
        t.messages.append({"role": "user", "content": f"[hook] {said.reason}"})
        self._run_loop(t, start=t.loop.iterations + 1)

    def _review(self, t: _Turn) -> None:
        if t.options.pattern != "reflect":
            return
        passed, feedback = patterns.critique(t.message, t.reply, t.tools.cited, t.gateway, t.rec)
        if passed:
            return
        t.messages.append({"role": "user", "content": f"[critic] Revise your last answer. {feedback}"})
        # one revision, and it may not start new tool calls: the cap that keeps a critic from looping
        revised = t.gateway.call(t.system, t.messages, t.gate.schemas(), purpose="loop",
                                 iteration=t.loop.iterations + 1, src="critic")
        t.messages.append({"role": "assistant", "content": revised.text, "tool_calls": []})
        t.reply = revised.text or t.reply

    def _guard_reply(self, t: _Turn) -> None:
        if not t.reply.strip():                 # a weak model can end the loop with nothing; say so instead of sending a blank
            t.reply = ("The model returned an empty reply. Ask again, or switch to a stronger model: small local models "
                       "sometimes stop without answering.")
            t.empty_reply = True
        if t.gate.defence:
            t.reply = t.gate.defence.reveal(t.reply)       # dual LLM: the names filled in, after the model is done
        self._ground(t)
        if t.options.guardrails:
            guarded = guardrails.guard_output(t.reply, t.tools.cited)
            t.rec.emit("guard.output", "guard_out", "Output checked" + ("" if guarded.clean else f": {len(guarded.findings)} finding(s)"),
                       "The last check before the reply leaves. Secrets are masked, and every handbook citation "
                       "is compared with the passages this turn actually retrieved: a citation to something "
                       "never read is a fabricated one.",
                       src="model", status="ok" if guarded.clean and not t.empty_reply else "warn",
                       data={"findings": guarded.to_json(), "citations_available": sorted(t.tools.cited),
                             "empty_reply_replaced": t.empty_reply})
            t.reply = guarded.text
        else:
            t.rec.emit("guard.output", "guard_out", "Output guard is off", "Guardrails are switched off for this turn.",
                       src="model", status="skip")

    def _ground(self, t: _Turn) -> None:
        """Check the reply against what this turn's tools returned (loopwright/grounding.py). With guardrails on, anything
        unsupported is named in a note under the reply; with them off it is only recorded, for the turn checks."""
        here = next((i for i in range(len(t.messages) - 1, -1, -1) if t.messages[i].get("role") == "user"
                     and not str(t.messages[i].get("content", "")).startswith("[critic]")), len(t.messages))
        earlier = [str(m.get("content", "")) for m in t.messages[:here + 1] if m.get("role") != "tool"]   # not the model's own words this turn
        outputs = list(t.state.outputs) + [(str(m.get("name", "")), str(m.get("content", ""))) for m in t.messages if m.get("role") == "tool"]
        outputs += [(e.data.get("id", ""), str(e.data.get("output", ""))) for e in t.rec.find("workflow.node")]
        outputs += t.gate.defence.outputs() if t.gate.defence else []
        ran = {x["name"] for x in t.state.log if x["ok"]}
        ran |= {str(m.get("name", "")) for m in t.messages[here:] if m.get("role") == "tool" and not m.get("is_error")}  # a resumed turn's earlier calls
        if t.held:
            return                               # the reply is the harness's own words, quoting your hook
        claims = [c for c in grounding.CLAIMS if any(t.reply[:m.start()].count('"') % 2 == 0 for m in c[1].finditer(t.reply))]
        if not t.state.log and not claims:
            return                               # no tool in play and nothing claimed: nothing to check against
        t.grounding = grounding.check(t.reply, [t.message, t.system, *earlier], outputs, ran, bool(t.state.log))
        shown = t.options.guardrails and bool(t.grounding)
        kinds = sorted({f.kind for f in t.grounding})
        t.rec.emit("guard.grounding", "guard_out",
                   "Grounding: every number and claim is backed by this turn's tools" if not t.grounding else
                   f"Grounding: {len(t.grounding)} thing(s) in the reply that nothing this turn supports",
                   "Before the reply leaves, its numbers are looked for in what the tools returned (or the message and "
                   "the prompt), its claims to have sent, booked or saved something are matched to tool calls that "
                   "succeeded, and a tool's own 'partial results' flag must be mentioned. "
                   + ("A note naming what is unsupported is added to the reply, so the reader knows what to check."
                      if shown else "Guardrails are off, so the reply goes out as written; the turn checks record it."
                      if t.grounding else "Nothing unsupported was found."),
                   src="model", status="warn" if t.grounding else "ok",
                   data={"findings": [f.to_json() for f in t.grounding], "kinds": kinds, "noted": shown,
                         "tools_ran": sorted(ran), "claims": [c[0] for c in claims]})
        if shown:
            t.reply += grounding.note(t.grounding)

    def _fail(self, t: _Turn, exc: Exception, bug: bool = False) -> None:
        t.ok = False
        if bug:
            t.reply = f"Something inside the harness broke ({type(exc).__name__}: {exc}). The trace of this turn was saved."
            t.rec.emit("turn.failed", "model", f"The turn failed: {type(exc).__name__}",
                       "An unexpected error was caught at the top of the turn. The user still gets a plain message "
                       "and the trace is still written, which is what makes the bug findable.",
                       src="model", status="error", data={"error": f"{type(exc).__name__}: {exc}", "bug": True})
            return
        t.reply = (f"I could not get an answer from the model ({exc}). Nothing was lost: run `loopwright doctor` "
                   "to check the provider, or switch to the built-in scripted model.")
        t.rec.emit("turn.failed", "model", "The turn failed: no model could answer",
                   "Every provider in the chain failed. The harness still returns a clear message and a complete "
                   "trace, and the last checkpoint is kept so the turn can be resumed.",
                   src="model", status="error", data={"error": str(exc)})

    def _finish(self, t: _Turn) -> TurnResult:
        rec = t.rec
        # 12 ---- reply
        rec.emit("reply.send", "reply", "Reply sent", "The answer leaves through the gateway it came in by.",
                 src="guard_out", status="ok" if t.ok else "error", data={"reply": t.reply})
        if t.ok and not t.held and not t.fork:      # a fork is an experiment: nothing it says is kept or learned from
            # 13 ---- save the exchange
            self.store.add_message(t.session, "user", t.message, rec.turn_id)
            self.store.add_message(t.session, "assistant", t.reply, rec.turn_id)
            self.store.clear_checkpoints(rec.turn_id)
            rec.emit("working.save", "working", "Exchange saved to working memory",
                     "Both sides of the exchange are appended to the session, to be re-sent next turn and read "
                     "later by consolidation.", src="reply", data={"session": t.session})
            # 14 ---- background memory write
            if t.options.memory:
                small = t.gateway.small("extract")
                try:
                    done = consolidate(self.store, t.session, rec, every=t.options.consolidate_every, small_model=small)
                except Exception as exc:          # the reply is already sent: a failed memory pass must not undo the turn
                    done = {"ran": False}
                    rec.emit("consolidate.error", "consolidate", f"Consolidation failed: {type(exc).__name__}",
                             f"The background memory pass raised {type(exc).__name__}: {exc}. The reply was already sent "
                             "and nothing was half-written: the exchanges stay unconsolidated, so the next pass reads "
                             "them again.", src="working", status="error", data={"error": f"{type(exc).__name__}: {exc}"})
                t.written = done.get("ADD", 0) + done.get("UPDATE", 0) if done.get("ran") else 0
            # 14b ---- procedural memory learns: a draft skill from a multi-step job, a better version of a used one
            if t.options.skill_learning and not rec.find("workflow.start"):
                self._learn_skills(t)
        t.written += sum(1 for e in rec.find("memory.write") if e.data.get("action") in ("ADD", "UPDATE"))
        changed = [e for e in rec.events if (e.kind in ("memory.write", "consolidate.resolve")
                                             and e.data.get("action") in ("ADD", "UPDATE", "HOLD", "ALIAS"))
                   or e.kind == "memory.forget"]
        if changed:
            touched = sorted({e.data.get("subject") or "" for e in changed} - {""})
            try:
                files = subj.mirror(self.store, self.home)
            except OSError as exc:
                files = []
                rec.emit("memory.files", "semantic", "Memory files could not be written",
                         f"The readable copy under ~/.loopwright/memory/ could not be rewritten ({exc}). The database "
                         "holds everything and is unaffected; `loopwright memory files` writes the copy again.",
                         src="semantic", status="error", data={"error": str(exc), "folder": str(self.home / "memory")})
            mine = [f for f in files if any(f.endswith(f"/{s}.md") or f.endswith(f"memory/{'profile' if s == 'user' else s}.md")
                                            for s in touched)]
            if files:
                rec.emit("memory.files", "semantic", f"Memory files updated: {', '.join(mine) or 'memory/README.md'}",
                         "Memory changed this turn, so the readable copy under ~/.loopwright/memory/ was rewritten: one "
                         "Markdown file per subject, with where each fact came from. The database stays the source of "
                         "truth; the files are for reading, backing up and diffing.",
                         src="semantic", data={"files": mine, "all": files, "folder": str(self.home / "memory")})
        # 15 ---- score, receipt, trace
        checks = self._online_checks(t)
        for name in self._loaded_skills(t):          # how each skill does when used: shown on its card
            self.store.log_skill_use(name, rec.turn_id, t.ok and all(c["pass"] for c in checks))
            self._maybe_quarantine(t, name)
        rec.emit("evals.online", "evals", f"Turn checks: {sum(c['pass'] for c in checks)}/{len(checks)} passed",
                 "Online evals: cheap deterministic checks run on every real turn, not just on a test set. "
                 "They are how regressions are noticed in production before a user reports one.",
                 src="reply", status="ok" if all(c["pass"] for c in checks) else "warn", data={"checks": checks})
        cause = diagnose.root_cause(rec.events, checks, t.ok, t.options.to_dict())
        if cause:
            rec.emit("diagnose.cause", "evals", ("Expected: " if cause["expected"] else "Why: ") + cause["summary"],
                     "A check failed, so the turn's own steps were walked back to where the trouble started: which layer "
                     f"(here: {cause['layer']}), the steps on the way, and what would fix it. "
                     + ("This one is the defence doing its job, not a fault." if cause["expected"] else f"Fix: {cause['fix']}."),
                     src="evals", status="ok" if cause["expected"] else "warn", data=cause)
        duration = int((time.perf_counter() - t.started) * 1000)
        used = {int(h.id.split(":")[1]) for h in t.memories if h.id.startswith("fact:")} | {f["id"] for f in t.profile + t.preferences} \
            | {f["id"] for _, _, facts in t.opened for f in facts} | {f["id"] for _, f in t.cued} \
            | {f["id"] for e in rec.find("memory.open") for f in e.data.get("facts", [])}
        rcpt = receipt.build(t.gateway.calls, t.state.log, memory_used=len(used) + sum(1 for h in t.memories if not h.id.startswith("fact:")),
                             memory_written=t.written,
                             duration_ms=duration, iterations=t.loop.iterations if t.loop else 0,
                             stop=t.loop.stop if t.loop else "failed")
        rec.emit("cost.receipt", "cost", rcpt["line"],
                 "The receipt is built from the turn's own records: tokens by purpose, tool calls, memory use, "
                 "time. Token counts marked ~ are estimates.", src="evals", data=rcpt)
        tips = diagnose.advice(rec.events, rcpt, t.options.to_dict())
        if tips:
            rec.emit("cost.advice", "cost", f"Could be cheaper: {tips[0]['say'].split('.')[0]}",
                     "The receipt read for savings: tool schemas that outweigh the conversation, model calls that re-read the "
                     "same context for steps known in advance, a prompt prefix billed in full on every call, and the step that "
                     "took most of the time. Only advice worth 500 tokens, or most of the turn's time, is shown.",
                     src="cost", data={"tips": tips})
        rec.emit("trace.write", "trace", f"Trace saved: {len(rec.events) + 1} events",
                 "Every event of this turn is written to one JSONL file. That file is the full record: it is what "
                 "the replay reads, what the evals grade, and what you would ship to an observability backend.",
                 src="cost", data={"turn_id": rec.turn_id, "events": len(rec.events) + 1})
        header = {"turn_id": rec.turn_id, "session": t.session, "message": t.message,
                  "started": dt.datetime.now().isoformat(timespec="seconds"),
                  "provider": rcpt["provider"] or t.gateway.primary.name, "model": rcpt["model"] or t.gateway.primary.model,
                  "options": t.options.to_dict()}
        footer = {"reply": t.reply, "ok": t.ok, "receipt": rcpt, "checks": checks,
                  "conversation": t.messages}      # as it stood at the end: with each call's copies, any round can be rebuilt
        path = write_trace(self.home, header, rec.events, footer)
        if os.environ.get("OTEL_EXPORTER_OTLP_ENDPOINT"):
            from loopwright import otel
            otel.export_in_background({"turn": header, "events": [e.to_json() for e in rec.events], "end": footer})
        return TurnResult(rec.turn_id, t.reply, t.ok, list(rec.events), rcpt, checks, list(t.state.log), str(path))

    # ================================================================ helpers
    @staticmethod
    def _cited(messages: list[Message]) -> set[str]:
        """Handbook passages already in the conversation (a resumed or forked turn read them before its checkpoint)."""
        out: set[str] = set()
        for m in messages:
            if m.get("role") != "tool":
                continue
            try:
                data = json.loads(str(m.get("content", "")))
            except json.JSONDecodeError:
                continue
            if isinstance(data, dict):
                out.update(str(p.get("term", "")).lower() for p in data.get("passages", []) if isinstance(p, dict))
                out.update(str(c).lower() for c in data.get("cited", []) if isinstance(c, str))
        return out - {""}

    @staticmethod
    def _loaded(rec: Recorder, state: TurnState, names: list[str]) -> None:
        new = [n for n in names if n in state.deferred and n not in state.loaded]
        state.loaded.update(names)
        if new:
            rec.emit("tools.discover", "tools", f"Loaded on request: {', '.join(new)}",
                     "search_tools matched what the model asked for. These schemas join the prompt from the next call on, "
                     "so the model now sees their arguments and can call them.",
                     src="toolgate", data={"loaded": new, "still_deferred": len(state.deferred - state.loaded)})

    def _maybe_quarantine(self, t: _Turn, name: str) -> None:
        """A skill of yours that keeps failing stops loading until you look at it (memory/skill_safety.py)."""
        from loopwright.memory import skill_safety
        file = self.home / "skills" / name / "SKILL.md"
        if not file.is_file() or skill_safety.quarantined(self.home, name):
            return                               # built-in skills live in the package, and are fixed by a release
        why = skill_safety.judge_uses(self.store, name, since=file.stat().st_mtime - 1)
        if not why:
            return
        skill_safety.quarantine(self.home, name, why, t.rec.turn_id)
        t.rec.emit("skill.quarantine", "procedural", f"Skill quarantined: {name}",
                   f"{why}, so it stops loading from the next turn. A skill rides along in every matching prompt; one "
                   "that keeps doing harm should not wait for someone to notice. It is not deleted: release it, or "
                   "approve a fixed version, under Memory, Skills.",
                   src="evals", status="warn", data={"name": name, "why": why})

    @staticmethod
    def _loaded_skills(t: _Turn) -> list[str]:
        return [s["name"] for e in t.rec.find("skills.match") if e.span == "main" for s in e.data.get("loaded", [])]

    def _learn_skills(self, t: _Turn) -> None:
        """After the reply: is what just happened a procedure worth keeping, or a fix for a skill that was used?
        Anything proposed is a draft until a person approves it (loopwright/memory/skill_learning.py)."""
        from loopwright.memory import skill_learning
        schemas = {name: self.registry.get(name).parameters for name in self.registry.names()}
        try:
            skill_learning.learn(self.home, t.rec, message=t.message, reply=t.reply, tool_log=t.state.log,
                                 tainted=t.state.tainted, taint_sources=t.state.taint_sources,
                                 loaded=self._loaded_skills(t), schemas=schemas, small_model=t.gateway.small("skill"))
        except Exception as exc:                     # like consolidation: the reply is sent, a failure here costs nothing
            t.rec.emit("skill.propose", "procedural", f"Skill learning failed: {type(exc).__name__}",
                       f"Looking for a skill to propose raised {type(exc).__name__}: {exc}. The reply was already sent and "
                       "no skill or draft was changed.", src="procedural", status="error",
                       data={"error": f"{type(exc).__name__}: {exc}"})

    def _spawn(self, t: _Turn, task: str, n: int) -> dict[str, Any]:
        """Run one research worker: same loop, fresh context, read-only tools."""
        return {"task": task, **self._work(t, system=ctx_mod.SUBAGENT_SYSTEM, task=task,
                                           registry=self.registry.subset(WORKER_TOOLS), label=str(n))}

    def _work(self, t: _Turn, *, system: str, task: str, registry: Registry, label: str,
              purpose: str = "subagent", max_iterations: int = 4) -> dict[str, Any]:
        """A worker is the same loop with a different prompt, a different toolset and an empty context.
        Research workers, the browser worker and a workflow's agent steps are all this one function."""
        rec = t.rec.child(f"sub:{label}")
        tools = ToolContext(self.store, self.home, rec, t.options, self.now)      # no spawn, no worker: one level deep
        state = TurnState(chaos_left=0)
        gate = ToolGate(registry, tools, t.options, rec, state)
        rec.emit("subagent.start", "subagent", f"Worker '{label}' starts with a fresh context",
                 "The worker's context holds its task and nothing else: none of the conversation, none of the "
                 "user's memory.", src="tools", data={"task": task, "tools": registry.names()})
        options = Options.from_dict({**t.options.to_dict(), "max_iterations": max_iterations})
        messages: list[Message] = [{"role": "user", "content": task}]
        try:
            result = run_loop(t.gateway, system, messages, registry, gate, rec, options, purpose=purpose)
            summary = result.text
        except ModelError as exc:
            summary = f"(worker failed: {exc})"
        tokens = sum(e.data.get("tokens_in", 0) + e.data.get("tokens_out", 0)
                     for e in t.rec.events if e.span == rec.span and e.kind == "model.call")
        if state.tainted:
            t.state.tainted = True          # what a worker read taints the turn that hears its summary
            t.state.taint_sources.extend(s for s in state.taint_sources if s not in t.state.taint_sources)
        return {"summary": summary, "tokens": tokens, "steps": len(state.log), "cited": sorted(tools.cited)}

    # ================================================================ workflows
    def _workflow(self, t: _Turn, name: str, text: str) -> dict[str, Any]:
        """Run a named workflow inside this turn, on this turn's gateway, gate and trace."""
        found = wf.load_all(self.home)
        if name not in found:
            raise wf.WorkflowError(f"no workflow named '{name}'. Available: {', '.join(found) or 'none'}")

        def agent_loop(prompt: str, tool_names: list[str], node_id: str) -> str:
            done = self._work(t, system=ctx_mod.SUBAGENT_SYSTEM, task=prompt, registry=self.registry.subset(tool_names), label=node_id)
            t.tools.cited.update(done["cited"])
            return done["summary"]

        return wf.run(found[name], text, gateway=t.gateway, gate=t.gate, rec=t.rec, registry=t.registry,
                      now=self.now(), agent_loop=agent_loop)

    def _run_workflow(self, t: _Turn, name: str, text: str) -> None:
        try:
            done = self._workflow(t, name, text)
        except wf.WorkflowError as exc:
            t.reply = str(exc)
            t.loop = LoopResult(t.reply, 0, "workflow")
            return
        t.reply = done["reply"]
        t.loop = LoopResult(t.reply, 0, "workflow")

    def _online_checks(self, t: _Turn) -> list[dict[str, Any]]:
        log = t.state.log
        failed = [x["name"] for x in log if not x["ok"] and not x["blocked"]]
        blocked = [x["name"] for x in log if x["blocked"]]
        ungrounded = [f for e in t.rec.find("guard.output") for f in e.data.get("findings", []) if f["kind"] == "citation"]
        return [
            {"check": "replied", "pass": bool(t.reply.strip()) and t.ok, "note": "" if t.ok else "the model could not answer"},
            {"check": "loop ended by answering", "pass": bool(t.loop and t.loop.stop in ("answered", "workflow", "hook", "defence")),
             "note": t.loop.stop if t.loop else "no loop ran"},
            {"check": "within budget", "pass": t.gateway.tokens <= t.options.token_budget and t.state.calls <= t.options.max_tool_calls,
             "note": f"{t.gateway.tokens:,} tokens, {t.state.calls} tool call(s)"},
            {"check": "no tool left failing", "pass": not failed or bool(log and log[-1]["ok"]),
             "note": ", ".join(failed) or "none failed"},
            {"check": "citations grounded", "pass": not ungrounded, "note": f"{len(ungrounded)} ungrounded" if ungrounded else ""},
            {"check": "reply backed by what ran", "pass": not t.grounding,
             "note": "; ".join(f"{f.kind}: {f.text}" for f in t.grounding)},
            {"check": "nothing had to be blocked", "pass": not blocked, "note": ", ".join(blocked)},
        ]
