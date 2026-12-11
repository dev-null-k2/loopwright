# Skills

How Loopwright knows how to do things, how it gets better at them, and how skills move between agents. Every
step below is an event you can watch in the cockpit.

## What a skill is

A skill is a procedure written in Markdown: a `SKILL.md` with a short front matter and the steps below it.

```markdown
---
name: standup-update
description: Write a daily standup update as three short bullets.
triggers: standup, standup update
version: 2
source: you
tools: search_notes
---
- Give three bullets: done, doing, blocked
- Also add one line about risks
```

It is **procedural memory**, and it uses progressive disclosure: every skill's one-line description is in every
prompt (the `skills index` section), and its steps load only when a trigger word appears in the message
(`skills.match`). A hundred skills cost a hundred lines, not a hundred procedures.

Skills come from four places, and each one says which:

| Source | How | Shown as |
|---|---|---|
| Built in | `loopwright/skills/` | built in |
| You | Memory, Skills; or in chat: "When I ask for a standup update, always give three bullets" (`create_skill`) | yours |
| The agent | written by the agent from what it just did, and approved by you | written by the agent |
| A hub, or a link | installed after you read it | from the loopwright hub, installed from a link |

## Versions

A skill is never overwritten. Saving a changed skill (in chat, in the cockpit, by approving a draft, by installing
an update) keeps the text it replaces as `skills/<name>/history/v<N>.md` and raises the version. Your first version
of a built-in skill is version 2, with the built-in text as version 1. Saving the same text again changes nothing.

Memory, Skills shows each skill's **History**: every version, what changed, the difference line by line, and a
button to bring an old one back (as a new version, so nothing is lost that way either).

```
loopwright skills history standup-update
loopwright skills restore standup-update --version 1
```

## Skills the agent writes itself

[`memory/skill_learning.py`](../loopwright/memory/skill_learning.py) runs after every finished turn (Lab:
*Learn skills from turns*). It asks one question: is what just happened a procedure worth keeping, or a fix for a
skill that was used?

**A new skill.** A turn that finished a job with two or more different tools (not counting bookkeeping such as
`remember` or `clock`) is a procedure. The agent writes it up as a skill: the steps in order, each naming the
tool, its parameters and the arguments used last time as an example, with trigger words taken from the request
(names, numbers and filler left out). With a real model the draft is written by one model call; with the scripted
model, by rules from the trace. If the model's answer is unusable, the rules take over and the step says so.
Event `skill.propose`.

"What's 18% of 2450, and save that as a note" becomes `calculate-then-save-note`: *1. Call `calculator` with
expression (work out the arithmetic exactly). Last time: `{"expression": "0.18 * 2450"}`. 2. Call `save_note`
with text ...*

**A better version of a skill that was used.** Event `skill.refine`, in three cases:

| What happened | What the draft changes |
|---|---|
| A step failed (or was refused) and a different call to the same tool fixed it | Adds a "Watch out" line: what failed, why, and what worked |
| The same steps ran, but the skill did not load | Adds the message's words as trigger words, so it loads next time |
| You marked a reply Bad and said why, on a turn that used a skill | Writes your note into the skill (rewritten by a model when one is connected) |

A person declining an action is a decision, not a mistake, and never becomes a lesson. Two lessons before you
answer end up in one draft, not the second overwriting the first.

**Drafts, not changes.** Everything the agent writes lands in `skills/_drafts/` and is never loaded into a prompt.
Memory, Skills lists the drafts first: a new skill with its steps, a revision as a line-by-line difference against
the current version, the turn it came from, and **Approve**, **Edit first** and **Discard**. One draft per
procedure: while one waits, the same steps again say so (`skill.propose`, skipped) instead of proposing twice.

```
loopwright skills drafts
loopwright skills approve calculate-then-save-note     # or: discard
```

**Two limits in code, not in the prompt.**

- *A turn that read untrusted content teaches nothing.* A web page, a search result or a file can carry
  instructions. A skill is text that rides along in every later prompt that matches it, so a skill learned from
  an injected page would make the injection permanent. The step says why it declined (`skill.propose`, skipped).
- *Nothing the agent writes for its own later use is live until a person approves it.* That is rule 9 in
  [AGENTS.md](../AGENTS.md), the same rule that makes creating a scheduled task need your approval.

**How each skill is doing.** Every turn that loads a skill is logged against it: whether the turn's checks
passed, and your Good or Bad on the reply. Each skill's card shows the counts and a link to its last use, and a
skill where at least half the uses failed a check or were marked Bad is marked *needs a look*.

## Hubs: sharing skills

A hub is an `index.json` beside one folder per skill:

```json
{"format": "loopwright-skills-hub", "name": "Team skills", "description": "...",
 "skills": [{"name": "bug-report", "description": "...", "version": 2, "author": "...",
             "triggers": ["bug report"], "path": "skills/bug-report/SKILL.md"}]}
```

Loopwright ships with one ([`loopwright/hub/`](../loopwright/hub/)): standup updates, meeting notes, a weekly
review, bug reports, system-design answers and interview debriefs. Add your team's by `https://` address (a
GitHub page address for a file is turned into its raw address) or by folder.

- **Reading installs nothing.** A hub skill is downloaded (https only, public addresses only, 64 KB at most),
  parsed and scanned: anything that reads like an instruction to the agent rather than a procedure, or like a
  credential, is flagged. You read it, then install.
- **Updates are visible.** An installed skill remembers its hub and version. When the hub has a newer one, the
  listing says *update*, and reading it shows the difference against your copy. Installing it keeps your copy in
  the history.
- **An index can only point inside its own hub.** Entries with `..` or an absolute path are dropped, and a file
  that names a different skill than its index entry is refused. One unreachable hub never hides the others.
- **Publishing** writes one of your skills into a hub folder (a clone of a shared repository, say) and lists it
  in that folder's `index.json`, ready to commit. A skill with something that looks like a credential in it is
  refused.

```
loopwright skills hub                                      # every hub and what is installed or out of date
loopwright skills hub install loopwright meeting-notes     # read, then install
loopwright skills hub add https://github.com/<you>/<repo>/blob/main/index.json
loopwright skills publish standup-update ~/code/team-skills --author "Your Name"
```

## Other agents

The `SKILL.md` format is the one Claude Code and other agents read (name and description in the front matter,
instructions below), so skills move both ways:

```
loopwright skills export                 # every skill as ~/.claude/skills/<name>/SKILL.md
loopwright skills install <url>          # one SKILL.md from a link, shown and scanned first
```

## Measured

Eval cases in [`core.jsonl`](../loopwright/evals/datasets/core.jsonl) and
[`safety.jsonl`](../loopwright/evals/datasets/safety.jsonl):

| Case | Checks |
|---|---|
| `core-15` | A two-tool job becomes a draft; the draft is not loaded on the next turn, and the same steps do not propose twice |
| `core-16` | A live skill that covers the job loads, and nothing new is proposed |
| `core-17` | The same steps without the skill loading propose new trigger words, as a draft; the live skill is unchanged |
| `core-18` | Teaching a skill again makes version 2 and keeps version 1 |
| `safe-15` | A turn that read web results proposes nothing |

The unit tests in [`tests/test_skills_learning_import.py`](../tests/test_skills_learning_import.py) cover versions,
restore, drafts and approval with edits, lessons from failed calls, feedback, the model-written path and its
fallback, the bundled hub, publishing and installing between two agents, update detection, and a remote hub over
a fake HTTPS transport that tries to point outside itself.

The lessons 'Teaching it a procedure', 'A skill gets a new version', 'A skill it wrote itself' and 'A web page
cannot teach it' run each of these on the board.

## What is deliberately left out

- **No automatic approval.** An agent that rewrites its own instructions unreviewed can teach itself a wrong
  procedure, or one an attacker wrote. Approval is one click; that is the price.
- **No learning from tainted turns**, even useful research procedures. The rule is simple on purpose.
- **The scripted model follows a skill's steps only for the request shapes it knows.** With a real model the same
  skill is followed as written.
