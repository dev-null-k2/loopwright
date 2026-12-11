"""The README's numbers and pictures come from the results and the code, and this keeps them that way.

Rule 7 in AGENTS.md: no number in the README that results/eval-report.json or the test suite does not back. When one
of these fails, run `python scripts/build_readme.py --tests` (after `loopwright eval --gate --out results`), and fix
the sentence it names.
"""

import json
import re
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
README = (ROOT / "README.md").read_text(encoding="utf-8")


@pytest.fixture(scope="module")
def build():
    sys.path.insert(0, str(ROOT / "scripts"))
    try:
        import build_readme
        yield build_readme
    finally:
        sys.path.remove(str(ROOT / "scripts"))


def _badge(name: str) -> dict:
    return json.loads((ROOT / "docs" / "badges" / f"{name}.json").read_text(encoding="utf-8"))


def test_the_badges_and_the_heat_map_are_drawn_from_the_current_report(build):
    rep = build.report()
    tests = int(_badge("tests")["message"].split()[0])
    for name, badge in build.badges(rep, tests).items():
        assert _badge(name) == {"schemaVersion": 1, **badge}, f"docs/badges/{name}.json is stale: run scripts/build_readme.py"
    for theme in build.THEME:
        drawn = (ROOT / "docs" / "media" / f"ablations-{theme}.svg").read_text(encoding="utf-8")
        assert drawn == build.ablations_svg(rep, theme), f"ablations-{theme}.svg is stale: run scripts/build_readme.py"
    assert _badge("evals")["message"] == f"{rep['cases_passed']}/{rep['cases_total']} passing"


def test_the_tests_badge_counts_this_suite(request):
    """Checked only on a whole run: a run of a few files collects fewer."""
    config = request.config
    if config.option.keyword or config.option.markexpr or any(a not in ("tests", "tests/") for a in config.args):
        pytest.skip("not a run of the whole suite")
    assert request.session.testscollected == int(_badge("tests")["message"].split()[0]), \
        "the test count changed: run `python scripts/build_readme.py --tests` and update the README"


def test_every_number_in_the_readme_matches_the_code(build):
    from loopwright.learn import load_concepts, load_lessons
    from loopwright.tools.builtin import default_registry

    rep = build.report()
    cards = load_concepts()
    tests = _badge("tests")["message"].split()[0]
    claims = {
        f"{rep['cases_total']} eval cases": "the eval case count",
        f"**{rep['cases_total']} cases** across six suites": "the eval case count",
        f"a {len(cards)}-card handbook": "the handbook's size",
        f"{len(cards)} terms": "the handbook's size",
        f"{sum(1 for c in cards if c.get('runs', True))} of them run in this repository": "cards built here",
        f"[{len(load_lessons())} lessons](docs/lessons.md)": "the lesson count",
        f"{len(default_registry().names())} tools are built in": "the built-in tools",
        f"{tests} passing": "the test count",
        f"{tests} automated tests": "the test count",
    }
    for text, what in claims.items():
        assert text in README, f"the README should say {text!r} ({what})"
    for stale in re.findall(r"\b(\d+) (?:eval cases|automated tests)\b", README):
        assert stale in (str(rep["cases_total"]), tests), f"a stale number in the README: {stale}"


def test_every_picture_and_link_in_the_readme_exists():
    missing = [t for t in re.findall(r'(?:\]\(|src="|srcset=")([^)"#\s]+)', README)
               if not t.startswith(("http://", "https://", "mailto:")) and not (ROOT / t).exists()]
    assert not missing
    assert README.count("<details>") == README.count("</details>")
    for name in ("board-light.svg", "board-dark.svg", "clip-workbench.gif", "clip-edit.gif", "clip-injection.gif"):
        assert f"docs/media/{name}" in README


def test_the_animated_board_shows_every_box_of_the_drawing():
    """The board is copied from the cockpit by scripts/record_media.py; a box added to the cockpit means a re-record."""
    from loopwright.events import STAGES
    board_js = (ROOT / "loopwright" / "web" / "js" / "board.js").read_text(encoding="utf-8")
    simple = board_js[board_js.index("SIMPLE_NODES"):]
    boxes = set(re.findall(r'id: "(\w+)"', simple[:simple.index("];")]))
    for theme in ("light", "dark"):
        svg = (ROOT / "docs" / "media" / f"board-{theme}.svg").read_text(encoding="utf-8")
        drawn = set(re.findall(r'data-id="(\w+)"', svg))
        assert boxes and drawn == boxes, f"board-{theme}.svg is out of date with board.js: run scripts/record_media.py board"
        assert "@keyframes" in svg and "<script" not in svg
    assert STAGES
