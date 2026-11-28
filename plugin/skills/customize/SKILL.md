---
name: customize
description: Change edu4self dashboard settings for the learner (name, daily goal, streak rest days, focus block kinds and durations, water reminders, Obsidian). Use when the learner asks to change how the dashboard looks or behaves.
argument-hint: "What do you want to change?"
---

The learner wants to change: $ARGUMENTS

Settings live in the vault's `_system/config.json`. The dashboard's Settings panel (⚙ in the top bar,
or `http://127.0.0.1:<port>/#settings`) edits the same file, so first tell the learner they can do it
there. Then, if they want you to do it:

1. Read `_system/config.json` (it may hold only some keys; missing keys use the defaults).
2. Change only what was asked. The format and limits are below; values outside them make the server
   ignore the whole file and fall back to defaults.
   - `name` (≤ 60 chars)
   - `goals`: `day_minutes` 10–960, `week_days` 1–7
   - `streak.rest_days`: days that never break the streak, e.g. `["sat", "sun"]`, not all seven (see
     `docs/CUSTOMIZING.md`)
   - `blocks.presets`: 1–4 durations, 1–240 min. `blocks.kinds`: 1–8 of `{id, label, color, minutes?}`;
     `id` is lowercase `[a-z][a-z0-9_-]{0,23}` and must stay the same for existing kinds (old blocks
     refer to it); `color` is `#rrggbb` or one of lesson, probe, checkpoint, reading, project, mock,
     coral, amber, green
   - `water.every`: 15, 30 or 0
   - `obsidian`: `{enabled, vault}`
3. Run the check command from the vault's `CLAUDE.md` (it fails on a bad `config.json` and says why), then `curl -s http://127.0.0.1:<port>/api/config`
   and confirm `"error": null`. The dashboard picks the change up within a few seconds.
