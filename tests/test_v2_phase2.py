import datetime
import http.client
import http.server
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

import content
import progress
import server

FAKE_CLI = r'''#!/usr/bin/env python3
import json
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))


def read_plan():
    try:
        with open(os.path.join(HERE, "plan.json"), encoding="utf-8") as fh:
            plan = json.load(fh)
    except (OSError, ValueError):
        return []
    return plan if isinstance(plan, list) else []


def next_item():
    path = os.path.join(HERE, "counter.txt")
    try:
        with open(path, encoding="utf-8") as fh:
            text = fh.read().strip() or "0"
        index = int(text)
    except (OSError, ValueError):
        index = 0
    with open(path, "w", encoding="utf-8") as fh:
        fh.write(str(index + 1))
    plan = read_plan()
    if not plan:
        return {"object": {}}
    return plan[min(index, len(plan) - 1)]


def cwd_entries():
    try:
        return sorted(os.listdir(os.getcwd()))
    except OSError:
        return []


def log(record):
    with open(os.path.join(HERE, "calls.jsonl"), "a", encoding="utf-8") as fh:
        fh.write(json.dumps(record) + "\n")


def common(argv):
    if "auth" in argv:
        sys.stdout.write(json.dumps({"loggedIn": True}))
        return True
    if "--version" in argv or "-V" in argv:
        sys.stdout.write("fake-cli 1.0.0")
        return True
    if "--help" in argv or "-h" in argv:
        sys.stdout.write("Usage: fake-cli\n  auth status\n  --version")
        return True
    return False


def claude(argv, item):
    if "raw" in item:
        sys.stdout.write(item["raw"])
        return item.get("exit", 0)
    model = item.get("model", "haiku")
    envelope = {
        "type": "result",
        "session_id": item.get("session", "sess-claude-1"),
        "modelUsage": {model: {"input_tokens": 1}},
        "structured_output": item.get("object"),
    }
    sys.stdout.write(json.dumps(envelope))
    return item.get("exit", 0)


def codex(argv, item):
    out = None
    if "-o" in argv:
        position = argv.index("-o")
        if position + 1 < len(argv):
            out = argv[position + 1]
    if "--output-schema" in argv:
        position = argv.index("--output-schema")
        source = argv[position + 1] if position + 1 < len(argv) else ""
        try:
            with open(source, encoding="utf-8") as fh:
                seen = fh.read()
        except OSError:
            seen = ""
        with open(os.path.join(HERE, "schema_seen.json"), "w", encoding="utf-8") as fh:
            fh.write(seen)
    sys.stderr.write("OpenAI Codex v0.147.0\nmodel: " + item.get("model", "gpt-5.6-terra") + "\n")
    if out:
        text = item["raw"] if "raw" in item else json.dumps(item.get("object"))
        with open(out, "w", encoding="utf-8") as fh:
            fh.write(text)
    return item.get("exit", 0)


def gemini(argv, item):
    if "raw" in item:
        sys.stdout.write(item["raw"])
        return item.get("exit", 0)
    body = json.dumps(item.get("object"))
    if item.get("fence"):
        body = "```json\n" + body + "\n```"
    envelope = {"response": body, "session_id": item.get("session", "sess-gemini-1"),
                "model": item.get("model", "gemini-2.5-flash")}
    sys.stdout.write(json.dumps(envelope))
    return item.get("exit", 0)


def main():
    argv = sys.argv[1:]
    name = os.path.basename(os.path.abspath(__file__))
    is_codex = "codex" in name or "exec" in argv
    is_gemini = "gemini" in name or ("--approval-mode" in argv and "-o" in argv)
    if common(argv):
        log({"argv": argv, "cwd": os.getcwd(), "cwd_entries": cwd_entries(), "stdin": ""})
        return 0
    stdin = ""
    if is_codex:
        try:
            if not sys.stdin.isatty():
                stdin = sys.stdin.read()
        except (OSError, ValueError, AttributeError):
            stdin = ""
    log({"argv": argv, "cwd": os.getcwd(), "cwd_entries": cwd_entries(), "stdin": stdin})
    if is_codex:
        return codex(argv, next_item())
    if is_gemini:
        return gemini(argv, next_item())
    return claude(argv, next_item())


if __name__ == "__main__":
    sys.exit(main())
'''

SENTINEL = "PROMPT-SENTINEL-PHASE-TWO"
SAMPLE = {"title": "Grading", "detail": "Checked.", "questions": [], "follow_up": None}


def write_text(path, text):
    parent = os.path.dirname(path)
    if parent:
        os.makedirs(parent, exist_ok=True)
    with open(path, "w", encoding="utf-8") as fh:
        fh.write(text)


def write_json(path, data):
    write_text(path, json.dumps(data, indent=1))


def read_json(path):
    with open(path, encoding="utf-8") as fh:
        return json.load(fh)


def read_jsonl(path):
    if not os.path.isfile(path):
        return []
    with open(path, encoding="utf-8") as fh:
        return [json.loads(line) for line in fh if line.strip()]


def read_bytes(path):
    if not os.path.isfile(path):
        return b""
    with open(path, "rb") as fh:
        return fh.read()


def flag_value(argv, flag):
    if flag not in argv:
        return None
    index = argv.index(flag)
    return argv[index + 1] if index + 1 < len(argv) else None


def provider_entries(result):
    if isinstance(result, dict) and "providers" in result:
        providers = result["providers"]
    else:
        providers = result
    if isinstance(providers, dict):
        providers = list(providers.values())
    found = {}
    for entry in providers or []:
        if isinstance(entry, dict) and isinstance(entry.get("id"), str):
            found[entry["id"]] = entry
    return found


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


def run_cli(args, env, timeout=120):
    return subprocess.run(
        [sys.executable, CLI] + list(args), env=env, stdin=subprocess.DEVNULL,
        stdout=subprocess.PIPE, stderr=subprocess.PIPE, encoding="utf-8", timeout=timeout,
    )


def init_vault(tmp, port):
    env = clean_env(tmp)
    vault = os.path.join(tmp, "vault")
    result = run_cli(["init", vault, "--name", "Tester", "--port", str(port)], env)
    if result.returncode != 0:
        raise RuntimeError("init failed: " + result.stdout + result.stderr)
    return vault, env


def llm_env(**overrides):
    env = dict(os.environ)
    for name in ("EDU4SELF_CLAUDE", "EDU4SELF_CODEX", "EDU4SELF_GEMINI", "EDU4SELF_LLM_CONFIG"):
        env.pop(name, None)
    env.update(overrides)
    return env


def question(n, points, unsure=False):
    return {"n": n, "points": points, "errors": [], "unsure": unsure}


def met_checklist():
    return {
        "title": "Grading",
        "detail": "All required points are present.",
        "questions": [
            question(1, {"1a": True, "1b": True}),
            question(2, {"2a": True, "2b": True}),
            question(3, {"3a": True, "3b": True}),
        ],
        "follow_up": None,
    }


def missed_checklist(miss="1a"):
    return {
        "title": "Grading",
        "detail": "One required point is missing.",
        "questions": [
            question(1, {"1a": miss != "1a", "1b": miss != "1b"}),
            question(2, {"2a": True, "2b": True}),
            question(3, {"3a": True, "3b": True}),
        ],
        "follow_up": None,
    }


def unsure_checklist():
    return {
        "title": "Grading",
        "detail": "Section two needs one more question.",
        "questions": [
            question(1, {"1a": True, "1b": True}),
            question(2, {"2a": True, "2b": False}, unsure=True),
            question(3, {"3a": True, "3b": True}),
        ],
        "follow_up": {"n": 2, "point": "2b", "q": "What did you mean by storage strength?"},
    }


def follow_up_checklist():
    return {
        "title": "Grading",
        "detail": "The follow-up answers the point.",
        "questions": [question(2, {"2a": True, "2b": True})],
        "follow_up": None,
    }


def socratic_reply(done, text="What makes you say that?"):
    return {"probe": text, "done": done}


def openai_reply(obj):
    body = json.dumps(obj)
    return {
        "id": "chatcmpl-test",
        "object": "chat.completion",
        "choices": [{"index": 0, "message": {"role": "assistant", "content": body},
                     "finish_reason": "stop"}],
        "output_text": body,
    }


class ApiHandler(http.server.BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"

    def send_payload(self, status, payload):
        data = payload if isinstance(payload, bytes) else json.dumps(payload).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def do_GET(self):
        self.server.state["calls"].append({"method": "GET", "path": self.path, "body": None})
        self.send_payload(200, {"data": []})

    def do_POST(self):
        try:
            length = int(self.headers.get("Content-Length", "0"))
        except ValueError:
            length = 0
        raw = self.rfile.read(length) if length else b""
        try:
            body = json.loads(raw.decode("utf-8")) if raw else None
        except (ValueError, UnicodeDecodeError):
            body = None
        state = self.server.state
        state["calls"].append({"method": "POST", "path": self.path, "body": body})
        if not state["plan"]:
            return self.send_payload(500, {"error": "no planned response"})
        item = state["plan"].pop(0)
        if "raw" in item:
            return self.send_payload(item.get("status", 200), item["raw"].encode("utf-8"))
        return self.send_payload(item.get("status", 200), item.get("json", {}))

    def log_message(self, *args):
        pass


class EnvMixin:
    def set_env(self, **values):
        for key, value in values.items():
            old = os.environ.get(key)
            if old is None:
                self.addCleanup(os.environ.pop, key, None)
            else:
                self.addCleanup(os.environ.__setitem__, key, old)
            os.environ[key] = value


class TestBase(EnvMixin, unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="edu4self-v2p2-")
        self.addCleanup(shutil.rmtree, self.tmp, ignore_errors=True)

    def make_fake(self, name, plan):
        folder = tempfile.mkdtemp(prefix=name + "-", dir=self.tmp)
        path = os.path.join(folder, "fake-" + name + ".py")
        write_text(path, FAKE_CLI)
        os.chmod(path, 0o755)
        write_json(os.path.join(folder, "plan.json"), plan)
        return path

    def fake_calls(self, path):
        return read_jsonl(os.path.join(os.path.dirname(path), "calls.jsonl"))

    def completion_calls(self, path, flag):
        return [entry for entry in self.fake_calls(path) if flag in entry.get("argv", [])]

    def start_api(self, plan):
        httpd = http.server.ThreadingHTTPServer(("127.0.0.1", 0), ApiHandler)
        httpd.daemon_threads = True
        httpd.state = {"plan": list(plan), "calls": []}
        thread = threading.Thread(target=httpd.serve_forever, daemon=True)
        thread.start()

        def stop():
            httpd.shutdown()
            httpd.server_close()
            thread.join(5)

        self.addCleanup(stop)
        return httpd, httpd.server_address[1]

    def write_llm_config(self, port):
        path = os.path.join(self.tmp, "llm.json")
        write_json(path, {
            "provider": "openai",
            "api_key": "test-key",
            "base_url": "http://127.0.0.1:%d/v1" % port,
            "fast_model": "gpt-fast",
            "deep_model": "gpt-deep",
        })
        return path


class VaultServerMixin:
    @classmethod
    def start_server(cls):
        cls.port = free_port()
        cls.vault, cls.env = init_vault(cls.tmp, cls.port)
        cls.httpd = server.make_server(cls.vault, cls.port)
        cls.http_thread = threading.Thread(target=cls.httpd.serve_forever, daemon=True)
        cls.http_thread.start()
        cls.addClassCleanup(cls.http_thread.join, 5)
        cls.addClassCleanup(cls.httpd.server_close)
        cls.addClassCleanup(cls.httpd.shutdown)

    def request(self, method, path, body=None, headers=None, raw=None):
        conn = http.client.HTTPConnection("127.0.0.1", self.port, timeout=30)
        hdrs = {"Host": "127.0.0.1:%d" % self.port}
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


class ServerTestBase(VaultServerMixin, EnvMixin, unittest.TestCase):
    @classmethod
    def boot(cls, prefix):
        cls.tmp = tempfile.mkdtemp(prefix=prefix)
        cls.addClassCleanup(shutil.rmtree, cls.tmp, ignore_errors=True)
        cls.start_server()
        cls.install_fake_claude()

    @classmethod
    def install_fake_claude(cls):
        folder = os.path.join(cls.tmp, "fake-claude")
        os.makedirs(folder)
        path = os.path.join(folder, "fake-claude.py")
        write_text(path, FAKE_CLI)
        os.chmod(path, 0o755)
        cls.fake_folder = folder
        cls.fake_claude = path

    def setUp(self):
        self.use_fake_claude([])

    def use_fake_claude(self, plan):
        write_json(os.path.join(self.fake_folder, "plan.json"), plan)
        for name in ("counter.txt", "calls.jsonl", "schema_seen.json"):
            try:
                os.remove(os.path.join(self.fake_folder, name))
            except OSError:
                pass
        self.set_env(
            EDU4SELF_CLAUDE=self.fake_claude,
            EDU4SELF_CODEX=os.path.join(self.tmp, "missing-codex"),
            EDU4SELF_GEMINI=os.path.join(self.tmp, "missing-gemini"),
            EDU4SELF_LLM_CONFIG=os.path.join(self.tmp, "missing-llm.json"),
        )

    def lesson_fields(self):
        state = read_json(os.path.join(self.vault, "_system", "state.json"))
        topic = next(item for item in state["topics"] if item.get("id") == "how-learning-works")
        task = next(item for item in topic["queue"] if item.get("id") == "hlw-lesson-01")
        return {label: "Answer from memory: " + label for label in task["submit"]["fields"]}

    def submit_answers(self):
        body = {
            "topic": "how-learning-works",
            "task": "hlw-lesson-01",
            "kind": "answers",
            "fields": self.lesson_fields(),
            "confidence": "solid",
        }
        code, data, _ = self.request("POST", "/api/inbox", body)
        self.assertEqual(code, 201, data)
        return self.json_body(data)["id"]

    def submit_follow_up(self, ref):
        labels = list(self.lesson_fields())
        body = {
            "topic": "how-learning-works",
            "task": "hlw-lesson-01",
            "kind": "follow-up",
            "ref": ref,
            "fields": {labels[1]: "Testing myself works better than rereading."},
        }
        code, data, _ = self.request("POST", "/api/inbox", body)
        self.assertEqual(code, 201, data)
        return self.json_body(data)["id"]

    def grade(self, attempt):
        code, data, _ = self.request("POST", "/api/grade", {"attempt": attempt})
        return code, self.json_body(data)

    def grade_lines(self):
        return read_jsonl(os.path.join(self.vault, "_system", "grades.jsonl"))

    def fake_calls(self):
        return read_jsonl(os.path.join(self.fake_folder, "calls.jsonl"))


class LlmProviderDetectionTest(TestBase):
    def test_detect_providers_with_fake_executables(self):
        import llm
        claude = self.make_fake("claude", [])
        codex = self.make_fake("codex", [])
        gemini = self.make_fake("gemini", [])
        httpd, port = self.start_api([])
        config = self.write_llm_config(port)
        env = llm_env(EDU4SELF_CLAUDE=claude, EDU4SELF_CODEX=codex,
                      EDU4SELF_GEMINI=gemini, EDU4SELF_LLM_CONFIG=config)
        entries = provider_entries(llm.detect_providers(env=env))
        self.assertTrue({"claude", "codex", "gemini", "api"} <= set(entries))
        for name in ("claude", "codex", "gemini", "api"):
            entry = entries[name]
            for key in ("id", "installed", "logged_in", "ready", "problem", "detail"):
                self.assertIn(key, entry, name)
            self.assertEqual(entry["id"], name)
            self.assertIs(entry["installed"], True, name)

    def test_detect_providers_with_missing_paths(self):
        import llm
        env = llm_env(
            EDU4SELF_CLAUDE=os.path.join(self.tmp, "no-claude"),
            EDU4SELF_CODEX=os.path.join(self.tmp, "no-codex"),
            EDU4SELF_GEMINI=os.path.join(self.tmp, "no-gemini"),
            EDU4SELF_LLM_CONFIG=os.path.join(self.tmp, "no-llm.json"),
        )
        entries = provider_entries(llm.detect_providers(env=env))
        self.assertTrue({"claude", "codex", "gemini", "api"} <= set(entries))
        for name in ("claude", "codex", "gemini"):
            self.assertIs(entries[name]["installed"], False, name)
            self.assertEqual(entries[name]["problem"], "missing", name)
        self.assertIs(entries["api"]["installed"], False)
        for name in ("claude", "codex", "gemini"):
            for key in ("id", "installed", "logged_in", "ready", "problem", "detail"):
                self.assertIn(key, entries[name], name)


class ClaudeCompleteJsonTest(TestBase):
    def test_returns_structured_output_and_grader(self):
        import llm
        fake = self.make_fake("claude", [{"object": SAMPLE}])
        env = llm_env(EDU4SELF_CLAUDE=fake)
        data, grader = llm.complete_json("claude", SENTINEL, {"type": "object"}, model="haiku", env=env)
        self.assertEqual(data, SAMPLE)
        self.assertIsInstance(grader, dict)
        for key in ("agent", "model", "session"):
            self.assertIsInstance(grader.get(key), str, key)
            self.assertTrue(grader.get(key), key)

    def test_invocation_flags_prompt_schema_and_empty_cwd(self):
        import llm
        schema = {"type": "object", "properties": {"answer": {"type": "integer"}}}
        fake = self.make_fake("claude", [{"object": SAMPLE}])
        env = llm_env(EDU4SELF_CLAUDE=fake)
        llm.complete_json("claude", SENTINEL, schema, model="haiku", env=env)
        calls = self.completion_calls(fake, "--json-schema")
        self.assertEqual(len(calls), 1)
        argv = calls[0]["argv"]
        self.assertEqual(flag_value(argv, "-p"), SENTINEL)
        self.assertEqual(flag_value(argv, "--output-format"), "json")
        self.assertEqual(json.loads(flag_value(argv, "--json-schema")), schema)
        self.assertEqual(flag_value(argv, "--tools"), "")
        self.assertIn("--no-session-persistence", argv)
        self.assertEqual(flag_value(argv, "--setting-sources"), "")
        self.assertIn("--strict-mcp-config", argv)
        cwd = calls[0]["cwd"]
        self.assertFalse(cwd == ENGINE)
        self.assertFalse(cwd.startswith(ENGINE + os.sep))
        self.assertEqual(calls[0]["cwd_entries"], [])


class CodexCompleteJsonTest(TestBase):
    def test_returns_data_and_grader(self):
        import llm
        fake = self.make_fake("codex", [{"object": SAMPLE}])
        env = llm_env(EDU4SELF_CODEX=fake)
        data, grader = llm.complete_json("codex", SENTINEL, {"type": "object"}, env=env)
        self.assertEqual(data, SAMPLE)
        self.assertIsInstance(grader, dict)
        for key in ("agent", "model", "session"):
            self.assertTrue(grader.get(key), key)

    def test_invocation_flags_stdin_schema_and_output(self):
        import llm
        schema = {"type": "object", "properties": {"answer": {"type": "integer"}}}
        fake = self.make_fake("codex", [{"object": SAMPLE}])
        env = llm_env(EDU4SELF_CODEX=fake)
        llm.complete_json("codex", SENTINEL, schema, env=env)
        calls = self.completion_calls(fake, "exec")
        self.assertEqual(len(calls), 1)
        argv = calls[0]["argv"]
        self.assertIn("-", argv)
        self.assertEqual(flag_value(argv, "--sandbox"), "read-only")
        self.assertIn("--ephemeral", argv)
        self.assertTrue(flag_value(argv, "--output-schema"))
        self.assertTrue(flag_value(argv, "-o"))
        self.assertIn(SENTINEL, calls[0]["stdin"])
        seen = read_json(os.path.join(os.path.dirname(fake), "schema_seen.json"))
        self.assertEqual(seen, schema)


class GeminiCompleteJsonTest(TestBase):
    def test_strips_fences_and_returns_data_and_grader(self):
        import llm
        fake = self.make_fake("gemini", [{"object": SAMPLE, "fence": True}])
        env = llm_env(EDU4SELF_GEMINI=fake)
        data, grader = llm.complete_json("gemini", SENTINEL, {"type": "object"}, env=env)
        self.assertEqual(data, SAMPLE)
        self.assertIsInstance(grader, dict)
        for key in ("agent", "model", "session"):
            self.assertTrue(grader.get(key), key)

    def test_invocation_flags_and_prompt(self):
        import llm
        fake = self.make_fake("gemini", [{"object": SAMPLE}])
        env = llm_env(EDU4SELF_GEMINI=fake)
        llm.complete_json("gemini", SENTINEL, {"type": "object"}, env=env)
        calls = self.completion_calls(fake, "--approval-mode")
        self.assertEqual(len(calls), 1)
        argv = calls[0]["argv"]
        self.assertEqual(flag_value(argv, "-o"), "json")
        self.assertEqual(flag_value(argv, "--approval-mode"), "plan")
        self.assertEqual(flag_value(argv, "-p"), SENTINEL)


class ApiCompleteJsonTest(TestBase):
    def test_returns_data_and_grader(self):
        import llm
        httpd, port = self.start_api([{"json": openai_reply(SAMPLE)}])
        config = self.write_llm_config(port)
        env = llm_env(EDU4SELF_LLM_CONFIG=config)
        data, grader = llm.complete_json("api", SENTINEL, {"type": "object"}, env=env)
        self.assertEqual(data, SAMPLE)
        self.assertIsInstance(grader, dict)
        for key in ("agent", "model", "session"):
            self.assertTrue(grader.get(key), key)
        posts = [call for call in httpd.state["calls"] if call["method"] == "POST"]
        self.assertTrue(posts)
        self.assertIn(SENTINEL, json.dumps(posts[0]["body"]))


class LlmErrorTest(TestBase):
    def test_claude_malformed_json_raises(self):
        import llm
        fake = self.make_fake("claude", [{"raw": "{not json"}])
        env = llm_env(EDU4SELF_CLAUDE=fake)
        with self.assertRaises(llm.LlmError):
            llm.complete_json("claude", SENTINEL, {"type": "object"}, model="haiku", env=env)

    def test_claude_nonzero_exit_raises(self):
        import llm
        fake = self.make_fake("claude", [{"raw": "", "exit": 3}])
        env = llm_env(EDU4SELF_CLAUDE=fake)
        with self.assertRaises(llm.LlmError):
            llm.complete_json("claude", SENTINEL, {"type": "object"}, model="haiku", env=env)

    def test_codex_malformed_json_raises(self):
        import llm
        fake = self.make_fake("codex", [{"raw": "{not json"}])
        env = llm_env(EDU4SELF_CODEX=fake)
        with self.assertRaises(llm.LlmError):
            llm.complete_json("codex", SENTINEL, {"type": "object"}, env=env)

    def test_codex_nonzero_exit_raises(self):
        import llm
        fake = self.make_fake("codex", [{"raw": "{}", "exit": 3}])
        env = llm_env(EDU4SELF_CODEX=fake)
        with self.assertRaises(llm.LlmError):
            llm.complete_json("codex", SENTINEL, {"type": "object"}, env=env)

    def test_gemini_malformed_json_raises(self):
        import llm
        fake = self.make_fake("gemini", [{"raw": "not json"}])
        env = llm_env(EDU4SELF_GEMINI=fake)
        with self.assertRaises(llm.LlmError):
            llm.complete_json("gemini", SENTINEL, {"type": "object"}, env=env)

    def test_gemini_nonzero_exit_raises(self):
        import llm
        fake = self.make_fake("gemini", [{"raw": "{}", "exit": 3}])
        env = llm_env(EDU4SELF_GEMINI=fake)
        with self.assertRaises(llm.LlmError):
            llm.complete_json("gemini", SENTINEL, {"type": "object"}, env=env)

    def test_api_malformed_response_raises(self):
        import llm
        httpd, port = self.start_api([{"raw": "not json"}])
        config = self.write_llm_config(port)
        env = llm_env(EDU4SELF_LLM_CONFIG=config)
        with self.assertRaises(llm.LlmError):
            llm.complete_json("api", SENTINEL, {"type": "object"}, env=env)

    def test_api_error_status_raises(self):
        import llm
        httpd, port = self.start_api([{"status": 500, "json": {"error": "boom"}}])
        config = self.write_llm_config(port)
        env = llm_env(EDU4SELF_LLM_CONFIG=config)
        with self.assertRaises(llm.LlmError):
            llm.complete_json("api", SENTINEL, {"type": "object"}, env=env)


class GradePassTest(ServerTestBase):
    @classmethod
    def setUpClass(cls):
        cls.boot("edu4self-v2p2-pass-")

    def test_grade_returns_pass_and_records_one_line(self):
        self.use_fake_claude([{"object": met_checklist()}])
        before = len(self.grade_lines())
        attempt = self.submit_answers()
        code, payload = self.grade(attempt)
        self.assertEqual(code, 200, payload)
        self.assertIs(payload.get("ok"), True)
        self.assertIs(payload["grade"]["passed"], True)
        self.assertIn("progress", payload)
        self.assertIsInstance(payload["progress"], dict)
        lines = self.grade_lines()
        self.assertEqual(len(lines), before + 1)
        self.assertEqual(lines[-1]["type"], "grade")
        self.assertEqual(lines[-1]["attempt"], attempt)
        self.assertIs(lines[-1]["passed"], True)

    def test_grade_reaches_level_two_in_progress(self):
        self.use_fake_claude([{"object": met_checklist()}])
        attempt = self.submit_answers()
        code, payload = self.grade(attempt)
        self.assertEqual(code, 200, payload)
        code, _, _ = self.request("GET", "/api/state")
        self.assertEqual(code, 200)
        stored = read_json(os.path.join(self.vault, "_system", "progress.json"))
        skill = stored["topics"]["how-learning-works"]["skills"]["storage-vs-retrieval-strength"]
        self.assertEqual(skill["level"], 2)

    def test_second_grade_of_same_attempt_is_conflict(self):
        self.use_fake_claude([{"object": met_checklist()}])
        attempt = self.submit_answers()
        code, payload = self.grade(attempt)
        self.assertEqual(code, 200, payload)
        code, payload = self.grade(attempt)
        self.assertEqual(code, 409, payload)


class GradeMissTest(ServerTestBase):
    @classmethod
    def setUpClass(cls):
        cls.boot("edu4self-v2p2-miss-")

    def test_missed_point_fails_and_is_recorded(self):
        self.use_fake_claude([{"object": missed_checklist("1a")}])
        attempt = self.submit_answers()
        code, payload = self.grade(attempt)
        self.assertEqual(code, 200, payload)
        self.assertIs(payload.get("ok"), True)
        self.assertIs(payload["grade"]["passed"], False)
        lines = self.grade_lines()
        self.assertEqual(len(lines), 1)
        self.assertEqual(lines[0]["attempt"], attempt)
        self.assertIs(lines[0]["passed"], False)


class GradeRetryTest(ServerTestBase):
    @classmethod
    def setUpClass(cls):
        cls.boot("edu4self-v2p2-retry-")

    def test_retry_after_missing_point(self):
        bad = met_checklist()
        bad["questions"][0]["points"] = {"1a": True}
        self.use_fake_claude([{"object": bad}, {"object": met_checklist()}])
        before = len(self.grade_lines())
        attempt = self.submit_answers()
        code, payload = self.grade(attempt)
        self.assertEqual(code, 200, payload)
        self.assertIs(payload["grade"]["passed"], True)
        self.assertEqual(len(self.grade_lines()), before + 1)
        calls = [call for call in self.fake_calls() if "--json-schema" in call.get("argv", [])]
        self.assertEqual(len(calls), 2)
        retry_prompt = flag_value(calls[1]["argv"], "-p")
        self.assertIn("point ids", retry_prompt.lower())

    def test_retry_after_forbidden_field(self):
        bad = met_checklist()
        bad["passed"] = True
        self.use_fake_claude([{"object": bad}, {"object": met_checklist()}])
        before = len(self.grade_lines())
        attempt = self.submit_answers()
        code, payload = self.grade(attempt)
        self.assertEqual(code, 200, payload)
        self.assertIs(payload["grade"]["passed"], True)
        self.assertEqual(len(self.grade_lines()), before + 1)
        calls = [call for call in self.fake_calls() if "--json-schema" in call.get("argv", [])]
        self.assertEqual(len(calls), 2)
        retry_prompt = flag_value(calls[1]["argv"], "-p")
        self.assertIn("passed is not allowed", retry_prompt)

    def test_retry_after_malformed_json(self):
        self.use_fake_claude([{"raw": "{not json"}, {"object": met_checklist()}])
        before = len(self.grade_lines())
        attempt = self.submit_answers()
        code, payload = self.grade(attempt)
        self.assertEqual(code, 200, payload)
        self.assertIs(payload["grade"]["passed"], True)
        self.assertEqual(len(self.grade_lines()), before + 1)
        calls = [call for call in self.fake_calls() if "--json-schema" in call.get("argv", [])]
        self.assertEqual(len(calls), 2)


class GradeRejectTest(ServerTestBase):
    @classmethod
    def setUpClass(cls):
        cls.boot("edu4self-v2p2-reject-")

    def test_two_invalid_checklists_return_422_and_write_nothing(self):
        bad = met_checklist()
        bad["questions"][0]["points"] = {"1a": True}
        self.use_fake_claude([{"object": bad}, {"object": bad}])
        before = read_bytes(os.path.join(self.vault, "_system", "grades.jsonl"))
        attempt = self.submit_answers()
        code, payload = self.grade(attempt)
        self.assertEqual(code, 422, payload)
        self.assertIsInstance(payload.get("reasons"), list)
        self.assertTrue(payload["reasons"])
        self.assertEqual(read_bytes(os.path.join(self.vault, "_system", "grades.jsonl")), before)
        self.assertEqual(self.grade_lines(), [])


class GradeAttemptErrorsTest(ServerTestBase):
    @classmethod
    def setUpClass(cls):
        cls.boot("edu4self-v2p2-errors-")

    def test_unknown_attempt_is_404(self):
        self.use_fake_claude([{"object": met_checklist()}])
        code, payload = self.grade("does-not-exist")
        self.assertEqual(code, 404, payload)

    def test_missing_or_non_string_attempt_is_400(self):
        self.use_fake_claude([{"object": met_checklist()}])
        for body in ({}, {"attempt": 42}, {"attempt": ""}):
            code, data, _ = self.request("POST", "/api/grade", body)
            self.assertEqual(code, 400, (body, data))

    def test_withdrawn_attempt_is_409(self):
        self.use_fake_claude([{"object": met_checklist()}])
        attempt = self.submit_answers()
        code, data, _ = self.request("POST", "/api/withdraw", {"id": attempt})
        self.assertEqual(code, 200, data)
        code, payload = self.grade(attempt)
        self.assertEqual(code, 409, payload)


class GradeNoProviderTest(ServerTestBase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.mkdtemp(prefix="edu4self-v2p2-noprov-")
        cls.addClassCleanup(shutil.rmtree, cls.tmp, ignore_errors=True)
        cls.start_server()

    def setUp(self):
        self.set_env(
            EDU4SELF_CLAUDE=os.path.join(self.tmp, "no-claude"),
            EDU4SELF_CODEX=os.path.join(self.tmp, "no-codex"),
            EDU4SELF_GEMINI=os.path.join(self.tmp, "no-gemini"),
            EDU4SELF_LLM_CONFIG=os.path.join(self.tmp, "no-llm.json"),
        )

    def test_grade_without_a_ready_provider_is_503(self):
        attempt = self.submit_answers()
        code, payload = self.grade(attempt)
        self.assertEqual(code, 503, payload)


class GradeFollowUpTest(ServerTestBase):
    @classmethod
    def setUpClass(cls):
        cls.boot("edu4self-v2p2-followup-")

    def test_follow_up_question_then_reply_settles_the_attempt(self):
        self.use_fake_claude([
            {"object": unsure_checklist()},
            {"object": follow_up_checklist()},
        ])
        attempt = self.submit_answers()
        code, payload = self.grade(attempt)
        self.assertEqual(code, 200, payload)
        self.assertIs(payload["grade"]["passed"], False)
        follow_up = payload["grade"].get("follow_up")
        self.assertIsInstance(follow_up, dict)
        self.assertEqual(follow_up.get("point"), "2b")
        self.assertTrue(follow_up.get("q"))
        reply = self.submit_follow_up(attempt)
        code, payload = self.grade(reply)
        self.assertEqual(code, 200, payload)
        self.assertIs(payload["grade"]["passed"], True)
        lines = self.grade_lines()
        self.assertEqual(len(lines), 2)
        self.assertEqual(lines[0]["attempt"], attempt)
        self.assertIs(lines[0]["passed"], False)
        self.assertEqual(lines[1]["attempt"], reply)
        self.assertIs(lines[1]["passed"], True)


class SocraticTest(ServerTestBase):
    @classmethod
    def setUpClass(cls):
        cls.boot("edu4self-v2p2-socratic-")

    def missed_attempt(self, plan):
        self.use_fake_claude([{"object": missed_checklist("1a")}] + plan)
        attempt = self.submit_answers()
        code, payload = self.grade(attempt)
        self.assertEqual(code, 200, payload)
        self.assertIs(payload["grade"]["passed"], False)
        return attempt

    def socratic(self, attempt, message, history=None):
        code, data, _ = self.request("POST", "/api/socratic", {
            "attempt": attempt,
            "message": message,
            "history": history if history is not None else [],
        })
        return code, self.json_body(data)

    def test_turn_one_probes_without_recording_anything(self):
        attempt = self.missed_attempt([{"object": socratic_reply(False)}])
        grades_before = read_bytes(os.path.join(self.vault, "_system", "grades.jsonl"))
        inbox_before = read_bytes(os.path.join(self.vault, "_system", "inbox.jsonl"))
        code, payload = self.socratic(attempt, "I think rereading helps memory")
        self.assertEqual(code, 200, payload)
        self.assertIs(payload.get("ok"), True)
        self.assertIsInstance(payload.get("probe"), str)
        self.assertTrue(payload["probe"])
        self.assertEqual(payload.get("turn"), 1)
        self.assertIsInstance(payload.get("done"), bool)
        self.assertIs(payload.get("done"), False)
        self.assertEqual(read_bytes(os.path.join(self.vault, "_system", "grades.jsonl")), grades_before)
        self.assertEqual(read_bytes(os.path.join(self.vault, "_system", "inbox.jsonl")), inbox_before)

    def test_turn_two_finishes(self):
        attempt = self.missed_attempt([{"object": socratic_reply(True, "How would you test that?")}])
        history = [
            {"role": "learner", "text": "I think rereading helps memory"},
            {"role": "tutor", "text": "What makes rereading feel effective?"},
        ]
        code, payload = self.socratic(attempt, "It feels familiar", history)
        self.assertEqual(code, 200, payload)
        self.assertEqual(payload.get("turn"), 2)
        self.assertIs(payload.get("done"), True)

    def test_turn_three_is_rejected(self):
        attempt = self.missed_attempt([{"object": socratic_reply(True)}])
        history = [
            {"role": "learner", "text": "First turn"},
            {"role": "tutor", "text": "A question"},
            {"role": "learner", "text": "Second turn"},
        ]
        code, payload = self.socratic(attempt, "A third message", history)
        self.assertEqual(code, 400, payload)

    def test_unknown_attempt_is_404(self):
        self.use_fake_claude([])
        code, payload = self.socratic("does-not-exist", "A message")
        self.assertEqual(code, 404, payload)

    def test_empty_message_is_400(self):
        attempt = self.missed_attempt([])
        code, payload = self.socratic(attempt, "")
        self.assertEqual(code, 400, payload)


class ProviderRoutesTest(ServerTestBase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.mkdtemp(prefix="edu4self-v2p2-routes-")
        cls.addClassCleanup(shutil.rmtree, cls.tmp, ignore_errors=True)
        cls.start_server()

    def setUp(self):
        self.set_env(
            EDU4SELF_CLAUDE=os.path.join(self.tmp, "no-claude"),
            EDU4SELF_CODEX=os.path.join(self.tmp, "no-codex"),
            EDU4SELF_GEMINI=os.path.join(self.tmp, "no-gemini"),
            EDU4SELF_LLM_CONFIG=os.path.join(self.tmp, "no-llm.json"),
        )

    def config(self):
        code, data, _ = self.request("GET", "/api/config")
        self.assertEqual(code, 200)
        return self.json_body(data)

    def test_providers_lists_every_provider(self):
        code, data, _ = self.request("GET", "/api/providers")
        self.assertEqual(code, 200)
        payload = self.json_body(data)
        self.assertIsInstance(payload.get("providers"), list)
        ids = {entry.get("id") for entry in payload["providers"] if isinstance(entry, dict)}
        self.assertTrue({"claude", "codex", "gemini", "api"} <= ids)
        self.assertIn("active", payload)
        self.assertIn("configured", payload)

    def test_config_has_llm_defaults(self):
        code, data, _ = self.request("POST", "/api/config", {"reset": True})
        self.assertEqual(code, 200, data)
        payload = self.config()
        expected = {"provider": "auto", "fast_model": "", "deep_model": ""}
        self.assertEqual(payload["config"]["llm"], expected)
        self.assertEqual(payload["defaults"]["llm"], expected)

    def test_config_accepts_each_known_provider(self):
        for provider in ("auto", "claude", "codex", "gemini", "api"):
            payload = self.config()
            config = payload["config"]
            config["llm"]["provider"] = provider
            code, data, _ = self.request("POST", "/api/config", {"config": config})
            self.assertEqual(code, 200, (provider, data))
            self.assertEqual(self.json_body(data)["config"]["llm"]["provider"], provider)
            self.assertEqual(self.config()["config"]["llm"]["provider"], provider)

    def test_config_rejects_unknown_provider(self):
        before = self.config()["config"]["llm"]["provider"]
        payload = self.config()
        config = payload["config"]
        config["llm"]["provider"] = "bogus"
        code, data, _ = self.request("POST", "/api/config", {"config": config})
        self.assertEqual(code, 400, data)
        self.assertEqual(self.config()["config"]["llm"]["provider"], before)

    def test_author_and_claude_report_status(self):
        for route in ("/api/author", "/api/claude"):
            code, data, _ = self.request("GET", route)
            self.assertEqual(code, 200, route)
            payload = self.json_body(data)
            for key in ("available", "busy", "events", "next"):
                self.assertIn(key, payload, (route, key))
            self.assertIsInstance(payload["events"], list)
            self.assertIsInstance(payload["next"], int)


class PickRecallTest(unittest.TestCase):
    def fixture(self):
        graph = content.parse_graph({
            "schema": 1,
            "topic": "spanish",
            "version": 1,
            "regions": [{"code": "A", "name": "Core"}],
            "skills": [
                {"id": "skill-a", "name": "Alpha", "region": "A", "can": "Do alpha.", "requires": []},
                {"id": "skill-b", "name": "Beta", "region": "A", "can": "Do beta.", "requires": []},
            ],
        })

        def key(skill):
            text = "## 1. Question\n\nSkill: " + skill + "\n\nRequired:\n- 1a. A point.\n"
            return content.parse_key(text)

        topic = content.TopicContent(graph, {"t1": key("skill-a"), "t2": key("skill-b")})
        content_map = {"spanish": topic}
        state = {
            "schema": 2,
            "topics": [{
                "id": "spanish",
                "path": "spanish",
                "queue": [{"id": "t1", "status": "done"}, {"id": "t2", "status": "done"}],
            }],
            "recall": [
                {"id": "recall-a", "q": "What is alpha?", "from": "t1", "key": "t1#1",
                 "added": "2026-11-01T10:00:00+00:00"},
                {"id": "recall-b", "q": "What is beta?", "from": "t2", "key": "t2#1",
                 "added": "2026-11-01T10:00:00+00:00"},
            ],
        }
        projection = {
            "recall_due": [
                {"topic": "spanish", "skill": "skill-b", "due": "2026-11-10"},
                {"topic": "spanish", "skill": "skill-a", "due": "2026-11-20"},
            ],
            "topics": {
                "spanish": {
                    "skills": {
                        "skill-a": {"due": "2026-11-20", "level": 2},
                        "skill-b": {"due": "2026-11-10", "level": 2},
                    }
                }
            },
        }
        now = datetime.datetime(2026, 11, 25, 12, 0).astimezone()
        return state, content_map, projection, now

    def test_projection_orders_the_most_overdue_skill_first(self):
        state, content_map, projection, now = self.fixture()
        result = progress.pick_recall(state, [], [], [], now, projection=projection, content_map=content_map)
        asked = result["questions"]
        self.assertEqual(len(asked), 2)
        self.assertEqual([item.get("id") for item in asked], ["recall-b", "recall-a"])
        self.assertEqual([item.get("skill") for item in asked], ["skill-b", "skill-a"])
        self.assertEqual([item.get("due") for item in asked], ["2026-11-10", "2026-11-20"])

    def test_without_projection_keeps_the_age_based_order(self):
        state, content_map, projection, now = self.fixture()
        result = progress.pick_recall(state, [], [], [], now)
        asked = result["questions"]
        self.assertEqual([item.get("id") for item in asked], ["recall-a", "recall-b"])
        for item in asked:
            self.assertNotIn("skill", item)
            self.assertNotIn("due", item)


if __name__ == "__main__":
    unittest.main()
