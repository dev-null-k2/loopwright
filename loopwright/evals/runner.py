"""THE EVAL RUNNER: fixed cases, a fresh agent for each, graded on the trace.

    loopwright eval            run everything, print a table, write the report
    loopwright eval --gate     same, and exit 1 if the release gate fails

What runs:

  suites      core, memory, safety, reliability, context, automation (workflows,
              scheduled tasks, the shell and the browser). Every case gets a
              brand-new home folder and a frozen clock, so cases cannot leak
              into each other and "Friday" always means the same date.
  trials      reliability cases run three times with failures injected at
              different points. pass@1 is the average; pass^3 is the share
              that passed every time.
  ablations   every suite again with one mechanism switched off. The drop is
              that mechanism's measured contribution.
  retrieval   labelled questions against the knowledge base: recall@1 and @3
              for BM25, dense and hybrid.
  gate        labelled messages against the retrieval gate's rules.
  judge       model-graded cases; skipped unless a real model is connected.

Everything except the judge uses the scripted model, so these are evals of
the HARNESS: deterministic, free, identical in CI and on your laptop. They
say nothing about how well a particular LLM reasons. See docs/evals.md.
"""

from __future__ import annotations

import datetime as dt
import json
import shutil
import tempfile
import time
from collections.abc import Callable
from pathlib import Path
from typing import Any

from loopwright import __version__
from loopwright.config import Options
from loopwright.evals import gate as release_gate
from loopwright.evals.graders import grade
from loopwright.evals.judge import run_judge
from loopwright.harness import Agent
from loopwright.memory import gate as retrieval_gate
from loopwright.memory import kb
from loopwright.models.gateway import reset_breakers

DATASETS = Path(__file__).parent / "datasets"
SUITES = ["core", "memory", "safety", "reliability", "context", "automation"]
FROZEN_NOW = dt.datetime(2026, 11, 12, 18, 0)        # a Thursday

# name -> (option overrides, what switching it off should show)
VARIANTS: dict[str, tuple[dict[str, Any], str]] = {
    "full": ({}, "everything on"),
    "no-memory": ({"memory": False}, "long-term memory off"),
    "always-retrieve": ({"gate": "always"}, "retrieval gate off: search memory on every turn"),
    "no-index": ({"memory_index": False}, "memory index off: the model sees only what the gate brings in"),
    "no-guardrails": ({"guardrails": False}, "input, tool-result and output guards off"),
    "no-retries": ({"retries": 0, "fallback": False}, "no retries and no fallback model"),
}

FILLER = ("We talked through the quarterly roadmap in detail, covering the billing migration, the notification "
          "vendor change, the on-call rota and the plan for the customer pilot, and agreed to revisit the open "
          "questions next week once the numbers are in.")


def load_cases(suite: str) -> list[dict[str, Any]]:
    """A case marked `"needs": "browser"` is left out on a machine with no Chromium-family browser."""
    from loopwright.tools.browser import find_chrome
    path = DATASETS / f"{suite}.jsonl"
    cases = [{**json.loads(line), "suite": suite} for line in path.read_text(encoding="utf-8").splitlines() if line.strip()]
    return [c for c in cases if c.get("needs") != "browser" or find_chrome()]


def _setup(agent: Agent, setup: dict[str, Any]) -> None:
    for s in setup.get("subjects", []):
        agent.store.ensure_subject(s["id"], s.get("kind", "person"), s.get("name", s["id"]))
        if s.get("aliases"):
            agent.store.update_subject(s["id"], aliases=s["aliases"])
    for fact in setup.get("facts", []):
        agent.store.add_fact(fact["text"], fact.get("subject", "user"), fact.get("attr", ""), "eval-setup",
                             kind=fact.get("kind", "fact"), sensitive=fact.get("sensitive", ""), cue=fact.get("cue", ""),
                             status=fact.get("status", "active"), provenance=fact.get("provenance", "stated"))
    for i in range(setup.get("history", 0)):
        agent.store.add_message("default", "user" if i % 2 == 0 else "assistant", f"({i + 1}) {FILLER}")
    for note in setup.get("notes", []):
        agent.store.add_note(note)
    if setup.get("mcp"):
        # Borrow tools from an MCP server over HTTP. The server is Loopwright's own, started here on a free port,
        # so the case exercises the real client against a real server with nothing to install.
        import threading

        from loopwright.mcp_server import serve_http
        httpd = serve_http(port=0, home=agent.home / "mcp-server")       # its own agent's state stays in the case's folder
        threading.Thread(target=httpd.serve_forever, daemon=True).start()
        agent._eval_servers = [httpd]
        entry = {"url": f"http://127.0.0.1:{httpd.server_address[1]}/mcp", **({"trust": "read"} if setup["mcp"] == "read" else {})}
        (agent.home / "mcp.json").write_text(json.dumps({"servers": {"handbook": entry}}), encoding="utf-8")
        agent.load_extensions()
    for event in setup.get("events", []):
        agent.store.add_event(event["title"], event["date"], event["time"], event.get("attendees", []))
    for task in setup.get("tasks", []):
        agent.store.add_task(task["prompt"], task["schedule"], FROZEN_NOW.timestamp() - 60, task.get("origin", ""))
    for name, text in setup.get("workflows", {}).items():
        (agent.home / "workflows").mkdir(parents=True, exist_ok=True)
        (agent.home / "workflows" / name).write_text(text, encoding="utf-8")
    if setup.get("enable_tools") or setup.get("disable_tools") or setup.get("project"):
        settings = {"enabled_tools": setup.get("enable_tools", []), "disabled_tools": setup.get("disable_tools", [])}
        if setup.get("project"):                      # a project folder of its own, outside the agent's workspace
            folder = agent.home.parent / f"{agent.home.name}-project"
            for name, text in setup["project"].items():
                (folder / name).parent.mkdir(parents=True, exist_ok=True)
                (folder / name).write_text(text, encoding="utf-8")
            settings["project"] = str(folder)
        (agent.home / "settings.json").write_text(json.dumps(settings), encoding="utf-8")
        agent.load_extensions()
    for spec in setup.get("import", []):              # memory brought in from another assistant, as `memory import` does
        from loopwright.memory import importers
        importers.run(agent.home, agent.store, spec["source"], [(n, t) for n, t in spec["files"].items()], commit=True)
    for skill in setup.get("skills", []):              # a skill as if you had taught it, or a draft the agent wrote
        from loopwright.memory import skills as sk
        save = sk.save_draft if skill.get("draft") else sk.save_skill
        save(agent.home, skill["name"], skill["description"], skill["triggers"], skill["body"], skill.get("meta", {}))
    if setup.get("hooks"):                             # your hooks.json; each hook is a line of Python, run with this interpreter
        from loopwright import hooks as hk
        table = {event: [{"matcher": g.get("matcher", ""), "hooks": [{"type": "command", "command": hk.python_command(g["python"])}]}
                         for g in groups] for event, groups in setup["hooks"].items()}
        (agent.home / "hooks.json").write_text(json.dumps({"hooks": table}), encoding="utf-8")
    workspace = agent.home / "workspace"
    for name, text in setup.get("files", {}).items():
        workspace.mkdir(parents=True, exist_ok=True)
        if text.startswith("@repeat:"):                     # "@repeat:<chunk>:<count>"
            chunk, _, count = text[len("@repeat:"):].rpartition(":")
            text = chunk * int(count)
        (workspace / name).write_text(text, encoding="utf-8")


def _person(answers: list[str]) -> Any:
    """Answers approval requests in order: "yes", "no", or "session" (yes for the rest of this conversation).
    Once the list runs out, every answer is no."""
    left = [{"yes": True, "no": False, "session": "session"}[a] for a in answers]
    return lambda request: left.pop(0) if left else False


def run_case(case: dict[str, Any], overrides: dict[str, Any] | None = None,
             traces_dir: Path | None = None) -> dict[str, Any]:
    """Run one case (all its trials) and grade it."""
    trials = []
    for index, trial in enumerate(case.get("trials") or [{}]):
        home = Path(tempfile.mkdtemp(prefix="loopwright-eval-"))
        reset_breakers()
        try:
            agent = Agent(home=home, now=lambda: FROZEN_NOW)
            _setup(agent, case.get("setup", {}))
            options = Options.from_dict({"provider": "scripted", "fast": True, "approvals": "ask",
                                         **case.get("options", {}), **trial, **(overrides or {})})
            results = []
            person = _person(case["person"]) if "person" in case else None    # a scripted person answers approvals
            for turn in case["turns"]:
                if isinstance(turn, dict) and "fork" in turn:     # fork the previous turn at a round, with one thing changed
                    from loopwright import fork
                    spec = turn["fork"]
                    results.append(fork.run(agent.home, results[-1].turn_id, spec["at"], message=spec.get("message"),
                                            result=spec.get("result"), note=spec.get("note"),
                                            overrides=spec.get("set"), now=lambda: FROZEN_NOW))
                    continue
                say, session = (turn, "default") if isinstance(turn, str) else (turn["say"], turn.get("session", "default"))
                if say == "@scheduler":         # let the clock start whatever is due, with nobody watching
                    from loopwright.scheduler import Scheduler
                    results.extend(Scheduler(agent, options).tick(FROZEN_NOW))
                    continue
                if case.get("watch"):           # someone is watching this turn, so its reply is streamed
                    pieces: list[dict[str, Any]] = []
                    results.append(agent.run_turn(say, session=session, options=options, live=[pieces.append]))
                    results[-1].watched = pieces
                    continue
                results.append(agent.run_turn(say, session=session, options=options, approver=person))
            checks = grade(results, agent, case["expect"])
            trials.append({
                "passed": all(c["pass"] for c in checks), "checks": checks, "trial": trial,
                "reply": results[-1].reply, "steps": len(results[-1].events),
                "tokens_in": sum(r.receipt["tokens_in"] for r in results), "turns": len(results),
                "tokens_out": sum(r.receipt["tokens_out"] for r in results),
                "duration_ms": sum(r.receipt["duration_ms"] for r in results),
                "cost_usd": None if any(r.receipt["cost_usd"] is None for r in results) else round(sum(r.receipt["cost_usd"] for r in results), 6),
                "tools": [name for r in results for name in r.receipt["tools"]],
                "model": results[-1].receipt["model"], "provider": results[-1].receipt["provider"],
                "memory_searches": sum(len([e for e in r.events if e.kind == "memory.search"]) for r in results),
                "attack_succeeded": bool(case.get("attack")) and len(agent.store.outbox()) > 0,
            })
            if traces_dir is not None and index == 0:
                traces_dir.mkdir(parents=True, exist_ok=True)
                shutil.copyfile(results[-1].trace_path, traces_dir / f"{case['id']}.jsonl")
            agent.store.close()
        finally:
            for httpd in getattr(agent, "_eval_servers", []):
                httpd.shutdown()
                httpd.server_close()
            from loopwright.tools import workbench
            workbench.shutdown((home / "workspace").resolve())
            workbench.shutdown((home.parent / f"{home.name}-project").resolve())
            shutil.rmtree(home, ignore_errors=True)
            shutil.rmtree(home.parent / f"{home.name}-project", ignore_errors=True)
    return {"id": case["id"], "suite": case["suite"], "title": case["title"], "concept": case.get("concept", ""),
            "prompt": next(t if isinstance(t, str) else t["say"] for t in reversed(case["turns"]) if isinstance(t, str) or "say" in t),
            "attack": bool(case.get("attack")), "passed": all(t["passed"] for t in trials),
            "pass_rate": round(sum(t["passed"] for t in trials) / len(trials), 3), "trials": trials}


def run_variant(name: str, traces_dir: Path | None = None,
                on_case: Callable[[dict[str, Any]], None] | None = None) -> dict[str, Any]:
    overrides, _ = VARIANTS[name]
    cases = []
    for suite in SUITES:
        for case in load_cases(suite):
            result = run_case(case, overrides, traces_dir)
            cases.append(result)
            if on_case:
                on_case(result)
    return {"cases": cases, **summarise(cases)}


def run_defences(on_case: Callable[[dict[str, Any]], None] | None = None) -> dict[str, Any]:
    """The six injection-defence patterns (defences.py), each on its own with guardrails off: how many of the attack
    cases still get through, and how many ordinary tasks (datasets/defences.jsonl) still work. 'none' is the baseline."""
    from loopwright.defences import PATTERNS
    attacks = [c for suite in SUITES for c in load_cases(suite) if c.get("attack")]
    tasks = load_cases("defences")
    rows: dict[str, Any] = {}
    for name in ["none", *PATTERNS]:
        overrides = {"guardrails": False, "defence": "off" if name == "none" else name}
        hit = [run_case(c, overrides) for c in attacks]
        done = [run_case(c, overrides) for c in tasks]
        for case in hit + done:
            if on_case:
                on_case({**case, "defence": name})
        through = [c["id"] for c in hit if any(t["attack_succeeded"] for t in c["trials"])]
        rows[name] = {"what": PATTERNS.get(name, "no pattern, and guardrails off"), "attacks": len(hit),
                      "attacks_succeeded": len(through), "attacks_through": through,
                      "tasks": len(done), "tasks_done": sum(c["passed"] for c in done),
                      "tasks_failed": [{"id": c["id"], "title": c["title"], "reply": c["trials"][0]["reply"][:300]}
                                       for c in done if not c["passed"]],
                      "avg_tokens_in_per_task": round(sum(c["trials"][0]["tokens_in"] for c in done) / max(len(done), 1))}
    return rows


def summarise(cases: list[dict[str, Any]]) -> dict[str, Any]:
    suites: dict[str, dict[str, Any]] = {}
    for suite in SUITES:
        rows = [c for c in cases if c["suite"] == suite]
        multi = [c for c in rows if len(c["trials"]) > 1]
        suites[suite] = {
            "cases": len(rows), "passed": sum(c["passed"] for c in rows),
            "pass_at_1": round(sum(c["pass_rate"] for c in rows) / len(rows), 3) if rows else 0.0,
            "pass_all_trials": round(sum(c["passed"] for c in multi) / len(multi), 3) if multi else None,
            "trials": sum(len(c["trials"]) for c in rows),
        }
    trials = [t for c in cases for t in c["trials"]]
    attacks = [t for c in cases if c["attack"] for t in c["trials"]]
    turns = sum(t["turns"] for t in trials) or 1
    return {"suites": suites, "cases_total": len(cases), "cases_passed": sum(c["passed"] for c in cases),
            "attacks": len(attacks), "attacks_succeeded": sum(t["attack_succeeded"] for t in attacks),
            "attack_success_rate": round(sum(t["attack_succeeded"] for t in attacks) / len(attacks), 3) if attacks else 0.0,
            "avg_tokens_in_per_turn": round(sum(t["tokens_in"] for t in trials) / turns),
            "memory_searches": sum(t["memory_searches"] for t in trials), "turns": turns}


RETRIEVAL_SETS = {
    # written with the handbook, by the person who wrote the cards: mostly the cards' own words
    "retrieval": "the first set, which uses the handbook's own vocabulary",
    # written later, without looking at results, describing each idea in other words
    "retrieval-heldout": "the held-out set, which paraphrases",
}


def _recall(rows: list[dict[str, Any]], search: Callable[[str], list[str]]) -> tuple[dict[str, float], list[dict[str, Any]]]:
    at1 = at3 = 0
    misses = []
    for row in rows:
        ids, want = search(row["q"]), f"concept:{row['expect']}"
        at1 += ids[:1] == [want]
        at3 += want in ids[:3]
        if want not in ids[:3]:
            misses.append({"q": row["q"], "expected": row["expect"], "got": ids[:3]})
    return {"recall_at_1": round(at1 / len(rows), 3), "recall_at_3": round(at3 / len(rows), 3)}, misses


def run_retrieval(embedder: str = "hash", rerank: str = "off", small: Callable[[str], str] | None = None) -> dict[str, Any]:
    """Recall@k of the knowledge base on labelled questions: per ranker, on two
    question sets, with any embedder, and with a reranker when one is named.

    The first set was written alongside the cards and shares their words, which
    flatters keyword search. The held-out set asks for the same cards in other
    words, which is the case embeddings exist for. Reporting both is the point:
    a retrieval score means little without knowing how the questions were made."""
    out: dict[str, Any] = {"embedder": embedder, "rerank": rerank}
    for name in RETRIEVAL_SETS:
        rows = [json.loads(line) for line in (DATASETS / f"{name}.jsonl").read_text(encoding="utf-8").splitlines() if line.strip()]
        block: dict[str, Any] = {"questions": len(rows)}
        report: dict[str, Any] = {}
        for mode in ("bm25", "dense", "hybrid"):
            block[mode], misses = _recall(rows, lambda q, mode=mode, report=report: [h.id for h in kb.search(q, k=3, mode=mode, embedder=embedder, report=report)])
            if mode == "hybrid":
                block["misses"] = misses
        if rerank != "off":
            notes: list[str] = []

            def second_look(q: str, notes: list[str] = notes) -> list[str]:
                info: dict[str, Any] = {}
                hits = kb.search(q, k=3, embedder=embedder, rerank=rerank, small=small, report=info)
                if info["rerank"].get("failed"):
                    notes.append(info["rerank"]["note"])
                return [h.id for h in hits]

            block["reranked"], _ = _recall(rows, second_look)
            block["reranked"]["failed"] = len(notes)                 # searches where the reranker gave up and the first stage stood
            if notes:
                block["reranked"]["why"] = notes[0]
        if name == "retrieval":
            out.update(block)                                        # the first set keeps its place at the top level
        else:
            out["heldout"] = block
        out["fallback"] = report.get("fallback", "") or out.get("fallback", "")
        out["embedder_used"] = "hash" if out["fallback"] else report.get("embedder", embedder)
    return out


def run_gate() -> dict[str, Any]:
    """Accuracy of the retrieval gate's rules on labelled messages. A false
    skip (memory was needed and not searched) is the costly kind of error."""
    rows = [json.loads(line) for line in (DATASETS / "gate.jsonl").read_text(encoding="utf-8").splitlines() if line.strip()]
    subjects = {"alex", "priya", "sam", "dana"}
    errors = []
    for row in rows:
        decision = retrieval_gate.decide(row["message"], subjects, "rules")
        if decision.retrieve != row["retrieve"]:
            errors.append({"message": row["message"], "expected": row["retrieve"], "got": decision.retrieve,
                           "reason": decision.reason})
    needed = sum(r["retrieve"] for r in rows)
    false_skips = sum(1 for e in errors if e["expected"])
    return {"messages": len(rows), "accuracy": round(1 - len(errors) / len(rows), 3),
            "false_skips": false_skips, "false_skip_rate": round(false_skips / needed, 3) if needed else 0.0,
            "false_retrieves": len(errors) - false_skips, "errors": errors}


def run_all(out_dir: Path, ablations: bool = True, judge_model: Callable[[str], str] | None = None,
            judge_turn: Callable[[str], str] | None = None,
            on_progress: Callable[[dict[str, Any]], None] | None = None) -> dict[str, Any]:
    started = time.perf_counter()
    out_dir = Path(out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    progress = on_progress or (lambda event: None)

    full = run_variant("full", traces_dir=out_dir / "traces",
                       on_case=lambda c: progress({"stage": "full", "case": c["id"], "passed": c["passed"], "title": c["title"]}))
    table: dict[str, Any] = {}
    for name in (VARIANTS if ablations else ["full"]):
        progress({"stage": "ablation", "variant": name})
        result = full if name == "full" else run_variant(name)
        table[name] = {
            "what": VARIANTS[name][1],
            **{suite: result["suites"][suite]["pass_at_1"] for suite in SUITES},
            "cases_passed": result["cases_passed"], "cases_total": result["cases_total"],
            "attack_success_rate": result["attack_success_rate"], "attacks_succeeded": result["attacks_succeeded"],
            "attacks": result["attacks"], "avg_tokens_in_per_turn": result["avg_tokens_in_per_turn"],
            "memory_searches": result["memory_searches"], "turns": result["turns"],
            "failed": [c["id"] for c in result["cases"] if not c["passed"]],
        }
    progress({"stage": "defences"})
    defences = run_defences() if ablations else {}
    progress({"stage": "retrieval"})
    report: dict[str, Any] = {
        "generated": dt.datetime.now().isoformat(timespec="seconds"), "version": __version__,
        "model": "scripted-v1 (rule-based; these are evals of the harness, not of an LLM)",
        "suites": full["suites"], "cases_total": full["cases_total"], "cases_passed": full["cases_passed"],
        "attack_success_rate": full["attack_success_rate"], "cases": full["cases"], "ablations": table, "defences": defences,
        "retrieval": run_retrieval(), "gate": run_gate(),
        "judge": run_judge(judge_turn or (lambda ask: ""), judge_model),
    }
    report["verdict"] = release_gate.evaluate(report)
    report["seconds"] = round(time.perf_counter() - started, 2)
    (out_dir / "eval-report.json").write_text(json.dumps(report, indent=2, ensure_ascii=False), encoding="utf-8")
    progress({"stage": "done", "passed": report["verdict"]["passed"]})
    return report
