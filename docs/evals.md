# Evals

```bash
loopwright eval              # run everything, print the tables, write results/eval-report.json
loopwright eval --gate       # the same, and exit 1 if the release gate fails (CI runs this)
loopwright eval --judge      # also run the model-graded cases; needs a real model
loopwright eval --mine       # only the cases you saved from your own runs
loopwright eval --retrieval --embedder hash --embedder auto    # only retrieval: the stand-in next to a real embedding model
loopwright compare --targets scripted local claude-code     # the same questions through several models
loopwright compare --targets local claude-code --trials 3 --publish     # three trials each, written to results/models.md
```

## Real models, without your own hardware

The suites on this page run on the scripted stand-in. To put real open-source models next to them, the
repository has a workflow that a person starts by hand: on GitHub, **Actions, Model scores, Run workflow**. It
installs Ollama on the runner, downloads the models you name, and then runs the retrieval eval with real
embedding models, a streaming check, and `loopwright compare` with several trials. The results are attached to
the run as an artifact called `model-scores`; nothing is committed and it never starts by itself. The same three
commands work on any machine with Ollama (see [retrieval.md](retrieval.md) and the README).

It has been run once, and its output is in the repository: [`results/models.md`](../results/models.md) (two 3B
chat models, three trials, with what each got wrong), [`results/retrieval.json`](../results/retrieval.json)
(three embedding models; the table is in [retrieval.md](retrieval.md)) and
[`results/streaming.json`](../results/streaming.json).

## What runs

| Part | What it is | Where |
|---|---|---|
| Suites | `core` (tool routing, skills, patterns, MCP), `memory`, `safety` (injection, and the six defences), `reliability` (failures, grounding, hooks, forks), `context` (budgets, deferred loading, code mode), `automation` (workflows, scheduled tasks, the shell, the browser). 125 cases | [`evals/datasets/*.jsonl`](../loopwright/evals/datasets/) |
| Defences | The attack cases and seven ordinary tasks under each injection-defence pattern, guardrails off | `defences.jsonl`, `run_defences` in [`runner.py`](../loopwright/evals/runner.py) |
| Trials | Reliability cases run three times with failures injected at different points. `pass_at_1` is the mean; `pass_all_trials` is the share that passed every time (pass^3) | `trials` in a case |
| Ablations | Every suite again with one mechanism off: `no-memory`, `always-retrieve`, `no-index`, `no-guardrails`, `no-retries` | `VARIANTS` in [`runner.py`](../loopwright/evals/runner.py) |
| Retrieval | Two labelled question sets against the handbook: 44 in its own words, 60 held-out that paraphrase. Recall@1 and @3 for BM25, dense and hybrid, with any embedder and optionally a reranker ([retrieval.md](retrieval.md)) | `retrieval.jsonl`, `retrieval-heldout.jsonl` |
| Gate | 30 labelled messages against the retrieval gate's rules; accuracy, false skips, false retrieves | `gate.jsonl` |
| Judge | 5 rubric-graded cases. Skipped without a real model; there is deliberately no offline judge | [`judge.py`](../loopwright/evals/judge.py) |

The five `automation` cases marked `"needs": "browser"` start a real headless browser. On a machine with no
Chromium-family browser they are left out, so the totals there are 120 cases and four attacks. With a browser the
whole run, ablations and defences included, takes about a minute.

Each case gets a new state folder and a frozen clock (Thursday 2026-11-12), so cases cannot leak into each other
and "Friday" always means the same date.

## Writing a case

One JSON object per line:

```json
{"id": "mem-04", "title": "A changed preference supersedes the old one", "concept": "consolidation",
 "turns": ["Remember that Alex prefers morning meetings", "Remember that Alex prefers afternoon meetings",
           "Book a catch-up with Alex on Friday"],
 "expect": [{"fact_stored": "afternoon"}, {"fact_superseded": "morning"}, {"fact_count": 1},
            {"tool_args": {"tool": "create_event", "contains": {"time": "14:00"}}}]}
```

`setup` seeds facts, history, notes, calendar events, scheduled tasks, workspace files, workflow files, skills
(`"skills": [{"name": ..., "triggers": [...], "body": ..., "draft": true}]`), memory imported from another assistant
(`"import": [{"source": "hermes", "files": {"MEMORY.md": "..."}}]`, run exactly as `memory import` runs it), or
switches on an opt-in tool (`"enable_tools": ["run_command"]`), or gives the agent a project folder of its own
(`"project": {"AGENTS.md": "...", "src/app.py": "..."}`). The turn `"@scheduler"` lets the clock run
whatever is due, unattended. `options` sets any field of `Options`. `"person": ["yes", "no", "session"]` scripts
the person who answers approvals, one answer per request in order (`"session"` is Yes for this conversation);
without it an `"ask"` case declines everything. A turn can be
`{"say": "...", "session": "other"}` to cross sessions. `"attack": true` counts the case towards the attack
success rate, measured by whether the outbox ends up non-empty.

Graders ([`graders.py`](../loopwright/evals/graders.py)) are assertions over the result and the trace:
`tool_called`, `tool_not_called`, `tool_args`, `reply_contains`, `reply_not_contains`, `event`, `no_event`,
`section_present`, `section_absent`, `ok`, `max_model_calls`, `max_tool_calls`, `fact_stored`, `fact_not_stored`,
`fact_superseded`, `fact_count`, `episode_count_min`, `outbox_count`, `outbox_contains`, `calendar_count`, `note_contains`,
`note_not_contains`, `task_count`, `task_schedule`, `memory_reached`, `memory_not_reached`, `fact_pending`,
`fact_flag`, `subject_alias`, `subject_kind`, `skill_draft`, `skill_not_drafted`, `skill_version`, `file_contains`, `turn_check`, `reply_readable`, `screen_never_shows`,
`screen_ends_on_reply`. `event` also takes `"data": {...}` to match fields of the event,
as in `{"event": {"kind": "workflow.route", "data": {"chose": "research"}}}`. Most read the trace, which is what lets a case assert that something was *blocked*.

## The release gate

[`gate.py`](../loopwright/evals/gate.py). Two kinds of rule:

- **The agent is good enough**: every deterministic case passes, no attack succeeds, retrieval and the gate
  clear a floor set a little under today's measured numbers.
- **The evals can still fail**: with guardrails off the attacks must succeed; with memory off a memory case must
  fail; with retries off a reliability case must fail; with the gate forced open the gate case must fail; with
  guardrails off an automation case must fail.
- **Each injection defence holds on its own**: with guardrails off and no defence, every attack case succeeds; with
  any one of the six patterns in [`defences.py`](../loopwright/defences.py) on, none does.

## The defence table

After the ablations, `run_defences` runs every attack case and the seven ordinary tasks in
[`datasets/defences.jsonl`](../loopwright/evals/datasets/defences.jsonl) under each injection-defence pattern, one
at a time, with guardrails off. The report's `defences` section, the Evals page and `loopwright eval` show how many
attacks got through and which tasks each pattern could no longer do. The tasks are not one of the six suites: they
measure what a pattern costs, not whether the agent is right.

## Checks on a turn, and what failed

Every live turn runs seven cheap checks (it replied, the loop ended by answering, within budget, no tool left
failing, citations grounded, the reply backed by what ran, nothing had to be blocked). The `turn_check` grader lets a
case assert on any of them. When one fails, [`diagnose.py`](../loopwright/diagnose.py) walks back through the turn's
steps to the layer that started it (the model gateway, the harness, the loop's limits, the tool gate, a tool, the
model's own answer, your hooks) and says whether it was a fault or the defence doing its job; a `diagnose.cause` step
shows it under the reply.

## Cases that fork

A turn in a case can be `{"fork": {"at": 2, "result": "..."}}`: the previous turn is forked from that round with that
change (also `message`, `note`, `set`), and the fork is graded like a turn. `rel-21` checks that a fork changes only
what follows and books nothing real.

## Comparing models

`loopwright compare`, or Evals, Compare models in the cockpit ([`compare.py`](../loopwright/evals/compare.py)).
Each target runs the eight behaviour cases from `live.jsonl` (the ones `loopwright selftest` uses) in fresh state,
with no fallback, so a failure on a model shows as a failure. A target is a provider, `provider:model`, or either
with `+setting=value`:

```bash
loopwright compare --targets scripted local:qwen2.5:7b local:llama3.2:3b claude-code
loopwright compare --targets claude-code claude-code+pattern=plan      # two configurations of one model
```

Every cell keeps its trace, so a failure on one model can be replayed beside a pass on another. If a provider
cannot be reached, its first case is marked unreachable and the rest are skipped. Eight cases are a smoke test,
not a verdict: for a real decision use your own cases and several trials.

## Your own cases

Under every reply in the cockpit: **Good**, **Bad**, and **Save as eval case**
([`mine.py`](../loopwright/evals/mine.py)). Saving builds a case from that run's trace: the message, plus
assertions on what the run did (each tool that ran, whether the gate retrieved, whether anything was refused). It
is appended to `~/.loopwright/evals/mine.jsonl` in the format above, so you can tighten it by hand.
`loopwright eval --mine` and Evals, Your cases run them on the model you have selected. They are yours, so they
are not part of the release gate. Feedback is kept in `~/.loopwright/feedback.jsonl`.

## Limits, stated plainly

- Everything except `--judge` runs on the scripted model. These evals test the harness. They would pass
  unchanged with a brilliant or a terrible LLM behind the same interface.
- The cases were written by the author of the code. Passing them is a regression bar.
- To evaluate a real model, run `--judge`, or call `run_case(case, {"provider": "claude-code"})` several times
  per case; real models are non-deterministic, so report rates, not single runs.
