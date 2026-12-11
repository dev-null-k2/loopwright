---
name: bug-report
description: Write a bug report someone else can act on: steps, expected, actual, environment, evidence.
triggers: bug report, file a bug, report a bug, write up this bug, issue for
version: 1
author: Loopwright
tools: save_note
---
When the user describes something broken and wants it written up:

1. Ask only for what is missing and cannot be guessed: the steps, or what they expected to happen.
2. Write the report in this order:
   - **Title:** what is wrong, where, in under ten words
   - **Steps to reproduce:** numbered, starting from a state anyone can reach
   - **Expected** and **Actual:** one line each
   - **Environment:** version, platform, anything that matters
   - **Evidence:** error text verbatim, with any secret replaced by [redacted]
   - **Impact:** who is affected and how often
3. Call `save_note` with the report, and reply with it.
