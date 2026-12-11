import json
import os
import re
import shutil
import sys
import tempfile
import unittest
from datetime import datetime, timezone

HERE = os.path.dirname(os.path.abspath(__file__))
ENGINE = os.path.dirname(HERE)
APP = os.path.join(ENGINE, "app")
sys.path.insert(0, APP)

import grader

NOW = datetime(2026, 6, 1, 12, 0, 0, tzinfo=timezone.utc)
HEX64 = re.compile(r"^[0-9a-f]{64}$")

KEY_TEXT = """# Answer key: sp-01

## 1. Question one

Skill: skill-alpha

Required:
- 1a. First required point.
- 1b. Second required point.

## 2. Question two

Skill: none

Required:
- 2a. Third required point.
"""

FIELDS = ["1. Prompt 1", "2. Prompt 2"]


def write_text(path, text):
    parent = os.path.dirname(path)
    if parent:
        os.makedirs(parent, exist_ok=True)
    with open(path, "w", encoding="utf-8") as fh:
        fh.write(text)


def write_json(path, data):
    write_text(path, json.dumps(data, indent=1))


def make_entry(entry_id, first="First answer text.", second="Second answer text."):
    return {
        "id": entry_id,
        "ts": "2026-06-01T10:00:00+00:00",
        "topic": "spanish",
        "task": "sp-01",
        "kind": "answers",
        "honor": True,
        "fields": {FIELDS[0]: first, FIELDS[1]: second},
        "note": "",
        "title": "",
    }


def make_graph():
    return {
        "schema": 1,
        "topic": "spanish",
        "version": 1,
        "regions": [{"code": "A", "name": "Core"}],
        "skills": [
            {"id": "skill-alpha", "name": "Alpha", "region": "A", "can": "Show alpha.", "requires": []},
        ],
        "changes": [{"version": 1, "date": "2026-06-01", "why": "Initial."}],
    }


def make_vault(root, entries=None):
    vault = os.path.join(root, "vault")
    state = {
        "schema": 2,
        "topics": [{
            "id": "spanish",
            "title": "Spanish",
            "path": "spanish",
            "queue": [{
                "id": "sp-01",
                "kind": "lesson",
                "status": "todo",
                "label": "sp-01",
                "title": "Title sp-01",
                "submit": {"type": "answers", "intro": "From memory.", "fields": list(FIELDS)},
            }],
        }],
    }
    write_json(os.path.join(vault, "_system", "state.json"), state)
    write_json(os.path.join(vault, "spanish", "graph.json"), make_graph())
    write_text(os.path.join(vault, "_system", "keys", "spanish", "sp-01.md"), KEY_TEXT)
    lines = entries if entries is not None else [make_entry("a1")]
    write_text(os.path.join(vault, "_system", "inbox.jsonl"),
               "".join(json.dumps(entry) + "\n" for entry in lines))
    return vault


def add_attempt(vault, entry):
    path = os.path.join(vault, "_system", "inbox.jsonl")
    with open(path, "a", encoding="utf-8") as fh:
        fh.write(json.dumps(entry) + "\n")


def grade_lines(vault):
    path = os.path.join(vault, "_system", "grades.jsonl")
    with open(path, encoding="utf-8") as fh:
        return [json.loads(line) for line in fh if line.strip()]


def met_checklist(questions=None):
    full = [
        {"n": 1, "points": {"1a": True, "1b": True}, "errors": []},
        {"n": 2, "points": {"2a": True}, "errors": []},
    ]
    return {
        "title": "Graded",
        "detail": "Checked against the key.",
        "teach": "Here is the idea again, with an example.",
        "questions": full if questions is None else questions,
        "follow_up": None,
    }


def recorder(data):
    calls = []

    def complete(prompt, schema):
        properties = (schema or {}).get("properties") or {}
        if "questions" not in properties and set(properties) != {"teach"}:
            return {}
        calls.append({"prompt": prompt, "schema": schema})
        return json.loads(json.dumps(data))

    complete.calls = calls
    return complete


def grade(vault, attempt_id, complete):
    return grader.grade_attempt(vault, attempt_id, {}, now=NOW, complete=complete)


def results(questions):
    return [
        {field: question.get(field)
         for field in ("q", "points", "errors", "outcome", "missing")}
        for question in questions
    ]


def by_number(questions, number):
    for question in questions:
        if str(question.get("q")).rpartition("#")[2] == str(number):
            return question
    return None


def reused_from(stored, question):
    return question.get("reused") or (stored.get("reused_questions") or {}).get(question.get("q"))


def scrub_hashes(value):
    if isinstance(value, dict):
        out = {}
        for key, item in value.items():
            if "hash" in key.lower():
                continue
            if isinstance(item, str) and HEX64.match(item):
                continue
            out[key] = scrub_hashes(item)
        return out
    if isinstance(value, list):
        return [scrub_hashes(item) for item in value]
    return value


class SpecCase(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="edu4self-ar-")
        self.addCleanup(shutil.rmtree, self.tmp, ignore_errors=True)

    def vault(self, entries=None):
        return make_vault(tempfile.mkdtemp(dir=self.tmp), entries=entries)


class IdenticalTest(SpecCase):
    def test_identical_resubmission_makes_no_model_calls(self):
        vault = self.vault()
        complete = recorder(met_checklist())
        first = grade(vault, "a1", complete)["grade"]
        self.assertEqual(len(complete.calls), 1)

        add_attempt(vault, make_entry("b1"))
        second = grade(vault, "b1", complete)["grade"]

        self.assertEqual(len(complete.calls), 1)
        self.assertEqual(results(second["questions"]), results(first["questions"]))

    def test_whitespace_at_the_ends_counts_as_identical(self):
        vault = self.vault()
        complete = recorder(met_checklist())
        grade(vault, "a1", complete)
        self.assertEqual(len(complete.calls), 1)

        add_attempt(vault, make_entry(
            "b1",
            first="  First answer text. \n\t",
            second="\n Second answer text.  ",
        ))
        grade(vault, "b1", complete)

        self.assertEqual(len(complete.calls), 1)

    def test_an_inner_whitespace_change_is_not_identical(self):
        vault = self.vault()
        complete = recorder(met_checklist())
        grade(vault, "a1", complete)
        self.assertEqual(len(complete.calls), 1)

        add_attempt(vault, make_entry(
            "b1",
            first="First  answer text.",
            second="Second answer text",
        ))
        grade(vault, "b1", complete)

        self.assertGreater(len(complete.calls), 1)


class PartialReuseTest(SpecCase):
    def test_one_changed_answer_sends_only_that_question(self):
        vault = self.vault()
        first_complete = recorder(met_checklist())
        first = grade(vault, "a1", first_complete)["grade"]
        self.assertEqual(len(first_complete.calls), 1)

        add_attempt(vault, make_entry(
            "b1",
            first="Only the first answer changed, and it now says something new.",
            second="Second answer text.",
        ))
        complete = recorder(met_checklist(questions=[
            {"n": 1, "points": {"1a": True, "1b": True}, "errors": []},
        ]))
        second = grade(vault, "b1", complete)["grade"]

        self.assertEqual(len(complete.calls), 1)
        prompt = complete.calls[0]["prompt"]
        self.assertIn("Only the first answer changed, and it now says something new.", prompt)
        self.assertNotIn("Second answer text.", prompt)
        self.assertNotIn("First answer text.", prompt)
        self.assertEqual(results(second["questions"]), results(first["questions"]))

    def test_unchanged_questions_are_marked_reused_with_the_earlier_grade_id(self):
        vault = self.vault()
        first = grade(vault, "a1", recorder(met_checklist()))["grade"]

        add_attempt(vault, make_entry(
            "b1",
            first="Only the first answer changed, and it now says something new.",
            second="Second answer text.",
        ))
        grade(vault, "b1", recorder(met_checklist(questions=[
            {"n": 1, "points": {"1a": True, "1b": True}, "errors": []},
        ])))

        stored = grade_lines(vault)[-1]
        self.assertEqual(stored["attempt"], "b1")
        unchanged = by_number(stored["questions"], 2)
        changed = by_number(stored["questions"], 1)
        self.assertIsNotNone(unchanged)
        self.assertIsNotNone(changed)
        self.assertEqual(reused_from(stored, unchanged), first["id"])
        self.assertFalse(reused_from(stored, changed))


class KeyChangeTest(SpecCase):
    def test_changed_key_grades_every_question_again(self):
        vault = self.vault()
        complete = recorder(met_checklist())
        grade(vault, "a1", complete)
        self.assertEqual(len(complete.calls), 1)

        write_text(
            os.path.join(vault, "_system", "keys", "spanish", "sp-01.md"),
            KEY_TEXT.replace("First required point", "First changed point"),
        )
        add_attempt(vault, make_entry("b1"))
        grade(vault, "b1", complete)

        self.assertEqual(len(complete.calls), 2)
        prompt = complete.calls[1]["prompt"]
        self.assertIn("First answer text.", prompt)
        self.assertIn("Second answer text.", prompt)
        stored = grade_lines(vault)[-1]
        for question in stored["questions"]:
            self.assertFalse(reused_from(stored, question))


class LegacyGradeTest(SpecCase):
    def test_a_grade_recorded_without_answer_hashes_is_still_reused(self):
        vault = self.vault()
        complete = recorder(met_checklist())
        first = grade(vault, "a1", complete)["grade"]
        self.assertEqual(len(complete.calls), 1)

        lines = [scrub_hashes(line) for line in grade_lines(vault)]
        write_text(
            os.path.join(vault, "_system", "grades.jsonl"),
            "".join(json.dumps(line) + "\n" for line in lines),
        )

        add_attempt(vault, make_entry("b1"))
        second = grade(vault, "b1", complete)["grade"]

        self.assertEqual(len(complete.calls), 1)
        self.assertEqual(results(second["questions"]), results(first["questions"]))
        stored = grade_lines(vault)[-1]
        for question in stored["questions"]:
            self.assertEqual(reused_from(stored, question), first["id"])


if __name__ == "__main__":
    unittest.main()
