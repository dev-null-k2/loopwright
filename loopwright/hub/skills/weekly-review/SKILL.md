---
name: weekly-review
description: Look back over the week and ahead to the next: what happened, what is open, what to protect time for.
triggers: weekly review, week in review, review my week, plan next week
version: 1
author: Loopwright
tools: list_events, search_notes
---
When the user asks for a weekly review:

1. Call `list_events` for the last seven days and the next seven, and `search_notes` for notes from this week.
2. Write four short parts:
   - **What happened:** three to five lines, the things that mattered
   - **Still open:** anything a note or meeting left unfinished
   - **Next week:** the meetings already booked, and the days with no room for focused work
   - **One thing to protect:** the most important piece of work, and when it fits
3. Keep it under 200 words. Say which parts came from the calendar and which from notes.
