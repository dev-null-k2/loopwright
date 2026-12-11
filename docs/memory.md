# Memory

How Loopwright remembers, written so you can follow one fact from the sentence it came from to every prompt it
ends up in. Every step below is an event you can watch in the cockpit, and every rule is a few lines of code
you can open from that step.

## The shape

Long-term memory is filed by **subject**, the way a person keeps notes:

| Part | What it holds | When the model sees it |
|---|---|---|
| **Profile** (`user`) | Who you are: where you live, where you work, what you are preparing for | Every prompt, minus anything sensitive |
| **Preferences** | How you want the agent to work: "keep answers short", "reply in British English" | Every prompt |
| **The index** | One line per person, project and topic: `alex (AK) [person]: is the user's colleague; prefers afternoon meetings` | Every prompt, a few tokens a line, never a sensitive fact |
| **People, projects, topics** | Everything about one subject, each fact with its history | Only when a message names the subject (or one of its other names), when the model opens it, or when a check-before cue applies |
| **Episodes** | Dated summaries of what happened | When the gate decides the message needs them |
| **Skills** | How to do things (procedural memory) | One line always; the body when triggered |

The idea is **progressive disclosure**, the same one skills use: the prompt carries a cheap table of contents,
and the expensive part loads only when it is needed. Memory can grow to hundreds of facts while a turn that
does not need them pays for a handful of index lines. The Memory tab's Index view shows the exact text and what
it would cost to send every fact instead.

## Where a fact comes from

There are three ways in, and they meet at the same decision.

**You ask** ("Remember that my colleague Alex (AK) prefers afternoon meetings"). The model calls the `remember`
tool mid-turn. That is the hot path: [`tools/builtin.py`](../loopwright/tools/builtin.py), event `memory.write`.

**You mention it** ("My sister Maya is allergic to shellfish"). Nothing is written during the turn: the reply
says so. Every few exchanges the **consolidation** pass reads the conversation and proposes facts. That is the
background path: [`memory/consolidation.py`](../loopwright/memory/consolidation.py), events
`consolidate.extract` and `consolidate.resolve`. With a real model the proposals come from one model call; with
the scripted model they come from sentence rules, which is the honest cost of running offline.

**Another assistant knew it** (Claude Code's `CLAUDE.md`, Hermes's `USER.md`, a folder of notes). The import reads
those files line by line and sends every line through the same decision. See
[Bringing memory from another assistant](#bringing-memory-from-another-assistant) below.

However it arrives, one sentence can hold several facts. "My colleague Alex (AK) prefers afternoon meetings" becomes
three: `Alex is the user's colleague` (the relation), `AK` as another name for Alex (an alias), and
`Alex prefers afternoon meetings`.

## The decision: resolve

`resolve()` in [`consolidation.py`](../loopwright/memory/consolidation.py) decides each candidate in plain code,
in this order. The decision and its reason are in the step's detail.

| Decision | When | What it does |
|---|---|---|
| **DROP** | A credential, a card or account number, an ID number, a password or PIN | Never stored, whoever asks. The step shows `[redacted]` |
| **ALIAS** | "AK is Alex", "Alex goes by AK", "Alex (AK)" | Adds a name to the subject. A message with either name now opens the same memory |
| **HOLD** | You were not sure ("I think", "probably"); or it is private (health, money, family) and was overheard rather than asked for | Stored with status *pending*. Never used until you press Keep in the Memory tab |
| **NOOP** | Already known (same text, or nearly the same meaning on the same subject) | Nothing changes |
| **UPDATE** | A new value for something that has one value (where someone works, lives) | The new fact gets its own row; the old one is kept, marked superseded |
| **ADD** | Anything else | Filed under its subject |

**Where it is filed** is `route()` in [`memory/subjects.py`](../loopwright/memory/subjects.py): a standing
instruction goes to preferences; a fact about a named person to that person; "the Spring launch" to a project; a
fact about you that is about travel or food to that topic; anything else about you to the profile.

**Flags** are set on the way in, by pattern: `sensitive` (health, money, security, beliefs, identity) and
`cue` (check this before any request about food, travel or scheduling). Every fact also records its
**provenance**: `stated` (you said it), `inferred` (you hedged, or the assistant it came from marked it as a
guess), `imported` (brought in from an export or another assistant), or `edited` (you corrected it in the
cockpit).

## How it gets back into a prompt

In `_retrieve` in [`harness.py`](../loopwright/harness.py), every turn, in this order:

1. `memory.profile`: the profile and preferences, minus sensitive facts.
2. `memory.index`: the index. Off in the Lab, or in the `no-index` ablation, to see what it buys.
3. `memory.gate`: does this message need more? With the default rules ([`memory/gate.py`](../loopwright/memory/gate.py))
   it skips small talk, self-contained maths and memory writes, and retrieves when the message names a subject in
   memory (by any of its names), asks for an action that may depend on preferences (booking, scheduling), asks
   about something remembered, or refers to the user's own life.
4. `memory.open`: each subject the message names is opened whole. "Book a catch-up with AK" opens Alex.
5. `memory.cue`: facts flagged *check before* for this kind of request are added under their own heading,
   whatever the gate decided. "Book lunch with Maya" puts "Maya is allergic to peanuts" in front of the model,
   and the booking reply says it checked.
6. `memory.search`: a hybrid search (BM25 plus vectors) for anything else, skipping what is already in.

And one more path, pulled by the model rather than pushed by the harness: the `open_memory` tool. The index
shows that a project called `spring-launch` exists; "When does the launch ship?" names no subject the gate
recognises, so the model opens it itself. The `mem-19` eval case checks exactly that, and fails with the index
switched off.

The context builder ([`context.py`](../loopwright/context.py)) gives each part its own section, so the
inspector's token budget shows what each cost. Every fact that reached a prompt is logged against the turn
(`fact_uses`), which is how a subject's page can list the turns that used it, and how the receipt counts
`memory used`.

## What you can see and change

The **Memory tab** shows the review queue (Keep or Reject each held fact), every subject with its summary, and a
page per subject: each fact with its provenance and flags, the turn it came from, the turns that used it, its
history, the file it is mirrored to, and boxes to add names, merge two subjects, correct a fact or forget the
whole subject. "Change something" sends your words as an ordinary chat turn, so you watch the write happen.

The **readable copy**: whenever memory changes, `mirror()` rewrites `~/.loopwright/memory/` as Markdown, one
file per subject (`people/alex.md`, `projects/spring-launch.md`, `profile.md`, `preferences.md`) and a README
index. The database stays the source of truth; the files are for reading, backing up and diffing. Only files
Loopwright wrote are ever removed, so a note of your own in that folder is safe.

**Export and import**: one JSON document with every subject, fact (with its history) and episode. Importing one
merges: subjects by id or by any of their names, facts by text, history links rebuilt. Imported facts are marked
`imported`.

**The Data tab** shows the SQLite file itself, table by table, with a read-only SQL box.

From a terminal:

```
loopwright memory                 # profile, preferences, subjects, what is waiting
loopwright memory subjects        # every subject and its other names
loopwright memory subject AK      # one subject, as its file
loopwright memory index           # exactly what the model sees every turn
loopwright memory review          # facts waiting for your OK
loopwright memory keep 12         # ...or reject 12
loopwright memory forget AK       # a fact id, or a whole subject
loopwright memory export out.json # ...and import out.json
loopwright memory import --detect # another assistant's memory, found in its usual place
loopwright memory files           # rewrite the readable copy
```

## Bringing memory from another assistant

Your memory should not be locked into whichever assistant you used first. Each one keeps it as text, in its own
layout, and [`memory/importers.py`](../loopwright/memory/importers.py) reads the common ones:

| From | Where it looks | What it reads |
|---|---|---|
| Claude Code | `~/.claude/CLAUDE.md`, `~/.claude/rules/*.md`, `~/.claude/projects/<project>/memory/` | Your instructions (filed as preferences) and the notes its auto memory kept, one file per memory with a `MEMORY.md` index (the index is skipped, the files it points at are read; `type: user` files go to your profile, `feedback` to preferences, `project` to a project) |
| Codex | `$CODEX_HOME/memories/` and `memories_v2/` (`~/.codex` by default) | The memory summaries it generated |
| Hermes Agent | `~/.hermes/memories/MEMORY.md` and `USER.md`, and the same under `~/.hermes/profiles/<name>/` | One entry per `§` section |
| OpenClaw | `~/.openclaw/workspace/USER.md`, `MEMORY.md`, `memory/YYYY-MM-DD.md` | The facts, and the daily notes as dated **episodes** (what happened on a day is not a timeless fact). `DREAMS.md` is a review diary and is skipped |
| A folder of notes | anywhere | One file per subject: `profile.md`, `preferences.md`, `people/`, `projects/` or `areas/`, `topics/`, with `aliases:` in the front matter. Loopwright's own readable copy is one of these, so it round-trips |
| ChatGPT, or any text | pasted | Its saved memories, one per line |

Only those places are looked at. The cockpit cannot ask the server to read any other path; you choose files or
paste text instead.

**How a line becomes a fact.** Those files are written *about* you ("The user lives in Lisbon", "Name: Sam",
"Timezone: Europe/Lisbon", "Probably vegetarian"), so each line is first turned back into the first person the
extractor knows ("I live in Lisbon", "My timezone is Europe/Lisbon", "I am probably vegetarian"), a line in a
person's file that does not name them gets their name in front, and then the same rules split it into
candidates. Headings say where things go ("## Preferences"), imperative lines in Claude Code and Codex files
("Always run the tests first") are instructions, and a line the source tagged `[inferred]` stays inferred. Code
blocks, tables, comments, struck-out history and link-only index lines are skipped, and the report says how many
of each.

**The decision is the same one.** Each candidate goes through `resolve()`: a card number is refused, "probably"
is held for your OK, a private fact about your family is held (it was brought over, not asked for), "Priya (PK)"
adds another name, and a fact you already have is skipped. Importing the same files twice adds nothing.

**Preview first, always.** Without your OK nothing is written: the preview copies the database (SQLite's backup
API), runs the real decisions against the copy, and throws it away, so the table you read is exactly what the
import will do: every line, the decision, the reason, the subject, and the file and line it came from.

**Recorded like a turn.** The import itself is a trace: one `memory.import` step, a `consolidate.resolve` step per
decision, the episodes, the files rewritten. It shows up in Activity, replays on the board, and every imported
fact links back to it (its source is `import:<id>`). No model is called: the files are already distilled
memories, so rules are enough, it costs nothing, and it gives the same result every time.

```
loopwright memory import --detect                      # what is on this computer, and from which assistant
loopwright memory import --from hermes                 # preview, then asks before writing
loopwright memory import ~/notes --from notes --yes    # a folder of Markdown
loopwright memory import backup.json                   # a Loopwright export
```

In the cockpit it is Memory, Import. The `memory-import` handbook card explains the design, and the eval cases
`mem-24`, `mem-25` and `safe-16` check that imported instructions reach every prompt, that an imported person is
opened by another name and used, and that a card number in an import is refused while a guess waits.

## What is deliberately left out

- **Nothing sensitive in the always-on part.** A door-code hint or an allergy is stored and used when relevant,
  but it never rides along in every prompt, and the index only says how many sensitive facts a subject holds.
- **No silent overwrite.** A changed fact keeps its history; a correction is a new row marked `edited`.
- **No inference stored as fact.** A hedge holds the fact for your OK; nothing is upgraded from "probably".
- **Offline extraction is limited.** The sentence rules catch the common shapes and miss plenty. With a real
  model, extraction is one call per batch and the resolve step is identical.
- **Imports are rule-based.** Other assistants' files have no fixed schema, so a line can land under the wrong
  subject or be skipped. That is why the preview exists, and why every imported fact is marked and correctable.

## Measured

The `memory` suite in [`evals/datasets/memory.jsonl`](../loopwright/evals/datasets/memory.jsonl) covers each
behaviour above: aliases, filing by subject, preferences in every prompt, the review queue, sensitive facts kept
out, check-before cues, the index finding what the gate skipped, forgetting a subject, one sentence giving
several facts, the background pass holding what it overheard, and imports from other assistants. The release gate fails if switching memory
off, or the index off, stops making the cases that depend on them fail.

The cockpit's lessons walk through it, from 'Where a memory is filed' to 'Memory that waits for your OK': filing, the
always-on part, pulling through the index, another name, check-before, and consent. 'Memory from another assistant'
shows the same decisions applied to an import.
