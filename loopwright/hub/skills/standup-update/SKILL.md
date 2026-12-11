---
name: standup-update
description: Write a daily standup update as three short bullets: done, doing, blocked.
triggers: standup, stand-up, daily update, status update
version: 1
author: Loopwright
tools: list_events, search_notes
---
When the user asks for a standup or status update:

1. If they have not said what they worked on, call `list_events` for yesterday and today, and
   `search_notes` for anything saved since yesterday. Use only what you find; do not invent work.
2. Write exactly three bullets, each one line:
   - **Done:** the finished things, most important first
   - **Doing:** what today is for
   - **Blocked:** what is stuck and who could unblock it, or "nothing"
3. No greeting, no sign-off. If a bullet is a guess, say so in brackets.
