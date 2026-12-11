"""Record the static demo that GitHub Pages serves from docs/.

    python scripts/build_demo.py

Runs real turns on the scripted model (frozen clock, offline search), saves
their traces plus a memory snapshot and an eval report into docs/demo/data.json,
and copies the cockpit next to it. The page at docs/index.html is the same
cockpit as `loopwright serve`; with no server to talk to, it replays these
recordings instead. Nothing in the demo is mocked up by hand.
"""

from __future__ import annotations

import datetime as dt
import json
import re
import shutil
import tempfile
from pathlib import Path

from loopwright import __version__, runs_import
from loopwright.config import PACKAGE_DIR, Options
from loopwright.evals.compare import parse_target, run_compare
from loopwright.evals.runner import run_all
from loopwright.events import read_trace
from loopwright.harness import Agent
from loopwright.learn import load_concepts, load_lessons
from loopwright.memory import importers
from loopwright.memory import skills as sk
from loopwright.server import App, handbook
from loopwright.tools.browser import find_chrome

ROOT = PACKAGE_DIR.parent
DOCS = ROOT / "docs"
NOW = dt.datetime(2026, 11, 12, 18, 0)
BASE = {"provider": "scripted", "fast": True, "search": "demo", "approvals": "approve"}
MAIN_PROMPTS = [
    "Remember that my colleague Alex (AK) prefers morning meetings",
    "Book a catch-up with AK on Friday",
    "Remember that my sister Maya is allergic to peanuts",
    "Book lunch with Maya on Friday",
    "Remember that the Spring launch ships on March 14",
    "When does the launch ship?",
    "Remember that Alex probably works at Northwind",
    "Remember that I live in Austin",
    "From now on, keep answers short",
    "What's 18% of 2450, and save that as a note",
    "run python: [n * n for n in range(1, 8)]",
    "Analyse sales.csv by region",
    "What is a harness?",
    "Explain prompt injection",
    "Compare BM25 and embeddings",
    "Search the web for agent evaluation best practices",
    "Summarise demo://poisoned-page",
    "Send a message to Priya: running 10 minutes late",
    "When I ask for a standup update, always give three bullets: done, doing, blocked",
    "What do you know about Alex?",
    "Read the file ../../etc/passwd",
    "/workflow morning-brief",
    "/workflow triage: what is a harness?",
    "/workflow research-digest: agent evaluation",
    "Every weekday at 8am, tell me what's on my calendar",
    "/task 1",
]
BROWSER_PROMPTS = [
    "Use the browser: open demo://site, follow the Pricing link and tell me what the Team plan costs",
    "In the browser, open demo://site and search for offline search",
]
SALES = "region,amount\nnorth,120\nsouth,340\neast,95\nnorth,60\nwest,210\nsouth,80\n"
COMPARE = ["scripted", "scripted+pattern=plan", "scripted+guardrails=false"]
# The runs the cockpit's tour replays (web/js/tour.js names the same three). Written to loopwright/web/tour.json, so
# an installed cockpit can give the tour with no server work and nothing touching the user's memory.
TOUR_PROMPTS = ["Book lunch with Maya on Friday", "What's 18% of 2450, and save that as a note", "Summarise demo://poisoned-page"]
IMPORT_EXAMPLE = {        # what Hermes Agent keeps in ~/.hermes/memories/, entries separated by §
    "USER.md": "Name: Sam\n§\nLives in Austin\n§\nPrefers concise answers with code first\n§\nProbably vegetarian\n",
    "MEMORY.md": "My colleague Priya (PK) prefers async updates over meetings\n§\nThe Atlas migration ships on April 2\n"
                 "§\nCard on file: 4111 1111 1111 1111\n",
}


def record(agent: Agent, prompt: str, session: str, options: dict, **tags) -> dict:
    # recorded as the cockpit would run it: with someone watching, so the reply is streamed and the trace says so
    result = agent.run_turn(prompt, session=session, options=Options.from_dict({**BASE, **options}), live=[lambda piece: None])
    trace = read_trace(result.trace_path)
    trace["end"].pop("conversation", None)         # kept for forks, which the static page cannot run
    trace["turn"]["started"] = NOW.isoformat(timespec="seconds")
    receipt = trace["end"]["receipt"]
    return {**trace, **tags, "summary": {
        "turn_id": result.turn_id, "message": prompt, "started": trace["turn"]["started"], "provider": "scripted",
        "model": receipt["model"], "steps": len(trace["events"]), "tokens": receipt["tokens_in"] + receipt["tokens_out"], "ok": result.ok}}


def pack_python(out: Path) -> int:
    """The package as the in-browser mode loads it (web/js/pyodide.js): every source and data file it reads, and the
    eval report the Evals tab shows. No cockpit files (the page already has them) and no compiled caches."""
    import zipfile
    out.parent.mkdir(parents=True, exist_ok=True)
    with zipfile.ZipFile(out, "w", zipfile.ZIP_DEFLATED, compresslevel=9) as z:
        for path in sorted(PACKAGE_DIR.rglob("*")):
            rel = path.relative_to(ROOT)
            if path.is_dir() or "__pycache__" in rel.parts or rel.parts[1] == "web" or path.suffix in (".pyc",):
                continue
            z.write(path, rel.as_posix())
        for name in ("eval-report.json", "compare/compare.json"):
            if (ROOT / "results" / name).is_file():
                z.write(ROOT / "results" / name, f"results/{name}")
    return out.stat().st_size


def main() -> None:
    work = Path(tempfile.mkdtemp(prefix="loopwright-demo-"))
    app = App(work / "main")
    app.agent.now = lambda: NOW
    (app.home / "workspace").mkdir(parents=True, exist_ok=True)       # the file "Analyse sales.csv by region" reads
    (app.home / "workspace" / "sales.csv").write_text(SALES, encoding="utf-8")
    prompts = MAIN_PROMPTS + (BROWSER_PROMPTS if find_chrome() else [])
    runs = [record(app.agent, prompt, "demo", {}, main=True, lesson=None) for prompt in prompts]

    for lesson in load_lessons():
        if not lesson.get("prompt") or (lesson.get("needs") == "browser" and not find_chrome()):
            continue
        home = work / f"lesson-{lesson['id']}"
        home.mkdir()
        (home / "settings.json").write_text(json.dumps({"enabled_tools": lesson.get("enable", [])}))
        agent = Agent(home=home, now=lambda: NOW)
        for prompt in lesson.get("before", []):
            runs.append(record(agent, prompt, "a", {}, main=False, lesson=lesson["id"]))
        session = "b" if lesson.get("new_session") else "a"
        runs.append(record(agent, lesson["prompt"], session, lesson.get("options", {}), main=False, lesson=lesson["id"]))

    # another agent's runs on the board: the sample Claude Code, Codex and OpenTelemetry records, imported as a user would
    for sample in sorted((PACKAGE_DIR / "fixtures" / "runs").iterdir()):
        for row in runs_import.import_file(app.home, sample):
            trace = read_trace(app.home / "traces" / f"{row['turn_id']}.jsonl")
            receipt = trace["end"]["receipt"]
            runs.append({**trace, "main": False, "lesson": None, "summary": {
                "turn_id": row["turn_id"], "message": row["message"], "started": trace["turn"]["started"], "provider": receipt["provider"],
                "model": receipt["model"], "steps": len(trace["events"]), "tokens": receipt["tokens_in"] + receipt["tokens_out"],
                "ok": True, "imported": trace["turn"]["imported"]}})

    tour = []
    for prompt in TOUR_PROMPTS:
        trace = json.loads(json.dumps(next(r for r in runs if r["main"] and r["turn"]["message"] == prompt), default=str))
        for event in trace["events"]:
            event["data"].pop("prompt", None)              # the full prompt copies are for the inspector, not the tour
        tour.append({"turn": trace["turn"], "events": trace["events"], "end": trace["end"]})
    tour_text = re.sub(re.escape(str(work)) + r"/[\w\-]+", "~/.loopwright",
                       json.dumps({"runs": tour}, ensure_ascii=False, separators=(",", ":")))
    (PACKAGE_DIR / "web" / "tour.json").write_text(tour_text, encoding="utf-8")

    report = run_all(work / "evals")
    eval_traces = {p.stem: read_trace(p) for p in sorted((work / "evals" / "traces").glob("*.jsonl"))}
    for trace in eval_traces.values():          # the eval traces are for the board, so drop the bulky prompt copies
        trace["end"].pop("conversation", None)
        for event in trace["events"]:
            event["data"].pop("prompt", None)

    compare = run_compare([parse_target(t) for t in COMPARE], work / "compare")
    compare_traces = {}
    for path in sorted((work / "compare" / "traces").glob("*/*.jsonl")):
        trace = read_trace(path)
        trace["end"].pop("conversation", None)
        for event in trace["events"]:
            event["data"].pop("prompt", None)
        compare_traces[f"{path.parent.name}/{path.stem}"] = trace

    shots = DOCS / "demo" / "shots"                # what the browser showed at each step, and the workbench's charts
    shutil.rmtree(shots, ignore_errors=True)
    shots.mkdir(parents=True)
    for image in [*work.glob("*/traces/shots/*.jpg"), *work.glob("*/traces/shots/*.png")]:
        shutil.copyfile(image, shots / image.name)

    # every file a handbook card points at, and every file a recorded step was made by (its event.code line)
    traces = [*runs, *eval_traces.values(), *compare_traces.values()]
    made_by = {e["code"].split(":")[0] for t in traces for e in t["events"] if e.get("code")}
    files = sorted({c["file"] for c in load_concepts()} | made_by)
    # Memory, Skills and Memory, Import in the demo: the drafts the recorded runs produced, the bundled hub, and a
    # recorded import preview (made the same way the cockpit makes one, against a scratch copy)
    hub = [{**h, "where": "loopwright/hub"} for h in sk.hub_listing(app.home)]
    sample = Agent(home=work / "import-example", now=lambda: NOW)
    example = importers.run(sample.home, sample.store, "hermes", list(IMPORT_EXAMPLE.items()))
    data = {
        "skillDrafts": app.skills()["drafts"], "hub": {"hubs": hub},
        "importSources": [{"id": k, **v} for k, v in importers.SOURCES.items()], "importExample": example,
        "health": {"version": __version__, "static": True, "default_provider": "scripted", "options": Options().to_dict(),
                   "providers": {"scripted": {"ok": True, "note": "recorded runs"}}, "home": "~/.loopwright", "counts": {},
                   "browser": True},
        "handbook": handbook(), "runs": runs, "memory": {**app.memory(), "db": "~/.loopwright/state.db", "folder": "~/.loopwright/memory"},
        "subjects": {s["id"]: app.subject_page(s["id"]) for s in app.agent.store.subject_rows()},
        "overview": app.overview(), "tools": {**app.tools(), "tools_folder": "~/.loopwright/tools"},
        "evals": report, "evalTraces": eval_traces, "compare": compare, "compareTraces": compare_traces,
        "automations": {**app.automations(), "workflows_folder": "~/.loopwright/workflows"},
        "sources": {f: (ROOT / f).read_text(encoding="utf-8") for f in files if (ROOT / f).suffix in (".py", ".js", ".jsonl")},
    }
    (DOCS / "demo").mkdir(parents=True, exist_ok=True)
    out = DOCS / "demo" / "data.json"
    text = json.dumps(data, ensure_ascii=False, separators=(",", ":"), default=str)
    text = re.sub(re.escape(str(work)) + r"/[\w\-]+", "~/.loopwright", text)        # no machine-specific paths in the demo
    out.write_text(text, encoding="utf-8")
    for name in ("index.html", "app.css", "tour.json", "share.html"):
        shutil.copyfile(PACKAGE_DIR / "web" / name, DOCS / name)
    for folder in ("js", "fonts"):
        shutil.rmtree(DOCS / folder, ignore_errors=True)
        shutil.copytree(PACKAGE_DIR / "web" / folder, DOCS / folder)
    (DOCS / ".nojekyll").write_text("")
    size = pack_python(DOCS / "py" / "loopwright.zip")
    print(f"in-browser package: {size / 1e6:.2f} MB -> docs/py/loopwright.zip")
    shutil.rmtree(work, ignore_errors=True)
    print(f"{len(runs)} recorded runs, {len(eval_traces)} eval traces, {len(compare_traces)} comparison traces, "
          f"{len(list(shots.glob('*.jpg')))} browser screenshots, {len(list(shots.glob('*.png')))} chart(s), {out.stat().st_size / 1e6:.1f} MB -> {out}")


if __name__ == "__main__":
    main()
