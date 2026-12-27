"""The server's HTTP contract, pinned before app/server.py is restructured.

Every test talks to a real server over HTTP. The vault is throwaway and EDU4SELF_CONFIG_HOME points
inside its temp folder, so nothing here touches a real vault or the user's config.

All of this describes what the server does today. ConfigShapeTest is the one exception: it records
what should happen (a 400 with a JSON error) and is expected to fail until the config validation
handles a section that is present but not an object.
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
import time
import unittest

ENGINE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
HERE = os.path.dirname(os.path.abspath(__file__))
APP = os.path.join(ENGINE, "app")
CLI = os.path.join(ENGINE, "edu4self")
sys.path.insert(0, APP)
sys.path.insert(0, HERE)
import config  # noqa: E402
import server  # noqa: E402

MAX_BODY = 64 * 1024

# A stand-in for the claude CLI, in the spirit of tests/fake_claude.py. It answers the login check,
# the fast tier (`--json-schema`: grading and Socratic coaching) and the deep tier (stream-json
# authoring runs), so no test spends a real model call.
FAKE_CLAUDE = r'''#!/usr/bin/env python3
import json
import os
import sys

args = sys.argv[1:]
if args == ["--help"]:
    print("Usage: claude [options] [command] [prompt]\n\nCommands:\n  auth   Manage authentication")
    sys.exit(0)
if args[:2] == ["auth", "status"]:
    print(json.dumps({"loggedIn": True, "authMethod": "claude.ai", "apiProvider": "firstParty"}))
    sys.exit(0)
prompt = ""
try:
    if not sys.stdin.isatty():
        prompt = sys.stdin.read()
except (OSError, ValueError, AttributeError):
    prompt = ""
log = os.environ.get("CONTRACT_FAKE_LOG")
if log:
    with open(log, "a", encoding="utf-8") as fh:
        fh.write(json.dumps({"args": args, "prompt": prompt, "cwd": os.getcwd()}) + "\n")

if "--json-schema" in args:
    schema = json.loads(args[args.index("--json-schema") + 1])
    props = schema.get("properties") or {}
    if "probe" in props:
        out = {"probe": "What do you notice about your answer?", "done": False}
    else:
        items = []

        def walk(node):
            if isinstance(node, dict):
                p = node.get("properties")
                if isinstance(p, dict) and "points" in p and ("n" in p or "recall" in p):
                    key = "recall" if "recall" in p else "n"
                    enum = (p.get(key) or {}).get("enum") or [1 if key == "n" else "recall"]
                    point_ids = list(((p.get("points") or {}).get("properties") or {}).keys())
                    items.append({key: enum[0], "points": {pid: True for pid in point_ids},
                                  "errors": [], "unsure": False})
                    return
                for value in node.values():
                    walk(value)
            elif isinstance(node, list):
                for value in node:
                    walk(value)

        walk(schema)
        out = {"title": "Checked", "detail": "Graded against the answer key.",
               "questions": items, "follow_up": None}
    print(json.dumps({"type": "result", "subtype": "success", "is_error": False,
                      "session_id": "contract-fake",
                      "modelUsage": {"contract-model": {"input_tokens": 1}},
                      "structured_output": out}))
    sys.exit(0)

say = lambda obj: print(json.dumps(obj), flush=True)
say({"type": "system", "subtype": "init", "session_id": "contract-session"})
say({"type": "assistant", "message": {"content": [{"type": "text", "text": "Done."}]}})
say({"type": "result", "subtype": "success", "is_error": False, "result": "done",
     "session_id": "contract-session"})
'''


def write_json(path, data):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w", encoding="utf-8") as fh:
        json.dump(data, fh)


def read_json(path):
    with open(path, encoding="utf-8") as fh:
        return json.load(fh)


def write_text(path, text):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w", encoding="utf-8") as fh:
        fh.write(text)


def free_port():
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


def make_vault(tmp):
    env = dict(os.environ, EDU4SELF_CONFIG_HOME=os.path.join(tmp, "cfg"))
    vault = os.path.join(tmp, "vault")
    subprocess.run([sys.executable, CLI, "init", vault, "--name", "Tester"], env=env, check=True,
                   stdout=subprocess.PIPE, stderr=subprocess.PIPE)
    return vault, env


class VaultServerTest(unittest.TestCase):
    """Start a server on a fresh vault. Subclasses add fixtures in setUpClass."""

    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.mkdtemp(prefix="edu4self-contract-")
        cls.vault, cls.env = make_vault(cls.tmp)
        cls.port = free_port()
        cls.httpd = server.make_server(cls.vault, cls.port)
        threading.Thread(target=cls.httpd.serve_forever, daemon=True).start()

    @classmethod
    def tearDownClass(cls):
        cls.httpd.shutdown()
        cls.httpd.server_close()
        shutil.rmtree(cls.tmp, ignore_errors=True)

    def req(self, method, path, body=None, headers=None, raw=None, declare=None):
        """One request on its own connection. Returns (status, json-or-bytes, response)."""
        conn = http.client.HTTPConnection("127.0.0.1", self.port, timeout=20)
        h = {"Host": "127.0.0.1:%d" % self.port}
        if body is not None:
            raw = json.dumps(body).encode()
            h["Content-Type"] = "application/json"
        h.update(headers or {})
        if declare is not None:
            h["Content-Length"] = str(declare)
        conn.request(method, path, body=raw, headers=h)
        response = conn.getresponse()
        data = response.read()
        conn.close()
        try:
            return response.status, json.loads(data), response
        except ValueError:
            return response.status, data, response

    def sys_path(self, *parts):
        return os.path.join(self.vault, "_system", *parts)


class ServerContractTest(VaultServerTest):
    """Every route in docs/ARCHITECTURE.md's HTTP API table, through HTTP only."""

    @classmethod
    def setUpClass(cls):
        super().setUpClass()

        # A task with an exercise folder: hints, a run in its work record, and a lesson page.
        state_path = os.path.join(cls.vault, "_system", "state.json")
        state = read_json(state_path)
        state["topics"][0]["queue"].append({
            "id": "contract-ex",
            "kind": "lesson",
            "status": "todo",
            "label": "Contract exercise",
            "title": "Contract exercise",
            "href": "/vault/how-learning-works/exercises/contract-ex/page.html",
            "exercise": "how-learning-works/exercises/contract-ex",
            "submit": {"type": "answers", "intro": "Answer.", "fields": ["1. Why?"]},
        })
        write_json(state_path, state)
        exercise = os.path.join(cls.vault, "how-learning-works", "exercises", "contract-ex")
        write_text(os.path.join(exercise, "HINTS.md"),
                   "# Hints\n\n## 1. First hint\n\nLook at the start.\n\n## 2. Second hint\n\nLook at the end.\n")
        write_text(os.path.join(exercise, "trace", "run-1.json"),
                   '{"edu4self_trace": 1, "kind": "run", "ts": "2026-12-01T10:00:00+00:00", '
                   '"task": "contract-ex", "exit": 1}\n')
        write_text(os.path.join(exercise, "page.html"),
                   '<!doctype html><html><head><title>Contract</title></head><body>'
                   '<div class="quiz" data-fixed><button class="opt">A</button><button class="opt">B</button></div>'
                   '<div class="quiz"><button class="opt">C</button><button class="opt">D</button></div>'
                   '</body></html>\n')

        # The fake provider, so grading, coaching and authoring never reach a real model.
        cls.fake = os.path.join(cls.tmp, "fake-claude.py")
        write_text(cls.fake, FAKE_CLAUDE)
        os.chmod(cls.fake, 0o755)
        cls.log = os.path.join(cls.tmp, "fake-claude.jsonl")
        cls.saved_env = {name: os.environ.get(name) for name in (
            "EDU4SELF_CLAUDE", "EDU4SELF_CODEX", "EDU4SELF_GEMINI", "EDU4SELF_LLM_CONFIG",
            "CONTRACT_FAKE_LOG", "EDU4SELF_NO_UPDATE_CHECK")}
        os.environ.update({
            "EDU4SELF_CLAUDE": cls.fake,
            "EDU4SELF_CODEX": os.path.join(cls.tmp, "no-codex"),
            "EDU4SELF_GEMINI": os.path.join(cls.tmp, "no-gemini"),
            "EDU4SELF_LLM_CONFIG": os.path.join(cls.tmp, "no-llm.json"),
            "CONTRACT_FAKE_LOG": cls.log,
            "EDU4SELF_NO_UPDATE_CHECK": "1",
        })

    @classmethod
    def tearDownClass(cls):
        super().tearDownClass()
        for name, value in cls.saved_env.items():
            if value is None:
                os.environ.pop(name, None)
            else:
                os.environ[name] = value

    def answer(self, task="hlw-lesson-01"):
        """Put one pending answers submission in the inbox and return its id."""
        code, d, _ = self.req("POST", "/api/inbox", {
            "topic": "how-learning-works", "task": task, "kind": "answers",
            "fields": {"1": "Retrieval strength is how easily something comes to mind now. "
                            "Storage strength is how deeply it is learned."},
            "confidence": "solid"})
        self.assertEqual(code, 201, d)
        return d["id"]

    def wait_idle(self, timeout=20):
        end = time.time() + timeout
        while time.time() < end:
            code, d, _ = self.req("GET", "/api/author")
            if not d["busy"]:
                return d
            time.sleep(0.05)
        self.fail("the author run never finished")

    # ------------------------------------------------------------ GET routes
    def test_get_state(self):
        code, d, r = self.req("GET", "/api/state")
        self.assertEqual(code, 200)
        self.assertEqual(set(d), {"state", "derived", "inbox", "blocks", "config", "keepsakes",
                                  "server", "grading"})
        self.assertEqual(d["server"]["port"], self.port)
        self.assertEqual(r.getheader("Content-Type"), "application/json; charset=utf-8")
        self.assertEqual(r.getheader("Cache-Control"), "no-store")
        code, bad, _ = self.req("GET", "/api/state", headers={"Origin": "null"})
        self.assertEqual(code, 403)
        self.assertEqual(set(bad), {"error"})

    def test_get_unit(self):
        code, d, _ = self.req("GET", "/api/unit?task=hlw-lesson-01")
        self.assertEqual(code, 200)
        self.assertEqual(set(d), {"topic", "task", "kind", "title", "label", "why", "effort",
                                  "rules", "href", "embed_href", "content_type", "submit",
                                  "exercise", "calculator"})
        self.assertEqual(d["title"], "Retrieval beats rereading")
        self.assertEqual(d["content_type"], "html")
        code, bad, _ = self.req("GET", "/api/unit")
        self.assertEqual(code, 400)
        self.assertEqual(set(bad), {"error"})
        code, bad, _ = self.req("GET", "/api/unit?task=nope")
        self.assertEqual(code, 404)
        self.assertEqual(set(bad), {"error"})

    def test_get_stamp(self):
        code, d, _ = self.req("GET", "/api/stamp")
        self.assertEqual(code, 200)
        self.assertEqual(set(d), {"stamp"})
        self.assertIsInstance(d["stamp"], str)
        code, bad, _ = self.req("GET", "/api/stamp", headers={"Origin": "null"})
        self.assertEqual(code, 403)
        self.assertEqual(set(bad), {"error"})

    def test_get_config(self):
        code, d, _ = self.req("GET", "/api/config")
        self.assertEqual(code, 200)
        self.assertEqual(set(d), {"config", "defaults", "error"})
        self.assertIsNone(d["error"])
        self.assertEqual(d["config"]["name"], "Tester")
        self.assertEqual(set(d["config"]), set(config.DEFAULT_CONFIG))
        code, bad, _ = self.req("GET", "/api/config", headers={"Origin": "null"})
        self.assertEqual(code, 403)
        self.assertEqual(set(bad), {"error"})

    def test_get_health(self):
        code, d, _ = self.req("GET", "/api/health")
        self.assertEqual(code, 200)
        self.assertEqual(set(d), {"ok", "now", "version"})
        self.assertIs(d["ok"], True)
        code, bad, _ = self.req("GET", "/api/health", headers={"Origin": "null"})
        self.assertEqual(code, 403)
        self.assertEqual(set(bad), {"error"})

    def test_get_providers(self):
        code, d, _ = self.req("GET", "/api/providers")
        self.assertEqual(code, 200)
        self.assertEqual(set(d), {"providers", "active", "configured"})
        self.assertEqual(d["active"], "claude")
        self.assertEqual(d["configured"], "auto")
        self.assertEqual({p["id"] for p in d["providers"]}, {"claude", "codex", "gemini", "api"})
        code, bad, _ = self.req("GET", "/api/providers", headers={"Origin": "null"})
        self.assertEqual(code, 403)
        self.assertEqual(set(bad), {"error"})

    def test_get_author(self):
        code, d, _ = self.req("GET", "/api/author")
        self.assertEqual(code, 200)
        self.assertEqual(set(d), {"available", "logged_in", "problem", "detail", "busy", "kind",
                                  "started", "conversation", "events", "next"})
        self.assertIsNone(d["started"])
        self.assertIs(d["available"], True)
        self.assertIsInstance(d["events"], list)
        code, bad, _ = self.req("GET", "/api/author", headers={"Origin": "null"})
        self.assertEqual(code, 403)
        self.assertEqual(set(bad), {"error"})

    def test_get_traces(self):
        code, d, _ = self.req("GET", "/api/traces")
        self.assertEqual(code, 200)
        self.assertEqual(set(d), {"runs", "hints", "exercises", "bytes"})
        code, bad, _ = self.req("GET", "/api/traces", headers={"Origin": "null"})
        self.assertEqual(code, 403)
        self.assertEqual(set(bad), {"error"})

    def test_get_hints(self):
        code, d, _ = self.req("GET", "/api/hints?task=contract-ex")
        self.assertEqual(code, 200)
        self.assertEqual(set(d), {"task", "hints"})
        self.assertEqual(d["task"], "contract-ex")
        self.assertEqual([h["n"] for h in d["hints"]], [1, 2])
        self.assertNotIn("body", d["hints"][0])      # a hint's text arrives only once opened
        code, bad, _ = self.req("GET", "/api/hints?task=nope")
        self.assertEqual(code, 404)
        self.assertEqual(set(bad), {"error"})

    def test_get_attempts(self):
        code, d, _ = self.req("GET", "/api/attempts?task=contract-ex")
        self.assertEqual(code, 200)
        self.assertEqual(set(d), {"task", "events", "fails_in_a_row", "stuck", "next_hint",
                                  "has_hints"})
        self.assertEqual(d["task"], "contract-ex")
        self.assertIsInstance(d["events"], list)
        self.assertIs(d["has_hints"], True)
        code, bad, _ = self.req("GET", "/api/attempts?task=nope")
        self.assertEqual(code, 404)
        self.assertEqual(set(bad), {"error"})

    def test_get_vault_file(self):
        code, body, r = self.req(
            "GET", "/vault/how-learning-works/lessons/0001-retrieval-beats-rereading.html")
        self.assertEqual(code, 200)
        self.assertTrue(r.getheader("Content-Type").startswith("text/html"))
        self.assertTrue(r.getheader("Content-Security-Policy").startswith("sandbox"))
        for path in ("/vault/_system/state.json", "/vault/_system/config.json",
                     "/vault/nope.html"):
            code, _, _ = self.req("GET", path)
            self.assertEqual(code, 404, path)

    def test_get_favicon(self):
        code, body, r = self.req("GET", "/favicon.ico")
        self.assertEqual(code, 200)
        self.assertEqual(r.getheader("Content-Type"), "image/svg+xml")
        self.assertTrue(body.startswith(b"<svg"))
        code, _, _ = self.req("GET", "/favicon.ico", headers={"Host": "evil.example:%d" % self.port})
        self.assertEqual(code, 403)

    def test_unknown_api_path(self):
        code, d, _ = self.req("GET", "/api/nope")
        self.assertEqual(code, 404)
        self.assertEqual(set(d), {"error"})
        code, d, _ = self.req("POST", "/api/nope", {"x": 1})
        self.assertEqual(code, 404)
        self.assertEqual(set(d), {"error"})

    def test_removed_claude_alias_is_gone(self):
        code, d, _ = self.req("GET", "/api/claude")
        self.assertEqual(code, 404)
        self.assertEqual(set(d), {"error"})
        code, d, _ = self.req("POST", "/api/claude", {"kind": "grade"})
        self.assertEqual(code, 404)
        self.assertEqual(set(d), {"error"})

    # ------------------------------------------------------------ POST routes
    def test_post_config_round_trip(self):
        _, got, _ = self.req("GET", "/api/config")
        original = got["config"]
        code, d, _ = self.req("POST", "/api/config", {"config": original})
        self.assertEqual(code, 200)
        self.assertEqual(set(d), {"ok", "config"})
        self.assertEqual(d["config"], original)      # every key survives the round trip unchanged
        _, again, _ = self.req("GET", "/api/config")
        self.assertEqual(again["config"], original)

    def test_post_config_bad(self):
        code, d, _ = self.req("POST", "/api/config",
                              {"config": {"goals": {"day_minutes": "lots"}}})
        self.assertEqual(code, 400)
        self.assertEqual(set(d), {"error"})

    def test_post_inbox(self):
        code, d, _ = self.req("POST", "/api/inbox", {
            "topic": "how-learning-works", "task": "hlw-probe-01", "kind": "answers",
            "fields": {"1": "I reread and highlight."}, "confidence": "shaky"})
        self.assertEqual(code, 201)
        self.assertEqual(set(d), {"ok", "id", "ts"})
        saved = [json.loads(line) for line in open(self.sys_path("inbox.jsonl"), encoding="utf-8")
                 if line.strip()]
        self.assertIn(d["id"], [entry.get("id") for entry in saved])
        code, bad, _ = self.req("POST", "/api/inbox", {
            "topic": "nope", "task": "t", "kind": "answers", "fields": {"1": "x"}})
        self.assertEqual(code, 400)
        self.assertEqual(set(bad), {"error"})

    def test_post_grade_writes_progress(self):
        attempt = self.answer()
        self.assertEqual(self.req("GET", "/api/state")[0], 200)     # computes progress.json
        before = read_json(self.sys_path("progress.json"))
        self.assertIn(attempt, before["pending"]["attempts"])

        code, d, _ = self.req("POST", "/api/grade", {"attempt": attempt})
        self.assertEqual(code, 200)
        self.assertEqual(set(d), {"ok", "grade", "progress"})
        self.assertIs(d["grade"]["passed"], True)

        after = read_json(self.sys_path("progress.json"))
        self.assertNotIn(attempt, after["pending"]["attempts"])
        self.assertIn("topics", after)

        code, bad, _ = self.req("POST", "/api/grade", {"attempt": "nope"})
        self.assertEqual(code, 404)
        self.assertEqual(set(bad), {"error"})

    def test_post_socratic(self):
        attempt = self.answer()
        code, d, _ = self.req("POST", "/api/socratic", {
            "attempt": attempt, "message": "I think it is about memory.", "history": []})
        self.assertEqual(code, 200)
        self.assertEqual(set(d), {"ok", "probe", "turn", "done"})
        self.assertIs(d["ok"], True)
        self.assertEqual(d["turn"], 1)
        code, bad, _ = self.req("POST", "/api/socratic", {"attempt": "nope", "message": "x"})
        self.assertEqual(code, 404)
        self.assertEqual(set(bad), {"error"})

    def test_post_author(self):
        code, bad, _ = self.req("POST", "/api/author", {"kind": "dance"})
        self.assertEqual(code, 400)
        self.assertEqual(set(bad), {"error"})

        code, d, _ = self.req("POST", "/api/author", {"kind": "chat", "text": "hello"})
        self.assertEqual(code, 202)
        self.assertEqual(set(d), {"ok"})
        status = self.wait_idle()
        self.assertIn("done", [event["kind"] for event in status["events"]])

    def test_post_author_stop(self):
        code, d, _ = self.req("POST", "/api/author/stop", {})
        self.assertEqual(code, 200)
        self.assertEqual(set(d), {"ok", "stopping"})
        code, bad, _ = self.req("POST", "/api/author/stop", raw=b"[]",
                                headers={"Content-Type": "application/json"})
        self.assertEqual(code, 400)
        self.assertEqual(set(bad), {"error"})

    def test_post_author_reset(self):
        code, d, _ = self.req("POST", "/api/author/reset", {})
        self.assertEqual(code, 200)
        self.assertEqual(set(d), {"ok"})
        code, bad, _ = self.req("POST", "/api/author/reset", raw=b"[]",
                                headers={"Content-Type": "application/json"})
        self.assertEqual(code, 400)
        self.assertEqual(set(bad), {"error"})

    def test_post_traces_delete(self):
        code, d, _ = self.req("POST", "/api/traces/delete", {"confirm": True})
        self.assertEqual(code, 200)
        self.assertEqual(set(d), {"ok", "deleted"})
        code, bad, _ = self.req("POST", "/api/traces/delete", {})
        self.assertEqual(code, 400)
        self.assertEqual(set(bad), {"error"})

    def test_post_hints(self):
        code, d, _ = self.req("POST", "/api/hints", {"task": "contract-ex", "n": 1})
        self.assertEqual(code, 200)
        self.assertEqual(set(d), {"ok", "hint"})
        self.assertEqual(d["hint"]["n"], 1)
        self.assertIn("body", d["hint"])              # opening it returns its text
        code, bad, _ = self.req("POST", "/api/hints", {"task": "nope", "n": 1})
        self.assertEqual(code, 404)
        self.assertEqual(set(bad), {"error"})

    def test_post_withdraw(self):
        attempt = self.answer()
        code, d, _ = self.req("POST", "/api/withdraw", {"id": attempt})
        self.assertEqual(code, 200)
        self.assertEqual(set(d), {"ok"})
        code, bad, _ = self.req("POST", "/api/withdraw", {"id": attempt})
        self.assertEqual(code, 404)
        self.assertEqual(set(bad), {"error"})

    def test_post_blocks(self):
        code, d, _ = self.req("POST", "/api/blocks", {
            "block": "lessons", "minutes": 25, "started": "2026-12-07T10:00:00Z"})
        self.assertEqual(code, 201)
        self.assertEqual(set(d), {"ok", "duplicate", "keepsakes"})
        self.assertIs(d["duplicate"], False)
        code, bad, _ = self.req("POST", "/api/blocks", {
            "block": "nope", "minutes": 25, "started": "2026-12-07T11:00:00Z"})
        self.assertEqual(code, 400)
        self.assertEqual(set(bad), {"error"})

    # ------------------------------------------------------------ refusals and files
    def test_refusals_close_connection(self):
        # A refusal comes before the body is read, so the bytes still on the line close that connection.
        cases = [
            (403, {"Origin": "http://evil.example", "Content-Type": "application/json"}, "/api/config", 2),
            (404, {"Content-Type": "application/json"}, "/api/nope", 2),
            (415, {"Content-Type": "text/plain"}, "/api/config", 2),
            (413, {"Content-Type": "application/json"}, "/api/config", MAX_BODY + 1),
        ]
        for want, headers, path, declare in cases:
            code, d, r = self.req("POST", path, headers=headers, declare=declare)
            self.assertEqual(code, want, (path, headers))
            self.assertEqual(r.getheader("Connection"), "close", (path, headers))
            self.assertEqual(set(d), {"error"}, (path, headers))
        # A fresh connection still works after every refusal.
        code, d, _ = self.req("GET", "/api/health")
        self.assertEqual(code, 200)
        self.assertIs(d["ok"], True)

    def test_range_requests(self):
        path = "/vault/how-learning-works/assets/lesson.css"
        with open(os.path.join(self.vault, "how-learning-works", "assets", "lesson.css"), "rb") as fh:
            source = fh.read()
        size = len(source)

        code, body, r = self.req("GET", path, headers={"Range": "bytes=0-9"})
        self.assertEqual(code, 206)
        self.assertEqual(r.getheader("Content-Range"), "bytes 0-9/%d" % size)
        self.assertEqual(body, source[:10])
        self.assertEqual(len(body), 10)

        code, body, r = self.req("GET", path, headers={"Range": "bytes=%d-" % (size + 1)})
        self.assertEqual(code, 416)
        self.assertEqual(r.getheader("Content-Range"), "bytes */%d" % size)
        self.assertEqual(body, b"")

    def test_lesson_shuffle_script(self):
        # The real template lesson gets the shuffle script, with its own quiz markup untouched.
        code, body, _ = self.req(
            "GET", "/vault/how-learning-works/lessons/0001-retrieval-beats-rereading.html")
        self.assertEqual(code, 200)
        self.assertIn(b"<script data-edu-shuffle>", body)
        self.assertIn(b".quiz:not([data-fixed])", body)
        self.assertIn(b'data-correct="1"', body)

        # A quiz marked data-fixed keeps its marker and its button order; the script skips it.
        code, body, _ = self.req(
            "GET", "/vault/how-learning-works/exercises/contract-ex/page.html")
        self.assertEqual(code, 200)
        self.assertIn(b"<script data-edu-shuffle>", body)
        self.assertIn(b'<div class="quiz" data-fixed><button class="opt">A</button>'
                      b'<button class="opt">B</button></div>', body)
        self.assertIn(b".quiz:not([data-fixed])", body)


class StateErrorEnvelopeTest(VaultServerTest):
    """GET /api/state when state.json cannot be used: status and the exact envelope."""

    ENVELOPE = {"error", "config", "grading", "server"}

    def put_state(self, text):
        write_text(self.sys_path("state.json"), text)

    def test_corrupt_state_json(self):
        self.put_state("this is not json\n")
        code, d, _ = self.req("GET", "/api/state")
        self.assertEqual(code, 200)
        self.assertEqual(set(d), self.ENVELOPE)
        self.assertIn("state.json", d["error"])
        self.assertIsInstance(d["config"], dict)
        self.assertEqual(set(d["server"]), {"now", "version", "port"})
        self.assertEqual(set(d["grading"]), {"rejected", "waiting"})

    def test_schema_one_state_json(self):
        self.put_state('{"schema": 1, "topics": []}\n')
        code, d, _ = self.req("GET", "/api/state")
        self.assertEqual(code, 200)
        self.assertEqual(set(d), self.ENVELOPE)
        self.assertIn("schema 1", d["error"])
        self.assertIsInstance(d["config"], dict)
        self.assertEqual(set(d["server"]), {"now", "version", "port"})
        self.assertEqual(set(d["grading"]), {"rejected", "waiting"})


class ConfigShapeTest(VaultServerTest):
    """A settings section present but not an object must be refused with a 400 and a JSON error.

    This is the intended behavior and is expected to fail on today's code: the validator calls
    `.get()` on the non-object and the request handler dies, closing the connection.
    """

    def post_shape(self, config):
        try:
            code, d, _ = self.req("POST", "/api/config", {"config": config})
        except (http.client.RemoteDisconnected, ConnectionError, OSError) as exc:
            self.fail("POST /api/config with %r closed the connection (%s); "
                      "expected 400 with a JSON error" % (config, exc))
        self.assertEqual(code, 400, (config, d))
        self.assertIsInstance(d, dict, (config, d))
        self.assertIn("error", d, (config, d))
        self.assertTrue(d["error"], (config, d))

    def test_water_section_is_not_an_object(self):
        self.post_shape({"water": None})

    def test_goals_section_is_not_an_object(self):
        self.post_shape({"goals": "bad"})


if __name__ == "__main__":
    unittest.main()
