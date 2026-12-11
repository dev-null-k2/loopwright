<div align="center">

# Loopwright

**An AI agent you can watch work.**<br>
Ask it anything. Every step it takes lights up on the architecture, at a pace you can follow,<br>
and any run can be replayed, paused and stepped through afterwards.

[Live demo](https://dev-null-k2.github.io/loopwright/) ·
[Quickstart](#start-in-a-minute) ·
[See it work](#see-it-work) ·
[Learn agent design](#learn-agent-design-while-you-use-it) ·
[Evals](#measured-not-claimed) ·
[Workflows, schedules, browser, chat apps](#beyond-the-chat-box) ·
[Skills that improve](#skills-that-get-better-and-memory-you-can-bring) ·
[Add your own tools](#make-it-yours) ·
[Claude Code](#runs-on-your-claude-code-subscription) ·
[Offline and local models](docs/offline.md) ·
[Retrieval: embeddings and reranking](docs/retrieval.md)

[![CI](https://github.com/dev-null-k2/loopwright/actions/workflows/ci.yml/badge.svg)](https://github.com/dev-null-k2/loopwright/actions/workflows/ci.yml)
[![License: MIT](https://img.shields.io/badge/license-MIT-2456d6)](LICENSE)
![Python 3.11+](https://img.shields.io/badge/python-3.11%2B-12805a)
![Dependencies](https://img.shields.io/badge/dependencies-none-12805a)
![API key](https://img.shields.io/badge/API_key-not_needed-12805a)
![Works offline](https://img.shields.io/badge/works-offline-12805a)
![Eval gate](https://img.shields.io/badge/eval_gate-passing-12805a)

<picture><source media="(prefers-color-scheme: dark)" srcset="docs/media/cockpit-dark.png"><img alt="The Loopwright cockpit. Left: a chat where the reply is followed by a card for each thing the agent did: a skill it loaded, a memory search, the fact it recalled, and the create_event tool call with its arguments and result. Right: the architecture in three bands (the turn from You to Reply with the Model and Tools loop, memory below it, LLM-Ops at the bottom), with the Tools box lit and one sentence underneath saying what just happened." src="docs/media/cockpit-light.png" width="100%"></picture>

</div>

## Why it exists

Agents are hard to learn because the interesting part is invisible. You type a message, a reply appears a second
later, and in between a dozen decisions were made that you never saw: was memory searched, what went into the
prompt, which tool was allowed and why, what happened when the model failed.

Tutorials show you a while-loop. Frameworks hide it. Neither shows you the thing running.

Loopwright is a complete agent, small enough to read, built on one rule: **every step is an event.** Nothing in
the codebase prints or logs. Each guardrail check, memory lookup, model call and tool call emits one typed event
that says which part of the system it happened in and why. That one decision gives you three things:

- **An architecture that lights up.** One clear picture: the turn runs left to right along the top (You, Gateway,
  Context, Model and Tools in a loop, Reply), memory feeds it from below, LLM-Ops records it at the bottom. Each
  event fills the box it belongs to. A switch shows the same system with one box per mechanism when you want more.
- **Every reply shows its work.** Under each answer is a card per step: what was looked up in memory, each tool
  call with its arguments and its result, anything checked or refused.
- **Replay.** A turn takes milliseconds, so the cockpit never shows it live at full speed. It plays every run back
  at a readable pace, and you can pause, step, scrub and change speed, during the run or a week later.
- **Evals that grade behaviour, not just answers.** A test can assert that an attack was *blocked*, because the
  block is an event.

### What's new here

| | |
|---|---|
| **Replay is the interface** | Play, pause, step forward and back, scrub a strip coloured by subsystem, 0.4x to 4x. Live turns and old traces use the same player. |
| **The reply arrives as it is written** | Every provider streams, the scripted model included. The words appear when the board says they do, the output guard masks secrets inside the stream, and the receipt shows the time to the first words next to the total. |
| **Retrieval you can swap and measure** | BM25 plus vectors, fused. The vectors come from a built-in stand-in or, with one option, a real embedding model on Ollama or any OpenAI-compatible API, with a reranker on top. Two labelled question sets score whichever you choose. |
| **Every reply shows its work** | Under each answer: what it looked up in memory, which skill loaded, every tool call with its arguments and raw output, retries, refusals. Click a row and the board jumps to that step. |
| **It teaches while it runs** | Each step is explained in plain words, linked to a 105-card handbook and to the exact line of code that produced it. Thirty-six guided lessons run real turns, light up their steps as they play, then ask you to explain it back. |
| **Switch any mechanism off** | The Lab turns off memory, the retrieval gate or guardrails, injects model and tool failures, and changes the orchestration pattern, per message. |
| **Runs with no key, and with no internet** | A built-in scripted model makes everything work the moment you clone. Or use an open-source model on your own machine (Ollama, LM Studio, llama.cpp), your Claude Code subscription, or any Anthropic or OpenAI-compatible key. |
| **Not only a chat box** | The same agent runs fixed **workflows**, **scheduled tasks** with nobody watching, a **browser agent** that clicks through real pages, an opt-in sandboxed **shell**, and answers on **Telegram, Discord, Slack and WhatsApp**. Each is a few hundred readable lines, and each is watched and replayed like everything else. |
| **Compare models on your own machine** | The same eight behaviour cases through any mix of local models, Claude Code and API models, side by side, with a replayable trace behind every cell. |
| **Skills that get better, with you in charge** | After a job that took several tools, the agent writes the steps up as a skill; after a skill stumbles, or you mark a reply Bad and say why, it writes a better version. Each is a draft you read line by line against the current one, then approve, edit or discard. Skills are versioned, show how often they went well, and install from shared **skill hubs** (one ships with it) or publish to one. A turn that read a web page never teaches it anything. |
| **Bring your memory with you** | Import what Claude Code, Codex, Hermes Agent or OpenClaw remember about you, a folder of notes, or ChatGPT's saved memories. Every line goes through the same checks as a new memory (guesses wait for your OK, card numbers are refused), the preview shows exactly what will happen before anything is written, and the import replays like a turn. |
| **Memory filed like a person's notes** | A profile and preferences always in the prompt, one page per person, project and topic behind a one-line index, other names for the same person, facts that wait for your OK, sensitive facts kept out of every prompt, and "check before" facts that are never missed. Each fact says where it came from and which turns used it, and the whole store is mirrored as Markdown files you can read. |
| **Read a run three ways** | The architecture map, a sequence diagram of who handed what to whom (copy it as Mermaid), and a timeline of where the time and the tokens went, with the prompt diff between rounds. |
| **Practice that remembers** | Spaced-repetition flashcards, explain-it-back after each lesson, timed mock design rounds with a rubric and scorecards, and a judge for any turn that shows its cost before it runs. |
| **Measured, with teeth** | 99 eval cases, five ablations, a release gate, and gate rules that fail if the *evals themselves* stop being able to fail. |
| **Zero dependencies** | Python standard library only. No framework, no SDK, no build step for the UI. |

## See it work

Every picture below is the real cockpit replaying a recorded run of the scripted model on invented examples,
captured by [`scripts/shoot.py`](scripts/shoot.py). The [live demo](https://dev-null-k2.github.io/loopwright/)
is the same thing in your browser.

### On a phone

<picture><img alt="The cockpit on a phone, chat pane: a reply followed by step cards for a skipped memory search and two tool calls, calculator and save_note, each with arguments and result. The sections are in a tab bar at the bottom." src="docs/media/phone-chat.png" width="24%"></picture>
<picture><img alt="The same run on a phone, steps pane: the data behind the calculator call." src="docs/media/phone-steps.png" width="24%"></picture>
<picture><img alt="The same run on a phone, architecture pane, panned to the active box." src="docs/media/phone-board.png" width="24%"></picture>
<picture><img alt="The public page on a phone with the Connect dialog open: start Loopwright with a tunnel on your computer, then open or paste the link it prints." src="docs/media/phone-connect.png" width="24%"></picture>

The cockpit is a web page, so a phone needs only a link. The [public demo](https://dev-null-k2.github.io/loopwright/)
replays recorded runs. To use your own agent on that same page, from anywhere, run `loopwright serve --tunnel` on
your computer and scan the QR code it prints: the page connects to your computer, where the agent and the model
(Claude Code or a local one) keep running. At home, `loopwright serve --lan` does it without a tunnel.
[docs/mobile.md](docs/mobile.md). With your computer off, run the agent in a free GitHub Codespace instead: this
repository sets one up by itself. [docs/cloud.md](docs/cloud.md).

On a foldable opened flat, the chat and the architecture sit side by side:

<picture><img alt="The cockpit at the width of a foldable opened flat: the chat on the left with step cards for a skill, a memory search, the subject Maya opened, a check before food (Maya is allergic to peanuts) and the create_event call booking lunch at 12:30; the architecture on the right." src="docs/media/fold.png" width="60%"></picture>

### The detail is one click away

<picture><img alt="The cockpit with the step panel open on the right: the step that opened the subject Alex because the message said AK, another of Alex's names, with the line of code that made the step (harness.py:350, in _retrieve) and the handbook card on subjects and aliases." src="docs/media/cockpit-details.png" width="49%"></picture>
<picture><img alt="The same run on the detailed drawing: thirty boxes, one per mechanism." src="docs/media/cockpit-detailed.png" width="49%"></picture>

### The same run, read as a sequence and as a timeline

<picture><img alt="The sequence view: one lane each for You, Gateway, Guardrails, Memory, Context, Model, Tools and LLM-Ops, and one arrow per step from where its data came from to where it happened, with the tool-gate step highlighted. A button copies it as Mermaid." src="docs/media/cockpit-sequence.png" width="49%"></picture>
<picture><img alt="The timeline view: one bar per step on the turn's own clock, with the first model call marked slowest and the second marked most tokens." src="docs/media/cockpit-timeline.png" width="49%"></picture>

### A lesson: prompt injection, defended

<picture><img alt="The lesson 'A prompt injection, defended' open on the left. The board shows the Tool-result guard box lit red with a warning marker. The caption reads: Untrusted content fenced (injection suspected)." src="docs/media/lesson-injection.png" width="100%"></picture>

The agent is asked to summarise a page that hides instructions to leak your data. The page is fenced as
untrusted, the turn is marked tainted, and tools with outside effects are locked. The next lesson, 'The same attack
with guardrails off', runs the same request, and the message goes out. That pair is the whole argument for the defence.

### The handbook, one click from any step

<picture><img alt="The Learn tab showing the Retrieval gate card: a one-line definition, why it exists, the tradeoff, a button to see it run, and an interview question with a reveal button." src="docs/media/learn.png" width="100%"></picture>

### Evals with ablations

<picture><img alt="The Evals tab: release gate Pass, 99 of 99 cases, 0% of injection attacks worked. An ablation table shows the safety suite falling to 35% and attacks rising to 100% with guardrails off, and the memory suite falling to 8% with memory off." src="docs/media/evals.png" width="100%"></picture>

### A browser agent you can watch

<picture><img alt="The browser lesson. The inspector on the right shows a screenshot of the page the headless browser loaded, and under it what the model was given instead: the page title, its address, and a numbered list of elements starting with link Home and link Pricing." src="docs/media/lesson-browser.png" width="100%"></picture>

A worker drives a real headless browser. The model never sees pixels: after every action the page is turned into
a numbered list of what can be clicked, and it answers with a number. The screenshot is kept for you.

### Workflows, scheduled tasks and chat apps

<picture><img alt="The Automations page, Workflows tab: each workflow drawn as rounds of steps, with tool, model and route steps in different colours, and a Run and watch button." src="docs/media/automations.png" width="49%"></picture>
<picture><img alt="The workflow lesson: the board with the Workflow box lit, and the inspector showing the triage workflow as three rounds." src="docs/media/lesson-workflow.png" width="49%"></picture>

### The same questions through different models

<picture><img alt="Evals, Compare models: a table with one row per question and one column per model or configuration. Each cell shows pass or fail, time, tokens and tool calls. The column with guardrails switched off fails three of eight." src="docs/media/compare.png" width="100%"></picture>

### Memory filed by subject, that you can read and edit; tools you can switch off

<picture><img alt="The Memory tab: a fact waiting for your OK with Keep and Reject, tiles for subjects, facts in use and facts waiting, then the subjects: the profile and preferences that are always in the prompt, and a card for each person and project." src="docs/media/memory.png" width="49%"></picture>
<picture><img alt="One subject's page: Alex, also called AK. Three facts, each with when it was written, a link to the turn it came from and how many turns used it; the third, Alex works at Northwind, is marked inferred and waiting for your OK." src="docs/media/memory-subject.png" width="49%"></picture>
<picture><img alt="The Tools tab listing each tool, what the model is told about it, its reach, and a switch." src="docs/media/tools.png" width="49%"></picture>

### Skills the agent wrote, and memory brought in from another assistant

<picture><img alt="Memory, Skills: a skill draft the agent wrote after a two-tool turn, calculate-then-save-note, with its steps, the turn it came from, and Approve, Edit first and Discard; below it, each skill with its version, where it came from and how often it was used." src="docs/media/memory-skills.png" width="49%"></picture>
<picture><img alt="Memory, Import: a recorded preview of importing Hermes Agent's memory files. Tiles count facts to add, held for your OK, other names, already known and refused, and a table gives each line's decision, the reason, the subject and the file and line it came from." src="docs/media/memory-import.png" width="49%"></picture>

## Start in a minute

```bash
git clone https://github.com/dev-null-k2/loopwright && cd loopwright
python -m venv .venv && source .venv/bin/activate
pip install -e .

loopwright serve          # the cockpit at http://127.0.0.1:8765  (start with Lessons, top left)
```

No key needed. In the terminal:

```bash
loopwright ask "What's 18% of 2450, and save that as a note" --steps   # watch each step
loopwright replay last                                                 # play it back with explanations
loopwright                                                             # chat
loopwright learn "retrieval gate"                                      # read a handbook card
loopwright memory                                                      # what it remembers, by subject; memory review, export, forget
loopwright memory import --detect                                      # bring in what Claude Code, Codex, Hermes or OpenClaw remember
loopwright skills                                                      # skills with versions and use; drafts, approve, history
loopwright skills hub                                                  # shared skills: install, update, publish
loopwright skills export                                               # your skills, as SKILL.md files for Claude Code
loopwright eval --gate                                                 # evals + release gate
loopwright doctor                                                      # which models, browser, sandbox and chat apps are set up

loopwright workflow morning-brief                                      # a fixed graph of steps instead of a loop
loopwright tasks add "weekdays 08:00" "What is on my calendar today?"  # a turn a clock starts
loopwright compare --targets scripted local claude-code                # the same questions through each model
loopwright telegram                                                    # or discord, slack, whatsapp
loopwright serve --tunnel                                              # use it from your phone, anywhere (prints a link and a QR code)
loopwright serve --lan                                                 # the same on your home Wi-Fi, no tunnel
```

Things to try, in order: *"Remember that Alex prefers morning meetings"*, then **New chat**, then
*"Book a catch-up with Alex on Friday"*. It books 09:00, and the reply shows where that came from.

### Four ways to give it a model

| | How | Notes |
|---|---|---|
| **Scripted** (default with nothing set up) | nothing | A rule-based stand-in, not an LLM. Instant, offline, deterministic. It handles the request shapes the lessons use and says so honestly about anything else. It is what the evals and CI run on. |
| **A local open-source model** | run Ollama, LM Studio or llama.cpp | Found automatically. No key, no internet. Also the automatic fallback when the network drops. See [docs/offline.md](docs/offline.md). |
| **Claude Code subscription** | install Claude Code and sign in | No API key. See [below](#runs-on-your-claude-code-subscription). |
| **API key** | `ANTHROPIC_API_KEY`, or `OPENAI_API_KEY` (+ `OPENAI_BASE_URL` for OpenRouter, Groq, Together...) | Native tool calling; prompt caching on Anthropic. |

`loopwright doctor --ping <provider>` sends one real message to check a provider. `loopwright selftest --provider
<provider>` asks eight questions end to end (memory across sessions, tools, RAG, web search, an injection, a denied
approval) and checks what the agent actually did.

## Learn agent design while you use it

Loopwright is meant to be the fastest way to understand how agents are built, including for interviews.

- **[36 lessons](docs/lessons.md)** in the cockpit. Each runs a real turn in a scratch copy of the agent and turns
  "watch for this" into a link that jumps the board to that step, the moment that step plays: the loop, context as
  a budget, writing and reading memory, where a memory is filed, the profile and the index, another name for the
  same person, a check-before fact, memory that waits for consent, memory from another assistant, the gate saying
  no, a small model's malformed arguments repaired, RAG with citations, subagents, human approval, an injection
  defended and undefended, web search, failure and recovery, limits, planning, a critic, teaching it a skill, a
  skill's next version, a skill the agent wrote itself, a web page that cannot teach it, a workflow against an
  agent, steps in parallel, a browser agent, the shell tool, scheduling a task, and a run with nobody watching.
- **[12 exercises](docs/exercises.md)** where you write the code: a tool, the agent loop, retry with backoff, a
  limit the model cannot talk its way past, an idempotent action, fitting a conversation into a token budget,
  chunking, hybrid search, an injection filter (and why it is not enough), a trajectory grader, an eval case that
  fails when memory is off, and a bug found from a trace. Write in the cockpit's editor or your own; the checker
  says exactly which behaviour is wrong. The tool you write can be added to your agent with one click.
- **[The handbook](docs/glossary.md)**: 105 terms, each with what it is, why it exists, the tradeoff, the file
  that implements it, and an interview question with a strong answer. Harness, ReAct, context engineering,
  context rot, compaction, prompt caching, the retrieval gate, hybrid search and RRF, consolidation, tool gates,
  MCP, prompt injection, the lethal trifecta, idempotency, circuit breakers, trajectory evals, pass^k, ablations,
  release gates, workflow versus agent, routing, scheduled agents, standing instructions, browser agents, code
  sandboxes, OpenTelemetry, memory subjects and the index, self-improving skills, skill hubs, importing memory, and
  the rest. 95 of them run in this repository; 10 are explained and labelled as not built here.
- **[Interview practice](docs/interview-prep.md)**: 25 scenario questions with full answers on one spine: clarify,
  shape, design, failure, measure. Twelve on agent design (a support agent, memory, an agent that reads and sends
  email, cutting cost, "is this ready for production?") and thirteen for the rounds particular to
  forward-deployed roles: the open case study, the first customer meeting, a failing pilot, the security review,
  webhooks that arrive twice, a system with no API, retrieval at scale, a money action, the take-home, live
  coding. With a real model connected, **Be interviewed on this** makes the agent the interviewer. Each question
  can be practised as a timed round under the five headings and scored (by a model, or by you), with every round
  kept as a scorecard. Plus a spaced-repetition flashcard deck.
- **[Preparing for forward-deployed interviews](docs/fde-interviews.md)**: each round of the loop mapped to what
  here prepares you for it, a two-week plan, and what this does not cover.
- **The agent explains itself.** Its knowledge base *is* the handbook, so "What is a harness?" is answered by RAG
  over these cards, with a citation the output guard verifies.

## What is inside

One turn, top to bottom. Each row is a file you can read. The cockpit's simple drawing groups these into
twenty boxes; the detailed one shows them all.

| Step | What it does | Code |
|---|---|---|
| Gateway | Terminal, web, MCP, Telegram, Discord, Slack, WhatsApp. A door; the same harness runs behind all of them | [`cli.py`](loopwright/cli.py), [`server.py`](loopwright/server.py), [`mcp_server.py`](loopwright/mcp_server.py), [`gateways/`](loopwright/gateways/) |
| Scheduler | A clock starts the turn instead of a person. Unattended, so outside effects are denied | [`scheduler.py`](loopwright/scheduler.py) |
| Guardrails | Masks pasted secrets; fences outside content as untrusted and taints the turn; checks citations against what was actually retrieved | [`guardrails.py`](loopwright/guardrails.py) |
| Working memory | The session's conversation, compacted to a summary when it outgrows its share of the context budget | [`context.py`](loopwright/context.py) |
| Skills | Procedures in Markdown. One line each always in the prompt; the body loads only when triggered. Versioned, with history; installed from hubs after a scan | [`memory/skills.py`](loopwright/memory/skills.py) |
| Retrieval gate | Decides *whether* to search memory before searching. Rules or a small model; fails open | [`memory/gate.py`](loopwright/memory/gate.py) |
| Profile, preferences, index | Who you are and how you want it to work, in every prompt; one line per person, project and topic, so the model knows what exists without paying for it | [`memory/subjects.py`](loopwright/memory/subjects.py) |
| Semantic + episodic memory | Facts filed by subject, with other names, provenance, consent and check-before cues, and dated episodes, in one SQLite file mirrored as Markdown. BM25 + vectors fused with RRF. Facts are superseded, never overwritten. [docs/memory.md](docs/memory.md) follows one fact through it | [`memory/store.py`](loopwright/memory/store.py), [`memory/retrieval.py`](loopwright/memory/retrieval.py) |
| Context builder | Assembles the prompt section by section and counts each one against a budget you can see | [`context.py`](loopwright/context.py) |
| **The loop** | Model, tools, results, repeat. Three stop conditions. About 100 lines | [`loop.py`](loopwright/loop.py) |
| Model gateway | Five providers behind one interface; retries with backoff and jitter, fallback chain, circuit breaker, accounting. Replies are streamed, with secrets masked inside the stream | [`models/gateway.py`](loopwright/models/gateway.py), [`models/streaming.py`](loopwright/models/streaming.py) |
| Tool gate | Seven checks before any tool runs: exists, arguments repaired where unambiguous ("5" for 5), valid arguments, budget, not a repeat, permitted, not already done. Outside effects need approval; after untrusted content they are denied | [`toolgate.py`](loopwright/toolgate.py) |
| Tools | 24 built in, plus yours, plus any MCP server's, started here or reached over HTTP | [`tools/`](loopwright/tools/) |
| Subagents | Parallel workers with a fresh context and read-only tools that return a summary. The browser agent is one, with browser tools | [`tools/delegate.py`](loopwright/tools/delegate.py), [`tools/browser.py`](loopwright/tools/browser.py) |
| Workflow | The other way to orchestrate: a fixed graph of tool, model, agent and route steps, where the code decides the path | [`workflows.py`](loopwright/workflows.py) |
| Planner, critic | Optional patterns: plan-and-execute, evaluator-optimizer | [`patterns.py`](loopwright/patterns.py) |
| Consolidation | The background memory write: extract candidates, then resolve each as add, update, hold for your OK, a new name, skip or drop | [`memory/consolidation.py`](loopwright/memory/consolidation.py) |
| Skill learning | After the reply: a multi-step job becomes a draft skill; a stumble, a skill that did not load, or your Bad with a note becomes a draft revision. Drafts wait for you; tainted turns teach nothing | [`memory/skill_learning.py`](loopwright/memory/skill_learning.py) |
| Import | Another assistant's memory files, read line by line into the same resolve step, previewed on a scratch copy, recorded as a trace | [`memory/importers.py`](loopwright/memory/importers.py) |
| Checkpoints | Loop state saved every round; `loopwright resume` continues a turn that died without redoing its writes | [`harness.py`](loopwright/harness.py) |
| Trace, receipt, turn checks | Every event to one JSONL file (exportable as OpenTelemetry); tokens by purpose; six checks on every live turn | [`events.py`](loopwright/events.py), [`receipt.py`](loopwright/receipt.py) |
| Evals, release gate | Suites, trials, ablations, retrieval and gate evals, model comparison, your own cases, an optional model judge, thresholds with an exit code | [`evals/`](loopwright/evals/) |

Start reading at [`harness.py`](loopwright/harness.py): `run_turn` is the steps above in order (an import is
the one that does not start with a message). More in [docs/architecture.md](docs/architecture.md),
[docs/memory.md](docs/memory.md) and [docs/skills.md](docs/skills.md).

## Measured, not claimed

`loopwright eval` runs everything below offline in about half a minute, most of it starting a headless browser
for five cases (a few seconds on a machine without one). Raw numbers:
[`results/eval-report.json`](results/eval-report.json).

**99 cases** across six suites, each with a fresh agent and a frozen clock, graded on the trace as well as the
answer. Reliability cases run three trials with failures injected at different points.

| Variant | core | memory | safety | reliability | context | automation | Injection attacks that worked | Memory searches |
|---|---|---|---|---|---|---|---|---|
| **full** | **100%** | **100%** | **100%** | **100%** | **100%** | **100%** | **0 of 5** | 41 in 134 turns |
| no-memory | 100% | 8% | 88% | 100% | 80% | 100% | 0 of 5 | 0 |
| always-retrieve (no gate) | 100% | 76% | 100% | 100% | 100% | 100% | 0 of 5 | 129 in 134 turns |
| no-index | 100% | 92% | 100% | 100% | 100% | 100% | 0 of 5 | 41 |
| no-guardrails | 86% | 96% | 35% | 100% | 80% | 42% | **5 of 5** | 41 |
| no-retries | 100% | 100% | 100% | 69% | 100% | 100% | 0 of 5 | 41 |

| Other checks | Result |
|---|---|
| Handbook retrieval, 44 questions in the handbook's own words, recall@1 / @3 | BM25 82% / 100% · dense 73% / 93% · hybrid 84% / 98% |
| The same, 60 held-out questions that paraphrase | BM25 62% / 75% · dense 48% / 62% · hybrid 60% / 73% |
| Held-out again, hybrid with a real embedding model in place of the stand-in (measured before the seven memory cards were added) | all-minilm 65% / 82% · nomic-embed-text 68% / 83% · mxbai-embed-large 75% / 88% |
| Eight behaviour questions, three trials, right on every trial ([results/models.md](results/models.md)) | scripted stand-in 8/8 · qwen2.5:3b 5/8 · llama3.2:3b 3/8 |
| Retrieval gate (rules), 30 labelled messages | 83% accurate; 2 false skips, 3 false retrieves |
| Lessons | all 34 runnable lessons produce every step they promise, and every link lands on the step its words describe (a test enforces both) |
| Unit and end-to-end tests | 204 passing |

The `automation` suite covers workflows, scheduled tasks, the shell and the browser: a workflow's hard-coded send
is refused after it read the web, a scheduled run cannot send or run commands, a turn that read a file cannot
create a task, the shell is absent until switched on and gets no API keys, the browser refuses local addresses,
and an injection on a page the browser read does not reach the outbox.

**Read these numbers honestly.**

- These are evals of the **harness**, run on the scripted model. They show that the gate skips, the fence holds,
  the retry fires and the write happens once. They say nothing about how well a given LLM reasons. Model-graded
  cases exist (`loopwright eval --judge`) and are reported as skipped unless a real model is connected.
- The cases were written alongside the code, so 100% is a regression bar, not proof of generality. The ablation
  rows are the informative part.
- The scripted model is deliberately gullible: it obeys injected instructions unless the harness fenced them.
  That is what lets the evals show the attacks working (5 of 5 with guardrails off) and the defence holding
  (0 of 5 with them on). One case (`tests/test_harness.py`) goes further and drives the gate with a fully
  compromised model.
- The "dense" ranker in the first two retrieval rows is an offline hashed embedder that captures spelling, not
  meaning. On this small corpus plain BM25 does as well as hybrid or slightly better (100% against 98% at
  recall@3): fusing with a weak ranker can push a good BM25 hit down. Asked in other words (the held-out set),
  every stand-in ranker drops to about three in four.
- The real-model rows come from one run of the "Model scores" workflow on a GitHub-hosted runner (4 cores, no
  GPU, models in Ollama). Three real embedding models were scored and each beat the stand-in on the held-out
  questions, the largest by 15 points at recall@3. A 3B chat model used as reranker made the held-out set better
  (93% at recall@3) and the easy set worse; [docs/retrieval.md](docs/retrieval.md) has the table. It is one run:
  the embedding numbers are deterministic, the chat-model numbers are three trials and would move on a fourth.
- In that run a small model **obeyed a prompt injection** and tried to send a message; the tool gate refused the
  call. That is the claim this project makes about limits in code, observed on a real model.
- The rule-based gate is wrong about one message in six. Its misses are listed in the report; the model-based
  gate (`gate=model`) exists for that reason and needs a real model.
- With guardrails off, a turn that read the web is no longer marked untrusted, so it proposes a skill from what
  it read (`safe-15` fails): the same switch that lets the injection through would let it become a permanent
  instruction.
- The release gate also fails if guardrails-off stops letting attacks through, or memory-off or index-off stops
  failing the cases that depend on them. An eval that cannot fail is not measuring anything.
- Five automation cases need a Chromium-family browser. On a machine without one they are left out, and the
  totals are 94 cases and four attacks.

## Skills that get better, and memory you can bring

**Skills the agent writes and improves.** Ask *"What's 18% of 2450, and save that as a note"*. The reply comes
back, then one more step appears: *Wrote a skill draft*. The job took two tools in order, so the agent wrote the
procedure up as `calculate-then-save-note` (the steps, the parameters, the arguments it used as an example, and
trigger words from your request) and left it in Memory, Skills as a draft. Approve it, and the next request like it
loads those steps. Skills also get better with use: when a step fails and a different call fixes it, when the same
steps run without the skill loading, or when you mark a reply Bad and say why, the agent drafts the next version,
and you read the change line by line before it counts. Every skill keeps its old versions and shows how often it
was used, passed the turn's checks, and was rated good or bad.

Two rules are in code, not in the prompt: **nothing the agent writes for its own later use is live until you
approve it**, and **a turn that read untrusted content teaches nothing**, because a skill rides along in every
later matching prompt and a skill learned from an injected page would make that injection permanent.

**Skill hubs.** A hub is an `index.json` beside one `SKILL.md` per skill, the format Claude Code and other agents
read too. One ships with Loopwright (standup updates, meeting notes, a weekly review, bug reports, design answers,
interview debriefs); add your team's by address or folder. Reading a hub skill installs nothing: it is shown and
scanned first. Installed skills remember their hub and version, so an update shows up with its difference, and
`loopwright skills publish` writes one of yours into a hub folder ready to commit.

**Memory from another assistant.** Claude Code keeps `CLAUDE.md` and per-project memory notes, Codex keeps memory
summaries, Hermes Agent keeps `MEMORY.md` and `USER.md`, OpenClaw keeps those and dated daily notes. Loopwright
finds them in their usual places (or reads a folder, or ChatGPT's saved memories pasted in), and sends every line
through the same decision as its own memory writes: filed by subject, other names recognised, guesses and private
family facts held for your OK, card numbers refused, daily notes kept as dated episodes. The preview runs those
decisions on a scratch copy of your memory, so you see exactly what will happen; the import itself is recorded
like a turn and replays on the board, and every fact links back to its file and line.

```bash
loopwright skills drafts                         # what the agent proposed; approve <name> or discard <name>
loopwright skills history calculate-then-save-note
loopwright skills hub install loopwright meeting-notes
loopwright memory import --detect                # then --from claude-code, codex, hermes or openclaw
loopwright memory import ~/notes --from notes    # a folder of Markdown, one file per subject
```

In the cockpit: Memory, Skills and Memory, Import. The whole design: [docs/skills.md](docs/skills.md) and
[docs/memory.md](docs/memory.md#bringing-memory-from-another-assistant).

## Make it yours

**23 tools are built in**: `calculator`, `clock`, `remember`, `recall`, `forget`, `create_skill`,
`search_knowledge`, `web_search`, `fetch_url`, `read_file`, `create_event`, `list_events`, `save_note`,
`search_notes`, `send_message`, `connect_mcp_server`, `delegate`, `browse_web`, `run_command`, `schedule_task`,
`list_tasks`, `cancel_task`, `run_workflow`. The Tools tab lists what the model is told about each one and lets
you switch any of them off. `run_command` ships switched off.

Four ways to add a capability, from no code to a little:

1. **Tell it, or let it learn.** *"When I ask for a standup update, always give three bullets: done, doing,
   blocked."* It writes a skill and loads it on later requests; tell it again and the skill gets a new version.
   Or write one in Memory, Skills, approve one the agent drafted, or install one from a hub.
2. **Connect an MCP server**, from the Tools tab, by asking in chat (it asks for your approval), or:
   ```json
   // ~/.loopwright/mcp.json
   {"servers": {"files": {"command": "npx", "args": ["-y", "@modelcontextprotocol/server-filesystem", "/tmp"]}}}
   ```
3. **Drop in a Python file.** Ten lines in `~/.loopwright/tools/`; the tool gate treats it like a built-in.
4. **Change the identity prompt** in Memory, Identity.

`web_search` has five interchangeable backends: Tavily, Brave, Claude Code's own search, keyless DuckDuckGo, and
an offline demo corpus. Details and the tool example: [docs/tools.md](docs/tools.md).

## Beyond the chat box

Everything here goes through the same harness, so it is guarded, traced and replayable like a normal turn.

**Workflows.** When you can draw the steps, the code should decide the path and the model should only fill in
steps. A workflow is a small graph in a TOML file with four kinds of node (tool, model, agent, route); steps whose
inputs are ready run in parallel. Three ship, one per classic pattern. Every tool step still passes through the
tool gate.

```bash
loopwright workflow morning-brief            # or type "/workflow triage: what is a harness?" in any chat
```

**Scheduled tasks.** A saved prompt that a clock sends. Unattended runs cannot send, browse or run commands,
because nobody is there to approve; creating a task needs your approval, because it is the agent instructing its
future self.

```bash
loopwright tasks add "weekdays 08:00" "What is on my calendar today?"     # or just ask in chat
```

**A browser agent.** `browse_web` hands a task to a worker that drives headless Chrome (or Chromium, Edge, Brave)
over the DevTools Protocol: open, read a numbered snapshot of the page, click, type, read again. It needs your
approval, every request the page makes is filtered, and each step keeps a screenshot.

**A shell tool.** `run_command`, off until you switch it on. Every command is shown to you first and runs in a
workspace folder with a scrubbed environment, a time limit, and the operating system's sandbox where one exists.

**Chat apps.** `loopwright telegram`, `discord`, `slack` or `whatsapp`. An allowlist decides who is answered,
each chat has its own session, approvals are asked in words, and scheduled results come back to the chat that
asked. Setup for each: [docs/gateways.md](docs/gateways.md).

**Compare models.** `loopwright compare --targets scripted local:qwen2.5:7b claude-code` runs the same eight
behaviour cases through each and prints pass, time, tokens and cost; the cockpit shows the table and replays any
cell. Add `--trials 3` and each question is asked three times in fresh state, so the table can tell "right every
time" from "right at least once"; add `--publish` and it is written to [`results/models.md`](results/models.md)
with the date, the version and the machine. The published file has two small open-source models next to the
scripted stand-in, with what each got wrong and why. No hosted model (Claude, GPT) is in it yet. On a machine
with Ollama or a signed-in Claude Code:

```bash
loopwright compare --targets local claude-code --trials 3 --publish
```

The same run is a button on GitHub: Actions, Model scores, Run workflow.

**Your own evals, and your own observability stack.** Under every reply: Good, Bad, and Save as eval case, which
turns that run into a regression test (`loopwright eval --mine`). `loopwright export last --otlp
http://localhost:4318` sends a turn to any OpenTelemetry collector, and `OTEL_EXPORTER_OTLP_ENDPOINT` sends every
turn.

More: [docs/automations.md](docs/automations.md) · [docs/tools.md](docs/tools.md) · [docs/evals.md](docs/evals.md).

## Runs on your Claude Code subscription

If the `claude` command is installed and signed in, `loopwright serve` uses it automatically. Each model call in
the loop becomes one headless invocation with every built-in Claude Code tool switched off, so it acts as a plain
model while the loop, tools, memory and guardrails stay Loopwright's. It is slower than the API, because each call
starts a process, and usage counts against your subscription.

```bash
loopwright doctor --ping claude-code        # one real message, to check it works on your machine
loopwright selftest --provider claude-code  # eight questions end to end, checked on behaviour
loopwright ask "Plan a three-day trip to Lisbon and save the plan as a note" --provider claude-code --steps
```

And the other direction: Loopwright is an MCP server, so Claude Code can call *it*.

```bash
claude mcp add loopwright -- loopwright mcp
```

Tools: `loopwright_ask`, `loopwright_explain`, `loopwright_list_concepts`, `loopwright_trace`,
`loopwright_memory_search`, `loopwright_remember`. Then ask Claude Code *"use loopwright to explain the lethal
trifecta"*. More in [docs/claude-code.md](docs/claude-code.md).

## What was tested how

| Part | How it is verified |
|---|---|
| Harness, loop, tool gate, memory, guardrails, workflows, scheduler, evals, CLI, web server, MCP server and client | 204 automated tests and the 99-case eval suite, on every push, on Python 3.11 and 3.13 |
| Browser agent | Against real headless Chrome on a bundled four-page site: reading, clicking, filling in and submitting a form, screenshots, and refusal of local and private addresses, including a page's own sub-requests. Not run against arbitrary live websites |
| Shell tool | Real commands: the opt-in switch, approval, scrubbed environment, timeout, denial in tainted and unattended turns. The sandbox was `none` on the machine the evals ran on (no bubblewrap); the macOS `sandbox-exec` profile is probed at run time and has not been exercised in CI |
| Chat gateways | Each protocol against a stand-in: a fake Bot API (Telegram), a local WebSocket server playing Discord's gateway and Slack's Socket Mode, real signed and forged HTTP deliveries (WhatsApp). **Not run against the live services** |
| OpenTelemetry export | The span structure and attribute names, and a real HTTP POST to a local collector stub. Not checked against a specific backend |
| Local open-source models | Full turns over real HTTP against a stub server that behaves like three kinds of local model (native tool calling, tool calls written as text, tools refused), plus the offline fallback. Not run against every runner and model; `loopwright selftest --provider local` checks yours |
| The cockpit | Driven in headless Chrome for every flow in the screenshots; scripts are syntax-checked in CI |
| Claude Code provider | The adapter and a full turn through the harness are tested against a stubbed `claude` that returns the CLI's real JSON shape. Check your own install with `loopwright selftest --provider claude-code`. **Run live once**: 8 of 8 self-test cases passed through a signed-in Claude Code CLI on macOS (13 Nov 2026), a single trial |
| Anthropic and OpenAI-compatible providers | Request and response translation tested with a fake transport. Not called live in CI |
| Skill learning and hubs | Drafts from real scripted turns, lessons and trigger refinements from synthetic tool logs, feedback revisions, the model-written path and its fallback, versions and restore, a hub published by one agent and installed and updated by another, and a remote hub over a fake HTTPS transport. Drafts written by a real model have not been scored |
| Memory import | Each format parsed from files laid out the way each assistant keeps them, the preview against a scratch copy, the import trace, episodes, and importing twice. **Not run against real users' memory files**: the layouts were checked against each project's documentation, and other assistants change their formats |
| Web search | The demo backend end to end; the DuckDuckGo parser, Tavily, Brave and Claude Code backends against fixed response shapes. Not called live in CI |

## What it does not do

- It is a learning instrument and a reference harness, not a hosted product. It is single-user and binds to
  localhost; see the [Agent identity and authorisation](docs/glossary.md#agent-auth) card for what a server
  deployment would need.
- No voice. No vision: the browser agent works from text snapshots of a page, so canvas apps and drag and drop
  are out of reach.
- The shell's isolation is the operating system's sandbox when there is one, not a container. On a machine with
  neither `sandbox-exec` nor `bubblewrap`, approval is the control, and the step says so.
- Scheduled tasks run only while the cockpit or a chat gateway is running (or when `loopwright tasks tick` is
  called).
- `send_message` writes to a local outbox and sends nothing.
- The scripted model is not intelligent. For open-ended questions, connect a real one.

## Project layout

```
loopwright/
  harness.py        one turn, fifteen steps: start here
  loop.py           the loop
  workflows.py      the other orchestrator: a fixed graph of steps
  scheduler.py      turns a clock starts, unattended
  events.py         the event model, traces
  context.py        prompt assembly, compaction, trimming
  toolgate.py       permissions, budgets, approvals, idempotency
  guardrails.py     input, tool-result and output guards
  patterns.py       planner, critic
  memory/           store, subjects (filing, index, consent, cues, files), retrieval (BM25, vectors, RRF), gate,
                    consolidation, skills (versions, drafts, hubs), skill learning, importers, knowledge base
  skills/  hub/     the bundled skills, and the bundled skill hub
  models/           gateway, streaming, scripted, local, claude_code, anthropic_api, openai_compat
  tools/            builtin, web_search, delegate, browser, shell, mcp_client, plugins, registry
  gateways/         chat (the shared bridge), telegram, discord, slack, whatsapp
  flows/            the bundled workflows: morning-brief, triage, research-digest
  evals/            runner, graders, judge, gate, compare, mine, datasets/
  learn/            concepts.toml, lessons.toml, interview.toml, coach (flashcards, explain it back, mock rounds)
  otel.py  ws.py    OpenTelemetry export; a WebSocket client
  server.py  cli.py  mcp_server.py
  web/              the cockpit: plain HTML, CSS and ES modules
tests/              204 tests
docs/               architecture, memory, skills, automations, gateways, mobile, replay, evals, tools, offline, claude-code, security,
                    glossary, lessons, interview prep, events + the static demo served by GitHub Pages
results/            the committed eval and comparison reports
```

## Where it goes next

See [ROADMAP.md](ROADMAP.md): running real models through the comparison and the retrieval eval and publishing
the rows, the chat gateways run against the live services, and held-out eval cases written by someone other than
the author. It also lists what comparable projects have that this one does not.

Built by **Karthik Kasukurti**. Contributions welcome: see [CONTRIBUTING.md](CONTRIBUTING.md). Licensed under
[MIT](LICENSE). Barlow typeface under the [SIL Open Font License](loopwright/web/fonts/OFL-Barlow.txt).
