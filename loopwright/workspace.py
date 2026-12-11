"""THE WORKSPACE: the one folder the agent's file tools, shell and Python workbench work in.

By default it is ~/.loopwright/workspace, a folder of the agent's own. Point it
at a real project and the same tools work on your code:

    loopwright serve --project ~/code/my-app        (or ask, chat, mcp ...)
    ~/.loopwright/settings.json  {"project": "~/code/my-app"}
    LOOPWRIGHT_PROJECT=~/code/my-app

Every path a tool is given is resolved first and then checked to be inside
this folder, so `../../etc/passwd` and a symlink that points out cannot
escape. A project's own instructions (AGENTS.md, or CLAUDE.md) are read into
the prompt, as a coding agent would.

Trust. Files in the agent's own workspace may have come from anywhere (a
download, an upload), so reading one taints the turn like a web page. A
project folder you pointed it at is yours, so reading your own code does not
lock the shell for the rest of the turn. Set "project_trusted": false in
settings.json for a repository you cloned and have not read.
"""

from __future__ import annotations

import json
import os
from pathlib import Path
from typing import Any

from loopwright.tools.registry import ToolError

INSTRUCTION_FILES = ("AGENTS.md", "CLAUDE.md")
INSTRUCTION_CHARS = 8000
SKIP_DIRS = {".git", "node_modules", "__pycache__", ".venv", "venv", ".mypy_cache", ".pytest_cache", ".ruff_cache",
             "dist", "build", ".next", ".tox", ".workbench", ".loopwright-undo"}


def _settings(home: Path) -> dict[str, Any]:
    try:
        data = json.loads((Path(home) / "settings.json").read_text(encoding="utf-8"))
        return data if isinstance(data, dict) else {}
    except (OSError, json.JSONDecodeError):
        return {}


def project(home: Path) -> Path | None:
    """The project folder you pointed the agent at, if any (the environment wins over settings.json)."""
    if (Path(home) / "SCRATCH").exists():        # a fork works on a copy of the project, never on the project
        return None
    raw = os.environ.get("LOOPWRIGHT_PROJECT") or str(_settings(home).get("project") or "")
    if not raw:
        return None
    path = Path(raw).expanduser().resolve()
    return path if path.is_dir() else None


def root(home: Path) -> Path:
    """Where the file tools, the shell and the workbench work."""
    folder = project(home) or (Path(home) / "workspace").resolve()
    folder.mkdir(parents=True, exist_ok=True)
    return folder


def trusted(home: Path) -> bool:
    """Is reading a file here the same as reading your own code (True), or like reading a web page (False)?"""
    return project(home) is not None and _settings(home).get("project_trusted", True) is not False


def inside(home: Path, rel: str) -> Path:
    """A path a tool was given, resolved and checked to be inside the workspace."""
    base = root(home)
    rel = str(rel or ".").strip()
    target = (base / rel).resolve() if not os.path.isabs(rel) else Path(rel).resolve()
    if target != base and base not in target.parents:
        raise ToolError(f"refused: that path is outside the workspace ({base})")
    return target


def shown(home: Path, path: Path) -> str:
    """A path as the model and the cockpit see it: relative to the workspace."""
    try:
        return str(path.relative_to(root(home))) or "."
    except ValueError:
        return str(path)


def instructions(home: Path) -> tuple[str, str]:
    """(file name, text) of the project's own instructions, when a project folder is set and has one."""
    folder = project(home)
    if folder is None:
        return "", ""
    for name in INSTRUCTION_FILES:
        path = folder / name
        if path.is_file():
            try:
                return name, path.read_text(encoding="utf-8", errors="replace")[:INSTRUCTION_CHARS]
            except OSError:
                continue
    return "", ""
