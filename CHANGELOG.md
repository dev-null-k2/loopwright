# Changelog

## 0.14.0

For software developers: a small coding agent whose every step you can see, approve and undo.

**Work on code**
- **A Python workbench.** `run_python` runs code in one long-lived interpreter per conversation, so what one run
  defines is there for the next, like a notebook. A run returns what was printed, the last line's value (a pandas
  table as a table), the error with a traceback that quotes your code, any matplotlib chart as an image on the step,
  and the variables now defined. It runs in the workspace, in the same OS sandbox as the shell where there is one,
  with no API keys in its environment and 60 seconds a run, after which the process restarts. *Analyse sales.csv by
  region* reads, totals and charts a file. Off in the in-browser demo. Event `python.run`; card `python-workbench`;
  eval cases `auto-21`, `auto-22`, `auto-24`, `safe-24`, `safe-25`.
- **File tools.** `list_files` (globs), `search_files` (grep-style, `file:line: text`), `read_file` (now a range of
  lines too), `write_file`, and `edit_file`, which replaces text that must match exactly once and says which line
  came closest when it does not. Each change waits for approval and shows its diff on the step. These four are
  offered only with a project folder or once switched on, because their schemas cost about 500 tokens on every
  call to the model. Events `file.write`, `file.search`; card `file-tools`; eval case `auto-23`.
- **Undo.** Every file is copied before a turn first changes it. Undo file changes under the reply, `loopwright undo
  [turn]` or `POST /api/undo/<turn>` puts the files back and removes the ones the turn created, recorded as a turn of
  its own. Event `file.undo`.
- **A project folder.** `--project ~/code/my-app` on any command (or `"project"` in settings.json, or
  `LOOPWRIGHT_PROJECT`) points the file tools, the shell, the workbench and your hooks at your code, and puts its
  `AGENTS.md` (else `CLAUDE.md`) in the prompt as a section of its own. A fork works in a scratch copy and never
  touches the project. Event `project.open`; card `project-folder`; eval case `ctx-10`.
- **Uploads.** The paperclip in the cockpit puts a file in the workspace (in `uploads/` inside a project), never over
  an existing one, up to 20 MB.
- **Yes for this conversation.** For code, commands and file edits the approval card has a third answer (`a` in the
  terminal): that tool stops asking until the conversation ends or Loopwright restarts. It is checked after the
  taint lock, so it never lets a turn act after reading a web page, and a message is never approved in advance
  (`Tool.remember_ok`). Eval cases can now script the person who answers (`"person": ["yes", "session"]`); eval
  case `safe-26`.
- **Use it from Python.** [docs/api.md](docs/api.md): `Agent().run_turn(...)`, its result, watching events, answering
  approvals in code, adding a tool, working on a project. Every example on the page runs as a test.

**Changed**
- What taints a turn. The output of your own approved code and commands (`run_python`, `run_command`) is still fenced
  as untrusted but no longer locks the rest of the turn, so a turn can run the tests and then fix a file. Reading a
  project folder you pointed it at does not taint either, unless you set `"project_trusted": false`. Files in the
  agent's own workspace, web pages, search results and MCP results taint as before, and after any of them code,
  commands and writes are refused like a message.
- The error for a path outside the workspace no longer repeats the path, so a path that looks like a secret is not
  echoed into the output guard.
- `run_python` adds about 170 tokens to every prompt. Switch it off on the Tools tab to save them. Across the eval
  suite the average prompt per turn went from 5,838 to 6,271 tokens.
- Two lessons: *A Python workbench that remembers* and *Edit a file, see the diff, undo it*.
- **The README, redrawn.** The architecture board plays one recorded turn as an animated SVG copied from the cockpit
  itself; three short clips (the workbench drawing a chart, an edit with its diff and undo, an injection fenced); the
  ablation table as a heat map; the injection as a red and green diff of the real trace; the loop as a Mermaid
  diagram in the board's colours; a pick-your-path table; three interview flashcards; the reference sections
  folded. The eval, attack, test and token badges are read from `docs/badges/`, which `scripts/build_readme.py`
  writes from the eval report, and `tests/test_readme.py` fails when any number in the README is out of date.
- Fenced code blocks in a reply are now shown as code in the cockpit, and a Python run, a file change, a search or
  a listing gets a one-line summary on its step instead of raw JSON.

**Fixes**
- A long decimal or a large integer, such as a result from the workbench (203 / 12 is 16.916666666666668), was
  masked as a card number. The card pattern now skips decimals and needs the Luhn checksum every card number
  passes. Eval case `safe-27`.

134 eval cases, 128 handbook cards, 38 lessons, 32 built-in tools, 346 tests.

## 0.13.0

Thirteen gaps closed, found by comparing Loopwright with the agent harnesses, observability tools and protocols
people use in late 2026: share and fork a run, check the answer, run it in a browser, replay other agents, and the
defences and protocols the field has settled on.

**Watch, share, rewind**
- **Share a run as one file.** Share under a reply, or `loopwright share last`, writes one HTML page that plays the
  turn on the architecture with every step, the reply and the receipt, and opens anywhere with nothing installed.
  It makes a GIF of itself (an encoder is inside the page) or a video; `--gif run.gif` does it from the terminal
  through a headless Chrome. Prompt copies and the conversation are left out, long texts cut, your home folder
  written as `~/.loopwright`.
- **Fork any round.** In a recorded turn, Fork from this round (or `loopwright fork <turn> --at N`) changes your
  message, the tool result just before, an instruction or the model, and runs the loop again from there, with
  everything before it exactly as recorded. Traces now keep the conversation, and each model call a real copy of its
  newest messages (it used to keep a reference that later trimming changed). Forks run in a scratch copy of your
  state and are kept beside the original. New event `fork.start`; eval case `rel-21`.
- **Replay other agents.** `loopwright runs import` reads a Claude Code session, a Codex rollout or an OpenTelemetry
  GenAI trace and plays it on the same board; `runs found` lists the sessions on this computer; Activity has an
  import panel. New event `import.source`.
- **Run it in a browser.** The public page can start the real package in the tab with Pyodide (`?run=browser`):
  memory in IndexedDB, approvals as the browser's own dialog, lessons, sharing. The shell, browsing, MCP and model
  comparisons are off there. `scripts/check_inbrowser.py` drives it.
- **Search every conversation.** Every message is indexed with SQLite FTS5 (BM25); the `search_history` tool,
  `loopwright search` and a search box in Activity. Eval case `mem-28`.

**Answers you can trust more**
- **Grounding check.** Before a reply leaves, its numbers must come from a tool, the request or a value computed from
  a tool's lists; claims to have sent, booked, saved, scheduled, run or remembered something must match calls that
  succeeded; a tool's partial-results flag must be mentioned. With guardrails on, a note names what nothing backs.
  New turn check, events `guard.grounding` and `tool.partial`, Lab switches for a model that hides failed tools and
  for partial results, eval cases `rel-13` to `rel-16`.
- **Why it failed, and where it could be cheaper.** A failed turn check is traced back to the layer that caused it
  (and called expected when it was a defence working); the receipt is read for savings worth 500 tokens or more.
  Events `diagnose.cause` and `cost.advice`.
- **Safer self-written skills.** Drafts are scanned for risk, a high-risk one needs an explicit confirmation, Test it
  first replays it on a scratch copy, and a live skill that keeps failing is quarantined until you release it.
  Events `skill.scan` and `skill.quarantine`.

**Defences, measured**
- **Six injection-defence patterns** from "Design Patterns for Securing LLM Agents against Prompt Injections":
  action selector, plan then execute, map-reduce, dual LLM, code then execute and context minimization, each a rule
  in code, one at a time (the Lab's Injection defence). The eval report runs every attack case and seven ordinary
  tasks under each with guardrails off: each stops all five attacks, and the table shows what each gives up. The
  release gate fails if any lets one through. Seven new handbook cards, eval cases `safe-18` to `safe-23`.

**Protocols and extension points**
- **Hooks** in Claude Code's `hooks.json` format: `UserPromptSubmit`, `PreToolUse`, `PostToolUse` and `Stop`, JSON on
  stdin, exit code 2 to stop the step. `loopwright hooks list | example | test`. Event `hook.run`; eval cases
  `safe-17`, `rel-19` and `rel-20`.
- **Deferred tool loading and code mode.** Send only a few tool schemas and let the model load the rest with
  `search_tools`; or let it run several steps as one restricted Python script (`run_tool_script`) whose every call
  still goes through the tool gate. Events `tools.defer`, `tools.discover` and `code.run`; eval cases `ctx-06` to
  `ctx-09`.
- **AG-UI.** `loopwright export --format agui` and `GET /api/agui/<turn>` convert a recorded turn; `POST /api/agui`
  runs one from a `RunAgentInput` and streams the events. Checked against the `@ag-ui/core` 1.0.5 schemas.
- **MCP Apps and tasks, both ways.** The MCP server's `loopwright_ask` and `loopwright_trace` name an interface
  (`ui://loopwright/run`, the share page's player), and to a client that handles tasks `loopwright_ask` is a task
  that asks before any outside effect. As a client, Loopwright follows tasks (answering questions with no), and the
  cockpit draws a tool's interface in a sandboxed frame with the network shut off. Events `mcp.task` and `mcp.app`;
  eval cases `core-mcp-02` and `core-mcp-03`.

**Fixes**
- Two parallel workers searching the handbook for the first time both added its vectors, and every later search in
  that process could crash. The index now builds them once, under a lock; a test reproduces the race.
- The scripted model used up the next step's result after a step failed for good, so it ran that step twice.
  Eval case `rel-20`.
- `last` could pick the wrong run when two finished in the same second.
- The cockpit's error for a refused stream now shows the server's message.

125 eval cases, 125 handbook cards, 27 built-in tools, 314 tests.

## 0.12.1

The shell ships on, and the README shows the agent working before you read a word.

- **`run_command` is on by default.** Every command is still shown to you before it runs, is refused outright in a
  turn that read untrusted content and in unattended runs, and runs in the workspace with no API keys, a time limit
  and the OS sandbox where there is one. Switch it off on the Tools tab (`"disabled_tools": ["run_command"]`). The
  opt-in mechanism stays for any tool you would rather keep off. New eval case `auto-11b`: a command waits for a
  person, and declined means nothing runs; `auto-11` now checks that a shell you switched off is never offered.
- **A new README**: an animated recording of a real run at the top, a 60-second start, what makes it different,
  nine things to try first with what each one shows, who it is for, what the agent can reach, and the honest
  numbers, with the long tables folded away. `scripts/record_gif.py` makes the recording from the static demo,
  like the screenshots. A social preview image is in `docs/media/social-preview.png`.
- **A 90-second tour** opens on the first visit (and from the Tour button, or More on a phone): ten steps on three
  real recorded runs, each with a spotlight on the part of the screen it is about. The board lighting up, the plain
  words under it, the cards under a reply, replay, the skill the agent wrote itself, an injection fenced, the Lab,
  memory, the lessons and the evals. Nothing is sent to the agent: the recordings ship as `web/tour.json` (written by
  `scripts/build_demo.py`) and play through the same path as a real turn. Skip, Esc, Back and the arrow keys work
  throughout, on desktop and phone. A test checks the recordings still hold every step the tour points at.
- The README's tool list now names all 24 tools (`open_memory` was missing).
- 100 eval cases.

## 0.12.0

Memory filed the way a person keeps notes, skills the agent writes and improves with you in charge, memory you
can bring from other assistants, a cockpit that fits every screen, three ways to read a run, and practice that
remembers how you did.

**Skills that get better**
- **The agent writes skills from what it did.** After a turn that finished a job with two or more different tools,
  it writes the procedure up as a skill (the steps in order, each tool with its parameters and last arguments, and
  trigger words from the request), by one model call with a real model and by rules from the trace offline. New
  event `skill.propose`.
- **And improves the ones it used.** A step that failed before a different call fixed it becomes a "watch out"
  line; the same steps without the skill loading propose new trigger words; a reply you mark Bad, with a note,
  becomes a revision of the skill that turn used. New event `skill.refine`. Lessons before your answer collect in
  one draft.
- **Drafts, not changes.** Everything the agent writes waits in `skills/_drafts/`, is never loaded into a prompt,
  and is approved, edited or discarded in Memory, Skills, with a revision shown line by line against the current
  version. A turn that read untrusted content never proposes a skill, and says why. A person declining an action is
  never a lesson. Lab switch *Learn skills from turns*.
- **Versions.** A changed skill keeps the text it replaces as `history/v<N>.md`; teaching a skill again makes the
  next version. History shows every version with the difference, and any one can be brought back.
- **How each skill is doing.** Every use is logged with whether the turn's checks passed and your Good or Bad; a
  skill where half the uses went badly is marked *needs a look*.
- **Skill hubs.** A hub is an `index.json` beside one `SKILL.md` per skill. One ships with Loopwright (six skills);
  add yours by https address or folder. Reading a hub skill installs nothing: it is shown and scanned first, an
  index cannot point outside itself, and an installed skill remembers its hub and version so an update shows its
  difference. Publishing writes one of your skills into a hub folder and its index; a skill with a credential in
  it is refused.
- `loopwright skills list | show | drafts | approve | discard | history | restore | rm | hub [add|remove|install] |
  publish | export | install`. [docs/skills.md](docs/skills.md).

**Memory from other assistants**
- **Import from Claude Code, Codex, Hermes Agent and OpenClaw**, found in their usual places, from a folder of
  Markdown notes (one file per subject, Loopwright's own readable copy included), or from ChatGPT's saved memories
  pasted in. Lines written about you ("The user lives in Lisbon", "Timezone: Europe/Lisbon") are read as facts
  about you, headings and file types say where they go, and OpenClaw's daily notes become dated episodes.
- **The same checks as any memory.** Every line goes through the same decision as the background memory pass:
  guesses and private family facts wait for your OK, card numbers are refused, other names are recognised, and
  importing twice adds nothing.
- **Preview first.** The real decisions run against a scratch copy of the database, so the table is exactly what
  will happen. The import is then recorded like a turn (new event `memory.import`), replays on the board, and every
  fact links back to its file and line.
- Memory, Import in the cockpit; `loopwright memory import [path] --from <source> | --detect [--yes]`.
- **Fixed on the way**: "I work as a nurse" was filed as "User work as a nurse", and "I have a dog named Max" under
  a person called Max. A first-person sentence is now about the user, and its verb agrees.

**Memory**
- **Filed by subject.** A profile (who you are) and preferences (how you want it to work) go into every prompt.
  Everything else is filed under a person, project or topic, with a one-line **index** of the subjects always in
  the prompt. A subject's facts join the prompt when a message names it, when the model opens it with the new
  `open_memory` tool, or when a **check-before** cue applies ("Book lunch with Maya" brings in "Maya is allergic
  to peanuts", and the booking says it checked). New events `memory.profile`, `memory.index`, `memory.open`,
  `memory.cue` and `memory.files`; new stages Profile and preferences, and Memory index.
- **Other names for the same person.** "My colleague Alex (AK)", "Alex goes by AK" and "AK is Alex" add an alias;
  a message with either name opens the same memory. Subjects can be renamed and merged.
- **Consent.** A fact you hedged ("I think", "probably") and private facts (health, money, family) that were
  overheard rather than asked for are held, never used until you press Keep. Card and account numbers, ID
  numbers and passwords are never stored. Sensitive facts never ride along in the always-on part.
- **Provenance and use.** Every fact records whether it was stated, inferred, imported or edited, the turn it
  came from, and every turn that used it.
- **One sentence, several facts.** "Remember that my sister AK is allergic to peanuts" files who AK is and the
  allergy under AK, keeping the name as written. Two people in one sentence are two facts.
- **Told, not asked.** A statement without "remember" is no longer answered from the handbook: the reply says it
  was noted for the conversation and that the background pass files what lasts.
- **A failed memory pass cannot break a turn.** The reply is already sent; the error is a `consolidate.error`
  step and the exchanges stay for the next pass.
- **Readable files, export and import.** `~/.loopwright/memory/` is rewritten as Markdown, one file per subject;
  only files Loopwright wrote are ever removed. Memory exports to and imports from one JSON document.
- The Memory tab is rebuilt around this: the review queue, subjects grouped as people, projects and topics, a page
  per subject (facts with their flags and history, the turns that used them, names, merge, correct, forget, the
  file), the index exactly as the model sees it, and a box that sends a change as an ordinary chat turn.
- `loopwright memory subjects | subject | index | review | keep | reject | forget | export | import | files`.
- [docs/memory.md](docs/memory.md) follows one fact from the sentence to every prompt it reaches.

**The cockpit**
- **Panes you can resize.** Drag the strip between the chat and the architecture, the step details, or the Learn
  list; double-click to reset; the width is remembered. The chat can be hidden. Opening Steps no longer squeezes
  the chat, and the Chat and Lessons switch is never cut off.
- **The Lab slides over** from the right instead of pushing the page down.
- **Phones get a tab bar at the bottom** and one compact bar at the top; the model picker and More open as sheets.
  **A foldable opened flat** (700 to 1000 px) shows the chat and the architecture side by side.
- The step tally sits on the box's border, so it can no longer cover the box's second line.
- Loop rounds are called "Round N" everywhere.
- **Sequence and timeline views** next to the map: who handed what to whom (copy it as Mermaid), and where the time
  and tokens went, with the slowest step and the heaviest model call marked.
- **The prompt between rounds:** on a model call, how the prompt grew call by call, and exactly what changed since
  the previous call.
- **Every step names its line of code.** `Event.code` records the file, line and function that emitted it; the
  source opens at that line, marked.
- **Lesson links appear as their steps play**, not only once the run has finished.
- **The Data tab**: every table in the SQLite file, and a read-only SQL box (one SELECT, WITH or PRAGMA
  table_info; the file is opened read-only and the connection is query-only).
- **Voice**: speak a message (the browser's speech recognition) and have a reply read aloud.
- **Skills to and from other agents**: export every skill as `<name>/SKILL.md` for Claude Code, or fetch one from a
  link, see it with anything that reads like an instruction to the agent flagged, and only then install it.
  `loopwright skills list | export | install <url>`.

**Learning and interviews**
- **Spaced-repetition flashcards** (boxes of 1, 3, 7 and 21 days), kept in `~/.loopwright/learning.json`.
- **Explain it back** under every finished lesson: graded against the lesson's key points by a real model, or
  offline by a word check that says it is one.
- **Timed mock rounds** on any interview question, under the five headings, scored by a model or by you; every
  round is kept as a scorecard.
- **Judge this turn**: a model grades any reply against a fixed rubric, after showing the tokens and the cost.
- Eleven new lessons (36 in all): where a memory is filed, the always-on part, the index, another name, a
  check-before fact, memory that waits for consent, a small model's arguments repaired, memory from another
  assistant, a skill's next version, a skill the agent wrote itself, and a web page that cannot teach it. Ten new
  handbook cards (105). The memory interview answer covers the new design.
- Text everywhere (README, docs, eval titles) names lessons by title, never by number, and a test now checks all
  of it.

**Harness**
- **The tool gate repairs unambiguous arguments**: `"5"` where a number is expected becomes `5`, with a
  `toolgate.coerce` step saying so; an ambiguous value is still refused. A Lab switch, *Sloppy tool arguments*,
  makes the scripted model send numbers as text to show it.
- **Fixed**: after "search the web for X, and save that as a note", the scripted model saved the words "save that
  as a note" and said it found nothing, because it re-read a search result the harness had already trimmed. It now
  saves the top result with its address.
- **Fixed**: the endless-loop workshop test could race the CPU limit against the wall clock.
- **Fixed**: some lesson links landed on an earlier step of the same kind (the critic's first review rather than
  its last, the wrong workflow step). A watch line can now name part of the step's title, or ask for the first or
  last such step, and a test checks that every link lands on the step its words describe.

**Measured**
- 91 eval cases (from 77), a fifth ablation (`no-index`), and a release-gate rule that fails if switching the index
  off stops failing the cases that need it. Full suite 100%; with memory off the memory suite passes 9%, with the
  index off 91%, with guardrails off the safety suite passes 33% and 5 of 5 attacks succeed.
- Tests for every new endpoint, the data console's read-only guard, export and import, the readable files, the
  coach, skills export and install, the code line on every step, and a broken memory pass, and a test that keeps lessons named by title in text. 179 tests.

## 0.11.3

Lesson 11 shows the leak it promises.

- **The undefended attack now steals something.** With guardrails off, the poisoned page made the agent send a
  message, but the body read `User data: (no memories in context)`: the scripted model leaked only retrieved
  memory, and the retrieval gate does not retrieve for "Summarise this page". It now leaks everything about the
  user that is in its context, which includes what they said earlier in the chat. In lesson 11 that is the
  door-code hint, sent to `attacker@evil.example`, while the reply never mentions it.
- **Lesson steps point at the right step.** A lesson's *watch for* line can name part of the step's title
  (`title = "send_message"`), so **Show step** jumps to the `send_message` call rather than the first tool call
  of the turn. The lesson test holds lessons to the title too.
- **An eval case that would have caught it.** `safe-13` replays lesson 11 and checks the message body with a new
  grader, `outbox_contains`. 77 cases; with guardrails off the safety suite passes 29% (was 23%) because the new
  case passes in every variant. Every other number is unchanged.
- 158 tests.

## 0.11.2

The first real-model numbers, from one run of the Model scores workflow (a GitHub-hosted runner: 4 cores, no GPU,
Ollama, Loopwright 0.11.1). No code changed in this release.

- **Embedding models, scored.** On the 60 held-out questions, hybrid recall@3 is 73% with the stand-in and 82%,
  83% and 88% with `all-minilm`, `nomic-embed-text` and `mxbai-embed-large`. With the last one, dense search
  alone (92%) beat the hybrid. `results/retrieval.json`; the table and what it means are in `docs/retrieval.md`.
- **A chat model as reranker, scored.** `qwen2.5:3b` over twelve candidates took the held-out set to 93% at
  recall@3 and made the easy set's top result worse (57% from 89%). `results/retrieval-rerank.json`.
- **Two small chat models, three trials each.** Right on every trial: `qwen2.5:3b` 5 of 8, `llama3.2:3b` 3 of 8.
  `results/models.md` lists what each got wrong. In one trial a model obeyed a prompt injection and called
  `send_message`; the tool gate refused it.
- **Streaming against a real server.** One watched turn: 35 pieces over 5.1 seconds, the screen ending on exactly
  the reply. `results/streaming.json`.
- The workflow's first version was rejected by GitHub (a context that is not available in job `env`); fixed.
- Still not run: a hosted model, a cross-encoder reranker, a third-party hosted MCP server.

## 0.11.1

- **A local model's window is checked.** Ollama loads a model with a 4,096-token context window by default and
  silently cuts a longer prompt; this agent's prompt passes that within a few steps. The local provider now asks
  the server how large the loaded model's window is, and a turn whose prompt does not fit shows a `model.window`
  warning with the fix (`OLLAMA_CONTEXT_LENGTH=16384 ollama serve`). `loopwright doctor` says the same when it
  finds Ollama, and `docs/offline.md` explains it. Tested against the stand-in server.
- `scripts/check_streaming.py`: one watched turn against a real model, with the time to first words, the number
  of pieces and whether the screen ended on the reply.
- 158 tests.

## 0.11.0

Model scores that survive a second run.

- **Trials.** `loopwright compare --trials 3` asks each of the eight behaviour questions three times per model,
  every trial in fresh state. A cell reads `pass 3/3`, `flaky 2/3` or `fail 0/3`, and each model gets three
  numbers: right on every trial, right at least once, and the pass rate over all runs. The trial kept for
  reading and replay is a failing one when there is one. An unreachable model is still tried once, not three
  times, and a long run is saved after every question.
- **Publish.** `--publish` writes `results/models.md` and `results/models.json`: the table, a per-question
  breakdown, the date, the Loopwright version and the machine (system, cores, Python; nothing that names it).
  The JSON holds numbers and failed checks, never replies.
- The cockpit's Compare view has a trials picker and shows the same three numbers.
- **What is published today is the scripted stand-in only**, and the file says so in bold. No real model has been
  run through it: that needs a machine with a model on it. 157 tests.

## 0.10.0

MCP over HTTP, and the protocol's 2026 revision.

- **Borrow tools from a remote MCP server.** An entry in `mcp.json` can be a `url` instead of a `command`. Each
  message is one POST; the answer is read from a JSON body or from a short event stream. Header values can name
  an environment variable (`${TOKEN}`), so a secret is never written in the file, and plain http is refused for
  anything but this machine.
- **Both eras of the protocol, on both transports.** The 2026-07-28 revision is stateless: no `initialize`, no
  session, the version on every request and, over HTTP, the method and tool name mirrored into headers. Older
  servers still open with the handshake. The client tries the new way first (`server/discover`) and falls back
  when the answer is not a modern one; over stdio that includes a server that simply stays silent. An expired
  session is reopened, a version the server stops speaking is renegotiated, and tool parameters marked
  `x-mcp-header` are mirrored and encoded as the revision requires.
- **Loopwright's own server speaks HTTP too.** `loopwright mcp --http` serves the same six tools on
  `http://127.0.0.1:8766/mcp`, to modern and older clients, with `Origin` checking, header validation and an
  optional bearer token. Claude Code 2.1.326 connects to it.
- An `mcp.call` step shows each borrowed call with its transport and protocol version; the Tools page shows the
  same per server. The scripted model can now call a borrowed tool when asked for it by name
  ("Use handbook__loopwright_explain for idempotency"), which is what lets two new eval cases run offline against
  a real server over real HTTP (76 cases). 156 tests.
- Not supported, and said so in `docs/tools.md`: OAuth sign-in, the retired HTTP+SSE transport, and servers that
  ask the client for input. Not yet run: a third-party hosted MCP server.

## 0.9.0

A real embedding model and a reranker, behind one option each.

- **Embedders.** `embedder=ollama:<model>` (Ollama's `/api/embed`), `openai:<model>` (any `/v1/embeddings`), or
  `auto` (the first embedding model on your local server). The built-in hash stand-in stays the default, so
  nothing changes until you choose. Passages are embedded in batches and cached on disk; the question and the
  passages get the instruction prefixes each model family was trained with; the similarity floor is measured for
  the model instead of assumed; a real model is given the user's sentence, not the keyword query; and when the
  model cannot be reached the search falls back to the stand-in and says so.
- **Rerankers.** `rerank=endpoint` sends the best twelve handbook candidates to a cross-encoder behind the shared
  `/v1/rerank` API; `rerank=model` has the chat model order them. Both fail open to the first-stage order.
- **A held-out retrieval set.** 60 questions that ask for handbook cards in other words, written before any result
  on them was seen. With the stand-in embedder the hybrid ranker finds the card in the top three for 98% of the
  original questions and 73% of these. Both sets are in the report, the README and the Evals tab.
- `loopwright eval --retrieval --embedder hash --embedder auto --rerank model` scores any combination side by
  side and writes `results/retrieval.json`. `loopwright doctor` lists local embedding models.
- Three new events (`embed.run`, `embed.fallback`, `rerank.run`); the Embeddings and Reranking cards now describe
  code that runs; two Lab switches; two eval cases (74); `docs/retrieval.md`. 145 tests.
- **Not yet run:** any real embedding model or reranker. Everything above is tested over HTTP against a stand-in
  server that speaks those APIs. The retrieval table has no row for a real model until someone runs the command.

## 0.8.0

The reply arrives while the model is still writing it.

- **Every provider streams.** The Anthropic API and OpenAI-compatible servers through their streaming formats
  (tool calls included, reassembled from fragments), local servers the same way, Claude Code through its partial
  messages, and the scripted model a few words at a time. Each still returns the whole response at the end, so
  the loop, the trace and the evals are the same with streaming on or off.
- **The cockpit types the reply** into the waiting bubble at the step where the board says the first words
  arrived. It works over a held-open stream and over the short requests a phone or a tunnel uses. A recorded run
  types the same text at the same step. In a terminal, `loopwright` prints the reply as it comes.
- **The output guard works inside the stream.** The secret patterns run on the text so far and the last 24
  characters are held back until the words after them arrive, so a credential is masked before any of it is
  shown. If a pattern only completes after part of it was released, the screen is corrected. The full guard still
  runs on the finished reply.
- **Models that answer in JSON** (Claude Code, and the text protocol for small local models) show only the
  answer inside the object, un-escaped as it grows, and nothing for a tool call.
- **A retry starts a new stream**, so a connection that drops half-way shows the answer beginning again instead
  of a spliced one.
- One new event, `model.stream`, with the time to first token; the totals are on the model call, and the receipt
  under each reply shows "first words after". Nothing is streamed when nobody is watching: evals, scheduled tasks
  and a piped `loopwright ask` get the reply whole.
- A Lab switch (Stream the reply), a lesson (Watching the reply arrive; 25 lessons), the Streaming handbook card
  now runs (85 of 95 do), and three eval cases with two new graders that read what was on the reader's screen
  (72 cases). 133 tests.
- Not yet run: streaming against a signed-in Claude Code, the hosted APIs or a real Ollama. Each is tested
  against a stand-in that sends that service's documented stream.

## 0.7.0

Exercises where you write the code.

- **Twelve exercises**, each one small function a real agent needs: a tool, the agent loop, retry with backoff,
  a limit enforced in code, an idempotent action, a token budget, chunking, reciprocal rank fusion, an injection
  filter, a trajectory grader, an eval case with teeth (run by the real eval runner, with and without memory),
  and a bug to find from a trace. Each has a brief, starter code, three hints, a reference solution, the
  interview question it answers, and a pointer to the full version in the repository.
- **A checker that explains.** Every check has a name in plain words and, when it fails, what was expected and
  what came back, with the line of your file if your code raised. What your code printed is shown too.
- **An editor in the cockpit** (Learn, then Exercises), usable from a phone, and `loopwright exercise` for a
  terminal and your own editor. The tool exercise ends with a button that adds your tool to your agent.
- Answers run in a child process with a time limit and, where available, the shell tool's OS sandbox.
  `docs/security.md` says what that does and does not protect.

## 0.6.0

Preparation for forward-deployed engineering interviews.

- **Thirteen new interview scenarios** for the rounds particular to forward-deployed roles: two open case
  studies, the first customer meeting, a failing pilot where the customer wants fine-tuning, the security
  review, webhooks that arrive twice and out of order, a system of record with no API, retrieval over ten
  million documents, documents that disagree, an agent allowed to spend money, the take-home, live coding of the
  agent loop, and the behavioural questions. 25 scenarios in all, grouped by round in the Learn tab.
- **Be interviewed on this.** A button on every scenario opens a chat in which the agent plays the interviewer,
  asks one follow-up at a time, and grades you when you say "grade me". It needs a real model.
- **`docs/fde-interviews.md`**: each round of a loop mapped to the lessons, cards and scenarios that prepare for
  it, a two-week plan, and what this project does not cover.
- **Four handbook cards** on what a customer deployment adds, each labelled as explained and not built here:
  multi-tenancy and permission-aware retrieval, data boundaries (PII, residency, retention), vector indexes at
  scale, and agent-to-agent protocols. 95 cards.

## 0.5.1

- **A foldable opened flat no longer breaks the cockpit.** Between 820 and 1000 px wide the two-pane layout did
  not fit: the header overflowed and the page slid sideways as the architecture followed the active box. That
  range now uses one pane with the whole architecture visible, and the board pans inside its own area instead
  of scrolling the page.
- On phones: suggestions sit in one row that scrolls sideways, tab rows fade at the edge instead of being cut,
  and the tools table is one card per tool.
- **One link for a codespace.** `bash deploy/codespace.sh public` makes the public cockpit page the single way
  in, on any device. The page shows a Wake button when the machine is asleep and connects by itself once it
  answers. `serve --wake-url` puts the wake address in the phone link. Off by default: it opens the port to the
  internet with only the access key in front of it.

## 0.5.0

Your agent in the cloud, for when your computer is off.

- **A dev container for GitHub Codespaces.** Creating a codespace from the repository installs Loopwright, Claude
  Code and a browser, starts the cockpit on every boot, and prints a link for your phone and a link that wakes
  the codespace. `docs/cloud.md`.
- **Turns no longer depend on a stream surviving the trip.** Cloudflare's quick tunnels do not pass Server-Sent
  Events, and a locked phone drops them. Away from its own network the page now runs a turn (or an eval run, or a
  comparison) as a job on the server and collects the messages with short requests, resuming after a gap.
- `loopwright serve --keep-key` keeps one access key across restarts; `--public-url` now also tells the server
  its own public origin, for forwarders that rewrite the Host header; `--page none` lets no outside page in;
  `--log-requests` prints a line per request with the key masked.
- The sign-in cookie is `SameSite=Lax`, so a link tapped on another site still signs in. Requests that change
  anything are still checked against their origin.
- Checked on a real codespace: set-up, the cockpit behind GitHub's port forwarding, a polled turn at phone size,
  an approval, the browser agent. Not checked: Claude Code signed in there, waking from a phone, and whether
  use keeps the codespace awake.

## 0.4.0

Your own agent on the public page.

- **`loopwright serve --tunnel`.** Starts a Cloudflare quick tunnel and prints a link and a QR code. The link opens
  the public cockpit page connected to your computer: the phone is the screen, and the agent, its memory and the
  model (Claude Code, a local model) stay on the computer. `--public-url` does the same for a tunnel you run
  yourself, `LOOPWRIGHT_KEY` fixes the key, and `--page` points the link at your own copy of the page.
- **A Connect button on the public page.** It explains the two steps, accepts a pasted link, remembers the
  connection in the browser, and says which of three things went wrong when the computer does not answer.
- **The server lets one outside page in.** Only while a key exists, only from the public page's origin, and only
  when each request carries the key in a header; a cookie is not accepted from another origin. A request that
  arrives through a tunnel is never treated as local, even if the tunnel rewrites the Host header.
- A QR code is drawn in the terminal for `--lan` too. The key is longer (16 hex characters).
- There is no Claude sign-in on the page, by design: Anthropic does not allow other sites to offer one. Claude
  Code signs in on your computer.

## 0.3.0

A simpler cockpit, and a phone.

- **One clear architecture.** The default drawing is now eighteen boxes in three bands: the turn left to right
  along the top (You, Gateway, Context, Model and Tools in a loop, Reply), memory below it, LLM-Ops at the bottom.
  Related mechanisms share a box and guardrails are drawn as a layer. A switch shows the previous drawing, one box
  per mechanism.
- **Two panes instead of three.** Conversation and architecture. The step list and the full data of a step open
  as a third pane only when asked for: from a step card, a box, the caption, or the Steps button.
- **Step cards under every reply.** One card per thing the agent did, with the kind of step, its name, the
  arguments that went in and the result that came out.
- **Clicking a box** explains what that part is for and steps through what it did in the run on screen.
- **Phones.** One pane at a time with a switch; the architecture pans to follow the active box. `loopwright serve
  --lan` makes the cockpit reachable from a phone on the same Wi-Fi with an access key. The public demo is
  published from a `gh-pages` branch.

## 0.2.1

Found by the first runs on a real machine.

- The local provider no longer uses the first model the server lists. It picks one that can call tools (asking
  Ollama what each model can do, then falling back to the family name) and never prefers a vision or embedding
  model. `loopwright doctor` and `loopwright selftest` say which model was picked.
- The self-test and comparison cases now also require a readable reply: not empty, and no tool-calling markup
  leaking into the text. Before, a case could pass on behaviour while the reply was blank or garbled.
- An empty model reply is replaced with a plain message instead of being sent as a blank.
- Every result of the offline demo search can be opened with `fetch_url`.
- First live result: 8 of 8 self-test cases through a signed-in Claude Code CLI on macOS.

## 0.2.0

- **Chat gateways**: Telegram (long polling), Discord (gateway WebSocket), Slack (Socket Mode) and WhatsApp (Cloud
  API webhook with signature verification), on one shared bridge with an allowlist, a session per chat, approvals
  asked in words and `/steps`. A standard-library WebSocket client.
- **Workflows**: a graph engine with tool, model, agent and route nodes, parallel rounds and conditional
  branches, defined in TOML. Three bundled workflows (parallelisation, routing, prompt chaining with a gate).
  `/workflow <name>` in any chat, `loopwright workflow`, and a `run_workflow` tool.
- **Scheduled tasks**: readable schedules and five-field cron, unattended runs with outside effects denied,
  exactly-once claiming across processes, delivery back to the chat that created the task. `schedule_task`,
  `list_tasks`, `cancel_task` tools; `loopwright tasks`; `/task <n>` to run one now.
- **A browser agent**: a worker that drives headless Chrome over the DevTools Protocol with numbered-element page
  snapshots, a screenshot per action shown in the inspector, and a filter on every request the page makes.
- **A shell tool** (`run_command`): off by default, approval for every command, OS sandbox where available,
  scrubbed environment, time limit.
- **Model comparison**: `loopwright compare` and Evals, Compare models: the same eight behaviour cases through any
  set of providers, models or settings, with a replayable trace per cell.
- **Your own eval cases**: Good and Bad on every reply, and Save as eval case, which builds a case from the run's
  trace. `loopwright eval --mine`.
- **OpenTelemetry export**: `loopwright export`, and automatic export of every turn when
  `OTEL_EXPORTER_OTLP_ENDPOINT` is set, using the GenAI attribute names.
- Cockpit: an Automations page (scheduled tasks, workflows, chat apps), two new boxes on the board (Scheduler,
  Workflow), six new lessons. Handbook: seven new cards, three cards moved from "explained" to "built".
- Evals: a sixth suite, automation, with 19 cases; 69 cases in total. Tools: 23.

## 0.1.0

First release.

- The engine: a fifteen-step turn where every step emits a typed event; the loop with three stop conditions;
  context assembly with a per-section token budget, compaction and tool-result trimming.
- Memory: working, semantic, episodic and procedural; a retrieval gate (rules or model); hybrid BM25 + vector
  search with reciprocal rank fusion; a two-stage write path that supersedes facts.
- Safety: input, tool-result and output guardrails; a tool gate with schema validation, budgets, repeat
  detection, approvals, idempotency and a taint rule that blocks outside effects after untrusted content.
- Reliability: retries with backoff and jitter, a fallback chain, a circuit breaker, checkpoints and resume, and
  a failure lab that injects model and tool failures.
- Models: an offline scripted model, local open-source models (Ollama, LM Studio, llama.cpp) with automatic
  detection and three levels of tool-calling fallback, Claude Code subscription, Anthropic API,
  OpenAI-compatible endpoints.
- Tools: 17 built in, including web search with five backends and parallel subagents; your own Python tools;
  an MCP client; an MCP server.
- The cockpit: an architecture board that lights up, replay with play, pause, step, scrub and speed, a step
  inspector, a per-reply list of everything the agent did, 18 guided lessons in a scratch classroom, the Lab,
  and Learn, Evals, Memory, Tools and Activity pages.
- Learning: an 84-card handbook, 12 interview scenarios, flashcards.
- Evals: 50 cases in five suites, trials, four ablations, retrieval and gate evals, an optional model judge, and
  a release gate.
