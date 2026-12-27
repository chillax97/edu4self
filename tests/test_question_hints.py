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
TEMPLATE = os.path.join(ENGINE, "template")
VALIDATE = os.path.join(APP, "validate_state.py")
sys.path.insert(0, APP)
sys.path.insert(0, HERE)

import server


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


def free_port():
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        return sock.getsockname()[1]


def clean_env(tmp):
    env = dict(os.environ)
    env["EDU4SELF_CONFIG_HOME"] = os.path.join(tmp, "cfg")
    env["HOME"] = tmp
    env["CLAUDE_CONFIG_DIR"] = os.path.join(tmp, "claude")
    env["EDU4SELF_NO_UPDATE_CHECK"] = "1"
    env.pop("EDU4SELF_VAULT", None)
    env.pop("EDU4SELF_PORT", None)
    return env


def init_vault(tmp, port):
    env = clean_env(tmp)
    vault = os.path.join(tmp, "vault")
    result = subprocess.run(
        [sys.executable, CLI, "init", vault, "--name", "Tester", "--port", str(port)],
        env=env, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
        encoding="utf-8", timeout=120,
    )
    if result.returncode != 0:
        raise RuntimeError("init failed: " + result.stdout + result.stderr)
    return vault, env


def read_text(path):
    with open(path, encoding="utf-8") as fh:
        return fh.read()


def read_bytes(path):
    with open(path, "rb") as fh:
        return fh.read()


def write_bytes(path, data):
    with open(path, "wb") as fh:
        fh.write(data)


class HttpCase(unittest.TestCase):
    @classmethod
    def boot(cls, prefix):
        cls.tmp = tempfile.mkdtemp(prefix=prefix)
        cls.addClassCleanup(shutil.rmtree, cls.tmp, ignore_errors=True)
        cls.port = free_port()
        cls.vault, cls.env = init_vault(cls.tmp, cls.port)
        cls.httpd = server.make_server(cls.vault, cls.port)
        cls.thread = threading.Thread(target=cls.httpd.serve_forever, daemon=True)
        cls.thread.start()
        cls.addClassCleanup(cls.thread.join, 5)
        cls.addClassCleanup(cls.httpd.server_close)
        cls.addClassCleanup(cls.httpd.shutdown)

    def request(self, method, path, body=None, headers=None):
        conn = http.client.HTTPConnection("127.0.0.1", self.port, timeout=30)
        hdrs = {"Host": "127.0.0.1:%d" % self.port}
        raw = None
        if body is not None:
            raw = json.dumps(body).encode("utf-8")
            hdrs["Content-Type"] = "application/json"
        if headers:
            hdrs.update(headers)
        conn.request(method, path, body=raw, headers=hdrs)
        resp = conn.getresponse()
        data = resp.read()
        status = resp.status
        conn.close()
        return status, data, resp

    def json_body(self, data):
        return json.loads(data.decode("utf-8"))

    def state_file(self):
        return os.path.join(self.vault, "_system", "state.json")

    def state(self):
        return read_json(self.state_file())

    def mutate_state(self, mutate):
        path = self.state_file()
        original = read_bytes(path)
        self.addCleanup(write_bytes, path, original)
        state = json.loads(original.decode("utf-8"))
        mutate(state)
        write_json(path, state)

    def replace_file(self, path, data):
        original = read_bytes(path)
        self.addCleanup(write_bytes, path, original)
        write_bytes(path, data)

    def topic(self, state, topic_id="how-learning-works"):
        return next(item for item in state["topics"] if item.get("id") == topic_id)

    def task(self, task_id):
        for topic in self.state()["topics"]:
            for task in topic["queue"]:
                if task.get("id") == task_id:
                    return task
        raise AssertionError("no task %s" % task_id)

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
