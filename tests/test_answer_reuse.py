import json
import os
import shutil
import sys
import tempfile
import unittest
from datetime import datetime, timezone

HERE = os.path.dirname(os.path.abspath(__file__))
ENGINE = os.path.dirname(HERE)
APP = os.path.join(ENGINE, "app")
sys.path.insert(0, APP)
sys.path.insert(0, HERE)

import grader
from test_grading_api import write_json, write_text

NOW = datetime(2026, 6, 1, 12, 0, 0, tzinfo=timezone.utc)

KEY_TEXT = """# Answer key: sp-01

## 1. Question one

Skill: none

Required:
- 1a. First required point.
- 1b. Second required point.

## 2. Question two

Skill: none

Required:
- 2a. Third required point.
"""


def make_entry(entry_id, first="Alpha answer text.", second="Beta answer text."):
    return {
        "id": entry_id,
        "ts": "2026-06-01T10:00:00+00:00",
        "topic": "spanish",
        "task": "sp-01",
        "kind": "answers",
        "honor": True,
        "fields": {"1. Prompt 1": first, "2. Prompt 2": second},
        "note": "",
        "title": "",
    }


def make_graph():
    return {
        "schema": 1,
        "topic": "spanish",
        "version": 1,
        "regions": [{"code": "A", "name": "Core"}],
        "skills": [],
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
                "submit": {"type": "answers", "intro": "From memory.",
                           "fields": ["1. Prompt 1", "2. Prompt 2"]},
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


def read_grades(vault):
    path = os.path.join(vault, "_system", "grades.jsonl")
    with open(path, encoding="utf-8") as fh:
        return [json.loads(line) for line in fh if line.strip()]


def write_grades(vault, lines):
    write_text(os.path.join(vault, "_system", "grades.jsonl"),
               "".join(json.dumps(line) + "\n" for line in lines))


def met_checklist():
    return {
        "title": "Graded",
        "detail": "Checked against the key.",
        "teach": "Here is the idea again, with an example.",
        "questions": [
            {"n": 1, "points": {"1a": True, "1b": True}, "errors": []},
            {"n": 2, "points": {"2a": True}, "errors": []},
        ],
        "follow_up": None,
    }


def second_checklist():
    return {
        "title": "One still open",
        "detail": "Question 2 needs another look.",
        "teach": None,
        "questions": [
            {"n": 2, "points": {"2a": False}, "errors": [],
             "missing": {"2a": "You left out the third point."}},
        ],
        "follow_up": None,
    }


def plan(*responses):
    remaining = [json.loads(json.dumps(response)) for response in responses]
    calls = []

    def complete(prompt, schema):
        properties = (schema or {}).get("properties") or {}
        if "questions" not in properties and set(properties) != {"teach"}:
            return {}
        calls.append({"prompt": prompt, "schema": schema})
        return remaining.pop(0) if remaining else {}

    complete.calls = calls
    return complete


def grade(vault, attempt_id, complete):
    return grader.grade_attempt(vault, attempt_id, {}, now=NOW, complete=complete)["grade"]


class ReuseCase(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="edu4self-answer-reuse-")
        self.addCleanup(shutil.rmtree, self.tmp, ignore_errors=True)

    def vault(self, **kwargs):
        return make_vault(tempfile.mkdtemp(dir=self.tmp), **kwargs)


class IdenticalResubmissionTest(ReuseCase):
    def test_identical_resubmission_makes_no_model_call(self):
        vault = self.vault()
        complete = plan(met_checklist())
        first = grade(vault, "a1", complete)
        self.assertEqual(len(complete.calls), 1)
        for question in first["questions"]:
            self.assertRegex(question["answer_hash"], r"^[0-9a-f]{64}$")

        add_attempt(vault, make_entry("b1"))
        second = grade(vault, "b1", complete)

        self.assertEqual(len(complete.calls), 1)
        self.assertEqual(second["reused"], first["id"])
        self.assertEqual(second["reused_questions"],
                         {"sp-01#1": first["id"], "sp-01#2": first["id"]})
        self.assertEqual(second["questions"], first["questions"])
        self.assertEqual(second["passed"], first["passed"])

    def test_old_grade_without_hashes_reuses_by_inbox_text(self):
        vault = self.vault()
        complete = plan(met_checklist())
        first = grade(vault, "a1", complete)

        lines = read_grades(vault)
        for line in lines:
            for question in line.get("questions") or []:
                question.pop("answer_hash", None)
        write_grades(vault, lines)

        add_attempt(vault, make_entry("b1"))
        second = grade(vault, "b1", complete)

        self.assertEqual(len(complete.calls), 1)
        self.assertEqual(second["reused_questions"],
                         {"sp-01#1": first["id"], "sp-01#2": first["id"]})


class ChangedAnswerTest(ReuseCase):
    def test_one_changed_answer_sends_exactly_that_question(self):
        vault = self.vault()
        complete = plan(met_checklist(), second_checklist())
        first = grade(vault, "a1", complete)

        add_attempt(vault, make_entry("b1", second="Beta answer text, revised."))
        second = grade(vault, "b1", complete)

        self.assertEqual(len(complete.calls), 2)
        prompt = complete.calls[1]["prompt"]
        self.assertIn("Beta answer text, revised.", prompt)
        self.assertNotIn("Alpha answer text.", prompt)
        self.assertIn("Grade no other question.", prompt)

        schema = complete.calls[1]["schema"]
        item = schema["properties"]["questions"]["items"]
        self.assertEqual(item["properties"]["n"]["enum"], [2])

        self.assertIsNone(second.get("reused"))
        self.assertEqual(second["reused_questions"], {"sp-01#1": first["id"]})

        stored = read_grades(vault)[-1]
        self.assertEqual(stored["questions"][0], first["questions"][0])
        self.assertEqual(stored["questions"][1]["q"], "sp-01#2")
        self.assertEqual(stored["questions"][1]["outcome"], "missed")
        self.assertEqual(stored["questions"][1]["missing"], {"2a": "You left out the third point."})


class KeyChangeTest(ReuseCase):
    def test_a_key_change_grades_everything_again(self):
        vault = self.vault()
        complete = plan(met_checklist(), met_checklist())
        grade(vault, "a1", complete)

        write_text(
            os.path.join(vault, "_system", "keys", "spanish", "sp-01.md"),
            KEY_TEXT.replace("First required point", "First changed point"),
        )
        add_attempt(vault, make_entry("b1"))
        second = grade(vault, "b1", complete)

        self.assertEqual(len(complete.calls), 2)
        prompt = complete.calls[1]["prompt"]
        self.assertIn("Alpha answer text.", prompt)
        self.assertIn("Beta answer text.", prompt)
        self.assertIsNone(second.get("reused"))
        self.assertNotIn("reused_questions", second)


if __name__ == "__main__":
    unittest.main()
