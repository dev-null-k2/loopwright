"""The web gateway: serves the cockpit and streams each turn's events to it.

While the server runs it is also the scheduler's clock: a background thread
checks every twenty seconds for scheduled tasks that are due.

Standard library only. One endpoint matters most:

    POST /api/chat   runs a turn and streams its events as Server-Sent Events,
                     one JSON object per step, as they happen

The browser does not need the events slowly; it queues them and plays them at
a readable pace (see web/js/player.js). Replay of an old run reads the same
events from its trace file through GET /api/runs/<id>.

Local-server hardening, because a server on localhost is reachable by any
web page you visit:
  - binds to 127.0.0.1 only
  - rejects requests whose Host header is not localhost (DNS rebinding)
  - rejects state-changing requests whose Origin is another site (CSRF)

`loopwright serve --lan` opens it to other devices, for using the cockpit from
a phone. The agent keeps running on this machine; the phone is only a screen.
Because the agent can read your memory and run tools, every request from
another device must carry an access key: the link printed at start-up contains
it, the first visit stores it in a cookie, and anything without it gets a 403.

`loopwright serve --tunnel` (or `--public-url`) gives it a public HTTPS address,
and lets one more client in: the public cockpit page (PUBLIC_PAGE, a static
site). Opened with a connect link, that page talks to this server from another
origin. It is allowed only while a key exists, only from that one origin, and
only when each request carries the key in a header, so no other site can ride
along on it.

Long answers are normally streamed (Server-Sent Events). Some things between a
phone and this server hold a stream back until it ends, Cloudflare's quick
tunnels among them, and a phone that locks its screen drops it. So every
streaming endpoint can also be asked to run as a job: the work carries on in
the background and the page collects its messages with ordinary short requests.
"""

from __future__ import annotations

import datetime as dt
import hmac
import json
import mimetypes
import os
import re
import secrets
import socket
import sqlite3
import threading
import time
import webbrowser
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any
from urllib.parse import parse_qs, quote, urlparse

from loopwright import __version__, agui, otel, qr, runs_import, scheduler, share, tunnel, workflows, workshop
from loopwright.config import PACKAGE_DIR, Options, home_dir
from loopwright.context import IDENTITY, load_identity
from loopwright.evals import compare as eval_compare
from loopwright.evals import mine as eval_mine
from loopwright.evals import runner as eval_runner
from loopwright.events import STAGES, list_traces, read_trace, trace_dir
from loopwright.gateways.chat import CHANNELS
from loopwright.harness import Agent
from loopwright.learn import PILLARS, coach, load_concepts, load_interview, load_lessons
from loopwright.memory import importers, skill_learning, skill_safety
from loopwright.memory import skills as sk
from loopwright.memory import subjects as subj
from loopwright.memory.skills import delete_skill, export_skills, fetch_skill, install_skill, load_skills, save_skill
from loopwright.models import pricing
from loopwright.models.gateway import ModelGateway, available_providers, pick_provider
from loopwright.tools.browser import find_chrome
from loopwright.tools.plugins import OPT_IN, PROJECT_TOOLS, add_mcp_server, read_mcp_config, remove_mcp_server, set_tool_enabled

WEB = PACKAGE_DIR / "web"
APPROVAL_TIMEOUT_S = 180
SOURCE_SUFFIXES = {".py", ".md", ".toml", ".js", ".jsonl", ".txt"}
PUBLIC_PAGE = "https://dev-null-k2.github.io/loopwright/"       # the static cockpit; LOOPWRIGHT_PAGE points at your own copy
JOB_WAIT_S = 20.0           # how long one poll waits for the next message
JOB_GATHER_S = 0.15          # how long a poll collects pieces of a streamed reply before answering
JOB_KEEP_S = 600.0           # how long a finished job's messages stay collectable
FORWARDED = ("X-Forwarded-For", "X-Forwarded-Host", "X-Real-Ip", "Forwarded", "Cf-Connecting-Ip")


def handbook() -> dict[str, Any]:
    concepts = load_concepts()
    return {"concepts": concepts, "interview": load_interview(), "lessons": load_lessons(), "pillars": PILLARS,
            "exercises": workshop.load_exercises(), "levels": workshop.LEVELS,
            "stages": {k: {"label": v[0], "pillar": v[1], "file": v[2]} for k, v in STAGES.items()},
            "kinds": {kind: c["id"] for c in concepts for kind in c.get("kinds", [])}}


class Job:
    """One piece of streamed work (a turn, an eval run) whose messages are collected by polling."""

    def __init__(self) -> None:
        self.id = secrets.token_hex(8)
        self.messages: list[dict[str, Any]] = []
        self.done = False
        self.changed = threading.Condition()
        self.ended = 0.0

    def send(self, message: dict[str, Any]) -> None:
        with self.changed:
            self.messages.append(message)
            self.changed.notify_all()

    def finish(self) -> None:
        with self.changed:
            self.done, self.ended = True, time.monotonic()
            self.changed.notify_all()

    def read(self, after: int, wait: float = JOB_WAIT_S) -> dict[str, Any]:
        """Messages from number `after` on. Waits a while for the next one, so polling is not a busy loop."""
        with self.changed:
            self.changed.wait_for(lambda: len(self.messages) > after or self.done, timeout=wait)
            # A streamed reply is hundreds of tiny messages. Answering each poll with one word would mean a
            # request per word, so while only pieces of the reply are waiting, gather them for a moment first.
            ends = time.monotonic() + JOB_GATHER_S
            while not self.done and all(m.get("type") == "delta" for m in self.messages[after:]):
                left = ends - time.monotonic()
                if left <= 0 or not self.changed.wait(left):
                    break
            return {"messages": self.messages[after:], "next": len(self.messages), "done": self.done}


UPLOAD_LIMIT = 20_000_000          # bytes in one attached file (sent as base64, so about 27 MB over the wire)


class App:
    def __init__(self, home: Path | None = None):
        self.root = Path(home) if home else home_dir()
        self._agents: dict[str, Agent] = {"main": Agent(self.root)}
        self.space = "main"                                 # which agent the current request is about
        self._pending: dict[str, dict[str, Any]] = {}      # call_id -> {"event": threading.Event, "approved": bool}
        self._jobs: dict[str, Job] = {}
        self._lock = threading.Lock()

    # ---- spaces: "main" is your agent; "classroom" is a scratch copy the lessons run in,
    #      wiped at the start of each lesson so they never touch your real memory
    def use(self, space: str) -> App:
        view = App.__new__(App)
        view.__dict__ = {**self.__dict__, "space": "classroom" if space == "classroom" else "main"}
        return view

    @property
    def home(self) -> Path:
        return self.root if self.space == "main" else self.root / "classroom"

    @property
    def agent(self) -> Agent:
        with self._lock:
            if self.space not in self._agents:
                self._agents[self.space] = Agent(self.home)
            return self._agents[self.space]

    def reset_classroom(self) -> None:
        import shutil
        with self._lock:
            old = self._agents.pop("classroom", None)
            if old:
                old.store.close()
            shutil.rmtree(self.root / "classroom", ignore_errors=True)

    # ---- approvals: the turn's thread waits here until the browser answers
    def wait_for_approval(self, request: dict[str, Any]) -> bool | str:
        """True, False, or "session": yes, and do not ask again for this tool in this conversation."""
        slot = {"event": threading.Event(), "approved": False}
        with self._lock:
            self._pending[request["call_id"]] = slot
        slot["event"].wait(APPROVAL_TIMEOUT_S)              # no answer in time counts as "no"
        with self._lock:
            self._pending.pop(request["call_id"], None)
        return slot["approved"]

    def answer_approval(self, call_id: str, approved: bool, remember: bool = False) -> bool:
        with self._lock:
            slot = self._pending.get(call_id)
        if not slot:
            return False
        slot["approved"] = "session" if approved and remember else approved
        slot["event"].set()
        return True

    # ---- jobs: streamed work that the page collects by polling
    def start_job(self, work: Any) -> Job:
        job = Job()
        with self._lock:
            now = time.monotonic()
            for old in [j for j in self._jobs.values() if j.done and now - j.ended > JOB_KEEP_S]:
                del self._jobs[old.id]
            self._jobs[job.id] = job

        def run() -> None:
            try:
                work(job.send)
            finally:
                job.finish()

        threading.Thread(target=run, daemon=True, name=f"job-{job.id}").start()
        return job

    def job(self, job_id: str) -> Job | None:
        with self._lock:
            return self._jobs.get(job_id)

    def health(self) -> dict[str, Any]:
        return {"version": __version__, "providers": available_providers(), "default_provider": pick_provider("auto"),
                "home": str(self.home), "counts": self.agent.store.counts(), "options": Options().to_dict(),
                "static": False, "browser": bool(find_chrome())}

    def automations(self) -> dict[str, Any]:
        when = lambda ts: dt.datetime.fromtimestamp(ts).strftime("%a %Y-%m-%d %H:%M") if ts else ""  # noqa: E731
        tasks = [{**t, "enabled": bool(t["enabled"]), "next": when(t["next_run"]), "last": when(t["last_run"]),
                  "runs_text": scheduler.describe(t["schedule"])} for t in self.agent.store.tasks()]
        channels = [{"name": name, "configured": bool(os.environ.get(token)), "allowed": bool(os.environ.get(allow)),
                     "token_var": token, "allow_var": allow, "how": how, "command": f"loopwright {name}"}
                    for name, (token, allow, how) in CHANNELS.items()]
        return {"tasks": tasks, "workflows": [w.to_json() for w in workflows.load_all(self.home).values()],
                "channels": channels, "workflows_folder": str(self.home / "workflows")}

    def compare_report(self) -> dict[str, Any] | None:
        for path in (self.root / "compare" / "compare.json", PACKAGE_DIR.parent / "results" / "compare" / "compare.json"):
            if path.is_file():
                return json.loads(path.read_text(encoding="utf-8"))
        return None

    def compare_trace(self, slug: str, case_id: str) -> dict[str, Any] | None:
        clean = lambda text: "".join(ch for ch in text if ch.isalnum() or ch == "-")  # noqa: E731
        for root in (self.root / "compare" / "traces", PACKAGE_DIR.parent / "results" / "compare" / "traces"):
            path = root / clean(slug) / f"{clean(case_id)}.jsonl"
            if path.is_file():
                return read_trace(path)
        return None

    def memory(self) -> dict[str, Any]:
        store = self.agent.store
        index_text, rows = subj.index(store)
        profile, preferences = subj.always_on(store)
        everything = subj.section_text("", [f for f in store.facts() if f["subject"] not in ("user", "preferences")])
        return {"subjects": subj.catalog(store), "review": store.pending_facts(),
                "index": {"text": index_text, "tokens": subj.tokens(index_text), "subjects": len(rows),
                          "tokens_if_all": subj.tokens(everything),
                          "always_tokens": subj.tokens(subj.section_text("", profile + preferences))},
                "folder": str(self.home / "memory"),
                "facts": store.facts(include_superseded=True, include_pending=True), "episodes": store.episodes(),
                "events": store.events(), "notes": store.notes(), "outbox": store.outbox(),
                "skills": self.skills()["skills"], "drafts": len(sk.load_drafts(self.home)),
                "identity": load_identity(self.home), "identity_is_custom": (self.home / "IDENTITY.md").is_file(),
                "pending": store.pending_consolidation(),
                "counts": store.counts(), "db": str(store.path)}

    # ---- skills: the live ones with how they have done, the drafts waiting for you, and the hubs
    def skills(self) -> dict[str, Any]:
        stats = self.agent.store.skill_stats()
        blank = {"uses": 0, "ok": 0, "failed": 0, "good": 0, "bad": 0, "last": 0.0, "last_turn": "", "needs_a_look": False}
        live = [{**s.to_json(self.home), "stats": stats.get(s.name, blank),
                 "versions": len(list((self.home / "skills" / s.name / "history").glob("v*.md")))}
                for s in load_skills(self.home)]
        quarantined = [{**s.to_json(self.home), "quarantine": skill_safety.quarantined(self.home, s.name), "stats": stats.get(s.name, blank)}
                       for s in sk.load_quarantined(self.home)]
        return {"skills": live, "drafts": [sk.draft_view(self.home, d) for d in sk.load_drafts(self.home)],
                "quarantined": quarantined, "hubs": sk.hubs(self.home), "learning": True}

    def import_files(self, body: dict[str, Any]) -> tuple[str, list[tuple[str, str]]]:
        """What to import: files sent from the page, text pasted into it, or the files found in a source's default
        places on this computer (only those places: the page cannot name any other path)."""
        source = str(body.get("source", ""))
        if source not in importers.SOURCES:
            raise ValueError(f"pick a source: {', '.join(importers.SOURCES)}")
        if body.get("data") is not None and source == "loopwright":
            return source, [("export.json", json.dumps(body["data"]))]
        if body.get("detected"):
            found = next((f for f in importers.detect() if f["source"] == source), None)
            if not found:
                raise ValueError(f"no {importers.SOURCES[source]['label']} memory found in its usual places")
            return source, importers.read_paths([f["path"] for f in found["files"]])
        files, total = [], 0
        for item in body.get("files") or []:
            name, text = str(item.get("name", "pasted.txt"))[:200], str(item.get("text", ""))
            total += len(text)
            if total > importers.MAX_BYTES or len(files) >= importers.MAX_FILES:
                raise ValueError(f"more than {importers.MAX_FILES} files or {importers.MAX_BYTES // 1_000_000} MB")
            files.append((name, text))
        if str(body.get("text", "")).strip():
            files.append(("pasted.txt", str(body["text"])))
        if not files:
            raise ValueError("nothing to import: choose files, paste text, or use what was found on this computer")
        return source, files

    def subject_page(self, subject_id: str) -> dict[str, Any] | None:
        """One subject with everything about it: its facts and their history, the turns that used each, its file."""
        store = self.agent.store
        row = store.subject(subject_id)
        if not row:
            return None
        facts = store.facts_about(subject_id, include_superseded=True, include_pending=True)
        uses = store.uses_of([f["id"] for f in facts])
        turns: dict[str, dict[str, Any]] = {}
        for use in uses:
            turn = turns.setdefault(use["turn_id"], {"turn_id": use["turn_id"], "facts": [], "how": set(), "at": use["created"]})
            turn["facts"].append(use["fact_id"])
            turn["how"].add(use["how"])
        for turn in turns.values():
            file = trace_dir(self.home) / f"{turn['turn_id']}.jsonl"
            turn["how"] = sorted(turn["how"])
            turn["message"], turn["reply"] = "", ""
            if file.is_file():
                try:
                    trace = read_trace(file)
                    turn["message"], turn["reply"] = trace["turn"].get("message", ""), trace["end"].get("reply", "")[:240]
                except (OSError, ValueError):
                    pass
        for f in facts:
            f["turns"] = sum(1 for u in uses if u["fact_id"] == f["id"])
            f["from_turn"] = f["source"].split(":", 1)[1] if ":" in f["source"] and f["source"].split(":", 1)[0] in ("remember", "consolidation", "import") else ""
        info = next((c for c in subj.catalog(store) if c["id"] == subject_id), {**row, "facts": 0, "pending": 0, "cues": [], "summary": ""})
        return {"subject": info, "facts": facts, "turns": sorted(turns.values(), key=lambda t: -t["at"])[:50],
                "file": subj.file_for(row), "text": subj.render(store, row), "names": subj.names_of(row)}

    def changed_memory(self) -> None:
        """After an edit made in the cockpit (not in a turn): rewrite the readable copy."""
        subj.mirror(self.agent.store, self.home)

    # ---- the Data tab: the agent's whole state, read-only
    def data_tables(self) -> dict[str, Any]:
        con = sqlite3.connect(Path(self.agent.store.path).resolve().as_uri() + "?mode=ro", uri=True)
        try:
            out = []
            for (name,) in con.execute("SELECT name FROM sqlite_master WHERE type='table' ORDER BY name").fetchall():
                columns = [r[1] for r in con.execute(f"PRAGMA table_info({name})").fetchall()]
                out.append({"name": name, "rows": con.execute(f"SELECT COUNT(*) FROM {name}").fetchone()[0], "columns": columns})
            return {"tables": out, "db": str(self.agent.store.path)}
        finally:
            con.close()

    def data_query(self, sql: str, limit: int = 200) -> dict[str, Any]:
        """Run one read-only query. The file is opened read-only and the connection is query_only, so even a
        statement that slipped past the check below could not change anything."""
        sql = sql.strip().rstrip(";").strip()
        if not sql:
            raise ValueError("write a query, e.g. SELECT * FROM facts")
        if ";" in sql:
            raise ValueError("one statement at a time")
        if not re.match(r"^(select|with|pragma\s+table_info)\b", sql, re.I):
            raise ValueError("this console is read-only: SELECT, WITH or PRAGMA table_info only")
        con = sqlite3.connect(Path(self.agent.store.path).resolve().as_uri() + "?mode=ro", uri=True)
        started = time.monotonic()
        con.set_progress_handler(lambda: 1 if time.monotonic() - started > 3 else 0, 10_000)
        try:
            con.execute("PRAGMA query_only = ON")
            cur = con.execute(sql)
            columns = [d[0] for d in cur.description or []]
            rows = cur.fetchmany(limit + 1)
        except sqlite3.Error as exc:
            raise ValueError(f"SQLite said: {exc}") from exc
        finally:
            con.close()
        cell = lambda v: (v[:2000] + "…" if len(v) > 2000 else v) if isinstance(v, str) else v if isinstance(v, (int, float)) or v is None \
            else f"<{len(v)} bytes>" if isinstance(v, bytes) else repr(v)      # noqa: E731
        clean = [[cell(v) for v in r] for r in rows[:limit]]
        return {"columns": columns, "rows": clean, "truncated": len(rows) > limit, "ms": int((time.monotonic() - started) * 1000)}

    # ---- a real model for the coach and the judge, or None on the scripted one
    def side_model(self, provider: str = "auto") -> tuple[Any, str, str]:
        """A callable(prompt) -> text on a real model for the coach and the judge, plus which model it is.
        On the scripted model the callable is None: those jobs then say so instead of pretending."""
        from loopwright.events import Recorder
        injected = list(self.agent._providers) if getattr(self.agent, "_providers", None) else None
        gateway = ModelGateway(Options.from_dict({"provider": provider or "auto", "fast": True}), Recorder(),
                               home=self.home, providers=injected)
        return gateway.small("judge"), gateway.primary.name, gateway.primary.model

    def tools(self) -> dict[str, Any]:
        agent = self.agent
        rows = [{"name": t.name, "description": t.description, "effect": t.effect, "untrusted": t.untrusted,
                 "private": t.private, "parameters": t.parameters, "enabled": t.name not in agent.disabled_tools,
                 "opt_in": t.name in OPT_IN, "project_tool": t.name in PROJECT_TOOLS,
                 "origin": "mcp" if "__" in t.name and t.name in agent._extension_tools else
                           "yours" if t.name in agent._extension_tools else "built in"}
                for t in agent.registry._tools.values()]
        return {"tools": rows, "mcp": agent.mcp_status, "plugins": agent.plugin_status,
                "mcp_config": read_mcp_config(self.home).get("servers", {}), "tools_folder": str(self.home / "tools")}

    def overview(self) -> dict[str, Any]:
        """All-time numbers, computed from the trace files: the traces are the source of truth."""
        turns, ms, tokens, cost, known_cost, steps = 0, 0, 0, 0.0, True, 0
        gate = {"retrieve": 0, "skip": 0}
        tools: dict[str, dict[str, int]] = {}
        advice: dict[str, dict[str, Any]] = {}             # cost.advice across every turn: what would have saved the most
        for path in trace_dir(self.home).glob("*.jsonl"):
            try:
                trace = read_trace(path)
            except (OSError, json.JSONDecodeError):
                continue
            if trace["turn"].get("imported"):           # another agent's run, brought in to replay: not this agent's numbers
                continue
            receipt = trace["end"].get("receipt") or {}
            turns += 1
            steps += len(trace["events"])
            ms += receipt.get("duration_ms", 0)
            tokens += receipt.get("tokens_in", 0) + receipt.get("tokens_out", 0)
            if receipt.get("cost_usd") is None:
                known_cost = False
            else:
                cost += receipt["cost_usd"]
            for e in trace["events"]:
                if e["kind"] == "memory.gate" and e["data"].get("mode") != "off":
                    gate["retrieve" if e["data"].get("retrieve") else "skip"] += 1
                elif e["kind"] == "cost.advice":
                    for tip in e["data"].get("tips", []):
                        row = advice.setdefault(tip["kind"], {"kind": tip["kind"], "turns": 0, "tokens": 0, "how": tip.get("how", ""), "say": tip["say"]})
                        row["turns"] += 1
                        row["tokens"] += tip.get("tokens", 0)
                elif e["kind"] in ("tool.run", "tool.error", "toolgate.refuse") and e.get("span") == "main":
                    row = tools.setdefault(e["data"].get("tool", "?"), {"ran": 0, "failed": 0, "refused": 0})
                    row[{"tool.run": "ran", "tool.error": "failed", "toolgate.refuse": "refused"}[e["kind"]]] += 1
        return {"turns": turns, "avg_ms": round(ms / turns) if turns else 0, "tokens": tokens, "steps": steps,
                "cost_usd": round(cost, 4) if known_cost else None, "gate": gate,
                "tools": [{"name": k, **v} for k, v in sorted(tools.items(), key=lambda kv: -kv[1]["ran"])],
                "tool_calls": sum(v["ran"] + v["failed"] for v in tools.values()), "counts": self.agent.store.counts(),
                "advice": sorted(advice.values(), key=lambda a: -a["tokens"])}

    def eval_report(self) -> dict[str, Any] | None:
        for path in (self.root / "evals" / "eval-report.json", PACKAGE_DIR.parent / "results" / "eval-report.json"):
            if path.is_file():
                return json.loads(path.read_text(encoding="utf-8"))
        return None

    def eval_trace(self, case_id: str) -> dict[str, Any] | None:
        safe = "".join(ch for ch in case_id if ch.isalnum() or ch == "-")
        for root in (self.root / "evals" / "traces", PACKAGE_DIR.parent / "results" / "traces"):
            if (root / f"{safe}.jsonl").is_file():
                return read_trace(root / f"{safe}.jsonl")
        return None


def lan_address() -> str:
    """This machine's address on the local network (no packet is sent to find it)."""
    probe = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    try:
        probe.connect(("10.255.255.255", 1))
        return probe.getsockname()[0]
    except OSError:
        return "127.0.0.1"
    finally:
        probe.close()


def kept_key(home: Path) -> str:
    """The same access key on every start, for a server whose link should not change. Readable only by you."""
    file = Path(home) / "access_key"
    if file.is_file() and len(file.read_text().strip()) >= 12:
        return file.read_text().strip()
    file.parent.mkdir(parents=True, exist_ok=True)
    file.touch(mode=0o600)
    file.write_text(secrets.token_hex(12))
    return file.read_text()


def page_origin(page: str) -> str:
    url = urlparse(page)
    return f"{url.scheme}://{url.netloc}"


def phone_link(page: str, address: str, key: str, wake: str = "") -> str:
    """The public page, told where this server is. The address and key sit after the #, which
    a browser never sends to the site that hosts the page. `wake` is an address that starts the
    machine when it is asleep (a codespace's own page); the public page offers it as a button."""
    link = f"{page}#connect={quote(address.rstrip('/'), safe=':/')}&key={key}"
    return link + (f"&wake={quote(wake, safe=':/')}" if wake else "")


def _same(given: str, key: str) -> bool:
    return bool(key) and hmac.compare_digest(given.encode("utf-8", "replace"), key.encode())


def make_handler(root_app: App, access_key: str = "", pages: tuple[str, ...] = (), own: tuple[str, ...] = (),
                 log_requests: bool = False) -> type[BaseHTTPRequestHandler]:
    """`pages`: origins of the public cockpit page allowed to call in. `own`: this server's own public
    origins (the address a tunnel or forwarder gives it), where the Host header may not match."""
    class Handler(BaseHTTPRequestHandler):
        server_version = f"loopwright/{__version__}"

        def log_message(self, format: str, *args: Any) -> None:
            """Quiet unless asked: one line per request, with the key never written down."""
            if log_requests:
                line = re.sub(r"key=[^&\s\"]+", "key=…", format % args)
                print(f"{dt.datetime.now():%H:%M:%S}  {line}", flush=True)

        # ------------------------------------------------ plumbing
        def _local(self) -> bool:
            """Asked for by this machine itself, and not through a tunnel that happens to end here."""
            host = (self.headers.get("Host") or "").split(":")[0]
            if any(self.headers.get(name) for name in FORWARDED):
                return False
            return host in ("127.0.0.1", "localhost", "[::1]") and self.client_address[0] in ("127.0.0.1", "::1")

        def _page(self) -> str:
            """The public cockpit page calling from its own origin. Only while a key exists."""
            origin = self.headers.get("Origin") or ""
            return origin if access_key and origin in pages else ""

        def _key_header(self) -> bool:
            return _same(self.headers.get("X-Loopwright-Key") or "", access_key)

        def _has_key(self) -> bool:
            cookies = dict(pair.strip().split("=", 1) for pair in (self.headers.get("Cookie") or "").split(";") if "=" in pair)
            return _same(cookies.get("lw_key", ""), access_key) or self._key_header()

        def _host_ok(self) -> bool:
            """Local requests need the right Host header. Requests from another device, or from
            the public page, need the access key instead."""
            if self._page():
                return self._key_header()
            return self._local() or self._has_key()

        def _origin_ok(self) -> bool:
            origin = self.headers.get("Origin")
            if not origin:
                return True
            if self._page():
                return self._key_header()        # a header a foreign site cannot set, unlike a cookie
            if urlparse(origin).hostname in ("127.0.0.1", "localhost", "::1"):
                return True
            return self._has_key() and (origin in own or urlparse(origin).netloc == (self.headers.get("Host") or ""))

        def _sign_in(self, url) -> bool:
            """A first visit from another device: `/?key=...` stores the key in a cookie and reloads without it."""
            given = (parse_qs(url.query).get("key") or [""])[0]
            if not access_key or not given:
                return False
            if not _same(given, access_key):
                time.sleep(1)                     # make guessing slow
                self._json({"error": "wrong key"}, 403)
                return True
            self.send_response(303)
            self.send_header("Location", url.path or "/")
            self.send_header("Set-Cookie", f"lw_key={access_key}; Path=/; HttpOnly; SameSite=Lax; Max-Age=2592000")
            self.end_headers()
            return True

        def end_headers(self) -> None:
            page = self._page()
            if page:                              # lets the public page read the answer
                self.send_header("Access-Control-Allow-Origin", page)
                self.send_header("Vary", "Origin")
            super().end_headers()

        def do_OPTIONS(self) -> None:
            """The browser's question before a cross-origin request: may this page call you?"""
            self.send_response(204 if self._page() else 403)
            if self._page():
                self.send_header("Access-Control-Allow-Methods", "GET, POST, DELETE")
                self.send_header("Access-Control-Allow-Headers", "content-type, x-loopwright-key")
                self.send_header("Access-Control-Max-Age", "600")
            self.send_header("Content-Length", "0")
            self.end_headers()

        def _refuse(self) -> None:
            if self._page() or self.headers.get("X-Loopwright-Key"):
                time.sleep(1)                     # make guessing slow
                return self._json({"error": "wrong or expired key: open the newest link your computer printed"}, 403)
            self._json({"error": "this cockpit is private: open the link with its key, from `loopwright serve --lan` or `--tunnel`"}, 403)

        def _json(self, data: Any, status: int = 200) -> None:
            body = json.dumps(data, ensure_ascii=False, default=str).encode()
            self.send_response(status)
            self.send_header("Content-Type", "application/json; charset=utf-8")
            self.send_header("Content-Length", str(len(body)))
            self.send_header("Cache-Control", "no-store")
            self.end_headers()
            self.wfile.write(body)

        def _body(self, limit: int = 1_000_000) -> dict[str, Any]:
            length = int(self.headers.get("Content-Length") or 0)
            if not length or length > limit:
                return {}
            try:
                data = json.loads(self.rfile.read(length))
                return data if isinstance(data, dict) else {}
            except json.JSONDecodeError:
                return {}

        def _sse_start(self) -> None:
            self.send_response(200)
            self.send_header("Content-Type", "text/event-stream; charset=utf-8")
            self.send_header("Cache-Control", "no-store")
            self.send_header("X-Accel-Buffering", "no")
            self.end_headers()

        def _stream(self, body: dict[str, Any], work: Any) -> None:
            """Run `work(send)`. Streamed over this response, or as a job when the page asks to poll."""
            if body.get("poll"):
                return self._json({"job": root_app.start_job(work).id})
            self._sse_start()
            work(self._sse)

        def _sse(self, data: dict[str, Any]) -> None:
            try:
                self.wfile.write(f"data: {json.dumps(data, ensure_ascii=False, default=str)}\n\n".encode())
                self.wfile.flush()
            except (BrokenPipeError, ConnectionResetError, OSError):
                pass                                    # the tab was closed; the turn still finishes and is traced

        # ------------------------------------------------ GET
        def do_GET(self) -> None:
            url = urlparse(self.path)
            if not self._local() and self._sign_in(url):
                return
            if not self._host_ok():
                return self._refuse()
            path = url.path
            app = root_app.use(parse_qs(url.query).get("space", ["main"])[0])
            if path.startswith("/api/jobs/"):
                job = root_app.job(path.rsplit("/", 1)[-1])
                if not job:
                    return self._json({"error": "no such job"}, 404)
                after = (parse_qs(url.query).get("after") or ["0"])[0]
                return self._json(job.read(int(after) if after.isdigit() else 0))
            if path == "/api/health":
                return self._json(app.health())
            if path == "/api/handbook":
                return self._json(handbook())
            if path == "/api/workshop":
                return self._json(workshop.overview(root_app.home))
            if path == "/api/runs":
                return self._json({"runs": list_traces(app.home)})
            if path == "/api/runs/found":                 # Claude Code and Codex sessions on this computer (their usual places only)
                return self._json({"found": runs_import.detect() if self._local() else []})
            if path.startswith("/api/runs/"):
                name = "".join(ch for ch in path.rsplit("/", 1)[1] if ch.isalnum() or ch == "-")
                file = trace_dir(app.home) / f"{name}.jsonl"
                if not file.is_file():
                    return self._json({"error": "no such run"}, 404)
                trace = read_trace(file)
                trace["end"].pop("conversation", None)      # the model.call events already show each prompt; forks read it here
                return self._json(trace)
            if path.startswith("/api/shots/"):
                return self._shot(app, path.rsplit("/", 1)[1])
            if path.startswith("/api/otlp/"):
                name = "".join(ch for ch in path.rsplit("/", 1)[1] if ch.isalnum() or ch == "-")
                file = trace_dir(app.home) / f"{name}.jsonl"
                return self._json(otel.to_otlp(read_trace(file))) if file.is_file() else self._json({"error": "no such run"}, 404)
            if path == "/api/workspace":                   # the files the agent works on (its workspace, or your project)
                from loopwright import workspace as ws
                from loopwright.tools import files as file_tools
                base = ws.root(app.home)
                listed = file_tools._files(base, "")[:500]
                return self._json({"folder": str(base), "project": bool(ws.project(app.home)),
                                   "files": [{"path": ws.shown(app.home, f), "bytes": f.stat().st_size} for f in listed]})
            if path == "/api/mcp/app":                     # an MCP tool's interface (a ui:// resource), read through its server
                from loopwright.tools import mcp_client
                query = parse_qs(url.query)
                server_name, uri = (query.get("server") or [""])[0], (query.get("uri") or [""])[0]
                agent = app.agent                          # connections are opened with the agent's extensions
                connection = mcp_client.OPEN.get(f"{agent.home}::{server_name}")
                if connection is None:
                    return self._json({"error": f"no MCP server named {server_name!r} is connected"}, 404)
                try:
                    return self._json(connection.read_app(uri))
                except Exception as exc:
                    return self._json({"error": f"{type(exc).__name__}: {exc}"}, 400)
            if path.startswith("/api/agui/"):              # a recorded turn as AG-UI events
                name = "".join(ch for ch in path.rsplit("/", 1)[1] if ch.isalnum() or ch == "-")
                file = trace_dir(app.home) / f"{name}.jsonl"
                return self._json({"events": agui.from_trace(read_trace(file))}) if file.is_file() else self._json({"error": "no such run"}, 404)
            if path.startswith("/api/share/"):
                name = "".join(ch for ch in path.rsplit("/", 1)[1] if ch.isalnum() or ch == "-")
                file = trace_dir(app.home) / f"{name}.jsonl"
                if not file.is_file():
                    return self._json({"error": "no such run"}, 404)
                return self._file(share.render(read_trace(file), app.home).encode(), "text/html; charset=utf-8",
                                  f"loopwright-{name}.html")
            if path == "/api/automations":
                return self._json(app.automations())
            if path == "/api/compare/report":
                return self._json({"report": app.compare_report(), "providers": available_providers()})
            if path.startswith("/api/compare/trace/"):
                parts = path.split("/")
                trace = app.compare_trace(parts[-2], parts[-1]) if len(parts) >= 6 else None
                return self._json(trace) if trace else self._json({"error": "no trace for that cell"}, 404)
            if path == "/api/evals/mine":
                return self._json({"cases": eval_mine.load_mine(app.home), "feedback": eval_mine.load_feedback(app.home)})
            if path == "/api/memory":
                return self._json(app.memory())
            if path.startswith("/api/memory/subjects/"):
                page = app.subject_page(path.rsplit("/", 1)[1])
                return self._json(page) if page else self._json({"error": "no such subject"}, 404)
            if path == "/api/memory/export":
                return self._json(app.agent.store.export_memory())
            if path == "/api/memory/import/sources":
                return self._json({"sources": [{"id": k, **v} for k, v in importers.SOURCES.items()],
                                   "found": importers.detect()})
            if path == "/api/skills":
                return self._json(app.skills())
            if path == "/api/skills/hub":
                return self._json({"hubs": sk.hub_listing(app.home)})
            if path.startswith("/api/skills/history/"):
                return self._json({"versions": sk.history(app.home, path.rsplit("/", 1)[1])})
            if path == "/api/data/tables":
                return self._json(app.data_tables())
            if path == "/api/learning":
                return self._json({**coach.load(root_app.home), "rubric": [{"key": k, "label": label, "what": w} for k, label, w in coach.RUBRIC]})
            if path.startswith("/api/judge/estimate/"):
                file = trace_dir(app.home) / ("".join(ch for ch in path.rsplit("/", 1)[1] if ch.isalnum() or ch == "-") + ".jsonl")
                if not file.is_file():
                    return self._json({"error": "no such run"}, 404)
                model, provider, name = app.side_model(parse_qs(url.query).get("provider", ["auto"])[0])
                est = coach.estimate_judge(read_trace(file))
                cost = pricing.cost(name, est["tokens_in"], est["tokens_out"])
                return self._json({**est, "available": model is not None, "provider": provider, "model": name, "cost_usd": cost,
                                   "note": "included in your Claude subscription" if provider == "claude-code" else
                                           "no price set for this model (add it to ~/.loopwright/prices.json)" if cost is None else ""})
            if path == "/api/overview":
                return self._json(app.overview())
            if path == "/api/tools":
                return self._json(app.tools())
            if path == "/api/history/search":
                hits, how = app.agent.store.search_history(parse_qs(url.query).get("q", [""])[0], k=12)
                return self._json({"hits": hits, "how": how})
            if path == "/api/sessions":
                return self._json({"sessions": app.agent.store.sessions()})
            if path.startswith("/api/sessions/"):
                return self._json({"messages": app.agent.store.transcript(path.rsplit("/", 1)[1])})
            if path == "/api/evals/report":
                return self._json({"report": app.eval_report()})
            if path.startswith("/api/evals/trace/"):
                trace = app.eval_trace(path.rsplit("/", 1)[1])
                return self._json(trace) if trace else self._json({"error": "no trace for that case"}, 404)
            if path == "/api/source":
                return self._source(parse_qs(url.query).get("path", [""])[0])
            return self._static(path)

        def _file(self, body: bytes, kind: str, name: str) -> None:
            self.send_response(200)
            self.send_header("Content-Type", kind)
            self.send_header("Content-Disposition", f'attachment; filename="{name}"')
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def _shot(self, app: App, name: str) -> None:
            safe = "".join(ch for ch in name if ch.isalnum() or ch in "-.")
            target = trace_dir(app.home) / "shots" / safe
            if not safe.endswith((".jpg", ".png")) or not target.is_file():
                return self._json({"error": "no such screenshot"}, 404)
            body = target.read_bytes()
            self.send_response(200)
            self.send_header("Content-Type", "image/png" if safe.endswith(".png") else "image/jpeg")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def _source(self, rel: str) -> None:
            root = PACKAGE_DIR.parent.resolve()
            target = (root / rel).resolve()
            inside = PACKAGE_DIR.resolve() in target.parents
            if not inside or target.suffix not in SOURCE_SUFFIXES or not target.is_file():
                return self._json({"error": "not a readable source file"}, 404)
            self._json({"path": rel, "text": target.read_text(encoding="utf-8")})

        def _static(self, path: str) -> None:
            rel = "index.html" if path in ("/", "") else path.lstrip("/")
            target = (WEB / rel).resolve()
            if WEB.resolve() not in target.parents or not target.is_file():
                return self._json({"error": "not found"}, 404)
            body = target.read_bytes()
            self.send_response(200)
            self.send_header("Content-Type", (mimetypes.guess_type(target.name)[0] or "application/octet-stream")
                             + ("; charset=utf-8" if target.suffix in (".html", ".css", ".js", ".json", ".svg") else ""))
            self.send_header("Content-Length", str(len(body)))
            self.send_header("Cache-Control", "no-cache")
            self.end_headers()
            self.wfile.write(body)

        # ------------------------------------------------ POST / DELETE
        def do_POST(self) -> None:
            if not self._host_ok() or not self._origin_ok():
                return self._refuse() if self._page() else self._json({"error": "cross-site request refused"}, 403)
            path = urlparse(self.path).path
            body = self._body(32_000_000 if path in ("/api/runs/import", "/api/workspace/upload") else 1_000_000)  # big bodies, two routes
            app = root_app.use(str(body.get("space", "main")))
            if path == "/api/chat":
                return self._chat(app, body)
            if path == "/api/fork":
                return self._fork(app, body)
            if path == "/api/agui":                       # an AG-UI RunAgentInput in, AG-UI events out, as they happen
                return self._agui(app, body)
            if path == "/api/workspace/upload":            # a file you attach, written into the workspace for the agent to use
                return self._upload(app, body)
            if path.startswith("/api/undo/"):              # put back the files a turn changed
                from loopwright.tools import files
                try:
                    done, record = files.undo_turn(app.home, path.rsplit("/", 1)[1])
                except FileNotFoundError as exc:
                    return self._json({"error": str(exc)}, 404)
                return self._json({"ok": True, "files": done, "turn_id": record})
            if path == "/api/classroom/reset":
                root_app.reset_classroom()
                return self._json({"ok": True})
            if path == "/api/approve":
                return self._json({"ok": root_app.answer_approval(str(body.get("call_id", "")), bool(body.get("approved")),
                                                                  bool(body.get("remember")))})
            if path == "/api/evals/run":
                return self._run_evals(app, body)
            if path == "/api/compare":
                return self._run_compare(app, body)
            if path == "/api/tasks":
                try:
                    return self._json({"ok": True, "task": scheduler.add_task(app.agent.store, str(body.get("prompt", "")).strip() or "(empty)",
                                                                              str(body.get("schedule", "")), app.agent.now(), "web:cockpit")})
                except ValueError as exc:
                    return self._json({"error": str(exc)}, 400)
            if path.startswith("/api/tasks/") and path.endswith(("/run", "/toggle")):
                _, _, _, task_id, action = path.split("/")
                task = app.agent.store.task(int(task_id)) if task_id.isdigit() else None
                if not task:
                    return self._json({"error": "no such task"}, 404)
                if action == "toggle":
                    upcoming = scheduler.next_after(task["schedule"], app.agent.now())
                    app.agent.store.set_task(task["id"], enabled=bool(body.get("enabled")),
                                             next_run=upcoming.timestamp() if upcoming else None)
                    return self._json({"ok": True})
                result = scheduler.Scheduler(app.agent).run_task(task)
                return self._json({"ok": result.ok, "turn_id": result.turn_id, "reply": result.reply})
            if path.startswith("/api/workshop/"):
                # The exercises. `check` runs code the learner wrote, in a child process (see workshop/__init__.py).
                _, _, _, exercise_id, action = (path.split("/") + [""])[:5]
                try:
                    if action == "check":
                        return self._json(workshop.check(root_app.home, exercise_id, str(body["code"]) if "code" in body else None))
                    if action == "save":
                        workshop.save(root_app.home, exercise_id, str(body.get("code", "")))
                        return self._json({"ok": True})
                    if action == "reset":
                        return self._json({"ok": True, "code": workshop.reset(root_app.home, exercise_id)})
                    if action == "install":
                        file = workshop.install(root_app.home, exercise_id)
                        root_app.agent.load_extensions()
                        return self._json({"ok": True, "file": str(file)})
                except KeyError as exc:
                    return self._json({"error": str(exc.args[0])}, 404)
                except ValueError as exc:
                    return self._json({"error": str(exc)}, 400)
                return self._json({"error": "unknown action"}, 404)
            if path == "/api/feedback":
                turn_id, rating, note = str(body.get("turn_id", "")), str(body.get("rating", "")), str(body.get("note", ""))
                saved = eval_mine.add_feedback(app.home, turn_id, rating, note)
                used = app.agent.store.rate_skill_uses(turn_id, rating)     # counts on the card of every skill the turn used
                drafts: list[dict[str, Any]] = []
                file = trace_dir(app.home) / ("".join(ch for ch in turn_id if ch.isalnum() or ch == "-") + ".jsonl")
                if rating == "down" and note.strip() and used and file.is_file():
                    trace = read_trace(file)
                    if trace["turn"].get("options", {}).get("skill_learning", True):   # the turn's own Lab setting
                        drafts = skill_learning.refine_from_feedback(app.home, trace, note, app.side_model()[0])
                return self._json({"ok": True, "feedback": saved, "skills": used, "drafts": drafts})
            if path == "/api/evals/mine":
                name = "".join(ch for ch in str(body.get("turn_id", "")) if ch.isalnum() or ch == "-")
                file = trace_dir(app.home) / f"{name}.jsonl"
                if not file.is_file():
                    return self._json({"error": "no such run"}, 404)
                return self._json({"ok": True, "case": eval_mine.add_case(app.home, read_trace(file), str(body.get("note", "")))})
            if path == "/api/evals/mine/run":
                provider = pick_provider(str((body.get("options") or {}).get("provider", "auto")))
                return self._json(eval_mine.run_mine(app.home, {"provider": provider, "fast": provider == "scripted"}))
            if path == "/api/skills":
                try:
                    saved = save_skill(app.home, str(body.get("name", "")), str(body.get("description", "")),
                                       [str(t) for t in body.get("triggers", [])], str(body.get("body", "")))
                except ValueError as exc:
                    return self._json({"error": str(exc)}, 400)
                return self._json({"ok": True, "name": saved.parent.name})
            if path == "/api/tools/toggle":
                set_tool_enabled(app.home, str(body.get("name", "")), bool(body.get("enabled")))
                app.agent.load_extensions()
                return self._json({"ok": True})
            if path == "/api/mcp":
                try:
                    add_mcp_server(app.home, str(body.get("name", "")), str(body.get("command", "")),
                                   [str(a) for a in body.get("args", [])], str(body.get("trust", "ask")))
                except ValueError as exc:
                    return self._json({"error": str(exc)}, 400)
                app.agent.load_extensions()
                return self._json({"ok": True, "status": app.agent.mcp_status})
            if path == "/api/identity":
                text = str(body.get("text", "")).strip()
                target = app.home / "IDENTITY.md"
                if text and text != IDENTITY:
                    target.write_text(text[:8000] + "\n", encoding="utf-8")
                elif target.is_file():
                    target.unlink()             # empty or unchanged text restores the built-in identity
                return self._json({"ok": True, "custom": target.is_file()})
            if path.startswith("/api/memory/facts/") and path.endswith("/review"):
                fact_id = path.split("/")[-2]
                result = subj.apply_review(app.agent.store, int(fact_id), bool(body.get("keep"))) if fact_id.isdigit() else {"ok": False}
                app.changed_memory()
                return self._json(result, 200 if result.get("ok") else 404)
            if path.startswith("/api/memory/facts/") and path.endswith("/edit"):
                fact_id = path.split("/")[-2]
                new_id = app.agent.store.edit_fact(int(fact_id), str(body.get("text", ""))) if fact_id.isdigit() else None
                app.changed_memory()
                return self._json({"ok": bool(new_id), "fact_id": new_id}, 200 if new_id else 400)
            if path.startswith("/api/memory/subjects/"):
                subject_id = path.rsplit("/", 1)[1]
                store = app.agent.store
                if body.get("merge_into"):
                    target = subj.find(store, str(body["merge_into"]))
                    ok = bool(target) and store.merge_subjects(subject_id, target["id"])
                    app.changed_memory()
                    return self._json({"ok": ok, "into": target["id"] if target else None}, 200 if ok else 400)
                aliases = body.get("aliases")
                ok = store.update_subject(subject_id, name=body.get("name"), description=body.get("description"),
                                          kind=body.get("kind") if body.get("kind") in ("person", "topic", "project") else None,
                                          aliases=[str(a) for a in aliases] if isinstance(aliases, list) else None)
                app.changed_memory()
                return self._json({"ok": ok}, 200 if ok else 404)
            if path == "/api/runs/import":
                try:
                    if body.get("detected"):              # one the list above named: the page cannot name any other path
                        known = {f["path"] for f in runs_import.detect()} if self._local() else set()
                        if body["detected"] not in known:
                            return self._json({"error": "that file is not one of the sessions found on this computer"}, 400)
                        rows = runs_import.import_file(app.home, Path(body["detected"]))
                    else:
                        text = str(body.get("text", ""))
                        if not text.strip():
                            return self._json({"error": "nothing to import (files over 30 MB are not accepted)"}, 400)
                        rows = runs_import.save(app.home, runs_import.parse(str(body.get("name", "pasted")), text))
                except (OSError, ValueError) as exc:
                    return self._json({"error": str(exc)}, 400)
                return self._json({"runs": rows})
            if path == "/api/memory/import":
                # {source, files: [{name, text}] | text | detected: true | data, commit}. Without commit it is a
                # preview: the real decisions, made on a scratch copy of memory.
                body.setdefault("source", "loopwright" if "data" in body else "")
                try:
                    source, files = app.import_files(body)
                    report = importers.run(app.home, app.agent.store, source, files, commit=bool(body.get("commit", "data" in body)))
                except (ValueError, KeyError, TypeError, AttributeError, OSError) as exc:
                    return self._json({"error": str(exc)}, 400)
                if report["commit"]:
                    app.changed_memory()
                return self._json({"ok": True, **report, **report.get("merged", {})})
            if path == "/api/data/query":
                try:
                    return self._json(app.data_query(str(body.get("sql", ""))))
                except ValueError as exc:
                    return self._json({"error": str(exc)}, 400)
            if path == "/api/skills/fetch":
                try:
                    return self._json(fetch_skill(str(body.get("url", ""))))
                except Exception as exc:        # a bad address, a network failure, not a skill: all said plainly
                    return self._json({"error": f"{exc}"}, 400)
            if path == "/api/skills/install":
                try:
                    saved = install_skill(app.home, body.get("skill") or {})
                except (ValueError, KeyError) as exc:
                    return self._json({"error": str(exc)}, 400)
                return self._json({"ok": True, "name": saved.parent.name, "version": sk.parse_skill(saved).version})
            if path.startswith("/api/skills/drafts/"):
                _, _, _, _, name, action = (path.split("/") + [""])[:6]
                try:
                    if action == "approve":
                        saved = sk.approve_draft(app.home, name, body.get("edits") or None, confirm_risk=bool(body.get("confirm_risk")))
                        return self._json({"ok": True, "name": saved.parent.name, "version": sk.parse_skill(saved).version})
                    if action == "discard":
                        return self._json({"ok": sk.discard_draft(app.home, name)})
                    if action == "test":              # replay it on earlier requests, in scratch copies, before approving
                        return self._json(skill_safety.replay_test(app.home, name, str(body.get("provider") or "scripted")))
                except KeyError as exc:
                    return self._json({"error": str(exc.args[0])}, 404)
                except PermissionError as exc:
                    return self._json({"error": str(exc), "needs_confirm": True}, 400)
                except ValueError as exc:
                    return self._json({"error": str(exc)}, 400)
                return self._json({"error": "approve, discard or test"}, 404)
            if path.startswith("/api/skills/release/"):
                return self._json({"ok": skill_safety.release(app.home, path.rsplit("/", 1)[1], app.agent.store)})
            if path.startswith("/api/skills/restore/"):
                try:
                    saved = sk.restore_version(app.home, path.rsplit("/", 1)[1], int(body.get("version", 0)))
                except (KeyError, ValueError) as exc:
                    return self._json({"error": str(exc)}, 400)
                return self._json({"ok": True, "version": sk.parse_skill(saved).version})
            if path in ("/api/skills/hub/add", "/api/skills/hub/remove"):
                try:
                    listed = (sk.add_hub if path.endswith("add") else sk.remove_hub)(app.home, str(body.get("where", "")))
                except ValueError as exc:
                    return self._json({"error": str(exc)}, 400)
                return self._json({"ok": True, "hubs": listed})
            if path == "/api/skills/hub/fetch":
                try:
                    return self._json(sk.hub_fetch(app.home, str(body.get("hub", "")), str(body.get("name", ""))))
                except Exception as exc:        # an unreachable hub, a missing skill, a bad file: all said plainly
                    return self._json({"error": f"{exc}"}, 400)
            if path == "/api/skills/publish":
                try:
                    return self._json({"ok": True, **sk.publish_skill(app.home, str(body.get("name", "")),
                                                                       Path(str(body.get("folder", ""))).expanduser(),
                                                                       str(body.get("author", "")))})
                except (KeyError, ValueError, OSError) as exc:
                    return self._json({"error": str(exc)}, 400)
            if path == "/api/skills/export":
                target = Path(str(body.get("to") or "~/.claude/skills")).expanduser()
                return self._json({"ok": True, "to": str(target), "skills": export_skills(app.home, target, overwrite=bool(body.get("overwrite")))})
            if path == "/api/learning/card":
                return self._json(coach.review_card(root_app.home, coach.clean_id(body.get("id", "")), bool(body.get("knew"))))
            if path == "/api/learning/explain":
                lesson = next((x for x in load_lessons() if x["id"] == body.get("lesson")), None)
                if not lesson or not str(body.get("text", "")).strip():
                    return self._json({"error": "pick a lesson and write your explanation"}, 400)
                model, provider, name = app.side_model(str(body.get("provider", "auto")))
                result = coach.grade_explanation(lesson, str(body["text"]), model)
                coach.record_explanation(root_app.home, lesson["id"], str(body["text"]), result)
                return self._json({**result, "provider": provider, "model": name})
            if path == "/api/learning/round":
                scenario = next((x for x in load_interview() if x["id"] == body.get("scenario")), None)
                if not scenario:
                    return self._json({"error": "no such question"}, 400)
                model, provider, name = app.side_model(str(body.get("provider", "auto"))) if body.get("use_model") else (None, "", "")
                notes = {k: str(v) for k, v in (body.get("notes") or {}).items()}
                result = coach.score_round(scenario, notes, model, body.get("self_scores"))
                if result.get("by") == "none":
                    return self._json(result, 400)
                row = coach.record_round(root_app.home, scenario["id"], notes, result, int(body.get("seconds") or 0))
                return self._json({**result, "saved": row, "model": name})
            if path.startswith("/api/judge/"):
                file = trace_dir(app.home) / ("".join(ch for ch in path.rsplit("/", 1)[1] if ch.isalnum() or ch == "-") + ".jsonl")
                if not file.is_file():
                    return self._json({"error": "no such run"}, 404)
                model, provider, name = app.side_model(str(body.get("provider", "auto")))
                if model is None:
                    return self._json({"error": "the judge needs a real model: Claude Code, a local model or an API key. "
                                                "The scripted model cannot judge its own answers."}, 400)
                try:
                    verdict = coach.judge_turn(read_trace(file), model)
                except Exception as exc:
                    return self._json({"error": f"the judge could not answer: {exc}"}, 502)
                eval_mine.add_feedback(app.home, file.stem, "up" if verdict["pass"] else "down", f"judge ({name}): {verdict['reasoning']}")
                return self._json({**verdict, "provider": provider, "model": name})
            if path == "/api/memory/reset":
                if body.get("confirm") != "reset":
                    return self._json({"error": "send {\"confirm\": \"reset\"} to wipe memory"}, 400)
                app.agent.store.reset()
                return self._json({"ok": True})
            self._json({"error": "not found"}, 404)

        def do_DELETE(self) -> None:
            if not self._host_ok() or not self._origin_ok():
                return self._refuse() if self._page() else self._json({"error": "cross-site request refused"}, 403)
            url = urlparse(self.path)
            path = url.path
            app = root_app.use(parse_qs(url.query).get("space", ["main"])[0])
            if path.startswith("/api/memory/facts/"):
                tail = path.rsplit("/", 1)[1]
                ok = tail.isdigit() and app.agent.store.delete_fact(int(tail))
                app.changed_memory()
                return self._json({"ok": ok})
            if path.startswith("/api/memory/subjects/"):
                count = app.agent.store.forget_subject(path.rsplit("/", 1)[1])
                app.changed_memory()
                return self._json({"ok": True, "facts": count})
            if path.startswith("/api/mcp/"):
                ok = remove_mcp_server(app.home, path.rsplit("/", 1)[1])
                app.agent.load_extensions()
                return self._json({"ok": ok})
            if path.startswith("/api/skills/drafts/"):
                return self._json({"ok": sk.discard_draft(app.home, path.rsplit("/", 1)[1])})
            if path.startswith("/api/skills/"):
                return self._json({"ok": delete_skill(app.home, path.rsplit("/", 1)[1])})
            if path.startswith("/api/tasks/"):
                tail = path.rsplit("/", 1)[1]
                return self._json({"ok": tail.isdigit() and app.agent.store.delete_task(int(tail))})
            if path.startswith("/api/evals/mine/"):
                return self._json({"ok": eval_mine.remove_case(app.home, path.rsplit("/", 1)[1])})
            self._json({"error": "not found"}, 404)

        def _chat(self, app: App, body: dict[str, Any]) -> None:
            message = str(body.get("message", "")).strip()
            if not message:
                return self._json({"error": "empty message"}, 400)
            options = Options.from_dict(body.get("options") or {})

            def work(send: Any) -> None:
                try:
                    result = app.agent.run_turn(message, session=str(body.get("session") or "default"), options=options,
                                                sinks=[lambda event: send({"type": "event", **event.to_json()})],
                                                live=[send],        # the reply, a few words at a time, while it is written
                                                approver=root_app.wait_for_approval, channel="web", origin="web:cockpit")
                    send({"type": "done", "turn_id": result.turn_id, "reply": result.reply, "ok": result.ok,
                          "receipt": result.receipt, "checks": result.checks})
                except Exception as exc:          # never leave the browser hanging on a half-open stream
                    send({"type": "done", "turn_id": "", "ok": False, "receipt": {}, "checks": [],
                          "reply": f"The harness itself raised {type(exc).__name__}: {exc}"})

            self._stream(body, work)

        def _fork(self, app: App, body: dict[str, Any]) -> None:
            from loopwright import fork
            turn, step = str(body.get("turn_id", "")), body.get("step")
            if not turn or not isinstance(step, int):
                return self._json({"error": "say which turn and which round to fork from"}, 400)
            edits = {k: (str(body[k]) if body.get(k) is not None else None) for k in ("message", "result", "note")}
            try:
                fork.state_at(read_trace(share.find(app.home, turn)), step)       # refuse a bad fork before streaming
                overrides = fork.settings([f"{k}={v}" for k, v in (body.get("set") or {}).items()])
            except (fork.ForkError, FileNotFoundError) as exc:
                return self._json({"error": str(exc)}, 400)

            def work(send: Any) -> None:
                try:
                    result = fork.run(app.home, turn, step, **edits, overrides=overrides,
                                      sinks=[lambda event: send({"type": "event", **event.to_json()})], live=[send],
                                      approver=root_app.wait_for_approval)
                    send({"type": "done", "turn_id": result.turn_id, "reply": result.reply, "ok": result.ok,
                          "receipt": result.receipt, "checks": result.checks})
                except Exception as exc:
                    send({"type": "done", "turn_id": "", "ok": False, "receipt": {}, "checks": [],
                          "reply": f"The fork could not run: {type(exc).__name__}: {exc}"})

            self._stream(body, work)

        def _upload(self, app: App, body: dict[str, Any]) -> None:
            import base64
            import binascii

            from loopwright import workspace as ws
            name = Path(str(body.get("name", ""))).name.strip()
            if not name or name.startswith("."):
                return self._json({"error": "give the file a name"}, 400)
            try:
                data = base64.b64decode(str(body.get("base64", "")), validate=True)
            except (binascii.Error, ValueError):
                return self._json({"error": "the file did not arrive whole (base64 expected)"}, 400)
            if len(data) > UPLOAD_LIMIT:
                return self._json({"error": f"files up to {UPLOAD_LIMIT // 1_000_000} MB"}, 413)
            folder = ws.root(app.home) / ("uploads" if ws.project(app.home) else "")
            folder.mkdir(parents=True, exist_ok=True)
            target, n = folder / name, 1
            while target.exists():               # never overwrite: report.csv, report-2.csv ...
                n += 1
                target = folder / f"{Path(name).stem}-{n}{Path(name).suffix}"
            target.write_bytes(data)
            return self._json({"ok": True, "path": ws.shown(app.home, target), "bytes": len(data)})

        def _agui(self, app: App, body: dict[str, Any]) -> None:
            try:
                message, thread, run, options = agui.parse_input(body)
            except ValueError as exc:
                return self._json({"error": str(exc)}, 400)

            def work(send: Any) -> None:
                stream = agui.Stream(thread, run, message)
                for event in stream.start():
                    send(event)
                try:
                    result = app.agent.run_turn(message, session=thread, options=options, channel="ag-ui", origin=f"ag-ui:{thread}",
                                                sinks=[lambda e: [send(x) for x in stream.event(e)]],
                                                live=[lambda m: [send(x) for x in stream.delta(m)]])
                    for event in stream.finish(result.reply, result.ok, result.receipt, result.turn_id):
                        send(event)
                except Exception as exc:          # the stream must end in RUN_ERROR, never hang open
                    send({"type": "RUN_ERROR", "timestamp": int(time.time() * 1000), "message": f"{type(exc).__name__}: {exc}"})

            self._stream(body, work)

        def _run_compare(self, app: App, body: dict[str, Any]) -> None:
            try:
                targets = [eval_compare.parse_target(str(t)) for t in body.get("targets", [])][:6]
            except ValueError as exc:
                return self._json({"error": str(exc)}, 400)
            if not targets:
                return self._json({"error": "choose at least one model to compare"}, 400)

            def work(send: Any) -> None:
                try:
                    trials = body.get("trials") if isinstance(body.get("trials"), int) else 1
                    report = eval_compare.run_compare(targets, app.root / "compare", trials=max(1, min(trials, 5)),
                                                      on_progress=lambda p: send({"type": "progress", **p}))
                    send({"type": "done", "report": report})
                except Exception as exc:
                    send({"type": "error", "error": f"{type(exc).__name__}: {exc}"})

            self._stream(body, work)

        def _run_evals(self, app: App, body: dict[str, Any]) -> None:
            def work(send: Any) -> None:
                try:
                    report = eval_runner.run_all(app.root / "evals", on_progress=lambda p: send({"type": "progress", **p}))
                    send({"type": "done", "report": report})
                except Exception as exc:
                    send({"type": "error", "error": f"{type(exc).__name__}: {exc}"})

            self._stream(body, work)

    return Handler


def serve(port: int = 8765, home: Path | None = None, open_browser: bool = True, lan: bool = False,
          tunnel_out: bool = False, public_url: str = "", page: str = "", key: str = "", show_qr: bool | None = None,
          keep_key: bool = False, log_requests: bool = False, wake_url: str = "") -> None:
    app = App(home)
    shared = lan or tunnel_out or bool(public_url)
    key = (key or os.environ.get("LOOPWRIGHT_KEY") or (kept_key(app.root) if keep_key else secrets.token_hex(8))) if shared else ""
    if shared and len(key) < 12:
        raise SystemExit("the access key must be at least 12 characters: it is all that protects your agent")
    page = page or os.environ.get("LOOPWRIGHT_PAGE") or PUBLIC_PAGE
    page = "" if page == "none" else page.rstrip("/") + "/"            # "none": no outside page is let in
    public_url = public_url.rstrip("/")
    handler = make_handler(app, key, (page_origin(page),) if page else (), (page_origin(public_url),) if public_url else (), log_requests)
    server = ThreadingHTTPServer(("0.0.0.0" if lan else "127.0.0.1", port), handler)
    server.daemon_threads = True
    url = f"http://127.0.0.1:{port}"
    provider = pick_provider("auto")
    print(f"Loopwright cockpit  {url}")
    print(f"model               {provider}  ({available_providers()[provider]['note']})")
    print(f"state               {app.root}")
    print(f"scheduled tasks     {len(app.agent.store.tasks())} (checked every 20s while this runs)")

    tube = None
    if tunnel_out and not public_url:
        print("\nstarting a tunnel   (cloudflared, a new public address each time)")
        try:
            tube = tunnel.start(port)
            public_url = tube.url
        except tunnel.TunnelError as error:
            print(f"no tunnel           {error}")
    scan = ""
    if public_url and page:
        scan = phone_link(page, public_url, key, wake_url)
        print(f"\nOn your phone       {scan}")
        print("                    Works from anywhere. The page is the public cockpit; it talks to this computer,")
        print("                    where the agent and the model (Claude Code, a local model) run.")
        print(f"                    The same thing without the public page: {public_url}/?key={key}")
    elif public_url:
        scan = f"{public_url}/?key={key}"
        print(f"\nOn your phone       {scan}")
        print("                    Works from anywhere. The agent and the model run on this machine.")
    if lan:
        direct = f"http://{lan_address()}:{port}/?key={key}"
        scan = scan or direct
        print(f"\n{'Same Wi-Fi' if public_url else 'On your phone'}       {direct}")
        if not public_url:
            print("                    Same Wi-Fi as this computer. The agent runs here; the phone is a screen.")
            print("                    From anywhere, and from the public page: loopwright serve --tunnel")
    if shared:
        print("                    Anyone with a link above can use your agent and its tools until you stop it.")
        if scan and (show_qr if show_qr is not None else os.isatty(1)):
            try:
                print("\n" + qr.render(scan) + "\n                    Scan with the phone's camera.")
            except ValueError:
                pass                                # a link too long to draw; the text above still works
    clock = scheduler.Scheduler(app.agent)
    clock.start()                               # scheduled tasks run for as long as the cockpit is up
    print("Ctrl+C to stop")
    if open_browser:
        threading.Timer(0.6, lambda: webbrowser.open(url)).start()
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        print("\nstopped")
    finally:
        server.server_close()
        if tube:
            tube.close()


# kept importable for tests and the demo builder
__all__ = ["App", "ModelGateway", "handbook", "make_handler", "phone_link", "serve"]
