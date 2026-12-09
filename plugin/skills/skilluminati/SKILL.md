---
name: skilluminati
description: "Use when asked if a skill helps, is worth keeping or costs."
---

# Skilluminati: answer "does this skill help?" from a real test

Skilluminati has tested skills on this machine by redoing past work with and without the skill and having a blind judge (the Owl) pick the better answer. Use its saved results instead of guessing from load counts or file sizes.

1. **Whether a skill helps or hurts:** call the `skilluminati_result` tool with `skill` set to the skill's name. If tools are behind tool search, find it with the query `skilluminati result`. Show the report exactly as returned. Do not add a verdict of your own.
2. **What a skill costs in tokens:** call `skilluminati_estimate` (optionally with `skill` or `top`).
3. **No result yet for that skill:** say so, and tell the user they can test it with `/skilluminati <skill>`. A test makes model calls, so start one only when the user has said to in this conversation. Then run it from a terminal as `hermes chat -Q -q "/skilluminati <skill>"`. The command returns at once and the run goes on in the Hermes gateway: watch for `report.md` in the run folder (`~/.hermes/plugin-data/skilluminati/runs/<stamp>-verdict-<skill>/report.md`) or call `skilluminati_result` when it is done. Run one test at a time.

Both tools are read-only and make no model calls.
