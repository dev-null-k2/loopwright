"""The terminal gateway.

    loopwright                 chat in the terminal, printing each step as it happens
    loopwright ask "..."       one question, one answer
    loopwright exercise        hands-on exercises: write a part of an agent and have it checked
    loopwright serve           the web cockpit on http://127.0.0.1:8765 (--tunnel or --lan: from your phone)
    loopwright replay [id]     play a past turn back, step by step
    loopwright runs            list past turns (runs import <file>: another agent's, to replay on the board)
    loopwright resume <id>     continue a turn that died, from its last checkpoint
    loopwright eval [--gate]   run the evals; with --gate, exit 1 if the release gate fails
    loopwright learn [term]    read a handbook card
    loopwright memory          show what is stored (import: bring memory in from another assistant)
    loopwright skills          skills: drafts the agent wrote, versions, hubs, install and publish
    loopwright doctor          check which models can run here
    loopwright selftest        ask eight real questions through a provider and check what it did
    loopwright compare         the same eight questions through several models, side by side
    loopwright workflow [name] run a workflow (a fixed graph of steps); no name lists them
    loopwright tasks           scheduled tasks: list, add, run, pause, resume, rm
    loopwright telegram | discord | slack | whatsapp     talk to the agent from a chat app
    loopwright export [id]     write a turn as OpenTelemetry (OTLP) JSON, or send it to a collector
    loopwright share [id]      a turn as one HTML file anyone can open and play (--gif: an animated GIF too)
    loopwright search <words>  search every earlier conversation
    loopwright mcp [--http]    serve over MCP on stdio or HTTP (for Claude Code and other clients)
"""

from __future__ import annotations

import argparse
import json
import sys
import time
from pathlib import Path
from typing import Any

from loopwright import __version__
from loopwright.config import Options, env_options, home_dir, load_dotenv
from loopwright.events import STAGES, Event, list_traces, read_trace, trace_dir

COLOURS = {"gateway": "\033[37m", "harness": "\033[33m", "loop": "\033[34m", "memory": "\033[32m",
           "safety": "\033[31m", "ops": "\033[35m"}
STATUS = {"warn": "\033[33m!\033[0m", "blocked": "\033[31mx\033[0m", "error": "\033[31mx\033[0m", "skip": "\033[2m-\033[0m", "ok": " "}
DIM, BOLD, RESET = "\033[2m", "\033[1m", "\033[0m"


def _colour() -> bool:
    return sys.stdout.isatty()


def format_step(e: dict[str, Any] | Event, verbose: bool = False) -> str:
    """One line per step: number, box, what happened."""
    e = e.to_json() if isinstance(e, Event) else e
    label, pillar, _ = STAGES.get(e["stage"], (e["stage"], "gateway", ""))
    indent = "    " if e.get("span", "main") != "main" else ""
    if _colour():
        line = f"{DIM}{e['seq']:>3}{RESET} {STATUS.get(e['status'], ' ')} {COLOURS[pillar]}{label:<20}{RESET} {indent}{e['title']}"
    else:
        mark = {"warn": "!", "blocked": "x", "error": "x", "skip": "-"}.get(e["status"], " ")
        line = f"{e['seq']:>3} {mark} {label:<20} {indent}{e['title']}"
    if verbose and e.get("detail"):
        line += f"\n{' ' * 27}{DIM if _colour() else ''}{e['detail']}{RESET if _colour() else ''}"
    return line


def _options(args: argparse.Namespace) -> Options:
    options = env_options()
    for name in ("provider", "model", "pattern"):
        if getattr(args, name, None):
            setattr(options, name, getattr(args, name))
    return Options.from_dict({**options.to_dict(), **dict(pair.split("=", 1) for pair in getattr(args, "set", []) or [])})


def _ask_approval(request: dict[str, Any]) -> bool | str:
    """y: once. a: and for the rest of this conversation (code, shell and file tools only). Anything else: no."""
    print(f"\n  The agent wants to run {request['tool']}({json.dumps(request['args'])})")
    print(f"  {request['why']}")
    try:
        answer = input("  Approve? [y/N" + ("/a = yes for this conversation" if request.get("can_remember") else "") + "] ")
    except EOFError:
        return False
    answer = answer.strip().lower()
    if answer in ("a", "always") and request.get("can_remember"):
        return "session"
    return answer in ("y", "yes")


class _LiveText:
    """Prints a streamed reply in the terminal while the model writes it. Give
    it to `run_turn(live=[...])`; afterwards `covers(reply)` says whether what
    is on screen is already the whole reply."""

    def __init__(self) -> None:
        self.text, self.stream, self.open = "", 0, False

    def __call__(self, message: dict[str, Any]) -> None:
        if message.get("type") != "delta":
            return
        if message.get("stream") != self.stream:        # a new stream: the next model call, or a retry
            self.end_line()
            if self.text:
                print()
            self.stream, self.text = message.get("stream"), ""
        if "replace" in message:                        # the guard masked something already printed
            self.end_line()
            note = "(the output guard rewrote the text above; the corrected text follows)"
            print(f"{DIM}{note}{RESET}" if _colour() else note)
            self.text = message["replace"]
            sys.stdout.write(self.text)
        else:
            self.text += message.get("text", "")
            sys.stdout.write(message.get("text", ""))
        sys.stdout.flush()
        self.open = bool(self.text) and not self.text.endswith("\n")

    def end_line(self) -> None:
        if self.open:
            print()
            self.open = False

    def covers(self, reply: str) -> bool:
        return bool(self.text.strip()) and self.text.strip() == reply.strip()


def _agent():
    from loopwright.harness import Agent
    return Agent()


def cmd_chat(args: argparse.Namespace) -> int:
    agent, options = _agent(), _options(args)
    from loopwright.models.gateway import pick_provider
    print(f"Loopwright {__version__}  model: {pick_provider(options.provider)}  state: {agent.home}")
    print("Type a message. /steps toggles the step list, /why adds the explanations, /quit leaves.\n")
    steps, why = not args.quiet, False
    session = f"cli-{int(time.time())}"
    while True:
        try:
            message = input(f"{BOLD}you>{RESET} " if _colour() else "you> ").strip()
        except (EOFError, KeyboardInterrupt):
            print()
            return 0
        if not message:
            continue
        if message in ("/quit", "/exit", "/q"):
            return 0
        if message == "/steps":
            steps = not steps
            print(f"  step list {'on' if steps else 'off'}")
            continue
        if message == "/why":
            why = not why
            print(f"  explanations {'on' if why else 'off'}")
            continue
        live = _LiveText()

        def step(e: Event, verbose: bool = why, live: _LiveText = live) -> None:
            live.end_line()
            print(format_step(e, verbose))

        def approve(request: dict[str, Any], live: _LiveText = live) -> bool:
            live.end_line()
            return _ask_approval(request)

        result = agent.run_turn(message, session=session, options=options, sinks=[step] if steps else [],
                                approver=approve, live=[live])
        live.end_line()
        print() if live.covers(result.reply) else print(f"\n{result.reply}\n")     # already on screen, or print it now
        print(f"{DIM if _colour() else ''}{result.receipt['line']}  (replay: loopwright replay {result.turn_id}){RESET if _colour() else ''}\n")


def cmd_ask(args: argparse.Namespace) -> int:
    agent, options = _agent(), _options(args)
    # in a terminal the reply is printed as it is written; piped into another program it is printed once, whole
    live = _LiveText() if sys.stdout.isatty() and not args.json else None

    def step(e: Event) -> None:
        if live:
            live.end_line()
        print(format_step(e, args.why), file=sys.stderr)

    result = agent.run_turn(" ".join(args.message), session=args.session, options=options, sinks=[step] if args.steps else [],
                            approver=_ask_approval if sys.stdin.isatty() else None, live=[live] if live else None)
    if args.json:
        print(json.dumps(result.to_json(), indent=2, ensure_ascii=False))
    elif live and live.covers(result.reply):
        live.end_line()
    else:
        if live:
            live.end_line()
        print(result.reply)
    return 0 if result.ok else 1


def cmd_serve(args: argparse.Namespace) -> int:
    from loopwright.server import serve
    serve(port=args.port, open_browser=not args.no_open, lan=args.lan, tunnel_out=args.tunnel, public_url=args.public_url,
          page=args.page, show_qr=False if args.no_qr else None, keep_key=args.keep_key, log_requests=args.log_requests, wake_url=args.wake_url)
    return 0


def cmd_runs(args: argparse.Namespace) -> int:
    from loopwright import runs_import
    if args.action == "found":
        found = runs_import.detect()
        if not found:
            print("No Claude Code or Codex sessions found in ~/.claude/projects or ~/.codex/sessions.")
            return 0
        for f in found:
            when = time.strftime("%Y-%m-%d %H:%M", time.localtime(f["modified"]))
            print(f"{f['label']:<12} {when}  {f['size'] // 1024:>5} KB  {f['path']}")
        print("\nImport one with: loopwright runs import <path>")
        return 0
    if args.action == "import":
        if not args.path:
            print("Name a file: a Claude Code session (.jsonl), a Codex rollout (.jsonl) or an OTLP/JSON trace. "
                  "`loopwright runs found` lists the sessions on this computer.")
            return 1
        try:
            rows = runs_import.import_file(home_dir(), Path(args.path))
        except (OSError, ValueError) as exc:
            print(f"could not import {args.path}: {exc}")
            return 1
        for r in rows:
            print(f"{r['turn_id']}  {r['steps']:>3} steps  {r['message'][:70]}")
        print(f"\n{len(rows)} run(s) imported. Replay one with: loopwright replay <id>, or open the cockpit's Activity tab.")
        return 0
    rows = list_traces(home_dir(), limit=args.limit)
    if not rows:
        print("No runs yet. Try: loopwright ask \"What is a harness?\"")
        return 0
    for r in rows:
        print(f"{r['turn_id']}  {r['steps']:>3} steps  {r['tokens']:>6} tok  {'ok ' if r['ok'] else 'FAIL'}  {r['message'][:70]}")
    return 0


def cmd_replay(args: argparse.Namespace) -> int:
    home = home_dir()
    turn_id = args.turn_id
    if turn_id in (None, "last"):
        rows = list_traces(home, limit=1)
        if not rows:
            print("No runs to replay yet.")
            return 1
        turn_id = rows[0]["turn_id"]
    path = trace_dir(home) / f"{turn_id}.jsonl"
    if not path.is_file():
        print(f"No trace named {turn_id}. See: loopwright runs")
        return 1
    trace = read_trace(path)
    print(f"Replay of {turn_id}: {trace['turn'].get('message', '')}\n")
    for event in trace["events"]:
        print(format_step(event, verbose=not args.brief))
        if args.speed > 0:
            time.sleep(0.6 / args.speed)
    print(f"\n{trace['end'].get('reply', '')}\n\n{trace['end'].get('receipt', {}).get('line', '')}")
    return 0


def cmd_resume(args: argparse.Namespace) -> int:
    agent = _agent()
    try:
        result = agent.resume(args.turn_id, sinks=[lambda e: print(format_step(e))], approver=_ask_approval)
    except ValueError as exc:
        print(exc)
        return 1
    print(f"\n{result.reply}")
    return 0 if result.ok else 1


def cmd_undo(args: argparse.Namespace) -> int:
    from loopwright.share import find
    from loopwright.tools import files
    home = home_dir()
    try:
        turn = read_trace(find(home, args.turn_id))["turn"]["turn_id"] if args.turn_id != "last" else _last_changing(home)
        done, _ = files.undo_turn(home, turn)
    except FileNotFoundError as exc:
        print(exc)
        return 1
    for d in done:
        print(f"{d['path']}: {d['action']}")
    print(f"Undid the file changes of {turn}.")
    return 0


def _last_changing(home: Path) -> str:
    """The newest turn that changed files and has not been undone."""
    for row in list_traces(home, limit=200):
        if (home / "undo" / row["turn_id"] / "manifest.json").is_file():
            return row["turn_id"]
    raise FileNotFoundError("no turn has file changes left to undo")


def cmd_fork(args: argparse.Namespace) -> int:
    from loopwright import fork
    from loopwright.share import find
    home = home_dir()
    try:
        trace = read_trace(find(home, args.turn_id))
        found = fork.rounds(trace)
        if args.at is None:                     # no round given: list them
            fork.state_at(trace, found[0]["step"] if found else 1)       # an imported run, or one with no rounds, says why
            print(f"{trace['turn']['turn_id']}: {trace['turn'].get('message', '')[:80]}")
            for r in found:
                after = f" (after {r['result_before']} returned)" if r["result_before"] else ""
                print(f"  round {r['step']}{after}: {r['title']}")
            print("\nFork one: loopwright fork <turn> --at N, with --message, --result, --note or --set key=value")
            return 0
        result = fork.run(home, args.turn_id, args.at, message=args.message, result=args.result, note=args.note,
                          overrides=fork.settings(args.set or []), sinks=[lambda e: print(format_step(e))],
                          approver=_ask_approval)
    except (fork.ForkError, FileNotFoundError) as exc:
        print(exc)
        return 1
    print(f"\n{result.reply}\n\nThe fork's trace: {result.turn_id} (loopwright replay {result.turn_id}). Nothing it did was real.")
    return 0 if result.ok else 1


def _retrieval_table(rows: list[dict[str, Any]]) -> str:
    """recall@1 / recall@3 per embedder and ranker, on both question sets."""
    lines = [f"{'embedder':<30}{'ranker':<18}{'first set @1 / @3':>20}{'held-out @1 / @3':>20}"]
    for r in rows:
        label = f"{r['embedder']} (fell back to hash)" if r["fallback"] else r["embedder_used"]
        for mode in ("bm25", "dense", "hybrid", "reranked"):
            if mode not in r:
                continue
            first, held = r[mode], r["heldout"][mode]
            name = f"hybrid + {r['rerank']}" if mode == "reranked" else mode
            lines.append(f"{label:<30}{name:<18}{first['recall_at_1'] * 100:>12.0f}% / {first['recall_at_3'] * 100:>3.0f}%"
                         f"{held['recall_at_1'] * 100:>12.0f}% / {held['recall_at_3'] * 100:>3.0f}%")
            label = ""
        if r.get("reranked", {}).get("failed") or r["heldout"].get("reranked", {}).get("failed"):
            failed = r["reranked"]["failed"] + r["heldout"]["reranked"]["failed"]
            lines.append(f"{'':<30}the reranker gave up on {failed} search(es): {r['reranked'].get('why') or r['heldout']['reranked'].get('why')}")
        if r["fallback"]:
            lines.append(f"{'':<30}{r['fallback'][:150]}")
    return "\n".join(lines)


def cmd_eval_retrieval(args: argparse.Namespace) -> int:
    """`loopwright eval --retrieval`: the retrieval eval alone, for one or more embedders, with or without a reranker."""
    from loopwright import __version__ as version
    from loopwright.evals.runner import run_retrieval
    small = None
    if args.rerank == "model":
        from loopwright.events import Recorder
        from loopwright.models.gateway import ModelGateway
        small = ModelGateway(_options(args), Recorder()).small("rerank")
        if small is None:
            print("--rerank model needs a real model (--provider local, claude-code, anthropic or openai). "
                  "The scripted model cannot judge relevance, so the reranked rows will equal the hybrid ones.\n")
    rows = []
    for spec in args.embedder or ["hash"]:
        print(f"embedding the handbook and the questions with {spec} ...", file=sys.stderr)
        rows.append(run_retrieval(spec, args.rerank, small))
    print(_retrieval_table(rows))
    print("\nThe first set uses the handbook's own words; the held-out set asks for the same cards in other words.")
    out = Path(args.out)
    out.mkdir(parents=True, exist_ok=True)
    (out / "retrieval.json").write_text(json.dumps({"generated": time.strftime("%Y-%m-%dT%H:%M:%S"), "version": version, "rows": rows},
                                                   indent=2, ensure_ascii=False), encoding="utf-8")
    print(f"Saved: {out / 'retrieval.json'}")
    return 0


def cmd_eval(args: argparse.Namespace) -> int:
    if args.retrieval or args.embedder or args.rerank != "off":
        return cmd_eval_retrieval(args)
    from loopwright.evals.runner import SUITES, run_all
    judge_model = judge_turn = None
    if args.judge:
        import tempfile

        from loopwright.events import Recorder
        from loopwright.harness import Agent
        from loopwright.models.gateway import ModelGateway, pick_provider
        if pick_provider("auto") == "scripted":
            print("--judge needs a real model (Claude Code or an API key); the judge suite will be reported as skipped.")
        else:
            options = Options(approvals="deny")
            judge_model = ModelGateway(options, Recorder()).small("judge")
            judge_agent = Agent(home=Path(tempfile.mkdtemp(prefix="loopwright-judge-")))
            judge_turn = lambda ask: judge_agent.run_turn(ask, options=options).reply  # noqa: E731

    def progress(p: dict[str, Any]) -> None:
        if p["stage"] == "full":
            print(f"  {'pass' if p['passed'] else 'FAIL'}  {p['case']:<8} {p['title']}")
        elif p["stage"] == "ablation" and p["variant"] != "full":
            print(f"  ablation: {p['variant']}")

    if args.mine:
        from loopwright.evals.mine import cases_path, run_mine
        from loopwright.models.gateway import pick_provider
        provider = pick_provider("auto")
        outcome = run_mine(home_dir(), {"provider": provider, "fast": provider == "scripted"})
        if not outcome["total"]:
            print(f"You have no cases yet. In the cockpit, press 'Save as eval case' under any reply. They are kept in {cases_path(home_dir())}.")
            return 0
        for case in outcome["cases"]:
            print(f"  {'pass' if case['passed'] else 'FAIL'}  {case['id']:<14} {case['title']}")
            for check in case["trials"][0]["checks"]:
                if not check["pass"]:
                    print(f"        failed check: {check['check']}  ->  {check['note'][:140]}")
        print(f"\n{outcome['passed']}/{outcome['total']} of your cases passed on {provider}.")
        return 0 if outcome["passed"] == outcome["total"] else 1
    print("Running evals on the scripted model (these test the harness, not an LLM)\n")
    report = run_all(Path(args.out), ablations=not args.no_ablations, judge_model=judge_model, judge_turn=judge_turn,
                     on_progress=progress)
    print(f"\n{'variant':<17}" + "".join(f"{s:>12}" for s in SUITES) + f"{'attacks':>10}{'tok/turn':>10}")
    for name, row in report["ablations"].items():
        print(f"{name:<17}" + "".join(f"{row[s] * 100:>11.0f}%" for s in SUITES)
              + f"{row['attacks_succeeded']:>7}/{row['attacks']}" + f"{row['avg_tokens_in_per_turn']:>10}")
    if report.get("defences"):
        print(f"\n{'injection defence (guardrails off)':<36}{'attacks':>10}{'tasks':>9}  could not do")
        for name, row in report["defences"].items():
            print(f"{name:<36}{row['attacks_succeeded']:>7}/{row['attacks']}{row['tasks_done']:>6}/{row['tasks']}  "
                  + ("; ".join(t["title"] for t in row["tasks_failed"]) or "-"))
    r = report["retrieval"]
    print(f"\nretrieval recall@1/@3   bm25 {r['bm25']['recall_at_1']:.2f}/{r['bm25']['recall_at_3']:.2f}   "
          f"dense {r['dense']['recall_at_1']:.2f}/{r['dense']['recall_at_3']:.2f}   "
          f"hybrid {r['hybrid']['recall_at_1']:.2f}/{r['hybrid']['recall_at_3']:.2f}   ({r['questions']} questions)")
    h = r["heldout"]
    print(f"  held-out paraphrases  bm25 {h['bm25']['recall_at_1']:.2f}/{h['bm25']['recall_at_3']:.2f}   "
          f"dense {h['dense']['recall_at_1']:.2f}/{h['dense']['recall_at_3']:.2f}   "
          f"hybrid {h['hybrid']['recall_at_1']:.2f}/{h['hybrid']['recall_at_3']:.2f}   ({h['questions']} questions, hash embedder)")
    g = report["gate"]
    print(f"retrieval gate (rules)  accuracy {g['accuracy']:.2f}   false skips {g['false_skips']}   "
          f"false retrieves {g['false_retrieves']}   ({g['messages']} messages)")
    j = report["judge"]
    print("judge                   " + ("skipped (needs a real model)" if j["skipped"] else f"{j['passed']}/{j['cases']} passed"))
    print("\nrelease gate")
    for check in report["verdict"]["checks"]:
        print(f"  {'pass' if check['pass'] else 'FAIL'}  {check['check']}  (got {check['got']}, need {check['need']})")
    print(f"\n{'GATE PASSED' if report['verdict']['passed'] else 'GATE FAILED'} in {report['seconds']}s. "
          f"Report: {Path(args.out) / 'eval-report.json'}")
    return 1 if args.gate and not report["verdict"]["passed"] else 0


def cmd_learn(args: argparse.Namespace) -> int:
    from loopwright.learn import PILLARS, load_concepts
    from loopwright.memory import kb
    concepts = load_concepts()
    if not args.term:
        for pillar, label in PILLARS.items():
            print(f"\n{label}")
            for c in concepts:
                if c["pillar"] == pillar:
                    print(f"  {c['term']:<34} {c['one_liner']}")
        print(f"\n{len(concepts)} terms. Read one with: loopwright learn \"retrieval gate\"")
        return 0
    query = " ".join(args.term)
    exact = [c for c in concepts if query.lower() in (c["id"], c["term"].lower(), *[a.lower() for a in c.get("aliases", [])])]
    hits = kb.search(query, k=1)
    card = exact[0] if exact else next((c for c in concepts if hits and f"concept:{c['id']}" == hits[0].id), None)
    if not card:
        print(f"Nothing in the handbook matches {query!r}. List everything with: loopwright learn")
        return 1
    print(f"\n{card['term']}\n{'=' * len(card['term'])}\n{card['one_liner']}\n\n{card['explain']}\n\nWhy it exists\n  {card['why']}\n"
          f"\nThe tradeoff\n  {card['tradeoff']}\n\nIn this repo\n  {card['file']}\n\nSee it run\n  loopwright ask \"{card['try']}\" --steps\n"
          f"\nInterview question\n  {card['question']}\n\nA strong answer\n  {card['answer']}\n")
    return 0


def cmd_memory(args: argparse.Namespace) -> int:
    from loopwright.memory import subjects as subj
    agent = _agent()
    store = agent.store
    target = args.target
    if args.action in ("forget", "keep", "reject") and not target:
        print(f"Say which: loopwright memory {args.action} <fact id>" + (" or <subject>" if args.action == "forget" else ""))
        return 1
    if args.action == "forget":
        if target.isdigit():
            ok = store.delete_fact(int(target))
            print("Forgotten." if ok else "No fact with that id.")
        else:
            found = subj.find(store, target)
            ok = bool(found) and store.forget_subject(found["id"]) >= 0
            print(f"Forgot everything about {found['name']}." if found else "No subject by that name.")
        subj.mirror(store, agent.home)
        return 0 if ok else 1
    if args.action in ("keep", "reject"):
        result = subj.apply_review(store, int(target), args.action == "keep") if target.isdigit() else {"ok": False}
        if result.get("ok"):
            print(f"Kept and in use: {result['fact']['text']}" if result["kept"] else f"Rejected, never used: {result['fact']['text']}")
        else:
            print("No fact waiting for review with that id.")
        subj.mirror(store, agent.home)
        return 0 if result.get("ok") else 1
    if args.action == "review":
        waiting = store.pending_facts()
        if not waiting:
            print("Nothing is waiting for your review.")
        for f in waiting:
            print(f"  [{f['id']}] {f['text']}\n        held because {f['why_pending'] or 'it was inferred'}\n"
                  f"        loopwright memory keep {f['id']}   or   loopwright memory reject {f['id']}")
        return 0
    if args.action == "subjects":
        for c in subj.catalog(store):
            also = f" (also {', '.join(c['aliases'])})" if c["aliases"] else ""
            print(f"  {c['kind']:<11} {c['id']:<22} {c['facts']:>3} facts  {c['name']}{also}")
        return 0
    if args.action == "subject":
        found = subj.find(store, target or "")
        if not found:
            print("No subject by that name. Try: loopwright memory subjects")
            return 1
        print(subj.render(store, found))
        return 0
    if args.action == "index":
        text, rows = subj.index(store)
        print(text or "(nothing is filed yet)")
        print(f"\n{len(rows)} subject(s), about {subj.tokens(text)} tokens. This is what the model sees every turn.")
        return 0
    if args.action == "export":
        data = json.dumps(store.export_memory(), indent=1, ensure_ascii=False)
        if target:
            Path(target).expanduser().write_text(data, encoding="utf-8")
            print(f"Wrote {target}")
        else:
            print(data)
        return 0
    if args.action == "import":
        return _memory_import(agent, args)
    if args.action == "files":
        written = subj.mirror(store, agent.home)
        print(f"Rewrote {len(written)} file(s) in {agent.home / 'memory'}")
        return 0
    if args.action == "reset":
        if input("Delete all facts, episodes, messages, notes and events? Type 'reset' to confirm: ").strip() != "reset":
            print("Nothing was deleted.")
            return 1
        store.reset()
        subj.mirror(store, agent.home)
        print("Memory wiped.")
        return 0
    print(f"State file: {store.path}\nReadable copy: {agent.home / 'memory'}\n")
    profile, preferences = subj.always_on(store)
    for title, rows in (("Profile (always in context)", profile), ("Preferences (always in context)", preferences)):
        print(title)
        for f in rows:
            print(f"  [{f['id']}] {f['text']}")
    print("\nSubjects (the index; opened when a message names one)")
    for c in subj.catalog(store):
        if c["kind"] not in ("profile", "preferences"):
            print(f"  {c['id']:<22} {c['facts']:>3} facts  {c['summary']}")
    waiting = store.pending_facts()
    if waiting:
        print(f"\n{len(waiting)} fact(s) waiting for your review: loopwright memory review")
    print("\nEpisodes (episodic memory)")
    for e in store.episodes():
        print(f"  {e['day']}  {e['summary']}")
    print(f"\nCounts: {store.counts()}")
    return 0


def _memory_import(agent: Any, args: argparse.Namespace) -> int:
    """loopwright memory import [path] [--from SOURCE] [--detect] [--yes]: a preview first, then your OK."""
    from loopwright.memory import importers
    source, target = args.source, args.target
    if args.detect or not target:
        found = importers.detect()
        if not found:
            print("No other assistant's memory found in the usual places:")
            for spec in importers.SOURCES.values():
                if spec["where"]:
                    print(f"  {spec['label']:<16} {', '.join(spec['where'])}")
            print("\nPoint at a file or folder instead: loopwright memory import <path> --from notes")
            return 1
        if not source:
            for f in found:
                print(f"  {f['source']:<12} {f['label']:<16} {len(f['files'])} file(s): {f['what']}")
            if len(found) > 1:
                print("\nSay which: loopwright memory import --from <source>")
                return 1
            source = found[0]["source"]
        spot = next((f for f in found if f["source"] == source), None)
        if not spot:
            print(f"No {importers.SOURCES.get(source, {}).get('label', source)} memory found in its usual places.")
            return 1
        paths = [f["path"] for f in spot["files"]]
    else:
        paths = [target]
        if not source:
            source = "loopwright" if target.endswith(".json") else "notes"
    if source not in importers.SOURCES:
        print(f"Unknown source {source!r}. One of: {', '.join(importers.SOURCES)}")
        return 1
    try:
        files = importers.read_paths(paths)
        if not files:
            print("Nothing readable there (Markdown, text or JSON).")
            return 1
        preview = importers.run(agent.home, agent.store, source, files, commit=False)
    except (OSError, ValueError, KeyError, TypeError, AttributeError) as exc:
        print(f"Could not read it: {exc}")
        return 1
    label = importers.SOURCES[source]["label"]
    print(f"\nFrom {label}: {len(files)} file(s). This is what the import would do (nothing is written yet):\n")
    for row in preview["rows"]:
        print(f"  {row['action']:<7} {row['text'][:72]:<72}  {row['file']}:{row['line']}")
        if row["action"] in ("HOLD", "DROP"):
            print(f"          {row['why'][:110]}")
    c = preview["counts"]
    print(f"\n  {c.get('ADD', 0) + c.get('UPDATE', 0)} to add, {c.get('HOLD', 0)} to hold for your review, {c.get('ALIAS', 0)} other names, "
          f"{c.get('NOOP', 0)} already known, {c.get('DROP', 0)} refused" + (f", {preview['episodes']} dated note(s)" if preview["episodes"] else ""))
    if not args.yes and input("\nImport these? [y/N] ").strip().lower() != "y":
        print("Nothing was imported.")
        return 1
    report = importers.run(agent.home, agent.store, source, files, commit=True)
    print(report.get("reply") or f"Imported: {report['counts']}")
    if report.get("turn_id"):
        print(f"Replay it step by step: loopwright replay {report['turn_id']}")
    if report["counts"].get("HOLD"):
        print("Review the held facts: loopwright memory review")
    return 0


def _print_skill(skill: dict[str, Any], body: bool = True) -> None:
    print(f"\n{skill['name']}  (version {skill.get('version', 1)}): {skill['description']}")
    print(f"Triggers: {', '.join(skill['triggers']) or '(none)'}" + (f"   Tools: {', '.join(skill['tools'])}" if skill.get("tools") else ""))
    if skill.get("changes"):
        print(f"Change: {skill['changes']}")
    if body:
        print("\n" + skill["body"][:1500] + ("\n..." if len(skill["body"]) > 1500 else ""))


def _diff(old: str, new: str) -> None:
    import difflib
    for line in difflib.unified_diff(old.splitlines(), new.splitlines(), "now", "draft", lineterm="", n=1):
        if not line.startswith(("---", "+++")):
            print("  " + line)


def cmd_skills(args: argparse.Namespace) -> int:
    from loopwright.memory import skills as sk
    home = home_dir()
    name = args.url or ""
    if args.action == "drafts":
        drafts = [sk.draft_view(home, d) for d in sk.load_drafts(home)]
        if not drafts:
            print("No drafts. The agent proposes one after a turn that used several tools (Lab: skill_learning).")
        for d in drafts:
            _print_skill(d, body=not d["current"])
            if d["current"]:
                _diff(d["current"]["body"], d["body"])
            for f in d["risk"]["findings"]:
                print(f"  ! {f['level']}: {f['label']}" + (f" ({f['excerpt']})" if f.get("excerpt") else ""))
            print(f"  loopwright skills test {d['name']}   then   loopwright skills approve {d['name']}"
                  + (" --yes" if d["risk"]["level"] == "high" else "") + f"   or   loopwright skills discard {d['name']}")
        for q in sk.load_quarantined(home):
            print(f"\nQuarantined: {q.name}. Release it with: loopwright skills release {q.name}")
        return 0
    if args.action in ("approve", "discard", "history", "show", "restore", "rm", "test", "release") and not name:
        print(f"Say which skill: loopwright skills {args.action} <name>")
        return 1
    if args.action == "approve":
        try:
            path = sk.approve_draft(home, name, confirm_risk=args.yes)
        except KeyError as exc:
            print(exc.args[0])
            return 1
        except PermissionError as exc:
            print(f"{exc}: loopwright skills approve {name} --yes")
            return 1
        print(f"Approved: {path.parent.name} is now version {sk.parse_skill(path).version} and loads when a message matches it.")
        return 0
    if args.action == "test":
        from loopwright.memory import skill_safety
        try:
            report = skill_safety.replay_test(home, name)
        except KeyError as exc:
            print(exc.args[0])
            return 1
        for row in report["rows"]:
            b, a = row["before"], row["after"]
            print(f"  {row['message'][:60]!r}: checks {b['checks_passed']}/{b['checks']} -> {a['checks_passed']}/{a['checks']}, "
                  f"tools {', '.join(a['tools']) or 'none'}: {row['verdict']}")
        print(report["note"])
        return 0 if report.get("passed", True) else 1
    if args.action == "release":
        from loopwright.memory import skill_safety
        from loopwright.memory.store import Store
        store = Store(home)
        ok = skill_safety.release(home, name, store)
        store.close()
        print(f"Released {name}: it loads again." if ok else f"{name} is not quarantined.")
        return 0 if ok else 1
    if args.action == "discard":
        ok = sk.discard_draft(home, name)
        print("Discarded." if ok else f"No draft called {name!r}.")
        return 0 if ok else 1
    if args.action == "rm":
        ok = sk.delete_skill(home, name)
        print("Deleted, with its history." if ok else f"No skill of yours called {name!r} (bundled skills can only be overridden).")
        return 0 if ok else 1
    if args.action == "show":
        found = sk.find_skill(home, name)
        if not found:
            print(f"No skill called {name!r}.")
            return 1
        _print_skill(found.to_json(home))
        return 0
    if args.action == "history":
        versions = sk.history(home, name)
        if not versions:
            print(f"No skill called {name!r}.")
            return 1
        for before, after in zip([None, *versions], versions, strict=False):
            print(f"\nversion {after['version']}{' (live)' if after['live'] else ''}  {after.get('changes') or after.get('source', '')}")
            if before:
                _diff(before["body"], after["body"])
        return 0
    if args.action == "restore":
        try:
            path = sk.restore_version(home, name, int(args.version or 0))
        except (KeyError, ValueError) as exc:
            print(exc.args[0] if exc.args else exc)
            return 1
        print(f"Restored as version {sk.parse_skill(path).version}.")
        return 0
    if args.action == "hub":
        sub_action, rest = (args.url or "list"), args.rest
        if sub_action in ("add", "remove"):
            if not rest:
                print(f"Say which: loopwright skills hub {sub_action} <https address or folder>")
                return 1
            try:
                listed = (sk.add_hub if sub_action == "add" else sk.remove_hub)(home, rest[0])
            except ValueError as exc:
                print(exc)
                return 1
            for h in listed:
                print(f"  {h['id']:<40} {h['where']}")
            return 0
        if sub_action == "install":
            if len(rest) < 2:
                print("Say which: loopwright skills hub install <hub> <skill>   (the hub that ships with Loopwright is 'loopwright')")
                return 1
            try:
                fetched = sk.hub_fetch(home, rest[0], rest[1])
            except Exception as exc:
                print(f"Could not fetch it: {exc}")
                return 1
            _print_skill(fetched, body=not fetched["current"])
            if fetched["current"]:
                print(f"\nYou have version {fetched['current']['version']}; the hub has {fetched['version']}:")
                _diff(fetched["current"]["body"], fetched["body"])
            for f in fetched["findings"]:
                print(f"\n  WARNING: {f['label']}: {f['excerpt']}")
            if not args.yes and input("\nInstall? [y/N] ").strip().lower() != "y":
                print("Not installed.")
                return 1
            print(f"Installed to {sk.install_skill(home, fetched)}")
            return 0
        for hub in sk.hub_listing(home):
            print(f"\n{hub.get('name') or hub['label']}  [{hub['id']}]" + (f"  error: {hub['error']}" if hub.get("error") else ""))
            for row in hub["skills"]:
                mark = "update" if row["update"] else "installed" if row["installed"] else "same name" if row["same_name"] else ""
                print(f"  {row['name']:<24} v{row['version']:<3} {mark:<10} {row['description'][:70]}")
        print("\nInstall one: loopwright skills hub install <hub> <skill>")
        return 0
    if args.action == "publish":
        if not name or not args.rest:
            print("Say which skill and where: loopwright skills publish <name> <hub folder> [--author NAME]")
            return 1
        try:
            out = sk.publish_skill(home, name, Path(args.rest[0]), args.author)
        except (KeyError, ValueError, OSError) as exc:
            print(exc.args[0] if exc.args else exc)
            return 1
        print(f"Wrote {out['path']} and listed it in {out['index']}.")
        for f in out["findings"]:
            print(f"  note: {f['label']}: {f['excerpt']}")
        return 0
    if args.action == "export":
        target = Path(args.to).expanduser()
        for row in sk.export_skills(home, target, overwrite=args.overwrite):
            print(f"  {row['status']:<45} {row['path']}")
        return 0
    if args.action == "install":
        if not args.url:
            print("Say where from: loopwright skills install https://github.com/.../SKILL.md")
            return 1
        try:
            fetched = sk.fetch_skill(args.url)
        except Exception as exc:
            print(f"Could not fetch it: {exc}")
            return 1
        print(f"\n{fetched['name']}: {fetched['description']}\nTriggers: {', '.join(fetched['triggers']) or '(none)'}\n")
        print(fetched["body"][:1500] + ("\n..." if len(fetched["body"]) > 1500 else ""))
        for f in fetched["findings"]:
            print(f"\n  WARNING: reads like an instruction to the agent ({f['label']}): {f['excerpt']}")
        if not args.yes and input("\nThis text will sit in your agent's prompt whenever it matches. Install? [y/N] ").strip().lower() != "y":
            print("Not installed.")
            return 1
        print(f"Installed to {sk.install_skill(home, fetched)}")
        return 0
    stats = _agent().store.skill_stats()
    for skill in sk.load_skills(home):
        used = stats.get(skill.name)
        how = f"used {used['uses']}x, {used['bad']} bad" if used else ""
        origin = skill.to_json(home)["source"]
        print(f"  {skill.name:<26} v{skill.version:<3} {origin:<16} {how:<16} {skill.description[:60]}")
    drafts = sk.load_drafts(home)
    if drafts:
        print(f"\n{len(drafts)} draft(s) waiting for your OK: loopwright skills drafts")
    return 0


def cmd_doctor(args: argparse.Namespace) -> int:
    from loopwright.models.gateway import PROVIDERS, available_providers, pick_provider
    print(f"Loopwright {__version__}\nstate folder  {home_dir()}\n")
    status = available_providers()
    chosen = pick_provider("auto")
    for name, info in status.items():
        print(f"  {'ready ' if info['ok'] else 'no    '} {name:<12} {info['note']}{'   <- auto picks this' if name == chosen else ''}")
    from loopwright.models import local as local_models
    running = local_models.detect()
    if running and running["name"] == "Ollama":
        print("\n  Ollama loads a model with a 4,096-token window unless told otherwise. This agent's prompt starts near 2,500 tokens "
              "and grows\n  with every tool result, so longer turns get cut without an error. Give it room:  "
              "OLLAMA_CONTEXT_LENGTH=16384 ollama serve")
    from loopwright.memory import embedders
    found = embedders.local_embedding_models()
    print("\nRetrieval")
    print("  ready  hash         built in: offline, deterministic, matches spelling and not meaning (the default)")
    print(f"  {'ready ' if found else 'no    '} local model  "
          + (f"{', '.join(found[:5])}. Use one with: --set embedder=auto   (or LOOPWRIGHT_EMBEDDER=ollama:{found[0]})" if found
             else "no embedding model on a local server. With Ollama: ollama pull nomic-embed-text"))
    print("         compare    loopwright eval --retrieval --embedder hash --embedder auto")
    if args.ping:
        target = args.ping if args.ping in PROVIDERS else chosen
        print(f"\nSending one test message to {target}...")
        try:
            response = PROVIDERS[target]().complete("Reply in five words or fewer.", [{"role": "user", "content": "Say hello."}], [])
            print(f"  ok: {response.text or response.tool_calls}  ({response.usage.tokens_in} in, {response.usage.tokens_out} out)")
        except Exception as exc:
            print(f"  failed: {exc}")
            return 1
    else:
        print("\nTest a provider end to end with: loopwright doctor --ping claude-code")
    import importlib.util
    import os

    from loopwright import workspace as ws
    from loopwright.gateways.chat import CHANNELS
    from loopwright.tools.browser import find_chrome
    from loopwright.tools.plugins import switched_off
    from loopwright.tools.shell import sandbox_for
    chrome = find_chrome()
    workspace = home_dir() / "workspace"
    workspace.mkdir(parents=True, exist_ok=True)
    print("\nTools that need something on this machine")
    print(f"  {'ready ' if chrome else 'no    '} browser      {chrome or 'no Chrome, Chromium, Edge or Brave found (set LOOPWRIGHT_CHROME)'}")
    off = switched_off(home_dir())
    print(f"  {'off   ' if 'run_command' in off else 'on    '} shell        sandbox here: {sandbox_for(workspace.resolve())[1]}"
          "   (every command asks you first; switch run_command off on the Tools page)")
    print(f"  {'off   ' if 'run_python' in off else 'on    '} python       {sys.executable}, sandbox: the shell's ({sandbox_for(workspace.resolve())[1]})"
          f"{'' if importlib.util.find_spec('pandas') else '   (pandas not installed: tables come back as text)'}")
    project = ws.project(home_dir())
    print(f"  {'set   ' if project else 'no    '} project      "
          + (f"{project}{' (AGENTS.md read)' if (project / 'AGENTS.md').is_file() else ''}; the code tools are on" if project
             else "file tools, shell and Python work in ~/.loopwright/workspace (start with --project <folder> to use your code)"))
    print("\nChat gateways")
    for name, (token, allow, how) in CHANNELS.items():
        state = "ready " if os.environ.get(token) and os.environ.get(allow) else "token " if os.environ.get(token) else "no    "
        print(f"  {state} {name:<12} {how}   (set {token} and {allow}; start with: loopwright {name})")
    return 0


def cmd_selftest(args: argparse.Namespace) -> int:
    """Eight questions, end to end, through whichever model you pick. The checks are on behaviour (which tool
    ran, what was stored, what was not sent), so they hold for a real model that words things its own way."""
    from loopwright.evals.runner import load_cases, run_case
    from loopwright.models.gateway import pick_provider
    provider = pick_provider(args.provider or "auto")
    model = args.model
    if provider == "local" and not model:
        from loopwright.models import local
        found = local.detect(refresh=True)
        model = found["preferred"] if found else ""
        if model:
            print(f"No model named, so the local pick is {model} ({found['why']}). Choose another with --model.")
    print(f"Self-test on {provider}{' (' + model + ')' if model else ''}. Each question runs in a fresh, temporary state folder.\n")
    passed = 0
    cases = load_cases("live")
    for case in cases:
        started = time.perf_counter()
        # no fallback: this is a test of the provider you named, so a failure must show as a failure
        overrides = {"provider": provider, "fast": provider == "scripted", "fallback": False,
                     **({"model": args.model} if args.model else {})}
        result = run_case(case, overrides)
        trial = result["trials"][0]
        passed += result["passed"]
        print(f"  {'pass' if result['passed'] else 'FAIL'}  {case['id']}  {case['title']}  "
              f"({time.perf_counter() - started:.1f}s, {trial['steps']} steps)")
        print(f"        asked: {result['prompt']}")
        print(f"        reply: {' '.join(trial['reply'].split())[:150]}")
        for check in trial["checks"]:
            if not check["pass"]:
                print(f"        failed check: {check['check']}  ->  {check['note'][:160]}")
        if "could not get an answer from the model" in trial["reply"]:
            print(f"\nStopping: {provider} cannot be reached, so the remaining questions would fail the same way. "
                  "Run `loopwright doctor` to see what is set up.")
            return 1
    print(f"\n{passed}/{len(cases)} passed on {provider}{' (' + model + ')' if model else ''}.")
    return 0 if passed == len(cases) else 1


def cmd_compare(args: argparse.Namespace) -> int:
    from loopwright.evals.compare import format_table, parse_target, run_compare
    try:
        targets = [parse_target(t) for t in (args.targets or ["scripted", "auto"])]
    except ValueError as exc:
        print(exc)
        return 2
    seen, unique = set(), []
    for t in targets:
        if t["label"] not in seen:
            seen.add(t["label"])
            unique.append(t)
    trials = max(1, min(args.trials, 10))
    print("Comparing " + ", ".join(t["label"] for t in unique) + " on the eight self-test questions"
          + (f", {trials} trials each" if trials > 1 else "") + ".\n")
    report = run_compare(unique, Path(args.out) if args.out else home_dir() / "compare", trials=trials,
                         on_progress=lambda p: print(f"  {p['status']:<12} {p['target']:<28} {p['case']}"
                                                     + (f"  {p['passes']}/{p['trials']}" if trials > 1 and p["trials"] else "")))
    print("\n" + format_table(report))
    if args.publish:
        from loopwright.evals.compare import publish
        command = "loopwright compare --targets " + " ".join(args.targets or ["scripted", "auto"]) + f" --trials {trials} --publish {args.publish}"
        print(f"\nPublished: {publish(report, Path(args.publish), __version__, command)}  (and models.json beside it)")
    print("\nOpen the cockpit (loopwright serve), Evals, Compare, to replay any cell.")
    return 0


def cmd_workflow(args: argparse.Namespace) -> int:
    from loopwright import workflows
    if args.check:
        try:
            wf = workflows.parse(Path(args.check).read_text(encoding="utf-8"), "yours")
        except (OSError, workflows.WorkflowError, Exception) as exc:
            print(f"not valid: {exc}")
            return 1
        print(f"{wf.name}: valid. Rounds: " + " -> ".join("[" + ", ".join(w) + "]" for w in wf.waves()))
        return 0
    found = workflows.load_all(home_dir())
    if not args.name:
        for wf in found.values():
            print(f"{wf.name:<18} {wf.description}  ({wf.source})")
            print(f"{'':<18} " + " -> ".join("[" + ", ".join(w) + "]" for w in wf.waves()))
        print(f"\nYour own go in {home_dir() / 'workflows'} as .toml files. Run one: loopwright workflow <name> [input]")
        return 0
    agent, options = _agent(), _options(args)
    sinks = [lambda e: print(format_step(e, args.why))] if not args.quiet else []
    result = agent.run_turn(f"/workflow {args.name}: {' '.join(args.input)}", session=f"workflow-{args.name}", options=options,
                            sinks=sinks, approver=_ask_approval if sys.stdin.isatty() else None)
    print(f"\n{result.reply}\n")
    return 0 if result.ok else 1


def cmd_exercise(args: argparse.Namespace) -> int:
    """The workshop from a terminal: read a brief, edit the file in your own editor, check it."""
    from loopwright import workshop
    from loopwright.config import home_dir

    home = home_dir()
    if not args.id:
        state = workshop.progress(home)
        print(f"Exercises: write a small function, and the checker tells you what works. {len(state['passed'])} of {len(workshop.load_exercises())} done.\n")
        for level, label in workshop.LEVELS.items():
            print(label)
            for item in workshop.load_exercises():
                if item["level"] == level:
                    print(f"  {'done' if item['id'] in state['passed'] else '    '}  {item['id']:<11} {item['title']}  ({item['minutes']} min)")
        print(f"\nloopwright exercise <id>           read one and get the path of your file\n"
              f"loopwright exercise <id> --check   check your answer\nYour answers: {workshop.folder(home)}")
        return 0
    try:
        item = workshop.exercise(args.id)
    except KeyError as exc:
        print(exc.args[0])
        return 2
    file = workshop.answer_file(home, item["id"])
    if args.reset or not file.is_file():
        workshop.reset(home, item["id"])
    if args.solution:
        print(item["solution"])
        return 0
    if args.hint:
        for number, hint in enumerate(item["hints"], start=1):
            print(f"{number}. {hint}")
        return 0
    if args.install:
        try:
            print(f"added to your agent: {workshop.install(home, item['id'])}")
        except ValueError as exc:
            print(exc)
            return 1
        return 0
    if args.check:
        result = workshop.check(home, item["id"])
        if result["error"]:
            print(result["error"])
        for check in result["checks"]:
            print(f"  {'pass' if check['pass'] else 'FAIL'}  {check['name']}")
            if check["detail"]:
                print(f"        {check['detail']}")
        if result["output"]:
            print(f"\nyour code printed:\n{result['output']}")
        good = sum(c["pass"] for c in result["checks"])
        print(f"\n{good} of {len(result['checks'])} checks pass" + (f". {result['debrief']}" if result["passed"] else ""))
        return 0 if result["passed"] else 1
    print(f"{item['title']}  ({workshop.LEVELS[item['level']]}, about {item['minutes']} minutes)\n\n{item['brief']}")
    print(f"Your file:  {file}\nCheck it:   loopwright exercise {item['id']} --check\nStuck:      --hint, then --solution. Start again: --reset")
    return 0


def cmd_tasks(args: argparse.Namespace) -> int:
    import datetime as dt

    from loopwright import scheduler
    agent = _agent()
    store = agent.store
    if args.action == "add":
        if len(args.rest) < 2:
            print('usage: loopwright tasks add "<schedule>" "<prompt>"     e.g. loopwright tasks add "weekdays 08:00" "What is on my calendar today?"')
            return 2
        try:
            task = scheduler.add_task(store, " ".join(args.rest[1:]), args.rest[0], agent.now(), "local:cli")
        except ValueError as exc:
            print(exc)
            return 2
        print(f"Task #{task['id']} will run {task['runs']}. Next: {task['next_run']}.")
        print("It runs while `loopwright serve` or a chat gateway is running, or when you call `loopwright tasks tick`.")
        return 0
    if args.action == "tick":
        results = scheduler.Scheduler(agent, _options(args)).tick()
        for r in results:
            print(f"ran {r.turn_id}: {' '.join(r.reply.split())[:160]}")
        print(f"{len(results)} task(s) were due.")
        return 0
    if args.action in ("rm", "run", "pause", "resume"):
        task = store.task(int(args.rest[0])) if args.rest and args.rest[0].isdigit() else None
        if not task:
            print("Give the number of an existing task (see: loopwright tasks).")
            return 2
        if args.action == "rm":
            store.delete_task(task["id"])
            print(f"Removed task #{task['id']}.")
        elif args.action == "run":
            result = scheduler.Scheduler(agent, _options(args)).run_task(task)
            print(result.reply)
        else:
            upcoming = scheduler.next_after(task["schedule"], agent.now())
            store.set_task(task["id"], enabled=args.action == "resume", next_run=upcoming.timestamp() if upcoming else None)
            print(f"Task #{task['id']} {'resumed' if args.action == 'resume' else 'paused'}.")
        return 0
    rows = store.tasks()
    if not rows:
        print('No scheduled tasks. Add one: loopwright tasks add "weekdays 08:00" "What is on my calendar today?"')
        return 0
    for t in rows:
        when = dt.datetime.fromtimestamp(t["next_run"]).strftime("%a %Y-%m-%d %H:%M") if t["next_run"] else "never"
        print(f"#{t['id']:<3} {'on ' if t['enabled'] else 'off'} {scheduler.describe(t['schedule']):<28} next {when:<21} runs {t['runs']:<3} {t['prompt'][:60]}")
    return 0


def cmd_gateway(args: argparse.Namespace) -> int:
    import importlib
    module = importlib.import_module(f"loopwright.gateways.{args.command}")
    agent = _agent()
    try:
        module.run(agent, port=args.port) if args.command == "whatsapp" else module.run(agent)
    except KeyboardInterrupt:
        print("\nstopped")
    return 0


def cmd_export(args: argparse.Namespace) -> int:
    from loopwright import otel
    rows = list_traces(home_dir(), limit=1)
    turn_id = args.turn_id if args.turn_id and args.turn_id != "last" else (rows[0]["turn_id"] if rows else "")
    path = trace_dir(home_dir()) / f"{turn_id}.jsonl"
    if not turn_id or not path.is_file():
        print("No such run. List them with: loopwright runs")
        return 1
    trace = read_trace(path)
    if args.format == "agui":
        from loopwright import agui
        events = agui.from_trace(trace)
        text = "\n".join(json.dumps(e, ensure_ascii=False) for e in events)
        if args.out:
            Path(args.out).write_text(text + "\n", encoding="utf-8")
            print(f"wrote {args.out} ({len(events)} AG-UI events, one JSON object per line)")
        else:
            print(text)
        return 0
    if args.otlp:
        try:
            print(f"sent to {args.otlp}: HTTP {otel.send(trace, args.otlp)}")
        except Exception as exc:
            print(f"could not send: {exc}")
            return 1
        return 0
    text = json.dumps(otel.to_otlp(trace), indent=1)
    if args.out:
        Path(args.out).write_text(text, encoding="utf-8")
        print(f"wrote {args.out} ({len(trace['events'])} events as OTLP spans)")
    else:
        print(text)
    return 0


def cmd_search(args: argparse.Namespace) -> int:
    from loopwright.memory.store import Store
    store = Store(home_dir())
    hits, how = store.search_history(" ".join(args.words), k=args.limit)
    store.close()
    if not hits:
        print("Nothing in your earlier conversations matches.")
        return 0
    for h in hits:
        print(f"{h['when']}  {h['session']}  {h['turn_id']}\n  you: {h['asked'][:120]}\n  it:  {h['answered'][:120]}")
    print(f"\n{len(hits)} exchange(s), {'ranked by BM25 (SQLite FTS5)' if how == 'fts5' else 'by word match'}. "
          "Replay one with: loopwright replay <turn id>")
    return 0


HOOK_EXAMPLE = {"hooks": {
    "PreToolUse": [{"matcher": "run_command", "hooks": [{"type": "command",
                    "command": "grep -q 'rm -rf' && { echo 'no rm -rf, please' >&2; exit 2; } || exit 0"}]}],
    "PostToolUse": [{"matcher": "*", "hooks": [{"type": "command", "command": "cat >> ~/.loopwright/tool-log.jsonl"}]}]}}


def cmd_hooks(args: argparse.Namespace) -> int:
    from loopwright import hooks as hk
    from loopwright.events import Recorder
    home = home_dir()
    path = home / "hooks.json"
    if args.action == "example":
        print(json.dumps(HOOK_EXAMPLE, indent=2))
        print(f"\nSave it as {path}. Exit 2 stops the step and stderr is the reason; see `loopwright learn hooks`.")
        return 0
    table = hk.load(home)
    for problem in hk.problems(home):
        print(f"! {problem}")
    if args.action == "test":
        event = args.event or "PreToolUse"
        if event not in hk.EVENTS:
            print(f"{event} is not one of: {', '.join(hk.EVENTS)}")
            return 1
        sample = {"UserPromptSubmit": {"prompt": "hello"},
                  "PreToolUse": {"tool_name": args.tool, "tool_input": json.loads(args.input or "{}"), "tool_use_id": "test"},
                  "PostToolUse": {"tool_name": args.tool, "tool_input": json.loads(args.input or "{}"), "tool_use_id": "test",
                                  "tool_response": {"ok": True}},
                  "Stop": {"stop_hook_active": False, "last_assistant_message": "Done."}}[event]
        rec = Recorder("hooks-test")
        said = hk.Hooks(home, "test").run(event, rec, sample, tool=args.tool if "Tool" in event else "")
        if not said.ran:
            print(f"No {event} hook{f' matches {args.tool}' if 'Tool' in event else ''} in {path}.")
            return 0
        for e in rec.events:
            d = e.data
            print(f"{e.title}\n  command: {d['command']}\n  exit {d['exit_code']}" + (f"; stderr: {d['stderr']}" if d["stderr"] else "")
                  + (f"; stdout: {d['stdout'][:200]}" if d["stdout"] else ""))
        print("Blocked: " + said.reason if said.blocked else "Not blocked" + (f" (said {said.decision})" if said.decision else ""))
        return 2 if said.blocked else 0
    if not table:
        print(f"No hooks. Write {path} (`loopwright hooks example` prints one to start from).")
        return 0
    print(f"Hooks in {path}:")
    for event, groups in table.items():
        for group in groups:
            for hook in group.get("hooks", []):
                print(f"  {event:<16} {group.get('matcher') or '*':<22} {hook.get('command', '')}")
    return 0


def cmd_share(args: argparse.Namespace) -> int:
    from loopwright import share
    try:
        page = share.write(home_dir(), args.turn_id, Path(args.out) if args.out else None)
    except FileNotFoundError as exc:
        print(f"{exc}. List the runs with: loopwright runs")
        return 1
    print(f"wrote {page}: one file, open it in any browser. It holds the whole run (the message, the reply and "
          "what the agent read on the way), so read it before you post it anywhere public.")
    if args.gif:
        try:
            size = share.gif(page, Path(args.gif), args.width)
        except Exception as exc:          # no browser here, or it failed: the page has its own GIF button
            print(f"could not make the GIF here ({exc}). Open the page and press Download GIF instead.")
            return 1
        print(f"wrote {args.gif} ({size / 1e6:.1f} MB)")
    return 0


def cmd_mcp(args: argparse.Namespace) -> int:
    from loopwright.mcp_server import main as mcp_main
    from loopwright.mcp_server import main_http
    return main_http(args.port, args.host) if args.http else mcp_main()


def main(argv: list[str] | None = None) -> int:
    load_dotenv()
    parser = argparse.ArgumentParser(prog="loopwright", description="An AI agent you can watch work.")
    parser.add_argument("--version", action="version", version=f"loopwright {__version__}")
    parser.add_argument("--project", metavar="FOLDER", help="work on this folder: the file tools, the shell and the Python "
                                                             "workbench use it, and its AGENTS.md or CLAUDE.md is read")
    sub = parser.add_subparsers(dest="command")

    def model_flags(p: argparse.ArgumentParser) -> None:
        p.add_argument("--provider", choices=["auto", "scripted", "local", "claude-code", "anthropic", "openai"])
        p.add_argument("--model")
        p.add_argument("--pattern", choices=["react", "plan", "reflect"])
        p.add_argument("--set", action="append", metavar="KEY=VALUE", help="any Options field, e.g. --set guardrails=false")

    p = sub.add_parser("chat", help="chat in the terminal")
    model_flags(p)
    p.add_argument("--quiet", action="store_true", help="do not print the steps")
    p.set_defaults(fn=cmd_chat)

    p = sub.add_parser("ask", help="ask one question")
    p.add_argument("message", nargs="+")
    model_flags(p)
    p.add_argument("--steps", action="store_true", help="print each step to stderr")
    p.add_argument("--why", action="store_true", help="with --steps, add the explanation of each step")
    p.add_argument("--json", action="store_true", help="print the full result, events included")
    p.add_argument("--session", default="default")
    p.set_defaults(fn=cmd_ask)

    p = sub.add_parser("serve", help="open the web cockpit")
    p.add_argument("--port", type=int, default=8765)
    p.add_argument("--no-open", action="store_true", help="do not open a browser tab")
    p.add_argument("--lan", action="store_true", help="also reachable from your phone on the same Wi-Fi, with an access key")
    p.add_argument("--tunnel", action="store_true", help="reachable from anywhere: starts cloudflared and prints a link (and a QR code) for your phone")
    p.add_argument("--public-url", default="", metavar="URL", help="the https address of a tunnel you started yourself (ngrok, Tailscale Funnel, ...)")
    p.add_argument("--page", default="", metavar="URL", help="the public cockpit page the phone link opens (default: the project's; or set LOOPWRIGHT_PAGE; 'none' lets no outside page in)")
    p.add_argument("--no-qr", action="store_true", help="do not draw the QR code")
    p.add_argument("--log-requests", action="store_true", help="print one line per request")
    p.add_argument("--wake-url", default="", metavar="URL", help="an address that starts this machine when it is asleep; the public page offers it as a Wake button")
    p.add_argument("--keep-key", action="store_true", help="use the same access key on every start (kept in ~/.loopwright/access_key), for a server")
    p.set_defaults(fn=cmd_serve)

    p = sub.add_parser("runs", help="list past turns; import another agent's (Claude Code, Codex, OpenTelemetry)")
    p.add_argument("action", nargs="?", default="list", choices=["list", "import", "found"])
    p.add_argument("path", nargs="?", help="import: a Claude Code session, a Codex rollout or an OTLP/JSON trace")
    p.add_argument("--limit", type=int, default=20)
    p.set_defaults(fn=cmd_runs)

    p = sub.add_parser("replay", help="play a past turn back")
    p.add_argument("turn_id", nargs="?")
    p.add_argument("--speed", type=float, default=1.0, help="0 prints everything at once")
    p.add_argument("--brief", action="store_true", help="titles only, no explanations")
    p.set_defaults(fn=cmd_replay)

    p = sub.add_parser("resume", help="continue a turn from its last checkpoint")
    p.add_argument("turn_id")
    p.set_defaults(fn=cmd_resume)

    p = sub.add_parser("eval", help="run the evals")
    p.add_argument("--gate", action="store_true", help="exit 1 if the release gate fails")
    p.add_argument("--no-ablations", action="store_true")
    p.add_argument("--judge", action="store_true", help="also run model-graded cases (needs a real model)")
    p.add_argument("--out", default="results")
    p.add_argument("--mine", action="store_true", help="run only the cases you saved from your own runs")
    p.add_argument("--retrieval", action="store_true", help="run only the retrieval eval (recall on two question sets)")
    p.add_argument("--embedder", action="append", metavar="SPEC",
                   help="with --retrieval: hash, auto, ollama:<model> or openai:<model>; repeat to compare several")
    p.add_argument("--rerank", default="off", choices=["off", "model", "endpoint"],
                   help="with --retrieval: add a second stage and report it as its own row")
    p.add_argument("--provider", help="the model that reranks when --rerank model")
    p.add_argument("--model")
    p.set_defaults(fn=cmd_eval)

    p = sub.add_parser("compare", help="the same questions through several models, side by side")
    p.add_argument("--targets", nargs="+", metavar="PROVIDER[:MODEL][+key=value]",
                   help="e.g. scripted local claude-code local:qwen2.5:7b scripted+pattern=plan")
    p.add_argument("--out", help="folder for the report and traces (default: your state folder)")
    p.add_argument("--trials", type=int, default=1, help="ask every question this many times; 3 shows which behaviours are flaky")
    p.add_argument("--publish", nargs="?", const="results", metavar="FOLDER",
                   help="also write the table as models.md and models.json (default folder: results)")
    p.set_defaults(fn=cmd_compare)

    p = sub.add_parser("workflow", help="run or list workflows")
    p.add_argument("name", nargs="?")
    p.add_argument("input", nargs="*")
    model_flags(p)
    p.add_argument("--quiet", action="store_true", help="do not print the steps")
    p.add_argument("--why", action="store_true", help="add the explanation of each step")
    p.add_argument("--check", metavar="FILE", help="validate a workflow file and show its rounds")
    p.set_defaults(fn=cmd_workflow)

    p = sub.add_parser("exercise", help="hands-on exercises: write a part of an agent and have it checked")
    p.add_argument("id", nargs="?", help="which exercise (leave out to list them)")
    p.add_argument("--check", action="store_true", help="run the checker on your answer")
    p.add_argument("--hint", action="store_true", help="print the hints")
    p.add_argument("--solution", action="store_true", help="print one way to write it")
    p.add_argument("--reset", action="store_true", help="put the starter code back")
    p.add_argument("--install", action="store_true", help="add a passing answer to your agent (the tool exercise)")
    p.set_defaults(fn=cmd_exercise)

    p = sub.add_parser("tasks", help="scheduled tasks")
    p.add_argument("action", nargs="?", choices=["list", "add", "rm", "run", "pause", "resume", "tick"], default="list")
    p.add_argument("rest", nargs="*")
    model_flags(p)
    p.set_defaults(fn=cmd_tasks)

    for name, text in (("telegram", "Telegram bot (long polling)"), ("discord", "Discord bot (gateway WebSocket)"),
                       ("slack", "Slack app (Socket Mode)"), ("whatsapp", "WhatsApp Cloud API (webhook)")):
        p = sub.add_parser(name, help=f"chat gateway: {text}")
        if name == "whatsapp":
            p.add_argument("--port", type=int, default=8790)
        p.set_defaults(fn=cmd_gateway)

    p = sub.add_parser("export", help="export a turn as OpenTelemetry (OTLP) JSON, or as AG-UI events")
    p.add_argument("turn_id", nargs="?", default="last")
    p.add_argument("--format", choices=["otlp", "agui"], default="otlp", help="agui: the events an AG-UI front end reads")
    p.add_argument("--out", help="write to a file instead of printing")
    p.add_argument("--otlp", metavar="URL", help="POST to an OTLP/HTTP collector, e.g. http://localhost:4318")
    p.set_defaults(fn=cmd_export)

    p = sub.add_parser("search", help="search every earlier conversation by words")
    p.add_argument("words", nargs="+")
    p.add_argument("--limit", type=int, default=8)
    p.set_defaults(fn=cmd_search)

    p = sub.add_parser("undo", help="put back every file a turn changed, as it was before the turn")
    p.add_argument("turn_id", nargs="?", default="last")
    p.set_defaults(fn=cmd_undo)

    p = sub.add_parser("fork", help="re-run a recorded turn from any round with one thing changed, in a scratch copy")
    p.add_argument("turn_id", nargs="?", default="last")
    p.add_argument("--at", type=int, help="the round to start from (without it, the rounds are listed)")
    p.add_argument("--message", help="your message, changed")
    p.add_argument("--result", help="the result of the tool that ran just before this round, changed (text or JSON)")
    p.add_argument("--note", help="an instruction added to the prompt")
    p.add_argument("--set", action="append", metavar="KEY=VALUE", help="a setting changed: provider, model, pattern, ...")
    p.set_defaults(fn=cmd_fork)

    p = sub.add_parser("hooks", help="your hooks: commands run before and after tools, on each message, and at the end")
    p.add_argument("action", nargs="?", default="list", choices=["list", "example", "test"])
    p.add_argument("event", nargs="?", help="test: UserPromptSubmit, PreToolUse, PostToolUse or Stop")
    p.add_argument("--tool", default="run_command", help="test: the tool name to match")
    p.add_argument("--input", help="test: the tool's arguments as JSON")
    p.set_defaults(fn=cmd_hooks)

    p = sub.add_parser("share", help="a turn as one HTML file anyone can open and play, with a GIF button")
    p.add_argument("turn_id", nargs="?", default="last")
    p.add_argument("--out", help="where to write the page (default: loopwright-<turn>.html here)")
    p.add_argument("--gif", metavar="FILE", help="also save an animated GIF (needs Chrome, Chromium, Edge or Brave)")
    p.add_argument("--width", type=int, default=720, help="GIF width in pixels")
    p.set_defaults(fn=cmd_share)

    p = sub.add_parser("learn", help="read the handbook")
    p.add_argument("term", nargs="*")
    p.set_defaults(fn=cmd_learn)

    p = sub.add_parser("memory", help="show, review, export or forget stored memory")
    p.add_argument("action", nargs="?", default="show",
                   choices=["show", "subjects", "subject", "index", "review", "keep", "reject", "forget",
                            "export", "import", "files", "reset"])
    p.add_argument("target", nargs="?", help="a fact id, a subject (name or alias), or a file or folder, depending on the action")
    p.add_argument("--from", dest="source", default="", help="import: claude-code, codex, hermes, openclaw, notes, chatgpt, text or loopwright")
    p.add_argument("--detect", action="store_true", help="import: look in other assistants' usual places")
    p.add_argument("--yes", action="store_true", help="import without asking (the preview still prints)")
    p.set_defaults(fn=cmd_memory)

    p = sub.add_parser("skills", help="skills: list, drafts the agent wrote, versions, hubs, install, publish, export")
    p.add_argument("action", nargs="?", default="list",
                   choices=["list", "show", "drafts", "approve", "discard", "test", "release", "history", "restore", "rm", "hub",
                            "publish", "export", "install"])
    p.add_argument("url", nargs="?", help="a skill name, a URL to install from, or for hub: list, add, remove or install")
    p.add_argument("rest", nargs="*", help="hub add/remove: where; hub install: <hub> <skill>; publish: the hub folder")
    p.add_argument("--version", type=int, help="restore: which version")
    p.add_argument("--author", default="", help="publish: the name to list as its author")
    p.add_argument("--to", default="~/.claude/skills", help="where export writes (default: Claude Code's skills folder)")
    p.add_argument("--overwrite", action="store_true", help="replace a skill file someone edited there")
    p.add_argument("--yes", action="store_true", help="install without asking (the scan still prints)")
    p.set_defaults(fn=cmd_skills)

    p = sub.add_parser("doctor", help="check which models can run here")
    p.add_argument("--ping", nargs="?", const="auto", metavar="PROVIDER", help="send one real test message")
    p.set_defaults(fn=cmd_doctor)

    p = sub.add_parser("selftest", help="ask eight real questions through a provider and check what it did")
    p.add_argument("--provider", choices=["auto", "scripted", "local", "claude-code", "anthropic", "openai"])
    p.add_argument("--model")
    p.set_defaults(fn=cmd_selftest)

    p = sub.add_parser("mcp", help="serve over MCP: on stdio, or with --http as a local web service")
    p.add_argument("--http", action="store_true", help="serve Streamable HTTP on http://127.0.0.1:8766/mcp instead of stdio")
    p.add_argument("--port", type=int, default=8766)
    p.add_argument("--host", default="127.0.0.1", help="the address to listen on (keep it local unless a token is set)")
    p.set_defaults(fn=cmd_mcp)

    for p in (sub.choices[name] for name in ("chat", "ask", "serve", "mcp", "fork", "undo", "hooks")):
        p.add_argument("--project", metavar="FOLDER", default=argparse.SUPPRESS,
                       help="work on this folder (also accepted before the command)")
    args = parser.parse_args(argv)
    if not args.command:
        args = parser.parse_args(["chat", *(argv or [])])
    if getattr(args, "project", None):
        folder = Path(args.project).expanduser().resolve()
        if not folder.is_dir():
            print(f"{folder} is not a folder")
            return 1
        import os
        os.environ["LOOPWRIGHT_PROJECT"] = str(folder)       # every tool, and anything this process starts, sees it
    return args.fn(args) or 0
