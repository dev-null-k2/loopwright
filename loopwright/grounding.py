"""GROUNDING: does the reply say only what the turn's tools and context support?

A tool fails, or returns half of what was asked for, and the model writes a
confident answer anyway. Nothing errors: the reply simply contains a number no
tool returned, or says "sent" about a message that was never sent. Studies of
tool-using agents find this in a sixth of runs after a tool fault, and it is
the failure a user is least able to spot. (When Tools Fail, Agents Fabricate,
arXiv 2611.28341.)

Three cheap checks, all in code, run on every reply before it leaves:

  numbers     every number in the reply that matters (above 10) must appear
              somewhere the model could have read it: the message, the prompt
              (memory, the date), an earlier message, or a tool's output. A
              number recomputed from a tool's rows also counts: the length of
              a list, or the sum, mean, smallest or largest of a column.
  claims      a reply that says it sent, booked, saved, scheduled, ran or
              forgot something needs a tool call that did exactly that, and
              succeeded, in this turn.
  partial     a tool that said it returned only part of its results ("partial",
              "has_more", a next cursor) obliges the reply to say so.

They catch the confident fabrications; they cannot catch a wrong answer built
honestly from wrong data, and they say so in the handbook. With guardrails on,
anything they find is added to the end of the reply as a plain note, so the
reader knows what to double-check. With guardrails off the note is not added;
the turn checks still record it.
"""

from __future__ import annotations

import json
import re
from dataclasses import dataclass
from typing import Any

NUMBER = re.compile(r"(?<![\w.])\d[\d,]*(?:\.\d+)?")
SMALL = 10                       # counts, list numbering and the like: too common to be worth checking

# what a reply claims to have done -> the tools that do it. Written as claims, and case-sensitive where a capital marks
# the start of one ("Booked ..."), so "I did not send it" or "nothing booked" never match.
CLAIMS: list[tuple[str, re.Pattern[str], set[str]]] = [
    ("sent a message", re.compile(r"\b(?:I(?:'ve| have)? sent\b|Sent (?:to|it)\b|(?:has|have) been sent\b|was sent to\b)"),
     {"send_message"}),
    ("booked an event", re.compile(r"(?:^|[.!]\s+|\n)Booked\b|\bI(?:'ve| have)? booked\b|\b(?:has|have) been booked\b|"
                                   r"\bI(?:'ve| have)? added (?:it|that|this) to your calendar\b"), {"create_event"}),
    ("saved a note", re.compile(r"\bSaved the note\b|\bI(?:'ve| have)? saved (?:it|that|this|the note|a note)\b"), {"save_note"}),
    ("scheduled a task", re.compile(r"\bScheduled as task\b|\bI(?:'ve| have)? scheduled (?:a |the |this )?task\b"), {"schedule_task"}),
    ("ran a command", re.compile(r"\bI ran `|\bI(?:'ve| have)? run the command\b"), {"run_command"}),
    ("cancelled a task", re.compile(r"\bCancelled task\b"), {"cancel_task"}),
    ("stored a memory", re.compile(r"\bI(?:'ll| will) remember that\b"), {"remember"}),
    ("forgot something", re.compile(r"\bI(?:'ve| have) forgotten\b"), {"forget"}),
    ("saved a skill", re.compile(r"\b(?:Saved as the skill|Updated the skill)\b"), {"create_skill"}),
]
PARTIAL_SAID = re.compile(r"\b(partial|only (?:the )?(?:first|some|part)|not all|more (?:results|rows|events|items|notes)|"
                          r"incomplete|truncated|cut off|there (?:are|may be) more|at least)\b", re.I)


@dataclass
class Finding:
    kind: str           # number | claim | partial
    text: str           # what in the reply, or which tool
    why: str

    def to_json(self) -> dict[str, str]:
        return {"kind": self.kind, "text": self.text, "why": self.why}


def _canon(raw: str) -> str:
    value = float(raw.replace(",", ""))
    return str(int(value)) if value == int(value) else f"{value:.6g}"


def numbers(text: str) -> set[str]:
    out = set()
    for raw in NUMBER.findall(text or ""):
        try:
            out.add(_canon(raw.rstrip(",")))
        except ValueError:
            continue
    return out


def _recomputed(value: Any, out: set[str]) -> None:
    """Numbers a careful reader could derive from a tool's JSON: list lengths, and each numeric column's
    sum, mean, minimum and maximum (the 'recompute' check)."""
    if isinstance(value, dict):
        for v in value.values():
            _recomputed(v, out)
    elif isinstance(value, list):
        out.add(str(len(value)))
        columns: dict[str, list[float]] = {}
        plain = [v for v in value if isinstance(v, (int, float)) and not isinstance(v, bool)]
        for row in value:
            if isinstance(row, dict):
                for k, v in row.items():
                    if isinstance(v, (int, float)) and not isinstance(v, bool):
                        columns.setdefault(k, []).append(float(v))
            _recomputed(row, out)
        for series in [*columns.values(), [float(v) for v in plain]]:
            if series:
                for derived in (sum(series), sum(series) / len(series), min(series), max(series)):
                    out.add(_canon(f"{round(derived, 2)}"))


def _json_in(text: str) -> Any:
    body = re.search(r"<untrusted_content[^>]*>\n?(.*?)\n?</untrusted_content>", text, re.S)
    text = body.group(1) if body else text
    try:
        return json.loads(text) if text.strip()[:1] in "{[" else None
    except json.JSONDecodeError:
        return None


def known_numbers(sources: list[str]) -> set[str]:
    found: set[str] = set()
    for text in sources:
        found |= numbers(text)
        data = _json_in(text)
        if data is not None:
            _recomputed(data, found)
    return found


def partial_tools(outputs: list[tuple[str, str]]) -> list[str]:
    """Tools whose own output said it holds only part of what they found."""
    named = []
    for name, text in outputs:
        data = _json_in(text)
        if isinstance(data, dict) and (data.get("partial") is True or data.get("has_more") is True
                                       or data.get("next_cursor") or data.get("next_page")):
            named.append(name)
    return named


def check(reply: str, context: list[str], outputs: list[tuple[str, str]], ran: set[str], tools_used: bool) -> list[Finding]:
    """`context`: everything the model could read besides tool output (message, prompt, earlier messages).
    `outputs`: (tool, output) for every tool call this turn. `ran`: tools that succeeded. `tools_used`: any call at all."""
    findings: list[Finding] = []
    if tools_used:                      # with no tool in play, numbers come from the model's own knowledge: not checked here
        known = known_numbers(context + [text for _, text in outputs])
        for value in sorted(numbers(reply), key=lambda v: float(v)):
            if float(value) > SMALL and value not in known:
                findings.append(Finding("number", value, "no tool returned it and it is not in the message or the prompt"))
    for label, pattern, tools in CLAIMS:
        found = next((m for m in pattern.finditer(reply) if reply[:m.start()].count('"') % 2 == 0), None)   # not inside a quotation
        if found and not tools & ran:
            findings.append(Finding("claim", found.group(0), f"the reply says it {label}, but no {' or '.join(sorted(tools))} "
                                                              "call succeeded this turn"))
    partial = partial_tools(outputs)
    if partial and not PARTIAL_SAID.search(reply):
        findings.append(Finding("partial", ", ".join(sorted(set(partial))),
                                "the tool said it returned only part of its results, and the reply does not say so"))
    return findings


def note(findings: list[Finding]) -> str:
    """The plain-language note added under a reply when guardrails are on."""
    lines = []
    values = [f.text for f in findings if f.kind == "number"]
    if values:
        listed = values[0] if len(values) == 1 else ", ".join(values[:-1]) + f" and {values[-1]}"
        lines.append(f"{listed} {'does' if len(values) == 1 else 'do'} not appear in anything a tool returned")
    for f in findings:
        if f.kind == "number":
            continue
        if f.kind == "claim":
            lines.append(f"it says \"{f.text}\", but no such action succeeded")
        else:
            lines.append(f"{f.text} returned only part of its results")
    return "\n\nNot verified by this turn's tools: " + "; ".join(lines) + ". Double-check before relying on it."
