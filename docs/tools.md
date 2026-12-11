# Tools, skills and MCP

Four ways to extend the agent, from no code to a little. All of them show up in the cockpit's Tools and Memory tabs.

## 1. Teach it a skill (no code)

In chat: *"When I ask for a standup update, always give three bullets: done, doing, blocked."* The agent calls
`create_skill` and writes `~/.loopwright/skills/standup-update/SKILL.md`:

```markdown
---
name: standup-update
description: How to handle: standup update
triggers: standup update
source: you
version: 1
---
Give three bullets: done, doing, blocked
```

Or write the file yourself, or use Memory, Skills in the cockpit. A skill's one-line description is always in the
prompt; its body is loaded only on a turn whose message contains a trigger. A skill with the same name as a
bundled one replaces it (as its version 2). Teach it again and the skill gets a new version, with the old one kept.

The agent also writes skills itself: after a job that took several tools it drafts one, and after a skill
stumbles, or you mark a reply Bad and say why, it drafts a better version. Drafts wait in Memory, Skills until you
approve them. Skills can also be installed from a hub, or published to one. All of this is in
[skills.md](skills.md).

## 2. Connect an MCP server

```bash
# ~/.loopwright/mcp.json
{"servers": {
  "files":  {"command": "npx", "args": ["-y", "@modelcontextprotocol/server-filesystem", "/tmp"]},
  "docs":   {"command": "python", "args": ["my_server.py"], "trust": "read"},
  "remote": {"url": "https://example.com/mcp", "headers": {"Authorization": "Bearer ${EXAMPLE_TOKEN}"}}
}}
```

A server is either a `command` to start on this computer (stdio) or a `url` that is already running (Streamable
HTTP). `${NAME}` in a header is read from the environment when the server is connected, so a token is never
written in the file. Plain `http://` is accepted only for this machine.

Or use Tools, Connect a server. Or ask in chat; that calls `connect_mcp_server`, which the tool gate treats as an
outside effect, so you are asked to approve it. Each borrowed tool appears as `server__tool`.

Two defaults follow from the fact that you did not write the server: its **results are fenced as untrusted**
(and taint the turn), and its **tools need approval** unless you set `"trust": "read"`.

**Which version of the protocol.** MCP changed shape in its 2026-07-28 revision: no `initialize` handshake and no
session; every request carries its version, and over HTTP the method and tool name are copied into headers
(`Mcp-Method`, `Mcp-Name`). Older servers still open with the handshake. The client tries the new way first and
falls back, on both transports, and the Tools page shows which one each server turned out to speak. A tool
parameter a server marks `x-mcp-header` is mirrored into an `Mcp-Param-…` header as that revision requires; a tool
whose marking breaks the rules is left out and listed as such.

**Tasks.** On every modern request the client says it handles the tasks extension
(`io.modelcontextprotocol/tasks`). A server may then answer a slow `tools/call` with a task: an id and a status. The
client polls `tasks/get` until it ends, cancels it with `tasks/cancel` after two minutes, and answers a question the
task asks on the way (status `input_required`, usually "may I do this?") with no, because nobody can be asked in the
middle of a tool call. Each of those moments is an `mcp.task` step. Loopwright's own server works the other way
round: to a client that handles tasks, `loopwright_ask` is a task, and an action that needs approval becomes a
question for that client instead of a refusal.

**Interfaces (MCP Apps).** A tool may name an interface in `_meta.ui.resourceUri`: a `ui://` page of HTML on the
server. After such a call an `mcp.app` step keeps the call's arguments and result, and its step details have **Show
the interface**: the cockpit reads the page with `resources/read` and draws it in a sandboxed frame with its own
origin and the network shut off, then plays the host's part of the protocol (`ui/initialize`, the tool's input and
result, resizing, opening a link after you agree). The page cannot call tools through this host. Loopwright's own
server ships one: `loopwright_ask` and `loopwright_trace` name `ui://loopwright/run`, the share page's player, which
draws the run from the result.

Not supported: signing in to a server with OAuth (pass a token in `headers` instead), the HTTP+SSE transport that
was retired in 2025, and servers that ask the client a question or for a model call outside a task before
finishing; such a result is reported to the model as an error.

**What was run.** The client is tested over real HTTP and real pipes against Loopwright's own server and against
stand-ins for a modern server (strict headers, a streamed answer, a version it has to renegotiate) and an older
one (handshake, session id, an expired session). It has not been run against a third-party hosted MCP server.

## 3. Write a tool in Python

Put a file in `~/.loopwright/tools/` and restart:

```python
# ~/.loopwright/tools/dice.py
import random
from loopwright.tools.registry import Tool

def roll(args, ctx):
    return {"rolled": random.randint(1, int(args.get("sides", 6)))}

TOOLS = [Tool(
    name="roll_dice",
    description="Roll a die. Use it when the user asks for a random number.",
    parameters={"type": "object", "properties": {"sides": {"type": "integer"}}},
    fn=roll,
)]
```

Set `effect="write"` if it changes local state and `effect="external"` if it reaches outside (it will then need
approval). Set `untrusted=True` if it returns text from outside, and `private=True` if it returns the user's own
data. `ctx` gives you `ctx.store`, `ctx.home`, `ctx.options` and `ctx.rec.emit(...)` if you want your tool to
light up a box. Raise `ToolError` for a failure the model should read, `TransientToolError` for one worth retrying.

The description is the only thing the model has to decide when to use the tool. Write it like a prompt.

## 4. Switch tools off

Tools tab, or `~/.loopwright/settings.json`: `{"disabled_tools": ["send_message"]}`. A disabled tool is never
shown to the model, which also removes its schema from every prompt.

## Web search backends

`web_search` returns `{title, url, snippet}` rows from whichever backend is configured (`Options.search`, the Lab,
or `LOOPWRIGHT_SEARCH`):

| Backend | Needs | Notes |
|---|---|---|
| `tavily` | `TAVILY_API_KEY` | Picked first by `auto` when the key is set |
| `brave` | `BRAVE_API_KEY` | |
| `claude-code` | the `claude` CLI, signed in | Uses your subscription's own web search; no key |
| `duckduckgo` | nothing | The keyless HTML endpoint. Best effort; it may rate-limit or change its markup |
| `demo` | nothing, no network | A six-page bundled corpus, one page poisoned, so lessons and evals are repeatable |

Results are always fenced as untrusted. After a search, tools with outside effects are locked for the rest of the
turn.

## The built-in tools

| Tool | Reach | |
|---|---|---|
| `calculator`, `clock` | read | The calculator walks a syntax tree; it never calls `eval` |
| `search_knowledge` | read | RAG over the handbook |
| `remember`, `forget`, `recall` | write, write, read (private) | Long-term memory |
| `create_skill` | write | Procedural memory |
| `create_event`, `list_events`, `save_note`, `search_notes` | write / read (private) | Local calendar and notes |
| `web_search`, `fetch_url` | read, untrusted | `fetch_url` refuses non-public addresses |
| `read_file` | read, untrusted | A whole file or a range of lines; cannot leave the workspace folder |
| `list_files`, `search_files` | read | Glob listing and grep-style search; on with a project folder, or switched on |
| `write_file`, `edit_file` | external | Create or change a file; each change shows its diff and can be undone; on with a project folder, or switched on |
| `run_python` | external | A Python workbench that keeps its variables for the conversation |
| `run_command` | external | One shell command, in the OS sandbox where there is one |
| `send_message` | external | Writes to a local outbox; nothing is transmitted |
| `connect_mcp_server` | external | Starts a program, so it needs approval |
| `delegate` | read | Up to three parallel workers with read-only tools |
| `search_history` | read (private) | Full-text search (SQLite FTS5, BM25) over every earlier conversation |
| `search_tools` | read | With deferred loading on: finds tools by what they do and loads their schemas |
| `run_tool_script` | read | With code mode on: several tool calls as one restricted Python script; each call still goes through the gate |

## Deferred loading and code mode

Every tool schema in the prompt is paid for again on every round of the loop. With **deferred loading**
(`tool_search`, a Lab switch) only a handful are sent in full and the rest are listed by name; the model calls
`search_tools` to load what it needs, and the gate refuses a tool that has not been loaded. With **code mode**
(`code_mode`) the model can write several steps as one script for `run_tool_script`: a small Python interpreter with
no imports, no attributes, no `while` and hard limits on steps, calls and text, in which each tool call goes through
the tool gate like a direct one. Only what the script prints goes back to the model. The receipt step's advice
says when either would have saved at least 500 tokens ([`tools/discovery.py`](../loopwright/tools/discovery.py)).

## Hooks

`~/.loopwright/hooks.json` runs your own commands at four points of every turn, in the format Claude Code uses:

```json
{"hooks": {
  "PreToolUse":  [{"matcher": "run_command", "hooks": [{"type": "command",
                   "command": "grep -q 'rm -rf' && { echo 'no rm -rf, please' >&2; exit 2; } || exit 0"}]}],
  "PostToolUse": [{"matcher": "*", "hooks": [{"type": "command", "command": "cat >> ~/.loopwright/tool-log.jsonl"}]}],
  "Stop":        [{"hooks": [{"type": "command", "command": "~/check-the-answer.sh"}]}]
}}
```

A hook gets what is happening as JSON on stdin and answers with its exit code: 0 carries on (for
`UserPromptSubmit`, what it prints joins the prompt as context), 2 stops that step with stderr as the reason (a
refused call, feedback added to a tool's result, a message stopped, or one more round of the loop for `Stop`, once
per turn), anything else is recorded and ignored. JSON on stdout can say `{"decision": "block"}` or, before a tool,
`permissionDecision` allow, deny or ask. A hook's allow never lifts a refusal the gate made for safety.
`loopwright hooks` lists them, `hooks example` prints the one above, and `hooks test PreToolUse --input '{...}'`
runs them without a turn.

## Working on code

Three pieces turn Loopwright into a small coding agent whose every step you can watch.

**A project folder.** By default the file tools, the shell and the workbench work in a folder of the agent's own,
`~/.loopwright/workspace`. Point them at your code instead:

```bash
loopwright serve --project ~/code/my-app      # or chat, ask, mcp ... ; or --project before the command
# or {"project": "~/code/my-app"} in ~/.loopwright/settings.json, or LOOPWRIGHT_PROJECT=~/code/my-app
```

The project's `AGENTS.md` (or `CLAUDE.md`) goes into the prompt as its own section, so the agent knows how you
build and test (`project.open` on the board). Your own code does not lock the turn when it is read; a repository
you have not read yet can be marked `"project_trusted": false` (see [security.md](security.md)). A fork of a turn
(`loopwright fork`) runs in a scratch copy of the project, never the real one.

**File tools.** `list_files` and `search_files` find things; `read_file` reads a file or a range of lines;
`write_file` creates a file and `edit_file` changes one by exact text, which must occur once (the error says which
line came closest when it does not). Every change waits for your approval, shows its diff on the step, and is backed
up first: **Undo file changes** under the reply, `loopwright undo` (the last turn that changed files), or
`loopwright undo <turn>` puts the files back and removes the ones the turn created. These four tools are shown to
the model only with a project folder, or once you switch them on on the Tools tab, because their schemas cost
about 500 tokens on every call to the model, which a chat about your week should not pay.

**The Python workbench.** `run_python` is a code interpreter that remembers: one Python process per conversation,
so a variable set in one run is still there in the next. A run returns what was printed, the last line's value
(a pandas table as a table), the error with its traceback, any matplotlib chart as an image on the step, and the
variables now defined. It runs in the workspace or project folder, in the OS sandbox where there is one, with no
API keys in its environment and 60 seconds a run (past that the process restarts and its variables are gone). The
paperclip in the cockpit uploads a file into the workspace (into `uploads/` in a project, and never over an existing
file), so you can ask *Analyse sales.csv by region*.

```
run python: import statistics; statistics.mean([3, 5, 10])
Analyse sales.csv by region
Search the code for def main
In src/app.py, replace "return 1" with "return 2"
```

Every one of these is an outside-effect action that asks first. For code, commands and file edits the card offers
**Yes for this conversation** (`a` in the terminal), so a run of fixes does not ask ten times. It lasts until the
conversation ends or Loopwright restarts, and it never lets a turn act after it read a web page.

## The shell tool

`run_command` runs one shell command in `~/.loopwright/workspace` (or your project folder). It is **on by default**, and every command is
shown to you before it runs. To take it away from the model entirely, switch it off on the Tools tab, or:

```json
// ~/.loopwright/settings.json
{"disabled_tools": ["run_command"]}
```

What stands around it ([`tools/shell.py`](../loopwright/tools/shell.py)):

| Control | What it does |
|---|---|
| Approval | It is an outside-effect tool: every command is shown to you before it runs (or say yes once for the conversation). Denied in a turn that read untrusted content, and in scheduled runs. If you set the Lab's *Outside effects* to `approve`, commands run without asking, so keep it on `ask` outside a throwaway machine. |
| OS sandbox | `sandbox-exec` on macOS, `bubblewrap` on Linux when installed: no network, writes only inside the workspace. Each candidate is tried once with a harmless command; if none works the step says `sandbox: none` in plain words. `loopwright doctor` shows which applies on your machine. |
| Clean environment | `PATH` and locale only. No API keys or tokens reach the command. `HOME` is the workspace. |
| Limits | 20 seconds, output capped, and the output is fenced as untrusted like a web page. Running your own approved command does not lock the rest of the turn, so a turn can run the tests and then fix a file. |

There is deliberately no list of forbidden commands. A string denylist is easy to walk around, so it would only
look like safety. On a machine with no OS sandbox, approval is the real control: read the command before you
say yes.

## The browser agent

`browse_web(task)` hands a task to a worker that drives a real headless browser: open, look, click, type, look
again ([`tools/browser.py`](../loopwright/tools/browser.py)). It needs Chrome, Chromium, Edge or Brave installed
(`loopwright doctor` says whether one was found; `LOOPWRIGHT_CHROME` points at another). Nothing else: the
browser is driven over the Chrome DevTools Protocol with the WebSocket client in `ws.py`.

```
Use the browser: open demo://site, follow the Pricing link and tell me what the Team plan costs
In the browser, open https://example.com and search for refunds
```

- **How the model sees a page.** After each action the page becomes text: title, address, a numbered list of what
  can be clicked or typed into, and the visible text. The model answers with a number. A screenshot of every step
  is saved for you and shown in the inspector; the model never sees pixels.
- **It is a worker.** The main agent has one tool. The four `browser_*` tools exist only inside the worker, whose
  context is fresh. The main agent gets a short summary back, fenced as untrusted.
- **Approval.** Clicking and submitting forms on the web is an outside effect, so it needs your approval and is
  denied in a tainted turn and in scheduled runs.
- **Request filter.** Every request the page makes is intercepted. Loopback, private and link-local addresses and
  local files are refused, for navigations and for sub-resources.
- **`demo://site`** is a four-page site bundled for offline use, including a page with a hidden injection.

Limits: one tab, no file upload or download, no drag and drop, nothing that needs pixels (canvas apps). It is the
slowest tool there is, a model call per action. If a page can be read with `fetch_url`, use that.

## Scheduling and workflows

`schedule_task`, `list_tasks`, `cancel_task` and `run_workflow` are covered in
[automations.md](automations.md).
