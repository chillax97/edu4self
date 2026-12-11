import http.server
import json
import os
import shutil
import sys
import tempfile
import threading
import unittest
from datetime import datetime, timezone

HERE = os.path.dirname(os.path.abspath(__file__))
ENGINE = os.path.dirname(HERE)
APP = os.path.join(ENGINE, "app")
sys.path.insert(0, APP)
sys.path.insert(0, HERE)

import grader
import llm
from test_grading_api import (
    ServerTestBase,
    flag_value,
    llm_env,
    missed_checklist,
    openai_reply,
    socratic_reply,
    write_json,
    write_text,
)

NOW = datetime(2026, 6, 1, 12, 0, 0, tzinfo=timezone.utc)
BASIS = r"^[0-9a-f]{40}$"

KEY_TEXT = """# Answer key: sp-01

## 1. Question one

Skill: skill-alpha

Required:
- 1a. First required point.
- 1b. Second required point.

## 2. Question two

Skill: none

Required:
- 2a. Third required point.
"""

FAKE_CLAUDE = r'''#!/usr/bin/env python3
import json
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
args = sys.argv[1:]

if "--help" in args or "-h" in args:
    print("Usage: fake-claude")
    sys.exit(0)
if args[:2] == ["auth", "status"]:
    print(json.dumps({"loggedIn": True}))
    sys.exit(0)
if "--version" in args or "-V" in args:
    print("fake-claude 1.0.0")
    sys.exit(0)

with open(os.path.join(HERE, "args.jsonl"), "a", encoding="utf-8") as fh:
    fh.write(json.dumps(args) + "\n")

try:
    with open(os.path.join(HERE, "usage.json"), encoding="utf-8") as fh:
        usage = json.load(fh)
except (OSError, ValueError):
    usage = {"fake-model": {"inputTokens": 1, "outputTokens": 1}}

try:
    with open(os.path.join(HERE, "structured.json"), encoding="utf-8") as fh:
        structured = json.load(fh)
except (OSError, ValueError):
    structured = {}

print(json.dumps({
    "type": "result",
    "session_id": "fake-session",
    "modelUsage": usage,
    "structured_output": structured,
}))
'''


def make_entry(entry_id, answer="My answer from memory."):
    return {
        "id": entry_id,
        "ts": "2026-06-01T10:00:00+00:00",
        "topic": "spanish",
        "task": "sp-01",
        "kind": "answers",
        "honor": True,
        "fields": {"1. Prompt 1": answer},
        "note": "",
        "title": "",
    }


def make_graph():
    return {
        "schema": 1,
        "topic": "spanish",
        "version": 1,
        "regions": [{"code": "A", "name": "Core"}],
        "skills": [
            {"id": "skill-alpha", "name": "Alpha", "region": "A", "can": "Show alpha.", "requires": []},
        ],
        "changes": [{"version": 1, "date": "2026-06-01", "why": "Initial."}],
    }


def make_vault(root, key_text=KEY_TEXT, entries=None):
    vault = os.path.join(root, "vault")
    state = {
        "schema": 2,
        "topics": [{
            "id": "spanish",
            "title": "Spanish",
            "path": "spanish",
            "queue": [{
                "id": "sp-01",
                "kind": "lesson",
                "status": "todo",
                "label": "sp-01",
                "title": "Title sp-01",
                "submit": {"type": "answers", "intro": "From memory.", "fields": ["1. Prompt 1"]},
            }],
        }],
    }
    write_json(os.path.join(vault, "_system", "state.json"), state)
    write_json(os.path.join(vault, "spanish", "graph.json"), make_graph())
    write_text(os.path.join(vault, "_system", "keys", "spanish", "sp-01.md"), key_text)
    lines = entries if entries is not None else [make_entry("a1")]
    write_text(os.path.join(vault, "_system", "inbox.jsonl"),
               "".join(json.dumps(entry) + "\n" for entry in lines))
    return vault


def add_attempt(vault, entry):
    path = os.path.join(vault, "_system", "inbox.jsonl")
    with open(path, "a", encoding="utf-8") as fh:
        fh.write(json.dumps(entry) + "\n")


def grade_lines(vault):
    path = os.path.join(vault, "_system", "grades.jsonl")
    with open(path, encoding="utf-8") as fh:
        return [json.loads(line) for line in fh if line.strip()]


def met_checklist():
    return {
        "title": "Graded",
        "detail": "Checked against the key.", "teach": "Here is the idea again, with an example.",
        "questions": [
            {"n": 1, "points": {"1a": True, "1b": True}, "errors": []},
            {"n": 2, "points": {"2a": True}, "errors": []},
        ],
        "follow_up": None,
    }


def unsure_checklist():
    return {
        "title": "Graded",
        "detail": "One answer needs a question.", "teach": "Here is the idea again, with an example.",
        "questions": [
            {"n": 1, "points": {"1a": True, "1b": True}, "errors": []},
            {"n": 2, "points": {"2a": False}, "errors": [], "unsure": True},
        ],
        "follow_up": {"n": 2, "point": "2a", "q": "What did you mean by that?"},
    }


def untaught_miss_checklist():
    return {
        "title": "Graded",
        "detail": "One required point is missing.",
        "teach": None,
        "questions": [
            {"n": 1, "points": {"1a": False, "1b": True}, "errors": [],
             "missing": {"1a": "You left out the first point."}},
            {"n": 2, "points": {"2a": True}, "errors": []},
        ],
        "follow_up": None,
    }


LEARNER_KEYS = {"observations", "knows"}


def recorder(data):
    calls = []

    def complete(prompt, schema):
        properties = (schema or {}).get("properties") or {}
        if "questions" not in properties and set(properties) != {"teach"}:
            return {}
        calls.append({"prompt": prompt, "schema": schema})
        return json.loads(json.dumps(data))

    complete.calls = calls
    return complete


def teach_only_recorder(checklist, teach):
    calls = []

    def complete(prompt, schema):
        properties = (schema or {}).get("properties") or {}
        if set(properties) == {"teach"}:
            calls.append({"prompt": prompt, "schema": schema})
            return {"teach": teach}
        if "questions" not in properties:
            return {}
        calls.append({"prompt": prompt, "schema": schema})
        data = json.loads(json.dumps(checklist))
        if len(calls) > 1:
            data["teach"] = teach
        return data

    complete.calls = calls
    return complete


def grade(vault, attempt_id, complete):
    return grader.grade_attempt(vault, attempt_id, {}, now=NOW, complete=complete)


def question_shape(questions):
    return [
        {
            "q": question.get("q"),
            "points": question.get("points"),
            "errors": question.get("errors"),
            "outcome": question.get("outcome"),
        }
        for question in questions
    ]


class ApiHandler(http.server.BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"

    def log_message(self, *args):
        pass

    def send_payload(self, status, payload):
        data = json.dumps(payload).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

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
        self.server.state["calls"].append({"method": "POST", "path": self.path, "body": body})
        result = {"answer": 42}
        if self.path.endswith("/messages"):
            self.send_payload(200, {
                "id": "msg_1",
                "type": "message",
                "role": "assistant",
                "model": "claude-sonnet-5-5",
                "content": [{"type": "text", "text": json.dumps(result)}],
                "stop_reason": "end_turn",
                "usage": {"input_tokens": 1, "output_tokens": 2},
            })
        else:
            self.send_payload(200, openai_reply(result))


class VaultCase(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="edu4self-cg-")
        self.addCleanup(shutil.rmtree, self.tmp, ignore_errors=True)

    def vault(self, **kwargs):
        return make_vault(tempfile.mkdtemp(dir=self.tmp), **kwargs)

    def fake_claude(self, usage=None, structured=None):
        folder = tempfile.mkdtemp(dir=self.tmp)
        path = os.path.join(folder, "fake-claude.py")
        write_text(path, FAKE_CLAUDE)
        os.chmod(path, 0o755)
        write_json(os.path.join(folder, "usage.json"),
                   usage or {"fake-model": {"inputTokens": 1, "outputTokens": 1}})
        write_json(os.path.join(folder, "structured.json"), structured or met_checklist())
        return path, folder

    def env_for(self, fake):
        return llm_env(
            EDU4SELF_CLAUDE=fake,
            EDU4SELF_CODEX=os.path.join(self.tmp, "no-codex"),
            EDU4SELF_GEMINI=os.path.join(self.tmp, "no-gemini"),
            EDU4SELF_LLM_CONFIG=os.path.join(self.tmp, "no-llm.json"),
            EDU4SELF_NO_UPDATE_CHECK="1",
        )

    def fake_args(self, folder):
        path = os.path.join(folder, "args.jsonl")
        if not os.path.isfile(path):
            return []
        with open(path, encoding="utf-8") as fh:
            return [json.loads(line) for line in fh if line.strip()]


class ReuseTest(VaultCase):
    def test_identical_answers_reuse_the_earlier_grade(self):
        vault = self.vault()
        complete = recorder(met_checklist())
        first = grade(vault, "a1", complete)["grade"]
        self.assertEqual(len(complete.calls), 1)

        add_attempt(vault, make_entry("b1"))
        second = grade(vault, "b1", complete)["grade"]

        self.assertEqual(len(complete.calls), 1)
        self.assertEqual(second["reused"], first["id"])
        self.assertEqual(second["basis"], first["basis"])
        self.assertEqual(second["passed"], first["passed"])
        self.assertEqual(second.get("follow_up"), first.get("follow_up"))
        self.assertEqual(question_shape(second["questions"]), question_shape(first["questions"]))

        stored = grade_lines(vault)[-1]
        self.assertEqual(stored["attempt"], "b1")
        self.assertEqual(stored["reused"], first["id"])
        self.assertEqual(stored["basis"], first["basis"])

    def test_reuse_keeps_the_follow_up(self):
        vault = self.vault()
        complete = recorder(unsure_checklist())
        first = grade(vault, "a1", complete)["grade"]
        self.assertIsInstance(first.get("follow_up"), dict)

        add_attempt(vault, make_entry("b1"))
        second = grade(vault, "b1", complete)["grade"]

        self.assertEqual(len(complete.calls), 1)
        self.assertEqual(second["reused"], first["id"])
        self.assertEqual(second.get("follow_up"), first.get("follow_up"))
        self.assertEqual(second["passed"], first["passed"])
        self.assertEqual(question_shape(second["questions"]), question_shape(first["questions"]))

    def test_identical_resubmission_after_an_untaught_miss_reuses_the_checklist_with_teach(self):
        vault = self.vault()
        checklist = untaught_miss_checklist()
        teach = "Here is the idea again, with an example."
        complete = teach_only_recorder(checklist, teach)

        first = grade(vault, "a1", complete)["grade"]
        self.assertIsNone(first.get("teach"))
        self.assertIs(first["passed"], False)

        add_attempt(vault, make_entry("b1"))
        second = grade(vault, "b1", complete)["grade"]

        self.assertEqual(len(complete.calls), 2)
        self.assertEqual(set(complete.calls[1]["schema"].get("properties") or {}), {"teach"})
        self.assertEqual(second["reused"], first["id"])
        self.assertEqual(second["teach"], teach)
        self.assertEqual(second["title"], first["title"])
        self.assertEqual(second["detail"], first["detail"])
        self.assertEqual(second["questions"], first["questions"])
        self.assertEqual(second["passed"], first["passed"])


class NoReuseTest(VaultCase):
    def test_the_prompt_asks_for_teach_on_a_follow_up_miss(self):
        vault = self.vault()
        complete = recorder(met_checklist())
        grade(vault, "a1", complete)

        prompt = complete.calls[0]["prompt"]
        follow_lines = [line for line in prompt.splitlines()
                        if "follow-up" in line.lower() and "teach" in line.lower()]
        self.assertTrue(follow_lines, prompt)

    def test_changed_field_calls_the_model(self):
        vault = self.vault()
        complete = recorder(met_checklist())
        first = grade(vault, "a1", complete)["grade"]

        add_attempt(vault, make_entry("b1", answer="My answer from memory!"))
        second = grade(vault, "b1", complete)["grade"]

        self.assertEqual(len(complete.calls), 2)
        self.assertIsNone(second.get("reused"))
        self.assertNotEqual(second["id"], first["id"])

    def test_changed_key_calls_the_model(self):
        vault = self.vault()
        complete = recorder(met_checklist())
        grade(vault, "a1", complete)

        write_text(
            os.path.join(vault, "_system", "keys", "spanish", "sp-01.md"),
            KEY_TEXT.replace("First required point", "First changed point"),
        )
        add_attempt(vault, make_entry("b1"))
        second = grade(vault, "b1", complete)["grade"]

        self.assertEqual(len(complete.calls), 2)
        self.assertIsNone(second.get("reused"))

    def test_earlier_grade_without_a_basis_calls_the_model(self):
        vault = self.vault()
        complete = recorder(met_checklist())
        grade(vault, "a1", complete)

        lines = grade_lines(vault)
        lines[0].pop("basis", None)
        write_text(
            os.path.join(vault, "_system", "grades.jsonl"),
            "".join(json.dumps(line) + "\n" for line in lines),
        )
        add_attempt(vault, make_entry("b1"))
        second = grade(vault, "b1", complete)["grade"]

        self.assertEqual(len(complete.calls), 2)
        self.assertIsNone(second.get("reused"))
        self.assertRegex(second["basis"], BASIS)


class BasisTest(VaultCase):
    def test_model_grade_carries_a_40_character_hex_basis(self):
        vault = self.vault()
        result = grade(vault, "a1", recorder(met_checklist()))
        self.assertRegex(result["grade"]["basis"], BASIS)
        self.assertRegex(grade_lines(vault)[-1]["basis"], BASIS)

    def test_same_key_without_work_record_gives_the_same_basis(self):
        first = grade(self.vault(), "a1", recorder(met_checklist()))["grade"]
        other = make_vault(
            tempfile.mkdtemp(dir=self.tmp),
            entries=[make_entry("a1", answer="A different answer entirely.")],
        )
        second = grade(other, "a1", recorder(met_checklist()))["grade"]

        self.assertRegex(first["basis"], BASIS)
        self.assertEqual(second["basis"], first["basis"])


class ClaudeModelTest(VaultCase):
    def test_grading_defaults_to_sonnet_without_fast_model(self):
        for config in ({"llm": {"provider": "claude"}},
                       {"llm": {"provider": "claude", "fast_model": ""}}):
            with self.subTest(config=config):
                vault = make_vault(tempfile.mkdtemp(dir=self.tmp))
                fake, folder = self.fake_claude(structured=met_checklist())
                grader.grade_attempt(vault, "a1", config, now=NOW, env=self.env_for(fake))
                calls = self.fake_args(folder)
                self.assertTrue(calls)
                for argv in calls:
                    self.assertEqual(flag_value(argv, "--model"), "sonnet")

    def test_fast_model_is_passed_to_grading(self):
        vault = make_vault(tempfile.mkdtemp(dir=self.tmp))
        fake, folder = self.fake_claude(structured=met_checklist())
        grader.grade_attempt(vault, "a1", {"llm": {"provider": "claude", "fast_model": "haiku"}},
                             now=NOW, env=self.env_for(fake))
        calls = self.fake_args(folder)
        self.assertTrue(calls)
        for argv in calls:
            self.assertEqual(flag_value(argv, "--model"), "haiku")


class SocraticModelTest(ServerTestBase):
    @classmethod
    def setUpClass(cls):
        cls.boot("edu4self-cg-socratic-")

    def set_llm(self, **values):
        code, data, _ = self.request("GET", "/api/config")
        self.assertEqual(code, 200)
        config = self.json_body(data)["config"]
        config["llm"].update(values)
        code, data, _ = self.request("POST", "/api/config", {"config": config})
        self.assertEqual(code, 200, data)

    def clear_calls(self):
        try:
            os.remove(os.path.join(self.fake_folder, "calls.jsonl"))
        except OSError:
            pass

    def graded_miss(self):
        self.use_fake_claude([
            {"object": missed_checklist()},
            {"object": socratic_reply(True)},
        ])
        attempt = self.submit_answers()
        code, payload = self.grade(attempt)
        self.assertEqual(code, 200, payload)
        self.assertIs(payload["grade"]["passed"], False)
        return attempt

    def models_used(self):
        calls = [call for call in self.fake_calls() if "--json-schema" in call.get("argv", [])]
        calls = [call for call in calls if not LEARNER_KEYS & set(
            (json.loads(flag_value(call["argv"], "--json-schema")).get("properties") or {}))]
        return [flag_value(call["argv"], "--model") for call in calls]

    def socratic(self, attempt):
        return self.request("POST", "/api/socratic", {
            "attempt": attempt,
            "message": "I think rereading helps memory.",
            "history": [],
        })

    def test_empty_fast_model_grades_and_probes_with_sonnet(self):
        self.set_llm(provider="claude", fast_model="")
        attempt = self.graded_miss()
        models = self.models_used()
        self.assertTrue(models)
        self.assertEqual(set(models), {"sonnet"})

        self.clear_calls()
        code, data, _ = self.socratic(attempt)
        self.assertEqual(code, 200, data)
        models = self.models_used()
        self.assertTrue(models)
        self.assertEqual(set(models), {"sonnet"})

    def test_fast_model_is_passed_to_grading_and_socratic(self):
        self.set_llm(provider="claude", fast_model="haiku")
        attempt = self.graded_miss()
        models = self.models_used()
        self.assertTrue(models)
        self.assertEqual(set(models), {"haiku"})

        self.clear_calls()
        code, data, _ = self.socratic(attempt)
        self.assertEqual(code, 200, data)
        models = self.models_used()
        self.assertTrue(models)
        self.assertEqual(set(models), {"haiku"})


class ModelUsageTest(VaultCase):
    SONNET_LISTED_SECOND = {
        "claude-haiku-5-5": {"inputTokens": 5, "outputTokens": 10},
        "claude-sonnet-5-5": {"inputTokens": 7, "outputTokens": 90},
    }
    HAIKU_LISTED_SECOND = {
        "claude-sonnet-5-5": {"inputTokens": 7, "outputTokens": 10},
        "claude-haiku-5-5": {"inputTokens": 5, "outputTokens": 90},
    }

    def complete(self, usage, model=None):
        fake, _ = self.fake_claude(usage=usage, structured={"answer": 42})
        kwargs = {} if model is None else {"model": model}
        data, info = llm.complete_json(
            "claude", "PROMPT", {"type": "object"}, env=self.env_for(fake), **kwargs
        )
        self.assertEqual(data, {"answer": 42})
        return info["model"]

    def test_requested_model_is_recorded_even_when_listed_second(self):
        self.assertEqual(self.complete(self.SONNET_LISTED_SECOND, model="sonnet"),
                         "claude-sonnet-5-5")

    def test_no_requested_model_is_the_one_with_most_output_tokens(self):
        for usage, expected in (
            (self.SONNET_LISTED_SECOND, "claude-sonnet-5-5"),
            (self.HAIKU_LISTED_SECOND, "claude-haiku-5-5"),
        ):
            with self.subTest(expected=expected):
                self.assertEqual(self.complete(usage), expected)


class ApiTemperatureTest(VaultCase):
    def start_api(self):
        httpd = http.server.ThreadingHTTPServer(("127.0.0.1", 0), ApiHandler)
        httpd.daemon_threads = True
        httpd.state = {"calls": []}
        thread = threading.Thread(target=httpd.serve_forever, daemon=True)
        thread.start()

        def stop():
            httpd.shutdown()
            httpd.server_close()
            thread.join(5)

        self.addCleanup(stop)
        return httpd, httpd.server_address[1]

    def api_env(self, provider):
        httpd, port = self.start_api()
        base = "http://127.0.0.1:%d" % port
        if provider == "openai":
            base += "/v1"
        path = os.path.join(self.tmp, "llm-%s.json" % provider)
        write_json(path, {
            "provider": provider,
            "api_key": "test-key",
            "base_url": base,
            "fast_model": "test-fast",
            "deep_model": "test-deep",
        })
        return httpd, llm_env(EDU4SELF_LLM_CONFIG=path)

    def test_api_requests_use_temperature_zero(self):
        for provider, suffix in (("openai", "/chat/completions"), ("anthropic", "/messages")):
            with self.subTest(provider=provider):
                httpd, env = self.api_env(provider)
                data, info = llm.complete_json("api", "PROMPT", {"type": "object"}, env=env)
                self.assertEqual(data, {"answer": 42})
                posts = [call for call in httpd.state["calls"]
                         if call["method"] == "POST" and call["path"].endswith(suffix)]
                self.assertTrue(posts, httpd.state["calls"])
                for call in posts:
                    self.assertIsInstance(call["body"], dict)
                    self.assertIn("temperature", call["body"])
                    self.assertEqual(call["body"]["temperature"], 0)


if __name__ == "__main__":
    unittest.main()
