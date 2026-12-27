# edu4self

[![CI](https://github.com/chillax97/edu4self/actions/workflows/ci.yml/badge.svg)](https://github.com/chillax97/edu4self/actions/workflows/ci.yml) [![License: MIT](https://img.shields.io/badge/license-MIT-blue.svg)](LICENSE)

A local web dashboard and a folder of plain files where you learn a technical topic by doing short lessons and answering questions from memory. A coding agent you already pay for writes the lessons and the answer keys.

![The dashboard: a lesson's first step, with the top bar for Session, Topics, History, Focus, Author and Settings](docs/images/session.png)

## Quick start

```sh
cd ~
git clone --depth 1 https://github.com/chillax97/edu4self.git
cd edu4self
./edu4self setup --vault ~/learn --name "Kim"
```

It needs Python 3.9 or newer, a browser and one coding agent (see [What you need](#what-you-need)). `setup` opens the dashboard at `http://127.0.0.1:4747`. [Set it up](#set-it-up) has the details and the Windows form.

## How it works

1. Tell the tutor what you want to learn, with `/edu4self:new-topic` in Claude Code inside the vault or with the Author button on the dashboard. It builds a skill map for the topic: skills, and which skill needs which.
2. The tutor writes a lesson. A lesson is a sequence of steps: predict, explain, a worked example, a step with a blank to fill that the page checks at once, then questions you answer with the lesson hidden. Some lessons have a coding exercise with a `check.py` you run.
3. You submit answers on the dashboard. A fast model grades them against the answer key the tutor wrote before you answered. The fast model is sonnet for Claude Code and the provider's default for the others, unless you set one in Settings. If one point is unclear, it asks one follow-up question. If you missed something, a short back-and-forth asks you about it without giving the answer away.
4. Each graded answer is evidence for one skill. The dashboard computes each skill's level from that evidence. A level drops when you have not shown it for a while. When a skill's computed recall date comes due, the dashboard asks a short recall question. Nobody sets a level by hand.
5. Before a lesson reaches you, it is checked. The exercise's starter must fail its checker and the tutor's solution must pass, and a model flags answer-key points the question never asks for. Lessons written from the Author panel are checked automatically after the tutor finishes; problems show there, and the tutor gets one try to fix them. When you write lessons with an agent in a terminal, the agent runs `./edu4self gate` itself.

## What you need

- Python 3.9 or newer. On a fresh Mac, the first `git` or `python3` command asks to install the Command Line Tools; say yes.
- A browser.
- One coding agent:
  - Claude Code grades answers and writes lessons from the dashboard's Author panel.
  - Codex CLI grades answers. Run it in the vault folder to write lessons; it reads the vault's `AGENTS.md`.
  - Gemini CLI grades answers. Run it in the vault folder to write lessons.
  - An API key in `~/.config/edu4self/llm.json` grades answers only, so lessons still need one of the agents. The file names `provider` (`anthropic` or `openai`), `api_key`, and an optional `base_url`:

    ```json
    {"provider": "anthropic", "api_key": "sk-ant-..."}
    ```

Claude Code and Codex were tested live. Gemini CLI was not. The grading model is chosen automatically or in Settings.

## Set it up

```sh
cd ~
git clone --depth 1 https://github.com/chillax97/edu4self.git
cd edu4self
./edu4self setup --vault ~/learn --name "Kim"
```

On Windows, write `python edu4self` wherever this page says `./edu4self`, for example `python edu4self setup --vault ~/learn --name "Kim"`. Clone into your home folder, not Documents, Desktop or Downloads: macOS can keep the login service out of those.

`setup` makes the vault with a small example topic, starts the dashboard, opens your browser, and starts it at login. Skip the login service with `--no-service`, or skip the Claude Code plugin with `--no-plugin`. When `claude` is on your PATH, `setup` installs the plugin for you. With `--no-service`, nothing runs until you start it: run `./edu4self serve --open` and keep that terminal open.

Open the URL it prints, normally `http://127.0.0.1:4747`.

Other commands: `status`, `check`, `doctor`, `gate`, `serve`, `restart`. Run `./edu4self --help` for all of them.

## Your first lesson

1. The example topic is ready to try first. Open Session, answer from memory, and press Check answer.
2. To start your own topic in Claude Code, click Author, pick New topic, edit the text, then click Run. In a terminal you can instead run `cd ~/learn && claude` and then `/edu4self:new-topic`.
3. With Codex or Gemini, run `cd ~/learn && codex` (or `gemini`) and type "I want to learn <topic>". Both read the vault's `AGENTS.md`.
4. Open Topics and pick a topic to see its skills and their levels.

## Your files

The vault keeps everything: the plan in `_system/state.json`, the answer keys in `_system/keys/`, your settings in `_system/config.json`, your submissions and grades under `_system/`, and one folder per topic with its skill map, lessons and exercises. It is plain text you own. The files stay on your computer. There is no account and no cloud.

## Change settings

Settings on the dashboard changes your name, your daily minutes and days a week, the water reminder, the LLM provider, and the fast and deep model names. Everything else, such as rest days, focus block presets, block kinds and Obsidian links, lives in `_system/config.json`. [docs/CUSTOMIZING.md](docs/CUSTOMIZING.md) lists every key with its range and default.

## Coming from v1

v2 removes the five rooms and the classic view, music and soundscapes, bar voices and lines, printable cards, gifts, email recaps, and the `edu4self mail` command, along with the `bar.*`, `music.*`, `theme` and `stream.*` config keys. v1 stays available at the git tag `v1-archive`.

## Contributing

Read [CONTRIBUTING.md](CONTRIBUTING.md) before you send a change. [AGENTS.md](AGENTS.md) explains what the tutor does in a vault, and [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md) maps the code.

## License

[MIT](LICENSE). Bundled third-party assets keep their own licenses; see [CREDITS.md](CREDITS.md).
