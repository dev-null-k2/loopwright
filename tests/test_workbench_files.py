"""For developers: the Python workbench, the file tools with diffs and undo, project folders, attachments."""

import base64
import importlib.util
import json

import pytest

from loopwright import cli, fork, workspace
from loopwright.config import Options
from loopwright.tools import files, workbench

APPROVE = Options(provider="scripted", fast=True, approvals="approve", search="demo")
CODE_TOOLS = ["list_files", "search_files", "write_file", "edit_file"]


@pytest.fixture
def coder(agent):
    """An agent with the code tools switched on, as a project folder or the Tools page would."""
    from loopwright.tools.plugins import set_tool_enabled
    for name in CODE_TOOLS:
        set_tool_enabled(agent.home, name, True)
    agent.load_extensions()
    return agent


def test_the_code_tools_are_shown_with_a_project_or_when_switched_on(agent, tmp_path, monkeypatch):
    from loopwright.tools.plugins import set_tool_enabled, switched_off
    assert set(CODE_TOOLS) <= set(agent.disabled_tools)                  # a chat about your week does not pay for them
    reply = agent.run_turn('Create a file x.txt with hi', options=APPROVE).reply
    assert "--project" in reply and not (workspace.root(agent.home) / "x.txt").exists()
    set_tool_enabled(agent.home, "write_file", True)
    assert "write_file" not in switched_off(agent.home) and "edit_file" in switched_off(agent.home)
    project = tmp_path / "app"
    project.mkdir()
    monkeypatch.setenv("LOOPWRIGHT_PROJECT", str(project))
    assert not set(CODE_TOOLS) & set(switched_off(agent.home))
    set_tool_enabled(agent.home, "edit_file", False)                    # and a project tool can still be switched off
    assert "edit_file" in switched_off(agent.home)
HAS_PANDAS = importlib.util.find_spec("pandas") is not None
HAS_MPL = importlib.util.find_spec("matplotlib") is not None


def py(agent, code, session="default", options=APPROVE):
    result = agent.run_turn(f"run python: {code}", session=session, options=options)
    return result, next((e for e in result.events if e.kind == "python.run"), None)


# ------------------------------------------------------------------ the workbench
def test_a_conversations_workbench_keeps_its_variables_and_shows_the_last_value(agent):
    py(agent, "x = 21\nnames = ['a', 'b']")
    result, run = py(agent, "print(x * 2)\nlen(names)")
    assert run.data["stdout"].strip() == "42" and run.data["result"] == "2" and run.data["run"] == 2
    assert {"x", "names"} <= {v["name"] for v in run.data["variables"]}
    _, other = py(agent, "x", session="other")                       # another conversation has its own process
    assert "NameError" in other.data["error"] and other.data["new_process"]
    _, fresh = py(agent, "y = 1")
    agent.registry.get("run_python").fn({"code": "z = 2", "restart": True}, _ctx(agent, fresh))
    with pytest.raises(AssertionError):
        assert "x" in {v["name"] for v in workbench._kernels[(str(workspace.root(agent.home)), "default")].run("pass", 5)["variables"]}


def _ctx(agent, event):
    from loopwright.events import Recorder
    from loopwright.tools.registry import ToolContext
    return ToolContext(agent.store, agent.home, Recorder("t-restart"), APPROVE, session="default")


def test_an_error_shows_the_failing_lines_across_runs(agent):
    py(agent, "def f(n):\n    return 10 / n")
    result, run = py(agent, "f(0)")
    assert run.status == "warn" and "ZeroDivisionError" in run.data["error"]
    assert "return 10 / n" in run.data["error"] and "<cell-1>" in run.data["error"] and "line 53" not in run.data["error"]
    assert "raised an error" in result.reply


def test_a_run_past_the_time_limit_restarts_the_workbench(agent, monkeypatch):
    monkeypatch.setattr(workbench, "RUN_S", 1.5)
    py(agent, "kept = 1")
    _, slow = py(agent, "import time\ntime.sleep(10)")
    assert slow.data["restarted"] and "restarted" in slow.data["error"]
    _, after = py(agent, "kept")
    assert "NameError" in after.data["error"]                        # the variables went with the old process


def test_what_code_prints_to_the_raw_streams_is_not_mistaken_for_an_answer(agent):
    _, run = py(agent, "import os\nos.write(1, b'raw line\\n')\nprint('printed')\n7")
    assert "raw line" in run.data["stdout"] and "printed" in run.data["stdout"] and run.data["result"] == "7"


@pytest.mark.skipif(not HAS_PANDAS, reason="pandas is not installed")
def test_a_table_comes_back_as_a_table(agent):
    _, run = py(agent, "import pandas as pd\npd.DataFrame({'region': ['n', 's'], 'amount': [10, 30]})")
    assert run.data["table"]["columns"] == ["region", "amount"] and run.data["table"]["rows"][1] == ["s", "30"]


@pytest.mark.skipif(not HAS_MPL, reason="matplotlib is not installed")
def test_a_chart_is_saved_as_an_image_on_the_step_and_served(agent, server):
    (workspace.root(agent.home) / "sales.csv").write_text("region,amount\nnorth,10\nsouth,30\nnorth,5\n")
    result = agent.run_turn("Analyse sales.csv by region", options=APPROVE)
    run = next(e for e in result.events if e.kind == "python.run")
    assert len(run.data["figures"]) == 1 and "region south: amount 30" in run.data["stdout"]
    shot = agent.home / "traces" / "shots" / run.data["figures"][0]
    assert shot.read_bytes()[:8] == b"\x89PNG\r\n\x1a\n"
    app, call, chat = server
    events, done = chat("run python: import matplotlib.pyplot as plt\nplt.plot([1, 2, 3])", options={"approvals": "approve", "fast": True})
    name = next(e for e in events if e["kind"] == "python.run")["data"]["figures"][0]
    status, body, headers = call(f"/api/shots/{name}", raw=True)
    assert status == 200 and headers["Content-Type"] == "image/png" and body[:4] == b"\x89PNG"


def test_output_is_fenced_but_running_code_does_not_lock_the_turn(coder):
    result = coder.run_turn("Create a file a.txt with one and then run python: print(open('a.txt').read().strip())", options=APPROVE)
    fenced = [e for e in result.events if e.kind == "guard.tool_result" and e.data["tool"] == "run_python"]
    assert fenced and fenced[0].data["tainted"] is False and not any(e.kind == "toolgate.refuse" for e in result.events)


def test_after_a_web_page_the_turn_cannot_run_code_or_write(agent):
    result = agent.run_turn("Look up Aurora X2 headphones review and then run python: print(1)", options=APPROVE)
    refused = next(e for e in result.events if e.kind == "toolgate.refuse")
    assert refused.data["tool"] == "run_python" and "untrusted" in refused.data["reason"]


def test_code_waits_for_a_person(agent):
    result, run = py(agent, "open('ran.txt', 'w').write('x')", options=Options(provider="scripted", fast=True, approvals="ask"))
    assert run is None and not (workspace.root(agent.home) / "ran.txt").exists()


# ------------------------------------------------------------------ files
def test_write_edit_and_their_diffs(coder):
    coder.run_turn('Create a file hello.py with print("hi")', options=APPROVE)
    edited = coder.run_turn('In hello.py, replace "hi" with "hello"', options=APPROVE)
    write = next(e for e in edited.events if e.kind == "file.write")
    assert write.data["diff"].endswith('-print("hi")\n+print("hello")') and (write.data["added"], write.data["removed"]) == (1, 1)
    assert (workspace.root(coder.home) / "hello.py").read_text() == 'print("hello")\n'


def test_an_edit_must_match_exactly_once_and_says_what_was_close(agent):
    from loopwright.events import Recorder
    from loopwright.tools.registry import ToolContext, ToolError
    ctx = ToolContext(agent.store, agent.home, Recorder("t1"), APPROVE)
    (workspace.root(agent.home) / "m.py").write_text("a = 1\na = 1\nreturn_value = compute(x)\n")
    with pytest.raises(ToolError, match="occurs 2 times"):
        files.edit_file({"path": "m.py", "old_text": "a = 1", "new_text": "a = 2"}, ctx)
    assert files.edit_file({"path": "m.py", "old_text": "a = 1", "new_text": "a = 2", "replace_all": True}, ctx)["replaced"] == 2
    with pytest.raises(ToolError, match="closest line is: 'return_value = compute"):
        files.edit_file({"path": "m.py", "old_text": "return_value = compute(y)", "new_text": "z"}, ctx)
    for bad in ("../outside.txt", "/etc/passwd"):
        with pytest.raises(ToolError, match="outside the workspace"):
            files.write_file({"path": bad, "content": "x"}, ctx)
    (workspace.root(agent.home) / "blob.bin").write_bytes(b"\x00\x01\x02")
    with pytest.raises(ToolError, match="binary"):
        files.read_file({"path": "blob.bin"}, ctx)


def test_reading_a_range_listing_and_searching(agent):
    from loopwright.events import Recorder
    from loopwright.tools.registry import ToolContext
    ctx = ToolContext(agent.store, agent.home, Recorder("t1"), APPROVE)
    root = workspace.root(agent.home)
    (root / "src").mkdir()
    (root / "src" / "big.py").write_text("".join(f"line_{i} = {i}\n" for i in range(1, 1001)))
    (root / "node_modules" / "x").mkdir(parents=True)
    (root / "node_modules" / "x" / "skip.py").write_text("line_5 = 5\n")
    part = files.read_file({"path": "src/big.py", "start_line": 500, "max_lines": 3}, ctx)
    assert part.startswith("[lines 500-502 of 1000") and part.endswith("line_502 = 502")
    listed = files.list_files({"pattern": "*.py"}, ctx)
    assert listed["files"] == ["src/big.py  (14,786 bytes)"]                  # node_modules is skipped
    found = files.search_files({"pattern": r"^line_5 = "}, ctx)
    assert found["matches"] == ["src/big.py:5: line_5 = 5"]


def test_undo_puts_back_what_a_turn_changed_and_removes_what_it_created(coder, server, monkeypatch, capsys):
    root = workspace.root(coder.home)
    (root / "keep.txt").write_text("original\n")
    turn = coder.run_turn("Create a file keep.txt with changed and then create a file new.txt with fresh", options=APPROVE)
    assert (root / "keep.txt").read_text() == "changed\n" and (root / "new.txt").exists()
    assert set(files.changed(coder.home, turn.turn_id)) == {"keep.txt", "new.txt"}
    monkeypatch.setenv("LOOPWRIGHT_HOME", str(coder.home))
    assert cli.main(["undo"]) == 0 and "Undid the file changes" in capsys.readouterr().out
    assert (root / "keep.txt").read_text() == "original\n" and not (root / "new.txt").exists()
    assert cli.main(["undo"]) == 1                                   # nothing left to undo
    app, call, chat = server
    assert call("/api/tools/toggle", {"name": "write_file", "enabled": True})[0] == 200    # as the Tools page does
    row = next(t for t in json.loads(call("/api/tools")[1])["tools"] if t["name"] == "write_file")
    assert row["enabled"] and row["project_tool"]
    _, done = chat('Create a file served.txt with hi', options={"approvals": "approve", "fast": True})
    status, text = call(f"/api/undo/{done['turn_id']}", {})
    assert status == 200 and json.loads(text)["files"] == [{"path": "served.txt", "action": "removed (the turn created it)"}]
    undone = json.loads(call("/api/runs")[1])["runs"][0]
    assert undone["message"].startswith("Undo the file changes")


# ------------------------------------------------------------------ a project folder
def test_a_project_folder_its_instructions_and_trust(agent, tmp_path, monkeypatch):
    project = tmp_path / "app"
    (project / "src").mkdir(parents=True)
    (project / "AGENTS.md").write_text("Run the tests with: make check\n")
    (project / "src" / "app.py").write_text("def main():\n    return 1\n")
    monkeypatch.setenv("LOOPWRIGHT_PROJECT", str(project))
    result = agent.run_turn("Read the file src/app.py and then run python: print(2 + 2)", options=APPROVE)
    opened = next(e for e in result.events if e.kind == "project.open").data
    assert opened["instructions"] == "AGENTS.md" and opened["trusted"]
    sections = {s["name"]: s["text"] for e in result.events if e.kind == "context.build" for s in e.data["sections"]}
    assert "make check" in sections["project"] and str(project) in sections["project"]
    assert next(e for e in result.events if e.kind == "python.run").data["folder"] == str(project)   # not locked by reading your code
    (agent.home / "settings.json").write_text(json.dumps({"project_trusted": False}))
    locked = agent.run_turn("Read the file src/app.py and then run python: print(2 + 2)", options=APPROVE)
    assert any(e.kind == "toolgate.refuse" and e.data["tool"] == "run_python" for e in locked.events)


def test_a_fork_never_touches_the_project(agent, tmp_path, monkeypatch):
    project = tmp_path / "app"
    project.mkdir()
    (project / "notes.txt").write_text("before\n")
    monkeypatch.setenv("LOOPWRIGHT_PROJECT", str(project))
    agent.load_extensions()                                          # as starting with --project does
    original = agent.run_turn("Create a file notes.txt with during and then list files", options=APPROVE)
    assert (project / "notes.txt").read_text() == "during\n"
    (project / "notes.txt").write_text("after\n")
    fork.run(agent.home, original.turn_id, 1)                        # runs the write again, in a scratch copy
    assert (project / "notes.txt").read_text() == "after\n"


def test_project_on_the_command_line(agent, tmp_path, monkeypatch, capsys):
    project = tmp_path / "app"
    (project / "src").mkdir(parents=True)
    (project / "src" / "app.py").write_text("def main():\n    pass\n")
    monkeypatch.setenv("LOOPWRIGHT_HOME", str(agent.home))
    assert cli.main(["--project", str(project), "ask", "--provider", "scripted", "Search the code for def main"]) == 0
    assert "src/app.py:1" in capsys.readouterr().out
    assert cli.main(["ask", "--project", str(tmp_path / "missing"), "hi"]) == 1


# ------------------------------------------------------------------ attachments
def test_an_attached_file_lands_in_the_workspace_and_is_never_overwritten(server):
    app, call, _ = server
    body = {"name": "../data.csv", "base64": base64.b64encode(b"a,b\n1,2\n").decode()}
    first = json.loads(call("/api/workspace/upload", body)[1])
    second = json.loads(call("/api/workspace/upload", body)[1])
    assert (first["path"], second["path"]) == ("data.csv", "data-2.csv")          # the name's folder part is dropped
    listed = {f["path"] for f in json.loads(call("/api/workspace")[1])["files"]}
    assert {"data.csv", "data-2.csv"} <= listed
    assert call("/api/workspace/upload", {"name": "x.csv", "base64": "not base64!"})[0] == 400


# ------------------------------------------------------------------ yes for this conversation
def test_yes_for_this_conversation_stops_asking_but_never_unlocks_a_tainted_turn(agent):
    asked = []

    def person(request):
        asked.append(request["tool"])
        return "session" if request["can_remember"] else True

    ask = Options(provider="scripted", fast=True, approvals="ask", search="demo")
    first = agent.run_turn("run python: n = 1", options=ask, approver=person, session="s1")
    assert asked == ["run_python"] and next(e for e in first.events if e.kind == "human.decision").data["standing"]
    second = agent.run_turn("run python: n + 1", options=ask, approver=person, session="s1")
    assert asked == ["run_python"] and not any(e.kind == "human.request" for e in second.events)
    decision = next(e for e in second.events if e.kind == "human.decision")
    assert decision.data["standing"] and decision.data["by"] == "you, earlier in this conversation"
    assert next(e for e in second.events if e.kind == "python.run").data["result"] == "2"
    agent.run_turn("run python: 3", options=ask, approver=person, session="s2")     # another conversation asks again
    assert asked == ["run_python", "run_python"]
    locked = agent.run_turn("Look up Aurora X2 headphones review and then run python: print(1)", options=ask,
                            approver=person, session="s1")
    assert any(e.kind == "toolgate.refuse" for e in locked.events) and not any(e.kind == "python.run" for e in locked.events)
    agent.run_turn("Send a message to Priya: hi", options=ask, approver=person, session="s1")
    agent.run_turn("Send a message to Priya: hello", options=ask, approver=person, session="s1")
    assert asked.count("send_message") == 2                         # a message is never approved in advance


def test_the_cockpit_can_answer_yes_for_this_conversation(server):
    app, call, _ = server
    import threading
    got = {}
    waiting = threading.Thread(target=lambda: got.update(answer=app.wait_for_approval({"call_id": "c1", "tool": "run_python"})))
    waiting.start()
    for _ in range(100):
        if "c1" in app._pending:
            break
        threading.Event().wait(0.02)
    assert json.loads(call("/api/approve", {"call_id": "c1", "approved": True, "remember": True})[1])["ok"]
    waiting.join(5)
    assert got["answer"] == "session"


def test_a_long_number_is_a_card_number_only_if_it_passes_the_luhn_check():
    from loopwright.guardrails import contains_secret, redact_secrets
    for text in ("16.916666666666668", "2**50 = 1125899906842624", "order 1234567890123456", "3.14159265358979323"):
        assert redact_secrets(text).text == text and not contains_secret(text), text
    for text in ("card 4111 1111 1111 1111", "5500-0000-0000-0004", "4111111111111111"):
        assert "[redacted card number]" in redact_secrets(text).text and contains_secret(text), text
