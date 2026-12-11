"""THE PYTHON WORKBENCH: a code interpreter that remembers.

`run_python` runs Python in a long-lived process of its own, one per
conversation, so a variable set in one call is still there in the next: load a
file, look at it, then chart it, the way you would in a notebook. What comes
back is what a notebook cell shows: what was printed, the value of the last
line (a table shown as a table), the error with its traceback, and any chart
drawn with matplotlib, saved as an image and shown on the step.

It is code a language model wrote, run on your machine, so everything that
applies to the shell applies here:

  approval       an outside-effect tool: you see the code before it runs
                 (or say yes once for the conversation)
  a sandbox      the operating system's, where there is one: no network,
                 writes only inside the workspace
  a clean room   the workspace is the working folder; the environment holds no
                 API keys
  limits         60 seconds a run (then the process is restarted and its
                 variables are gone), 30 idle minutes before it is shut down,
                 output capped

What it reads and prints is fenced as untrusted, like the shell's output, but
running your own code does not by itself lock the rest of the turn: a turn
that read a web page still cannot run code afterwards.

The process speaks a tiny protocol over its standard streams: a JSON request
per line in, a JSON answer per line out, marked so that anything else a
library prints cannot be mistaken for an answer.
"""

from __future__ import annotations

import atexit
import json
import os
import queue
import shutil
import subprocess
import sys
import threading
import time
import uuid
from pathlib import Path
from typing import Any

from loopwright import workspace
from loopwright.tools.registry import Tool, ToolContext, ToolError
from loopwright.tools.shell import clean_env, sandbox_for

RUN_S = 60
IDLE_S = 30 * 60
MAX_TEXT = 6000
MAX_FIGURES = 6
MARK = "\x1elw-kernel\x1e"

KERNEL = r'''
import ast, contextlib, io, json, linecache, os, sys, traceback
MARK, OUT = sys.argv[1], sys.argv[2]
sys.path.insert(0, os.getcwd())
ns = {"__name__": "__main__"}
reply_to = os.fdopen(os.dup(1), "w", encoding="utf-8")       # answers go here; what the code prints is caught

def table(value):
    pandas = sys.modules.get("pandas")             # only if the code itself used pandas: importing it takes a second
    if pandas is None:
        return None
    if isinstance(value, pandas.Series):
        value = value.to_frame()
    if isinstance(value, pandas.DataFrame):
        head = value.head(50)
        cols = ([str(head.index.name or "")] if not isinstance(head.index, pandas.RangeIndex) else []) + [str(c) for c in head.columns]
        rows = [([str(i)] if not isinstance(head.index, pandas.RangeIndex) else []) + [str(v) for v in r]
                for i, r in zip(head.index, head.itertuples(index=False))]
        return {"columns": cols, "rows": rows, "shape": list(value.shape)}
    return None

def figures():
    plt = sys.modules.get("matplotlib.pyplot")
    if plt is None:
        return []
    saved = []
    for number in plt.get_fignums()[:6]:
        path = os.path.join(OUT, f"figure-{os.getpid()}-{len(os.listdir(OUT))}.png")
        plt.figure(number).savefig(path, dpi=100, bbox_inches="tight")
        saved.append(path)
    plt.close("all")
    return saved

def variables():
    out = []
    for name, value in list(ns.items()):
        if name.startswith("_") or type(value).__name__ in ("module", "function", "type", "builtin_function_or_method"):
            continue
        shape = getattr(value, "shape", None)
        out.append({"name": name, "type": type(value).__name__,
                    "about": str(shape) if shape is not None else (f"{len(value)} items" if hasattr(value, "__len__") and not isinstance(value, str) else repr(value)[:60])})
    return out[:40]

cells = 0

def run(code):
    global cells
    cells += 1
    name = f"<cell-{cells}>"
    linecache.cache[name] = (len(code), None, code.splitlines(True), name)      # so a traceback can quote the code
    out, err = io.StringIO(), io.StringIO()
    result = error = shown = None
    try:
        tree = ast.parse(code, name, "exec")
        last = tree.body.pop() if tree.body and isinstance(tree.body[-1], ast.Expr) else None
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            exec(compile(tree, name, "exec"), ns)
            if last is not None:
                value = eval(compile(ast.Expression(last.value), name, "eval"), ns)
                if value is not None:
                    shown = table(value)
                    result = value.to_string(max_rows=30) if shown is not None and hasattr(value, "to_string") else repr(value)
    except BaseException as exc:
        if isinstance(exc, KeyboardInterrupt):
            raise
        lines = traceback.format_exception(type(exc), exc, exc.__traceback__)
        error = "".join([lines[0]] + [l for l in lines[1:] if l.startswith('  File "<cell-') or not l.startswith("  File")])
    return {"stdout": out.getvalue(), "stderr": err.getvalue(), "result": result, "table": shown,
            "error": error, "figures": figures(), "variables": variables()}

for line in sys.stdin:
    try:
        request = json.loads(line)
    except ValueError:
        continue
    answer = run(request.get("code", ""))
    reply_to.write(MARK + json.dumps({"id": request.get("id"), **answer}, default=str) + "\n")
    reply_to.flush()
'''


class Kernel:
    """One Python process for one conversation."""

    def __init__(self, folder: Path):
        self.folder = folder
        self.out = folder / ".workbench"
        self.out.mkdir(parents=True, exist_ok=True)
        prefix, self.sandbox, self.note = sandbox_for(folder)
        env = {**clean_env(folder), "MPLBACKEND": "Agg", "MPLCONFIGDIR": str(self.out / "mpl"), "PYTHONDONTWRITEBYTECODE": "1",
               "PYTHONIOENCODING": "utf-8", "PYTHONUNBUFFERED": "1"}
        self.proc = subprocess.Popen([*prefix, sys.executable, "-c", KERNEL, MARK, str(self.out)], cwd=folder, env=env,
                                     stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                                     text=True, encoding="utf-8", errors="replace")
        self.lines: queue.Queue[str | None] = queue.Queue()
        self.stray: list[str] = []
        threading.Thread(target=self._read, daemon=True).start()
        threading.Thread(target=self._drain, daemon=True).start()
        self.used = time.monotonic()
        self.runs = 0

    def _read(self) -> None:
        assert self.proc.stdout is not None
        for line in self.proc.stdout:
            self.lines.put(line)
        self.lines.put(None)

    def _drain(self) -> None:                   # what C code or a child process writes straight to the streams
        assert self.proc.stderr is not None
        for line in self.proc.stderr:
            self.stray.append(line)
            del self.stray[:-200]

    def alive(self) -> bool:
        return self.proc.poll() is None

    def run(self, code: str, limit: float) -> dict[str, Any]:
        rid = uuid.uuid4().hex
        assert self.proc.stdin is not None
        self.proc.stdin.write(json.dumps({"id": rid, "code": code}) + "\n")
        self.proc.stdin.flush()
        deadline, extra = time.monotonic() + limit, []
        while True:
            try:
                line = self.lines.get(timeout=max(0.05, deadline - time.monotonic()))
            except queue.Empty:
                raise TimeoutError from None
            if line is None:
                raise ProcessLookupError("".join(self.stray[-20:]))
            if line.startswith(MARK):
                answer = json.loads(line[len(MARK):])
                if answer.get("id") == rid:
                    answer["stdout"] = "".join(extra) + answer.get("stdout", "")
                    self.used, self.runs = time.monotonic(), self.runs + 1
                    return answer
            else:
                extra.append(line)
            if time.monotonic() > deadline:
                raise TimeoutError

    def stop(self) -> None:
        try:
            self.proc.kill()
            self.proc.wait(timeout=5)
        except (OSError, subprocess.SubprocessError):
            pass


_kernels: dict[tuple[str, str], Kernel] = {}
_lock = threading.Lock()


def _kernel(folder: Path, session: str, fresh: bool) -> tuple[Kernel, bool]:
    """-> (the conversation's process, whether it was just started)."""
    key = (str(folder), session)
    with _lock:
        now = time.monotonic()
        for old_key, old in list(_kernels.items()):
            if now - old.used > IDLE_S or not old.alive():
                old.stop()
                del _kernels[old_key]
        kernel = _kernels.get(key)
        if kernel is not None and fresh:
            kernel.stop()
            kernel = None
        started = kernel is None
        if started:
            kernel = _kernels[key] = Kernel(folder)
        return kernel, started


def shutdown(folder: Path | None = None) -> int:
    """Stop the workbench processes (all, or the ones working in one folder). Returns how many."""
    with _lock:
        keys = [k for k in _kernels if folder is None or k[0] == str(folder)]
        for key in keys:
            _kernels.pop(key).stop()
    return len(keys)


atexit.register(shutdown)


def run_python(args: dict[str, Any], ctx: ToolContext) -> dict[str, Any]:
    code = str(args.get("code", ""))
    if not code.strip():
        raise ToolError("give some Python to run")
    folder = workspace.root(ctx.home)
    session = ctx.session or "default"
    kernel, started = _kernel(folder, session, bool(args.get("restart")))
    began = time.perf_counter()
    restarted = ""
    try:
        answer = kernel.run(code, RUN_S)
    except TimeoutError:
        _kernel(folder, session, True)
        restarted = f"stopped after {RUN_S} seconds; the workbench was restarted, so its variables are gone"
        answer = {"stdout": "", "stderr": "", "result": None, "table": None, "error": restarted, "figures": [], "variables": []}
    except ProcessLookupError as exc:
        _kernel(folder, session, True)
        restarted = "the Python process ended (it may have run out of memory or called exit); it was restarted, so its variables are gone"
        answer = {"stdout": "", "stderr": str(exc)[-1500:], "result": None, "table": None, "error": restarted,
                  "figures": [], "variables": []}
    ms = int((time.perf_counter() - began) * 1000)
    shots = _keep_figures(ctx, answer.get("figures", []))
    ok = not answer.get("error")
    title = ("Python ran" if ok else "Python raised an error") + (f", {len(shots)} chart(s)" if shots else "") \
        + (" (a new workbench)" if started else "")
    ctx.rec.emit("python.run", "tools", title,
                 "The model's code ran in the Python workbench: a process of its own for this conversation, so what one run "
                 "defines the next can use. It runs in the workspace with no API keys, a time limit and the operating "
                 f"system's sandbox where there is one ({kernel.note}). Printed output, the last line's value, tables and "
                 "charts come back; the model reads them as untrusted text, and you see them here.",
                 src="toolgate", status="ok" if ok else "warn", dur_ms=ms,
                 data={"code": code[:4000], "stdout": answer.get("stdout", "")[:3000], "stderr": answer.get("stderr", "")[:1500],
                       "result": (answer.get("result") or "")[:3000], "table": answer.get("table"), "error": answer.get("error") or "",
                       "figures": shots, "variables": answer.get("variables", []), "new_process": started,
                       "restarted": bool(restarted), "sandbox": kernel.sandbox, "folder": str(folder), "run": kernel.runs})
    out: dict[str, Any] = {"ok": ok}
    for key in ("stdout", "stderr", "result", "error"):
        if answer.get(key):
            out[key] = str(answer[key])[:MAX_TEXT]
    if answer.get("table"):
        t = answer["table"]
        out["table"] = {"columns": t["columns"], "rows": t["rows"][:20], "shape": t.get("shape")}
    if shots:
        out["charts"] = f"{len(shots)} chart(s) drawn; the user can see them"
    out["variables"] = [f"{v['name']}: {v['type']} ({v['about']})" for v in answer.get("variables", [])][:20]
    return out


def _keep_figures(ctx: ToolContext, paths: list[str]) -> list[str]:
    """Charts move from the workbench's folder to the trace's, where replay finds them."""
    from loopwright.events import trace_dir
    shots = trace_dir(ctx.home) / "shots"
    shots.mkdir(parents=True, exist_ok=True)
    kept = []
    for i, path in enumerate(paths[:MAX_FIGURES], 1):
        source = Path(path)
        if not source.is_file():
            continue
        name = f"{ctx.rec.turn_id}-py{int(time.time() * 1000) % 100000}-{i}.png"
        try:
            shutil.move(str(source), shots / name)
        except OSError:
            continue
        kept.append(name)
    return kept


def workbench_tool() -> Tool:
    return Tool(
        "run_python",
        "Run Python in a workbench that keeps its variables between calls in this conversation, like a notebook. Use it "
        "to compute, read and analyse files in the workspace (csv, json, text), and draw charts with matplotlib. The last "
        "line's value is shown (a pandas table as a table). Set restart to start over with nothing defined. The user "
        "approves the code before it runs.",
        {"type": "object", "properties": {"code": {"type": "string", "description": "Python source; several lines are fine"},
                                          "restart": {"type": "boolean", "description": "start a fresh process first"}},
         "required": ["code"], "additionalProperties": False},
        run_python, effect="external", untrusted=True, taints=False, remember_ok=True)


def python_available() -> bool:
    return bool(sys.executable) and os.path.exists(sys.executable) and sys.platform != "emscripten"
