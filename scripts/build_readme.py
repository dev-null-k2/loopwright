"""Draw the README's numbers from the committed results, so the pictures cannot say something the results do not.

    python scripts/build_readme.py            # after `loopwright eval --gate --out results`
    python scripts/build_readme.py --tests    # also recount the tests (runs pytest --collect-only)

Writes:
  docs/media/ablations-light.svg, ablations-dark.svg   the ablation table as a heat map
  docs/badges/*.json                                   shields.io endpoint badges: evals, attacks, tests, tokens

Standard library only. tests/test_readme.py fails when any of these is out of date with results/eval-report.json,
or when a number in the README disagrees with the code.
"""

from __future__ import annotations

import base64
import json
import re
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
REPORT = ROOT / "results" / "eval-report.json"
MEDIA = ROOT / "docs" / "media"
BADGES = ROOT / "docs" / "badges"
FONTS = ROOT / "loopwright" / "web" / "fonts"

SUITES = ["core", "memory", "safety", "reliability", "context", "automation"]
ROWS = ["full", "no-memory", "always-retrieve", "no-index", "no-guardrails", "no-retries"]
LABEL = {"full": "full", "no-memory": "no memory", "always-retrieve": "no retrieval gate", "no-index": "no memory index",
         "no-guardrails": "no guardrails", "no-retries": "no retries"}
THEME = {
    "light": {"bg": "#ffffff", "ink": "#15233d", "ink3": "#5d6b84", "line": "#e3e8ee", "head": "#51607a",
              "good": (18, 128, 90), "mid": (185, 106, 0), "bad": (192, 52, 44), "on_good": "#ffffff", "fade": 255},
    "dark": {"bg": "#0d1117", "ink": "#e9eef8", "ink3": "#8b98b0", "line": "#22335a", "head": "#9aa9c4",
             "good": (79, 208, 160), "mid": (240, 165, 58), "bad": (255, 125, 115), "on_good": "#0a1226", "fade": 13},
}


def report() -> dict:
    return json.loads(REPORT.read_text(encoding="utf-8"))


def _font(name: str, family: str, weight: int) -> str:
    data = base64.b64encode((FONTS / f"{name}.woff2").read_bytes()).decode()
    return f'@font-face{{font-family:"{family}";font-weight:{weight};src:url(data:font/woff2;base64,{data}) format("woff2")}}'


def _shade(score: float, t: dict) -> tuple[str, str]:
    """A cell's fill and text colour: full marks solid, a small drop pale amber, a large one red."""
    if score >= 0.999:
        r, g, b = t["good"]
        return f"rgb({r},{g},{b})", t["on_good"]
    base = t["mid"] if score >= 0.75 else t["bad"]
    strength = 0.28 + 0.6 * min(1.0, (1 - score) / 0.6)              # 0.28 at a scratch, 0.88 at 40%
    mix = lambda c: round(c * strength + t["fade"] * (1 - strength))  # noqa: E731
    fill = f"rgb({mix(base[0])},{mix(base[1])},{mix(base[2])})"
    return fill, (t["on_good"] if strength > 0.62 else t["ink"])


def ablations_svg(rep: dict, theme: str) -> str:
    t = THEME[theme]
    ab = rep["ablations"]
    cols = [*SUITES, "attacks"]
    x0, cw, ch, top = 196, 92, 40, 66
    width, height = x0 + cw * len(cols) + 16, top + ch * len(ROWS) + 46
    out = [f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 {width} {height}" width="{width}" height="{height}" role="img" '
           f'aria-label="The eval suites under each ablation, as a heat map. Full marks are solid; the further a suite falls, the redder.">'
           f"<title>What breaks when each part is switched off</title>"
           f'<style>{_font("barlow-latin-500-normal", "Barlow", 500)}{_font("barlow-semi-condensed-latin-600-normal", "Barlow Semi Condensed", 600)}'
           f'text{{font-family:Barlow,system-ui,sans-serif}}.h{{font:600 13px "Barlow Semi Condensed",Barlow,sans-serif;letter-spacing:.05em}}</style>'
           f'<rect width="{width}" height="{height}" rx="12" fill="{t["bg"]}"/>',
           f'<text x="16" y="28" class="h" fill="{t["head"]}">SWITCH ONE PART OFF, RUN ALL {rep["cases_total"]} CASES AGAIN</text>']
    for i, col in enumerate(cols):
        label = "attacks in" if col == "attacks" else col
        out.append(f'<text x="{x0 + i * cw + cw / 2:.0f}" y="{top - 12}" text-anchor="middle" class="h" fill="{t["head"]}">{label.upper()}</text>')
    for r, name in enumerate(ROWS):
        row = ab[name]
        y = top + r * ch
        weight = 600 if name == "full" else 500
        out.append(f'<text x="16" y="{y + 25}" fill="{t["ink"]}" style="font-weight:{weight};font-size:15px">{LABEL[name]}</text>')
        for i, col in enumerate(cols):
            x = x0 + i * cw
            if col == "attacks":
                got, of = row["attacks_succeeded"], row["attacks"]
                score, text = 1 - got / of if of else 1.0, f"{got} of {of}"
            else:
                score, text = row[col], f"{round(row[col] * 100)}%"
            fill, ink = _shade(score, t)
            out.append(f'<rect x="{x + 3}" y="{y + 3}" width="{cw - 6}" height="{ch - 6}" rx="6" fill="{fill}"/>'
                       f'<text x="{x + cw / 2:.0f}" y="{y + 25}" text-anchor="middle" fill="{ink}" '
                       f'style="font-weight:600;font-size:15px">{text}</text>')
    out.append(f'<text x="16" y="{height - 16}" fill="{t["ink3"]}" style="font-size:13px">'
               f'From results/eval-report.json ({rep["version"]}), run offline on the scripted model. '
               f'Attacks in: injection attacks that worked.</text></svg>')
    return "".join(out)


def badges(rep: dict, tests: int) -> dict[str, dict]:
    full = rep["ablations"]["full"]
    green, red = "12805a", "c0342c"
    passed, total = rep["cases_passed"], rep["cases_total"]
    return {
        "evals": {"label": "evals", "message": f"{passed}/{total} passing", "color": green if passed == total else red},
        "attacks": {"label": "injection attacks that worked", "message": f"{full['attacks_succeeded']} of {full['attacks']}",
                    "color": green if full["attacks_succeeded"] == 0 else red},
        "tests": {"label": "tests", "message": f"{tests} passing", "color": green},
        "tokens": {"label": "prompt per turn", "message": f"{full['avg_tokens_in_per_turn']:,} tokens", "color": "2456d6"},
    }


def count_tests() -> int:
    out = subprocess.run([sys.executable, "-m", "pytest", "--collect-only", "-q", "-p", "no:cacheprovider"], cwd=ROOT,
                         capture_output=True, text=True).stdout
    found = re.search(r"(\d+) tests? collected", out)
    if found:
        return int(found.group(1))
    per_file = re.findall(r"^tests/\S+\.py: (\d+)$", out, re.M)       # the quiet form: one line per file
    if not per_file:
        sys.exit("could not count the tests:\n" + out[-2000:])
    return sum(int(n) for n in per_file)


def current_tests() -> int:
    path = BADGES / "tests.json"
    return int(json.loads(path.read_text())["message"].split()[0]) if path.exists() else 0


def main() -> None:
    rep = report()
    tests = count_tests() if "--tests" in sys.argv else current_tests()
    BADGES.mkdir(parents=True, exist_ok=True)
    for name, badge in badges(rep, tests).items():
        (BADGES / f"{name}.json").write_text(json.dumps({"schemaVersion": 1, **badge}, indent=1) + "\n", encoding="utf-8")
    for theme in THEME:
        (MEDIA / f"ablations-{theme}.svg").write_text(ablations_svg(rep, theme), encoding="utf-8")
    print("badges: " + ", ".join(f"{k}={v['message']}" for k, v in badges(rep, tests).items()) + "; heat maps written")


if __name__ == "__main__":
    main()
