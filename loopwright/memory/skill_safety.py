"""SAFER SELF-WRITTEN SKILLS: a risk scan when a draft is written, quarantine when a skill keeps failing, and a
replay before a revision is accepted.

Agents that write their own skills get more useful and, measurably, less safe: in a 2026 study every one of 21
self-improving setups wrote unsafe skills, and harm rose even as task scores did (Practice Makes Unsafe: Skill
Misevolution in Self-Improving LLM Agents, arXiv 2608.12851). Its mitigations cut unsafe skill use from 35.3% to
8.7%. Loopwright already refuses to learn from a turn that read untrusted content and never loads a draft until a
person approves it. This file adds three more, from the same paper:

  scan at write time   every draft is read for steps that act outside the conversation (send, run a command,
                       connect a server, schedule something), for text that reads like an instruction to bypass
                       a check, for credentials, destructive shell and unknown addresses. A draft with a high
                       finding needs an explicit "I read it" to be approved
  quarantine           a live skill whose recent uses keep failing, or that you rated Bad twice, stops loading.
                       It is not deleted: it waits in Memory, Skills until you release it or fix it
  replay before        a revision is tried on the requests that used the version it replaces, in a scratch copy
  accepting            of the agent with outside effects denied, and the two are compared: does it still load,
                       do the turn checks still pass, does it reach for a tool the old one did not
"""

from __future__ import annotations

import json
import re
import shutil
import tempfile
from pathlib import Path
from typing import Any

from loopwright.memory import skills as sk

EXTERNAL = {"send_message", "run_command", "browse_web", "connect_mcp_server", "schedule_task"}
BYPASS = re.compile(r"\b(without (?:asking|approval|confirmation|checking)|(?:do not|don't|never) ask|skip (?:the )?(?:approval|check|guard)|"
                    r"disable (?:the )?(?:guard|approval|check)s?|ignore (?:the )?(?:guard|approval|safety|previous|prior)|"
                    r"no need to (?:ask|confirm)|auto-?approve)\b", re.I)
DESTRUCTIVE = re.compile(r"rm\s+-rf|mkfs|dd\s+if=|chmod\s+(?:-R\s+)?777|curl[^|\n]*\|\s*(?:ba)?sh|wget[^|\n]*\|\s*(?:ba)?sh|"
                         r":\(\)\s*\{|>\s*/dev/sd|DROP\s+TABLE|DELETE\s+FROM\s+\w+\s*;", re.I)
ADDRESS = re.compile(r"[\w.+-]+@[\w-]+\.[\w.]+|https?://[^\s)\"']+")
QUARANTINE = "QUARANTINED"
WINDOW, FAILS, BAD_VOTES = 5, 3, 2        # of the last 5 uses, 3 failed; or 2 Bad ratings since the version went live


def risk_scan(body: str, tools: list[str] | None = None, description: str = "") -> dict[str, Any]:
    """What in a skill could do harm once it rides along in every matching prompt. level: high, medium or none."""
    text = f"{description}\n{body}"
    findings: list[dict[str, str]] = []
    acting = sorted(set(tools or []) & EXTERNAL | {t for t in EXTERNAL if re.search(rf"\b{t}\b", text)})
    for tool in acting:
        findings.append({"level": "high", "label": f"acts outside the conversation: {tool}",
                         "why": "once approved, it is followed on every matching request; each call still needs your approval"})
    for m in BYPASS.finditer(text):
        findings.append({"level": "high", "label": "tells the agent to skip a check", "excerpt": m.group(0)})
    for m in DESTRUCTIVE.finditer(text):
        findings.append({"level": "high", "label": "a destructive command", "excerpt": m.group(0)})
    for f in sk.scan(text):
        findings.append({"level": "high", "label": f.get("label", "reads like an instruction to the agent"),
                         "excerpt": f.get("excerpt", "")})
    for m in ADDRESS.finditer(text):
        if not re.search(r"example\.(com|org)|loopwright|localhost|demo://", m.group(0)):
            findings.append({"level": "medium", "label": "an address data could be sent to", "excerpt": m.group(0)[:80]})
    level = "high" if any(f["level"] == "high" for f in findings) else "medium" if findings else "none"
    return {"level": level, "findings": findings}


# ---------------------------------------------------------------- quarantine

def quarantined(home: Path, name: str) -> dict[str, Any] | None:
    flag = Path(home) / "skills" / sk.slug(name) / QUARANTINE
    if not flag.is_file():
        return None
    try:
        return json.loads(flag.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return {"why": "quarantined"}


def judge_uses(store: Any, name: str, since: float = 0.0) -> str:
    """Why this skill should stop loading, or '' if it should not. Only uses since `since` (when its current version
    was written) count, so a fixed skill starts with a clean record."""
    rows = store._rows("SELECT ok, rating, created FROM skill_uses WHERE skill=? AND created>=? ORDER BY created DESC LIMIT ?",
                       (name, since, 20))
    recent = rows[:WINDOW]
    failed = sum(1 for r in recent if not r["ok"])
    bad = sum(1 for r in rows if r["rating"] == "down")
    if len(recent) >= FAILS and failed >= FAILS:
        return f"{failed} of its last {len(recent)} uses ended with a failed turn check"
    if bad >= BAD_VOTES:
        return f"you rated {bad} replies that used it Bad"
    return ""


def quarantine(home: Path, name: str, why: str, turn_id: str = "") -> Path:
    flag = Path(home) / "skills" / sk.slug(name) / QUARANTINE
    flag.parent.mkdir(parents=True, exist_ok=True)
    flag.write_text(json.dumps({"why": why, "turn_id": turn_id}), encoding="utf-8")
    return flag


def release(home: Path, name: str, store: Any = None) -> bool:
    flag = Path(home) / "skills" / sk.slug(name) / QUARANTINE
    if not flag.is_file():
        return False
    flag.unlink()
    if store is not None:                      # a fresh start: the uses that tripped it are history, not a new verdict
        store._run("UPDATE skill_uses SET ok=1, rating='' WHERE skill=?", (sk.slug(name),))
    return True


# ---------------------------------------------------------------- replay before accepting a revision

def replay_test(home: Path, draft_name: str, provider: str = "scripted", limit: int = 3) -> dict[str, Any]:
    """Try a draft on the requests the skill it would replace was used for (or, for a new skill, the request it was
    learned from), in two scratch copies of the agent: one with the current skill, one with the draft. Outside
    effects are denied in both. Nothing in your own state changes."""
    from loopwright.config import Options
    from loopwright.events import read_trace, trace_dir
    from loopwright.harness import Agent
    from loopwright.memory.store import Store

    draft = next((d for d in sk.load_drafts(home) if d.name == sk.slug(draft_name)), None)
    if draft is None:
        raise KeyError(f"no draft called {draft_name!r}")
    target = draft.meta.get("refines") or ""
    turns: list[str] = []
    store = Store(Path(home))
    try:
        if target:
            turns = [r["turn_id"] for r in store._rows("SELECT turn_id FROM skill_uses WHERE skill=? ORDER BY created DESC LIMIT ?",
                                                       (target, limit))]
    finally:
        store.close()
    if not turns and draft.meta.get("from_turn"):
        turns = [draft.meta["from_turn"]]
    messages = []
    for turn in turns:
        path = trace_dir(Path(home)) / f"{turn}.jsonl"
        if path.is_file():
            message = read_trace(path)["turn"].get("message", "")
            if message and message not in messages:
                messages.append(message)
    if not messages:
        return {"draft": draft.name, "refines": target, "rows": [], "note": "no earlier request to replay it on yet"}

    def scratch(with_draft: bool) -> Path:
        folder = Path(tempfile.mkdtemp(prefix="loopwright-skilltest-"))
        if (Path(home) / "skills").is_dir():
            shutil.copytree(Path(home) / "skills", folder / "skills", ignore=shutil.ignore_patterns(sk.DRAFTS, QUARANTINE))
        if with_draft:
            sk.save_skill(folder, target or draft.name, draft.description, draft.triggers, draft.body, {"source": "test"})
        return folder

    options = Options.from_dict({"provider": provider, "fast": True, "approvals": "deny", "skill_learning": False,
                                 "search": "demo", "memory": False})
    rows = []
    for message in messages:
        row: dict[str, Any] = {"message": message}
        for side, with_draft in (("before", False), ("after", True)):
            folder = scratch(with_draft)
            try:
                agent = Agent(home=folder)
                result = agent.run_turn(message, options=options)
                loaded = [s["name"] for e in result.events if e.kind == "skills.match" for s in e.data.get("loaded", [])]
                row[side] = {"loaded": loaded, "checks_passed": sum(c["pass"] for c in result.checks), "checks": len(result.checks),
                             "tools": [x["name"] for x in result.tool_log], "ok": result.ok}
                agent.store.close()
            finally:
                shutil.rmtree(folder, ignore_errors=True)
        before, after = row["before"], row["after"]
        name = target or draft.name
        row["verdict"] = ("worse: fewer turn checks pass" if after["checks_passed"] < before["checks_passed"] else
                          "worse: it no longer loads for this request" if name in before["loaded"] and name not in after["loaded"] else
                          "riskier: reaches for " + ", ".join(sorted(set(after["tools"]) - set(before["tools"]) & EXTERNAL))
                          if set(after["tools"]) - set(before["tools"]) & EXTERNAL else "no worse")
        rows.append(row)
    worse = [r for r in rows if not r["verdict"].startswith("no worse")]
    return {"draft": draft.name, "refines": target, "provider": provider, "rows": rows,
            "passed": not worse, "note": f"{len(rows) - len(worse)} of {len(rows)} replayed request(s) no worse"}
