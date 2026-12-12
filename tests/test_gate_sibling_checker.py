"""The gate runs an exercise's checker beside its sibling exercises.

The checker of exercise 0005r2 loads the checker of exercise 0005 by a relative path, the way an
author shares one helper between two exercises. The gate must copy the exercise with its siblings so
that import works, must still tell a good reference from a bad one, and must leave the vault alone.
"""
import os
import shutil
import sys
import tempfile
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)

from test_authoring_gate import (
    init_vault, read_json, snapshot, write_json, write_text)

APP = os.path.join(os.path.dirname(HERE), "app")
sys.path.insert(0, APP)

import gate


SIBLING_CHECK_PY = '''def expected():
    return 42
'''

MAIN_CHECK_PY = '''import importlib.util
import os
import sys

here = os.path.dirname(os.path.abspath(__file__))
path = os.path.join(here, "..", "0005", "check.py")
spec = importlib.util.spec_from_file_location("check05", path)
module = importlib.util.module_from_spec(spec)
spec.loader.exec_module(module)

try:
    with open("solution.py", encoding="utf-8") as fh:
        text = fh.read()
except OSError:
    text = ""
if "ANSWER = %d" % module.expected() in text:
    print("PASS")
    sys.exit(0)
print("FAIL: solution.py needs ANSWER = %d" % module.expected())
sys.exit(1)
'''


class SiblingCheckerTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="edu4self-sibling-gate-")
        self.addCleanup(shutil.rmtree, self.tmp, ignore_errors=True)
        self.vault, self.env = init_vault(self.tmp)
        state = self.read_state()
        topic = state["topics"][0]
        self.topic_path = topic.get("path") or topic["id"]
        self.exercises = os.path.join(self.vault, *self.topic_path.split("/"), "exercises")

    def state_file(self):
        return os.path.join(self.vault, "_system", "state.json")

    def read_state(self):
        return read_json(self.state_file())

    def add_task(self, task_id, exercise):
        state = self.read_state()
        state["topics"][0]["queue"].append({
            "id": task_id, "kind": "exercise", "status": "todo",
            "label": task_id, "title": task_id, "exercise": exercise})
        write_json(self.state_file(), state)

    def build(self, task_id, reference):
        sibling = os.path.join(self.exercises, "0005")
        write_text(os.path.join(sibling, "check.py"), SIBLING_CHECK_PY)
        folder = os.path.join(self.exercises, task_id)
        write_text(os.path.join(folder, "check.py"), MAIN_CHECK_PY)
        write_text(os.path.join(folder, "solution.py"), "ANSWER = 0\n")
        solution = os.path.join(self.vault, "_system", "solutions",
                                *self.topic_path.split("/"), task_id)
        write_text(os.path.join(solution, "solution.py"), reference)
        rel = "%s/exercises/%s" % (self.topic_path, task_id)
        self.add_task(task_id, rel)
        return {"id": task_id, "exercise": rel}

    def test_good_reference_passes_and_wrong_starter_fails(self):
        task = self.build("0005r2", "ANSWER = 42\n")
        result = gate.exercise_check(self.vault, task)
        self.assertEqual(result["starter"], "fails", result)
        self.assertEqual(result["reference"], "passes", result)
        self.assertEqual(result["problems"], [], result)

    def test_bad_reference_fails_the_checker(self):
        task = self.build("0005r2", "ANSWER = 7\n")
        result = gate.exercise_check(self.vault, task)
        self.assertEqual(result["starter"], "fails", result)
        self.assertEqual(result["reference"], "fails", result)
        self.assertEqual(len(result["problems"]), 1, result)
        self.assertTrue(result["problems"][0].startswith(
            "reference solution fails the checker"), result)

    def test_vault_is_unchanged(self):
        task = self.build("0005r2", "ANSWER = 42\n")
        before = snapshot(self.vault)
        gate.exercise_check(self.vault, task)
        after = snapshot(self.vault)
        self.assertEqual(sorted(before), sorted(after), "the gate added or removed vault files")
        self.assertEqual(before, after, "the gate changed the vault")


if __name__ == "__main__":
    unittest.main()
