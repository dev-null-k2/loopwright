"""SKILL LEARNING: the agent writes and improves its own procedures, and you approve them.

After a turn that took several different tools to finish a job, the harness asks one question: is this a
procedure worth keeping? If so it writes a SKILL.md from what just happened (the steps, in order, with
the arguments used as an example) and leaves it as a DRAFT. Nothing is loaded until you approve it in
Memory, Skills, where you can edit it first.

Skills also get better with use. A draft revision of a skill is proposed when:

  a step failed and a different call fixed it   the fix is written into the skill as a "watch out" line
  the same steps ran but the skill did not load  the message's words are proposed as new triggers
  you marked a reply Bad and said why            your note is written into the skill that was used

With a real model connected the first draft is written by one model call; with the scripted model it is
written by rules from the trace. Either way the decision and the text are in the step's data.

Two limits are in code, not in the prompt:
  - a turn that read untrusted content (a web page, a search result, a file) never proposes a skill.
    A skill is text that rides along in every later matching prompt, so a skill learned from an
    injected page would make that injection permanent
  - nothing the agent writes here is live until a person approves it (AGENTS.md, rule 9)
"""

from __future__ import annotations

import json
import re
import time
from pathlib import Path
from typing import Any

from loopwright.events import Recorder
from loopwright.memory import skills as sk

# Tools that are bookkeeping, not steps of a procedure.
NOT_STEPS = {"remember", "recall", "open_memory", "forget", "create_skill", "clock", "list_tasks", "cancel_task"}
# How each tool reads as a step: (a word for the skill's name, a phrase for its description).
STEP = {
    "calculator": ("calculate", "work out the arithmetic exactly"),
    "save_note": ("save-note", "save the result as a note"),
    "search_notes": ("search-notes", "look through the saved notes"),
    "web_search": ("search-web", "search the web"),
    "fetch_url": ("read-page", "read the most useful page"),
    "browse_web": ("browse", "work through the site in a browser"),
    "create_event": ("book", "book it on the calendar"),
    "list_events": ("check-calendar", "check the calendar"),
    "send_message": ("draft-message", "draft a message for your approval"),
    "search_knowledge": ("look-up", "look it up in the handbook"),
    "delegate": ("delegate", "split the research between workers"),
    "read_file": ("read-file", "read the file"),
    "write_file": ("write-file", "write the file"),
    "run_command": ("run", "run the command"),
    "run_workflow": ("workflow", "run the workflow"),
    "schedule_task": ("schedule", "set up a scheduled task"),
}
GENERIC = frozenset("""what what's whats that this there their then than with from into about please could would
should will just also make give show tell need want like know have does here when where which while your
mine ours them they kind some more most much many over under again same each every other another today
tomorrow""".split())

SKILL_PROMPT = """An AI agent just finished a job by calling several tools in order. Write it up as a reusable skill: a
procedure the agent should follow the next time someone asks for the same KIND of thing (not these exact values).

The request: {message}

The tool calls, in order:
{calls}

The reply: {reply}

Reply with only this JSON on the last line:
{{"name": "<2-4 words, lowercase, hyphenated>", "description": "<one line: when to use it>",
  "triggers": ["<2 to 4 words or short phrases a user would say>"],
  "steps": ["<step 1, naming the tool to call and what to pass>", "<step 2>", "..."]}}"""

REFINE_PROMPT = """Here is a skill an AI agent follows, and a problem with how it went. Rewrite the skill's steps to fix the
problem. Keep everything that still applies. Reply with only the new steps, as a numbered list.

The skill ({name}):
{body}

What went wrong: {problem}"""


def _steps(tool_log: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """The successful calls that are steps of a procedure, in order."""
    return [c for c in tool_log if c.get("ok") and not c.get("blocked") and c["name"] not in NOT_STEPS]


def signature(tool_log: list[dict[str, Any]]) -> list[str]:
    seen: list[str] = []
    for call in _steps(tool_log):
        if call["name"] not in seen:
            seen.append(call["name"])
    return seen


def trigger_words(message: str, limit: int = 3) -> list[str]:
    """The request's own content words: what a user would say next time. Numbers, names and filler are left out."""
    from loopwright.memory.retrieval import STOPWORDS
    words: list[str] = []
    for m in re.finditer(r"[A-Za-z][A-Za-z'\-]{3,}", message):
        raw, low = m.group(0), m.group(0).lower().strip("'-")
        before = message[:m.start()].rstrip()
        if raw[0].isupper() and before and not before.endswith((".", "!", "?", ":")):
            continue                                   # a capitalised word mid-sentence is a name, not a kind of request
        if low in GENERIC or low in STOPWORDS or low in words or low.endswith("'s"):
            continue
        words.append(low)
    return words[:limit]


def _example(args: dict[str, Any]) -> str:
    text = json.dumps(args, ensure_ascii=False)
    return text if len(text) <= 160 else text[:157] + "..."


def draft_by_rules(message: str, tool_log: list[dict[str, Any]], schemas: dict[str, dict[str, Any]]) -> dict[str, Any]:
    tools = signature(tool_log)
    name = sk.slug("-then-".join(STEP.get(t, (t.replace("_", "-"), ""))[0] for t in tools)) or "learned-procedure"
    phrases = [STEP.get(t, ("", f"call {t}"))[1] for t in tools]
    description = (", then ".join(phrases)).capitalize() + "."
    first = {c["name"]: c for c in reversed(_steps(tool_log))}            # the first successful call of each tool
    lines = []
    for n, tool in enumerate(tools, 1):
        params = list((schemas.get(tool) or {}).get("properties", {}))
        what = f" with {', '.join(params)}" if params else ""
        lines.append(f"{n}. Call `{tool}`{what} ({STEP.get(tool, ('', ''))[1] or 'as before'}). Last time: `{_example(first[tool]['args'])}`.")
    lines.append(f"{len(tools) + 1}. Answer in a sentence or two: what was done, and the result.")
    body = (f"Learned from this request on {time.strftime('%Y-%m-%d')}: \"{message.strip()[:160]}\".\n"
            "Use the steps for any request of the same kind, with that request's own values.\n\n" + "\n".join(lines))
    triggers = trigger_words(message) or [STEP.get(t, (t, ""))[0].replace("-", " ") for t in tools][:2]
    return {"name": name, "description": description, "triggers": triggers, "body": body, "by": "rules"}


def draft_by_model(message: str, tool_log: list[dict[str, Any]], reply: str, small_model) -> dict[str, Any]:
    from loopwright.learn.coach import last_json
    calls = "\n".join(f"{i}. {c['name']}({_example(c['args'])})" for i, c in enumerate(_steps(tool_log), 1))
    out = last_json(small_model(SKILL_PROMPT.format(message=message[:600], calls=calls, reply=reply[:600])))
    steps = [str(s).strip() for s in out.get("steps", []) if str(s).strip()]
    if not out.get("name") or not out.get("description") or not steps:
        raise ValueError("the model's skill was missing a name, a description or steps")
    body = (f"Learned from this request on {time.strftime('%Y-%m-%d')}: \"{message.strip()[:160]}\".\n\n"
            + "\n".join(f"{i}. {re.sub(r'^[0-9]+[.)] *', '', s)}" for i, s in enumerate(steps, 1)))
    return {"name": sk.slug(str(out["name"])), "description": str(out["description"]).strip(),
            "triggers": [str(t).strip().lower() for t in out.get("triggers", []) if str(t).strip()][:4] or trigger_words(message),
            "body": body, "by": "model"}


def _lessons(tool_log: list[dict[str, Any]]) -> list[str]:
    """A call that failed or was refused, followed by a call to the same tool that worked: what to do instead."""
    out = []
    for i, call in enumerate(tool_log):
        if call.get("ok") and not call.get("blocked") or "declined" in str(call.get("output", "")):
            continue                                   # a person saying no is a decision, not a mistake to learn from
        fix = next((c for c in tool_log[i + 1:] if c["name"] == call["name"] and c.get("ok") and not c.get("blocked")), None)
        if fix and fix["args"] != call["args"]:
            why = re.sub(r"\s+", " ", str(call.get("output", "")))[:140]
            out.append(f"Watch out: `{call['name']}` {'refused' if call.get('blocked') else 'failed on'} "
                       f"`{_example(call['args'])}` ({why}). What worked: `{_example(fix['args'])}`.")
    return out


def _base(home: Path, name: str) -> tuple[sk.Skill | None, int, str]:
    """What a new revision builds on: a revision already waiting for you, if there is one (so two lessons in a row
    end up in one draft, not the second overwriting the first), otherwise the live skill.
    Returns (that skill, the version the draft will become, the changes already listed)."""
    live = sk.find_skill(home, name)
    waiting = next((d for d in sk.load_drafts(home) if d.name == name and d.meta.get("refines") == name), None)
    if waiting and live:
        return waiting, live.version + 1, waiting.meta.get("changes", "")
    return live, (live.version + 1 if live else 1), ""


def _joined(before: str, change: str) -> str:
    return f"{before}; {change}" if before else change


def scan_draft(rec: Recorder, name: str, body: str, tools: list[str], description: str) -> dict[str, Any]:
    """The write-time risk scan (memory/skill_safety.py), recorded as a step, on every draft the agent writes."""
    from loopwright.memory.skill_safety import risk_scan
    risk = risk_scan(body, tools, description)
    rec.emit("skill.scan", "procedural", f"Risk scan of {name}: " + ("nothing found" if risk["level"] == "none" else
             f"{len(risk['findings'])} finding(s), {risk['level']}"),
             "A skill rides along in every later matching prompt, so the draft is read for harm before anyone sees it: steps "
             "that act outside the conversation, lines telling the agent to skip a check, credentials, destructive commands, "
             "addresses data could go to. "
             + ("A high finding means approving it takes an explicit confirmation." if risk["level"] == "high" else
                "Medium findings are shown beside the draft." if risk["level"] == "medium" else ""),
             src="procedural", status="warn" if risk["level"] != "none" else "ok", data={"name": name, **risk})
    return risk


def learn(home: Path, rec: Recorder, *, message: str, reply: str, tool_log: list[dict[str, Any]], tainted: bool,
          taint_sources: list[str], loaded: list[str], schemas: dict[str, dict[str, Any]], small_model=None) -> list[dict[str, Any]]:
    """After a finished turn: propose a new skill, or a better version of one that was used. Returns what was proposed."""
    proposed: list[dict[str, Any]] = []
    live = {s.name: s for s in sk.load_skills(home)}
    drafts = {d.name: d for d in sk.load_drafts(home)}
    tools = signature(tool_log)

    # ---- a skill that was used, and stumbled: write the fix into it
    lessons = _lessons(tool_log)
    for name in loaded:
        if name not in live or tainted:
            continue
        skill, version, before = _base(home, name)
        new = [line for line in lessons if line not in skill.body]
        if not new:
            continue
        body = skill.body.rstrip() + "\n\n" + "\n".join(new)
        changes = _joined(before, f"adds {len(new)} lesson(s) from turn {rec.turn_id}: a call that failed and the call that fixed it")
        risk = scan_draft(rec, name, body, live[name].tools, skill.description)
        path = sk.save_draft(home, name, skill.description, skill.triggers, body,
                             {"refines": name, "source": "agent", "from_turn": rec.turn_id, "changes": changes,
                              "version": str(version), "tools": live[name].tools, "risk": risk["level"]})
        data = {"name": name, "refines": name, "version": version, "changes": changes, "added": new,
                "path": str(path), "from_turn": rec.turn_id}
        rec.emit("skill.refine", "procedural", f"Proposed version {version} of {name}",
                 f"The skill {name} was used and a step failed before another call fixed it. The fix is written into the "
                 "skill as a 'watch out' line, so the next run starts from what worked. It is a draft: nothing changes "
                 "until you approve it under Memory, Skills.", src="procedural", status="ok", data=data)
        proposed.append(data)

    if len(tools) < 2:
        return proposed                                # one tool is a call, not a procedure
    if tainted:
        rec.emit("skill.propose", "procedural", "No skill proposed: this turn read untrusted content",
                 f"This turn took {len(tools)} tools ({', '.join(tools)}), which is usually worth keeping as a skill. "
                 f"But it read untrusted content ({', '.join(taint_sources[:3]) or 'outside text'}), and a skill is text "
                 "that rides along in every later matching prompt: a skill learned here could carry an injected "
                 "instruction into all of them. So this rule is in code: tainted turns teach nothing.",
                 src="procedural", status="skip", data={"tools": tools, "tainted_by": taint_sources[:5]})
        return proposed
    if any(set(tools) <= set(live[n].tools) for n in loaded if n in live):
        return proposed                                # a skill already covers this and was used
    same = next((s for s in live.values() if s.tools == tools), None)
    if same:                                          # the steps are known, but this wording did not load them
        base, version, before = _base(home, same.name)
        extra = [w for w in trigger_words(message) if not base.matches(w) and w not in base.triggers]
        if extra:
            changes = _joined(before, f"adds the trigger word(s) {', '.join(extra)}: the same steps ran without the skill loading")
            path = sk.save_draft(home, same.name, base.description, [*base.triggers, *extra], base.body,
                                 {"refines": same.name, "source": "agent", "from_turn": rec.turn_id, "changes": changes,
                                  "version": str(version), "tools": same.tools})
            data = {"name": same.name, "refines": same.name, "version": version, "changes": changes,
                    "triggers": extra, "path": str(path), "from_turn": rec.turn_id}
            rec.emit("skill.refine", "procedural", f"Proposed new trigger words for {same.name}",
                     f"This turn ran the same steps as the skill {same.name} ({', '.join(tools)}), but nothing in the message "
                     f"loaded it. Adding {', '.join(extra)} as triggers would load it next time. A draft, waiting for you.",
                     src="procedural", data=data)
            proposed.append(data)
        return proposed
    waiting = next((d for d in drafts.values() if d.tools == tools and not d.meta.get("refines")), None)
    if waiting:                                        # already proposed, still waiting for an answer
        rec.emit("skill.propose", "procedural", f"No new skill: the draft {waiting.name} already covers these steps",
                 f"This turn ran {', '.join(tools)}, the same steps as the draft {waiting.name}, which is still waiting for "
                 "your OK under Memory, Skills. One draft per procedure: approve or discard it, and the next turn like "
                 "this one will load it or propose again.", src="procedural", status="skip",
                 data={"tools": tools, "draft": waiting.name})
        return proposed

    by_model_error = ""
    draft = None
    if small_model is not None:
        try:
            draft = draft_by_model(message, tool_log, reply, small_model)
        except Exception as exc:                       # a bad answer from the model falls back to the rules, and says so
            by_model_error = f"{type(exc).__name__}: {exc}"
    if draft is None:
        draft = draft_by_rules(message, tool_log, schemas)
    name = draft["name"]
    if name in live or name in drafts:
        name = sk.slug(f"{name}-{len([n for n in live if n.startswith(name)]) + 2}")
    risk = scan_draft(rec, name, draft["body"], tools, draft["description"])
    path = sk.save_draft(home, name, draft["description"], draft["triggers"], draft["body"],
                         {"source": "agent", "from_turn": rec.turn_id, "tools": tools, "version": "1", "risk": risk["level"]})
    data = {**draft, "name": name, "tools": tools, "path": str(path), "from_turn": rec.turn_id,
            **({"model_error": by_model_error} if by_model_error else {})}
    rec.emit("skill.propose", "procedural", f"Proposed a new skill: {name} (a draft)",
             f"This turn finished a job with {len(tools)} different tools in order ({', '.join(tools)}), which is a "
             f"procedure worth keeping. It was written up as the skill {name} by {'a model call' if draft['by'] == 'model' else 'rules, from the trace'}"
             + (" (the model's attempt failed, so rules wrote it)" if by_model_error else "")
             + ". It is a draft: it will not load on any turn until you approve it under Memory, Skills, where you can "
             "edit it first.", src="procedural", data=data)
    proposed.append(data)
    return proposed


def refine_from_feedback(home: Path, trace: dict[str, Any], note: str, small_model=None) -> list[dict[str, Any]]:
    """A reply you marked Bad, with a note, on a turn that used a skill: the note becomes a draft revision."""
    loaded = [s["name"] for e in trace["events"] if e["kind"] == "skills.match" and e.get("span", "main") == "main"
              for s in e["data"].get("loaded", [])]
    note = " ".join(str(note).split())[:400]
    out = []
    if not note:
        return out
    for name in dict.fromkeys(loaded):
        live = sk.find_skill(home, name)
        if not live:
            continue
        skill, version, before = _base(home, name)
        problem = f"the user marked the reply to \"{trace['turn'].get('message', '')[:200]}\" as bad and said: {note}"
        body, by = None, "rules"
        if small_model is not None:
            try:
                steps = small_model(REFINE_PROMPT.format(name=name, body=skill.body, problem=problem)).strip()
                if re.search(r"^\s*1[.)]", steps, re.M):
                    body, by = steps, "model"
            except Exception:
                body = None
        if body is None:
            body = skill.body.rstrip() + f"\n\nFrom your feedback on {time.strftime('%Y-%m-%d')}: {note}"
        changes = _joined(before, f"from your feedback on turn {trace['turn'].get('turn_id', '')}: {note[:120]}")
        path = sk.save_draft(home, name, skill.description, skill.triggers, body,
                             {"refines": name, "source": "agent", "from_turn": trace["turn"].get("turn_id", ""),
                              "changes": changes, "version": str(version), "tools": live.tools})
        out.append({"name": name, "version": version, "changes": changes, "by": by, "path": str(path)})
    return out
