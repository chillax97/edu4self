import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
ENGINE = os.path.dirname(HERE)
APP = os.path.join(ENGINE, "app")
sys.path.insert(0, APP)
sys.path.insert(0, HERE)

import content
from test_units import HttpCase, TEMPLATE, VALIDATE, find_step, valid_unit


def write_json(path, data):
    with open(path, "w", encoding="utf-8") as fh:
        json.dump(data, fh, indent=1)


def read_json(path):
    with open(path, encoding="utf-8") as fh:
        return json.load(fh)


class StateHintsTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="edu4self-hints-state-")
        self.addCleanup(shutil.rmtree, self.tmp, ignore_errors=True)
        self.root = os.path.join(self.tmp, "template")
        shutil.copytree(TEMPLATE, self.root)
        self.state_path = os.path.join(self.root, "_system", "state.json")
        self.state = read_json(self.state_path)
        self.task = next(task for task in self.state["topics"][0]["queue"]
                         if task.get("id") == "hlw-lesson-01")

    def set_hints(self, hints):
        self.task["submit"]["hints"] = hints
        write_json(self.state_path, self.state)

    def validate(self):
        result = subprocess.run(
            [sys.executable, VALIDATE, self.root],
            stdin=subprocess.DEVNULL,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            encoding="utf-8",
            timeout=120,
        )
        return result.returncode, result.stdout + result.stderr

    def test_a_wrong_length_is_rejected(self):
        self.set_hints(["only", "two"])
        code, output = self.validate()
        self.assertNotEqual(code, 0, output)
        self.assertIn("hlw-lesson-01", output)
        self.assertIn("hint", output.lower())

    def test_an_over_600_character_item_is_rejected(self):
        self.set_hints([None, None, "x" * 601])
        code, output = self.validate()
        self.assertNotEqual(code, 0, output)
        self.assertIn("hlw-lesson-01", output)
        self.assertIn("hint", output.lower())

    def test_null_items_are_accepted(self):
        self.set_hints([None, "A short hint", None])
        code, output = self.validate()
        self.assertEqual(code, 0, output)

    def test_a_whitespace_only_item_is_rejected(self):
        self.set_hints([None, "   ", None])
        code, output = self.validate()
        self.assertNotEqual(code, 0, output)
        self.assertIn("hlw-lesson-01", output)
        self.assertIn("hint", output.lower())


class UnitHintTest(unittest.TestCase):
    def produce_question(self, unit):
        return find_step(unit, "produce")["questions"][0]

    def test_a_non_string_hint_is_rejected(self):
        for value in (5, ["a"], {"a": 1}):
            with self.subTest(value=value):
                unit = valid_unit()
                self.produce_question(unit)["hint"] = value
                with self.assertRaises(content.ContentError):
                    content.parse_unit(unit)

    def test_an_over_600_character_hint_is_rejected(self):
        unit = valid_unit()
        self.produce_question(unit)["hint"] = "x" * 601
        with self.assertRaises(content.ContentError):
            content.parse_unit(unit)

    def test_a_valid_hint_and_an_absent_hint_are_accepted(self):
        unit = valid_unit()
        self.produce_question(unit)["hint"] = "x" * 600
        content.parse_unit(unit)
        unit_absent = valid_unit()
        content.parse_unit(unit_absent)

    def test_a_whitespace_only_hint_is_rejected(self):
        unit = valid_unit()
        self.produce_question(unit)["hint"] = "   "
        with self.assertRaises(content.ContentError):
            content.parse_unit(unit)


class HintsOpenedTest(HttpCase):
    @classmethod
    def setUpClass(cls):
        cls.boot("edu4self-hints-opened-")

    def post_answers(self, **extra):
        body = {
            "topic": "how-learning-works",
            "task": "hlw-lesson-01",
            "kind": "answers",
            "fields": {"1. Retrieval strength vs storage strength": "An answer"},
            "confidence": "solid",
        }
        body.update(extra)
        code, data, _ = self.request("POST", "/api/inbox", body)
        return code, self.json_body(data)

    def inbox_entry(self, entry_id):
        path = os.path.join(self.vault, "_system", "inbox.jsonl")
        with open(path, encoding="utf-8") as fh:
            for line in fh:
                line = line.strip()
                if not line:
                    continue
                entry = json.loads(line)
                if entry.get("id") == entry_id:
                    return entry
        raise AssertionError("no inbox entry %s" % entry_id)

    def test_opened_hints_are_stored_sorted_and_unique(self):
        code, payload = self.post_answers(hints_opened=[2, 1, 2], fields={"1. First question": "An answer", "2. Second question": "Another"})
        self.assertEqual(code, 201, payload)
        entry = self.inbox_entry(payload["id"])
        self.assertEqual(entry["hints_opened"], [1, 2])

    def test_a_malformed_hints_opened_answers_400(self):
        for bad in ([0], ["x"], [4]):
            with self.subTest(value=bad):
                code, payload = self.post_answers(hints_opened=bad)
                self.assertEqual(code, 400, payload)
                self.assertEqual(payload.get("error"), "bad hints_opened")

    def test_falsy_non_list_hints_opened_answers_400(self):
        for bad in (0, False, "", {}, True):
            with self.subTest(value=bad):
                code, payload = self.post_answers(hints_opened=bad)
                self.assertEqual(code, 400, payload)
                self.assertEqual(payload.get("error"), "bad hints_opened")

    def test_absent_or_empty_hints_opened_stores_no_key(self):
        for label, extra in (("absent", {}), ("empty", {"hints_opened": []})):
            with self.subTest(case=label):
                code, payload = self.post_answers(**extra)
                self.assertEqual(code, 201, payload)
                entry = self.inbox_entry(payload["id"])
                self.assertNotIn("hints_opened", entry)


if __name__ == "__main__":
    unittest.main()
