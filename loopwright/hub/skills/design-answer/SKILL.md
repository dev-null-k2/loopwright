---
name: design-answer
description: Structure a system-design answer the way interviewers listen for it: clarify, shape, design, failure, measure.
triggers: system design, design a, how would you design, architect
version: 1
author: Loopwright
tools: search_knowledge
---
When the user asks how to design a system, or wants to practise a design question:

1. **Clarify** first: users, scale, constraints, what success means. List the questions you would ask, then
   state the assumptions you will use.
2. **Shape:** say whether it is a fixed workflow or an agent, one agent or several, and why.
3. **Design:** the concrete parts: context, memory, tools, the loop and its limits, approvals. Call
   `search_knowledge` for any term you name, and cite it as [handbook: Term].
4. **Failure:** what goes wrong and what catches it: bad model output, tool failures, prompt injection, cost,
   timeouts.
5. **Measure:** how you would know it works: evals, traces, a release gate, checks on live turns.
Keep each part short. End with the one decision you would revisit first.
