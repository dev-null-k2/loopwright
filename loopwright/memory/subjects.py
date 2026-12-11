"""SUBJECTS: how long-term memory is organised, and how it reaches the prompt.

A pile of facts does not scale. Searching all of them on every turn is slow and
pulls in loosely related text; pasting all of them in is worse. So facts are
filed the way a person would file them, and each part of the filing reaches the
prompt in its own way:

  profile       who the user is            always in the prompt (it is small)
  preferences   how they want the agent    always in the prompt: it applies to
                to work                    every request ("reply in British English")
  people        one subject per person     opened when a message names them
  topics        travel, food, work setup   (or one of their other names),
  projects      the spring launch, a move  or when the model asks for one

Between the two sits THE INDEX: one line per subject, always in the prompt.
It costs a few dozen tokens and tells the model what exists, so the model can
open a subject the rules-based gate did not (`open_memory`). That is "pull, not
push": memory can grow without the prompt growing with it.

Four rules decide what is kept, and they are code, not prompt text:

  never stored      card numbers, ID numbers, passwords and PINs. Dropped,
                    whoever asks.
  sensitive         health, money, security hints, beliefs, identity. Kept when
                    the user asks in so many words; anything the agent picked up
                    on its own waits for the user's OK. Never in the always-on
                    profile or the index, so it is not in every prompt.
  waiting for OK    facts the user was not sure of ("Alex probably works at
                    Northwind") and private matters about other people.
  check before      a fact that must not be missed for one kind of request
                    (an allergy, before anything about food) is added to the
                    prompt whenever such a request comes in, even if the gate
                    skipped memory.

Each subject is also written out as a Markdown file under ~/.loopwright/memory/,
so the memory can be read, backed up and diffed like any other document.
"""

from __future__ import annotations

import re
import time
from pathlib import Path
from typing import Any

from loopwright.memory.store import Store
from loopwright.models.base import estimate_tokens

SECTIONS = {"profile": "You", "preferences": "You", "person": "People", "topic": "Topics", "project": "Projects"}
FOLDERS = {"person": "people", "topic": "topics", "project": "projects"}
GENERATED = "generated: by Loopwright from state.db. Change memory in the cockpit or in chat; this file is rewritten"
INDEX_LIMIT = 40             # subjects listed in the prompt; the rest are counted, and still found by name or search
ALWAYS_LIMIT = 12            # profile and preference facts kept in every prompt

# ---------------------------------------------------------------- what is never kept
NEVER: list[tuple[re.Pattern[str], str]] = [
    (re.compile(r"\b(?:\d[ -]?){13,19}\b"), "a card or account number"),
    (re.compile(r"\b\d{3}-\d{2}-\d{4}\b"), "a government ID number"),
    (re.compile(r"\b(?:passport|social security|ssn|national insurance|driver'?s licen[cs]e|tax id)\b[^.\n]{0,20}?\b[A-Z0-9]{6,}\b", re.I),
     "a government ID number"),
    (re.compile(r"\b(?:password|passcode|pin|pin code|cvv|security code)\s*(?:is|:|=)\s*\S+", re.I), "a password or PIN"),
    (re.compile(r"\b(?:iban|routing number|account number|sort code)\b", re.I), "a bank account number"),
    (re.compile(r"\b(?:credit|debit)?\s*card (?:number|no\.?)\b", re.I), "a card number"),
    (re.compile(r"\[redacted[^\]]*\]", re.I), "a secret the input guard already masked"),
]

# ---------------------------------------------------------------- what is sensitive
SENSITIVE: list[tuple[str, re.Pattern[str]]] = [
    ("health", re.compile(r"\b(allerg\w*|diagnos\w*|medication|medicine|prescri\w*|diabet\w*|asthma|pregnan\w*|therap\w*|"
                          r"depress\w*|anxiety|adhd|autis\w*|surgery|illness|disease|blood pressure|intoleran\w*|celiac|"
                          r"epilep\w*|migraine|chemo\w*|cancer)", re.I)),
    ("money", re.compile(r"\b(salary|income|earns|debt|loan|credit score|net worth|savings|bank balance|mortgage|owes)\b", re.I)),
    ("security", re.compile(r"\b(door code|alarm code|code hint|password hint|security question|safe combination|gate code|lock code)\b", re.I)),
    ("beliefs", re.compile(r"\b(religio\w*|votes? for|voted for|political party|party member)\b", re.I)),
    ("identity", re.compile(r"\b(sexual orientation|gay|lesbian|bisexual|transgender|ethnicity)\b", re.I)),
]
FAMILY = re.compile(r"\b(daughter|son|wife|husband|partner|girlfriend|boyfriend|kids?|children|baby|divorc\w*|"
                    r"mother|father|mum|mom|dad|sister|brother)\b", re.I)
HEDGE = re.compile(r"\b(?:i think|i guess|i believe|i heard|maybe|might|probably|perhaps|apparently|possibly|not sure(?: if| whether)?)\b[,]?\s*", re.I)

# ---------------------------------------------------------------- check before: fact pattern, request pattern
CUES: dict[str, tuple[re.Pattern[str], re.Pattern[str]]] = {
    "food": (re.compile(r"\b(allerg\w*|vegetarian|vegan|gluten|lactose|halal|kosher|peanuts?|shellfish|celiac|"
                        r"intoleran\w*|doesn'?t eat|can'?t eat|don'?t eat|does not eat)\b", re.I),
             re.compile(r"\b(lunch|dinner|breakfast|brunch|restaurant|food|eat|eating|meal|cook|cooking|recipe|snacks?|"
                        r"coffee|drinks|catering|bake|cake)\b", re.I)),
    "travel": (re.compile(r"\b(afraid of flying|fear of flying|motion sick\w*|wheelchair|no red-?eyes?|aisle seat|window seat)\b", re.I),
               re.compile(r"\b(flights?|fly|flying|trip|travel|hotel|train|airport|tickets?)\b", re.I)),
    "schedule": (re.compile(r"\b(never before|not before|only after|no meetings|doesn'?t do|can'?t do|cannot do|only does)\b", re.I),
                 re.compile(r"\b(book|schedule|meeting|meet|call|catch[- ]?up|sync|1:1|appointment)\b", re.I)),
}

# ---------------------------------------------------------------- where a fact is filed
TOPICS: dict[str, re.Pattern[str]] = {
    "travel": re.compile(r"\b(seats?|flights?|fly|flying|hotels?|trains?|trips?|airport|luggage|carry-on|airlines?)\b", re.I),
    "food": re.compile(r"\b(food|eat|vegetarian|vegan|coffee|tea|cuisine|spicy|restaurants?|cook|cooking|allerg\w*|"
                       r"lunch|dinner|breakfast|peanuts?)\b", re.I),
    "work setup": re.compile(r"\b(editor|ide|vs ?code|vim|emacs|laptop|keyboard|monitor|terminal|python|typescript|"
                             r"tech stack|operating system)\b", re.I),
}
PREFERENCE = re.compile(
    r"^(?:from now on,?\s*|going forward,?\s*)?(?:please\s+)?(?:always|never|don'?t|do not)\s+"
    r"(?:reply|answer|respond|use|write|give|send|show|include|add|ask|book|schedule|call me|start|end|sign)\b|"
    r"^(?:from now on|going forward)\b|"
    r"\b(?:keep (?:your |the )?(?:replies|answers|responses)|reply in|answer in|respond in|talk to me in|write to me in)\b|"
    r"\buse (?:metric|imperial|celsius|fahrenheit|24-hour|12-hour|british|american) ", re.I)
PROJECTS = [
    re.compile(r"\b(?:the|our|my)\s+([A-Za-z][\w\-]*)\s+(launch|release|project|migration|move|trip|wedding|renovation|"
               r"rollout|offsite|conference|hackathon)\b"),
    re.compile(r"\b([A-Z][\w\-]+)\s+(launch|release|project|migration|rollout|offsite)\b"),
    re.compile(r"\bproject\s+([A-Z][\w\-]+)()"),
]
ALIASES: list[tuple[re.Pattern[str], int, int]] = [          # (pattern, group holding the person, group holding the alias)
    (re.compile(r"\b([A-Z][a-z]+)(?:'s)? full name is ([A-Z][\w'\-]+(?:\s+[A-Z][\w'\-]+)+)"), 1, 2),
    (re.compile(r"\b([A-Z][a-z]+) (?:goes by|also goes by|is also called|is also known as|is known as|is called) "
                r"[\"']?([A-Z][\w'\-]*(?:\s+[A-Z][\w'\-]+)*)"), 1, 2),
    (re.compile(r"\b([A-Z]{2,4}) is (?:short for )?([A-Z][a-z]+)\b"), 2, 1),
]
STOP = frozenset("the a an and or of to in on for with at by from is are was were be it this that what when where who how "
                 "which do does did my your our their me you we they i about any some have has had will would can could "
                 "should please tell know remember".split())


def slug(name: str) -> str:
    return re.sub(r"[^a-z0-9]+", "-", name.lower()).strip("-")[:40] or "untitled"


def never(text: str) -> str:
    """Why this text may never be stored, or ''."""
    return next((why for pattern, why in NEVER if pattern.search(text)), "")


def sensitivity(text: str) -> str:
    return next((name for name, pattern in SENSITIVE if pattern.search(text)), "")


def cue_for(text: str) -> str:
    return next((name for name, (fact, _) in CUES.items() if fact.search(text)), "")


def strip_hedges(text: str) -> tuple[str, bool]:
    """'Alex probably works at Northwind' -> ('Alex works at Northwind', True)."""
    clean = HEDGE.sub("", text)
    clean = re.sub(r"\s{2,}", " ", clean).strip()
    return clean, clean != text.strip()


def project_of(text: str) -> tuple[str, str] | None:
    """(id, display name) of a project the text is about, or None."""
    for pattern in PROJECTS:
        m = pattern.search(text)
        if m:
            word, noun = m.group(1), m.group(2)
            if word.lower() in STOP:
                continue
            name = f"{word[0].upper()}{word[1:]} {noun}".strip() if noun else word
            return slug(name), name
    return None


def route(store: Store, text: str, subject: str) -> tuple[str, str, str, str]:
    """Decide where a fact is filed: (subject id, subject kind, display name, fact kind)."""
    subject = (subject or "user").lower()
    if subject == "preferences" or (subject == "user" and PREFERENCE.search(text)):
        return "preferences", "preferences", "Preferences", "preference"
    found = find(store, subject) if subject not in ("user", "preferences") else None
    if found:
        return found["id"], found["kind"], found["name"], "fact"
    project = project_of(text)
    if project:
        existing = store.subject(project[0])
        return project[0], existing["kind"] if existing else "project", existing["name"] if existing else project[1], "fact"
    if subject not in ("user", "preferences"):
        name = " ".join(w.capitalize() for w in subject.replace("-", " ").split())
        return slug(subject), "person" if " " not in subject.strip() else "topic", name, "fact"
    for topic, pattern in TOPICS.items():
        if pattern.search(text):
            existing = store.subject(slug(topic))
            return slug(topic), existing["kind"] if existing else "topic", existing["name"] if existing else topic.capitalize(), "fact"
    return "user", "profile", "Profile", "fact"


def find(store: Store, name: str) -> dict[str, Any] | None:
    """The subject a name refers to: its id, display name or one of its aliases."""
    want = name.strip().lower()
    if not want:
        return None
    for s in store.subject_rows():
        if want in (s["id"], s["id"].replace("-", " "), s["name"].lower(), *[a.lower() for a in s["aliases"]]):
            return s
    return None


# ---------------------------------------------------------------- reading: what reaches the prompt
def names_of(s: dict[str, Any]) -> list[str]:
    out = [s["id"].replace("-", " ")]
    for n in [s["name"], *s["aliases"]]:
        if n.lower() not in [x.lower() for x in out]:
            out.append(n)
    return out


def catalog(store: Store) -> list[dict[str, Any]]:
    """Every subject with its live facts, the numbers the cockpit shows, and its line in the index."""
    facts = store.facts(include_pending=True)
    out = []
    for s in store.subject_rows():
        mine = [f for f in facts if f["subject"] == s["id"]]
        live = [f for f in mine if f["status"] == "active"]
        if not mine and s["kind"] not in ("profile", "preferences"):
            continue
        cues = sorted({f["cue"] for f in live if f["cue"]})
        out.append({**s, "section": SECTIONS.get(s["kind"], "Topics"), "facts": len(live),
                    "pending": sum(1 for f in mine if f["status"] == "pending"),
                    "uses": sum(f["uses"] for f in live), "cues": cues,
                    "summary": s["description"] or describe(live, s), "file": file_for(s)})
    order = {"profile": 0, "preferences": 1, "person": 2, "topic": 3, "project": 4}
    out.sort(key=lambda r: (order.get(r["kind"], 5), -r["uses"], r["name"].lower()))
    return out


def describe(facts: list[dict[str, Any]], s: dict[str, Any]) -> str:
    """A one-line gist from the subject's non-sensitive facts, when nobody has written a description."""
    parts, names = [], [n.lower() for n in names_of(s)] + (["user", "the user", "user's"] if s["kind"] == "profile" else [])
    for f in facts:
        if f["sensitive"]:
            continue
        words = f["text"].rstrip(".").split()
        while words and (words[0].lower().removesuffix("'s") in names or words[0].lower() in names):
            words = words[1:]
        if words:
            parts.append(" ".join(words[:6]))
    held = sum(1 for f in facts if f["sensitive"])
    text = "; ".join(parts)
    if held:
        text = (text + "; " if text else "") + f"{held} sensitive fact(s)"
    return (text[:88] + "…") if len(text) > 90 else text


def always_on(store: Store) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    """The profile and preference facts that go into every prompt. Sensitive ones never do."""
    def pick(subject: str) -> list[dict[str, Any]]:
        rows = [f for f in store.facts_about(subject) if not f["sensitive"]]
        rows.sort(key=lambda f: (-f["uses"], -f["id"]))
        return sorted(rows[:ALWAYS_LIMIT], key=lambda f: f["id"])
    return pick("user"), pick("preferences")


def index(store: Store) -> tuple[str, list[dict[str, Any]]]:
    """The memory index: one line per subject (people, topics, projects), most used first."""
    rows = [s for s in catalog(store) if s["kind"] not in ("profile", "preferences") and s["facts"]]
    lines = []
    for s in rows[:INDEX_LIMIT]:
        names = names_of(s)
        other = [n for n in names[1:] if n.lower() != s["id"].replace("-", " ")]
        line = f"- {s['id']}{' (' + ', '.join(other) + ')' if other else ''} [{s['kind']}]: {s['summary']}"
        if s["cues"]:
            line += f"  (check before: {', '.join(s['cues'])})"
        lines.append(line)
    if len(rows) > INDEX_LIMIT:
        lines.append(f"- and {len(rows) - INDEX_LIMIT} more subjects, found by name or by search")
    return "\n".join(lines), rows


def mentioned(store: Store, message: str) -> list[tuple[dict[str, Any], str]]:
    """Subjects the message names, by id, display name or alias, with the name that matched."""
    low = message.lower()
    out = []
    for s in catalog(store):
        if s["kind"] in ("profile", "preferences") or not s["facts"]:
            continue
        for name in sorted(names_of(s), key=len, reverse=True):
            if len(name) >= 2 and re.search(rf"(?<![\w]){re.escape(name.lower())}(?![\w])", low):
                out.append((s, name))
                break
    return out


def opened(store: Store, subject_id: str) -> list[dict[str, Any]]:
    return store.facts_about(subject_id)


def cued(store: Store, message: str, subject_ids: set[str]) -> list[tuple[str, dict[str, Any]]]:
    """Facts with a 'check before' flag whose kind of request this message is: the user's own, and
    those of any subject the message names. Returned as (cue, fact)."""
    hits = []
    for name, (_, request) in CUES.items():
        if not request.search(message):
            continue
        for f in store.facts():
            if f["cue"] == name and (f["subject"] in ("user", "preferences") or f["subject"] in subject_ids
                                     or (f["subject"] in [slug(t) for t in TOPICS] and f["subject"] == name)):
                hits.append((name, f))
    return hits


def section_text(title: str, facts: list[dict[str, Any]]) -> str:
    return title + "\n" + "\n".join(f"- {f['text']}  [fact {f['id']}{', ' + f['sensitive'] if f['sensitive'] else ''}]" for f in facts)


def tokens(text: str) -> int:
    return estimate_tokens(text) if text else 0


# ---------------------------------------------------------------- the files
def file_for(s: dict[str, Any]) -> str:
    if s["kind"] in ("profile", "preferences"):
        return f"memory/{s['kind']}.md"
    return f"memory/{FOLDERS.get(s['kind'], 'topics')}/{s['id']}.md"


def render(store: Store, s: dict[str, Any]) -> str:
    """One subject as a Markdown file: front matter, the facts in use, then the history."""
    facts = store.facts_about(s["id"], include_superseded=True, include_pending=True)
    live = [f for f in facts if not f["superseded_by"] and f["status"] != "rejected"]
    old = [f for f in facts if f["superseded_by"]]
    day = lambda ts: time.strftime("%Y-%m-%d", time.localtime(ts))       # noqa: E731
    cues = sorted({f["cue"] for f in live if f["cue"] and f["status"] == "active"})
    lines = ["---", f"name: {s['id']}", f"kind: {s['kind']}", f"title: {s['name']}"]
    if s["aliases"]:
        lines.append(f"aliases: [{', '.join(s['aliases'])}]")
    if s["description"]:
        lines.append(f"description: {s['description']}")
    if cues:
        lines.append(f"check_before: {', '.join(cues)}")
    lines += [GENERATED, "---", ""]
    for f in live:
        notes = [f["provenance"]] + ([f"sensitive: {f['sensitive']}"] if f["sensitive"] else []) + [day(f["created"])]
        if f["status"] == "pending":
            notes.append("waiting for your OK")
        elif f.get("reviewed") and f["provenance"] != "stated":
            notes.append("confirmed by you")
        turn = f["source"].split(":", 1)[1] if ":" in f["source"] else ""
        if turn and re.match(r"\d{8}-\d{6}-", turn):
            notes.append(f"turn {turn}")
        lines.append(f"- {f['text']}  ({' · '.join(notes)})")
    if not live:
        lines.append("(nothing in use)")
    if old:
        lines += ["", "## History", ""]
        for f in old:
            lines.append(f"- ~~{f['text']}~~  ({day(f['created'])}, replaced by fact {f['superseded_by']})")
    return "\n".join(lines) + "\n"


def mirror(store: Store, home: Path) -> list[str]:
    """Write every subject to ~/.loopwright/memory/ and an index page. Only files this function wrote
    are ever removed (they carry the GENERATED line), so nothing of the user's is touched."""
    root = Path(home) / "memory"
    written = []
    rows = catalog(store)
    for s in rows:
        path = Path(home) / file_for(s)
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(render(store, s), encoding="utf-8")
        written.append(file_for(s))
    toc = ["# Memory", "", GENERATED, "", "| Subject | Kind | Facts | Waiting | File |", "|---|---|---|---|---|"]
    toc += [f"| {s['name']} | {s['kind']} | {s['facts']} | {s['pending']} | [{s['file'][7:]}]({s['file'][7:]}) |" for s in rows]
    root.mkdir(parents=True, exist_ok=True)
    (root / "README.md").write_text("\n".join(toc) + "\n", encoding="utf-8")
    keep = {str(Path(home) / w) for w in written} | {str(root / "README.md")}
    for path in root.rglob("*.md"):
        if str(path) not in keep:
            try:
                if GENERATED in path.read_text(encoding="utf-8")[:600]:
                    path.unlink()
            except OSError:
                pass
    return written


def apply_review(store: Store, fact_id: int, keep: bool) -> dict[str, Any]:
    """The user's answer to a waiting fact. Kept: it goes into use, and if it is a new value for a
    single-valued attribute, the old value is superseded the usual way."""
    fact = store.fact(fact_id)
    if not fact or fact["status"] != "pending":
        return {"ok": False, "why": "no fact is waiting with that number"}
    store.review_fact(fact_id, keep)
    replaced = None
    if keep and fact["attr"]:
        for old in store.facts_about(fact["subject"]):
            if old["id"] != fact_id and old["attr"] == fact["attr"]:
                store.supersede(old["id"], fact_id)
                replaced = old["id"]
    return {"ok": True, "kept": keep, "fact": store.fact(fact_id), "replaced": replaced}
