"""SKILLS: procedural memory. Not what the agent knows, but how it does things.

A skill is a folder with one SKILL.md: a few lines of front matter and a body
of instructions. The trick is PROGRESSIVE DISCLOSURE, which keeps skills from
eating the context window:

  level 1  every skill's name and one-line description is always in the
           prompt (a few dozen tokens each), so the agent knows what exists
  level 2  a skill's full body is loaded only on a turn whose message matches
           one of its triggers

Ten skills cost ten lines until one is needed. Add your own by dropping a
folder into ~/.loopwright/skills/; no Python required.

Skills also change over time, and this file keeps that honest:

  versions  every change to a skill keeps the old text in <skill>/history/vN.md,
            and the front matter says which version is live and where it came
            from (you, the agent, a hub, or the bundled set)
  drafts    a skill the agent writes for itself, or a change it proposes to one
            (loopwright/memory/skill_learning.py), waits in skills/_drafts/ and
            is never loaded until you approve it. A skill is text that will sit
            in every matching prompt, so writing one is a privileged action
  hubs      a hub is an index.json listing skills, on disk or at an https
            address. The bundled hub lives in loopwright/hub/; publishing writes
            a skill into a hub folder you can share (a fork, a pull request)

The file format stays the open SKILL.md one (name and description in the front
matter, instructions below), so a skill moves between agents unchanged.
"""

from __future__ import annotations

import json
import re
import shutil
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from loopwright.config import PACKAGE_DIR

HUB_DIR = PACKAGE_DIR / "hub"
DRAFTS = "_drafts"
KEEP_META = ("version", "source", "from_turn", "refines", "changes", "tools", "author", "hub", "created", "risk")


@dataclass
class Skill:
    name: str
    description: str
    triggers: list[str] = field(default_factory=list)
    body: str = ""
    path: str = ""
    meta: dict[str, str] = field(default_factory=dict)

    def matches(self, message: str) -> str | None:
        """The first trigger found in the message as a whole word or phrase."""
        lowered = message.lower()
        for trigger in self.triggers:
            if re.search(rf"(?<![a-z]){re.escape(trigger.lower())}(?![a-z])", lowered):
                return trigger
        return None

    @property
    def version(self) -> int:
        try:
            return max(1, int(self.meta.get("version", "1")))
        except ValueError:
            return 1

    @property
    def tools(self) -> list[str]:
        return [t.strip() for t in self.meta.get("tools", "").split(",") if t.strip()]

    def to_json(self, home: Path | None = None) -> dict[str, Any]:
        bundled = str(PACKAGE_DIR / "skills") in self.path
        return {"name": self.name, "description": self.description, "triggers": self.triggers, "body": self.body,
                "version": self.version, "source": self.meta.get("source") or ("bundled" if bundled else "you"),
                "from_turn": self.meta.get("from_turn", ""), "refines": self.meta.get("refines", ""),
                "changes": self.meta.get("changes", ""), "tools": self.tools, "hub": self.meta.get("hub", ""),
                "author": self.meta.get("author", ""), "yours": bool(home) and str(home) in self.path, "bundled": bundled}


def slug(name: str) -> str:
    return re.sub(r"[^a-z0-9]+", "-", str(name).lower()).strip("-")[:40]


def parse_text(text: str, path: str = "") -> Skill | None:
    match = re.match(r"^---\s*\n(.*?)\n---\s*\n?(.*)$", text, re.S)
    if not match:
        return None
    meta: dict[str, str] = {}
    for line in match.group(1).splitlines():
        key, sep, value = line.partition(":")
        if sep:
            meta[key.strip().lower()] = value.strip()
    if not meta.get("name") or not meta.get("description"):
        return None
    triggers = [t.strip() for t in meta.get("triggers", "").split(",") if t.strip()]
    return Skill(meta["name"], meta["description"], triggers, match.group(2).strip(), path,
                 {k: v for k, v in meta.items() if k in KEEP_META})


def parse_skill(path: Path) -> Skill | None:
    return parse_text(Path(path).read_text(encoding="utf-8"), str(path))


def load_skills(home: Path | None = None) -> list[Skill]:
    """Bundled skills first, then the user's own; a user skill with the same
    name replaces the bundled one. Drafts are never loaded."""
    found: dict[str, Skill] = {}
    roots = [PACKAGE_DIR / "skills"] + ([Path(home) / "skills"] if home else [])
    for root in roots:
        if not root.is_dir():
            continue
        for path in sorted(root.glob("*/SKILL.md")):
            if path.parent.name.startswith("_") or (path.parent / "QUARANTINED").is_file():    # quarantined: see skill_safety.py
                continue
            skill = parse_skill(path)
            if skill:
                found[skill.name] = skill
    return list(found.values())


def load_quarantined(home: Path) -> list[Skill]:
    """Your skills that stopped loading because they kept failing (memory/skill_safety.py)."""
    root = Path(home) / "skills"
    return [s for s in (parse_skill(p) for p in sorted(root.glob("*/SKILL.md")) if (p.parent / "QUARANTINED").is_file()) if s] \
        if root.is_dir() else []


def find_skill(home: Path | None, name: str) -> Skill | None:
    return next((s for s in load_skills(home) if s.name == slug(name) or s.name == name), None)


def match_skills(skills: list[Skill], message: str) -> list[tuple[Skill, str]]:
    out = []
    for skill in skills:
        trigger = skill.matches(message)
        if trigger:
            out.append((skill, trigger))
    return out


def render(name: str, description: str, triggers: list[str], body: str, meta: dict[str, Any] | None = None) -> str:
    one_line = lambda text: " ".join(str(text).split())      # noqa: E731  (front matter is line-based)
    lines = [f"name: {name}", f"description: {one_line(description)}",
             f"triggers: {', '.join(one_line(t) for t in triggers if str(t).strip())}"]
    for key in KEEP_META:
        value = (meta or {}).get(key)
        if value not in (None, "", []):
            lines.append(f"{key}: {one_line(', '.join(value) if isinstance(value, list) else value)}")
    return "---\n" + "\n".join(lines) + "\n---\n" + body.strip() + "\n"


def _history(folder: Path) -> Path:
    path = folder / "history"
    path.mkdir(parents=True, exist_ok=True)
    return path


def save_skill(home: Path, name: str, description: str, triggers: list[str], body: str,
               meta: dict[str, Any] | None = None) -> Path:
    """Write a user skill to <home>/skills/<name>/SKILL.md. The name is reduced
    to a safe slug first, so it can never point outside the skills folder.

    If the skill already exists (yours, or a bundled one you are overriding), the
    text it replaces is kept as history/v<N>.md and the version goes up by one."""
    name = slug(name)
    if not name or not description.strip() or not body.strip():
        raise ValueError("a skill needs a name, a description and instructions")
    path = Path(home) / "skills" / name / "SKILL.md"
    meta = dict(meta or {})
    current = parse_skill(path) if path.is_file() else None
    bundled = PACKAGE_DIR / "skills" / name / "SKILL.md"
    if current is None and bundled.is_file():
        current = parse_skill(bundled)                 # the first version of yours replaces the bundled one
    version = 1
    if current:
        same = (current.body.strip() == body.strip() and current.description == " ".join(description.split())
                and current.triggers == [" ".join(str(t).split()) for t in triggers if str(t).strip()])
        if same:
            return Path(current.path)                  # nothing changed: no new version
        version = current.version + 1
        path.parent.mkdir(parents=True, exist_ok=True)
        old = Path(current.path).read_text(encoding="utf-8")
        (_history(path.parent) / f"v{current.version}.md").write_text(old, encoding="utf-8")
        meta.setdefault("source", "you")
    meta["version"] = str(version)
    meta.setdefault("created", time.strftime("%Y-%m-%d"))
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(render(name, description, triggers, body, meta), encoding="utf-8")
    return path


def delete_skill(home: Path, name: str) -> bool:
    """Remove a user skill, with its history. Bundled skills cannot be deleted, only overridden."""
    folder = Path(home) / "skills" / slug(name)
    if not (folder / "SKILL.md").is_file() or slug(name).startswith("_"):
        return False
    shutil.rmtree(folder)
    return True


def history(home: Path, name: str) -> list[dict[str, Any]]:
    """Every earlier version of a skill, oldest first, plus the live one last."""
    folder = Path(home) / "skills" / slug(name)
    out = []
    for path in sorted((folder / "history").glob("v*.md"), key=lambda p: int(re.sub(r"\D", "", p.stem) or 0)):
        old = parse_skill(path)
        if old:
            out.append({**old.to_json(home), "live": False, "version": int(re.sub(r"\D", "", path.stem) or 0)})
    live = find_skill(home, name)
    if live:
        out.append({**live.to_json(home), "live": True})
    return out


def restore_version(home: Path, name: str, version: int) -> Path:
    """Bring back an earlier version. It is saved as a new version, so the one it replaces is kept too."""
    old = next((h for h in history(home, name) if not h["live"] and h["version"] == int(version)), None)
    if not old:
        raise KeyError(f"{name!r} has no version {version}")
    meta = {"source": "you", "changes": f"restored version {version}", "tools": old.get("tools") or []}
    return save_skill(home, name, old["description"], old["triggers"], old["body"], meta)


# ---------------------------------------------------------------- drafts: written by the agent, approved by you
def drafts_dir(home: Path) -> Path:
    return Path(home) / "skills" / DRAFTS


def save_draft(home: Path, name: str, description: str, triggers: list[str], body: str, meta: dict[str, Any]) -> Path:
    """A skill the agent proposes. It sits here, unused, until you approve it."""
    path = drafts_dir(home) / slug(name) / "SKILL.md"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(render(slug(name), description, triggers, body, {**meta, "created": time.strftime("%Y-%m-%d")}),
                    encoding="utf-8")
    return path


def load_drafts(home: Path) -> list[Skill]:
    root = drafts_dir(home)
    return [s for s in (parse_skill(p) for p in sorted(root.glob("*/SKILL.md"))) if s] if root.is_dir() else []


def draft_view(home: Path, draft: Skill) -> dict[str, Any]:
    """A draft with what it would replace, so the change can be read before it is approved, and its risk scan."""
    from loopwright.memory.skill_safety import risk_scan
    current = find_skill(home, draft.meta.get("refines") or draft.name)
    return {**draft.to_json(home), "draft": True, "risk": risk_scan(draft.body, draft.tools, draft.description),
            "current": current.to_json(home) if current and draft.meta.get("refines") else None}


def approve_draft(home: Path, name: str, edits: dict[str, Any] | None = None, confirm_risk: bool = False) -> Path:
    """Make a draft a live skill (with your edits, if you made any). A refinement becomes the next version of
    the skill it refines; the version it replaces is kept in its history. A draft whose risk scan found something
    high (a step with outside effects, a line telling the agent to skip a check) needs `confirm_risk`."""
    from loopwright.memory.skill_safety import risk_scan
    draft = next((d for d in load_drafts(home) if d.name == slug(name)), None)
    if not draft:
        raise KeyError(f"no draft called {name!r}")
    edits = edits or {}
    risk = risk_scan(str(edits.get("body") or draft.body), draft.tools, str(edits.get("description") or draft.description))
    if risk["level"] == "high" and not confirm_risk:
        raise PermissionError("this draft has high-risk findings (" + "; ".join(f["label"] for f in risk["findings"][:3])
                              + "). Read them, then approve again and confirm")
    target = draft.meta.get("refines") or draft.name
    meta = {k: v for k, v in draft.meta.items() if k in ("source", "from_turn", "changes", "tools", "author", "hub")}
    meta["source"] = meta.get("source") or "agent"
    path = save_skill(home, target, str(edits.get("description") or draft.description),
                      [str(t) for t in edits.get("triggers", draft.triggers)], str(edits.get("body") or draft.body), meta)
    shutil.rmtree(Path(draft.path).parent, ignore_errors=True)
    return path


def discard_draft(home: Path, name: str) -> bool:
    folder = drafts_dir(home) / slug(name)
    if not (folder / "SKILL.md").is_file():
        return False
    shutil.rmtree(folder)
    return True


# ---------------------------------------------------------------- moving skills between agents
def skill_file(skill: Skill, for_other_agent: bool = False) -> str:
    """A skill as SKILL.md text. For another agent (Claude Code reads ~/.claude/skills/<name>/SKILL.md) the front
    matter keeps only name and description, which is all that format asks for; the triggers move into the body."""
    one_line = lambda text: " ".join(text.split())      # noqa: E731
    if for_other_agent:
        trig = f"Use when the request mentions: {', '.join(skill.triggers)}.\n\n" if skill.triggers else ""
        return f"---\nname: {skill.name}\ndescription: {one_line(skill.description)}\n---\n{trig}{skill.body.strip()}\n"
    return render(skill.name, skill.description, skill.triggers, skill.body,
                  {k: v for k, v in skill.meta.items() if k in ("version", "author", "tools")})


def export_skills(home: Path, target: Path, names: list[str] | None = None, overwrite: bool = False) -> list[dict[str, str]]:
    """Copy skills into another agent's skills folder, one folder per skill. An existing, different file is left
    alone unless `overwrite`: a skill someone edited there is theirs."""
    out = []
    for skill in load_skills(home):
        if names and skill.name not in names:
            continue
        dest = Path(target).expanduser() / slug(skill.name) / "SKILL.md"
        text = skill_file(skill, for_other_agent=True)
        if dest.is_file() and dest.read_text(encoding="utf-8") != text and not overwrite:
            out.append({"name": skill.name, "path": str(dest), "status": "kept: a different file is already there"})
            continue
        dest.parent.mkdir(parents=True, exist_ok=True)
        dest.write_text(text, encoding="utf-8")
        out.append({"name": skill.name, "path": str(dest), "status": "written"})
    return out


MAX_SKILL_BYTES = 64_000
MAX_INDEX_BYTES = 512_000


def raw_url(url: str) -> str:
    """A github.com page address for a file becomes the address of the file itself."""
    m = re.match(r"^https://github\.com/([^/]+)/([^/]+)/blob/(.+)$", url.strip())
    return f"https://raw.githubusercontent.com/{m.group(1)}/{m.group(2)}/{m.group(3)}" if m else url.strip()


def _download(url: str, limit: int, opener=None) -> bytes:
    """https only, public addresses only, and never more than `limit` bytes."""
    import urllib.parse
    import urllib.request

    from loopwright.tools.builtin import _assert_public
    parsed = urllib.parse.urlparse(url)
    if parsed.scheme != "https" or not parsed.hostname:
        raise ValueError("only https:// addresses can be installed from")
    _assert_public(parsed.hostname)
    request = urllib.request.Request(url, headers={"User-Agent": "loopwright (skills)"})
    with (opener or urllib.request.urlopen)(request, timeout=10) as response:
        raw = response.read(limit + 1)
    if len(raw) > limit:
        raise ValueError(f"that file is larger than {limit // 1000} KB")
    return raw


def scan(text: str) -> list[dict[str, str]]:
    """What in a skill reads like an instruction to the agent, or like a secret. Shown before anything is saved."""
    from loopwright.guardrails import contains_secret, scan_injection
    findings = [f.to_json() if hasattr(f, "to_json") else {"label": f.label, "excerpt": f.excerpt} for f in scan_injection(text)]
    if contains_secret(text):
        findings.append({"label": "looks like a credential", "excerpt": "(masked)"})
    return findings


def inspect_text(text: str, where: str) -> dict[str, Any]:
    skill = parse_text(text)
    if not skill:
        raise ValueError("that is not a SKILL.md: it needs front matter with at least a name and a description")
    return {"url": where, "name": skill.name, "description": skill.description, "triggers": skill.triggers,
            "body": skill.body, "version": skill.version, "author": skill.meta.get("author", ""),
            "findings": scan(text), "bytes": len(text.encode("utf-8"))}


def fetch_skill(url: str, opener=None) -> dict:
    """Download a SKILL.md, parse it and scan it, without saving anything. A skill from the internet is text that
    will sit in your agent's prompt, so it is shown to you first, with anything that reads like an instruction
    to the agent (rather than a procedure) flagged."""
    address = raw_url(url)
    try:
        raw = _download(address, MAX_SKILL_BYTES, opener)
    except ValueError as exc:
        if "larger than" in str(exc):
            raise ValueError(f"that file is larger than {MAX_SKILL_BYTES // 1000} KB, which is not a skill") from exc
        raise
    return inspect_text(raw.decode("utf-8", errors="replace"), address)


def install_skill(home: Path, fetched: dict) -> Path:
    triggers = fetched.get("triggers") or [w for w in re.findall(r"[a-z]{4,}", fetched["name"].lower().replace("-", " "))][:3]
    meta = {"source": fetched.get("source") or (f"link:{fetched['url']}" if fetched.get("url") else "you"),
            "hub": fetched.get("hub", ""), "author": fetched.get("author", "")}
    path = save_skill(home, fetched["name"], fetched["description"], triggers, fetched["body"], meta)
    if fetched.get("version"):                    # keep the hub's version number, so updates can be spotted
        skill = parse_skill(path)
        if skill and skill.version != int(fetched["version"]):
            path.write_text(render(skill.name, skill.description, skill.triggers, skill.body,
                                   {**skill.meta, "version": str(fetched["version"])}), encoding="utf-8")
    return path


# ---------------------------------------------------------------- hubs: shared collections of skills
def hubs(home: Path) -> list[dict[str, str]]:
    """The bundled hub, then the ones you added (settings.json, skill_hubs)."""
    from loopwright.tools.plugins import load_settings
    extra = [str(h) for h in load_settings(home).get("skill_hubs", [])]
    return [{"id": "loopwright", "where": str(HUB_DIR), "label": "Loopwright hub (bundled)"},
            *({"id": h, "where": h, "label": h} for h in extra)]


def add_hub(home: Path, where: str) -> list[dict[str, str]]:
    from loopwright.tools.plugins import load_settings, save_settings
    where = where.strip()
    if not (where.startswith("https://") or Path(where).expanduser().is_dir()):
        raise ValueError("a hub is an https:// address of an index.json, or a folder on this computer that has one")
    settings = load_settings(home)
    listed = [str(h) for h in settings.get("skill_hubs", [])]
    if where not in listed:
        settings["skill_hubs"] = [*listed, where]
        save_settings(home, settings)
    return hubs(home)


def remove_hub(home: Path, where: str) -> list[dict[str, str]]:
    from loopwright.tools.plugins import load_settings, save_settings
    settings = load_settings(home)
    settings["skill_hubs"] = [h for h in settings.get("skill_hubs", []) if h != where]
    save_settings(home, settings)
    return hubs(home)


def _hub_base(where: str) -> tuple[str, bool]:
    """(the folder or address the index sits in, is it remote)."""
    if where.startswith("https://"):
        url = raw_url(where)
        return (url if url.endswith(".json") else url.rstrip("/") + "/index.json"), True
    folder = Path(where).expanduser()
    return str(folder / "index.json" if folder.is_dir() else folder), False


def hub_index(where: str, opener=None) -> dict[str, Any]:
    index_at, remote = _hub_base(where)
    raw = _download(index_at, MAX_INDEX_BYTES, opener) if remote else Path(index_at).read_bytes()
    data = json.loads(raw.decode("utf-8"))
    if not isinstance(data, dict) or data.get("format") != "loopwright-skills-hub" or not isinstance(data.get("skills"), list):
        raise ValueError("not a skills hub: its index.json needs \"format\": \"loopwright-skills-hub\" and a list of skills")
    rows = []
    for entry in data["skills"]:
        if not isinstance(entry, dict) or not entry.get("name") or not entry.get("path"):
            continue
        if ".." in str(entry["path"]) or str(entry["path"]).startswith("/"):
            continue                                      # an index can only point inside its own hub
        rows.append({"name": slug(entry["name"]), "description": str(entry.get("description", "")),
                     "version": int(entry.get("version", 1) or 1), "author": str(entry.get("author", "")),
                     "triggers": [str(t) for t in entry.get("triggers", [])], "path": str(entry["path"]),
                     "tags": [str(t) for t in entry.get("tags", [])]})
    return {"name": str(data.get("name", "")), "description": str(data.get("description", "")), "skills": rows,
            "index": index_at}


def hub_listing(home: Path, opener=None) -> list[dict[str, Any]]:
    """Every hub with its skills, each marked as not installed, installed, or with a newer version on the hub."""
    installed = {s.name: s for s in load_skills(home)}
    out = []
    for hub in hubs(home):
        try:
            index = hub_index(hub["where"], opener)
        except Exception as exc:                          # one unreachable hub must not hide the others
            out.append({**hub, "error": str(exc), "skills": []})
            continue
        for row in index["skills"]:
            mine = installed.get(row["name"])
            row["installed"] = mine.version if mine and mine.meta.get("hub") == hub["id"] else 0
            row["same_name"] = bool(mine) and not row["installed"]
            row["update"] = bool(row["installed"]) and row["version"] > row["installed"]
        out.append({**hub, "name": index["name"] or hub["label"], "description": index["description"], "skills": index["skills"]})
    return out


def hub_fetch(home: Path, hub_id: str, name: str, opener=None) -> dict[str, Any]:
    """One hub skill, read and scanned, not yet installed."""
    hub = next((h for h in hubs(home) if h["id"] == hub_id), None)
    if not hub:
        raise KeyError(f"no hub {hub_id!r}")
    index = hub_index(hub["where"], opener)
    row = next((r for r in index["skills"] if r["name"] == slug(name)), None)
    if not row:
        raise KeyError(f"the hub has no skill called {name!r}")
    if index["index"].startswith("https://"):
        where = index["index"].rsplit("/", 1)[0] + "/" + row["path"]
        text = _download(where, MAX_SKILL_BYTES, opener).decode("utf-8", errors="replace")
    else:
        file = (Path(index["index"]).parent / row["path"]).resolve()
        if Path(index["index"]).parent.resolve() not in file.parents:
            raise ValueError("that skill points outside its hub")
        where, text = str(file), file.read_text(encoding="utf-8")
    fetched = inspect_text(text, where)
    if fetched["name"] != row["name"]:
        raise ValueError(f"the hub lists {row['name']!r} but the file is called {fetched['name']!r}")
    current = find_skill(home, row["name"])
    return {**fetched, "version": row["version"], "author": row["author"] or fetched.get("author", ""), "hub": hub["id"],
            "source": f"hub:{hub['id']}", "current": current.to_json(home) if current else None}


def publish_skill(home: Path, name: str, folder: Path, author: str = "") -> dict[str, Any]:
    """Write one of your skills into a hub folder (a clone of a shared repository, say) and list it in that hub's
    index.json, ready to commit and offer back. A skill with a secret in it is refused."""
    skill = find_skill(home, name)
    if not skill:
        raise KeyError(f"no skill called {name!r}")
    text = render(skill.name, skill.description, skill.triggers, skill.body,
                  {"version": str(skill.version), "author": author or skill.meta.get("author", ""), "tools": skill.tools})
    findings = scan(text)
    if any(f["label"] == "looks like a credential" for f in findings):
        raise ValueError("that skill contains something that looks like a credential; take it out before publishing")
    folder = Path(folder).expanduser()
    folder.mkdir(parents=True, exist_ok=True)
    rel = f"skills/{skill.name}/SKILL.md"
    (folder / rel).parent.mkdir(parents=True, exist_ok=True)
    (folder / rel).write_text(text, encoding="utf-8")
    index_file = folder / "index.json"
    data = json.loads(index_file.read_text(encoding="utf-8")) if index_file.is_file() else \
        {"format": "loopwright-skills-hub", "name": folder.name, "description": "", "skills": []}
    entry = {"name": skill.name, "description": skill.description, "version": skill.version,
             "author": author or skill.meta.get("author", ""), "triggers": skill.triggers, "path": rel}
    data["skills"] = [s for s in data.get("skills", []) if s.get("name") != skill.name] + [entry]
    data["skills"].sort(key=lambda s: s["name"])
    index_file.write_text(json.dumps(data, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    return {"path": str(folder / rel), "index": str(index_file), "findings": findings, "entry": entry}
