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

import grader

NOW = datetime(2026, 6, 1, 12, 0, 0, tzinfo=timezone.utc)

KEY_TEXT = """# Answer key: sp-01

## 1. Question one

Skill: none

Required:
- 1a. First required point.

## 2. Question two

Skill: none

Required:
- 2a. Second required point.

## 3. Question three

Skill: none

Required:
- 3a. Third required point.
"""


def write_text(path, text):
    parent = os.path.dirname(path)
    if parent:
        os.makedirs(parent, exist_ok=True)
    with open(path, "w", encoding="utf-8") as fh:
        fh.write(text)


def write_json(path, value):
    write_text(path, json.dumps(value))


def answer_fields(tag):
    return {
        "1. Prompt 1": tag + " one.",
        "2. Prompt 2": tag + " two.",
        "3. Prompt 3": tag + " three.",
    }


def make_entry(entry_id, task="sp-01", kind="answers", tag=None, ref=None, fields=None):
    entry = {
        "id": entry_id,
        "ts": "2026-06-01T10:00:00+00:00",
        "topic": "spanish",
        "task": task,
        "kind": kind,
        "honor": True,
        "fields": fields if fields is not None else answer_fields(tag or entry_id),
        "note": "",
        "title": "",
    }
    if ref is not None:
        entry["ref"] = ref
    return entry


def make_graph():
    return {
        "schema": 1,
        "topic": "spanish",
        "version": 1,
        "regions": [{"code": "A", "name": "Core"}],
        "skills": [],
        "changes": [{"version": 1, "date": "2026-06-01", "why": "Initial."}],
    }


def make_state(tasks):
    return {
        "schema": 2,
        "topics": [{
            "id": "spanish",
            "title": "Spanish",
            "path": "spanish",
            "queue": [{
                "id": task,
                "kind": "lesson",
                "status": "todo",
                "label": task,
                "title": "Title " + task,
                "submit": {
                    "type": "answers",
                    "intro": "From memory.",
                    "fields": ["1. Prompt 1", "2. Prompt 2", "3. Prompt 3"],
                },
            } for task in tasks],
        }],
    }


def key_path(vault, task="sp-01"):
    return os.path.join(vault, "_system", "keys", "spanish", task + ".md")


def make_vault(root, tasks=("sp-01",), key_text=KEY_TEXT, entries=None):
    vault = os.path.join(root, "vault")
    write_json(os.path.join(vault, "_system", "state.json"), make_state(tasks))
    write_json(os.path.join(vault, "spanish", "graph.json"), make_graph())
    for task in tasks:
        write_text(key_path(vault, task), key_text)
    lines = entries if entries is not None else [make_entry("a1")]
    write_text(os.path.join(vault, "_system", "inbox.jsonl"),
               "".join(json.dumps(entry) + "\n" for entry in lines))
    return vault


def add_attempt(vault, entry):
    path = os.path.join(vault, "_system", "inbox.jsonl")
    with open(path, "a", encoding="utf-8") as fh:
        fh.write(json.dumps(entry) + "\n")


def question(n, points, errors=None, unsure=None):
    item = {"n": n, "points": dict(points), "errors": list(errors or [])}
    if unsure is not None:
        item["unsure"] = unsure
    return item


def met(n):
    return question(n, {"%da" % n: True})


def miss(n):
    return question(n, {"%da" % n: False})


def checklist(*questions, follow_up=None):
    return {
        "title": "Graded",
        "detail": "Checked against the key.", "teach": "Here is the idea again, with an example.",
        "questions": list(questions),
        "follow_up": follow_up,
    }


def plan(*responses):
    items = [json.loads(json.dumps(response)) for response in responses]
    calls = []

    def complete(prompt, schema):
        properties = (schema or {}).get("properties") or {}
        if "questions" not in properties and set(properties) != {"teach"}:
            return {}
        calls.append((prompt, schema))
        return json.loads(json.dumps(items.pop(0))) if items else {}

    complete.calls = calls
    return complete


def grade(vault, attempt_id, complete):
    return grader.grade_attempt(vault, attempt_id, {}, now=NOW, complete=complete)["grade"]


def follow_up_fields(answer="Because retrieval beats rereading."):
    return {"3. Prompt 3": answer}


class VaultCase(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="edu4self-met-")
        self.addCleanup(shutil.rmtree, self.tmp, ignore_errors=True)

    def vault(self, **kwargs):
        return make_vault(tempfile.mkdtemp(dir=self.tmp), **kwargs)


class MetQuestionTest(VaultCase):
    def test_all_points_true_with_no_errors_is_met(self):
        vault = self.vault()
        result = grade(vault, "a1", plan(checklist(met(1), met(2), met(3))))
        self.assertIs(result["passed"], True)

    def test_a_question_with_an_error_is_not_met(self):
        vault = self.vault()
        result = grade(vault, "a1", plan(checklist(
            question(1, {"1a": True}, errors=["Says the wrong thing."]),
            met(2),
            met(3),
        )))
        self.assertIs(result["passed"], False)

    def test_a_question_with_a_false_point_is_not_met(self):
        vault = self.vault()
        result = grade(vault, "a1", plan(checklist(miss(1), met(2), met(3))))
        self.assertIs(result["passed"], False)


class EarlierGradeTest(VaultCase):
    def test_later_attempt_passes_on_the_earlier_grade(self):
        vault = self.vault()
        complete = plan(
            checklist(met(1), met(2), miss(3)),
            checklist(miss(1), miss(2), met(3)),
        )
        first = grade(vault, "a1", complete)
        self.assertIs(first["passed"], False)

        add_attempt(vault, make_entry("b1", tag="second answer"))
        second = grade(vault, "b1", complete)

        self.assertEqual(len(complete.calls), 2)
        self.assertIs(second["passed"], True)

    def test_without_an_earlier_grade_a_partial_attempt_is_not_passed(self):
        vault = self.vault()
        result = grade(vault, "a1", plan(checklist(met(1), met(2), miss(3))))
        self.assertIs(result["passed"], False)

    def test_earlier_follow_up_grade_counts_for_a_later_answers_attempt(self):
        vault = self.vault()
        complete = plan(
            checklist(met(1), met(2), question(3, {"3a": False}, unsure=True),
                      follow_up={"n": 3, "point": "3a", "q": "What did you mean?"}),
            checklist(met(3)),
            checklist(miss(1), miss(2), miss(3)),
        )
        first = grade(vault, "a1", complete)
        self.assertIs(first["passed"], False)

        add_attempt(vault, make_entry("f1", kind="follow-up", ref="a1",
                                      fields=follow_up_fields()))
        follow = grade(vault, "f1", complete)
        self.assertIs(follow["passed"], True)

        add_attempt(vault, make_entry("b1", tag="third answer"))
        third = grade(vault, "b1", complete)

        self.assertEqual(len(complete.calls), 3)
        self.assertIs(third["passed"], True)


class KeyChangeTest(VaultCase):
    def test_unchanged_key_keeps_earlier_met_questions(self):
        vault = self.vault()
        complete = plan(
            checklist(met(1), met(2), miss(3)),
            checklist(miss(1), miss(2), met(3)),
        )
        first = grade(vault, "a1", complete)
        self.assertIs(first["passed"], False)

        write_text(key_path(vault), KEY_TEXT)
        add_attempt(vault, make_entry("b1", tag="second answer"))
        second = grade(vault, "b1", complete)

        self.assertIs(second["passed"], True)

    def test_changed_key_drops_earlier_met_questions(self):
        vault = self.vault()
        complete = plan(
            checklist(met(1), met(2), miss(3)),
            checklist(miss(1), miss(2), met(3)),
        )
        first = grade(vault, "a1", complete)
        self.assertIs(first["passed"], False)

        write_text(key_path(vault),
                   KEY_TEXT.replace("First required point", "First changed point"))
        add_attempt(vault, make_entry("b1", tag="second answer"))
        second = grade(vault, "b1", complete)

        self.assertIs(second["passed"], False)


class FollowUpTest(VaultCase):
    def test_follow_up_that_meets_its_question_passes_the_attempt(self):
        vault = self.vault()
        complete = plan(
            checklist(met(1), met(2), question(3, {"3a": False}, unsure=True),
                      follow_up={"n": 3, "point": "3a", "q": "What did you mean?"}),
            checklist(met(3)),
        )
        first = grade(vault, "a1", complete)
        self.assertIs(first["passed"], False)

        add_attempt(vault, make_entry("f1", kind="follow-up", ref="a1",
                                      fields=follow_up_fields()))
        follow = grade(vault, "f1", complete)

        self.assertIs(follow["passed"], True)

    def test_follow_up_does_not_pass_while_another_question_is_unmet(self):
        vault = self.vault()
        complete = plan(
            checklist(met(1), miss(2), question(3, {"3a": False}, unsure=True),
                      follow_up={"n": 3, "point": "3a", "q": "What did you mean?"}),
            checklist(met(3)),
        )
        first = grade(vault, "a1", complete)
        self.assertIs(first["passed"], False)

        add_attempt(vault, make_entry("f1", kind="follow-up", ref="a1",
                                      fields=follow_up_fields()))
        follow = grade(vault, "f1", complete)

        self.assertIs(follow["passed"], False)


class DifferentTaskTest(VaultCase):
    def test_answers_attempt_for_a_different_task_never_counts(self):
        vault = self.vault(tasks=("sp-01", "sp-02"))
        complete = plan(
            checklist(met(1), met(2), miss(3)),
            checklist(miss(1), miss(2), met(3)),
        )
        first = grade(vault, "a1", complete)
        self.assertIs(first["passed"], False)

        add_attempt(vault, make_entry("b1", task="sp-02", tag="other task"))
        second = grade(vault, "b1", complete)

        self.assertIs(second["passed"], False)


class ProtocolTest(unittest.TestCase):
    def test_protocol_says_a_met_question_stays_met(self):
        path = os.path.join(ENGINE, "docs", "PROTOCOL.md")
        with open(path, encoding="utf-8") as fh:
            text = fh.read()
        self.assertIn("stays met", text)


if __name__ == "__main__":
    unittest.main()
