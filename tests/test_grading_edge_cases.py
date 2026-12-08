#!/usr/bin/env python3
"""Grading edge cases: the calculator flag on payloads, and grading a task with no answer key.

Standard library only: python3 -m unittest discover -s tests, or python3 tests/test_grading_edge_cases.py.
The server runs on a fresh vault made by `edu4self init`, with a fake claude CLI that records every
call, so "no model call" is observable rather than assumed.
"""
import http.client
import json
import os
import shutil
import socket
import subprocess
import sys
import tempfile
import threading
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
ENGINE = os.path.dirname(HERE)
APP = os.path.join(ENGINE, "app")
CLI = os.path.join(ENGINE, "edu4self")
sys.path.insert(0, APP)

import server  # noqa: E402

FAKE_CLAUDE = r'''#!/usr/bin/env python3
"""A stand-in for the claude CLI. Records every call, answers the login check, and answers a
grading run (a call carrying -p) with a JSON envelope the grader can read."""
import json
import os
import sys

args = sys.argv[1:]
log = os.environ.get("W4_FAKE_CLAUDE_LOG")
if log:
    with open(log, "a", encoding="utf-8") as fh:
        fh.write(json.dumps(args) + "\n")

if args == ["--help"]:
    print("Usage: claude [options] [command]\n\nCommands:\n  auth   Manage authentication\n"
          "  doctor Check the health of your Claude Code installation")
    sys.exit(0)
if args[:2] == ["auth", "status"]:
    print(json.dumps({"loggedIn": True, "authMethod": "claude.ai", "apiProvider": "firstParty"}))
    sys.exit(0)

structured = {"title": "Graded", "detail": "Checked by the fake tutor.", "questions": [], "follow_up": None}
print(json.dumps({"type": "result", "subtype": "success", "is_error": False,
                  "session_id": "fake-w4-session", "modelUsage": {"fake-model": {"input_tokens": 1}},
                  "structured_output": structured}))
'''

NO_KEY_MESSAGE = ("This task has no answer key yet, so it can't be graded here. "
                  "Ask your tutor in the terminal to grade it.")
NOKEY_TASK = "w4-nokey"
RECALL_CALC = "w4-r-calc"
RECALL_PLAIN = "w4-r-plain"
RECALL_NOKEY = "w4-r-nokey"


def free_port():
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        return sock.getsockname()[1]


def read_json(path):
    with open(path, encoding="utf-8") as fh:
        return json.load(fh)


def write_json(path, data):
    with open(path, "w", encoding="utf-8") as fh:
        json.dump(data, fh, indent=1)


def topic_of(state):
    return next(t for t in state["topics"] if t.get("id") == "how-learning-works")


def task_of(state, task_id):
    return next(task for task in topic_of(state)["queue"] if task.get("id") == task_id)


class W4Test(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.mkdtemp(prefix="edu4self-w4-")
        cls.addClassCleanup(shutil.rmtree, cls.tmp, ignore_errors=True)
        cls._old_env = {}
        cls.port = free_port()
        fake_dir = os.path.join(cls.tmp, "fake-claude")
        os.makedirs(fake_dir)
        cls.fake = os.path.join(fake_dir, "claude.py")
        with open(cls.fake, "w", encoding="utf-8") as fh:
            fh.write(FAKE_CLAUDE)
        os.chmod(cls.fake, 0o755)
        cls.log = os.path.join(fake_dir, "calls.jsonl")
        cls.vault = os.path.join(cls.tmp, "vault")
        cls.env = dict(
            os.environ,
            EDU4SELF_CONFIG_HOME=os.path.join(cls.tmp, "cfg"),
            HOME=cls.tmp,
            CLAUDE_CONFIG_DIR=os.path.join(cls.tmp, "claude"),
            EDU4SELF_NO_UPDATE_CHECK="1",
            EDU4SELF_CLAUDE=cls.fake,
            EDU4SELF_CODEX=os.path.join(cls.tmp, "missing-codex"),
            EDU4SELF_GEMINI=os.path.join(cls.tmp, "missing-gemini"),
            EDU4SELF_LLM_CONFIG=os.path.join(cls.tmp, "missing-llm.json"),
            W4_FAKE_CLAUDE_LOG=cls.log,
        )
        cls.env.pop("EDU4SELF_VAULT", None)
        cls.env.pop("EDU4SELF_PORT", None)
        cls.touched = ("EDU4SELF_CLAUDE", "EDU4SELF_CODEX", "EDU4SELF_GEMINI", "EDU4SELF_LLM_CONFIG",
                       "EDU4SELF_CONFIG_HOME", "W4_FAKE_CLAUDE_LOG", "CLAUDE_CONFIG_DIR")
        for key in cls.touched:
            cls._old_env[key] = os.environ.get(key)
        os.environ.update({key: cls.env[key] for key in cls.touched})
        cls.addClassCleanup(cls._restore_env)

        init = subprocess.run(
            [sys.executable, CLI, "init", cls.vault, "--name", "Kim", "--port", str(cls.port)],
            env=cls.env, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
            encoding="utf-8", timeout=120,
        )
        if init.returncode != 0:
            raise RuntimeError("edu4self init failed: %s%s" % (init.stdout, init.stderr))

        state_path = os.path.join(cls.vault, "_system", "state.json")
        state = read_json(state_path)
        topic_of(state)["queue"].append({
            "id": NOKEY_TASK,
            "kind": "lesson",
            "status": "todo",
            "label": "No key",
            "title": "A task with no answer key",
            "why": "It exists only so W4 can grade it.",
            "effort": "5 min",
            "submit": {"type": "answers", "intro": "Answer from memory.", "fields": ["1. What is it?"]},
        })
        state["recall"] = [
            {"id": RECALL_CALC, "q": "What is retrieval strength?", "from": "hlw-probe-01",
             "key": "hlw-probe-01#1", "calculator": True, "added": "2026-01-01"},
            {"id": RECALL_PLAIN, "q": "What is storage strength?", "from": "hlw-probe-01",
             "key": "hlw-probe-01#2", "added": "2026-01-01"},
            {"id": RECALL_NOKEY, "q": "What is a retrieval cue?", "from": NOKEY_TASK,
             "key": NOKEY_TASK + "#1", "added": "2026-01-01"},
        ]
        write_json(state_path, state)

        cls.httpd = server.make_server(cls.vault, cls.port)
        cls.thread = threading.Thread(target=cls.httpd.serve_forever, daemon=True)
        cls.thread.start()
        cls.addClassCleanup(cls.thread.join, 5)
        cls.addClassCleanup(cls.httpd.server_close)
        cls.addClassCleanup(cls.httpd.shutdown)

    @classmethod
    def _restore_env(cls):
        for key, value in cls._old_env.items():
            if value is None:
                os.environ.pop(key, None)
            else:
                os.environ[key] = value

    def request(self, method, path, body=None):
        conn = http.client.HTTPConnection("127.0.0.1", self.port, timeout=60)
        headers = {"Host": "127.0.0.1:%d" % self.port}
        raw = None
        if body is not None:
            raw = json.dumps(body).encode("utf-8")
            headers["Content-Type"] = "application/json"
        conn.request(method, path, body=raw, headers=headers)
        response = conn.getresponse()
        data = response.read()
        status = response.status
        conn.close()
        try:
            parsed = json.loads(data)
        except ValueError:
            parsed = data
        return status, parsed

    def edit_state(self, edit):
        path = os.path.join(self.vault, "_system", "state.json")
        state = read_json(path)
        edit(state)
        write_json(path, state)

    def set_task_calculator(self, task_id, value):
        def edit(state):
            task = task_of(state, task_id)
            if value is None:
                task.pop("calculator", None)
            else:
                task["calculator"] = value
        self.edit_state(edit)

    def mark_task_done(self, task_id):
        def edit(state):
            task_of(state, task_id)["status"] = "done"
        self.edit_state(edit)

    def submit_answers(self, task_id=NOKEY_TASK, text="An answer from memory."):
        status, data = self.request("POST", "/api/inbox", {
            "topic": "how-learning-works", "task": task_id, "kind": "answers",
            "fields": {"1. What is it?": text}, "confidence": "solid",
        })
        self.assertEqual(status, 201, data)
        return data["id"]

    def submit_recall(self, recall_id=RECALL_NOKEY):
        question = next(q for q in read_json(os.path.join(self.vault, "_system", "state.json"))["recall"]
                        if q["id"] == recall_id)
        status, data = self.request("POST", "/api/inbox", {
            "topic": "how-learning-works", "task": "recall", "kind": "recall",
            "title": "Warm-up Recall", "fields": {question["q"]: "An answer from memory."},
            "recall": [recall_id],
        })
        self.assertEqual(status, 201, data)
        return data["id"]

    def grade(self, attempt):
        return self.request("POST", "/api/grade", {"attempt": attempt})

    def model_calls(self):
        if not os.path.isfile(self.log):
            return []
        calls = []
        with open(self.log, encoding="utf-8") as fh:
            for line in fh:
                if line.strip():
                    args = json.loads(line)
                    if "-p" in args:
                        calls.append(args)
        return calls

    def pending_ids(self):
        status, data = self.request("GET", "/api/state")
        self.assertEqual(status, 200, data)
        return [entry.get("id") for entry in data["inbox"]["pending"]]

    def run_checks(self, checks):
        problems = []
        for name, check in checks:
            try:
                check()
            except Exception as exc:  # noqa: BLE001 - one bad check must not hide the rest
                problems.append(name)
                print("FAIL %s: %s: %s" % (name, type(exc).__name__, exc))
            else:
                print("PASS %s" % name)
        if problems:
            self.fail("%d check(s) failed: %s" % (len(problems), ", ".join(problems)))

    # ------------------------------------------------------------ item 1: the calculator flag
    def test_w4_item_1_calculator_flag(self):
        def unit_true():
            self.set_task_calculator("hlw-lesson-01", True)
            status, payload = self.request("GET", "/api/unit?task=hlw-lesson-01")
            self.assertEqual(status, 200, payload)
            self.assertIs(payload.get("calculator"), True)

        def unit_false():
            self.set_task_calculator("hlw-lesson-01", None)
            status, payload = self.request("GET", "/api/unit?task=hlw-lesson-01")
            self.assertEqual(status, 200, payload)
            self.assertIs(payload.get("calculator"), False)

        def legacy_true():
            self.set_task_calculator("hlw-probe-01", True)
            status, payload = self.request("GET", "/api/unit?task=hlw-probe-01")
            self.assertEqual(status, 200, payload)
            self.assertIs(payload.get("calculator"), True)

        def legacy_false():
            self.set_task_calculator("hlw-probe-01", None)
            status, payload = self.request("GET", "/api/unit?task=hlw-probe-01")
            self.assertEqual(status, 200, payload)
            self.assertIs(payload.get("calculator"), False)

        def recall_true():
            self.mark_task_done("hlw-probe-01")
            status, data = self.request("GET", "/api/state")
            self.assertEqual(status, 200, data)
            questions = {q.get("id"): q for q in data["derived"]["recall"]["questions"]}
            self.assertIn(RECALL_CALC, questions, "the recall question was not offered")
            self.assertIs(questions[RECALL_CALC].get("calculator"), True)

        def recall_otherwise():
            self.mark_task_done("hlw-probe-01")
            status, data = self.request("GET", "/api/state")
            self.assertEqual(status, 200, data)
            questions = {q.get("id"): q for q in data["derived"]["recall"]["questions"]}
            self.assertIn(RECALL_PLAIN, questions, "the recall question was not offered")
            self.assertIsNot(questions[RECALL_PLAIN].get("calculator"), True)

        self.run_checks([
            ("item 1 unit task calculator:true -> true", unit_true),
            ("item 1 unit task without calculator -> false", unit_false),
            ("item 1 legacy task calculator:true -> true", legacy_true),
            ("item 1 legacy task without calculator -> false", legacy_false),
            ("item 1 recall item calculator:true -> true", recall_true),
            ("item 1 recall item without calculator -> not true", recall_otherwise),
        ])

    # ------------------------------------------------------------ item 2: unkeyed grading
    def test_w4_item_2_unkeyed_grading(self):
        def assert_no_key(status, data):
            self.assertEqual(status, 200, data)
            self.assertIs(data.get("ok"), False, data)
            self.assertEqual(data.get("reason"), "no_key", data)
            self.assertEqual(data.get("message"), NO_KEY_MESSAGE, data)

        def answers_response():
            attempt = self.submit_answers()
            status, data = self.grade(attempt)
            assert_no_key(status, data)

        def answers_no_model_call():
            attempt = self.submit_answers()
            before = len(self.model_calls())
            status, data = self.grade(attempt)
            assert_no_key(status, data)
            self.assertEqual(len(self.model_calls()), before, "a model was called for an unkeyed task")

        def answers_not_pending():
            attempt = self.submit_answers()
            self.assertIn(attempt, self.pending_ids(), "the attempt was not pending before grading")
            status, data = self.grade(attempt)
            assert_no_key(status, data)
            self.assertNotIn(attempt, self.pending_ids(), "the unkeyed attempt is still shown as pending")

        def recall_response():
            attempt = self.submit_recall()
            status, data = self.grade(attempt)
            assert_no_key(status, data)

        def recall_no_model_call():
            attempt = self.submit_recall()
            before = len(self.model_calls())
            status, data = self.grade(attempt)
            assert_no_key(status, data)
            self.assertEqual(len(self.model_calls()), before, "a model was called for an unkeyed recall item")

        def recall_not_pending():
            attempt = self.submit_recall()
            self.assertIn(attempt, self.pending_ids(), "the recall attempt was not pending before grading")
            status, data = self.grade(attempt)
            assert_no_key(status, data)
            self.assertNotIn(attempt, self.pending_ids(), "the unkeyed recall attempt is still shown as pending")

        self.run_checks([
            ("item 2 answers with no key: 200 and the no_key body", answers_response),
            ("item 2 answers with no key: no model call", answers_no_model_call),
            ("item 2 answers with no key: not left pending", answers_not_pending),
            ("item 2 recall item with no key: 200 and the no_key body", recall_response),
            ("item 2 recall item with no key: no model call", recall_no_model_call),
            ("item 2 recall item with no key: not left pending", recall_not_pending),
        ])

    # ------------------------------------------------------------ item 3: the message reaches the UI
    def test_w4_item_3_grade_message_reaches_the_ui(self):
        reason = ("frontend-only change in web/src/views/SessionView.tsx; a learner seeing the "
                  "grade error string needs a rendered browser page, which a Python API test cannot observe")
        print("SKIP item 3: %s" % reason)
        raise unittest.SkipTest(reason)


if __name__ == "__main__":
    unittest.main()
