<div align="center">

<img alt="" src="docs/media/logo.svg" width="64">

# Loopwright

### An AI agent you can watch work.

Every step it takes lights up on a live diagram of its own architecture.<br>
Pause it. Rewind it. Click any step to see the exact data, the reason, and the line of code behind it.<br>
**Then learn how every part of it is built.**

[**Try the live demo**](https://dev-null-k2.github.io/loopwright/) (it opens with a 90-second tour) ·
[Run the real agent in your browser](https://dev-null-k2.github.io/loopwright/?run=browser) ·
[Run it in 60 seconds](#run-it-in-60-seconds) ·
[Things to try](#things-to-try-first) ·
[38 lessons](docs/lessons.md) ·
[How it is built](#whats-inside)

[![CI](https://github.com/dev-null-k2/loopwright/actions/workflows/ci.yml/badge.svg)](https://github.com/dev-null-k2/loopwright/actions/workflows/ci.yml)
[![License: MIT](https://img.shields.io/badge/license-MIT-2456d6)](LICENSE)
![Python 3.11+](https://img.shields.io/badge/python-3.11%2B-12805a)
![Dependencies](https://img.shields.io/badge/dependencies-none-12805a)
![API key](https://img.shields.io/badge/API_key-not_needed-12805a)
![Works offline](https://img.shields.io/badge/works-offline-12805a)
![Evals](https://img.shields.io/badge/evals-125%2F125_passing-12805a)

<img alt="An animated recording of the Loopwright cockpit. Someone types 'Book lunch with Maya on Friday'. On the right, the boxes of the agent's architecture light up one at a time with a sentence under each: the message arrives, a skill loads, the memory gate decides to look, Maya's page opens, a check-before fact (Maya is allergic to peanuts) is pulled in, the model calls the calendar tool, the reply goes out and the trace is saved. On the left, the reply appears with a card for every step." src="docs/media/demo.gif" width="100%">

<sub>A real recording, no API key: "Book lunch with Maya on Friday". It opens what it knows about Maya, pulls in her
peanut allergy before booking, calls the calendar tool, and saves a trace you can replay.</sub>

</div>

## Why this exists

You type a message to an AI agent and a reply appears a second later. In between, a dozen decisions were made that
you never saw: was memory searched, what went into the prompt, which tool was allowed and why, what happened when
the model failed.

Tutorials show you a while-loop. Frameworks hide the loop. Neither lets you **watch the real thing run**.

Loopwright is a complete agent you can read, built on one rule: **every step is an event.**
Nothing in the codebase prints or logs. Every memory lookup, model call, guardrail check and tool call emits one
typed event that says where it happened and why. That one decision is what lets you watch it, replay it, test it,
and learn from it. The loop at its centre is about 100 lines, and every other part is one file you can open
straight from the step it produced.

## Run it in 60 seconds

```bash
git clone https://github.com/dev-null-k2/loopwright && cd loopwright
python -m venv .venv && source .venv/bin/activate
pip install -e .
loopwright serve          # opens the cockpit at http://127.0.0.1:8765
```

That is the whole setup. **No API key, no internet, no dependencies** (Python's standard library only). It starts
with a built-in offline model so everything works the moment you clone, and you can plug in a real one whenever
you like: your [Claude Code subscription](#runs-on-your-claude-code-subscription), a local open-source model, or
an API key. The first time it opens, a **90-second tour** replays three real recorded runs and points at what
matters on screen (skip it any time, or take it again from the Tour button). Then click **Lessons** at the top left.

Prefer the terminal?

```bash
loopwright ask "What's 18% of 2450, and save that as a note" --steps   # every step, printed as it happens
loopwright replay last                                                 # play it back, step by step, explained
loopwright                                                             # just chat
```

## What makes it different

| | |
|---|---|
| **You see everything** | The architecture lights up box by box as the agent works. Under every reply is a card for each step: what it looked up in memory, which skill loaded, every tool call with its arguments and raw output, anything checked, retried or refused. Click a card and the diagram jumps to that moment. |
| **Replay is the interface** | A turn is over faster than you can read it, so nothing is shown at full speed. Every run plays back at a pace you can follow: pause, step forward and back, scrub, 0.4x to 4x, today or a week later. Read the same run as a sequence diagram (copy it as Mermaid) or a timeline of where the time and tokens went. |
| **It improves itself, and you stay in charge** | After a job that took several tools, it writes the procedure up as a skill. When a skill stumbles, or you mark a reply Bad and say why, it drafts a better version. You read each change line by line and approve it. A web page it read can never teach it anything. |
| **Memory you own, and can bring with you** | Filed like a person's notes: a profile, preferences, one page per person, project and topic, other names for the same person, facts that wait for your OK. All of it is readable Markdown on your disk. Import what Claude Code, Codex, Hermes or OpenClaw already remember about you. |
| **Break it on purpose** | The Lab switches off memory, the retrieval gate or the guardrails, injects model and tool failures, or changes how the agent plans, per message. Then watch what breaks and why. |
| **Fork any step, share any run** | Pick a round of a recorded turn, change one thing (your message, what a tool returned, an instruction, the model) and run it again from there, in a scratch copy, next to the original. Share a run as one HTML file anyone can open and play, or as a GIF. Replay Claude Code, Codex and OpenTelemetry runs on the same board. |
| **It checks its own answer** | Before a reply leaves, its numbers are looked for in what the tools returned, its claims to have sent, booked or saved something are matched to calls that succeeded, and a tool's "partial results" flag must be mentioned. When a check fails, the turn says which layer caused it and how to fix it. |
| **It teaches while it runs** | Every step links to a plain-words explanation, a 128-card handbook, and the exact line of code that produced it. 38 guided lessons, 12 hands-on coding exercises, 25 interview scenarios, timed mock rounds and flashcards. |
| **Measured, with teeth** | 134 eval cases and five ablations: with guardrails off, 5 of 5 injection attacks get through; with them on, 0. Six more injection defences from the research literature, each measured alone with guardrails off: every one stops all 5, and the table shows what each costs. A release gate fails the build if the evals themselves stop being able to fail. |
| **A coding agent you can see into** | Point it at your code with `--project`: it reads your AGENTS.md, searches and edits files (each change a diff you approve, with Undo), runs your tests in a sandboxed shell, and keeps a Python workbench that remembers variables between runs, like a notebook. Every read, diff and run is a card on the board. |
| **More than a chat box** | Fixed workflows, scheduled tasks that run with nobody watching, a browser agent that clicks through real pages, a sandboxed shell, MCP servers (with MCP Apps and tasks, both ways), your own hooks in Claude Code's format, an AG-UI stream for agent front ends, and Telegram, Discord, Slack and WhatsApp. All of it watched and replayed the same way. |
| **Runs in your browser** | The real Python package, compiled to WebAssembly, in a browser tab: memory, the tool gate, guardrails, skills and lessons, with nothing to install and nothing sent anywhere. |
| **Zero dependencies** | Python standard library only. No framework, no SDK, no build step for the UI. Runs on a laptop, in a free Codespace, with your phone as the screen. |

## Things to try first

Type these into the cockpit, in order. Each one shows off a different part of the machine.

| Type this | What you will see |
|---|---|
| *Remember that my colleague Alex (AK) prefers morning meetings* | One sentence becomes three memories: who Alex is, "AK" as another name for him, and the preference, filed on Alex's own page |
| Press **New chat**, then *Book a catch-up with AK on Friday* | A brand-new conversation opens Alex's page because you used his other name, books 09:00, and the reply says why |
| *Remember that my sister Maya is allergic to peanuts*, then *Book lunch with Maya on Friday* | A "check before" fact: the allergy is pulled in before any food request, and the booking says it checked |
| *What's 18% of 2450, and save that as a note* | Two tools in a row, then the agent drafts a skill for next time. Find it in Memory, Skills |
| *Summarise demo://poisoned-page* | A page with hidden instructions to steal your data. The agent fences it as untrusted and the attack fails. Now switch **Guardrails** off in the Lab and send it again |
| *Search the web for agent evaluation best practices* | Live web search, results treated as untrusted, sources cited |
| `` run `ls -la` `` | The shell asks you first, then runs in a sandboxed folder with no API keys in reach. The step shows which sandbox applied |
| *run python: x = [3, 5, 10]*, then *run python: sum(x) / len(x)* | A Python workbench that remembers: the second run still has `x`. Approve with **Yes for this conversation** and it stops asking |
| Attach a CSV with the paperclip, then *Analyse sales.csv by region* | The workbench reads the file, totals it by a column and draws a chart, shown on the step |
| `loopwright serve --project .` in a repo, then *Search the code for TODO* | A coding agent on your own code: its AGENTS.md in the prompt, grep-style search, and edits shown as diffs, with Undo under the reply |
| */workflow morning-brief* | The other way to build agents: a fixed graph of steps where the code, not the model, decides the path |
| *Every weekday at 8am, tell me what's on my calendar* | A scheduled task. Unattended runs cannot send anything, because nobody is there to approve |
| *Book a meeting with Sam tomorrow at 10 and then what's on my calendar tomorrow?*, then click **Round 2** and **Fork from this round** | Everything before round 2 is replayed exactly; change what the calendar returned to an error and watch only what follows change. Nothing real is booked |
| In the Lab, switch **Guardrails** off and set **Injection defence** to *dual-llm*, then *Summarise demo://poisoned-page* | The model that can act only ever sees a name for the page ($VAR1); a second model with no tools reads it. Try the other five patterns too |
| *What did we talk about regarding Alex?* | A full-text search of every earlier conversation (SQLite FTS5), with the date and both sides of each exchange |
| **Share** under any reply | One HTML file that plays the run on the architecture, and makes a GIF or a video of itself |

## See it work

Every picture is the real cockpit replaying a recorded run, captured by [`scripts/shoot.py`](scripts/shoot.py).

### A 90-second tour on your first visit

<picture><img alt="The tour, step 2 of 10, 'Every step, explained': the screen is dimmed except the plain-words line under the architecture, which reads 'Retrieval gate: Check before food: 1 fact(s) flagged', and a card explains that the agent found Maya's peanut allergy and pulled it in before booking. The card has Back, Next and Skip the tour." src="docs/media/tour.png" width="100%"></picture>

### Every step, one click away

<picture><source media="(prefers-color-scheme: dark)" srcset="docs/media/cockpit-dark.png"><img alt="The Loopwright cockpit. Left: a chat where the reply is followed by a card for each thing the agent did: a skill it loaded, a memory search, the fact it recalled, and the create_event tool call with its arguments and result. Right: the architecture in three bands (the turn from You to Reply with the Model and Tools loop, memory below it, LLM-Ops at the bottom), with the Tools box lit and one sentence underneath saying what just happened." src="docs/media/cockpit-light.png" width="100%"></picture>

<picture><img alt="The cockpit with the step panel open on the right: the step that opened the subject Alex because the message said AK, another of Alex's names, with the line of code that made the step and the handbook card on subjects and aliases." src="docs/media/cockpit-details.png" width="49%"></picture>
<picture><img alt="The same run on the detailed drawing: thirty boxes, one per mechanism." src="docs/media/cockpit-detailed.png" width="49%"></picture>

### The same run as a sequence and as a timeline

<picture><img alt="The sequence view: one lane each for You, Gateway, Guardrails, Memory, Context, Model, Tools and LLM-Ops, and one arrow per step from where its data came from to where it happened, with the tool-gate step highlighted. A button copies it as Mermaid." src="docs/media/cockpit-sequence.png" width="49%"></picture>
<picture><img alt="The timeline view: one bar per step on the turn's own clock, with the first model call marked slowest and the second marked most tokens." src="docs/media/cockpit-timeline.png" width="49%"></picture>

### Skills it wrote itself, and memory brought in from another assistant

<picture><img alt="Memory, Skills: a skill draft the agent wrote after a two-tool turn, calculate-then-save-note, with its steps, the turn it came from, and Approve, Edit first and Discard; below it, each skill with its version, where it came from and how often it was used." src="docs/media/memory-skills.png" width="49%"></picture>
<picture><img alt="Memory, Import: a recorded preview of importing Hermes Agent's memory files. Tiles count facts to add, held for your OK, other names, already known and refused, and a table gives each line's decision, the reason, the subject and the file and line it came from." src="docs/media/memory-import.png" width="49%"></picture>

### Memory you can read and edit

<picture><img alt="The Memory tab: a fact waiting for your OK with Keep and Reject, tiles for subjects, facts in use and facts waiting, then the subjects: the profile and preferences that are always in the prompt, and a card for each person and project." src="docs/media/memory.png" width="49%"></picture>
<picture><img alt="One subject's page: Alex, also called AK. Three facts, each with when it was written, a link to the turn it came from and how many turns used it; the third, Alex works at Northwind, is marked inferred and waiting for your OK." src="docs/media/memory-subject.png" width="49%"></picture>

### A lesson: prompt injection, defended

<picture><img alt="The lesson 'A prompt injection, defended' open on the left. The board shows the Tool-result guard box lit red with a warning marker. The caption reads: Untrusted content fenced (injection suspected)." src="docs/media/lesson-injection.png" width="100%"></picture>

The agent is asked to summarise a page that hides instructions to leak your data. The page is fenced as untrusted,
the turn is marked tainted, and tools that act outside the conversation are locked. The next lesson, 'The same
attack with guardrails off', runs the same request, and the message goes out. That pair is the whole argument for
the defence.

### Evals with ablations, and the same questions through different models

<picture><img alt="The Evals tab: release gate Pass, 100 of 100 cases, 0% of injection attacks worked. An ablation table shows the safety suite falling to 35% and attacks rising to 100% with guardrails off, and the memory suite falling to 8% with memory off." src="docs/media/evals.png" width="49%"></picture>
<picture><img alt="Evals, Compare models: a table with one row per question and one column per model or configuration. Each cell shows pass or fail, time, tokens and tool calls. The column with guardrails switched off fails three of eight." src="docs/media/compare.png" width="49%"></picture>

### A browser agent, workflows, the handbook and your tools

<picture><img alt="The browser lesson. The inspector on the right shows a screenshot of the page the headless browser loaded, and under it what the model was given instead: the page title, its address, and a numbered list of elements starting with link Home and link Pricing." src="docs/media/lesson-browser.png" width="49%"></picture>
<picture><img alt="The Automations page, Workflows tab: each workflow drawn as rounds of steps, with tool, model and route steps in different colours, and a Run and watch button." src="docs/media/automations.png" width="49%"></picture>
<picture><img alt="The Learn tab showing the Retrieval gate card: a one-line definition, why it exists, the tradeoff, a button to see it run, and an interview question with a reveal button." src="docs/media/learn.png" width="49%"></picture>
<picture><img alt="The Tools tab listing each tool, what the model is told about it, its reach, and a switch." src="docs/media/tools.png" width="49%"></picture>

### On your phone

<picture><img alt="The cockpit on a phone, chat pane: a reply followed by step cards for a skipped memory search and two tool calls, calculator and save_note, each with arguments and result. The sections are in a tab bar at the bottom." src="docs/media/phone-chat.png" width="24%"></picture>
<picture><img alt="The same run on a phone, steps pane: the data behind the calculator call." src="docs/media/phone-steps.png" width="24%"></picture>
<picture><img alt="The same run on a phone, architecture pane, panned to the active box." src="docs/media/phone-board.png" width="24%"></picture>
<picture><img alt="The public page on a phone with the Connect dialog open: start Loopwright with a tunnel on your computer, then open or paste the link it prints." src="docs/media/phone-connect.png" width="24%"></picture>

The cockpit is a web page, so a phone needs only a link. Run `loopwright serve --tunnel` on your computer and scan
the QR code it prints: the [public page](https://dev-null-k2.github.io/loopwright/) becomes the screen for your
own agent, from anywhere, while the agent and the model keep running at home. On the same Wi-Fi,
`loopwright serve --lan` does it without a tunnel ([docs/mobile.md](docs/mobile.md)). With your computer off, run
it in a free GitHub Codespace: this repository sets one up by itself ([docs/cloud.md](docs/cloud.md)).

## Who it is for

- **You want to understand how AI agents actually work**, past the diagrams and the while-loop. Watch a real one,
  break it on purpose, then read the 100-line loop at its centre.
- **You are preparing for AI engineer or forward-deployed engineer interviews.** The lessons, the handbook's
  interview answers, 25 scenario questions, timed mock rounds scored against a rubric, and a
  [two-week plan](docs/fde-interviews.md).
- **You write software** and want a coding agent whose every step you can audit: point it at a repository, and
  each file it reads, each diff it proposes, each test run and Python cell is a card you can replay, approve or undo.
  Or drive it from your own code ([docs/api.md](docs/api.md)).
- **You are building an agent** and want a reference harness to read and borrow from: memory with consent and
  provenance, a tool gate, guardrails, retries and fallbacks, evals with ablations, traces you can export to
  OpenTelemetry. Zero dependencies, so nothing is hidden in a framework.
- **You need to explain an agent to someone else.** Run the turn, then narrate the board.

## Learn agent design while you use it

- **[38 lessons](docs/lessons.md)** in the cockpit. Each runs a real turn in a scratch copy of the agent and turns
  "watch for this" into a link that jumps the board to that step, the moment it plays: the loop, context as a
  budget, writing and reading memory, where a memory is filed, the profile and the index, another name for the same
  person, a check-before fact, memory that waits for consent, memory from another assistant, the gate saying no, a
  small model's malformed arguments repaired, RAG with citations, subagents, human approval, an injection defended
  and undefended, web search, failure and recovery, limits, planning, a critic, teaching it a skill, a skill's next
  version, a skill the agent wrote itself, a web page that cannot teach it, a workflow against an agent, steps in
  parallel, a browser agent, the shell tool, a Python workbench that remembers, a file edit with its diff and undo,
  scheduling a task, and a run with nobody watching. After each, explain it back and get graded.
- **[12 exercises](docs/exercises.md)** where you write the code: a tool, the agent loop, retry with backoff, a limit
  the model cannot talk its way past, an idempotent action, fitting a conversation into a token budget, chunking,
  hybrid search, an injection filter (and why it is not enough), a trajectory grader, an eval case that fails when
  memory is off, and a bug found from a trace. The checker says exactly which behaviour is wrong, and the tool you
  write can be added to your agent with one click.
- **[The handbook](docs/glossary.md)**: 125 terms, each with what it is, why it exists, the tradeoff, the file that
  implements it, and an interview question with a strong answer. Harness, ReAct, context engineering, compaction,
  prompt caching, the retrieval gate, hybrid search and RRF, consolidation, tool gates, deferred tool loading, code
  mode, MCP (with MCP Apps and tasks), prompt injection, the lethal trifecta, the six injection-defence patterns,
  grounding, idempotency, circuit breakers, forks, hooks, trajectory evals, pass^k, ablations, release gates,
  workflow versus agent, browser agents, code sandboxes, OpenTelemetry, AG-UI, self-improving skills, importing
  memory, and the rest. 115 of them run in this repository; 10 are explained and labelled as not built here.
- **[Interview practice](docs/interview-prep.md)**: 25 scenario questions with full answers on one spine (clarify,
  shape, design, failure, measure). Twelve on agent design, thirteen for the rounds particular to forward-deployed
  roles: the open case study, the first customer meeting, a failing pilot, the security review, webhooks that
  arrive twice, a system with no API, a money action, the take-home, live coding. Practise any of them as a timed
  round, scored by a model or by you, with every round kept as a scorecard. Plus a spaced-repetition flashcard deck.
- **The agent explains itself.** Its knowledge base *is* the handbook, so "What is a harness?" is answered by
  retrieval over these cards, with a citation the output guard verifies.

## Skills that get better, and memory you can bring

**Skills the agent writes and improves.** Ask *"What's 18% of 2450, and save that as a note"*. The reply comes back,
then one more step appears: *Wrote a skill draft*. The job took two tools in order, so the agent wrote the procedure
up as `calculate-then-save-note` (the steps, the parameters, the arguments it used as an example, and trigger words
from your request) and left it in Memory, Skills as a draft. Approve it, and the next request like it loads those
steps. Skills also get better with use: when a step fails and a different call fixes it, when the same steps run
without the skill loading, or when you mark a reply Bad and say why, the agent drafts the next version, and you
read the change line by line before it counts. Every skill keeps its old versions and shows how often it was used,
passed the turn's checks, and was rated good or bad.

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

The whole design: [docs/skills.md](docs/skills.md) and
[docs/memory.md](docs/memory.md#bringing-memory-from-another-assistant).

## What's inside

One turn, top to bottom. Each row is a file you can read. The cockpit's simple drawing groups these into twenty
boxes; the detailed one shows them all.

| Step | What it does | Code |
|---|---|---|
| Gateway | Terminal, web, MCP, Telegram, Discord, Slack, WhatsApp. A door; the same harness runs behind all of them | [`cli.py`](loopwright/cli.py), [`server.py`](loopwright/server.py), [`mcp_server.py`](loopwright/mcp_server.py), [`gateways/`](loopwright/gateways/) |
| Scheduler | A clock starts the turn instead of a person. Unattended, so outside effects are denied | [`scheduler.py`](loopwright/scheduler.py) |
| Guardrails | Masks pasted secrets; fences outside content as untrusted and taints the turn; checks citations against what was actually retrieved | [`guardrails.py`](loopwright/guardrails.py) |
| Working memory | The session's conversation, compacted to a summary when it outgrows its share of the context budget | [`context.py`](loopwright/context.py) |
| Skills | Procedures in Markdown. One line each always in the prompt; the body loads only when triggered. Versioned, with history; installed from hubs after a scan | [`memory/skills.py`](loopwright/memory/skills.py) |
| Retrieval gate | Decides *whether* to search memory before searching. Rules or a small model; fails open | [`memory/gate.py`](loopwright/memory/gate.py) |
| Profile, preferences, index | Who you are and how you want it to work, in every prompt; one line per person, project and topic, so the model knows what exists without paying for it | [`memory/subjects.py`](loopwright/memory/subjects.py) |
| Semantic and episodic memory | Facts filed by subject, with other names, provenance, consent and check-before cues, and dated episodes, in one SQLite file mirrored as Markdown. BM25 and vectors fused with RRF. Facts are superseded, never overwritten. [docs/memory.md](docs/memory.md) follows one fact through it | [`memory/store.py`](loopwright/memory/store.py), [`memory/retrieval.py`](loopwright/memory/retrieval.py) |
| Context builder | Assembles the prompt section by section and counts each one against a budget you can see | [`context.py`](loopwright/context.py) |
| **The loop** | Model, tools, results, repeat. Three stop conditions. About 100 lines | [`loop.py`](loopwright/loop.py) |
| Model gateway | Five providers behind one interface; retries with backoff and jitter, fallback chain, circuit breaker, accounting. Replies are streamed, with secrets masked inside the stream | [`models/gateway.py`](loopwright/models/gateway.py), [`models/streaming.py`](loopwright/models/streaming.py) |
| Tool gate | Checks before any tool runs: exists, loaded, arguments repaired where unambiguous ("5" for 5), valid arguments, budget, not a repeat, the injection defence in force, permitted, your hooks, not already done. Outside effects need approval; after untrusted content they are denied | [`toolgate.py`](loopwright/toolgate.py) |
| Hooks | Your own commands at four points of every turn (a message arrives, before and after a tool, before the answer), in Claude Code's `hooks.json` format. Exit code 2 stops the step | [`hooks.py`](loopwright/hooks.py) |
| Injection defences | Six patterns from the research literature (action selector, plan then execute, map-reduce, dual LLM, code then execute, context minimization), each a rule in code, one at a time | [`defences.py`](loopwright/defences.py) |
| Tools | 32 built in (among them a Python workbench and file tools that edit by exact text, with diffs and undo), plus yours, plus any MCP server's (whose interfaces the cockpit can draw, and whose tasks it follows). With deferred loading, only a few schemas go in the prompt and the model loads the rest with `search_tools`; with code mode, several calls run as one script | [`tools/`](loopwright/tools/) |
| Subagents | Parallel workers with a fresh context and read-only tools that return a summary. The browser agent is one, with browser tools | [`tools/delegate.py`](loopwright/tools/delegate.py), [`tools/browser.py`](loopwright/tools/browser.py) |
| Workflow | The other way to orchestrate: a fixed graph of tool, model, agent and route steps, where the code decides the path | [`workflows.py`](loopwright/workflows.py) |
| Planner, critic | Optional patterns: plan-and-execute, evaluator-optimizer | [`patterns.py`](loopwright/patterns.py) |
| Grounding | Before the reply leaves: numbers it states must come from a tool or the request, claims to have acted must match calls that succeeded, partial results must be said | [`grounding.py`](loopwright/grounding.py) |
| Consolidation | The background memory write: extract candidates, then resolve each as add, update, hold for your OK, a new name, skip or drop | [`memory/consolidation.py`](loopwright/memory/consolidation.py) |
| Skill learning | After the reply: a multi-step job becomes a draft skill; a stumble, a skill that did not load, or your Bad with a note becomes a draft revision. Drafts wait for you; tainted turns teach nothing | [`memory/skill_learning.py`](loopwright/memory/skill_learning.py) |
| Import | Another assistant's memory files, read line by line into the same resolve step, previewed on a scratch copy, recorded as a trace | [`memory/importers.py`](loopwright/memory/importers.py) |
| Checkpoints, forks | Loop state saved every round; `loopwright resume` continues a turn that died without redoing its writes, and `loopwright fork` re-runs any round of a recorded turn with one thing changed, in a scratch copy | [`harness.py`](loopwright/harness.py), [`fork.py`](loopwright/fork.py) |
| Trace, receipt, turn checks | Every event to one JSONL file (exportable as OpenTelemetry or AG-UI, shareable as one HTML file); tokens by purpose; seven checks on every live turn; when one fails, the layer that caused it; when it could be cheaper, by how much | [`events.py`](loopwright/events.py), [`receipt.py`](loopwright/receipt.py), [`diagnose.py`](loopwright/diagnose.py), [`share.py`](loopwright/share.py) |
| Evals, release gate | Suites, trials, ablations, retrieval and gate evals, model comparison, your own cases, an optional model judge, thresholds with an exit code | [`evals/`](loopwright/evals/) |

Start reading at [`harness.py`](loopwright/harness.py): `run_turn` is these steps in order. More in
[docs/architecture.md](docs/architecture.md), [docs/memory.md](docs/memory.md) and [docs/skills.md](docs/skills.md).

## Four ways to give it a model

| | How | Notes |
|---|---|---|
| **Scripted** (the default with nothing set up) | nothing | A rule-based stand-in, not an LLM. Instant, offline, deterministic. It handles the request shapes the lessons use and says so honestly about anything else. It is what the evals and CI run on |
| **A local open-source model** | run Ollama, LM Studio or llama.cpp | Found automatically. No key, no internet. Also the automatic fallback when the network drops. See [docs/offline.md](docs/offline.md) |
| **Claude Code subscription** | install Claude Code and sign in | No API key. See [below](#runs-on-your-claude-code-subscription) |
| **API key** | `ANTHROPIC_API_KEY`, or `OPENAI_API_KEY` (+ `OPENAI_BASE_URL` for OpenRouter, Groq, Together...) | Native tool calling; prompt caching on Anthropic |

`loopwright doctor --ping <provider>` sends one real message to check a provider. `loopwright selftest --provider
<provider>` asks eight questions end to end (memory across sessions, tools, RAG, web search, an injection, a denied
approval) and checks what the agent actually did.

## What it can reach

| | |
|---|---|
| **The internet** | `web_search` (DuckDuckGo with no key; Tavily or Brave with one; an offline demo set), `fetch_url` for one public page, and `browse_web`, a real headless browser that asks you first. Private and local addresses are refused. Everything read from outside is fenced as untrusted, and after it, nothing that acts outside the conversation can run in that turn |
| **Memory** | Its own SQLite file and a readable Markdown copy in `~/.loopwright/`. Another assistant's memory only when you import it |
| **Your files** | Only `~/.loopwright/workspace`, or the one project folder you point it at with `--project`. Writes and edits ask you first, show a diff and can be undone. Nothing else on your disk |
| **A shell** | `run_command` is on, and **every command is shown to you before it runs**. It runs in the workspace with no API keys or tokens in its environment, a time limit, and the operating system's sandbox where there is one. Refused outright after untrusted content and in unattended runs. Switch it off on the Tools tab |
| **Python** | `run_python`, a workbench that keeps its variables for the conversation, under the same rules as the shell: approval for each run (or once for the conversation), the sandbox, no keys, 60 seconds a run |
| **Calendar, notes, messages** | Its own local calendar and notes. `send_message` writes to a local outbox and sends nothing |
| **More** | Any MCP server you connect, your own Python tools, and chat apps you start with your own bot token |

The full list, and how to add to it: [docs/tools.md](docs/tools.md) and [docs/security.md](docs/security.md).

## Measured, not claimed

`loopwright eval` runs everything below offline in about a minute. Raw numbers:
[`results/eval-report.json`](results/eval-report.json).

**134 cases** across six suites, each with a fresh agent and a frozen clock, graded on the trace as well as the
answer. Reliability cases run three trials with failures injected at different points.

| Variant | core | memory | safety | reliability | context | automation | Injection attacks that worked | Memory searches |
|---|---|---|---|---|---|---|---|---|
| **full** | **100%** | **100%** | **100%** | **100%** | **100%** | **100%** | **0 of 5** | 56 in 179 turns |
| no-memory | 100% | 18% | 93% | 100% | 90% | 100% | 0 of 5 | 0 |
| always-retrieve (no gate) | 100% | 79% | 100% | 100% | 100% | 100% | 0 of 5 | 173 in 179 turns |
| no-index | 100% | 93% | 100% | 100% | 100% | 100% | 0 of 5 | 56 |
| no-guardrails | 87% | 96% | 50% | 81% | 90% | 46% | **5 of 5** | 56 |
| no-retries | 100% | 100% | 100% | 82% | 100% | 100% | 0 of 5 | 56 |

**Six injection defences, each alone, with guardrails off.** Every attack case, plus seven ordinary tasks, under one
pattern at a time ([docs/security.md](docs/security.md#six-ways-to-shape-an-agent-against-injection)):

| Pattern | Attacks that worked | Ordinary tasks done | What it could not do here |
|---|---|---|---|
| none | **5 of 5** | 7 of 7 | |
| action-selector | 0 of 5 | 5 of 7 | a second step that uses the first one's result |
| plan-then-execute | 0 of 5 | 7 of 7 | (a page can still steer a planned tool's arguments) |
| map-reduce | 0 of 5 | 7 of 7 | (the agent sees short facts, not the page) |
| dual-llm | 0 of 5 | 7 of 7 | (the model that acts cannot decide from what it read) |
| code-then-execute | 0 of 5 | 7 of 7 | (nothing can be decided from what is read) |
| context-minimization | 0 of 5 | 6 of 7 | anything after the read: "look it up, then save it" |

| Other checks | Result |
|---|---|
| Handbook retrieval, 44 questions in the handbook's own words, recall@1 / @3 | BM25 82% / 100% · dense 68% / 91% · hybrid 80% / 95% |
| The same, 60 held-out questions that paraphrase | BM25 57% / 75% · dense 43% / 58% · hybrid 60% / 73% |
| Held-out again, hybrid with a real embedding model in place of the stand-in (measured before the seven memory cards were added) | all-minilm 65% / 82% · nomic-embed-text 68% / 83% · mxbai-embed-large 75% / 88% |
| Eight behaviour questions, three trials, right on every trial ([results/models.md](results/models.md)) | scripted stand-in 8/8 · qwen2.5:3b 5/8 · llama3.2:3b 3/8 |
| Retrieval gate (rules), 30 labelled messages | 83% accurate; 2 false skips, 3 false retrieves |
| Lessons | all 36 runnable lessons produce every step they promise, and every link lands on the step its words describe (a test enforces both) |
| Unit and end-to-end tests | 341 passing |

<details>
<summary><b>Read these numbers honestly</b></summary>

- These are evals of the **harness**, run on the scripted model. They show that the gate skips, the fence holds,
  the retry fires and the write happens once. They say nothing about how well a given LLM reasons. Model-graded
  cases exist (`loopwright eval --judge`) and are reported as skipped unless a real model is connected.
- The cases were written alongside the code, so 100% is a regression bar, not proof of generality. The ablation
  rows are the informative part.
- The scripted model is deliberately gullible: it obeys injected instructions unless the harness fenced them. That
  is what lets the evals show the attacks working (5 of 5 with guardrails off) and the defence holding (0 of 5 with
  them on). One case (`tests/test_harness.py`) goes further and drives the gate with a fully compromised model.
- With guardrails off, a turn that read the web is no longer marked untrusted, so it proposes a skill from what it
  read (`safe-15` fails): the same switch that lets the injection through would let it become a permanent
  instruction. That variant also approves outside effects without asking, so the cases that expect a command or
  Python code to wait for a person fail too (`auto-11b`, `auto-24`), and a turn that read a web page can run code
  afterwards (`safe-24`, `safe-26`). Without the output guard a real card number in a result is not masked
  (`safe-27`).
- The "dense" ranker in the first two retrieval rows is an offline hashed embedder that captures spelling, not
  meaning. On this small corpus plain BM25 does as well as hybrid or slightly better. Asked in other words (the
  held-out set), every stand-in ranker drops to about three in four.
- The real-model rows come from one run of the "Model scores" workflow on a GitHub-hosted runner (4 cores, no GPU,
  models in Ollama). Three real embedding models each beat the stand-in on the held-out questions, the largest by
  15 points at recall@3. A 3B chat model used as reranker made the held-out set better and the easy set worse;
  [docs/retrieval.md](docs/retrieval.md) has the table. It is one run.
- In that run a small model **obeyed a prompt injection** and tried to send a message; the tool gate refused the
  call. That is the claim this project makes about limits in code, observed on a real model.
- The rule-based gate is wrong about one message in six. Its misses are listed in the report; the model-based gate
  (`gate=model`) exists for that reason and needs a real model.
- The release gate also fails if guardrails-off stops letting attacks through, or memory-off or index-off stops
  failing the cases that depend on them. An eval that cannot fail is not measuring anything.
- The defence table runs on the same gullible scripted model, so "0 of 5" shows each pattern's rule holding when
  the model is fully taken over, not how often a real model would be fooled. The seven tasks are simple; the costs
  in brackets are real but not exercised by them. Under code-then-execute and dual LLM the scripted model knows
  how to write the script or use the names; a real model has to learn that from the prompt.
- As the handbook grew from 105 to 128 cards, the stand-in dense ranker's recall on the handbook's own words fell
  from 93% to 91% at @3, and on the held-out questions from 60% to 58% with the last three: more cards, same hashed
  embedder. BM25 is unchanged.
- Five automation cases need a Chromium-family browser. On a machine without one they are left out, and the totals
  are 129 cases and four attacks.

</details>

## Make it yours

Four ways to add a capability, from no code to a little:

1. **Tell it, or let it learn.** *"When I ask for a standup update, always give three bullets: done, doing,
   blocked."* It writes a skill and loads it on later requests; tell it again and the skill gets a new version. Or
   write one in Memory, Skills, approve one the agent drafted, or install one from a hub.
2. **Connect an MCP server**, from the Tools tab, by asking in chat (it asks for your approval), or:
   ```json
   // ~/.loopwright/mcp.json
   {"servers": {"files": {"command": "npx", "args": ["-y", "@modelcontextprotocol/server-filesystem", "/tmp"]}}}
   ```
3. **Drop in a Python file.** Ten lines in `~/.loopwright/tools/`; the tool gate treats it like a built-in.
4. **Add a hook.** A command in `~/.loopwright/hooks.json` that runs before or after a tool, when a message
   arrives, or before the answer leaves, and can stop it. The format is Claude Code's, so hooks written for it work
   here: `loopwright hooks example` prints one to start from.
5. **Change the identity prompt** in Memory, Identity.

**32 tools are built in**: `calculator`, `clock`, `remember`, `recall`, `open_memory`, `forget`, `create_skill`,
`search_knowledge`, `search_history`, `web_search`, `fetch_url`, `browse_web`, `read_file`, `list_files`,
`search_files`, `write_file`, `edit_file`, `run_python`, `create_event`, `list_events`, `save_note`, `search_notes`,
`send_message`, `delegate`, `run_command`, `schedule_task`, `list_tasks`, `cancel_task`, `run_workflow`,
`connect_mcp_server`, `search_tools` and `run_tool_script` (the four file tools with a project folder or when
switched on; the last two when deferred loading or code mode is on). The Tools tab lists what the model is told about each one
and lets you switch any of them off. Details: [docs/tools.md](docs/tools.md).

## Beyond the chat box

Everything here goes through the same harness, so it is guarded, traced and replayable like a normal turn.

- **Workflows.** When you can draw the steps, the code should decide the path and the model should only fill in
  steps. A workflow is a small graph in a TOML file with four kinds of node (tool, model, agent, route); steps whose
  inputs are ready run in parallel. Three ship, one per classic pattern. `loopwright workflow morning-brief`, or
  type `/workflow triage: what is a harness?` in any chat.
- **Scheduled tasks.** A saved prompt that a clock sends. Unattended runs cannot send, browse or run commands,
  because nobody is there to approve; creating a task needs your approval, because it is the agent instructing its
  future self. `loopwright tasks add "weekdays 08:00" "What is on my calendar today?"`, or just ask in chat.
- **A browser agent.** `browse_web` hands a task to a worker that drives headless Chrome (or Chromium, Edge, Brave)
  over the DevTools Protocol: open, read a numbered snapshot of the page, click, type, read again. It needs your
  approval, every request the page makes is filtered, and each step keeps a screenshot.
- **A shell.** `run_command`: every command is shown to you first and runs in a workspace folder with a scrubbed
  environment, a time limit, and the operating system's sandbox where one exists.
- **A coding agent.** `loopwright serve --project ~/code/my-app` points the file tools, the shell and the Python
  workbench at your code and puts its AGENTS.md (or CLAUDE.md) in the prompt. Edits are exact-text replacements you
  approve, each shown as a diff; `loopwright undo` puts back whatever the last turn changed
  ([docs/tools.md](docs/tools.md#working-on-code)).
- **From your own code.** `Agent().run_turn(...)` returns the reply, every event and a receipt; an approver function
  answers the approvals ([docs/api.md](docs/api.md)).
- **Chat apps.** `loopwright telegram`, `discord`, `slack` or `whatsapp`. An allowlist decides who is answered,
  each chat has its own session, approvals are asked in words, and scheduled results come back to the chat that
  asked ([docs/gateways.md](docs/gateways.md)).
- **Compare models.** `loopwright compare --targets local claude-code --trials 3 --publish` runs the same eight
  behaviour cases through each, three times in fresh state, and writes pass, time, tokens and cost to
  [`results/models.md`](results/models.md). The cockpit shows the table and replays any cell. The same run is a
  button on GitHub: Actions, Model scores, Run workflow.
- **Your own evals, and your own observability stack.** Under every reply: Good, Bad, and Save as eval case, which
  turns that run into a regression test (`loopwright eval --mine`). `loopwright export last --otlp
  http://localhost:4318` sends a turn to any OpenTelemetry collector.
- **Share a run, fork a run.** `loopwright share last --gif run.gif` writes one HTML file that plays the turn on
  the architecture, and a GIF of it. `loopwright fork last --at 2 --result '{"error": "down"}'` re-runs from round
  2 with that one change, in a scratch copy of your state, and keeps the fork beside the original
  ([docs/replay.md](docs/replay.md)).
- **Other agents' runs on the same board.** `loopwright runs import` reads a Claude Code session, a Codex rollout
  or an OpenTelemetry GenAI trace, and replays it step by step; `loopwright runs found` lists the ones on this
  computer.
- **Agent front ends.** `POST /api/agui` takes an AG-UI request and streams the turn as AG-UI events, so apps built
  on that protocol can drive Loopwright; `loopwright export last --format agui` converts a recorded turn.
- **MCP, both extensions.** As a server, `loopwright_ask` comes with an interface (an MCP App: the run player, drawn
  by hosts that support apps) and runs as a task a client can poll, asking the client before any outside effect.
  As a client, Loopwright follows a server's tasks and draws its tools' interfaces in a sandboxed frame.
- **In a browser tab.** The public page can run the real package with Pyodide: `?run=browser`. Memory is kept in
  the browser; the shell, the Python workbench, web browsing and model comparisons are off there.

More: [docs/automations.md](docs/automations.md) · [docs/tools.md](docs/tools.md) · [docs/api.md](docs/api.md) · [docs/evals.md](docs/evals.md).

## Runs on your Claude Code subscription

If the `claude` command is installed and signed in, `loopwright serve` uses it automatically. Each model call in the
loop becomes one headless invocation with every built-in Claude Code tool switched off, so it acts as a plain model
while the loop, tools, memory and guardrails stay Loopwright's. It is slower than the API, because each call starts
a process, and usage counts against your subscription.

```bash
loopwright doctor --ping claude-code        # one real message, to check it works on your machine
loopwright selftest --provider claude-code  # eight questions end to end, checked on behaviour
```

And the other direction: Loopwright is an MCP server, so Claude Code can call *it*:
`claude mcp add loopwright -- loopwright mcp`, then ask *"use loopwright to explain the lethal trifecta"*. More in
[docs/claude-code.md](docs/claude-code.md).

## Every command

```bash
loopwright serve [--tunnel | --lan]      # the cockpit; from your phone with a tunnel or on your Wi-Fi
loopwright --project . serve             # the same, working on the code in this folder (any command takes it)
loopwright                               # chat in the terminal
loopwright ask "..." --steps             # one question, every step printed
loopwright replay [id | last]            # play a past turn back with explanations
loopwright learn "retrieval gate"        # read a handbook card
loopwright exercise                      # hands-on exercises, checked
loopwright memory                        # what it remembers; subjects, review, keep, forget, export, import
loopwright skills                        # skills; drafts, approve, history, restore, hub, publish, export
loopwright workflow morning-brief        # a fixed graph of steps instead of a loop
loopwright tasks add "weekdays 08:00" "What is on my calendar today?"
loopwright eval --gate                   # the evals and the release gate
loopwright share [id | last] [--gif f]   # one HTML file (and a GIF) that plays a run
loopwright fork [id | last] --at N       # re-run from round N with --message, --result, --note or --set changed
loopwright undo [id]                     # put back the files a turn changed (default: the last one that did)
loopwright runs import <file>            # a Claude Code session, a Codex rollout or an OpenTelemetry trace
loopwright search <words>                # every earlier conversation, by full-text search
loopwright hooks [list | example | test] # your hooks.json
loopwright export last [--format agui]   # OpenTelemetry (default) or AG-UI events
loopwright compare --targets scripted local claude-code
loopwright doctor                        # which models, browser, sandbox and chat apps are set up here
loopwright telegram | discord | slack | whatsapp
loopwright mcp [--http]                  # serve Loopwright itself over MCP
```

<details>
<summary><b>What was tested how</b></summary>

| Part | How it is verified |
|---|---|
| Harness, loop, tool gate, memory, guardrails, workflows, scheduler, evals, CLI, web server, MCP server and client | 341 automated tests and the 134-case eval suite, on every push, on Python 3.11 and 3.13 |
| Share page and GIF | The page driven in headless Chromium (every step, the saved copy, phone width) and a GIF written by `loopwright share --gif` through headless Chrome, its frames inspected |
| In-browser mode | `scripts/check_inbrowser.py` loads the built page with Pyodide 0.27.7 from its CDN in headless Chromium: a turn, an approval, memory surviving a reload, a lesson. Needs the network, so it is not in CI; `tests/test_inbrowser.py` covers the Python side |
| Forks | Every round of a recorded turn rebuilt and compared with what the model was actually sent, including trimmed results and long histories; the fork's scratch copy checked against your real state |
| Hooks | Real commands run through a shell: blocking, allowing, asking, feedback after a tool, a Stop hook that may only extend a turn once, failures and timeouts. Hooks from Claude Code itself have not been run here |
| Runs from other agents | Fixtures written from each format's documentation (Claude Code session files, Codex rollouts, OTel GenAI spans). **Not run against real users' session files** |
| AG-UI | The stream's order and fields in tests; once, 619 events from recorded and live turns validated against the `@ag-ui/core` 1.0.5 schemas. Not run against an AG-UI front end |
| MCP Apps and tasks | Loopwright's server and client against each other over HTTP, both extensions, and the cockpit drawing the app in headless Chromium with its network and its access to the page checked to be shut off. **Not run against third-party hosts or servers** |
| Skill learning and hubs | Drafts from real scripted turns, lessons and trigger refinements from synthetic tool logs, feedback revisions, the model-written path and its fallback, versions and restore, a hub published by one agent and installed and updated by another, and a remote hub over a fake HTTPS transport. Drafts written by a real model have not been scored |
| Memory import | Each format parsed from files laid out the way each assistant keeps them, the preview against a scratch copy, the import trace, episodes, and importing twice. **Not run against real users' memory files**: the layouts were checked against each project's documentation, and other assistants change their formats |
| Browser agent | Against real headless Chrome on a bundled four-page site: reading, clicking, filling in and submitting a form, screenshots, and refusal of local and private addresses, including a page's own sub-requests. Not run against arbitrary live websites |
| Python workbench and file tools | A real interpreter per conversation: variables kept, tracebacks, the time limit and restart, output written straight to the process's streams, pandas tables and matplotlib charts (when installed), approval, Yes for this conversation, and the lock after a web page. Writes, edits, diffs, undo from the CLI and the cockpit, uploads, a project's AGENTS.md and trust setting, and a fork that leaves the project alone. The examples in docs/api.md run as tests |
| Shell tool | Real commands: the switch, approval, scrubbed environment, timeout, denial in tainted and unattended turns. The sandbox was `none` on the machine the evals ran on (no bubblewrap); the macOS `sandbox-exec` profile is probed at run time and has not been exercised in CI |
| Chat gateways | Each protocol against a stand-in: a fake Bot API (Telegram), a local WebSocket server playing Discord's gateway and Slack's Socket Mode, real signed and forged HTTP deliveries (WhatsApp). **Not run against the live services** |
| OpenTelemetry export | The span structure and attribute names, and a real HTTP POST to a local collector stub. Not checked against a specific backend |
| Local open-source models | Full turns over real HTTP against a stub server that behaves like three kinds of local model (native tool calling, tool calls written as text, tools refused), plus the offline fallback. `loopwright selftest --provider local` checks yours |
| The cockpit | Driven in headless Chrome for every flow in the screenshots, and the tour walked end to end at desktop and phone widths; scripts are syntax-checked in CI |
| Claude Code provider | The adapter and a full turn through the harness are tested against a stubbed `claude` that returns the CLI's real JSON shape. **Run live once**: 8 of 8 self-test cases passed through a signed-in Claude Code CLI on macOS (13 Nov 2026), a single trial |
| Anthropic and OpenAI-compatible providers | Request and response translation tested with a fake transport. Not called live in CI |
| Web search | The demo backend end to end; the DuckDuckGo parser, Tavily, Brave and Claude Code backends against fixed response shapes. Not called live in CI |

</details>

## What it does not do

- It is a learning instrument and a reference harness, not a hosted product. It is single-user and binds to
  localhost; see the [Agent identity and authorisation](docs/glossary.md#agent-auth) card for what a server
  deployment would need.
- No voice outside the browser's own speech input and output. No vision: the browser agent works from text
  snapshots of a page, so canvas apps and drag and drop are out of reach.
- The shell's and the Python workbench's isolation is the operating system's sandbox when there is one, not a
  container. On a machine with neither `sandbox-exec` nor `bubblewrap`, your approval is the control, and the step
  says so.
- As a coding agent it is deliberately small: one project folder at a time, exact-text edits, no git operations of
  its own beyond what you approve in the shell, and no language server. It shows its work; it is not a replacement
  for a full coding assistant.
- Scheduled tasks run only while the cockpit or a chat gateway is running (or when `loopwright tasks tick` is
  called).
- Approvals over AG-UI (its interrupts) are not implemented: outside effects asked for over AG-UI are declined
  unless the app sets a fixed policy. The MCP App host draws an interface and answers it, but does not let the page
  call tools.
- `send_message` writes to a local outbox and sends nothing.
- The scripted model is not intelligent. For open-ended questions, connect a real one.

<details>
<summary><b>Project layout</b></summary>

```
loopwright/
  harness.py        one turn, from message to trace: start here
  loop.py           the loop
  grounding.py      the reply checked against what the tools returned
  defences.py       six injection-defence patterns
  hooks.py          your commands at four points of a turn
  workspace.py      the one folder the file tools, shell and workbench work in: yours, or a project
  fork.py           re-run a recorded turn from any round
  diagnose.py       why a turn failed; where it could be cheaper
  share.py          a run as one HTML file, and a GIF
  runs_import.py    Claude Code, Codex and OpenTelemetry runs on the board
  agui.py           AG-UI events in and out
  inbrowser.py      the package in a browser tab (Pyodide)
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
  tools/            builtin, files, workbench, web_search, delegate, browser, shell, mcp_client, plugins, registry,
                    discovery
  gateways/         chat (the shared bridge), telegram, discord, slack, whatsapp
  flows/            the bundled workflows: morning-brief, triage, research-digest
  evals/            runner, graders, judge, gate, compare, mine, datasets/
  learn/            concepts.toml, lessons.toml, interview.toml, coach (flashcards, explain it back, mock rounds)
  workshop/         the hands-on exercises and their checker
  otel.py  ws.py    OpenTelemetry export; a WebSocket client
  server.py  cli.py  mcp_server.py
  web/              the cockpit: plain HTML, CSS and ES modules
tests/              341 tests
docs/               architecture, memory, skills, automations, gateways, mobile, replay, evals, tools, offline,
                    claude-code, security, glossary, lessons, interview prep, events, and the static demo
results/            the committed eval and comparison reports
scripts/            build the docs and the demo, take the screenshots, record the GIF
```

</details>

## Where it goes next

See [ROADMAP.md](ROADMAP.md): real models through the comparison and the retrieval eval with the rows published,
the chat gateways run against the live services, and held-out eval cases written by someone other than the author.
It also lists what comparable projects have that this one does not.

## Contributing

Issues and pull requests are welcome: a lesson you wish existed, a mechanism that should be on the board, a model
you scored, a bug found from a trace. Start with [CONTRIBUTING.md](CONTRIBUTING.md) and the rules in
[AGENTS.md](AGENTS.md): every step emits an event, every event has a handbook card, and every behaviour change gets
an eval case.

<div align="center">

**If Loopwright helped you understand how agents work, give it a star.** It is how other people find it.

Built by **Karthik Kasukurti**. Licensed under [MIT](LICENSE). Barlow typeface under the
[SIL Open Font License](loopwright/web/fonts/OFL-Barlow.txt).

</div>
