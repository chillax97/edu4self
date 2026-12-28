# Architecture

edu4self is a local web dashboard around one folder of plain files (the **vault**).

```
 browser ──HTTP (127.0.0.1)──▶ app/server.py ──reads/writes──▶ vault/_system/*
                                  │     ▲
                   fast JSON ─────┘     └──── deep authoring (vault-fenced)
                 (app/grader.py)              (app/llm.py: claude/codex/gemini/api)
                                        ▲
 edu4self (CLI) ── starts ──────────────┘
```

## Components

| part | file(s) | job |
|---|---|---|
| server | `app/server.py` | HTTP shell: host/origin checks, `GET_ROUTES`/`POST_ROUTES` tables, send helpers, static and sandboxed vault files, `serve_vault`, `main` |
| vault | `app/vault.py` | the `Vault` dataclass: root and `_system/` paths, port, host/origin allowlists, locks, file reads; copies `edu_trace.py` into `_system/` |
| settings | `app/config.py` | one `SETTINGS` table drives defaults and validation; loads and saves `config.json` |
| submissions | `app/submissions.py` | `KIND_HANDLERS` validates each submission kind; appends inbox and block entries under the vault locks |
| state view | `app/state_view.py` | one `state_envelope`, `api_state`, change and progress stamps, task lookup, graph projection |
| traces | `app/traces.py` | exercise folders, hints, attempt timelines, stuck detection, work-record deletion |
| vault pages | `app/vault_pages.py` | markdown → HTML, back bar, height report, quiz shuffle, the Explain relay script for embed-mode lesson pages, topic facts from disk |
| frontend | `web/` → `app/static/` | React 19 + TypeScript + Vite light-themed Today, Topics (milestones, task queue, and Skill Map DAG), Progress, Focus Timer, and Settings and Ask tutor drawers (compiled to static assets; zero Node at runtime) |
| LLM runtime | `app/llm.py`, `app/claude_cli.py` | two-speed provider layer (`claude`, `codex`, `gemini`, optional direct HTTP `api`): fast zero-tool JSON (`complete_json`) and deep vault-fenced authoring (`start_author`) |
| live grader | `app/grader.py` | builds strict per-section JSON schemas from answer keys, runs fast grading (`grade_attempt`) and 1–2 turn ungraded Socratic coaching (`socratic_turn`), writes only via `evidence.record_grade` |
| live help | `app/live_help.py` | writes a personal hint for one question behind a word-overlap and giveaway check, and explains a selected passage in a lesson; appends `_system/hints.jsonl` and `_system/explains.jsonl` |
| evidence & mastery | `app/content.py`, `app/evidence.py`, `app/mastery.py`, `app/progress.py` | parses `graph.json` and answer keys; computes pass/fail deterministically; appends `grades.jsonl`; projects BKT+decay skill levels, recall due dates, and calibration |
| learner | `app/learner.py` | after each graded lesson, observes the attempt (quotes must be in the answers, one per graded question), appends `observations.jsonl` under a lock, and rebuilds `profile.json` from evidence, resolving a misconception only with a later passing observation or a dispute; `edu4self observe` adds the tutor's `stated` intake observations once their quotes check out against `learning-records/intake.md` |
| focus & trophies | `app/activity.py`, `app/keepsakes.py` | focus-block rollups, streaks, and lightweight day/week/die keepsakes |
| work record | `app/edu_trace.py` (copied to `<vault>/_system/` at start) | records checker runs and opened hints under `<exercise>/trace/` for grading context |
| MCP | `app/mcp_server.py` | `edu4self mcp`: progress for any AI tool over MCP (stdio); reads `/api/state`, notes go through `/api/inbox` |
| migration & checks | `app/migrate.py`, `app/validate_state.py`, `app/check_links.py` | schema-2 migration, state/graph/key validation, link checks |
| CLI | `edu4self` | setup, init, serve, login service, check, ingest, progress, observe, doctor, mcp |
| template | `template/` | starter vault with the `how-learning-works` example topic |
| plugin | `plugin/`, `.claude-plugin/marketplace.json` | tutor authoring skills: `check-inbox`, `new-topic`, `write-lesson`, `write-probe`, `customize` |

All Python is standard library (3.9+) with zero runtime dependencies.

## The vault

```
_system/state.json     the plan only (schema 2): topics, queue, milestones, coach, recall (tutor writes)
_system/inbox.jsonl    submissions, follow-ups, recalls, disputes, skips, withdrawals (append-only)
_system/blocks.jsonl   finished focus blocks (append-only)
_system/config.json    Settings (profile, blocks, water, llm, editor)
_system/grading/       optional file-drop grade requests, <attempt-id>.json (tutor writes; engine ingests)
_system/grades.jsonl   the engine's record of every accepted grade and ack (append-only; engine only)
_system/observations.jsonl  what each graded attempt shows about the learner (append-only; engine only)
_system/hints.jsonl    each hint the learner asked for: personal, static, or none, with the check behind it (append-only; engine only)
_system/explains.jsonl each passage a learner asked to have explained, with the explanation (append-only; engine only)
_system/profile.json   the learner's known skills, misconceptions, habits and what they said in the intake, each backed by observations (engine only)
_system/progress.json  the engine's computed levels, due dates, needs and pending attempts (server writes)
_system/disputes.json  how each disputed grade's regrade went (engine only)
_system/keepsakes.json trophies won from focus blocks (server only)
_system/dashboard.json the dashboard's address, for a stuck checker's link (server only)
_system/keys/          answer keys, <topic>/<task-id>.md (tutor only, never served over HTTP)
_system/edu_trace.py   copied in by the server; checkers import it to save runs
_system/logs/          service output (when installed)
<topic>/               MISSION.md, graph.json, lessons/*, probes/*, learning-records/ (intake.md,
                       intake-observations.json, records), RESOURCES.md, …
CLAUDE.md, AGENTS.md   tutor instructions, with this vault's paths and port filled in
PLAN.md                the running plan: upcoming units across topics (tutor writes)
```

Direct HTTP API keys (optional fallback when no CLI subscription is used) live outside the vault in
`~/.config/edu4self/llm.json` (mode `0600`) or environment variables, never in the vault.

**Single writer per file.** `state.json` (the plan) and `_system/grading/` are written only by the
tutor. `_system/grades.jsonl`, `_system/observations.jsonl`, `_system/hints.jsonl`,
`_system/explains.jsonl`, `_system/profile.json`, `_system/progress.json` and `_system/disputes.json`
belong to the engine: the
tutor reads them and never writes them.
`inbox.jsonl` and `blocks.jsonl` are appended only by the server. `config.json` is written by the
server (from Settings) or by hand. Nothing writes the topic folders except the tutor.

`<topic>/graph.json` is the topic's skill map: its regions, what each skill lets the learner do, and
which skills it requires. `edu4self check` validates it together with the `Skill:` line in each
answer-key section. Whether a grade arrives via `POST /api/grade` (`app/grader.py`) or a file drop in
`_system/grading/`, it goes through the same deterministic validator (`evidence.judge()`) which
computes `passed` from the point checklist and errors. `honor` applies only to `probe` and
`checkpoint` tasks (`honor: false` marks an assisted attempt and excludes it from mastery updates);
lessons, recalls, and unassisted follow-ups always count as mastery evidence.

## HTTP API

All routes require `Host: 127.0.0.1:<port>` or `localhost:<port>`. POSTs from another origin are refused.

| method | path | body | result |
|---|---|---|---|
| GET | `/api/state` | | state, derived progress/graphs/calibration/recall/stuck/keepsakes, pending inbox, blocks, config, server info |
| GET | `/api/unit?task=<id>` | | flat lesson payload `{topic, task, kind, title, href, embed_href, content_type, submit, exercise, calculator, ...}` for `.html`/`.md`/no-`href` tasks; 400/404/409 |
| GET | `/api/stamp` | | `{stamp}`, fingerprint of state.json, inbox, blocks, config, grades, and trace/ runs |
| GET | `/api/config` | | `{config, defaults, error}` |
| GET | `/api/profile` | | `{profile, evidence: {obs-id: {question, quote}}}`; `profile` is null before the first graded lesson |
| POST | `/api/config` | `{config}` or `{reset: true}` | 200 `{config}`, 400 `{error}` |
| GET | `/api/health` | | `{ok, now, version}` |
| GET | `/api/providers` | | `{providers: [{id, installed, logged_in, ready, problem, detail}], active, configured}` |
| POST | `/api/inbox` | `{topic, task, kind, title, fields, note, honor?, confidence?, recall?, ref?, calc?}` | 201 `{id}`; 400 on validation error |
| POST | `/api/grade` | `{attempt}` | 200 `{grade, progress}` (fast JSON tier via `app/grader.py` → `evidence.record_grade`); 404/409/422/503 |
| POST | `/api/socratic` | `{attempt, turn, message, history?}` | 200 `{probe, done}` (1–2 turn ungraded coaching after a miss, writes nothing to disk); 400/404/503 |
| POST | `/api/question-hint` | `{topic, task, n}` | 200 `{text, source}` (`personal`, `static` or `none`); 400 on an invalid task or number |
| POST | `/api/explain` | `{topic, task, selection}` | 200 `{text}`; 400 when the selection is outside 2 to 1000 characters; 503 `{error}` when no provider is ready |
| GET | `/api/author?since=N[&recheck=1]` | | deep authoring run state, events[N:], provider availability |
| POST | `/api/author` | `{kind: grade\|chat\|topic\|first, text}` | 202 `{ok, kind}`; 409 busy; 503 no ready provider |
| POST | `/api/author/stop`, `/api/author/reset` | `{}` | stop active run / clear session |
| GET | `/api/traces` | | `{runs, hints, exercises, bytes}` |
| GET | `/api/hints?task=` | | `{task, hints}` (bodies only once opened); 404 without `HINTS.md` |
| POST | `/api/hints` | `{task, n}` | opens hint `n` and logs it in `trace/` |
| GET | `/api/attempts?task=` | | `{events, fails_in_a_row, stuck, next_hint}`; 404 without an exercise |
| POST | `/api/traces/delete` | `{confirm: true}` | 200 `{ok, deleted}`; 400 without `confirm` |
| POST | `/api/withdraw` | `{id}` | 200, or 404 if not pending |
| POST | `/api/blocks` | `{block, minutes, started, task?, water_served?, water_drunk?}` | 201 new, 200 duplicate |
| GET | `/vault/<path>` | | sandboxed vault file (not `_system/`, no dot-folders) |
| GET | `/favicon.ico` | | page icon |

## Two-speed LLM runtime (`app/llm.py`)

1. **Fast tier (`complete_json`)** — synchronous, stateless, zero tools, strict JSON Schema, used by
   `POST /api/grade` and `POST /api/socratic`:
   - `claude`: `claude -p --tools "" --output-format json --json-schema <schema> --no-session-persistence --setting-sources "" --strict-mcp-config --model <fast|sonnet>`
   - `codex`: `codex exec - --sandbox read-only --ephemeral --skip-git-repo-check --ignore-user-config --output-schema <file> -o <file>`
   - `gemini`: `gemini -p <prompt> -o json --approval-mode plan`
   - `api`: direct OpenAI-compatible or Anthropic HTTP POST via stdlib `urllib.request`.
2. **Deep tier (`start_author`)** — asynchronous, vault-fenced authoring runs with streaming events
   for creating topics, authoring lessons/probes, and free-form chat (`POST /api/author`). Runs one
   at a time; runs `evidence.ingest()` and `edu4self check` after completion.

`llm.provider` defaults to `"auto"` (prefers `claude` → `codex` → `gemini` → `api` among ready
providers), or can be pinned to any one provider in `_system/config.json`.

3. **Authoring gate (`app/gate.py`)** — after every `chat` or `topic` authoring run the server checks
   each task the run touched, and `edu4self gate` does the same from a terminal: the exercise's
   starter must fail and its `_system/solutions/` reference must pass on copies outside the vault,
   optional witness-proven wrong solutions under `_system/wrong/` must be caught by the checker
   instead of passing it, and three fast-tier blind reads of the answer key flag a Required point
   when 2 of 3 agree the question never asks for it; every run's votes and single-vote splits are
   stored in the record. A surviving or timed-out wrong solution is held only after a validity
   check: a free `ast.parse` read of the witness's top-level `SPEC` string must match the lesson
   page or a starter file, then one batched fast-tier judge checks `required_by_spec` and
   `honest_mistake`; rejected candidates are recorded under `wrong` with status `rejected` and
   never hold the task, and a missing or failed judge records `wrong_audit` error without holding
   it. Startup recheck leaves a hold untouched while any survivor or timeout remains. Results go to
   `_system/gate/<task-id>.json`; a failure from the dashboard gets one automatic repair run.

## Learner aids

`/api/state` computes these server-side (read-only) inside `derived`:
- `calibration`: learner confidence (`guessed`/`shaky`/`solid`) compared against graded outcomes.
- `recall` (`pick_recall`): today's warm-up questions selected from skills whose `recall_due` has
  arrived (with legacy 3+ day fallback), plus comeback flag after a 3-day gap.
- `stuck` (`stuck_tasks`): open exercises with 3+ consecutive failed runs and an unopened hint.
- `keepsakes`: day, week, and die trophies derived from `blocks.jsonl`.

## Security model

- **Local-only:** binds to `127.0.0.1`, exact `Host` allow-list (defeats DNS rebinding), `Origin`
  check on POST, JSON body limit (64 KB), strict path containment for `/vault/`, `_system/` never
  served.
- **Sandboxed vault HTML/SVG:** served with CSP `sandbox` (no `allow-same-origin`), so scripts inside
  a lesson cannot reach `/api/*`. Explain runs through the dashboard: an embed-mode lesson page
  posts the selected text to `SessionView`, which calls `/api/explain` itself and posts the answer
  back to that iframe. The sandboxed page never calls the API, and no route or method is opened to
  its null origin.
- **Zero-tool live grading:** `POST /api/grade` and `POST /api/socratic` pass the answer key and
  submission as data with tools disabled; the model cannot touch files, shell, or network, and cannot
  forge `passed`/`outcome`/`skill`/`level` (stripped/rejected by `evidence.judge()`).
- **Fenced deep authoring:** `claude_args` in `app/llm.py` keeps reads/edits inside the vault,
  protects `CLAUDE.md`, `AGENTS.md`, `.claude/`, `.mcp.json`, and `_system/keepsakes.json`, disables
  shell, strips web tools during grading, ignores vault MCP servers, and loads the engine's own
  `plugin/` with `--plugin-dir`.

See [SECURITY.md](../SECURITY.md) to report a problem.

## Tests

- `python3 -m unittest discover -s tests`: server routes, state and answer-key validation, config,
  mastery/progress, evidence ingestion, LLM provider adapters, live grader & Socratic coaching,
  MCP, CLI, and migration. Zero external dependencies.
- `cd web && npm run typecheck && npm test`: strict TypeScript check and Vitest pure-TS tests for
  the recursive-descent formula evaluator and vertical Skill Map DAG layout.
- `node web/e2e/end-to-end.spec.mjs`: real Chromium Playwright e2e suite against `python3 edu4self serve`
  (zero Vite dev server) on both fresh vaults and legacy vaults.
