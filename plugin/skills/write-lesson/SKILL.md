---
name: write-lesson
description: Write the next lesson, lesson part, redo or exercise for a topic in an edu4self vault and put it on the dashboard. Use whenever a lesson page is due, including when grading or a new topic unlocks one, or the plan needs its next unit written ahead.
argument-hint: "Which topic, and what should the lesson teach?"
---

A **lesson** is one short HTML page that teaches one idea and ends in closed-book exercises the learner
answers from the dashboard. Reading it is not proof; the graded answers are. Write it for: $ARGUMENTS

1. **Follow the learner's tutor rules.** Run `./edu4self rules --vault <vault>`. It prints the rules
   the learner accepted from the tutor review, grouped by what they apply to. Follow every `lessons`
   rule in this page, and every `exams` rule in its exercises and answer key. When the shell is not
   available, read `_system/overseer/rules.json` and follow the active rules whose `applies_to` is
   `lessons` or `exams`.
2. **Read before writing.** In the topic folder: `MISSION.md`, `NOTES.md` (how they like to be
   taught), `GLOSSARY.md`, `RESOURCES.md`, `learning-records/` (the intake first), `assets/`, and the
   last lesson. In the vault: `PLAN.md` (which unit this is and what comes after), the topic's
   `graph.json` (its skills and what each requires), `_system/progress.json` (each skill's level) and
   `_system/profile.json`: its **You said** lines are what the learner told you, in the intake or in
   a note they added later; a line that names a gap, a goal or a wish is the one to teach to. When
   the profile is missing, read the `stated` observations in `_system/observations.jsonl` instead.
   *Done when you can name the one idea, the skill it teaches, the learner's evidence that they're
   ready for it, and the source you'll teach it from.* A
   skill the lesson requires that is below level 2 in `progress.json` means a probe or a repair unit
   first (`write-probe` skill), not this lesson.
3. **Size it.** One idea, about 15 minutes, one tangible win tied to the mission. An idea that needs
   two new terms or two exercises of different kinds is two **parts**: each its own page, task and
   exercise, numbered `Lesson 05 · part 1`, `part 2`.
4. **Write the page** at `<topic>/lessons/NNNN-<slug>.html` (one past the highest number), in the
   shape of the vault's example lesson (`how-learning-works/lessons/0001-*.html`) or the topic's last
   lesson:
   - `<head>` links `../assets/lesson.css`; `quiz.js` loads at the end of `<body>`. Use the shared
     classes (`wrap`, `masthead` with `kicker`, `dek`, `meta`, `note`, `quiz`, `trace`, `formula`,
     `hint`, `nav`) and no colours or fonts of your own: the server lays `lesson.css` over the page,
     and inline styling fights it.
   - Masthead: `Lesson NN · <topic> · milestone Mx`, the title, a one-line dek, prerequisites, a link
     to the cheat sheet and the minutes.
   - **Section 0, before you read:** one closed-book question on what's coming. A wrong guess here is
     part of the method.
   - Short numbered sections, each with an in-page `.quiz` for instant feedback. Options are the same
     length, and the right one moves position between questions. (The dashboard also shuffles
     them; mark a quiz `data-fixed` when its order matters, as with "all of the above".)
   - **Fade help on procedures.** When the skill is a multi-step procedure, calculation, trace, or code pattern, move in three steps before the closed-book exercises: (1) one complete worked example on a small concrete input showing every step; (2) one partial completion step on a different small input where the setup is given and the learner fills only the key decision or middle step, built as that section's `.quiz` (choice, numeric, or text, all supported by `quiz.js`) or the trace's predict step, never a new widget; (3) the closed-book exercises with no scaffolding left. Skip fading when the skill has no multi-step procedure (such as naming a tradeoff or an open design judgment).
   - Facts come from `RESOURCES.md`; cite them inline and list them under Sources, with the same
     source each note ends in. A fact you know without a source is tagged `[model knowledge]` there.
     Point at one primary source worth reading next.
   - **Last section, "Exercises (submit these from the dashboard)":** "Close this page first," then
     numbered questions answered from memory, in `<ol class="exercises">`: explain, apply, predict.
     None of them can be answered by copying a line of the page. Make one of those exercises (on the same skill, not an extra exercise of a second kind) a **transfer** problem that changes the surface setting, numbers, or constraints from the worked example so answering proves the idea transfers instead of repeating the page. Reverse the direction of a calculation only when the page teaches or practises that reverse direction. Stay inside **Teach before you test**: no untaught terms or unstated prerequisites.
   - **Teach before you test.** List what each exercise needs: every term in its wording and every
     step of its answer. Each one is taught on this page, in `GLOSSARY.md` or in an earlier lesson of
     the topic. A domain word in a question ("tick", "trading pair", "conjugate") is explained on the
     page or added to `GLOSSARY.md`. An exercise that needs a skill no lesson has taught yet is cut or
     moved to the lesson that teaches it.
   - Words: follow "Writing for the learner" in PROTOCOL.md, in the topic's glossary terms. Read the
     page back once and rewrite any sentence you had to read twice. Core words like Lesson 05, Exercises and
     Check answer stay plain.
5. **Branches**, when they apply:
   - **Exercise with a checker** (code, calculations a script can check): a folder
     `<topic>/exercises/<task-id>/` with the learner's starter file, `check.py` beginning with the
     work-record lines from PROTOCOL.md section 6, and `HINTS.md` with one `## n · name` heading per
     hint, smallest nudge first. The spec in the page gives Input, Output, two worked Examples and
     Constraints per function. `check.py` must test every worked Example from the page plus the edge
     cases the spec promises. Test the checker on a copy of the folder outside the vault (inside it
     the runs would land in the learner's work record): the starter fails, your solution passes, and
     every Example's output is what you printed in the spec. Write the files that replace the starter
     to `_system/solutions/<topic path>/<task-id>/`, with the same names. `_system/` is never served,
     so the solution stays as private as the answer key. Optionally add wrong solutions under
     `_system/wrong/<topic path>/<task-id>/<name>/`: replacement file(s) plus a `witness.py` that
     exits 0 on the reference solution and non-zero on the wrong one. Write a mistake an honest learner could make, never a lookup table or special-cased inputs. Set `SPEC` in `witness.py` to the exact page line it breaks, and use only inputs the page allows. The gate reads `SPEC` with `ast.parse` (it never runs the file) and discards the candidate when the quote is missing or not in the lesson page or starter files, then asks one model check whether the witness tests a behavior the spec requires and the wrong solution is an honest mistake; only yes to both holds the task, and a rejected candidate is printed for you without holding it. The gate lays a candidate over
     the reference solution, not the starter, so a multi-file exercise still runs. It proves the
     witness passes the reference and fails the wrong solution, then runs `check.py` on the wrong
     solution; when a proven wrong solution passes, `edu4self gate` holds the task. A folder without
     `witness.py` or a replacement file, or one that includes `check.py`, is ignored and reported as
     discarded.
   - **Redo** of a missed lesson: check the latest kept grade in `_system/grades.jsonl` (`questions[].errors` and `questions[].missing`) and `_system/profile.json` misconceptions. When `questions[].errors` or the profile records a wrong belief, open with a short **refutation** on a different concrete case from the missed question: state the wrong model plainly, run it on that small case to show where it breaks, and put the right rule beside it. Never invent a misconception when none was recorded (re-teach the gap from `questions[].missing` instead), and never quote the original question, its answers, or its key points. Follow with a one-screen refresher focused on the broken step, then new closed-book exercises on the same skill.
6. **Write the answer key** at `_system/keys/<topic path>/<task-id>.md`, in the format of PROTOCOL.md
   section 7, now, before any answer exists. One section per exercise, each with one `Skill:` line
   naming the skill it checks (add a new skill to `graph.json` first) or `Skill: none`; an exercise
   that checks two skills is two exercises. Each section lists the required points (each one a
   claim you can check yes or no in an answer, and only what the question asks for), the wrong answers to
   watch for (the misconceptions the page warns about), and what is not required (examples, extras,
   other correct routes). For a checker exercise, what the code must do in full, including what
   `check.py` doesn't test. When the key grades the learner's code, the question asks for that code and its rules, not only the checker's last line. Show the form of that line on the page. An
   exercise with no single right answer (defend a decision in their own
   project, tell a story, talk through a design) gets an open section instead: criteria (qualities any
   good answer has) and reference facts, never one pinned answer. Never link the key from the page or
   put its points in a hint.
7. **Keep the cheat sheet.** Add what's worth keeping to `<topic>/reference/NNNN-<slug>.html` and link
   it both ways.
8. **Put it on the dashboard.** Add the task to the topic's `queue` in `_system/state.json`
   (PROTOCOL.md section 3): `id` like `<topic>-lesson-05`, `kind: "lesson"`, `label`, `title`, a
   one-line `why`, `href: "/vault/<topic>/lessons/<file>"`, `effort` (minutes and exercises),
   `skills` (the skill ids from `graph.json` the lesson teaches) and `submit: {type: "answers", intro:
   "Close the lesson first and answer from memory. Short is fine.", fields: [...], hints: [...]}`
   with one field per exercise: its number, then the page's question word for word (`"2. <the whole
   item>"`). Never shorten or reword it. The page is closed while the learner answers, so the form is
   the only place they can read the question. `hints` has one "What this asks" hint per field, at most
   600 characters: it defines the terms the question uses, says in plain words what is being asked,
   and names the lesson section it builds on. It never states a required point or the answer, and never
   lists the kinds of answer the key lists. Add `exercise` for a checker folder, `calculator: true`
   only when the rules allow one. The HTML page is the only lesson format; a `step-trace` figure is the
   only optional interactive part. It is `todo` if it's the
   learner's next unit, otherwise `locked` with an `unlock` line. Never `done`: the engine marks it
   done when a grade passes. Choose `skills` from what the lesson teaches, before you write the
   exercises, never from the key: every skill there gets a key section, and every section names one of
   them or `none`.
9. **Check that the exam measures the lesson.** Start a separate checker agent: in Claude Code use the
   Agent tool. When no separate agent tool exists, play the checker from the lesson and key only, in a
   fresh pass. Give it the lesson page, the task's `skills`, the exercises and the key, never your
   reasoning for them. It answers `{approved,
   coverage per skill, out_of_lesson: [question numbers with the quoted untaught thing], requests}`.
   Tell the writer and the checker the loop has at most 6 rounds. Revise the questions and the key
   from its requests each round. If round 6 ends without approval, drop the questions still in
   dispute. For each skill left without a question, write "not measured yet" for the next unit in
   `PLAN.md`. If no question is left, write the exam again once from scratch. Then `edu4self check`
   must pass.
10. **Plan and check.** Update `PLAN.md` (PROTOCOL.md section 5): the unit in its slot, a recall check a
   few units later, a line under Changes. Recall questions from this lesson, once it passes, each get
   a `key` naming their key section (PROTOCOL.md section 3). Set `updated`, then run the check command
   from the vault's
   `CLAUDE.md`. Then run `edu4self gate --vault <vault> --task <id>` for each new task: it must print
   `OK` for each. (From the dashboard panel there is no shell: the server runs both after you
   reply.)

## Traces

A **trace** is an animated figure of values moving between named structures over steps. Use one
when the lesson's idea is exactly that: a cache, a queue, a stack, a table, accounts. A trace is
not decoration: no trace for content with nothing that moves.

- Write the ops shape from `TRACES.md`, beside this skill, inside `<figure class="step-trace">`.
- Keep it to at most 8 steps, and include exactly one predict step, on the move the learner is
  most likely to get wrong.
- Keep each step note plain: it is lesson text, and the exam may draw on it.
- A lesson's numbered steps use `<ol class="trace">`. A trace figure is `figure.step-trace`. They
  are different things.
- `edu4self check` validates every trace, and the gate holds the task back while one is broken.

**Done when** the page opens from its task link, every exercise has a matching `submit` field and a
section in the answer key, the check exits 0, `edu4self gate --vault <vault> --task <id>` prints `OK`
for each new task (its taught audit included: fix any point or term it names as untaught), and, for an open topic, `PLAN.md` shows two units fully written: the learner's current one and the next.
Tell the learner what the lesson is for in one line and give its link,
`http://127.0.0.1:<port>/#submit=<task-id>`.
