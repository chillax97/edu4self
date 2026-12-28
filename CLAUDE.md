@AGENTS.md

## No users

edu4self has no users today and probably never will. Don't spend work on backward compatibility, migrations,
upgrade notes or "what existing users will see". Change things directly.

## The learner's eye first

Describe every feature first by what the learner sees and when. A mockup helps. The learner sees, edits or runs into
everything that is valuable to them and nothing else, and always knows what is going on. Never interrupt a lesson.
Prefer a one-line status to silence, and keep evidence one click away instead of on screen.

## The learner's honesty is theirs

Never design, test or fix against a learner cheating their own grader, for example a prompt injection in an answer.
Grading work targets honest answers: false fails, false passes on honest wrong answers, and flips.

## Working on the engine

- What matters most is a reliable tutor: rank work by how much it makes lessons, grading or trust more reliable, measured.
- Ask the maintainer before any run expected to cost more than $1, with the estimate, unless a local budget wrapper already caps the run.
- Run any manual `./edu4self` command (setup, init, serve) with `EDU4SELF_CONFIG_HOME` set to a temp dir; otherwise `setup` or `init --make-default` repoints the real `~/.config/edu4self/settings.json`. The e2e harness (`makeVault`) already isolates it.
- Put `[skip ci]` in the head commit message when pushing to `main`.
- Grade with sonnet, never haiku: the same answers graded 5 times gave 4 different haiku results and 1 sonnet result (2026-12-08). Measure before changing the grader model or prompt.
- Every prompt that writes text a learner reads carries `WRITING_RULES` from `app/grader.py`.
- A repeatable tutor workflow becomes a skill in `plugin/skills/`; maintainer-only checks and evals live outside the learner plugin.
- "Inefficiency" in an audit means how the engine gets built (workarounds, reinvention, fix-after-fix chains), never a learner's study progress.
