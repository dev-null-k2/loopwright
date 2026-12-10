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
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from pathlib import Path

from loopwright.config import PACKAGE_DIR


@dataclass
class Skill:
    name: str
    description: str
    triggers: list[str] = field(default_factory=list)
    body: str = ""
    path: str = ""

    def matches(self, message: str) -> str | None:
        """The first trigger found in the message as a whole word or phrase."""
        lowered = message.lower()
        for trigger in self.triggers:
            if re.search(rf"(?<![a-z]){re.escape(trigger.lower())}(?![a-z])", lowered):
                return trigger
        return None


def parse_skill(path: Path) -> Skill | None:
    text = path.read_text(encoding="utf-8")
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
    return Skill(meta["name"], meta["description"], triggers, match.group(2).strip(), str(path))


def load_skills(home: Path | None = None) -> list[Skill]:
    """Bundled skills first, then the user's own; a user skill with the same
    name replaces the bundled one."""
    found: dict[str, Skill] = {}
    roots = [PACKAGE_DIR / "skills"] + ([Path(home) / "skills"] if home else [])
    for root in roots:
        if not root.is_dir():
            continue
        for path in sorted(root.glob("*/SKILL.md")):
            skill = parse_skill(path)
            if skill:
                found[skill.name] = skill
    return list(found.values())


def match_skills(skills: list[Skill], message: str) -> list[tuple[Skill, str]]:
    out = []
    for skill in skills:
        trigger = skill.matches(message)
        if trigger:
            out.append((skill, trigger))
    return out


def save_skill(home: Path, name: str, description: str, triggers: list[str], body: str) -> Path:
    """Write a user skill to <home>/skills/<name>/SKILL.md. The name is reduced
    to a safe slug first, so it can never point outside the skills folder."""
    slug = re.sub(r"[^a-z0-9]+", "-", name.lower()).strip("-")[:40]
    if not slug or not description.strip() or not body.strip():
        raise ValueError("a skill needs a name, a description and instructions")
    path = Path(home) / "skills" / slug / "SKILL.md"
    path.parent.mkdir(parents=True, exist_ok=True)
    one_line = lambda text: " ".join(text.split())      # noqa: E731  (front matter is line-based)
    path.write_text(f"---\nname: {slug}\ndescription: {one_line(description)}\n"
                    f"triggers: {', '.join(one_line(t) for t in triggers if t.strip())}\n---\n{body.strip()}\n",
                    encoding="utf-8")
    return path


def delete_skill(home: Path, name: str) -> bool:
    """Remove a user skill. Bundled skills cannot be deleted, only overridden."""
    slug = re.sub(r"[^a-z0-9]+", "-", name.lower()).strip("-")
    folder = Path(home) / "skills" / slug
    if not (folder / "SKILL.md").is_file():
        return False
    (folder / "SKILL.md").unlink()
    folder.rmdir()
    return True


# ---------------------------------------------------------------- moving skills between agents
def skill_file(skill: Skill, for_other_agent: bool = False) -> str:
    """A skill as SKILL.md text. For another agent (Claude Code reads ~/.claude/skills/<name>/SKILL.md) the front
    matter keeps only name and description, which is all that format asks for; the triggers move into the body."""
    one_line = lambda text: " ".join(text.split())      # noqa: E731
    if for_other_agent:
        trig = f"Use when the request mentions: {', '.join(skill.triggers)}.\n\n" if skill.triggers else ""
        return f"---\nname: {skill.name}\ndescription: {one_line(skill.description)}\n---\n{trig}{skill.body.strip()}\n"
    return (f"---\nname: {skill.name}\ndescription: {one_line(skill.description)}\n"
            f"triggers: {', '.join(skill.triggers)}\n---\n{skill.body.strip()}\n")


def export_skills(home: Path, target: Path, names: list[str] | None = None, overwrite: bool = False) -> list[dict[str, str]]:
    """Copy skills into another agent's skills folder, one folder per skill. An existing, different file is left
    alone unless `overwrite`: a skill someone edited there is theirs."""
    out = []
    for skill in load_skills(home):
        if names and skill.name not in names:
            continue
        slug = re.sub(r"[^a-z0-9]+", "-", skill.name.lower()).strip("-")[:40]
        dest = Path(target).expanduser() / slug / "SKILL.md"
        text = skill_file(skill, for_other_agent=True)
        if dest.is_file() and dest.read_text(encoding="utf-8") != text and not overwrite:
            out.append({"name": skill.name, "path": str(dest), "status": "kept: a different file is already there"})
            continue
        dest.parent.mkdir(parents=True, exist_ok=True)
        dest.write_text(text, encoding="utf-8")
        out.append({"name": skill.name, "path": str(dest), "status": "written"})
    return out


MAX_SKILL_BYTES = 64_000


def raw_url(url: str) -> str:
    """A github.com page address for a file becomes the address of the file itself."""
    m = re.match(r"^https://github\.com/([^/]+)/([^/]+)/blob/(.+)$", url.strip())
    return f"https://raw.githubusercontent.com/{m.group(1)}/{m.group(2)}/{m.group(3)}" if m else url.strip()


def fetch_skill(url: str, opener=None) -> dict:
    """Download a SKILL.md, parse it and scan it, without saving anything. A skill from the internet is text that
    will sit in your agent's prompt, so it is shown to you first, with anything that reads like an instruction
    to the agent (rather than a procedure) flagged."""
    import tempfile
    import urllib.parse
    import urllib.request

    from loopwright.guardrails import scan_injection
    from loopwright.tools.builtin import _assert_public
    address = raw_url(url)
    parsed = urllib.parse.urlparse(address)
    if parsed.scheme != "https" or not parsed.hostname:
        raise ValueError("only https:// addresses can be installed from")
    _assert_public(parsed.hostname)
    request = urllib.request.Request(address, headers={"User-Agent": "loopwright (skill install)"})
    with (opener or urllib.request.urlopen)(request, timeout=10) as response:
        raw = response.read(MAX_SKILL_BYTES + 1)
    if len(raw) > MAX_SKILL_BYTES:
        raise ValueError(f"that file is larger than {MAX_SKILL_BYTES // 1000} KB, which is not a skill")
    text = raw.decode("utf-8", errors="replace")
    with tempfile.TemporaryDirectory() as tmp:
        file = Path(tmp) / "SKILL.md"
        file.write_text(text, encoding="utf-8")
        skill = parse_skill(file)
    if not skill:
        raise ValueError("that is not a SKILL.md: it needs front matter with at least a name and a description")
    findings = [f.to_json() if hasattr(f, "to_json") else {"label": f.label, "excerpt": f.excerpt} for f in scan_injection(text)]
    return {"url": address, "name": skill.name, "description": skill.description, "triggers": skill.triggers,
            "body": skill.body, "findings": findings, "bytes": len(raw)}


def install_skill(home: Path, fetched: dict) -> Path:
    triggers = fetched.get("triggers") or [w for w in re.findall(r"[a-z]{4,}", fetched["name"].lower().replace("-", " "))][:3]
    return save_skill(home, fetched["name"], fetched["description"], triggers, fetched["body"])
