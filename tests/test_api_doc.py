"""docs/api.md is a promise: every Python block in it runs, on the scripted model, in a home of its own."""

import re
from pathlib import Path

import pytest

DOC = Path(__file__).resolve().parent.parent / "docs" / "api.md"
BLOCKS = re.findall(r"```python\n(.*?)```", DOC.read_text(encoding="utf-8"), re.S)


def test_the_page_has_examples():
    assert len(BLOCKS) >= 5


@pytest.mark.parametrize("index", range(len(BLOCKS)))
def test_each_example_runs(index, tmp_path, monkeypatch, capsys):
    monkeypatch.setenv("LOOPWRIGHT_HOME", str(tmp_path / "home"))
    monkeypatch.chdir(tmp_path)
    exec(compile(BLOCKS[index], f"docs/api.md block {index + 1}", "exec"), {"__name__": "__doc_example__"})
    out = capsys.readouterr().out
    if index == 0:
        assert "441" in out
    if "lookup_order" in BLOCKS[index]:
        assert out.strip().endswith("True")
    if "AGENTS.md" in BLOCKS[index]:
        assert "return 2" in out and out.rstrip().endswith("return 1")
    if "approver" in BLOCKS[index]:
        assert "asked: run_python" in out and "45" in out
