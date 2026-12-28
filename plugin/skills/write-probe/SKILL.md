---
name: write-probe
description: Write a probe, checkpoint or spaced recall check for a topic in an edu4self vault and put it on the dashboard. Use to measure what the learner knows before teaching, to test a milestone, or to check days later that a passed lesson stuck.
argument-hint: "Which topic, and what should it measure?"
---

A **probe** measures and teaches nothing. Its answers decide what to teach and what to skip, so it
only works unaided. A **checkpoint** is the same at the end of a milestone; a **recall check** is a
checkpoint on one passed lesson, a few units after it. Write it for: $ARGUMENTS

1. **Follow the learner's tutor rules.** Run `./edu4self rules --vault <vault>`. It prints the rules
   the learner accepted from the tutor review, grouped by what they apply to. Follow every `exams`
   rule in the probe and its answer key. When the shell is not available, read
   `_system/overseer/rules.json` and follow the active rules whose `applies_to` is `exams` or
   `lessons`.
2. **Pick the atoms.** List the separate things to measure: for a calibration probe, the
   prerequisites the mission needs; for a checkpoint, the milestone's skills; for a recall check, the
   lesson's core idea. Read `MISSION.md`, the learning records, `PLAN.md`, the topic's `graph.json`
   and `_system/progress.json` (levels, what is due, and the topic's `unproven` skills) first. A probe
   may include the `unproven` skills: they are the ones the learner missed and has not shown since.
   *Done when each atom is one skill of `graph.json` (add it there if it is missing) that a single
   question can show or fail to show.*
3. **Write the questions,** one atom each, so a wrong answer names the missing piece. Ask the learner
   to produce (explain, compute, predict, write), never to recognize; no options to pick from, no
   hints, no worked example nearby. Build from easy to hard and stop at about 10 minutes. On a recall
   check, ask it differently from the lesson's own exercises.
4. **Write the page** at `<topic>/probes/NNNN-<slug>.md`, in the shape of the vault's example probe
   (`how-learning-works/probes/0001-*.md`):
   - frontmatter `tags: [probe, ...]`, `status: open`, `rules: no-lookup` (or what is allowed);
   - `# Quick check: <title>` (`Milestone check`, `Recall check` for the others), the title in the
     learner's words;
   - **What this measures**, in one line, and that "I don't know" is a useful answer;
   - **Rules**: from memory, nothing looked up, no running code, no AI, unless the rules say so;
   - **Questions**, numbered;
   - a last line: answer on the dashboard, then press Check answer.
   Words follow "Writing for the learner" in PROTOCOL.md. A probe is a measurement, so keep any jokes out; the dashboard supplies the
   page.
5. **Write the answer key** at `_system/keys/<topic path>/<task-id>.md`, in the format of PROTOCOL.md
   section 7, before any answer exists: per question, one `Skill:` line naming its atom's skill (or
   `Skill: none` for a habit or goal question), the required points (each checkable yes or no, one claim each, and only what the question asks for),
   the wrong answers that would show the atom is missing, and what is not required. A question with no
   single right answer (habits, goals, the learner's own work) gets an open section: criteria and
   reference facts, never one pinned answer. On a recall check,
   key the lesson's core idea, not its exercises' wording, under the lesson's skill. Never link the key
   from the page.
6. **Put it on the dashboard.** Add the task to the topic's `queue` in `_system/state.json`
   (PROTOCOL.md section 3): `kind: "probe"` or `"checkpoint"`, `label` (`Quick check`, `Milestone check`,
   `Recall check`), `title`, `why` (what it decides), `href: "/vault/<topic>/probes/<file>"`,
   `effort`, `rules` (one line, the same as the page), and `submit: {type: "answers", intro, fields}`
   with one field per question: its number, then the page's question word for word. Never shorten or
   reword it; the form is where the learner reads the question. `calculator: true` only when the rules allow
   one and the question isn't testing mental arithmetic. A recall check stays `locked` with an
   `unlock` line until its slot in the plan comes up. Never `done`: the engine marks it done when a
   grade passes.
7. **Plan and check.** Slot it in `PLAN.md` (PROTOCOL.md section 5: a recall check goes a few units
   after its lesson, never right after), add a line under Changes, set `updated`, and run the check
   command from the vault's `CLAUDE.md`. Then run `edu4self gate --vault <vault> --task <id>` for the
   new task: it must print `OK`.

**Done when** every question tests exactly one atom, every question has a matching `submit` field
and a section in the answer key,
the check exits 0, `edu4self gate --vault <vault> --task <id>` prints `OK`, and the learner has its
link, `http://127.0.0.1:<port>/#submit=<task-id>`, with one line on why doing it unaided matters.
