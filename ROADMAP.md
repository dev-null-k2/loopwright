# Roadmap

Roughly in order.

**Next**
- Scores for hosted models (Claude through Claude Code, an API model) next to the two small local ones that are
  published in `results/models.md`, and a second run of those to see how far three trials move.
- Measure what argument repair (new in 0.12) buys a small model: the same comparison with and without it.
- Memory extraction by a real model, scored against the sentence rules on a labelled set of conversations, and
  the same for imports: real Claude Code, Codex, Hermes and OpenClaw memory files (shared with permission),
  labelled, with the rule-based reading scored against them.
- Skill drafts written by a real model, judged against the rule-written ones on the same turns.
- A cross-encoder behind the `endpoint` reranker, scored. A 3B chat model as reranker helped the paraphrased
  questions and hurt the easy ones.
- The chat gateways run against the live services, with the results written up.
- The 0.13 additions against the real thing: the AG-UI stream driven by an AG-UI front end, the MCP App drawn and
  the tasks polled by third-party hosts and servers, hooks taken from real Claude Code setups, and imports of real
  Claude Code and Codex sessions (shared with permission).
- The six injection defences with a real model, scored on attacks and on tasks, next to the scripted numbers.

**Then**
- Held-out eval cases written by someone other than the author.
- A model-based gate eval, to put a number next to the rule-based gate's 83%.
- OAuth sign-in for remote MCP servers (a token in a header works today).
- Triggers other than time for scheduled work: a webhook, a new file in the workspace.
- A container or micro-VM runner for `run_command`, for machines where the OS sandbox is not available.

**What comparable projects have that this one does not**

Checked against personal-agent harnesses, teaching repositories and observability platforms in November 2026.

- Voice that does not depend on the browser (0.12 uses the browser's own speech input and output); email,
  Signal, Matrix and iMessage channels.
- Skills that carry their own scripts and resources next to `SKILL.md`, and a public hub that others publish to
  (0.12 has versioned skills, drafts the agent writes and improves after a task, a bundled hub, hubs you add, and
  publishing to a hub folder).
- Imports that read another assistant's memory through its own API or database rather than its Markdown files
  (0.12 reads the files Claude Code, Codex, Hermes and OpenClaw keep, and pasted ChatGPT memories).
- Vision-based computer use (the model looking at screenshots), several browser tabs, file upload and download.
- Prompt versioning, dataset management and human annotation queues, as observability platforms offer.
- Agent-to-agent handoffs between separately defined agents.
- Graph or temporal knowledge-graph memory.
- Spending limits per day across turns.

Some of these belong in a product more than in an instrument for learning; they are listed so the gap is known.

**Not planned**
- A hosted multi-user version. The handbook explains what that would take; this project stays a local instrument.
