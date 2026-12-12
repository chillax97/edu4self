"""W6: an audit that could not run fails the gate, and a grade run gates the tasks it touched.

Both tests build a throwaway vault under a private EDU4SELF_CONFIG_HOME, so nothing touches the
learner's real configuration. They reuse the vault and fake-CLI helpers from test_authoring_gate.
"""
import os
import shutil
import sys
import tempfile
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)

from test_authoring_gate import (  # noqa: E402
    init_vault, read_json, run_cli, write_json, write_text)


class VaultCase(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="edu4self-w6-gate-")
        self.addCleanup(shutil.rmtree, self.tmp, ignore_errors=True)
        self.vault, self.env = init_vault(self.tmp)
        state = self.read_state()
        topic = state["topics"][0]
        self.topic_path = topic.get("path") or topic["id"]

    def read_state(self):
        return read_json(os.path.join(self.vault, "_system", "state.json"))

    def write_state(self, state):
        write_json(os.path.join(self.vault, "_system", "state.json"), state)

    def add_task(self, task_id, **fields):
        state = self.read_state()
        task = {"id": task_id, "kind": "lesson", "status": "todo",
                "label": task_id, "title": task_id}
        task.update(fields)
        state["topics"][0]["queue"].append(task)
        self.write_state(state)
        return task

    def lesson_href(self):
        return "/vault/%s/lessons/0001-retrieval-beats-rereading.html" % self.topic_path

    def add_unit_and_key(self, task_id):
        rel = "%s/units/%s.json" % (self.topic_path, task_id)
        unit = {"schema": 1, "id": task_id, "topic": self.read_state()["topics"][0]["id"],
                "title": "Gate gap unit", "skills": [], "minutes": 10,
                "steps": [{"kind": "produce", "closed_book": True,
                           "questions": [{"n": 1, "prompt": "What is the total?"}]}]}
        write_json(os.path.join(self.vault, *rel.split("/")), unit)
        key = os.path.join(self.vault, "_system", "keys",
                           *self.topic_path.split("/"), task_id + ".md")
        write_text(key, "# Answer key: %s\n\n## 1. Question 1\n\nRequired:\n"
                        "- 1a. A claim you can check in an answer.\n" % task_id)
        self.add_task(task_id, href=self.lesson_href(), unit=rel)


class GateAuditErrorTests(VaultCase):
    def test_gate_cli_fails_when_an_audit_cannot_run(self):
        self.add_unit_and_key("gate-w6-error")
        result = run_cli(["gate", "--vault", self.vault, "--task", "gate-w6-error"], self.env)
        self.assertNotEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertIn("the audit could not run", result.stdout)
        record = read_json(os.path.join(self.vault, "_system", "gate", "gate-w6-error.json"))
        self.assertEqual(record["status"], "error", record)


if __name__ == "__main__":
    unittest.main()
