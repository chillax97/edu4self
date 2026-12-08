import json
import os
import shutil
import sys
import tempfile
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
ENGINE = os.path.dirname(HERE)
APP = os.path.join(ENGINE, "app")
sys.path.insert(0, APP)

import content  # noqa: E402
import grader  # noqa: E402

ENTRY = {"kind": "answers", "task": "sp-01", "topic": "sp", "fields": {"1. Q": "answer"}}
INBOX_ENTRY = {"id": "a1", "topic": "sp", "task": "sp-01", "kind": "answers",
               "fields": {"1. Q": "My answer."}}

CLOSED_KEY = """# Answer key: sp-01

## 1. Question one

Skill: skill-alpha

Required:
- 1a. First required point.
- 1b. Second required point.

Wrong answers to watch for:
- A misconception.

Not required:
- An extra.

## 2. Question two

Skill: none

Required:
- 2a. Third required point.
"""

MIXED_KEY = """# Answer key: sp-01

## 1. Question one

Skill: skill-alpha

Required:
- 1a. First required point.
- 1b. Second required point.

## 2. Question two

Skill: skill-beta

Criteria (what a good answer does, by any route):
- 2a. Names a decision and one rejected alternative.
- 2b. Gives a reason that fits the project's constraints.

Reference (facts the answer may draw on; the learner may know more):
- 2x. The audit samples 5% of agreed fields.
- The second reader comes from a different vendor.

Contradictions to watch for:
- 2y. Saying the audit rate is 10%.

## 3. Question three

Skill: none

Required:
- 3a. Fourth required point.
"""

SINGLE_OPEN_KEY = """# Answer key: sp-01

## 1. Question one

Skill: skill-alpha

Required:
- 1a. First required point.

## 2. Question two

Skill: skill-beta

Criteria (what a good answer does, by any route):
- 2a. Names a decision and one rejected alternative.
- 2b. Gives a reason that fits the project's constraints.

Reference (facts the answer may draw on; the learner may know more):
- 2x. The audit samples 5% of agreed fields.

Contradictions to watch for:
- Saying the audit rate is 10%.
"""

MULTI_OPEN_KEY = """# Answer key: sp-01

## 1. First

Skill: skill-alpha

Required:
- 1a. Required one.

## 4. Fourth

Skill: skill-delta

Criteria (what a good answer does, by any route):
- 4a. Criterion four.

## 2. Second

Skill: skill-beta

Criteria (what a good answer does, by any route):
- 2a. Criterion two.

## 3. Third

Skill: none

Required:
- 3a. Required three.
"""


def write_text(path, text):
    parent = os.path.dirname(path)
    if parent:
        os.makedirs(parent, exist_ok=True)
    with open(path, "w", encoding="utf-8") as fh:
        fh.write(text)


def write_json(path, value):
    write_text(path, json.dumps(value))


def make_vault(root, key_text, entry=None):
    vault = os.path.join(root, "vault")
    write_json(os.path.join(vault, "_system", "state.json"),
               {"schema": 2, "topics": [{"id": "sp", "path": "sp"}]})
    write_text(os.path.join(vault, "_system", "inbox.jsonl"),
               json.dumps(entry or INBOX_ENTRY) + "\n")
    write_text(os.path.join(vault, "_system", "grades.jsonl"), "")
    write_text(os.path.join(vault, "_system", "keys", "sp", "sp-01.md"), key_text)
    return vault


def open_lines(text):
    return [line for line in text.splitlines() if line.startswith("Open sections:")]


class OpenQuestionsTest(unittest.TestCase):
    def setUp(self):
        self.root = tempfile.mkdtemp(prefix="edu4self-open-questions-")
        self.addCleanup(shutil.rmtree, self.root, ignore_errors=True)

    def test_01_closed_sections_have_required_points_in_order(self):
        sections = content.parse_key(CLOSED_KEY)
        self.assertIsInstance(sections, list)
        self.assertEqual([section.n for section in sections], [1, 2])
        self.assertEqual(sections[0].points, ("1a", "1b"))
        self.assertIs(sections[0].open, False)
        self.assertEqual(sections[1].points, ("2a",))
        self.assertIs(sections[1].open, False)

    def test_02_open_section_points_are_its_criteria_ids(self):
        sections = content.parse_key(MIXED_KEY)
        self.assertEqual([section.n for section in sections], [1, 2, 3])
        self.assertIs(sections[0].open, False)
        self.assertEqual(sections[0].points, ("1a", "1b"))
        self.assertIs(sections[1].open, True)
        self.assertEqual(sections[1].points, ("2a", "2b"))
        self.assertIs(sections[2].open, False)
        self.assertEqual(sections[2].points, ("3a",))

    def test_03_reference_and_contradictions_bullets_are_never_points(self):
        sections = content.parse_key(MIXED_KEY)
        section = sections[1]
        self.assertIs(section.open, True)
        self.assertEqual(section.points, ("2a", "2b"))
        self.assertNotIn("2x", section.points)
        self.assertNotIn("2y", section.points)
        single = content.parse_key(SINGLE_OPEN_KEY)[1]
        self.assertEqual(single.points, ("2a", "2b"))
        self.assertNotIn("2x", single.points)

    def test_04_section_number_skill_and_skill_count_hold_for_both_kinds(self):
        sections = content.parse_key(MIXED_KEY)
        self.assertEqual(sections[0].n, 1)
        self.assertEqual(sections[0].skill, "skill-alpha")
        self.assertEqual(sections[0].skill_count, 1)
        self.assertEqual(sections[1].n, 2)
        self.assertEqual(sections[1].skill, "skill-beta")
        self.assertEqual(sections[1].skill_count, 1)
        self.assertEqual(sections[2].n, 3)
        self.assertIsNone(sections[2].skill)
        self.assertEqual(sections[2].skill_count, 1)

    def test_05_grade_prompt_lists_open_sections_ascending(self):
        prompt = grader._build_grade_prompt(ENTRY, MULTI_OPEN_KEY, None)
        lines = open_lines(prompt)
        self.assertEqual(len(lines), 1)
        self.assertEqual(lines[0], "Open sections: 2, 4")
        self.assertIn(MULTI_OPEN_KEY.strip(), prompt)

    def test_06_grade_prompt_single_open_section_format(self):
        prompt = grader._build_grade_prompt(ENTRY, SINGLE_OPEN_KEY, "")
        lines = open_lines(prompt)
        self.assertEqual(len(lines), 1)
        self.assertEqual(lines[0], "Open sections: 2")
        self.assertIn(SINGLE_OPEN_KEY.strip(), prompt)

    def test_07_grade_prompt_closed_key_has_no_open_line(self):
        prompt = grader._build_grade_prompt(ENTRY, CLOSED_KEY, None)
        self.assertEqual(open_lines(prompt), [])
        self.assertIn(CLOSED_KEY.strip(), prompt)

    def test_08_socratic_prompt_carries_message_and_open_sections(self):
        vault = make_vault(self.root, SINGLE_OPEN_KEY)
        calls = []

        def complete(prompt, schema):
            calls.append({"prompt": prompt, "schema": schema})
            return {"probe": "q?", "done": False}

        message = "I chose Postgres over DynamoDB because the team knows SQL."
        result = grader.socratic_turn(vault, "a1", message, [], {}, complete=complete)
        self.assertEqual(result, {"probe": "q?", "turn": 1, "done": False})
        self.assertEqual(len(calls), 1)
        prompt = calls[0]["prompt"]
        self.assertIn(message, prompt)
        self.assertIn("Respond to the learner's message first.", prompt)
        lines = open_lines(prompt)
        self.assertEqual(len(lines), 1)
        self.assertEqual(lines[0], "Open sections: 2")

    def test_09_socratic_prompt_closed_key_has_no_open_line(self):
        vault = make_vault(self.root, CLOSED_KEY)
        calls = []

        def complete(prompt, schema):
            calls.append({"prompt": prompt, "schema": schema})
            return {"probe": "q?", "done": False}

        message = "I said rereading helps because it feels familiar."
        result = grader.socratic_turn(vault, "a1", message, [], {}, complete=complete)
        self.assertEqual(result, {"probe": "q?", "turn": 1, "done": False})
        self.assertEqual(len(calls), 1)
        prompt = calls[0]["prompt"]
        self.assertIn(message, prompt)
        self.assertIn("Respond to the learner's message first.", prompt)
        self.assertEqual(open_lines(prompt), [])

    def test_10_socratic_turn_returns_probe_turn_done(self):
        vault = make_vault(self.root, MIXED_KEY)
        calls = []

        def complete(prompt, schema):
            calls.append((prompt, schema))
            return {"probe": "q?", "done": False}

        result = grader.socratic_turn(vault, "a1", "My message.", [], {}, complete=complete)
        self.assertIsInstance(result, dict)
        self.assertEqual(set(result), {"probe", "turn", "done"})
        self.assertEqual(result["probe"], "q?")
        self.assertEqual(result["turn"], 1)
        self.assertIs(result["done"], False)
        self.assertEqual(len(calls), 1)
        self.assertIsInstance(calls[0][0], str)
        self.assertIsInstance(calls[0][1], dict)

    def test_11_protocol_files_are_byte_identical(self):
        main_path = os.path.join(ENGINE, "docs", "PROTOCOL.md")
        copy_path = os.path.join(ENGINE, "plugin", "skills", "check-inbox", "PROTOCOL.md")
        with open(main_path, "rb") as fh:
            main_bytes = fh.read()
        with open(copy_path, "rb") as fh:
            copy_bytes = fh.read()
        self.assertEqual(copy_bytes, main_bytes,
                         "plugin/skills/check-inbox/PROTOCOL.md must be a byte-for-byte copy")

    def test_12_protocol_files_document_criteria_and_reference(self):
        for path in (os.path.join(ENGINE, "docs", "PROTOCOL.md"),
                     os.path.join(ENGINE, "plugin", "skills", "check-inbox", "PROTOCOL.md")):
            with open(path, encoding="utf-8") as fh:
                text = fh.read()
            self.assertIn("Criteria", text, path)
            self.assertIn("Reference", text, path)


if __name__ == "__main__":
    unittest.main()
