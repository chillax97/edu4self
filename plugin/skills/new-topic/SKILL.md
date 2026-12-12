---
name: new-topic
description: Start a new learning topic in an edu4self vault and put it on the dashboard. Use when the learner wants to learn something new and the current folder is an edu4self vault.
argument-hint: "What do you want to learn?"
---

The learner wants a new topic: $ARGUMENTS

Everything the learner reads follows "Writing for the learner" in
[PROTOCOL.md](../check-inbox/PROTOCOL.md).

1. **Ask the intake questions, one at a time:** what they want and by when (a goal with a date
   beats a subject); what they already know; what they think they know but aren't sure of; where they
   feel weak; how much time they have. Say that what they say is kept as "You said" lines on the You
   page, where they can dispute it. Write each question and reply, word for word, into
   `learning-records/intake.md` (format in [FORMATS.md](./FORMATS.md)), then write the observations
   JSON and run `edu4self observe` with this vault, the topic and the file. For `observe`, and for
   `edu4self check` in step 6, use the engine path the vault's `CLAUDE.md` gives; when it gives
   none, run the `edu4self` script in the engine repo. It exits 1 when it rejects an observation and
   says why: fix that one, write a file with only the fixed observations, and run it again. *Done
   when it exits 0, and you can write the mission's Why and Success lines without guessing.*
2. Pick a short folder name (kebab-case) and create it in the vault with the topic files in
   [FORMATS.md](./FORMATS.md): `MISSION.md`, `RESOURCES.md` (look sources up, and give every note
   its source, because lessons are built from them), `NOTES.md`, `GLOSSARY.md`, `Dashboard.md`, and
   the folders `lessons/`, `probes/`, `reference/`, `learning-records/`, `units/`, `assets/`. Copy `lesson.css` and `quiz.js` into `assets/` from
   the vault's `how-learning-works/assets/` if it exists, otherwise from
   `template/how-learning-works/assets/` in the engine (its folder is named in the vault's `CLAUDE.md`).
3. **Map the skills** in `<topic>/graph.json` (PROTOCOL.md section 3): the skills the mission needs,
   each with a plain action `name` the learner understands cold ("Estimate load and capacity", never a
   slogan or a question), one `can` line, the regions that group them, and what each requires. Write it before the
   first unit, because every answer key names its skills from it.
4. Write the first unit: usually a calibration probe with the `write-probe` skill, because what they
   say they know is a guess until a probe shows it. When the probe has nothing to measure (a subject
   new to them), start with Lesson 01 using the `write-lesson` skill. Write the unit after it too, so
   two are ready.
5. Register the topic in `_system/state.json` as described in section 2 of
   [PROTOCOL.md](../check-inbox/PROTOCOL.md): id, title, tagline, path, colour, milestones with steps
   and the queue from step 4. Levels and history come from grades, so the topic has neither. Add a
   `gate` only if the topic ends in a high-stakes attempt. Then put its units into the vault's `PLAN.md`,
   taking turns with the other topics (PROTOCOL.md, section 5).
6. Set `updated`, write a short `coach` note about the new topic, and run the check command from the
   vault's `CLAUDE.md`. It must exit 0. Then run `edu4self gate --vault <vault> --task <id>` for each
   new task: done when it prints `OK` for each.
7. Tell the learner the topic is on the dashboard and what the first task is, with its `#submit=` link.
