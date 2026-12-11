"""IMPORT: bring what another assistant remembers about you into Loopwright.

Every assistant keeps memory as text in its own layout. This module reads the common ones and sends every line
through the same decision the background memory pass uses (consolidation.resolve), so an imported fact is
filed by subject, checked against what is already known, flagged if sensitive, held for your OK if it was
inferred or private, and refused outright if it is a card number or a password.

  Claude Code    ~/.claude/CLAUDE.md, ~/.claude/rules/*.md, and the auto-memory folders
                 ~/.claude/projects/<project>/memory/ (a MEMORY.md index plus one file per memory)
  Codex          $CODEX_HOME/memories/ and memories_v2/ (CODEX_HOME is ~/.codex by default)
  Hermes Agent   ~/.hermes/memories/MEMORY.md and USER.md, entries separated by §
  OpenClaw       ~/.openclaw/workspace/USER.md, MEMORY.md and the daily notes in memory/YYYY-MM-DD.md
  notes          any folder of Markdown, one file per subject (profile.md, preferences.md, people/,
                 projects/ or areas/, topics/), including Loopwright's own readable copy
  ChatGPT        its saved memories, pasted as text, one per line
  text           one fact per line
  loopwright     a Loopwright export (.json)

Nothing is written until you have seen the preview: the preview runs the real decision against a scratch copy
of your memory, so what it shows is exactly what the import will do. The import itself is recorded like a
turn, so it can be replayed step by step and every imported fact links back to the file and line it came from.

No model is called. The files are already distilled memories, so rules are enough, and the import costs nothing
and gives the same result every time.
"""

from __future__ import annotations

import datetime as dt
import glob
import json
import os
import re
import shutil
import sqlite3
import tempfile
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from loopwright import receipt
from loopwright.events import Recorder, write_trace
from loopwright.memory import subjects as subj
from loopwright.memory.consolidation import _RELATIONS, STATUS, Candidate, extract_by_rules, resolve
from loopwright.memory.store import Store

MAX_FILES, MAX_BYTES, MAX_ENTRIES = 400, 3_000_000, 2000
SUFFIXES = (".md", ".markdown", ".txt", ".json")

SOURCES: dict[str, dict[str, Any]] = {
    "claude-code": {"label": "Claude Code", "where": ["~/.claude/CLAUDE.md", "~/.claude/rules/*.md", "~/.claude/projects/*/memory/*.md"],
                    "what": "your instructions (CLAUDE.md, rules) and the notes its auto memory kept per project"},
    "codex": {"label": "Codex", "where": ["$CODEX_HOME/memories/**/*.md", "$CODEX_HOME/memories_v2/**/*.md"],
              "what": "the memory summaries Codex generated"},
    "hermes": {"label": "Hermes Agent", "where": ["~/.hermes/memories/*.md", "~/.hermes/profiles/*/memories/*.md"],
               "what": "MEMORY.md and USER.md, one entry per § section"},
    "openclaw": {"label": "OpenClaw", "where": ["~/.openclaw/workspace/USER.md", "~/.openclaw/workspace/MEMORY.md",
                                                "~/.openclaw/workspace/memory/*.md"],
                 "what": "USER.md, MEMORY.md, and the daily notes (imported as dated episodes)"},
    "notes": {"label": "A folder of Markdown notes", "where": [],
              "what": "one file per subject: profile.md, preferences.md, people/, projects/ or areas/, topics/"},
    "chatgpt": {"label": "ChatGPT saved memories (pasted)", "where": [], "what": "the list from its memory settings, one per line"},
    "text": {"label": "Plain text", "where": [], "what": "one fact per line"},
    "loopwright": {"label": "A Loopwright export", "where": [], "what": "the .json file Memory, Export gives you"},
}


@dataclass
class Entry:
    text: str
    file: str
    line: int
    subject: str = ""             # "user", "preferences", or the id of a person, project or topic
    kind: str = ""                # person | project | topic, for a subject that does not exist yet
    name: str = ""                # how that subject is written
    aliases: list[str] = field(default_factory=list)
    provenance: str = "imported"  # imported, or inferred when the source said so


@dataclass
class Episode:
    day: str
    summary: str
    file: str


# ---------------------------------------------------------------- finding and reading the files
def _expand(pattern: str, user_home: Path, env: dict[str, str]) -> str:
    codex = env.get("CODEX_HOME") or str(user_home / ".codex")
    return pattern.replace("$CODEX_HOME", codex).replace("~", str(user_home), 1)


def detect(user_home: Path | None = None, env: dict[str, str] | None = None) -> list[dict[str, Any]]:
    """Which assistants have memory on this computer, in their default places. Only these places are looked at."""
    user_home, env = Path(user_home or Path.home()), dict(env if env is not None else os.environ)
    found = []
    for source, spec in SOURCES.items():
        files: list[str] = []
        for pattern in spec["where"]:
            files += [p for p in sorted(glob.glob(_expand(pattern, user_home, env), recursive=True)) if Path(p).is_file()]
        files = sorted(dict.fromkeys(files))[:MAX_FILES]
        if files:
            found.append({"source": source, "label": spec["label"], "what": spec["what"],
                          "files": [{"path": f, "bytes": Path(f).stat().st_size} for f in files]})
    return found


def read_paths(paths: list[str | Path]) -> list[tuple[str, str]]:
    """Files (or folders, read recursively) as (name, text), within the size limits."""
    out, total = [], 0
    for raw in paths:
        path = Path(raw).expanduser()
        files = sorted(p for p in path.rglob("*") if p.is_file()) if path.is_dir() else [path]
        for file in files:
            if file.suffix.lower() not in SUFFIXES or any(part.startswith(".") for part in file.relative_to(path).parts[:-1] if path.is_dir()):
                continue
            size = file.stat().st_size
            if len(out) >= MAX_FILES or total + size > MAX_BYTES:
                raise ValueError(f"more than {MAX_FILES} files or {MAX_BYTES // 1_000_000} MB: point at a smaller folder")
            total += size
            name = str(file.relative_to(path.parent if path.is_dir() else file.parent)) if path.is_dir() else file.name
            out.append((name, file.read_text(encoding="utf-8", errors="replace")))
    return out


# ---------------------------------------------------------------- reading what they say
_FRONT = re.compile(r"^---\s*\n(.*?)\n---\s*\n?", re.S)
_BULLET = re.compile(r"^\s*(?:[-*+]|\d+[.)])\s+(?:\[[ xX]\]\s+)?")
_LINK_ONLY = re.compile(r"^\s*(?:[-*+]\s+)?\[[^\]]+\]\(([^)]+)\)")
_TAG = re.compile(r"^\s*\[(stated|inferred|imported|edited|\d{4}-\d{2}-\d{2}[^\]]*)\]\s*", re.I)
_MIRROR_TAIL = re.compile(r"\s{2,}\((stated|inferred|imported|edited)(?: · [^)]*)?\)\s*$")
_DATED = re.compile(r"^(\d{4}-\d{2}-\d{2})[:\s-]+")
_IMPERATIVE = re.compile(r"^(always|never|don'?t|do not|prefer|use|avoid|keep|write|reply|answer|run|ask|make sure|please)\b", re.I)
_DAY_FILE = re.compile(r"(\d{4}-\d{2}-\d{2})\.(md|markdown|txt)$")


def _front(text: str) -> tuple[dict[str, str], str]:
    m = _FRONT.match(text)
    if not m:
        return {}, text
    meta = {}
    for line in m.group(1).splitlines():
        key, sep, value = line.partition(":")
        if sep:
            meta[key.strip().lower()] = value.strip().strip("\"'")
    return meta, text[m.end():]


def _aliases(value: str) -> list[str]:
    return [a.strip().strip("\"'") for a in value.strip("[]").split(",") if a.strip().strip("\"'")]


def _hint(name: str, meta: dict[str, str], source: str) -> tuple[str, str, str]:
    """(subject id, kind, display name) a file is about, from its name, its folder and its front matter."""
    path = Path(name)
    stem, parent = path.stem.lower(), path.parent.name.lower()
    kind, title = meta.get("kind", "").lower(), meta.get("title") or meta.get("name", "")
    mtype = meta.get("type", "").lower()
    if stem in ("user", "profile", "about-me", "about_me", "me") or kind == "profile" or mtype == "user":
        return "user", "profile", "Profile"
    if stem in ("preferences", "prefs") or kind == "preferences" or mtype == "feedback":
        return "preferences", "preferences", "Preferences"
    if source == "claude-code" and stem in ("claude", "claude.local") or (source == "claude-code" and parent == "rules"):
        return "preferences", "preferences", "Preferences"
    display = title if title and title.lower() not in ("memory", "index") else path.stem.replace("-", " ").replace("_", " ").title()
    if parent in ("people", "persons", "contacts") or kind == "person":
        return subj.slug(display), "person", display
    if parent in ("projects", "areas") or kind == "project" or mtype == "project":
        return subj.slug(display), "project", display
    if parent == "topics" or kind == "topic" or mtype == "reference":
        return subj.slug(display), "topic", display
    return "", "", ""


def _clean(line: str) -> tuple[str, str]:
    """A line as a fact, and whether the source marked it inferred."""
    text, provenance = _BULLET.sub("", line).strip(), "imported"
    while True:
        m = _TAG.match(text)
        if not m:
            break
        if m.group(1).lower() == "inferred":
            provenance = "inferred"
        text = text[m.end():]
    m = _MIRROR_TAIL.search(text)
    if m:
        provenance = "inferred" if m.group(1) == "inferred" else provenance
        text = text[:m.start()]
    text = _DATED.sub("", text).strip()
    text = re.sub(r"\*\*([^*]+)\*\*", r"\1", text)
    text = re.sub(r"`([^`]+)`", r"\1", text)
    return text.strip().rstrip(".").strip(), provenance


def parse(source: str, files: list[tuple[str, str]]) -> tuple[list[Entry], list[Episode], dict[str, int]]:
    """Every file, as facts (entries), dated episodes, and a count of what was skipped and why."""
    if source not in SOURCES or source == "loopwright":
        raise ValueError(f"unknown source {source!r}")
    entries: list[Entry] = []
    episodes: list[Episode] = []
    skipped: dict[str, int] = {}
    skip = lambda why: skipped.__setitem__(why, skipped.get(why, 0) + 1)      # noqa: E731
    for name, text in files:
        if source in ("chatgpt", "text"):
            for n, line in enumerate(text.splitlines(), 1):
                fact, prov = _clean(line)
                if len(fact) >= 6:
                    entries.append(Entry(fact, name, n, provenance=prov))
                elif line.strip():
                    skip("too short to be a fact")
            continue
        meta, body = _front(text)
        if subj.GENERATED in text[:600] and Path(name).name.lower() == "readme.md":
            skip("Loopwright's own index page")
            continue
        if Path(name).name.upper() == "DREAMS.MD":
            skip("summaries kept for human review (DREAMS.md)")
            continue
        day = _DAY_FILE.search(name)
        if day:                                           # a daily note: what happened that day, not a timeless fact
            lines = [_clean(ln)[0] for ln in body.splitlines() if ln.strip() and not ln.lstrip().startswith("#")]
            lines = [ln for ln in lines if len(ln) >= 6]
            if lines:
                episodes.append(Episode(day.group(1), "; ".join(lines)[:600], name))
            continue
        subject, kind, display = _hint(name, meta, source)
        aliases = _aliases(meta.get("aliases", ""))
        bullets = [ln for ln in body.splitlines() if _BULLET.match(ln)]
        if bullets and sum(1 for ln in bullets if _LINK_ONLY.match(ln) and ".md" in _LINK_ONLY.match(ln).group(1)) * 2 >= len(bullets):
            skip("an index that points at other files (they are read instead)")
            continue
        chunks: list[tuple[int, str, str]] = []           # (line number, text, the heading it sits under)
        if source == "hermes" or "§" in body:
            line_no = 1
            for part in body.split("§"):
                joined = " ".join(ln.strip() for ln in part.splitlines() if ln.strip() and not ln.lstrip().startswith("#"))
                if joined:                            # the line the entry's text starts on, after the § line
                    chunks.append((line_no + part[:len(part) - len(part.lstrip())].count("\n"), joined, ""))
                line_no += part.count("\n")
        else:
            heading, fence, para, para_start = "", False, [], 0
            lines = body.splitlines()
            for n, line in enumerate(lines + [""], 1):
                stripped = line.strip()
                if stripped.startswith("```"):
                    fence = not fence
                    continue
                if fence or stripped.startswith("|") or stripped.startswith("<!--"):
                    if stripped:
                        skip("code, tables and comments")
                    continue
                if stripped.startswith("#"):
                    heading = stripped.lstrip("#").strip()
                    continue
                if heading.lower() == "history" or (stripped.startswith("~~") or stripped.startswith("- ~~")):
                    if stripped:
                        skip("history: replaced or rejected facts")
                    continue
                if _BULLET.match(line):
                    if para:
                        chunks.append((para_start, " ".join(para), heading))
                        para = []
                    chunks.append((n, stripped, heading))
                elif stripped:
                    if not para:
                        para_start = n
                    para.append(stripped)
                elif para:
                    chunks.append((para_start, " ".join(para), heading))
                    para = []
        for n, raw, heading in chunks:
            if _LINK_ONLY.match(raw) and not re.sub(r"\[[^\]]+\]\([^)]+\)", "", raw).strip(" -*—:"):
                skip("links only")
                continue
            fact, prov = _clean(raw)
            if len(fact) < 6:
                skip("too short to be a fact")
                continue
            pieces = [p.strip().rstrip(".") for p in re.split(r"(?<=[.!?])\s+", fact)]
            if len(fact) > 400 or (len(pieces) > 1 and all(len(p) >= 6 for p in pieces)):
                parts = [p for p in pieces if len(p) >= 6]         # several sentences: one fact each
            else:
                parts = [fact]
            h = heading.lower()
            where = subject or ("preferences" if re.search(r"prefer|how i like|working style|instructions|rules", h)
                                else "user" if re.search(r"about me|profile|^user", h) else "")
            if where in ("", "user") and _IMPERATIVE.match(fact) and source in ("claude-code", "codex"):
                where = "preferences"                       # "Always run the tests first": how to work, not a fact
            for part in parts[:40]:
                entries.append(Entry(part, name, n, where, kind if where == subject else "", display if where == subject else "",
                                     aliases if where == subject else [], prov))
    if len(entries) > MAX_ENTRIES:
        skipped[f"over the {MAX_ENTRIES}-fact limit"] = len(entries) - MAX_ENTRIES
        entries = entries[:MAX_ENTRIES]
    return entries, episodes, skipped


_VERBS = {"prefers": "prefer", "likes": "like", "loves": "love", "lives": "live", "works": "work", "is": "am", "has": "have",
          "uses": "use", "wants": "want", "needs": "need", "hates": "hate", "dislikes": "dislike", "speaks": "speak",
          "studies": "study", "moved": "moved", "prefer": "prefer", "likes to": "like to", "enjoys": "enjoy"}
_STYLE = re.compile(r"\b(answers?|repl(?:y|ies)|responses?|explanations?|tone|format(?:ting)?|units|language|concise|brief|"
                    r"short|detailed|bullets?|emoji|code first|british|american|spelling)\b", re.I)
_WANTS = re.compile(r"\b(prefers?|likes?|wants?|always|never|don'?t|do not)\b", re.I)


def _base_verb(word: str) -> str:
    """'lives' -> 'live', 'studies' -> 'study', 'watches' -> 'watch': the verb as it reads after "I"."""
    low = word.lower()
    if low in _VERBS:
        return _VERBS[low]
    if low.endswith("ies") and len(low) > 4:
        return word[:-3] + "y"
    if re.search(r"(ches|shes|sses|xes|zes|oes)$", low):
        return word[:-2]
    if low.endswith("s") and not low.endswith("ss") and len(low) > 3:
        return word[:-1]
    return word


_KEY_VALUE = re.compile(r"^([A-Za-z][A-Za-z ]{1,24}?)\s*[:=]\s*(\S.{0,80})$")
_HEDGE_START = re.compile(r"^(probably|possibly|maybe|likely|perhaps|apparently|seems to be|allergic|intolerant)\b", re.I)


def _sentence(entry: Entry) -> str:
    """The entry as a sentence the extractor reads. Notes about the user are written about them ("User's colleague
    Priya", "The user lives in Austin", "Timezone: Europe/Lisbon"), so they are turned back into the first person
    the extractor knows; a line in a person's file that does not name them gets their name in front."""
    text = re.sub(r"^(?:the )?user'?s\b", "My", entry.text, flags=re.I)
    m = re.match(r"^(?:the user|user)\b(?!')\s+(\S+)(.*)$", text, re.I | re.S)
    if m:                                                 # "The user lives in Lisbon" -> "I live in Lisbon"
        text = f"I {_base_verb(m.group(1))}{m.group(2)}"
    if entry.subject in ("user", "", "preferences"):
        m = re.match(r"^name\s*[:=]\s*([A-Z][\w\-]+)", text, re.I)
        if m:
            return f"My name is {m.group(1)}"
        kv = _KEY_VALUE.match(text)
        if kv and len(kv.group(1).split()) <= 3 and len(kv.group(2).split()) <= 8 and entry.subject != "preferences":
            return f"My {kv.group(1).strip().lower()} is {kv.group(2).strip()}"      # "Timezone: Europe/Lisbon"
        first = text.split(" ", 1)
        verb = _VERBS.get(first[0].lower())
        if verb and len(first) > 1 and (entry.subject in ("user", "preferences") or first[0][0].isupper()):
            text = f"I {verb} {first[1]}"                 # "Lives in Austin", as ChatGPT writes its memories: the user
        elif (entry.subject == "user" or _HEDGE_START.match(text)) and len(text.split()) <= 5 \
                and not re.match(r"^(i|my|we|our)\b", text, re.I) \
                and not re.search(r"\b(is|are|was|has|have|lives?|works?|prefers?|likes?)\b", text, re.I):
            text = f"I am {text[0].lower() + text[1:]}"          # "Probably vegetarian": a description of the user
    elif entry.kind in ("person", "project") and entry.name:
        rel = re.match(rf"^(?:(?:my|the user's|user's)\s+)?({_RELATIONS})\b[,;:.]?\s*(?:and\s+|who\s+)?(.*)$", text, re.I | re.S)
        if entry.kind == "person" and rel:               # "Sister, lives in Leeds" in maya.md: who she is, then the rest
            return f"My {rel.group(1).lower()} {entry.name}" + (f" {rel.group(2)}" if rel.group(2) else "")
        kv = _KEY_VALUE.match(text)
        if kv and len(kv.group(1).split()) <= 3 and len(kv.group(2).split()) <= 8:
            return f"{entry.name}'s {kv.group(1).strip().lower()} is {kv.group(2).strip()}"   # "Role: manager"
    if entry.kind in ("person", "project") and entry.name:
        names = [entry.name, *entry.aliases, entry.subject.replace("-", " ")]
        if not any(re.search(rf"(?<!\w){re.escape(n)}(?!\w)", text, re.I) for n in names if n):
            text = f"{entry.name} {text[0].lower() + text[1:]}" if re.match(r"^[A-Z][a-z]+\b", text) else f"{entry.name}: {text}"
    return text


def candidates(entry: Entry) -> list[Candidate]:
    text = _sentence(entry)
    found = extract_by_rules([f"Remember that {text}"])
    if not found:
        found = [Candidate(text[0].upper() + text[1:], entry.subject or "user")]
    project = subj.project_of(text)
    for c in found:
        if c.kind != "alias":
            named = bool(c.name or c.attr or (project and c.subject == project[0]))
            if entry.subject and not named and c.subject != entry.subject and c.subject not in ("preferences",):
                c.subject = entry.subject                  # no person or project was found: the file says whose fact it is
            if c.subject in ("user", "preferences") and _STYLE.search(c.text) and _WANTS.search(c.text):
                c.subject = "preferences"                  # "prefers concise answers": how to work, not who they are
            elif entry.subject == "preferences" and c.subject == "user" and not c.attr:
                c.subject = "preferences"
        if c.subject == entry.subject and entry.kind:
            c.name, c.subject_kind = c.name or entry.name, entry.kind
        c.provenance = "inferred" if entry.provenance == "inferred" or c.provenance == "inferred" else "imported"
    return found


# ---------------------------------------------------------------- doing it, or showing what it would do
def _scratch(store: Store) -> tuple[Store, Path]:
    """A throwaway copy of the database, for the preview to write into."""
    folder = Path(tempfile.mkdtemp(prefix="loopwright-import-"))
    copy = sqlite3.connect(folder / "state.db")
    with store._lock:
        store._db.backup(copy)
    copy.close()
    return Store(folder), folder


def run(home: Path, store: Store, source: str, files: list[tuple[str, str]], *, commit: bool = False) -> dict[str, Any]:
    """Parse the files and decide every fact. With commit=False nothing changes: the decisions are made on a
    scratch copy, so the preview shows exactly what the import would do."""
    if source == "loopwright":
        name, text = files[0]
        data = json.loads(text)
        if not commit:
            target, folder = _scratch(store)
            try:
                added = target.import_memory(data)
            finally:
                target.close()
                shutil.rmtree(folder, ignore_errors=True)
            return {"source": source, "label": SOURCES[source]["label"], "commit": False, "merged": added, "rows": [],
                    "counts": {"ADD": added["facts"], "NOOP": added["skipped"]}, "episodes": added["episodes"], "skipped": {}, "files": 1}
        added = store.import_memory(data)
        subj.mirror(store, home)
        return {"source": source, "label": SOURCES[source]["label"], "commit": True, "merged": added, "rows": [],
                "counts": {"ADD": added["facts"], "NOOP": added["skipped"]}, "episodes": added["episodes"], "skipped": {}, "files": 1,
                "reply": f"Imported {added['facts']} fact(s) and {added['subjects']} subject(s); {added['skipped']} already there."}

    started = time.perf_counter()
    entries, episodes, skipped = parse(source, files)
    label = SOURCES[source]["label"]
    target, scratch = (store, None) if commit else _scratch(store)
    rec = Recorder()
    rec.emit("memory.import", "consolidate", f"Read {len(files)} file(s) from {label}: {len(entries)} fact(s), {len(episodes)} dated note(s)",
             "Another assistant's memory, read line by line. Each line now goes through the same decision as the "
             "background memory pass: filed by subject, compared with what is known, flagged if sensitive, held for "
             "your OK if it was inferred or private, refused if it is a card number or a password. No model is "
             "called: the files are already distilled memories.",
             src="gateway", data={"source": source, "label": label, "files": [n for n, _ in files][:50],
                                  "entries": len(entries), "episodes": len(episodes), "skipped": skipped})
    rows, made = [], set()
    try:
        for entry in entries:
            if entry.subject and entry.subject not in ("user", "preferences") and entry.subject not in made:
                existing = subj.find(target, entry.name) or target.subject(entry.subject)
                if existing:
                    entry.subject = existing["id"]
                else:
                    target.ensure_subject(entry.subject, entry.kind or "topic", entry.name or entry.subject)
                for alias in entry.aliases:
                    target.add_alias(entry.subject, alias)
                made.add(entry.subject)
            for cand in candidates(entry):
                decision = resolve(target, cand, source=f"import:{rec.turn_id}")
                row = {**decision, "file": entry.file, "line": entry.line, "from": entry.text[:300]}
                rows.append(row)
                rec.emit("consolidate.resolve", "semantic", f"{decision['action']}: {decision['text'][:70]}",
                         f"From {entry.file}, line {entry.line}. " + decision["why"] + ".",
                         src="consolidate", status=STATUS[decision["action"]], data=row)
        have = {(e["day"], e["summary"]) for e in target.episodes()}
        written = 0
        for ep in episodes:
            if (ep.day, ep.summary) not in have:
                target.add_episode(ep.summary, f"import:{source}", ep.day)
                written += 1
        if episodes:
            rec.emit("consolidate.episode", "episodic", f"Wrote {written} episode(s) from daily notes",
                     "Daily notes say what happened on a day, not what is always true, so they become dated episodes "
                     "rather than facts." + (f" {len(episodes) - written} were already here." if len(episodes) > written else ""),
                     src="consolidate", data={"days": sorted({e.day for e in episodes})[-30:], "written": written})
    finally:
        if scratch is not None:
            target.close()
            shutil.rmtree(scratch, ignore_errors=True)
    counts = {a: sum(1 for r in rows if r["action"] == a) for a in STATUS}
    report = {"source": source, "label": label, "commit": commit, "files": len(files), "rows": rows, "counts": counts,
              "episodes": len(episodes), "skipped": skipped, "turn_id": rec.turn_id if commit else ""}
    if not commit:
        return report
    files_written = subj.mirror(store, home)
    rec.emit("memory.files", "semantic", f"Memory files updated: {len(files_written)} file(s)",
             "The readable copy under ~/.loopwright/memory/ was rewritten with the imported facts, each one marked "
             "imported and linked to this import.", src="semantic", data={"all": files_written, "folder": str(Path(home) / "memory")})
    duration = int((time.perf_counter() - started) * 1000)
    summary = (f"Imported from {label}: {counts['ADD'] + counts['UPDATE']} fact(s) added, {counts['HOLD']} waiting for your OK, "
               f"{counts['ALIAS']} other name(s), {counts['NOOP']} already known, {counts['DROP']} refused"
               + (f", {len(episodes)} dated note(s)" if episodes else "") + ".")
    rcpt = receipt.build([], [], memory_used=0, memory_written=counts["ADD"] + counts["UPDATE"], duration_ms=duration,
                         iterations=0, stop="import")
    rcpt["cost_usd"], rcpt["provider"] = 0.0, "import"
    rec.emit("trace.write", "trace", f"Trace saved: {len(rec.events) + 1} events",
             "The import is recorded like a turn, so it can be replayed step by step, and every fact it wrote links back "
             "here and to the file and line it came from.", src="semantic", data={"turn_id": rec.turn_id})
    header = {"turn_id": rec.turn_id, "session": "import", "message": f"Import memory from {label}: {len(files)} file(s)",
              "started": dt.datetime.now().isoformat(timespec="seconds"), "provider": "import", "model": "rules", "options": {}}
    write_trace(Path(home), header, rec.events, {"reply": summary, "ok": True, "receipt": rcpt, "checks": []})
    report["reply"] = summary
    return report
