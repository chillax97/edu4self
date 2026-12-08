# edu4self, for agents

edu4self is a local learning dashboard where a coding agent is the tutor. It's built to be handed to
you: a person clones this repo, opens you in it, and says what they want. Your job is one of two
branches. Pick it from the request:

- **Set it up and make it theirs** (most requests: "set this up for me", "I'm learning X", "shorter
  blocks"). Follow *Setting up for a person*. You change files in their **vault**, never in this repo.
- **Change how edu4self works** (a bug, a feature, a new setting). Follow *Changing the engine*.

Two folders, never mixed: this repo is the **engine** (code, shared by everyone, updated with
`git pull`); the **vault** is the person's own data (default `~/learn`). Personal changes live in the
vault, so updates never overwrite them.

## Product first

This repo is a product for strangers. Its builder also uses it every day, so a request can be for him
or for everyone. Before you build, decide which:

- **For the person asking** (their name, topics, schedule, goals): it goes in their vault,
  `<vault>/_system/config.json`, or stays a local, uncommitted change.
- **For the product** (a bug, a feature anyone would want): it goes in the engine, with a default
  that suits someone who has never met the builder.
- **Not sure?** Ask. A one-line question costs less than a personal joke shipped to everyone.

Engine defaults, docs, tests and examples hold no one's real name, paths, topics, timezone or taste.
Use neutral stand-ins (Kim, Sam, Spanish, Rust, `~/learn`).

## Setting up for a person

1. **Gather their wishes.** Ask, in one short round, only what they haven't said: what to call them;
   what they want to learn and why (a goal with a date beats a subject); how they like to work (session
   length, minutes a day, days a week); whether the dashboard should start at login. Offer a sensible
   default for each so they can just say yes. Done when every wish is either answered or defaulted out
   loud.
2. **Install.** Clone it shallow (`git clone --depth 1 https://github.com/chillax97/edu4self.git`, a third of the size), then from the repo:

       ./edu4self setup --vault ~/learn --name "<name>"          # add --no-service to skip start-at-login

   On Windows, write `python edu4self` wherever this file says `./edu4self`.

   It makes the vault (with a small example topic), starts the dashboard, prints the port, and gives
   Claude Code the tutor skills (the edu4self plugin) when `claude` is on the PATH. Only if its output
   lists "Give Claude the tutor skills", run those two commands yourself (other agents read the vault's
   `AGENTS.md` instead):

       claude plugin marketplace add chillax97/edu4self
       claude plugin install edu4self@edu4self

   Done when `./edu4self status` shows the server running. (With `--no-service`, start it yourself
   in the background: `./edu4self serve --vault <vault>`; its first line is the URL.)
3. **Apply the wishes** to `<vault>/_system/config.json`. Every key, range and default is in
   [docs/CUSTOMIZING.md](docs/CUSTOMIZING.md); read it before writing. Translate each wish into keys,
   for example "45-minute sessions" → `blocks.presets`; "no water reminders" → `water.every: 0`;
   "rest on Sundays" → `streak.rest_days: ["sun"]`; "call me Kim" → `name`.
   - **Write the whole config.** Missing top-level sections fall back to *defaults*, not to what's in
     the file now. Read the current file (or `GET /api/config` → `.config`), change it, write it all
     back. `POST /api/config` with `{"config": {...}}` does the same and answers 400 with the reason
     when a value is out of range.
4. **Verify.** Run `./edu4self check --vault <vault>`. Done when it prints `config.json: OK` and exits
   0, and `curl -s http://127.0.0.1:<port>/api/config` shows `"error": null` and their values.
5. **Hand over.** Tell them: the dashboard URL; that **⚙ Settings** changes all of this later without
   you; and the next move, which happens in the vault, where the tutor instructions live:

       cd <vault> && claude
       > I want to learn <what they want to learn>      (or /edu4self:new-topic)

   If they want to remove the example topic, that's a vault change too (its `AGENTS.md` says how).

## Changing the engine

Read [CONTRIBUTING.md](CONTRIBUTING.md) first (ground rules: no runtime dependencies, local only, one
writer per file), then [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md) for the map. The contract with
the tutor is [docs/PROTOCOL.md](docs/PROTOCOL.md); keep `plugin/skills/check-inbox/PROTOCOL.md` an
exact copy.

Work test-first in a throwaway vault (`./edu4self init /tmp/x --name Dev --port 4800`), never in a
real one. Done when all suites pass:

    python3 -m unittest discover -s tests
    node web/e2e/end-to-end.spec.mjs && node web/e2e/accessibility.spec.mjs
    cd web && npm ci && npm run typecheck && npm test

While working, run only the changed test file; run the full suite before a push.

Commit each self-contained step on its own, subject tagged `[ADD]`, `[IMP]`, `[FIX]`, `[DOC]` or
`[TEST]`.
