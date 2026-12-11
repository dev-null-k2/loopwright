# Preparing for forward-deployed engineering interviews

A forward-deployed engineer (also: solutions engineer, applied AI engineer, deployed engineer) builds and ships
systems inside a customer's environment. The interview loop tests two things in the same work: can you build a
production AI system, and can you be trusted alone with a customer. This page maps each round of a typical loop
to what in this repository prepares you for it, and says plainly what it does not cover.

The rounds below are the ones candidates and preparation guides reported for 2026 loops at AI labs and
AI-native companies. Loops differ; ask your recruiter which rounds yours has.

## The loop, round by round

| Round | What it tests | Practise here |
|---|---|---|
| Recruiter and hiring-manager screens | Why this role and not product engineering; whether your past work looks like the job | [Why forward-deployed](interview-prep.md#why-fde) |
| Coding | Practical engineering: an API client, a data transformation, a small service. Clarify, get something running, adapt when requirements change | The [exercises](exercises.md): write the loop, a retry, an idempotent action, a gate, a grader, with a checker. Then [Write the agent loop, live](interview-prep.md#coding-loop) |
| System design | An LLM system in a real deployment: retrieval, agents, guardrails, evals, cost and latency | The system-design scenarios, [retrieval at scale](interview-prep.md#rag-at-scale), [a money action](interview-prep.md#high-impact-action), [conflicting sources](interview-prep.md#conflicting-sources) |
| Case study, or decomposition | A vague customer ask turned into a scoped first deployment. Often the round that decides the offer | [An assistant for clinicians](interview-prep.md#case-clinicians), [Automate our disputes](interview-prep.md#case-disputes) |
| Customer conversation, or role-play | Discovery questions, explaining a tradeoff in plain words, pushing back without losing the customer | [The first meeting](interview-prep.md#discovery-first-meeting), [The pilot is failing](interview-prep.md#customer-pushback), [The security review](interview-prep.md#security-review) |
| Integration | Systems you do not own: duplicates, ordering, legacy software, rate limits | [Webhooks and a CRM](interview-prep.md#webhooks-crm), [No API](interview-prep.md#legacy-no-api) |
| Take-home and project deep dive | A small working system, presented and defended decision by decision | [A week to build and present](interview-prep.md#take-home) |
| Behavioural | Ownership, ambiguity, a failure that was yours | [Why forward-deployed](interview-prep.md#why-fde): the four stories to prepare |

## The questions that come up most, and where each is answered

| Question | Where |
|---|---|
| When do you use a workflow, RAG, or an agent? | The lesson 'A workflow: the code decides' runs one where the code picks the path; card [Workflow or agent](glossary.md#workflow-vs-agent) |
| Prompting, RAG or fine-tuning? | Card [Prompting vs RAG vs fine-tuning](glossary.md#customisation-options); scenario [The pilot is failing](interview-prep.md#customer-pushback) |
| How do you evaluate an LLM system beyond "looks right"? | The lesson 'Proving it works', the Evals tab, the Judge button under any reply, cards [Evals](glossary.md#evals), [Trajectory evals](glossary.md#trajectory-evals), [LLM as judge](glossary.md#llm-as-judge) |
| How do you stop hallucination? | The lesson 'Answering from documents' (answers with checked citations), card [Hallucination](glossary.md#hallucination) |
| How do you defend against prompt injection? | The lessons 'A prompt injection, defended' and 'The same attack with guardrails off': one attack, guardrails on and off |
| How do you let an agent take a risky action safely? | The lessons 'A human in the loop' and 'The shell tool', card [Tool gate](glossary.md#tool-gate), scenario [A money action](interview-prep.md#high-impact-action) |
| What is your chunking strategy, and how do you justify it? | Cards [Chunking](glossary.md#chunking), [Hybrid search](glossary.md#hybrid-search), [Reranking](glossary.md#reranking); the retrieval table in the Evals tab is the justification: a number per ranker |
| How would you design memory for an assistant? | The memory lessons, from 'Writing a memory' to 'Memory from another assistant', [memory.md](memory.md) (one fact followed from the sentence to the prompt), scenario [Add long-term memory](interview-prep.md#memory-design); the `no-memory` and `no-index` rows of the ablation table say what each part buys |
| Should an agent improve itself? How would you make that safe? | The lessons 'A skill it wrote itself' and 'A web page cannot teach it', [skills.md](skills.md), card [Self-improving skills](glossary.md#self-improving-skills): drafts a person approves, versions, and no learning from untrusted content |
| A customer is moving from another assistant. Can they keep what it remembered? | The lesson 'Memory from another assistant', card [Importing memory](glossary.md#memory-import): treat the old memory as untrusted input, run it through the write policy, preview, keep provenance |
| How do you keep permissions when many people share one assistant? | Card [Multi-tenancy](glossary.md#multi-tenancy) (explained, not built here) |
| What happens to the customer's data? | Card [Data boundaries](glossary.md#data-boundaries) (explained, not built here) |
| How do you cut cost and latency? | Scenario "Cut latency and cost"; cards [Prompt caching](glossary.md#prompt-caching), [Semantic cache](glossary.md#semantic-cache), [Model gateway](glossary.md#model-gateway) |
| Walk me through an agent end to end. | This is the cockpit. Run a turn and narrate the board box by box, then do it without looking |

## A two-week plan

**Week one: be able to explain every box.**

1. Days 1 to 3: do all 36 lessons in order in the cockpit. After each, write it in your own words in the
   **Explain it back** box under the lesson: what happened, and why that mechanism exists.
2. Days 4 and 5: open the Lab and switch things off (memory, guardrails, retries). Predict what breaks before you
   send the message. The ablation table in the Evals tab shows the same thing as numbers.
3. Days 6 and 7: flashcards until the short answers are automatic. They are spaced: a card you miss comes back
   now, one you know comes back after 1, 3, 7 and 21 days, so keep a few minutes a day for them after this week. Then read `harness.py`, `loop.py` and
   `toolgate.py` top to bottom; the walk-through is in [architecture.md](architecture.md).

**Week two: practise the rounds.**

4. Days 8 and 9: one system-design scenario a day as a timed round (Learn, Interview, Practise it as a timed
   round): write under the five headings, score it (a real model scores it, or you do), then compare with the
   answer. Every round is kept as a scorecard, so you can see the trend.
5. Days 10 and 11: the two case studies and the three customer scenarios. With a real model connected, use
   **Be interviewed on this** in the Learn tab: the agent plays the interviewer, pushes back, and grades you
   when you say "grade me".
6. Day 12: the [exercises](exercises.md). Do the loop, retry, limit and idempotency ones without hints, then write
   the loop again from memory in fifteen minutes and compare with `loop.py`.
7. Days 13 and 14: your four behavioural stories, written with numbers, each under two minutes. Then a small
   take-home of your own: pick a brief, change Loopwright to fit it (a new tool, three eval cases, one
   ablation), and present it to someone.

## What this does not cover

- **Algorithm puzzles.** Some loops still ask graph and tree problems. Practise those elsewhere.
- **Your own stories.** The behavioural scenario gives the shape; the content has to be yours.
- **Company specifics.** Each company's products, customers and pricing. Read their documentation and case
  studies.
- **A real customer.** Nothing replaces having sat with users. If you have not, the take-home practice above is
  the closest substitute, and say so honestly in the interview.
- **Classic distributed-systems design** beyond what an agent needs (queues, idempotency, retries, caching are
  here; consensus, storage engines and the like are not).
- **Model internals and training.** Fine-tuning is explained as a decision, not taught as a skill.
- The answers here were written by the project's author and have not been reviewed by people who run these
  interviews.
