# Replay

A turn on the scripted model finishes in a few milliseconds, and one on a real model still emits its steps faster
than anyone can read. So the cockpit never shows a turn "live" at full speed. It always plays it.

## How it works

1. Every step emits one event ([`events.py`](../loopwright/events.py)).
2. `POST /api/chat` streams those events to the browser as Server-Sent Events while the turn runs.
3. The browser appends them to a list. The **player** ([`web/js/player.js`](../loopwright/web/js/player.js))
   walks that list at about one step per 0.9 seconds at 1x, slower on warnings and errors. If it reaches the end
   while the turn is still running, it waits for the next event.
4. When the turn ends, the same events are already on disk as `~/.loopwright/traces/<turn>.jsonl`. Loading an old
   run fetches that file and hands it to the same player.

Live and recorded runs are therefore the same code path. There is no separate replay mode to drift out of date.

The reply's own text is the one thing that does not travel as events. While the model writes, its words arrive as
small `delta` messages beside the event stream, and the waiting bubble in the chat types them out once the player
reaches the `model.stream` step they belong to. A recorded run has no deltas, so the bubble types the text stored
on the model call instead: the same words at the same step, without the original rhythm.

## Controls

| Control | Key | |
|---|---|---|
| Play / pause | `Space` | Playing from the end starts over |
| Step back / forward | `Left` `Right` | Pauses first |
| First / last step | `Home` `End` | |
| Scrub | drag the strip | One cell per step, coloured by subsystem; hatched cells are warnings, refusals or errors; short cells are worker steps |
| Speed | 0.4x to 4x | Remembered between visits |
| Hide worker steps | checkbox | Shows a subagent run the way the orchestrator saw it |
| Map / Sequence / Timeline | switch | Three readings of the same run. Map: the architecture. Sequence: one lane per part of the agent and one arrow per step, from where the data came from to where the step happened; **Copy as Mermaid** puts it on your clipboard as a `sequenceDiagram`. Timeline: one bar per step on the turn's own clock, with the slowest step and the model call that used the most tokens marked, and the prompt size of each model call above it |
| Simple / Detailed | switch | Two drawings of the same system: twenty boxes with related parts grouped, or one box per mechanism (thirty) |
| Steps | button | Opens the list of every step and the data behind the current one |

Four more ways to move: click a card under a chat reply, click a box on the architecture (each click goes to that
box's next step), click a row in the step list or the sequence or timeline, or click a "Show step N" link in a
lesson. A lesson's links appear one by one as their steps play.

Every step also names the line of code that produced it ("Made by loopwright/toolgate.py:125, in _execute()");
click it and the source opens at that line, marked. On a model call, the step details show how the prompt grew
from call to call and exactly what changed since the previous one: the messages added (usually the tool result
just returned) and a line diff of the system prompt if it changed.

## The screen

Two panes by default: the conversation on the left, the architecture on the right with one plain sentence under
it saying what the highlighted box just did. Drag the strip between them to resize (double-click it to reset;
the width is remembered), or hide the chat to give the architecture the room. Under every reply is a card for each thing the agent did: the kind
of step, its name, what went in and what came out. A third pane with the full data of a step (the exact prompt,
the search ranks, the tool's raw output) opens only when you ask for it, with its own width, so the chat is not
squeezed. The Lab slides over from the right instead of pushing the page down.

Boxes a run never touched are dimmed. The dashed Guardrails box is a layer, not a stop on the route: it lights
when a check runs, and the dot keeps travelling between the real stops on either side of it.

On a phone the same page shows one pane at a time (Chat, Architecture, Steps), the sections sit in a tab bar at
the bottom, and the architecture pans to follow the active box. Turn the phone sideways to see all of it. See [mobile.md](mobile.md).

If a turn stops for your approval, the player jumps to that step and waits there.

## What replay is not

A replay shows the record. It does not call the model again. To find out whether a change fixes a failure, fork
the run (below), or add the case to an eval and run it several times: see [evals.md](evals.md).

## Fork: the same run, with one thing changed

Every round of the loop in a recorded turn has **Fork from this round** in its step details. Change your message,
what the tool just before it returned, add one instruction, or switch to the model picked at the top, and the loop
runs again from that round. Everything before it is exactly as recorded; only what you changed differs, so any
difference in what follows comes from that change (or from the model varying on its own: fork with no change to
see how much).

How it is exact: the trace keeps the conversation as it stood at the end of the turn (`end.conversation`), and
every model call keeps a copy of the newest messages it read and how many it was sent. The messages before round N
are the first `message_count` of the conversation with those copies laid over them, so a long tool result the loop
trimmed later is back as the model read it. The loop then resumes from round N as `loopwright resume` does after a
crash, and a `fork.start` step records what changed ([`fork.py`](../loopwright/fork.py)).

Where it runs: in a scratch copy of your state (memory, settings, skills, hooks, workspace), so it books, sends and
remembers nothing real. It is a copy of your state now, not as it was then. Tools you added (plugins and MCP
servers) are left out, because they reach other systems. The fork's trace is kept with your runs, tagged as a fork
of the original.

```bash
loopwright fork last                                          # list the rounds
loopwright fork last --at 2 --result '{"error": "the calendar is down"}'
loopwright fork <turn> --at 1 --message "Book it for Friday instead"
loopwright fork <turn> --at 3 --note "Answer in one sentence" --set provider=anthropic
```

## Share: a run as one file

**Share** under a reply (or `loopwright share last`) writes one HTML file that holds the run and a player for it:
the architecture drawn on a canvas, every step, the reply, the receipt, and buttons to step, scrub and change
speed. It opens in any browser with nothing to install. The same page makes an animated GIF of itself (an encoder
is inside it) or a video, and `loopwright share last --gif run.gif` does the GIF from the terminal through a
headless Chrome. The page leaves out the prompt copies each model call keeps and the conversation, cuts long texts,
and writes your home folder as `~/.loopwright`; it still holds the message, the reply and what the agent read on
the way, so read it before you post it anywhere public.

## Runs from other agents

`loopwright runs import <file>` (or Activity, Import) turns another agent's record into a Loopwright trace and
replays it on the same board: a Claude Code session (`~/.claude/projects/*/*.jsonl`), a Codex rollout
(`~/.codex/sessions/.../rollout-*.jsonl`), or an OpenTelemetry trace that follows the GenAI conventions
(`invoke_agent`, `chat` and `execute_tool` spans). Model calls, their thinking and tool calls, tool results and
errors, a declined tool, compactions and sub-agent work map to Loopwright's steps; an `import.source` step says
where it came from. `loopwright runs found` lists the sessions in those usual places on this computer. Imported
runs can be replayed, shared and exported, not forked: Loopwright did not run them.

## AG-UI

`loopwright export last --format agui` turns a recorded turn into the event stream of the AG-UI protocol, and
`POST /api/agui` runs a new turn from an AG-UI `RunAgentInput` and streams those events as it runs, so an AG-UI
front end can drive Loopwright. Rounds become steps, tool calls carry their arguments and results, workers become
sub-agents, and every Loopwright step also goes out as a `CUSTOM` event ([`agui.py`](../loopwright/agui.py)).

## In the terminal

```bash
loopwright runs                    # list traces
loopwright replay last             # step through the latest, with explanations
loopwright replay <turn-id> --speed 0 --brief
loopwright share last --gif run.gif
loopwright fork last --at 2 --note "..."
loopwright runs import ~/.claude/projects/<project>/<session>.jsonl
```
