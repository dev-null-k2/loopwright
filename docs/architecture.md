# Architecture

Loopwright is one loop with a harness around it, and one rule that makes it observable: **every step emits an
event**. This page follows a turn through the code. The generated companion, [events.md](events.md), lists every
event kind and the box it lands on.

```mermaid
flowchart LR
  You --> Gateway --> GI[Input guardrails]
  Chat[Telegram, Discord, Slack, WhatsApp] --> Gateway
  Clock[Scheduler] --> Gateway
  GI -. "/workflow name" .-> WF[Workflow: fixed graph of steps]
  WF --> M
  WF --> TG
  WF --> GO
  GI --> WM[Working memory] --> SK[Skills] --> PI[Profile, preferences, index] --> RG{Retrieval gate}
  RG -- only if needed --> SM[(Subjects, facts, episodes)]
  M -. open_memory .-> SM
  RG --> CB[Context builder]
  SM --> CB
  CB --> M[Model gateway]
  subgraph Loop
    M -- tool calls --> TG[Tool gate] --> T[Tools] --> TR[Tool-result guard] --> M
    TG -. outside effects .-> H[Human approval]
    T -. delegate, browse_web .-> SA[Subagents and the browser worker]
  end
  M -- answer --> GO[Output guardrails] --> Reply --> Gateway
  Reply -. save .-> WM
  WM -. every few exchanges .-> CO[Consolidation] --> SM
  Reply -. a multi-step job .-> SL[Skill learning: drafts you approve] -.-> SK
  Other[Another assistant's memory files] -. import, previewed .-> CO
  Reply --> Ops[Turn checks, receipt, trace]
```

## One turn

`Agent.run_turn` in [`harness.py`](../loopwright/harness.py) is eight calls:

| Call | Steps | What happens |
|---|---|---|
| `_arrive` | scheduler, gateway, input guard | Who started the turn (a person through some door, or a clock) and the one filter on their text |
| `_prompt_hooks` | your `UserPromptSubmit` hooks | Your commands see the message first; one can stop it, or add context ([`hooks.py`](../loopwright/hooks.py)) |
| `_prepare` | working memory, skills, profile and preferences, the memory index, retrieval gate, subjects opened by name, check-before cues, memory search, deferred tools, context, an injection-defence pattern | Everything that decides what the model will see. Ends with `context.build`, which carries the full prompt and a token count per section |
| `_run_loop` | model, tool gate (with your `PreToolUse` and `PostToolUse` hooks), tools, tool-result guard, checkpoints | [`loop.py`](../loopwright/loop.py): call the model, run what it asks for, append results, repeat. A defence pattern may end it early |
| `_review` | critic | Only with `pattern=reflect`: grade the draft, allow one revision |
| `_stop_hooks` | your `Stop` hooks | One can send the loop round once more, with its reason as the next instruction |
| `_guard_reply` | grounding, output guard | Check the reply's numbers and claims against what ran ([`grounding.py`](../loopwright/grounding.py)), mask secrets, verify citations |
| `_finish` | reply, save, consolidation, skill learning, turn checks, diagnosis, receipt, cost advice, trace | Runs even when the turn failed, so there is always a reply and always a trace. After a successful turn that took several tools, skill learning may write a draft skill, or a draft revision of one that was used; drafts wait for your approval ([docs/skills.md](skills.md)). A failed check is traced back to the layer that caused it ([`diagnose.py`](../loopwright/diagnose.py)) |

`Agent.resume` is the same from `_run_loop` on, starting at a saved checkpoint; [`fork.py`](../loopwright/fork.py)
uses it to re-run a recorded turn from any round with one thing changed, in a scratch copy of the state.

A message of the form `/workflow <name>` takes a different middle: instead of `_prepare`, `_run_loop` and
`_review`, the harness runs `_run_workflow`, which executes a fixed graph from
[`workflows.py`](../loopwright/workflows.py). The beginning and end are the same, so a workflow is guarded,
traced and replayable like any turn.

A model failure (`ModelError`) and any unexpected exception are both caught in `run_turn`. A turn cannot end
without a message to the user and a trace on disk.

## Design decisions worth knowing

**The event is the unit of everything.** [`events.py`](../loopwright/events.py) defines `Event` with a `stage`
(a box on the board) and a `src` (the box the data came from). The trace file, the cockpit, the CLI printer and
the eval graders are four readers of the same list. Adding a mechanism means emitting an event; a test fails
until a handbook card explains it.

**The model never executes anything.** It returns tool calls as data. [`toolgate.py`](../loopwright/toolgate.py)
answers six questions before a function runs, and every "no" becomes a tool result the model can read, never an
exception.

**Limits live in code, instructions live in the prompt.** The identity prompt asks the model to behave. The
rule that a turn which read untrusted content cannot send a message is an `if` statement in the tool gate. A test
drives the gate with a fully compromised model to show the difference.

**Memory is filed by subject, and has a separate write path.** Reading is layered: the profile, preferences and a
one-line-per-subject index are always in the prompt; a subject the message names is opened whole; facts flagged
*check before* join any request of their kind; a hybrid search covers the rest; and the model can open a subject
itself from the index. Writing is two stages: extract candidates (rules offline, one model call otherwise), then
resolve each against the store in plain code as ADD, UPDATE, HOLD (for your OK), ALIAS, NOOP or DROP. Facts are
superseded, never edited, and the store is mirrored as Markdown. [memory.md](memory.md) follows one fact through.

**One neutral message format.** The loop speaks `{role, content, tool_calls}`; each provider in
[`models/`](../loopwright/models/) translates at the last moment. The Claude Code adapter has no native channel
for foreign tools, so it describes them in the system prompt and parses one JSON object back.

**The reply is streamed beside the events, not as events.** When someone is watching, the gateway hands the
provider an `on_text` callback and a [`Streamer`](../loopwright/models/streaming.py) passes each piece of text to
the watcher on the recorder's live channel (`Recorder.say`). The pieces are not recorded: the trace gets one
`model.stream` event when the first words arrive and the totals on the `model.call` that follows, so a replay
can type the reply out again. The provider still returns the whole response, which is why the loop, the evals
and the trace are the same with streaming on or off. The Streamer runs the secret patterns over the text so far
and keeps the last 24 characters back; the full output guard runs on the finished reply as before. With nobody
watching (evals, scheduled tasks, a piped `loopwright ask`) nothing is streamed.

**A worker is the same loop with a different toolset.** `Agent._work` runs `run_loop` with a fresh context, its
own tool registry and its own gate. Research workers (`delegate`), the browser worker (`browse_web`) and a
workflow's `agent` steps are all that one function. What a worker read taints the turn that receives its summary.

**One folder for everything that touches files.** [`workspace.py`](../loopwright/workspace.py) answers "where do
the file tools, the shell, the Python workbench and the hooks work?" once: the agent's own folder, or the project
you named with `--project`. Every path is resolved and checked against it. A project's `AGENTS.md` becomes a prompt
section, and its trust setting decides whether reading it taints the turn. A fork marks its scratch home so it
never resolves to the real project. Each `run_python` call goes to one long-lived interpreter per conversation
([`tools/workbench.py`](../loopwright/tools/workbench.py)); each file change is backed up before it happens, so a
turn's edits can be undone as a turn of their own ([`tools/files.py`](../loopwright/tools/files.py)).

**Who started the turn changes what it may do, and nothing else.** A scheduled task runs the ordinary `run_turn`
with `approvals=deny`. A chat gateway runs it with an approver that asks in words. There is no separate code path
for unattended or remote use to get wrong.

**Every switch is a field on `Options`.** [`config.py`](../loopwright/config.py). The Lab in the cockpit, the
`--set key=value` flag and the eval ablations all set the same fields, which is why an ablation is one line.

## State on disk

Everything is under `~/.loopwright/` (override with `LOOPWRIGHT_HOME`):

```
state.db        SQLite: messages, sessions, subjects, facts (and which turn used each), episodes, calendar, notes,
                outbox, tool_log, checkpoints, scheduled tasks and results waiting to be delivered to a chat, and
                each use of a skill with how that turn went
memory/         a readable Markdown copy of long-term memory, one file per subject, rewritten when it changes
learning.json   your flashcard boxes, explain-it-back answers and mock-round scorecards
traces/         one JSONL file per turn; traces/shots/ holds the browser agent's screenshots and the workbench's charts
workspace/      the agent's own folder for files, commands and Python (unless you set a project)
undo/           a copy of each file before a turn changed it, so `loopwright undo` can put it back
workflows/      your workflow files (bundled ones live in the package)
evals/          mine.jsonl: eval cases you saved from your own runs
compare/        the last model comparison and its traces
feedback.jsonl  thumbs up and down on replies
skills/         your skills, each with history/ (earlier versions); _drafts/ holds what the agent proposed
                (bundled skills and the bundled hub live in the package)
tools/          your Python tools
mcp.json        MCP servers to connect
settings.json   tools you switched off (or opt-in tools you switched on), the skill hubs you added, and a project
                folder ("project", "project_trusted")
IDENTITY.md     your identity prompt, if you replaced it
classroom/      the scratch copy the lessons run in
```
