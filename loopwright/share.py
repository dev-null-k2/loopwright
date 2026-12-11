"""SHARING A RUN: one turn as one HTML file, playable anywhere, with a GIF button.

    loopwright share last                       -> loopwright-<turn>.html in this folder
    loopwright share <turn_id> --out run.html
    loopwright share last --gif run.gif         -> also an animated GIF (needs Chrome, Chromium, Edge or Brave)

The page (loopwright/web/share.html) is the trace plus a small player: the
architecture drawn on a canvas, the step that is running lit up, a caption
saying what it did, and the reply. It loads nothing from the network, so it
opens from an email attachment or a Slack upload as well as from a web host.
The GIF is drawn by the page itself, in the browser that opens it; `--gif`
just opens the page in a headless browser and asks it for the bytes.

What goes in the file: the whole trace, which means the message, the reply
and everything the agent read on the way (memory it used, tool results).
Two things are taken out, because they are large and say nothing a viewer
needs: the copies of the full prompt kept on model calls for the inspector,
and the path of your home folder, which becomes ~/.loopwright.
"""

from __future__ import annotations

import base64
import json
import re
from pathlib import Path
from typing import Any

from loopwright import __version__
from loopwright.config import PACKAGE_DIR
from loopwright.events import STAGES, list_traces, read_trace, trace_dir

TEMPLATE = PACKAGE_DIR / "web" / "share.html"
MARKER = "__LOOPWRIGHT_RUN__"
MAX_TEXT = 4000            # longer strings in a step's data are cut to this


def _clip(value: Any) -> Any:
    if isinstance(value, str):
        return value if len(value) <= MAX_TEXT else value[:MAX_TEXT] + f" [cut: {len(value) - MAX_TEXT} more characters]"
    if isinstance(value, dict):
        return {k: _clip(v) for k, v in value.items()}
    if isinstance(value, list):
        return [_clip(v) for v in value]
    return value


def slim(trace: dict[str, Any], home: Path | None = None) -> dict[str, Any]:
    """The trace as the page needs it: no prompt copies, long texts cut, no path to your home folder."""
    events = []
    for event in trace.get("events", []):
        data = {k: v for k, v in (event.get("data") or {}).items() if k != "prompt"}
        events.append({**event, "data": _clip(data)})
    end = {k: v for k, v in trace.get("end", {}).items() if k != "conversation"}      # the prompt, again: it stays home
    run = {"turn": dict(trace.get("turn", {})), "events": events, "end": _clip(end),
           "stages": {k: [label, pillar] for k, (label, pillar, _) in STAGES.items()}, "made": __version__}
    if trace.get("source"):
        run["source"] = trace["source"]
    text = json.dumps(run, ensure_ascii=False)
    if home:
        text = text.replace(json.dumps(str(Path(home)))[1:-1], "~/.loopwright")
    return json.loads(text)


def render(trace: dict[str, Any], home: Path | None = None) -> str:
    """The share page with this run inside it. Every `<` in the data is written as \\u003c, so no text in the run can
    close the script tag that holds it, or open a comment."""
    page = TEMPLATE.read_text(encoding="utf-8")
    if page.count(MARKER) != 1:
        raise RuntimeError("share.html must hold the run marker exactly once")
    data = json.dumps(slim(trace, home), ensure_ascii=False, separators=(",", ":"))
    data = data.replace("<", "\\u003c")
    return page.replace(MARKER, data)


def find(home: Path, turn_id: str) -> Path:
    """'last', or a turn id (a unique prefix will do)."""
    if turn_id in ("", "last"):
        rows = list_traces(home, limit=1)
        if not rows:
            raise FileNotFoundError("no turns have been recorded yet: run one first")
        turn_id = rows[0]["turn_id"]
    clean = re.sub(r"[^\w\-]", "", turn_id)
    exact = trace_dir(home) / f"{clean}.jsonl"
    if exact.is_file():
        return exact
    matches = sorted(trace_dir(home).glob(f"{clean}*.jsonl"))
    if len(matches) == 1:
        return matches[0]
    raise FileNotFoundError(f"no single recorded turn matches {turn_id!r}" + (f" ({len(matches)} do)" if matches else ""))


def write(home: Path, turn_id: str, out: Path | None = None) -> Path:
    path = find(home, turn_id)
    trace = read_trace(path)
    target = Path(out) if out else Path.cwd() / f"loopwright-{path.stem}.html"
    target.write_text(render(trace, home), encoding="utf-8")
    return target


def gif(page: Path, out: Path, width: int = 720) -> int:
    """Open the page in a headless browser and save the GIF it draws. Returns the size in bytes."""
    from loopwright.tools.browser import Browser
    browser = Browser()
    try:
        browser.call("Page.navigate", {"url": "about:blank"})
        browser.pump(2, until_loaded=True)
        html = Path(page).read_text(encoding="utf-8")
        browser.evaluate(f"document.open(); document.write({json.dumps(html)}); document.close(); true")
        browser.pump(0.5)
        result = browser.call("Runtime.evaluate", {"expression": f"window.loopwrightShare.gifBase64({int(width)})",
                                                   "returnByValue": True, "awaitPromise": True}, timeout=180)
        encoded = result.get("result", {}).get("value")
    finally:
        browser.close()
    data = base64.b64decode(encoded or "")
    if not data.startswith(b"GIF89a"):
        raise RuntimeError("the page did not return a GIF")
    Path(out).write_bytes(data)
    return len(data)
