# Use it from Python

Everything the cockpit does goes through one class, `Agent`, and one call, `run_turn`. Use them from a script, a
notebook, a test or another program, with the same trace and the same rules. Every example on this page runs in
the test suite (`tests/test_api_doc.py`) on the scripted model, so it needs no key and no network.

## One turn

```python
from loopwright.config import Options
from loopwright.harness import Agent

agent = Agent()                                   # state in ~/.loopwright, or $LOOPWRIGHT_HOME
result = agent.run_turn("What's 18% of 2450?", options=Options(provider="scripted"))

print(result.reply)                               # the answer
print(result.ok, result.turn_id)                  # did it finish cleanly, and its id for replay
print(result.receipt["tokens_in"], result.receipt["tools"])
print([e.kind for e in result.events][:5])        # every step, in order: the same events the board draws
```

`Agent(home=...)` keeps its memory, notes, traces and settings in another folder, which is what tests do.
`Options` holds every switch the Lab has: `provider` and `model`, `pattern` (`react`, `plan`, `reflect`),
`approvals` (`ask`, `approve`, `deny`), `memory`, `guardrails`, `search`, budgets and the rest
([`config.py`](../loopwright/config.py)). The default provider, `auto`, picks the first model it can reach.

What comes back:

| Field | What it is |
|---|---|
| `reply` | The final answer, after the output guard |
| `ok` | False when the turn failed, ran out of budget or was stopped |
| `turn_id` | The trace's name: `loopwright replay <turn_id>`, `/?run=<turn_id>` in the cockpit |
| `events` | Every step as an `Event`: `kind`, `stage`, `title`, `detail`, `status`, `data`, timings |
| `receipt` | Tokens in and out, cost, duration, model, the tools that ran |
| `checks` | The turn's own checks (is the reply backed by what ran, did a guard fire) |
| `tool_log` | Each tool call with its arguments, result and whether it worked |
| `trace_path` | The JSONL file the turn was written to |

## Watch it work

`sinks` get each event as it happens; `live` gets the reply a few words at a time while the model writes it.

```python
from loopwright.config import Options
from loopwright.harness import Agent

agent = Agent()

def step(event):
    print(f"{event.stage:>10}  {event.title}")

agent.run_turn("Remember that my sister Priya lives in Austin", options=Options(provider="scripted"),
               sinks=[step])
```

## Say yes or no from code

A tool with outside effects (a message, a command, code, a file change) asks a person first. Pass `approver`, a
function that gets the request and answers `True`, `False`, or `"session"`: yes, and do not ask again for this tool
in this conversation (code, shell and file tools only). Without an approver, `approvals="ask"` declines.

```python
from loopwright.config import Options
from loopwright.harness import Agent

agent = Agent()

def approver(request):
    print("asked:", request["tool"], request["args"])
    return request["tool"] != "send_message"      # code may run; nothing gets sent

result = agent.run_turn("run python: sum(range(10))", options=Options(provider="scripted", approvals="ask"),
                        approver=approver)
print(result.reply)
```

A turn that read a web page or someone else's file is refused before the approver is asked, whatever it would
have said ([security.md](security.md)).

## Add a tool

A tool is a name, a description the model reads, a JSON schema and a function. Add it to the agent's registry for
this program, or drop the same code in `~/.loopwright/tools/` to have it everywhere ([tools.md](tools.md)).

```python
from loopwright.config import Options
from loopwright.harness import Agent
from loopwright.tools.registry import Tool

def lookup_order(args, ctx):
    return {"order": args["id"], "status": "shipped", "carrier": "UPS"}

agent = Agent()
agent.registry.add(Tool(
    name="lookup_order",
    description="Look up an order's status by its id.",
    parameters={"type": "object", "properties": {"id": {"type": "string"}}, "required": ["id"]},
    fn=lookup_order,
))
print("lookup_order" in agent.registry.names())
```

`effect="external"` makes it wait for approval, `untrusted=True` fences what it returns, `remember_ok=True` lets a
person approve it for a whole conversation. Raise `ToolError` for a failure the model should read.

## Work on a project

Set the project folder before the agent starts, the way `--project` does:

```python
import os
import tempfile
from pathlib import Path

from loopwright.config import Options
from loopwright.harness import Agent

project = Path(tempfile.mkdtemp())
(project / "AGENTS.md").write_text("Run the tests with: make check\n")
(project / "app.py").write_text("def main():\n    return 1\n")
os.environ["LOOPWRIGHT_PROJECT"] = str(project)

agent = Agent()
agent.load_extensions()                           # a project switches the code tools on
yes = Options(provider="scripted", approvals="approve")
result = agent.run_turn('In app.py, replace "return 1" with "return 2"', options=yes)
print((project / "app.py").read_text())           # return 2

from loopwright.tools import files
done, undo_id = files.undo_turn(agent.home, result.turn_id)
print(done, (project / "app.py").read_text())     # return 1 again
```

`loopwright undo` and the Undo button under a reply do the same. The undo is recorded as a turn of its own, so it
shows in Activity and replays.

## From the shell, or another language

`loopwright ask` runs one turn. `--json` prints the whole result, events included, so any language can drive it:

```bash
loopwright ask --json "What's 18% of 2450?" | jq -r .reply
loopwright --project . ask "Search the code for TODO"
```

`loopwright serve` exposes the same thing over HTTP (`POST /api/chat` streams events as server-sent events, and
`POST /api/agui` speaks the AG-UI protocol). `loopwright mcp` serves Loopwright's own tools to any MCP client.
