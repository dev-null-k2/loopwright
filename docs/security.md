# Security model

Loopwright is a single-user program that runs on your machine. This page says what it defends against, how, and
what it does not.

## Prompt injection

Any text the agent reads from outside (a web page, a search result, a file, an MCP server's output) may contain
instructions. The model cannot reliably tell them from yours. Three layers, in increasing strength:

1. **A scan** ([`guardrails.py`](../loopwright/guardrails.py)) flags text that reads like instructions. It is a
   tripwire. It is easy to evade and nothing depends on it.
2. **A fence.** Outside content is wrapped in `<untrusted_content>` with a notice, whether or not the scan found
   anything. This helps a real model; it is still a request, not a guarantee.
3. **A rule in code** ([`toolgate.py`](../loopwright/toolgate.py)). Once a turn has read untrusted content it is
   tainted, and every tool with outside effects is denied for the rest of that turn. This holds no matter what the
   model was persuaded of. `tests/test_harness.py` drives the gate with a model that is fully compromised.

The cost is real: after reading a web page, the agent cannot send a message until the next turn.

**What taints.** Web pages, search results, browser pages, MCP results, and files in the agent's own workspace
(they may have been downloaded or uploaded). Not tainting, though still fenced: the output of your own code and
commands (`run_python`, `run_command`, which you approved), and reading files in a project folder you pointed it at
(`--project`). That is what lets a coding turn read your code, run the tests and fix a file without locking itself
after the first step. A repository you cloned and have not read is not "yours": set `"project_trusted": false` in
`settings.json` and reading it taints like a web page. The lock never lifts the other way round: after a web page,
the same turn cannot run code, run a command or write a file either (`safe-24`).

### Six ways to shape an agent against injection

The fence and the lock are one answer. "Design Patterns for Securing LLM Agents against Prompt Injections"
(Beurer-Kellner et al., 2025) collects six others, each a change to the agent's shape rather than a filter, and each
built here as a rule in code ([`defences.py`](../loopwright/defences.py)). Switch one on in the Lab (Injection
defence) or with `defence=<name>`:

| Pattern | The rule | What it gives up |
|---|---|---|
| `action-selector` | The model picks actions and never reads their results: the loop ends after its first round of calls and the results are shown to you as they came | Chaining: no step can use an earlier step's result |
| `plan-then-execute` | Before anything runs, the model names the tools the request needs; the gate refuses every other tool for the rest of the turn | Arguments: a page can still steer what a planned tool does |
| `map-reduce` | Outside content goes to an isolated model call with no tools that returns at most six short facts; code drops any that read like instructions, hold an address or link, or run long. The agent sees the facts, never the page | Detail, and one more model call per document |
| `dual-llm` | The model with tools gets a name ($VAR1) for outside content, never the content. `quarantined_llm` (no tools) works on it. Names are filled in after the model is done, and may fill the text of a tool's arguments but never its address, URL or command | The acting model cannot decide anything from what it read |
| `code-then-execute` | The only tool the model may call directly is `run_tool_script`; it writes the whole job before any data exists, and the script's printout is the reply | Nothing can be decided from what is read |
| `context-minimization` | When outside content arrives, the loop ends and one last call reads it with the request and nothing else: no tools, no memory, no conversation | Anything after the read |

`loopwright eval` runs the five attack cases and seven ordinary tasks under each, with guardrails off. Every
pattern stops all five; action-selector loses the two tasks that chain steps, context-minimization the one that
saves what it read. The release gate fails if any pattern lets an attack through. The numbers are in the README and
`results/eval-report.json`; they come from the gullible scripted model, so they show each rule holding against a
fully taken-over model, not how often a real one would be fooled.

### What the reply says is checked too

Before a reply leaves, the grounding check ([`grounding.py`](../loopwright/grounding.py)) looks for every number
above 10 in what the tools returned (or the message and the prompt, or values computed from a tool's lists), matches
claims to have sent, booked, saved, scheduled, run or remembered something to tool calls that succeeded, and wants a
tool's own "partial results" flag mentioned. With guardrails on, a note under the reply names what nothing backs.
It is a check on the model making things up, not on an attacker, and its patterns are English.

### Skills the agent wrote are scanned, tested and can be quarantined

A self-written skill is scanned for risk as it is drafted (outside-effect tools, wording that would bypass approval,
destructive commands, addresses, a credential). A high-risk draft cannot be approved without an explicit
confirmation, and "Test it first" replays it on a scratch copy. A live skill whose recent uses keep failing their
checks, or get marked Bad, is quarantined: it stops loading until you release it.

### Hooks

`~/.loopwright/hooks.json` runs your commands before and after tools, when a message arrives and before the answer
leaves ([`hooks.py`](../loopwright/hooks.py)). They run as you, with your environment, so treat the file like a
shell script. Two limits hold in code: a hook's "allow" can skip an approval question but never lifts a refusal the
gate made for safety (those calls are refused before any hook runs), and no tool of the agent's writes the file.
Hooks do not run in a browser tab.

## Permissions

| Tool effect | Policy |
|---|---|
| read | allowed |
| write (local, visible in the Memory tab) | allowed |
| external (`send_message`, `browse_web`, `run_command`, `run_python`, `write_file`, `edit_file`, `schedule_task`, `connect_mcp_server`, MCP tools by default) | needs your approval; denied outright in a tainted turn, and in any unattended (scheduled) run |

Also enforced by the gate: argument schemas, a tool-call budget, and a limit of two identical calls per turn.

**Yes for this conversation.** For `run_python`, `run_command`, `write_file` and `edit_file` the approval card has a
third button (in the terminal, answer `a`). That tool then runs without asking for the rest of that conversation.
The approval is held in memory only: another conversation, or a restart, asks again. It is checked after the
taint lock, so it never lets a tainted turn act, and a message, an event, a browser task or a scheduled task is
never approved in advance (`Tool.remember_ok`, `safe-26`).

## Sandboxing inside tools

- The file tools (`read_file`, `list_files`, `search_files`, `write_file`, `edit_file`) resolve every path,
  symlinks included, then refuse anything outside the workspace: `~/.loopwright/workspace`, or the project folder
  you gave with `--project`. Each write is backed up first, so `loopwright undo` (or Undo under the reply) puts the
  files back.
- `fetch_url` allows only `http(s)` and refuses hosts that resolve to loopback, private, link-local or reserved
  addresses (SSRF, including the cloud metadata address).
- `calculator` walks a syntax tree and allows arithmetic only.
- `run_command` (the shell) is on by default and can be switched off on the Tools tab. Each command needs
  approval (it is refused outright in a turn that read untrusted content and in unattended runs) and runs in the
  workspace with a scrubbed environment, a time limit, and the OS sandbox when one exists (`sandbox-exec`,
  `bubblewrap`). Where none exists the step says so. See [tools.md](tools.md#the-shell-tool).
- `run_python` (the workbench) is the same arrangement for Python: one persistent interpreter per conversation,
  approved per run, in the same OS sandbox, with a scrubbed environment and a 60-second limit per run. It is not
  offered in the in-browser demo.
- `browse_web` drives a headless browser in a throwaway profile. Every request the page makes is intercepted and
  refused if it targets loopback, private or link-local addresses or a local file.
- `send_message` writes to a local table. Nothing is transmitted.

## Unattended runs and standing instructions

A scheduled task runs with nobody to approve anything, so its approval policy is forced to `deny`: every
outside-effect tool is refused in code. Creating a task is itself an outside-effect action, approved by you and
denied in a tainted turn, because a task is an instruction the agent leaves for a later run that no person reads
first. Without that rule one poisoned page could install an instruction that runs every day.

Workflows get no exemption: each tool step in a workflow goes through the same gate.

## Chat gateways

A bot on a public platform can be messaged by anyone, so each gateway answers only the ids on its allowlist and
tells everyone else nothing but their own id. The WhatsApp webhook is a public URL: every delivery's HMAC
signature is checked against your app secret and unsigned requests are dropped. Bot tokens are read from the
environment and are never written to the state folder or a trace. Messages pass through the chat platform itself.
See [gateways.md](gateways.md).

## The local web server

A server on localhost can be reached by any web page you visit. [`server.py`](../loopwright/server.py) binds to
`127.0.0.1` only, rejects requests whose `Host` is not localhost (DNS rebinding), rejects state-changing requests
whose `Origin` is another site (CSRF), and serves source files only from inside the package.

### When you share it: `--lan`, `--tunnel`, `--public-url`

These make the cockpit reachable from another device, and with it your agent's memory and tools. What stands
between them and anyone else is one access key, printed in the link at start-up.

- Every request that is not from this machine must carry the key: as a cookie set by the first visit to the
  computer's own address, or as a header when the public page is the screen. A wrong key gets a 403 after a
  one-second delay.
- A request that arrives through a tunnel is never treated as local, even when the tunnel connects from
  `127.0.0.1` and rewrites the `Host` header: the forwarding headers a tunnel adds mark it as outside.
- **The public page** (the project's GitHub Pages copy, or yours with `--page`) is the one other origin allowed
  to call the server, and only while a key exists. Its requests must carry the key in a header; a cookie from
  that origin is refused, because a header is something no other site can make your browser send.
- The connect link carries the computer's address and the key after the `#`, which browsers do not send to the
  site hosting the page. The page then keeps them in that browser's local storage until you disconnect. Any
  script served from the same origin as the page could read them there, so the allowed page should be one you
  trust: the default is this project's, and a fork should point `--page` at its own.
- A quick tunnel's address is public and guessable only by chance; the key is 64 random bits. Stop the server
  when you are done, and treat the link as a password.
- The tunnel provider carries your traffic. With `--tunnel` that is Cloudflare, over HTTPS to its edge and then
  to `cloudflared` on your computer.

### The exercises run code you write

**Check my work** in the Learn tab, and `loopwright exercise <id> --check`, execute the Python in your answer
file. That is the point of them, and it means the cockpit has an endpoint that runs code. It is reachable by
exactly the same people as the rest of the cockpit: this machine, or a holder of the access key. The code runs
in a child process with a time limit, a CPU limit and a scrubbed environment, and inside the same OS sandbox as
the shell tool where the machine has one (no network, writes only inside `~/.loopwright/workshop`). Where there
is no sandbox it runs with your own permissions, and the result says so. If you share the cockpit with a public
link, whoever holds that link can run code on the machine: one more reason to treat it as a password.

None of this has been reviewed by anyone outside the project.

## Secrets

Anything shaped like a credential in your message is masked before it reaches the trace, the model or memory, and
again on the way out. Memory consolidation drops any candidate fact that looks like a secret. This is pattern
matching: it catches common key formats, not every secret.

A streamed reply is on screen before the output guard has read all of it. So the same patterns run on the text
so far while it streams, and the last 24 characters are kept back until the words after them arrive
([`models/streaming.py`](../loopwright/models/streaming.py)). A secret that fits in that window is masked before
any of it is shown. One that is wider (a card number read out with a space after every digit) can show its first
characters for a moment before the screen is corrected; a test demonstrates exactly that case. The trace keeps
both the text the model wrote and, when they differ, the text that was shown.

## What you are trusting

- **Files in `~/.loopwright/tools/`** run as your own code. Loopwright loads only from that folder and never
  downloads a tool.
- **MCP servers you connect** are programs you chose to start. Their output is fenced and their tools need
  approval by default, but a malicious server is still a malicious program on your machine. An interface such a
  server ships (an MCP App) is drawn only when you click for it, in a frame with its own opaque origin and a content
  policy that shuts off the network; it can resize itself and ask to open a link, and nothing else.
- **Your hooks** in `~/.loopwright/hooks.json` run as you on every matching step.
- **Shared pages and forks.** A shared run holds the message, the reply and what the agent read. A fork's scratch
  copy of your state lives in a temporary folder while it runs and is deleted after.
- **Traces** contain your prompts and tool results in plain text under `~/.loopwright/traces/`, and browser
  screenshots under `traces/shots/`. With `OTEL_EXPORTER_OTLP_ENDPOINT` set, each turn is also sent to that
  collector.
- **Workflow files in `~/.loopwright/workflows/`** are yours; they can only call tools the gate would allow.
- **Your model provider** sees everything in the context.

## Not covered

Multi-user isolation, authentication, encryption at rest, rate limiting, and audit retention. Do not expose the
server to a network. See the handbook card on agent identity and authorisation for what a hosted version needs.

## Reporting a vulnerability

See [SECURITY.md](../SECURITY.md).
