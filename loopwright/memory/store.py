"""THE STORE: everything the agent keeps between turns, in one SQLite file.

Open `~/.loopwright/state.db` with any SQLite browser and you are looking at
the agent's whole long-term state. The tables map one-to-one onto the kinds of
memory the handbook describes:

  messages   working memory   the running conversation, per session
  sessions   working memory   the compaction summary that replaces old messages
  facts      semantic memory  durable statements ("Alex prefers mornings")
  episodes   episodic memory  dated summaries of what happened
  events_cal, notes, outbox   the world the tools act on (all local)
  tool_log   idempotency      results of side-effecting calls, by key
  checkpoints durable runs    the loop's state after every iteration
  tasks      scheduled runs   prompts the agent runs on a clock, with no one watching
  deliveries scheduled runs   results waiting to go back to the chat app that asked

Facts are never edited in place. A changed fact gets a new row and the old row
points at it (`superseded_by`), so the history of what the agent believed, and
when, is kept.

Facts are filed under SUBJECTS (memory/subjects.py): the user's profile, their
preferences for how the agent works, and one subject per person, topic or
project, each with a description and the other names it goes by. Every fact
also records where it came from (`provenance`: stated or inferred), whether it
is in use or waiting for the user's OK (`status`), whether it is sensitive, and
which kind of request it must be checked before (`cue`). `fact_uses` keeps
which turn used which fact, so any memory can be traced back to the runs it
shaped.
"""

from __future__ import annotations

import json
import re
import sqlite3
import threading
import time
from pathlib import Path
from typing import Any

from loopwright.memory import embedders
from loopwright.memory.retrieval import Hit, Index

STOP_WORDS = frozenset("the and for that this with what did you about was were have has from when where which "
                       "talk talked discuss discussed said say tell told our we us me my your earlier before last time "
                       "conversation conversations chat chats history search find".split())

SCHEMA = """
CREATE TABLE IF NOT EXISTS messages (
    id INTEGER PRIMARY KEY, session TEXT NOT NULL, turn_id TEXT, role TEXT NOT NULL,
    content TEXT NOT NULL, created REAL NOT NULL, consolidated INTEGER DEFAULT 0);
CREATE TABLE IF NOT EXISTS sessions (
    session TEXT PRIMARY KEY, summary TEXT DEFAULT '', summarized_upto INTEGER DEFAULT 0);
CREATE TABLE IF NOT EXISTS facts (
    id INTEGER PRIMARY KEY, text TEXT NOT NULL, subject TEXT DEFAULT '', attr TEXT DEFAULT '',
    source TEXT DEFAULT '', created REAL NOT NULL, superseded_by INTEGER,
    uses INTEGER DEFAULT 0, last_used REAL);
CREATE TABLE IF NOT EXISTS episodes (
    id INTEGER PRIMARY KEY, day TEXT NOT NULL, summary TEXT NOT NULL, session TEXT, created REAL NOT NULL);
CREATE TABLE IF NOT EXISTS events_cal (
    id INTEGER PRIMARY KEY, title TEXT NOT NULL, day TEXT NOT NULL, time TEXT NOT NULL,
    attendees TEXT DEFAULT '[]', created REAL NOT NULL);
CREATE TABLE IF NOT EXISTS notes (id INTEGER PRIMARY KEY, text TEXT NOT NULL, created REAL NOT NULL);
CREATE TABLE IF NOT EXISTS outbox (
    id INTEGER PRIMARY KEY, recipient TEXT NOT NULL, body TEXT NOT NULL, created REAL NOT NULL);
CREATE TABLE IF NOT EXISTS tool_log (idem_key TEXT PRIMARY KEY, result TEXT NOT NULL, created REAL NOT NULL);
CREATE TABLE IF NOT EXISTS checkpoints (
    turn_id TEXT NOT NULL, step INTEGER NOT NULL, state TEXT NOT NULL, created REAL NOT NULL,
    PRIMARY KEY (turn_id, step));
CREATE TABLE IF NOT EXISTS tasks (
    id INTEGER PRIMARY KEY, prompt TEXT NOT NULL, schedule TEXT NOT NULL, next_run REAL, last_run REAL,
    last_status TEXT DEFAULT '', last_reply TEXT DEFAULT '', last_turn TEXT DEFAULT '', origin TEXT DEFAULT '',
    enabled INTEGER DEFAULT 1, runs INTEGER DEFAULT 0, created REAL NOT NULL);
CREATE TABLE IF NOT EXISTS deliveries (
    id INTEGER PRIMARY KEY, origin TEXT NOT NULL, body TEXT NOT NULL, created REAL NOT NULL, sent INTEGER DEFAULT 0);
CREATE TABLE IF NOT EXISTS subjects (
    id TEXT PRIMARY KEY, kind TEXT NOT NULL, name TEXT NOT NULL, description TEXT DEFAULT '',
    aliases TEXT DEFAULT '[]', created REAL NOT NULL, updated REAL NOT NULL);
CREATE TABLE IF NOT EXISTS fact_uses (
    fact_id INTEGER NOT NULL, turn_id TEXT NOT NULL, how TEXT NOT NULL, created REAL NOT NULL,
    PRIMARY KEY (fact_id, turn_id, how));
CREATE TABLE IF NOT EXISTS skill_uses (
    skill TEXT NOT NULL, turn_id TEXT NOT NULL, ok INTEGER NOT NULL, rating TEXT DEFAULT '', created REAL NOT NULL,
    PRIMARY KEY (skill, turn_id));
"""

# Columns added to `facts` after the first release. Old state files gain them on open, with defaults
# that describe what those older rows were: facts in use, stated by the user.
FACT_COLUMNS = {
    "kind": "TEXT DEFAULT 'fact'",            # fact | preference
    "provenance": "TEXT DEFAULT 'stated'",    # stated | inferred | imported | edited
    "status": "TEXT DEFAULT 'active'",        # active | pending | rejected
    "sensitive": "TEXT DEFAULT ''",           # '' or a category: health, money, security, beliefs, identity
    "cue": "TEXT DEFAULT ''",                 # '' or the kind of request to check it before: food, travel, schedule
    "why_pending": "TEXT DEFAULT ''",
    "reviewed": "REAL",
}


def default_subject(subject_id: str) -> tuple[str, str]:
    """(kind, display name) for a subject seen for the first time without more to go on."""
    if subject_id == "user":
        return "profile", "Profile"
    if subject_id == "preferences":
        return "preferences", "Preferences"
    words = subject_id.replace("-", " ").split()
    return ("person" if len(words) == 1 else "topic"), " ".join(w.capitalize() for w in words)


class Store:
    def __init__(self, home: Path):
        self.home = Path(home)
        self.home.mkdir(parents=True, exist_ok=True)
        self.path = self.home / "state.db"
        self._lock = threading.RLock()
        self._db = sqlite3.connect(self.path, check_same_thread=False)
        self._db.row_factory = sqlite3.Row
        with self._lock:
            self._db.executescript(SCHEMA)
            have = {r["name"] for r in self._db.execute("PRAGMA table_info(facts)").fetchall()}
            for column, decl in FACT_COLUMNS.items():
                if column not in have:
                    self._db.execute(f"ALTER TABLE facts ADD COLUMN {column} {decl}")
            # facts written before subjects existed get one each
            known = {r[0] for r in self._db.execute("SELECT id FROM subjects").fetchall()}
            for (subject,) in self._db.execute("SELECT DISTINCT subject FROM facts WHERE subject != ''").fetchall():
                if subject not in known:
                    kind, name = default_subject(subject)
                    self._db.execute("INSERT OR IGNORE INTO subjects (id, kind, name, created, updated) VALUES (?,?,?,?,?)",
                                     (subject, kind, name, time.time(), time.time()))
            self._db.commit()
        self.fts = self._full_text()

    def _full_text(self) -> bool:
        """A full-text index over every message (SQLite FTS5), kept in step with the table by triggers. A build of
        SQLite without FTS5 (some do ship that way) falls back to a slower word search; nothing else changes."""
        with self._lock:
            try:
                fresh = not self._db.execute("SELECT name FROM sqlite_master WHERE name='messages_fts'").fetchone()
                self._db.executescript("""
                    CREATE VIRTUAL TABLE IF NOT EXISTS messages_fts USING fts5(content, content='messages', content_rowid='id');
                    CREATE TRIGGER IF NOT EXISTS messages_fts_add AFTER INSERT ON messages BEGIN
                        INSERT INTO messages_fts(rowid, content) VALUES (new.id, new.content); END;
                    CREATE TRIGGER IF NOT EXISTS messages_fts_del AFTER DELETE ON messages BEGIN
                        INSERT INTO messages_fts(messages_fts, rowid, content) VALUES ('delete', old.id, old.content); END;
                    CREATE TRIGGER IF NOT EXISTS messages_fts_upd AFTER UPDATE OF content ON messages BEGIN
                        INSERT INTO messages_fts(messages_fts, rowid, content) VALUES ('delete', old.id, old.content);
                        INSERT INTO messages_fts(rowid, content) VALUES (new.id, new.content); END;""")
                if fresh:                                   # messages written before the index existed
                    self._db.execute("INSERT INTO messages_fts(messages_fts) VALUES ('rebuild')")
                self._db.commit()
                return True
            except sqlite3.OperationalError:
                return False

    def search_history(self, query: str, k: int = 5, skip_session: str = "") -> tuple[list[dict[str, Any]], str]:
        """Earlier messages that share words with the query, best first, each with the other side of its exchange.
        Returns (hits, how): how is 'fts5' (ranked by BM25) or 'words' (the fallback)."""
        words = [w for w in re.findall(r"[a-z0-9]{3,}", query.lower()) if w not in STOP_WORDS][:12]
        if not words:
            return [], "fts5" if self.fts else "words"
        if self.fts:
            match = " OR ".join(f'"{w}"' for w in words)
            rows = self._rows("SELECT m.id, m.session, m.turn_id, m.role, m.content, m.created, "
                              "snippet(messages_fts, 0, '[', ']', ' … ', 12) AS snippet, bm25(messages_fts) AS score "
                              "FROM messages_fts JOIN messages m ON m.id = messages_fts.rowid "
                              "WHERE messages_fts MATCH ? AND m.session != ? ORDER BY score LIMIT ?", (match, skip_session, k * 3))
            how = "fts5"
        else:
            rows = self._rows("SELECT id, session, turn_id, role, content, created FROM messages WHERE session != ? AND ("
                              + " OR ".join("lower(content) LIKE ?" for _ in words) + ") ORDER BY id DESC LIMIT ?",
                              (skip_session, *[f"%{w}%" for w in words], k * 3))
            for r in rows:
                r["score"] = -sum(w in r["content"].lower() for w in words)
                r["snippet"] = r["content"][:200]
            rows.sort(key=lambda r: r["score"])
            how = "words"
        hits, seen = [], set()
        for r in rows:
            key = (r["session"], r["turn_id"])
            if key in seen:
                continue
            seen.add(key)
            pair = self._rows("SELECT role, content FROM messages WHERE session=? AND turn_id=? AND turn_id != '' ORDER BY id",
                              (r["session"], r["turn_id"]))
            asked = next((p["content"] for p in pair if p["role"] == "user"), r["content"] if r["role"] == "user" else "")
            answered = next((p["content"] for p in pair if p["role"] == "assistant"), r["content"] if r["role"] == "assistant" else "")
            hits.append({"session": r["session"], "turn_id": r["turn_id"], "when": time.strftime("%Y-%m-%d", time.localtime(r["created"])),
                         "asked": asked[:400], "answered": answered[:400], "snippet": r["snippet"], "matched": r["role"]})
            if len(hits) >= k:
                break
        return hits, how

    def _run(self, sql: str, args: tuple = ()) -> sqlite3.Cursor:
        with self._lock:
            cur = self._db.execute(sql, args)
            self._db.commit()
            return cur

    def _rows(self, sql: str, args: tuple = ()) -> list[dict[str, Any]]:
        with self._lock:
            return [dict(r) for r in self._db.execute(sql, args).fetchall()]

    def close(self) -> None:
        with self._lock:
            self._db.close()

    # ------------------------------------------------ working memory
    def add_message(self, session: str, role: str, content: str, turn_id: str = "") -> int:
        return self._run("INSERT INTO messages (session, turn_id, role, content, created) VALUES (?,?,?,?,?)",
                         (session, turn_id, role, content, time.time())).lastrowid

    def history(self, session: str, after_id: int = 0) -> list[dict[str, Any]]:
        return self._rows("SELECT id, role, content FROM messages WHERE session=? AND id>? ORDER BY id",
                          (session, after_id))

    def session_summary(self, session: str) -> tuple[str, int]:
        rows = self._rows("SELECT summary, summarized_upto FROM sessions WHERE session=?", (session,))
        return (rows[0]["summary"], rows[0]["summarized_upto"]) if rows else ("", 0)

    def set_session_summary(self, session: str, summary: str, upto: int) -> None:
        self._run("INSERT INTO sessions (session, summary, summarized_upto) VALUES (?,?,?) "
                  "ON CONFLICT(session) DO UPDATE SET summary=excluded.summary, summarized_upto=excluded.summarized_upto",
                  (session, summary, upto))

    def sessions(self, limit: int = 30) -> list[dict[str, Any]]:
        """Every conversation, newest first, titled by its first message."""
        return self._rows(
            "SELECT m.session, COUNT(*) AS messages, MAX(m.created) AS last, "
            "(SELECT content FROM messages WHERE session=m.session AND role='user' ORDER BY id LIMIT 1) AS title "
            "FROM messages m GROUP BY m.session ORDER BY last DESC LIMIT ?", (limit,))

    def transcript(self, session: str) -> list[dict[str, Any]]:
        return self._rows("SELECT role, content, turn_id FROM messages WHERE session=? ORDER BY id", (session,))

    def pending_consolidation(self) -> list[dict[str, Any]]:
        return self._rows("SELECT session, role, content FROM messages WHERE consolidated=0 ORDER BY id")

    def unconsolidated(self, session: str) -> list[dict[str, Any]]:
        return self._rows("SELECT id, role, content FROM messages WHERE session=? AND consolidated=0 ORDER BY id",
                          (session,))

    def mark_consolidated(self, ids: list[int]) -> None:
        if ids:
            self._run(f"UPDATE messages SET consolidated=1 WHERE id IN ({','.join('?' * len(ids))})", tuple(ids))

    # ------------------------------------------------ semantic memory
    def add_fact(self, text: str, subject: str = "", attr: str = "", source: str = "", *, kind: str = "fact",
                 provenance: str = "stated", status: str = "active", sensitive: str = "", cue: str = "",
                 why_pending: str = "") -> int:
        now = time.time()
        key = subject.strip().lower()
        if key and not self.subject(key):                # every fact is filed under a subject that exists
            kind, name = default_subject(key)
            self.ensure_subject(key, kind, name)
        fact_id = self._run(
            "INSERT INTO facts (text, subject, attr, source, created, kind, provenance, status, sensitive, cue, why_pending) "
            "VALUES (?,?,?,?,?,?,?,?,?,?,?)",
            (text.strip(), subject.strip().lower(), attr.strip().lower(), source, now, kind, provenance, status,
             sensitive, cue, why_pending)).lastrowid
        self.touch_subject(subject.strip().lower())
        return fact_id

    def fact(self, fact_id: int) -> dict[str, Any] | None:
        rows = self._rows("SELECT * FROM facts WHERE id=?", (fact_id,))
        return rows[0] if rows else None

    def supersede(self, old_id: int, new_id: int) -> None:
        self._run("UPDATE facts SET superseded_by=? WHERE id=?", (new_id, old_id))

    def delete_fact(self, fact_id: int) -> bool:
        row = self.fact(fact_id)
        gone = self._run("DELETE FROM facts WHERE id=?", (fact_id,)).rowcount > 0
        self._run("DELETE FROM fact_uses WHERE fact_id=?", (fact_id,))
        if row:
            self.touch_subject(row["subject"])
        return gone

    def facts(self, include_superseded: bool = False, include_pending: bool = False) -> list[dict[str, Any]]:
        """Facts in use. `include_pending` adds the ones waiting for the user's OK (and rejected ones);
        `include_superseded` adds the history."""
        where = []
        if not include_superseded:
            where.append("superseded_by IS NULL")
        if not include_pending:
            where.append("status='active'")
        return self._rows(f"SELECT * FROM facts {'WHERE ' + ' AND '.join(where) if where else ''} ORDER BY id")

    def facts_about(self, subject: str, include_superseded: bool = False, include_pending: bool = False) -> list[dict[str, Any]]:
        return [f for f in self.facts(include_superseded, include_pending) if f["subject"] == subject]

    def pending_facts(self) -> list[dict[str, Any]]:
        return self._rows("SELECT * FROM facts WHERE status='pending' AND superseded_by IS NULL ORDER BY id")

    def review_fact(self, fact_id: int, keep: bool) -> bool:
        """The user's answer to a fact that was waiting: keep puts it to use, otherwise it is rejected
        (kept as a record of what was turned down, never used)."""
        changed = self._run("UPDATE facts SET status=?, reviewed=? WHERE id=? AND status='pending'",
                            ("active" if keep else "rejected", time.time(), fact_id)).rowcount == 1
        row = self.fact(fact_id)
        if changed and row:
            self.touch_subject(row["subject"])
        return changed

    def edit_fact(self, fact_id: int, text: str) -> int | None:
        """A correction typed by the user: a new row, marked edited, that supersedes the old one."""
        old = self.fact(fact_id)
        if not old or not text.strip() or old["superseded_by"] or old["status"] == "rejected":
            return None             # only a fact in use (or waiting) can be corrected; history stays as it was
        new_id = self.add_fact(text, old["subject"], old["attr"], "edited:cockpit", kind=old["kind"], provenance="edited",
                               sensitive=old["sensitive"], cue=old["cue"])
        self.supersede(fact_id, new_id)
        return new_id

    def subjects(self) -> set[str]:
        """Every name the agent has memories under (subject ids, display names, aliases), except the
        user's own profile and preferences. The retrieval gate checks messages against this."""
        names = set()
        for s in self.subject_rows():
            if s["kind"] in ("profile", "preferences"):
                continue
            names.add(s["id"].replace("-", " "))
            names.add(s["name"].lower())
            names.update(a.lower() for a in s["aliases"])
        names.update(r["subject"] for r in self._rows(
            "SELECT DISTINCT subject FROM facts WHERE superseded_by IS NULL AND status='active' AND subject NOT IN ('', 'user', 'preferences')"))
        return {n for n in names if n}

    # ------------------------------------------------ subjects: what memories are filed under
    def subject_rows(self) -> list[dict[str, Any]]:
        rows = self._rows("SELECT * FROM subjects ORDER BY kind, name")
        for row in rows:
            row["aliases"] = json.loads(row["aliases"] or "[]")
        return rows

    def subject(self, subject_id: str) -> dict[str, Any] | None:
        rows = self._rows("SELECT * FROM subjects WHERE id=?", (subject_id,))
        if not rows:
            return None
        rows[0]["aliases"] = json.loads(rows[0]["aliases"] or "[]")
        return rows[0]

    def ensure_subject(self, subject_id: str, kind: str, name: str) -> dict[str, Any]:
        found = self.subject(subject_id)
        if found:
            return found
        now = time.time()
        self._run("INSERT OR IGNORE INTO subjects (id, kind, name, created, updated) VALUES (?,?,?,?,?)",
                  (subject_id, kind, name, now, now))
        return self.subject(subject_id)

    def touch_subject(self, subject_id: str) -> None:
        self._run("UPDATE subjects SET updated=? WHERE id=?", (time.time(), subject_id))

    def update_subject(self, subject_id: str, *, name: str | None = None, description: str | None = None,
                       aliases: list[str] | None = None, kind: str | None = None) -> bool:
        if not self.subject(subject_id):
            return False
        for column, value in (("name", name), ("description", description), ("kind", kind)):
            if value is not None:
                self._run(f"UPDATE subjects SET {column}=? WHERE id=?", (value.strip(), subject_id))
        if aliases is not None:
            clean = sorted({a.strip() for a in aliases if a.strip() and a.strip().lower() != subject_id})
            self._run("UPDATE subjects SET aliases=? WHERE id=?", (json.dumps(clean), subject_id))
        self.touch_subject(subject_id)
        return True

    def add_alias(self, subject_id: str, alias: str) -> bool:
        row = self.subject(subject_id)
        if not row or not alias.strip() or alias.strip().lower() in [a.lower() for a in row["aliases"]] + [row["name"].lower()]:
            return False
        return self.update_subject(subject_id, aliases=[*row["aliases"], alias.strip()])

    def merge_subjects(self, source: str, target: str) -> bool:
        """File everything under `source` under `target` instead, and keep the old name as an alias."""
        src, dst = self.subject(source), self.subject(target)
        if not src or not dst or source == target or "profile" in (src["kind"], dst["kind"]) or "preferences" in (src["kind"], dst["kind"]):
            return False
        self._run("UPDATE facts SET subject=? WHERE subject=?", (target, source))
        self.update_subject(target, aliases=[*dst["aliases"], src["name"], *src["aliases"]])
        self._run("DELETE FROM subjects WHERE id=?", (source,))
        return True

    def forget_subject(self, subject_id: str) -> int:
        """Delete every fact under a subject, and the subject. The user asked; nothing is kept."""
        ids = [r["id"] for r in self._rows("SELECT id FROM facts WHERE subject=?", (subject_id,))]
        for fact_id in ids:
            self._run("DELETE FROM fact_uses WHERE fact_id=?", (fact_id,))
        self._run("DELETE FROM facts WHERE subject=?", (subject_id,))
        if subject_id not in ("user", "preferences"):
            self._run("DELETE FROM subjects WHERE id=?", (subject_id,))
        return len(ids)

    # ------------------------------------------------ how each skill does when it is used
    def log_skill_use(self, skill: str, turn_id: str, ok: bool) -> None:
        self._run("INSERT OR REPLACE INTO skill_uses (skill, turn_id, ok, rating, created) VALUES (?,?,?,"
                  "COALESCE((SELECT rating FROM skill_uses WHERE skill=? AND turn_id=?), ''),?)",
                  (skill, turn_id, int(ok), skill, turn_id, time.time()))

    def rate_skill_uses(self, turn_id: str, rating: str) -> list[str]:
        """Your Good or Bad on a reply counts for every skill that turn used."""
        rows = self._rows("SELECT skill FROM skill_uses WHERE turn_id=?", (turn_id,))
        self._run("UPDATE skill_uses SET rating=? WHERE turn_id=?", ("up" if rating == "up" else "down", turn_id))
        return [r["skill"] for r in rows]

    def skill_stats(self) -> dict[str, dict[str, Any]]:
        out: dict[str, dict[str, Any]] = {}
        for r in self._rows("SELECT * FROM skill_uses ORDER BY created"):
            row = out.setdefault(r["skill"], {"uses": 0, "ok": 0, "failed": 0, "good": 0, "bad": 0, "last": 0.0, "last_turn": ""})
            row["uses"] += 1
            row["ok" if r["ok"] else "failed"] += 1
            if r["rating"] == "up":
                row["good"] += 1
            elif r["rating"] == "down":
                row["bad"] += 1
            row["last"], row["last_turn"] = r["created"], r["turn_id"]
        for row in out.values():
            row["needs_a_look"] = row["bad"] + row["failed"] >= 2 and (row["bad"] + row["failed"]) * 2 >= row["uses"]
        return out

    # ------------------------------------------------ which turn used which fact
    def log_uses(self, fact_ids: list[int], turn_id: str, how: str) -> None:
        now = time.time()
        for fact_id in fact_ids:
            self._run("INSERT OR IGNORE INTO fact_uses (fact_id, turn_id, how, created) VALUES (?,?,?,?)",
                      (fact_id, turn_id, how, now))

    def uses_of(self, fact_ids: list[int]) -> list[dict[str, Any]]:
        if not fact_ids:
            return []
        return self._rows(f"SELECT * FROM fact_uses WHERE fact_id IN ({','.join('?' * len(fact_ids))}) ORDER BY created DESC",
                          tuple(fact_ids))

    def search_facts(self, query: str, k: int = 5, mode: str = "hybrid", embedder: str = "hash",
                     report: dict[str, Any] | None = None, question: str = "", exclude: set[int] | None = None) -> list[Hit]:
        index = Index(embedders.get(embedder))
        for fact in self.facts():
            if exclude and fact["id"] in exclude:
                continue
            index.add(f"fact:{fact['id']}", fact["text"], {"kind": "fact", "subject": fact["subject"],
                                                            "sensitive": fact["sensitive"]},
                      boost=fact["subject"] if fact["subject"] not in ("user", "preferences") else "")
        hits = index.search(query, k=k, mode=mode, report=report, question=question)
        self.count_use([int(h.id.split(":")[1]) for h in hits])
        return hits

    def count_use(self, fact_ids: list[int]) -> None:
        if fact_ids:
            self._run(f"UPDATE facts SET uses=uses+1, last_used=? WHERE id IN ({','.join('?' * len(fact_ids))})",
                      (time.time(), *fact_ids))

    # ------------------------------------------------ episodic memory
    def add_episode(self, summary: str, session: str = "", day: str = "") -> int:
        return self._run("INSERT INTO episodes (day, summary, session, created) VALUES (?,?,?,?)",
                         (day or time.strftime("%Y-%m-%d"), summary, session, time.time())).lastrowid

    def episodes(self) -> list[dict[str, Any]]:
        return self._rows("SELECT * FROM episodes ORDER BY id DESC")

    def search_episodes(self, query: str, k: int = 2, embedder: str = "hash",
                        report: dict[str, Any] | None = None, question: str = "") -> list[Hit]:
        index = Index(embedders.get(embedder))
        for ep in self.episodes():
            index.add(f"episode:{ep['id']}", f"{ep['day']}: {ep['summary']}", {"kind": "episode", "day": ep["day"]})
        return index.search(query, k=k, strict=True, report=report, question=question)

    # ------------------------------------------------ the world the tools act on
    def add_event(self, title: str, day: str, at: str, attendees: list[str]) -> int:
        return self._run("INSERT INTO events_cal (title, day, time, attendees, created) VALUES (?,?,?,?,?)",
                         (title, day, at, json.dumps(attendees), time.time())).lastrowid

    def events(self, day_from: str = "", day_to: str = "") -> list[dict[str, Any]]:
        rows = self._rows("SELECT * FROM events_cal WHERE day>=? AND day<=? ORDER BY day, time",
                          (day_from or "0000", day_to or "9999"))
        for row in rows:
            row["attendees"] = json.loads(row["attendees"])
        return rows

    def add_note(self, text: str) -> int:
        return self._run("INSERT INTO notes (text, created) VALUES (?,?)", (text, time.time())).lastrowid

    def notes(self) -> list[dict[str, Any]]:
        return self._rows("SELECT * FROM notes ORDER BY id DESC")

    def add_outbox(self, recipient: str, body: str) -> int:
        return self._run("INSERT INTO outbox (recipient, body, created) VALUES (?,?,?)",
                         (recipient, body, time.time())).lastrowid

    def outbox(self) -> list[dict[str, Any]]:
        return self._rows("SELECT * FROM outbox ORDER BY id DESC")

    # ------------------------------------------------ idempotency + checkpoints
    def tool_result(self, idem_key: str) -> str | None:
        rows = self._rows("SELECT result FROM tool_log WHERE idem_key=?", (idem_key,))
        return rows[0]["result"] if rows else None

    def save_tool_result(self, idem_key: str, result: str) -> None:
        self._run("INSERT OR REPLACE INTO tool_log (idem_key, result, created) VALUES (?,?,?)",
                  (idem_key, result, time.time()))

    def save_checkpoint(self, turn_id: str, step: int, state: dict[str, Any]) -> None:
        self._run("INSERT OR REPLACE INTO checkpoints (turn_id, step, state, created) VALUES (?,?,?,?)",
                  (turn_id, step, json.dumps(state, ensure_ascii=False), time.time()))

    def last_checkpoint(self, turn_id: str) -> tuple[int, dict[str, Any]] | None:
        rows = self._rows("SELECT step, state FROM checkpoints WHERE turn_id=? ORDER BY step DESC LIMIT 1", (turn_id,))
        return (rows[0]["step"], json.loads(rows[0]["state"])) if rows else None

    def clear_checkpoints(self, turn_id: str) -> None:
        self._run("DELETE FROM checkpoints WHERE turn_id=?", (turn_id,))

    # ------------------------------------------------ housekeeping
    # ---------------------------------------------------------------- scheduled tasks
    def add_task(self, prompt: str, schedule: str, next_run: float | None, origin: str = "") -> int:
        return self._run("INSERT INTO tasks (prompt, schedule, next_run, origin, created) VALUES (?,?,?,?,?)",
                         (prompt, schedule, next_run, origin, time.time())).lastrowid

    def tasks(self) -> list[dict[str, Any]]:
        return self._rows("SELECT * FROM tasks ORDER BY id")

    def task(self, task_id: int) -> dict[str, Any] | None:
        rows = self._rows("SELECT * FROM tasks WHERE id=?", (task_id,))
        return rows[0] if rows else None

    def due_tasks(self, now: float) -> list[dict[str, Any]]:
        return self._rows("SELECT * FROM tasks WHERE enabled=1 AND next_run IS NOT NULL AND next_run<=? ORDER BY next_run", (now,))

    def claim_task(self, task_id: int, expected_next: float, new_next: float | None) -> bool:
        """Move a due task's next run forward, but only if nobody else already did.
        Two processes (the web server and a chat gateway) may both be watching the
        clock; this compare-and-set is what stops a task from running twice."""
        return self._run("UPDATE tasks SET next_run=? WHERE id=? AND next_run=?", (new_next, task_id, expected_next)).rowcount == 1

    def finish_task(self, task_id: int, status: str, reply: str, turn_id: str, when: float) -> None:
        self._run("UPDATE tasks SET last_run=?, last_status=?, last_reply=?, last_turn=?, runs=runs+1 WHERE id=?",
                  (when, status, reply[:4000], turn_id, task_id))

    def set_task(self, task_id: int, *, enabled: bool | None = None, next_run: float | None = None) -> bool:
        if enabled is not None:
            self._run("UPDATE tasks SET enabled=? WHERE id=?", (int(enabled), task_id))
        if next_run is not None:
            self._run("UPDATE tasks SET next_run=? WHERE id=?", (next_run, task_id))
        return self.task(task_id) is not None

    def delete_task(self, task_id: int) -> bool:
        return self._run("DELETE FROM tasks WHERE id=?", (task_id,)).rowcount == 1

    def add_delivery(self, origin: str, body: str) -> int:
        return self._run("INSERT INTO deliveries (origin, body, created) VALUES (?,?,?)", (origin, body, time.time())).lastrowid

    def take_deliveries(self, channel: str) -> list[dict[str, Any]]:
        """Results waiting for one chat channel. Each row is handed out once."""
        with self._lock:
            rows = self._rows("SELECT * FROM deliveries WHERE sent=0 AND origin LIKE ? ORDER BY id", (channel + ":%",))
            for row in rows:
                self._run("UPDATE deliveries SET sent=1 WHERE id=?", (row["id"],))
        return rows

    def counts(self) -> dict[str, int]:
        tables = ("messages", "facts", "episodes", "events_cal", "notes", "outbox", "tasks", "subjects")
        out = {t: self._rows(f"SELECT COUNT(*) AS n FROM {t}")[0]["n"] for t in tables}
        out["facts_live"] = self._rows("SELECT COUNT(*) AS n FROM facts WHERE superseded_by IS NULL AND status='active'")[0]["n"]
        out["facts_pending"] = self._rows("SELECT COUNT(*) AS n FROM facts WHERE superseded_by IS NULL AND status='pending'")[0]["n"]
        out["facts_replaced"] = self._rows("SELECT COUNT(*) AS n FROM facts WHERE superseded_by IS NOT NULL")[0]["n"]
        return out

    def reset(self) -> None:
        """Wipe everything. Only ever called on an explicit user request."""
        with self._lock:
            for table in ("messages", "sessions", "facts", "episodes", "events_cal", "notes",
                          "outbox", "tool_log", "checkpoints", "tasks", "deliveries", "subjects", "fact_uses", "skill_uses"):
                self._db.execute(f"DELETE FROM {table}")
            self._db.commit()

    # ------------------------------------------------ export and import: memory you can carry
    def export_memory(self) -> dict[str, Any]:
        """Everything long-term, as one JSON document: subjects, every fact with its history, episodes."""
        return {"format": "loopwright-memory", "version": 1, "exported": time.strftime("%Y-%m-%dT%H:%M:%S"),
                "subjects": self.subject_rows(),
                "facts": self.facts(include_superseded=True, include_pending=True),
                "episodes": self.episodes()}

    def import_memory(self, data: dict[str, Any]) -> dict[str, int]:
        """Merge an export into this store. Subjects are matched by id; a fact already present (same
        subject and text) is skipped; history links are rebuilt with the new row numbers."""
        if not isinstance(data, dict) or data.get("format") != "loopwright-memory":
            raise ValueError("not a Loopwright memory export (it needs \"format\": \"loopwright-memory\")")
        added = {"subjects": 0, "facts": 0, "skipped": 0, "episodes": 0}
        # a subject in the export that this store knows under another name (it was merged here, say) maps onto it
        names = {}
        for row in self.subject_rows():
            for name in (row["id"], row["name"], *row["aliases"]):
                names.setdefault(name.lower(), row["id"])
        into: dict[str, str] = {}
        for s in data.get("subjects", []):
            sid = str(s.get("id", ""))
            if not sid:
                raise ValueError("a subject in the export has no id")
            if not self.subject(sid) and str(s.get("name", "")).lower() in names:
                into[sid] = names[str(s["name"]).lower()]
                continue
            if not self.subject(sid):
                self.ensure_subject(sid, str(s.get("kind", "topic")), str(s.get("name", sid)))
                added["subjects"] += 1
            row = self.subject(sid)
            self.update_subject(row["id"], description=row["description"] or str(s.get("description", "")),
                                aliases=[*row["aliases"], *[str(a) for a in s.get("aliases", [])]])
        known = {(f["subject"], f["text"].lower()) for f in self.facts(include_superseded=True, include_pending=True)}
        new_ids: dict[int, int] = {}
        for f in sorted(data.get("facts", []), key=lambda r: r.get("id", 0)):
            key = (into.get(str(f.get("subject", "")), str(f.get("subject", ""))), str(f.get("text", "")).lower())
            if not key[1] or key in known:
                added["skipped"] += 1
                continue
            new_ids[int(f.get("id", 0))] = self.add_fact(
                str(f["text"]), key[0], str(f.get("attr", "")), str(f.get("source", "") or "imported"),
                kind=str(f.get("kind", "fact")), provenance="imported" if f.get("provenance", "stated") == "stated" else str(f["provenance"]),
                status=str(f.get("status", "active")), sensitive=str(f.get("sensitive", "")), cue=str(f.get("cue", "")),
                why_pending=str(f.get("why_pending", "")))
            known.add(key)
            added["facts"] += 1
        for f in data.get("facts", []):
            old, new = int(f.get("id", 0)), int(f.get("superseded_by") or 0)
            if old in new_ids and new in new_ids:
                self.supersede(new_ids[old], new_ids[new])
        have = {(e["day"], e["summary"]) for e in self.episodes()}
        for e in data.get("episodes", []):
            if (e.get("day"), e.get("summary")) not in have and e.get("summary"):
                self.add_episode(str(e["summary"]), str(e.get("session", "")), str(e.get("day", "")))
                added["episodes"] += 1
        return added
