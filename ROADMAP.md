# Roadmap

Roughly in order.

**Next**
- Scores for hosted models (Claude through Claude Code, an API model) next to the two small local ones that are
  published in `results/models.md`, and a second run of those to see how far three trials move.
- Measure what argument repair (new in 0.12) buys a small model: the same comparison with and without it.
- Memory extraction by a real model, scored against the sentence rules on a labelled set of conversations.
- A cross-encoder behind the `endpoint` reranker, scored. A 3B chat model as reranker helped the paraphrased
  questions and hurt the easy ones.
- The chat gateways run against the live services, with the results written up.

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
- A skill marketplace, and agents that rewrite their own skills after a task (installing one from a link, shown
  and scanned first, is in 0.12).
- Vision-based computer use (the model looking at screenshots), several browser tabs, file upload and download.
- Prompt versioning, dataset management and human annotation queues, as observability platforms offer.
- Agent-to-agent handoffs between separately defined agents.
- Graph or temporal knowledge-graph memory.
- Spending limits per day across turns.

Some of these belong in a product more than in an instrument for learning; they are listed so the gap is known.

**Not planned**
- A hosted multi-user version. The handbook explains what that would take; this project stays a local instrument.
