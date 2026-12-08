import json
import os
import sys
import tempfile
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
ENGINE = os.path.dirname(HERE)
APP = os.path.join(ENGINE, "app")
sys.path.insert(0, APP)

import gate


def write_text(path, text):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w", encoding="utf-8") as fh:
        fh.write(text)


class GateTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.vault = self.tmp.name
        self.task = {"id": "task-1", "kind": "lesson", "status": "todo",
                     "exercise": "topic/exercises/task-1", "unit": "topic/units/task-1.json"}
        self.write_state()
        self.folder = os.path.join(self.vault, "topic", "exercises", "task-1")

    def tearDown(self):
        self.tmp.cleanup()

    def write_state(self):
        state = {"schema": 2, "topics": [{"id": "topic", "path": "topic", "queue": [self.task]}]}
        write_text(os.path.join(self.vault, "_system", "state.json"),
                   json.dumps(state, indent=1))

    def write_units(self, prompt="Why is it so?"):
        unit = {"schema": 1, "id": "task-1", "topic": "topic", "title": "Task one",
                "steps": [{"kind": "produce", "closed_book": True,
                           "questions": [{"n": 1, "prompt": prompt}]}]}
        write_text(os.path.join(self.vault, "topic", "units", "task-1.json"),
                   json.dumps(unit, indent=1))

    def write_key(self, text):
        write_text(os.path.join(self.vault, "_system", "keys", "topic", "task-1.md"), text)

    def key(self):
        return ("# Answer key: task-1\n\n## 1. Why\n\n"
                "Required:\n- 1a. First claim.\n- 1b. Second claim.\n\n"
                "Not required:\n- A name.\n")

    def reply(self, first_asked, second_asked=True):
        return {"sections": [{"n": 1, "points": [
            {"id": "1a", "asked": first_asked, "why": "the question never asks this"},
            {"id": "1b", "asked": second_asked, "why": "the question asks this"},
        ]}]}

    def test_key_audit_flags_with_a_majority(self):
        self.write_key(self.key())
        self.write_units()
        replies = [self.reply(False), self.reply(True), self.reply(False)]
        calls = []

        def complete(prompt, schema):
            calls.append(prompt)
            return replies[len(calls) - 1]

        result = gate.key_audit(self.vault, self.task, {}, complete=complete)
        self.assertEqual(result["status"], "fail")
        self.assertEqual([(f["n"], f["id"]) for f in result["flagged"]], [(1, "1a")])
        self.assertTrue(any(p.startswith("section 1 point 1a is not asked by the question") for p in result["problems"]))
        self.assertEqual(len(calls), 3)

    def test_one_false_reply_does_not_flag(self):
        self.write_key(self.key())
        self.write_units()
        replies = [self.reply(False), self.reply(True), self.reply(True)]
        calls = []

        def complete(prompt, schema):
            calls.append(prompt)
            return replies[len(calls) - 1]

        result = gate.key_audit(self.vault, self.task, {}, complete=complete)
        self.assertEqual(result["status"], "ok")
        self.assertEqual(result["flagged"], [])
        self.assertEqual(result["problems"], [])

    def test_wrong_ids_after_retry_are_an_error(self):
        self.write_key(self.key())
        self.write_units()

        def complete(prompt, schema):
            return {"sections": [{"n": 1, "points": [
                {"id": "9z", "asked": False, "why": "wrong id"},
            ]}]}

        result = gate.key_audit(self.vault, self.task, {}, complete=complete)
        self.assertEqual(result["status"], "error")
        self.assertTrue(any(note.startswith("key audit failed") for note in result["notes"]))

    def test_section_without_question_text_is_a_note(self):
        self.write_key(self.key())
        result = gate.key_audit(self.vault, self.task, {}, complete=lambda prompt, schema: self.reply(False))
        self.assertEqual(result["status"], "skipped")
        self.assertTrue(any(note == "key audit skipped for section 1: no question text" for note in result["notes"]))


if __name__ == "__main__":
    unittest.main()
