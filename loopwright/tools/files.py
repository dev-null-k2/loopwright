"""FILES: read, find, search, write and edit files in the workspace, with every change undoable.

A coding agent spends most of its time here: find the file, read the part that
matters, change a few lines, run the tests. These tools do the first four and
the shell or the Python workbench does the fifth. All of them work inside one
folder (loopwright/workspace.py): the agent's own workspace, or a project you
pointed it at.

  list_files    the files under a folder, matching a glob, skipping .git,
                node_modules and the like
  search_files  a regular expression across files, with file and line
  read_file     a file, or a range of its lines
  write_file    create or replace a file
  edit_file     replace one exact piece of text that occurs once (so the edit
                cannot land in the wrong place), or every occurrence if asked

Writing is an outside effect: you see the change before it happens (or say yes
once for the conversation), and it is refused in a turn that read a web page.
Each write shows its diff on the step. Before a file is first changed in a turn,
what it held is kept, so `loopwright undo` (or Undo under the reply) puts every
file that turn touched back as it was.
"""

from __future__ import annotations

import difflib
import fnmatch
import json
import re
import shutil
import time
from pathlib import Path
from typing import Any

from loopwright import workspace
from loopwright.tools.registry import Tool, ToolContext, ToolError

MAX_READ, MAX_LINES, MAX_HITS, MAX_LIST, MAX_WRITE = 60_000, 400, 80, 400, 2_000_000
_S = {"type": "string"}


def _untrusted_unless_yours(ctx: ToolContext) -> bool:
    return not workspace.trusted(ctx.home)


def _files(base: Path, pattern: str) -> list[Path]:
    out = []
    for path in sorted(base.rglob("*")):
        rel = path.relative_to(base)
        if any(part in workspace.SKIP_DIRS for part in rel.parts) or not path.is_file():
            continue
        if pattern and not (fnmatch.fnmatch(str(rel), pattern) or fnmatch.fnmatch(path.name, pattern)):
            continue
        out.append(path)
        if len(out) >= 5000:
            break
    return out


def _text(path: Path) -> str:
    raw = path.read_bytes()
    if b"\x00" in raw[:4096]:
        raise ToolError(f"{path.name} looks like a binary file; open it with run_python")
    return raw.decode("utf-8", errors="replace")


# ------------------------------------------------------------------ reading
def list_files(args: dict[str, Any], ctx: ToolContext) -> dict[str, Any]:
    base = workspace.inside(ctx.home, args.get("path") or ".")
    if not base.is_dir():
        raise ToolError(f"{args.get('path')} is not a folder in the workspace")
    found = _files(base, str(args.get("pattern") or ""))
    rows = [f"{workspace.shown(ctx.home, p)}  ({p.stat().st_size:,} bytes)" for p in found[:MAX_LIST]]
    return {"folder": workspace.shown(ctx.home, base), "files": rows, "count": len(found),
            **({"note": f"only the first {MAX_LIST} are listed"} if len(found) > MAX_LIST else {})}


def search_files(args: dict[str, Any], ctx: ToolContext) -> dict[str, Any]:
    try:
        rx = re.compile(str(args["pattern"]), 0 if args.get("case_sensitive") else re.I)
    except re.error as exc:
        raise ToolError(f"not a valid regular expression: {exc}") from exc
    base = workspace.inside(ctx.home, args.get("path") or ".")
    files = [base] if base.is_file() else _files(base, str(args.get("glob") or ""))
    hits, searched = [], 0
    for path in files:
        try:
            text = _text(path)
        except (ToolError, OSError):
            continue
        searched += 1
        for number, line in enumerate(text.splitlines(), 1):
            if rx.search(line):
                hits.append(f"{workspace.shown(ctx.home, path)}:{number}: {line.strip()[:240]}")
                if len(hits) >= MAX_HITS:
                    break
        if len(hits) >= MAX_HITS:
            break
    ctx.rec.emit("file.search", "tools", f"Searched {searched} file(s) for /{args['pattern']}/: {len(hits)} line(s)",
                 "A regular expression run over the files in the workspace, line by line, the way grep does, skipping "
                 ".git, node_modules and other generated folders. Each hit is a file, a line number and the line.",
                 src="toolgate", status="ok" if hits else "skip",
                 data={"pattern": args["pattern"], "path": workspace.shown(ctx.home, base), "files_searched": searched,
                       "hits": hits[:MAX_HITS]})
    return {"pattern": args["pattern"], "matches": hits, "files_searched": searched,
            **({"note": f"stopped at {MAX_HITS} matches"} if len(hits) >= MAX_HITS else {})}


def read_file(args: dict[str, Any], ctx: ToolContext) -> str:
    """Reads inside the workspace folder only. The path is resolved first and
    then checked, so `../../etc/passwd` and symlinks cannot escape."""
    base = workspace.root(ctx.home)
    seed = base / "welcome.txt"
    if workspace.project(ctx.home) is None and not any(base.iterdir()):
        seed.write_text("This is the agent's workspace. Files here are the only files read_file can open.\n",
                        encoding="utf-8")
    target = workspace.inside(ctx.home, args["path"])
    if not target.is_file():
        names = ", ".join(sorted(p.name for p in base.iterdir() if p.name not in workspace.SKIP_DIRS)[:40]) or "(empty)"
        raise ToolError(f"no such file in the workspace. Files: {names}")
    text = _text(target)
    lines = text.splitlines()
    start = max(int(args.get("start_line") or 1), 1)
    count = min(int(args.get("max_lines") or MAX_LINES), 2000)
    if start == 1 and len(text) <= MAX_READ and len(lines) <= count:
        return text
    part = "\n".join(lines[start - 1:start - 1 + count])[:MAX_READ]
    end = min(start - 1 + count, len(lines))
    return f"[lines {start}-{end} of {len(lines)} in {args['path']}; ask for start_line={end + 1} to read on]\n{part}"


# ------------------------------------------------------------------ writing, with undo
def _undo_dir(ctx: ToolContext) -> Path:
    return ctx.home / "undo" / ctx.rec.turn_id


def _keep(ctx: ToolContext, target: Path) -> None:
    """Before a file is first changed in a turn, keep what it held (or that it did not exist)."""
    folder = _undo_dir(ctx)
    manifest = folder / "manifest.json"
    entries = json.loads(manifest.read_text(encoding="utf-8")) if manifest.is_file() else []
    if any(e["path"] == str(target) for e in entries):
        return
    folder.mkdir(parents=True, exist_ok=True)
    backup = ""
    if target.is_file():
        backup = f"{len(entries)}.bak"
        shutil.copy2(target, folder / backup)
    entries.append({"path": str(target), "shown": workspace.shown(ctx.home, target), "existed": target.is_file(),
                    "backup": backup, "at": time.time()})
    manifest.write_text(json.dumps(entries, indent=1), encoding="utf-8")


def _diff(before: str, after: str, name: str) -> tuple[str, int, int]:
    lines = list(difflib.unified_diff(before.splitlines(), after.splitlines(), f"a/{name}", f"b/{name}", lineterm="", n=2))
    added = sum(1 for line in lines if line.startswith("+") and not line.startswith("+++"))
    removed = sum(1 for line in lines if line.startswith("-") and not line.startswith("---"))
    return "\n".join(lines)[:8000], added, removed


def _write(ctx: ToolContext, target: Path, before: str | None, after: str, how: str) -> dict[str, Any]:
    if len(after.encode()) > MAX_WRITE:
        raise ToolError(f"refused: more than {MAX_WRITE // 1_000_000} MB in one write")
    _keep(ctx, target)
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(after, encoding="utf-8")
    name = workspace.shown(ctx.home, target)
    diff, added, removed = _diff(before or "", after, name)
    ctx.rec.emit("file.write", "tools", f"{'Created' if before is None else 'Edited'} {name}: +{added} -{removed}",
                 "A file in the workspace was changed. The diff is the exact change. What the file held before this turn "
                 "first touched it is kept, so Undo under the reply (or `loopwright undo`) puts every file the turn "
                 "changed back as it was.",
                 src="toolgate", data={"path": name, "how": how, "created": before is None, "added": added,
                                       "removed": removed, "diff": diff, "bytes": len(after.encode())})
    return {"path": name, "created": before is None, "lines_added": added, "lines_removed": removed}


def write_file(args: dict[str, Any], ctx: ToolContext) -> dict[str, Any]:
    target = workspace.inside(ctx.home, args["path"])
    if target.is_dir():
        raise ToolError(f"{args['path']} is a folder")
    before = _text(target) if target.is_file() else None
    return _write(ctx, target, before, str(args["content"]), "write")


def edit_file(args: dict[str, Any], ctx: ToolContext) -> dict[str, Any]:
    target = workspace.inside(ctx.home, args["path"])
    if not target.is_file():
        raise ToolError(f"no such file: {args['path']} (use write_file to create one)")
    before, old, new = _text(target), str(args["old_text"]), str(args["new_text"])
    if not old:
        raise ToolError("old_text is empty: say which text to replace")
    count = before.count(old)
    if count == 0:
        close = difflib.get_close_matches(old.strip().splitlines()[0] if old.strip() else old, before.splitlines(), n=1, cutoff=0.6)
        raise ToolError("old_text was not found in the file; it must match exactly, spaces included"
                        + (f". The closest line is: {close[0].strip()!r}" if close else ""))
    if count > 1 and not args.get("replace_all"):
        raise ToolError(f"old_text occurs {count} times; add the lines around it so it occurs once, or set replace_all")
    after = before.replace(old, new) if args.get("replace_all") else before.replace(old, new, 1)
    return {**_write(ctx, target, before, after, "edit"), "replaced": count if args.get("replace_all") else 1}


def undo(home: Path, turn_id: str) -> list[dict[str, Any]]:
    """Put back every file a turn changed, as it was before the turn. Returns what was done, file by file."""
    folder = Path(home) / "undo" / re.sub(r"[^\w\-]", "", turn_id)
    manifest = folder / "manifest.json"
    if not manifest.is_file():
        raise FileNotFoundError(f"turn {turn_id} changed no files (or they were already put back)")
    done = []
    for entry in reversed(json.loads(manifest.read_text(encoding="utf-8"))):
        target = Path(entry["path"])
        if entry["existed"]:
            target.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(folder / entry["backup"], target)
            done.append({"path": entry["shown"], "action": "restored"})
        elif target.is_file():
            target.unlink()
            done.append({"path": entry["shown"], "action": "removed (the turn created it)"})
    shutil.rmtree(folder, ignore_errors=True)
    return done


def undo_turn(home: Path, turn_id: str) -> tuple[list[dict[str, Any]], str]:
    """Undo a turn's file changes, recorded as a turn of its own so it shows in Activity and replays. -> (done, its id)."""
    import datetime as dt

    from loopwright.events import Recorder, new_id, write_trace
    done = undo(home, turn_id)
    rec = Recorder(new_id())
    rec.emit("file.undo", "tools", f"Undid {len(done)} file change(s) made by turn {turn_id}",
             "Every file a turn changed was kept as it was before the turn first touched it. Undo puts each one back, "
             "and removes the files the turn created. Nothing else the turn did (memory, messages) is affected.",
             src="user", data={"turn_id": turn_id, "files": done})
    header = {"turn_id": rec.turn_id, "session": "undo", "message": f"Undo the file changes of {turn_id}",
              "started": dt.datetime.now().isoformat(timespec="seconds"), "provider": "", "model": "", "options": {}}
    write_trace(Path(home), header, rec.events, {"reply": "\n".join(f"{d['path']}: {d['action']}" for d in done), "ok": True,
                                                 "receipt": {"line": "no model calls"}, "checks": []})
    return done, rec.turn_id


def changed(home: Path, turn_id: str) -> list[str]:
    manifest = Path(home) / "undo" / re.sub(r"[^\w\-]", "", turn_id) / "manifest.json"
    if not manifest.is_file():
        return []
    return [e["shown"] for e in json.loads(manifest.read_text(encoding="utf-8"))]


def file_tools() -> list[Tool]:
    return [
        Tool("list_files", "List the files in the workspace (or a folder in it), optionally matching a glob such as '*.py' "
             "or 'src/**/*.ts'. Generated folders (.git, node_modules ...) are skipped.",
             {"type": "object", "properties": {"path": {**_S, "description": "a folder, relative to the workspace; default the top"},
                                               "pattern": {**_S, "description": "a glob, e.g. *.py"}}, "additionalProperties": False},
             list_files),
        Tool("search_files", "Search the files in the workspace for a regular expression, like grep: each match comes back "
             "as file:line: text. Use it to find where something is defined or used.",
             {"type": "object", "properties": {"pattern": {**_S, "description": "a regular expression"},
                                               "path": {**_S, "description": "a folder or file to search; default everything"},
                                               "glob": {**_S, "description": "only files matching this, e.g. *.py"},
                                               "case_sensitive": {"type": "boolean"}},
              "required": ["pattern"], "additionalProperties": False},
             search_files, untrusted=True, taints=_untrusted_unless_yours),
        Tool("read_file", "Read a text file from the workspace. For a long file, read a range of lines with start_line "
             "and max_lines.",
             {"type": "object", "properties": {"path": {**_S, "description": "path relative to the workspace"},
                                               "start_line": {"type": "integer"}, "max_lines": {"type": "integer"}},
              "required": ["path"]},
             read_file, untrusted=True, taints=_untrusted_unless_yours),
        Tool("write_file", "Create a file in the workspace, or replace all of it. For a small change to an existing file, "
             "use edit_file instead. The user approves the change, and can undo it.",
             {"type": "object", "properties": {"path": _S, "content": _S}, "required": ["path", "content"],
              "additionalProperties": False},
             write_file, effect="external", remember_ok=True),
        Tool("edit_file", "Change part of a file: old_text must match the file exactly (spaces and line breaks included) "
             "and occur once; include a few lines around it to make it unique. Set replace_all to change every occurrence. "
             "The user approves the change, and can undo it.",
             {"type": "object", "properties": {"path": _S, "old_text": _S, "new_text": _S, "replace_all": {"type": "boolean"}},
              "required": ["path", "old_text", "new_text"], "additionalProperties": False},
             edit_file, effect="external", remember_ok=True),
    ]
