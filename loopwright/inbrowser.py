"""LOOPWRIGHT IN A BROWSER TAB: the real code, no server, nothing to install.

The public demo page can load Python itself (Pyodide: CPython compiled to
WebAssembly) and run this package inside the tab. Because Loopwright uses only
the standard library, nothing has to be ported: the same harness, memory,
tool gate, guardrails and evals code that runs on your computer runs here.

There is no network socket in a browser tab, so there is no HTTP server either.
The cockpit still speaks its usual API, and this file answers it in memory:
each request is handed to the cockpit server's own request handler with a
byte buffer standing in for the socket. So every route behaves exactly as it
does on your computer, including the stream of steps a turn sends.

What is different in a tab, and why:

  the model       the built-in scripted model only (no key, no subscription and
                  no local model server can be reached from a web page)
  web search      the offline demo corpus; fetching uses the bundled demo pages
  the shell, the browser agent, MCP servers, chat apps, evaluating the whole
  suite           switched off or refused: they need processes, sockets or minutes
  approvals       the browser's own confirm() dialog, because the turn runs on
                  the page's only thread and cannot wait for a click elsewhere
  your memory     kept in this browser (IndexedDB), never sent anywhere

The page that loads it is loopwright/web/js/pyodide.js.
"""

from __future__ import annotations

import io
import json
import os
import sys
from pathlib import Path
from typing import Any

IN_A_TAB = sys.platform == "emscripten"
REFUSED = {        # POST routes that need what a tab does not have
    "/api/evals/run": "Running the whole eval suite takes minutes and is not offered in the browser. The report on this page "
                      "is the one CI produced; run `loopwright eval` on your computer to make your own.",
    "/api/compare": "Comparing models needs real models, which a web page cannot reach.",
    "/api/skills/fetch": "Fetching a skill from the web is not available in the browser.",
    "/api/skills/hub/fetch": "Fetching from a hub is not available in the browser.",
    "/api/mcp": "MCP servers run as processes or over the network; neither is available in the browser.",
    "/api/memory/import": "Importing reads files on your computer; run `loopwright memory import` there.",
}
_handler: Any = None
_app: Any = None


class _Server:
    """The two attributes the request handler reads from its server."""
    server_name, server_port = "localhost", 80


def setup(home: str) -> dict[str, Any]:
    """Prepare the tab: a home folder, the scripted model, offline search, no shell or browser agent."""
    global _handler, _app
    os.environ["LOOPWRIGHT_HOME"] = home
    os.environ.setdefault("LOOPWRIGHT_PROVIDER", "scripted")
    os.environ.setdefault("LOOPWRIGHT_SEARCH", "demo")
    os.environ.setdefault("LOOPWRIGHT_STREAM_PACE_MS", "0")       # the steps arrive together anyway: no pause per word
    os.environ.setdefault("LOOPWRIGHT_LOCAL_URL", "http://127.0.0.1:9")
    Path(home).mkdir(parents=True, exist_ok=True)
    settings = Path(home) / "settings.json"
    if not settings.is_file():
        settings.write_text(json.dumps({"disabled_tools": ["run_command", "browse_web", "run_python"]}), encoding="utf-8")
    from loopwright.server import App, make_handler
    _app = App(Path(home))
    if IN_A_TAB:
        App.wait_for_approval = _confirm
    _handler = make_handler(_app)
    return {"home": home, "python": sys.version.split()[0]}


def _confirm(self: Any, request: dict[str, Any]) -> bool:
    import js  # type: ignore[import-not-found]    # Pyodide's bridge to the page
    text = (f"The agent wants to do something with effects outside this conversation:\n\n{request['tool']}("
            f"{json.dumps(request['args'], ensure_ascii=False)[:600]})\n\n{request['why']}.\n\nApprove it?")
    return bool(js.window.confirm(text))


def handle(method: str, path: str, body: str = "") -> str:
    """One API request, answered in memory. Returns JSON: {"status", "headers", "body"} with the body as text."""
    if _handler is None:
        raise RuntimeError("call setup() first")
    if method == "POST" and path.split("?")[0] in REFUSED:
        out = {"status": 400, "headers": {"Content-Type": "application/json"},
               "body": json.dumps({"error": REFUSED[path.split("?")[0]]})}
        return json.dumps(out)
    data = body.encode("utf-8")
    head = (f"{method} {path} HTTP/1.1\r\nHost: localhost\r\nContent-Type: application/json\r\n"
            f"Content-Length: {len(data)}\r\n\r\n").encode()
    handler = _handler.__new__(_handler)            # a handler without a socket: buffers in, a buffer out
    handler.rfile, handler.wfile = io.BytesIO(head + data), io.BytesIO()
    handler.client_address, handler.server, handler.request = ("127.0.0.1", 0), _Server(), None
    handler.log_message = lambda *args: None
    handler.handle_one_request()
    raw = handler.wfile.getvalue()
    top, _, payload = raw.partition(b"\r\n\r\n")
    lines = top.decode("latin-1").split("\r\n")
    status = int(lines[0].split()[1]) if lines and len(lines[0].split()) > 1 else 500
    headers = dict(line.split(": ", 1) for line in lines[1:] if ": " in line)
    return json.dumps({"status": status, "headers": headers, "body": payload.decode("utf-8", "replace")})
