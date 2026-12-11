---
name: meeting-notes
description: Turn rough meeting notes into decisions, actions with owners and dates, and open questions, then save them.
triggers: meeting notes, minutes, tidy these notes, clean up my notes, action items
version: 1
author: Loopwright
tools: save_note
---
When the user pastes rough notes from a meeting:

1. Read them once for what was decided, what someone agreed to do, and what was left open.
2. Write three short sections:
   - **Decisions:** one line each, in the words used in the meeting
   - **Actions:** "owner: what, by when". If no owner or date was said, write "owner?" or "date?" rather than guessing
   - **Open questions:** what needs an answer, and from whom
3. Call `save_note` with the result so it can be found later, starting with the meeting's topic and today's date.
4. Reply with the three sections and one line saying it was saved.
