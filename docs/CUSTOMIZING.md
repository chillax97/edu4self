# Customizing edu4self

Settings live in `_system/config.json` in your vault. The dashboard's Settings panel changes `name`, `goals.day_minutes`, `goals.week_days`, `water.every`, and the `llm` keys `provider`, `fast_model` and `deep_model`. For the other keys, edit the file by hand or ask the tutor, then run `./edu4self check --vault <vault>`.

If the file has a mistake, the dashboard uses the defaults, and `./edu4self check` prints what is wrong.

## Settings

<!-- settings:start -->

| key | what it does | values | default |
|---|---|---|---|
| `name` | your name, saved in config | text up to 60 characters; empty uses the name in the plan | `""` |
| `goals.day_minutes` | focused minutes a day | whole number 10 to 960 | `60` |
| `goals.week_days` | days a week with a block | whole number 1 to 7 | `4` |
| `water.every` | minutes between glasses during a block | 15, 30, or 0 for off | `15` |
| `streak.rest_days` | weekdays that never break your streak | a list of `"mon"`, `"tue"`, `"wed"`, `"thu"`, `"fri"`, `"sat"`, `"sun"`, never all seven | `[]` |
| `blocks.presets` | durations in the focus timer | 1 to 4 whole numbers, each 1 to 240 minutes | `[25, 50, 90]` |
| `blocks.kinds` | kinds of focus block | 1 to 8, see below | Lessons, Practice, Reading, Free, Play |
| `obsidian.enabled` | open `.md` links in Obsidian | `true` or `false` | `false` |
| `obsidian.vault` | Obsidian vault name | text up to 120 characters | `""` |
| `llm.provider` | the agent used to grade answers | `auto`, `claude`, `codex`, `gemini` or `api` | `"auto"` |
| `llm.fast_model` | model name for grading | text up to 80 characters; empty uses the provider's default | `""` |
| `llm.deep_model` | model for the author panel's Claude Code runs (writing lessons and probes) | text up to 80 characters; empty uses Claude Code's default | `""` |

<!-- settings:end -->

### Rest days

`streak.rest_days: ["sat", "sun"]` lets you rest without losing your run of days in a row. A rest day with no finished block is skipped. It neither breaks the streak nor adds to it. A rest day with a block counts like any other day. Any other day with no block breaks it. The default counts every calendar day.

### Kinds of block

Each kind is `{"id": "practice", "label": "Practice", "color": "mock", "minutes": 60}`.

- `id` is how past blocks refer to the kind. It uses lowercase letters, digits, `-` or `_`, starts with a letter, and has at most 24 characters.
- `label` is what you see, up to 24 characters.
- `color` is `#rrggbb` or one of `lesson`, `probe`, `checkpoint`, `reading`, `project`, `mock`, `coral`, `amber`, `green`. The v2 dashboard doesn't show block colors yet.
- `minutes` is optional and sets the duration picked when you choose this kind, 1 to 240 minutes.

### Grading models

`llm.provider` picks the agent that grades answers. `auto` uses the first ready one among Claude Code, Codex CLI, Gemini CLI and an API key, in that order. You can pin one provider here or in Settings. `llm.fast_model` names the model used to grade answers; leave it empty to use the provider's default, which is sonnet for Claude Code. `llm.deep_model` names the model Claude Code uses when the Ask tutor panel writes lessons and probes; leave it empty for Claude Code's default.

The dashboard's Ask tutor panel needs Claude Code. With Codex CLI or Gemini CLI, run the agent in the vault folder to write lessons; it reads the vault's `AGENTS.md`. An API key only grades answers.

### Obsidian

With `obsidian.enabled` on, `.md` links open in the Obsidian app with the `obsidian://` scheme, in the vault named by `obsidian.vault`, or the vault folder's name by default. Off, they open as plain text in the browser. Lesson and probe pages on your plan always open in the browser, where you answer them.

### Changing the port

The port is chosen at `setup` or `init` (default 4747) and stored with the vault in `~/.config/edu4self/settings.json`. To change it, run `./edu4self install --port 4800`, which rewrites the login service. The port is also written into your vault's `CLAUDE.md`, `AGENTS.md` and `Home.md` when the vault is made. No command rewrites them for an existing vault, so update the port in all three by hand.

## Changing more than settings

The dashboard is built from `web/` into `app/static/`. See [ARCHITECTURE.md](ARCHITECTURE.md) for the code, and [CONTRIBUTING.md](../CONTRIBUTING.md) to send a change.
