# Loopwright and Claude Code

They connect in both directions.

## Claude Code as Loopwright's model (no API key)

If `claude` is on your PATH and signed in, Loopwright's `auto` provider picks it when no API key is set.

```bash
loopwright doctor                          # shows which providers are ready
loopwright doctor --ping claude-code       # sends one real message
loopwright serve                           # the Model menu shows "Claude Code subscription"
loopwright ask "..." --provider claude-code --model opus --steps
```

What happens on each model call ([`models/claude_code.py`](../loopwright/models/claude_code.py)):

```
claude -p --output-format json --model sonnet --system-prompt <Loopwright's prompt + tool protocol>
       --tools "" --strict-mcp-config --disable-slash-commands --no-session-persistence
```

- `--tools ""` switches off every built-in Claude Code tool, so it behaves as a plain model. The loop, tools,
  memory and guardrails stay Loopwright's.
- The whole conversation is sent on stdin each time; the call is stateless and nothing is saved to your Claude
  Code history.
- It runs in an empty folder under `~/.loopwright/`, so no project `CLAUDE.md` or settings leak in.
- Loopwright's tools are described in the system prompt and the model is asked to reply with one JSON object:
  tool calls or a final answer. A reply in plain prose is taken as the final answer.
- When you are watching (the cockpit, or `loopwright` in a terminal) the call is made with
  `--output-format stream-json --verbose --include-partial-messages` instead. The CLI then prints one JSON object
  per line while it works, and Loopwright passes the answer on as it grows. Because the model answers in that JSON
  object, only the characters of its `final` string are shown; a tool call shows nothing.

Costs to know about: each call starts a process, so expect a few seconds per loop round; usage counts against
your subscription's limits; and the figure Claude Code reports as cost is shown in the receipt as reported.

`web_search` can also go through Claude Code (`search=claude-code`): one headless call with only `WebSearch`
enabled.

**Status.** The adapter is tested in CI against a stubbed `claude` that returns the CLI's real JSON output shape,
including a full turn through the harness, a prose reply, an authentication error and an overload. CI has no
signed-in Claude Code, so check your own install with `loopwright selftest --provider claude-code`: eight
questions end to end, checked on what the agent did, not on how the model worded it. The exact command line was also run against Claude Code
2.1.323 on a machine with no login: the CLI accepted every flag and returned its JSON authentication error, which
Loopwright reports as "not signed in". The streaming command line was run the same way against Claude Code 2.1.326, with the same result; the streamed
text itself is tested against a stand-in for the CLI that prints the documented `stream_event` lines, and has not
been run against a signed-in Claude Code. That is as far as a machine without an account can go. If your CLI version
rejects a flag, the error says which.

## Loopwright as a tool server for Claude Code (MCP)

```bash
claude mcp add loopwright -- loopwright mcp                                  # Claude Code starts it (stdio)

loopwright mcp --http                                                        # or run it as a local web service
claude mcp add --transport http loopwright http://127.0.0.1:8766/mcp
```

This repository also ships a [`.mcp.json`](../.mcp.json), so opening it in Claude Code offers the server
automatically.

| Tool | Does |
|---|---|
| `loopwright_explain` | A handbook card: what, why, tradeoff, file, interview question |
| `loopwright_list_concepts` | Every term with a one-line definition |
| `loopwright_ask` | Runs one turn and returns the reply plus its step list |
| `loopwright_trace` | The recorded steps of a past turn, with explanations |
| `loopwright_memory_search`, `loopwright_remember` | Loopwright's long-term memory |

Turns started over MCP use the scripted model by default, because the caller is already an LLM; set
`LOOPWRIGHT_PROVIDER` to change that. Tools with outside effects are denied on this channel: there is no human on
it to approve them. A client that handles the MCP tasks extension is the exception: to it, `loopwright_ask` is a
task to poll, and an action that needs approval becomes a question it can answer (`input_required`).

`loopwright_ask` and `loopwright_trace` also name an interface, `ui://loopwright/run` (an MCP App): a host that
draws apps shows the run on the architecture, step by step, from the result's `structuredContent`.

## Claude Code's hooks and sessions, in Loopwright

Hooks you wrote for Claude Code run in Loopwright: `~/.loopwright/hooks.json` takes the same `UserPromptSubmit`,
`PreToolUse`, `PostToolUse` and `Stop` entries, the same JSON on stdin and the same exit codes
([tools.md](tools.md#hooks)). And a Claude Code session can be replayed on Loopwright's board:
`loopwright runs found` lists the ones under `~/.claude/projects`, `loopwright runs import <file>` brings one in
([replay.md](replay.md#runs-from-other-agents)).

The server is hand-written JSON-RPC ([`mcp_server.py`](../loopwright/mcp_server.py)), there to be read: one
function that is the protocol, and two small transports around it, stdio and Streamable HTTP. It answers the
stateless 2026-07-28 revision (no handshake, the version on every request) and the older `initialize` handshake.
Over HTTP it listens on 127.0.0.1 only, checks the `Origin` header so a web page cannot drive it, rejects a
request whose headers disagree with its body, and requires a bearer token if `LOOPWRIGHT_MCP_TOKEN` is set.

**Status.** The test suite connects Loopwright's MCP client to Loopwright's MCP server over both transports.
The HTTP server was also checked with Claude Code 2.1.326's own client: `claude mcp add --transport http` and
`claude mcp list` reported it connected, having sent `server/discover` and `tools/list` in the stateless
2026-07-28 form. A tool call made by a signed-in Claude Code through it has not been run.
