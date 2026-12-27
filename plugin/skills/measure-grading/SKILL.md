---
name: measure-grading
description: Maintainer skill for measuring edu4self's grading accuracy and repeat consistency against the private honesty-test set. Use after any change to grading prompts, rubric rules, checker trace summaries, or the grading model.
---

This skill is for edu4self maintainers. Learners do not have the private labelled answer set, so stop immediately if the private honesty-test directory is missing.

## 1. Locate the private test set and engine

Check for the private honesty-test checkout (for example `notes/honesty-test` inside a local checkout or `~/notes/edu4self/honesty-test`). If neither exists, tell the caller that the private honesty-test repository is not present on this machine and stop.

Use an explicit `--engine <path>` pointing at the exact edu4self checkout or commit you are measuring. Record `git -C <engine> rev-parse --short HEAD` before running. Never edit the engine while a measurement run is in progress.

## 2. Run the free checks first

Always run the free checks before spending money:

```sh
python3 -m unittest discover -s <test>/tests
python3 <test>/run.py --fake --set code --engine <engine>
FAKE_CLAUDE_LENIENT=1 python3 <test>/run.py --fake --set code --engine <engine> --out /tmp/h-lenient && python3 <test>/score.py /tmp/h-lenient
FAKE_CLAUDE_STRICT=1 python3 <test>/run.py --fake --set code --engine <engine> --out /tmp/h-strict && python3 <test>/score.py /tmp/h-strict
```

Confirm:
- All unit tests pass without hitting `claude-eval`.
- The lenient fake fails the false-pass threshold.
- The strict fake fails the false-fail threshold.

## 3. Quote cost and caps before any paid run

Every real run uses `--path engine` (the exact `grader.grade_attempt` path behind `POST /api/grade`), calling `~/.claude/bin/claude-eval` on Sonnet. Never call raw `claude -p`.

Before passing `--yes`, state:
- The chosen set (`code`: 20 answers, `made-up`: 80 answers, `saf`: 100 answers, `all`: 200 answers) and repeat count (`--repeat 3` for flip rate).
- Total call count (`answers * repeats`) and estimated cost at $0.014 to $0.019 per Sonnet call.
- The `claude-eval` spending caps ($3 and 300 calls per `--eval-run` name, $6 per 5-hour window).

Start a paid run only after the maintainer approves the set and cost.

## 4. Run and score

Pick a fresh, descriptive `--eval-run` name for each run (never reuse `honesty`, whose ledger history accumulates across runs):

```sh
python3 <test>/run.py --set code --repeat 3 --eval-run <name>-code --engine <engine> --yes
python3 <test>/run.py --set made-up --repeat 3 --eval-run <name>-madeup --engine <engine> --yes
python3 <test>/score.py <out-folder>
```

If a run stops on a budget cap, everything from completed batches is already saved on disk. Read actual dollar spend and exact model IDs from `~/.claude/eval-ledger/ledger.jsonl` for that `--eval-run` name, because a cap stop loses the in-flight batch's cost row.

## 5. Report the real numbers

Report plainly without softening:
- Per set: false-pass count, rate, and 95% Wilson upper bound computed per unique answer (not inflated by repeats).
- Per set: false-fail count and rate.
- Per set: 2-way (`pass` vs `not pass`) and 3-way (`pass` / `follow-up` / `not yet`) flip rates across repeats, with repeat count.
- Per-category breakdown and every threshold status (`[met]` or `[NOT met]`).
- Metadata: path (`engine`), engine commit, exact model IDs from `ledger.jsonl`, date, call count, and total ledger cost.

Never change labels, gold answers, or grading rules to make a score look better. Fix the grader in a separate commit and re-run the same test afterward.
