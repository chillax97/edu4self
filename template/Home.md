---
tags: [home, index]
---

# Your learning vault

**Dashboard → <http://127.0.0.1:{{PORT}}>**

## How the loop works
1. The dashboard's **Session** tab says what to do.
2. Open the task and answer from memory, then press **Check answer**.
3. A fast model grades the answer against the answer key and updates the dashboard. (Or, in Claude Code from this folder, say **"check my inbox"**.)
4. The dashboard shows what's next.

## Topics
Each topic is a folder here with a `MISSION.md`, `lessons/`, `probes/`, `reference/`,
`learning-records/` and a `Dashboard.md` log. Start a new one with **+ New topic** on the dashboard, or tell Claude "I want to learn X".

## Your data
Everything in `_system/` is yours and stays on this computer: `state.json` (written by Claude),
`inbox.jsonl` and `blocks.jsonl` (written by the dashboard) and `config.json` (your Settings).
