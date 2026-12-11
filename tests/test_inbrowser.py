"""Loopwright in a browser tab: the API answered in memory by the server's own handler (loopwright/inbrowser.py).

These run in CPython. The same code runs in Pyodide on the public page; scripts/check_inbrowser.py drives that in a
real browser (it needs the Pyodide CDN, so it is not part of the test suite)."""

import json
import subprocess
import sys
import zipfile
from pathlib import Path

from loopwright import inbrowser
from loopwright.config import PACKAGE_DIR

ROOT = PACKAGE_DIR.parent


def _call(method, path, body=None):
    out = json.loads(inbrowser.handle(method, path, json.dumps(body) if body is not None else ""))
    return out["status"], out["headers"], out["body"]


def test_every_route_is_answered_in_memory_with_no_socket(tmp_path):
    info = inbrowser.setup(str(tmp_path / "tab"))
    assert info["home"].endswith("tab")
    status, _, body = _call("GET", "/api/health")
    assert status == 200 and json.loads(body)["default_provider"] == "scripted"
    status, headers, body = _call("POST", "/api/chat", {"message": "What's 18% of 2450?", "session": "s", "options": {"fast": True}})
    rows = [json.loads(chunk[6:]) for chunk in body.split("\n\n") if chunk.startswith("data: ")]
    assert status == 200 and headers["Content-Type"].startswith("text/event-stream")
    assert rows[-1]["type"] == "done" and "441" in rows[-1]["reply"] and rows[-2]["kind"] == "trace.write"
    runs = json.loads(_call("GET", "/api/runs")[2])["runs"]
    assert len(runs) == 1 and _call("GET", f"/api/share/{runs[0]['turn_id']}")[0] == 200


def test_what_a_tab_cannot_do_is_switched_off_or_refused_with_a_reason(tmp_path):
    inbrowser.setup(str(tmp_path / "tab"))
    tools = {t["name"]: t["enabled"] for t in json.loads(_call("GET", "/api/tools")[2])["tools"]}
    assert tools["run_command"] is False and tools["browse_web"] is False and tools["calculator"] is True
    status, _, body = _call("POST", "/api/evals/run", {})
    assert status == 400 and "on your computer" in json.loads(body)["error"]
    events = [json.loads(c[6:]) for c in _call("POST", "/api/chat", {"message": "Search the web for agent evaluation",
                                                                      "options": {"fast": True}})[2].split("\n\n") if c.startswith("data: ")]
    assert any(e.get("kind") == "tool.run" and e["data"]["tool"] == "web_search" for e in events)
    assert "(demo)" in events[-1]["reply"]                              # the offline corpus: a tab has no sockets


def test_the_package_loads_without_ssl_or_a_process_to_start(tmp_path):
    """Pyodide ships without ssl and cannot start processes. Nothing on the way to answering a request may need either."""
    script = ("import sys, subprocess\nsys.modules['ssl'] = None\n"
              "def no(*a, **k): raise OSError('no processes here')\nsubprocess.Popen = no\n"
              "from loopwright import inbrowser\nimport json\n"
              f"inbrowser.setup({str(tmp_path / 'tab')!r})\n"
              "out = json.loads(inbrowser.handle('POST', '/api/chat', json.dumps({'message': 'Remember that I live in Austin', 'options': {'fast': True}})))\n"
              "print(out['status'], 'remember' in out['body'])")
    done = subprocess.run([sys.executable, "-c", script], capture_output=True, text=True, timeout=120,
                          env={"PATH": "", "HOME": str(tmp_path), "LOOPWRIGHT_HOME": str(tmp_path / "tab")})
    assert done.stdout.split() == ["200", "True"], done.stderr[-2000:]


def test_the_package_the_page_loads_holds_the_code_and_data_and_no_cockpit(tmp_path):
    sys.path.insert(0, str(ROOT / "scripts"))
    try:
        import build_demo
    finally:
        sys.path.remove(str(ROOT / "scripts"))
    out = tmp_path / "loopwright.zip"
    assert build_demo.pack_python(out) < 1_500_000
    names = set(zipfile.ZipFile(out).namelist())
    assert {"loopwright/inbrowser.py", "loopwright/server.py", "loopwright/learn/concepts.toml",
            "loopwright/fixtures/web_index.json", "results/eval-report.json"} <= names
    assert not any("__pycache__" in n or n.startswith("loopwright/web/") for n in names)
    page = (PACKAGE_DIR / "web" / "js" / "pyodide.js").read_text(encoding="utf-8")
    assert 'VERSION = "0.27.7"' in page and "py/loopwright.zip" in page and "IDBFS" in page
    assert Path(PACKAGE_DIR / "inbrowser.py").read_text(encoding="utf-8").count("def handle(") == 1
