"""W6: an audit that could not run fails the gate, and a grade run gates the tasks it touched.

Both tests build a throwaway vault under a private EDU4SELF_CONFIG_HOME, so nothing touches the
learner's real configuration. They reuse the vault and fake-CLI helpers from test_authoring_gate.
"""
import datetime
import os
import shutil
import sys
import tempfile
import time
import unittest
from unittest import mock

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)

from test_authoring_gate import (  # noqa: E402
    CHECK_PY, init_vault, read_json, run_cli, write_json, write_text)

APP = os.path.join(os.path.dirname(HERE), "app")
sys.path.insert(0, APP)

import llm  # noqa: E402


GRADE_FAKE = r'''#!/usr/bin/env python3
import json
import os
import sys

args = sys.argv[1:]
target = os.environ.get("FAKE_GATE_TOUCH")
if "-p" in args and target:
    os.utime(target, None)

def say(obj):
    print(json.dumps(obj), flush=True)

say({"type": "system", "subtype": "init", "session_id": "fake-grade-session"})
say({"type": "assistant", "message": {"content": [{"type": "text", "text": "Checked the inbox."}]}})
say({"type": "result", "subtype": "success", "is_error": False, "result": "done",
     "total_cost_usd": 0.0, "session_id": "fake-grade-session"})
'''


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

    def add_exercise(self, task_id):
        rel = "%s/exercises/%s" % (self.topic_path, task_id)
        folder = os.path.join(self.vault, *rel.split("/"))
        write_text(os.path.join(folder, "check.py"), CHECK_PY)
        write_text(os.path.join(folder, "solution.py"), "ANSWER = 0\n")
        write_text(os.path.join(folder, "HINTS.md"), "## 1 - remember the number\n")
        solution = os.path.join(self.vault, "_system", "solutions",
                                *self.topic_path.split("/"), task_id)
        write_text(os.path.join(solution, "solution.py"), "ANSWER = 42\n")
        self.add_task(task_id, href=self.lesson_href(), exercise=rel)
        return os.path.join(folder, "HINTS.md")


class GateAuditErrorTests(VaultCase):
    def test_gate_cli_fails_when_an_audit_cannot_run(self):
        self.add_unit_and_key("gate-w6-error")
        result = run_cli(["gate", "--vault", self.vault, "--task", "gate-w6-error"], self.env)
        self.assertNotEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertIn("the audit could not run", result.stdout)
        record = read_json(os.path.join(self.vault, "_system", "gate", "gate-w6-error.json"))
        self.assertEqual(record["status"], "error", record)

    def test_gate_cli_fails_for_an_unknown_task(self):
        result = run_cli(["gate", "--vault", self.vault, "--task", "no-such-task"], self.env)
        self.assertNotEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertIn("unknown task", result.stdout)


class GradeRunGateTests(VaultCase):
    def setUp(self):
        super().setUp()
        self.touched = self.add_exercise("gate-w6-touched")
        self.add_exercise("gate-w6-untouched")
        folder = os.path.join(self.tmp, "fake")
        os.makedirs(folder, exist_ok=True)
        path = os.path.join(folder, "fake-claude.py")
        write_text(path, GRADE_FAKE)
        os.chmod(path, 0o755)
        self.env["EDU4SELF_CLAUDE"] = path
        self.env["FAKE_GATE_TOUCH"] = self.touched
        patcher = mock.patch.dict(os.environ, self.env, clear=False)
        patcher.start()
        self.addCleanup(patcher.stop)
        now = lambda: datetime.datetime.now().astimezone().isoformat(timespec="seconds")
        llm.configure(self.vault, now, lambda: [])
        llm.RUN.update(proc=None, busy=False, kind=None, session=None, events=[], started=None)
        llm.LOGIN.update(cmd=None, at=0.0, logged_in=None)

    def wait_stable(self, timeout=25.0, quiet=1.5):
        end = time.time() + timeout
        signature, changed = None, time.time()
        while time.time() < end:
            status = llm.author_status()
            current = (status["busy"], status["next"])
            if current != signature:
                signature, changed = current, time.time()
            if not status["busy"] and time.time() - changed >= quiet:
                return status
            time.sleep(0.05)
        return llm.author_status()

    def test_grade_run_gates_only_the_tasks_it_touched(self):
        code, payload = llm.author_start({"kind": "grade"})
        self.assertEqual(code, 202, payload)
        status = self.wait_stable()
        events = status["events"]
        gate_events = [e for e in events if e.get("kind") == "gate"]
        self.assertEqual([e["text"] for e in gate_events],
                         ["Gate OK: gate-w6-touched"], events)


if __name__ == "__main__":
    unittest.main()
