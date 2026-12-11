import http.client
import json
import os
import re
import shutil
import socket
import sys
import tempfile
import threading
import unittest
from datetime import datetime, timezone
from unittest import mock

HERE = os.path.dirname(os.path.abspath(__file__))
ENGINE = os.path.dirname(HERE)
APP = os.path.join(ENGINE, "app")
sys.path.insert(0, APP)

import content
import grader
import server

try:
    import live_help
except Exception:
    live_help = None

NOW = datetime(2026, 6, 1, 12, 0, 0, tzinfo=timezone.utc)
TOPIC = "spanish"
TASK = "sp-01"
QUESTION = "Why does rereading feel easy?"
STATIC_HINT = "Think about what feels easy right now, then what lasts."
GOOD_HINT = "Ask yourself what still comes back a day later, without the page."
EXPLANATION = "Rereading leaves a strong feeling and a weak memory of the words."
LESSON_MARKER = "The library holds many books and a quiet bell."
SELECTION = "a quiet bell"
LESSON_FREE_MARKER = "A page that belongs to no task."
KEY_POINT_ONE = "Rereading makes the material feel familiar, and that ease feels like learning."
KEY_POINT_TWO = "It does little for long-term memory, so the feeling of knowing misleads."

KEY_TEXT = """# Answer key: sp-01

## 1. Why does rereading feel easy?

Skill: skill-alpha

Required:
- 1a. Rereading makes the material feel familiar, and that ease feels like learning.
- 1b. It does little for long-term memory, so the feeling of knowing misleads.

Wrong answers to watch for:
- Rereading does nothing at all.

## 2. Second question

Skill: none

Required:
- 2a. A second required point.
"""

KEY_OPEN_TEXT = """# Answer key: sp-02

## 1. An open question

Skill: none

Criteria (what a good answer does, by any route):
- 1a. Names a decision and one rejected alternative.

Reference (facts the answer may draw on; the learner may know more):
- REFERENCE-MARKER the labels came from a small model.

Contradictions to watch for:
- CONTRADICTION-MARKER every label is exact.

## 2. A closed question

Skill: none

Required:
- 2a. POINT-TWO-MARKER.
"""

LESSON_HTML = """<!doctype html>
<html>
<head><title>A lesson</title></head>
<body>
<h1>Retrieval</h1>
<p>The library holds many books and a quiet bell.</p>
<p>Trying to recall an answer strengthens the memory of it.</p>
</body>
</html>
"""

FREE_PAGE = """<!doctype html>
<html>
<head><title>Free page</title></head>
<body><p>A page that belongs to no task.</p></body>
</html>
"""


def write_text(path, text):
    parent = os.path.dirname(path)
    if parent:
        os.makedirs(parent, exist_ok=True)
    with open(path, "w", encoding="utf-8") as fh:
        fh.write(text)


def write_json(path, data):
    write_text(path, json.dumps(data, indent=1))


def read_jsonl(path):
    if not os.path.exists(path):
        return []
    with open(path, encoding="utf-8") as fh:
        return [json.loads(line) for line in fh if line.strip()]


def make_graph():
    return {
        "schema": 1,
        "topic": TOPIC,
        "version": 1,
        "regions": [{"code": "A", "name": "Core"}],
        "skills": [
            {"id": "skill-alpha", "name": "Alpha", "region": "A", "can": "Show alpha.", "requires": []},
        ],
        "changes": [{"version": 1, "date": "2026-06-01", "why": "Initial."}],
    }


def make_vault(root, key=True, static=True, lesson=True, free_page=True):
    vault = os.path.join(root, "vault")
    submit = {
        "type": "answers",
        "intro": "From memory.",
        "fields": ["1. " + QUESTION, "2. Second question."],
    }
    if static:
        submit["hints"] = [STATIC_HINT, None]
    task = {
        "id": TASK,
        "kind": "lesson",
        "status": "todo",
        "label": TASK,
        "title": "Title %s" % TASK,
        "submit": submit,
    }
    if lesson:
        task["href"] = "/vault/%s/lessons/0001-retrieval.html" % TOPIC
        write_text(os.path.join(vault, TOPIC, "lessons", "0001-retrieval.html"), LESSON_HTML)
    if free_page:
        write_text(os.path.join(vault, TOPIC, "lessons", "0002-free.html"), FREE_PAGE)
    state = {"schema": 2, "topics": [{
        "id": TOPIC,
        "title": "Spanish",
        "path": TOPIC,
        "queue": [task],
    }]}
    write_json(os.path.join(vault, "_system", "state.json"), state)
    write_json(os.path.join(vault, TOPIC, "graph.json"), make_graph())
    if key:
        write_text(os.path.join(vault, "_system", "keys", TOPIC, TASK + ".md"), KEY_TEXT)
    return vault


def hint_lines(vault):
    return read_jsonl(os.path.join(vault, "_system", "hints.jsonl"))


def explain_lines(vault):
    return read_jsonl(os.path.join(vault, "_system", "explains.jsonl"))


class Fake:
    def __init__(self, hint=GOOD_HINT, gives_away=False, reason="", explanation=EXPLANATION,
                 writer_error=None):
        self.hint = hint
        self.gives_away = gives_away
        self.reason = reason
        self.explanation = explanation
        self.writer_error = writer_error
        self.calls = []

    def kinds(self):
        return [call["kind"] for call in self.calls]

    def prompts(self, kind):
        return [call["prompt"] for call in self.calls if call["kind"] == kind]

    def __call__(self, prompt, schema):
        properties = set(((schema or {}).get("properties") or {}))
        if "hint" in properties:
            kind = "hint"
        elif "gives_away" in properties:
            kind = "check"
        elif "explanation" in properties:
            kind = "explain"
        else:
            kind = "other"
        self.calls.append({"kind": kind, "prompt": prompt, "schema": schema})
        if kind == "hint":
            if self.writer_error is not None:
                raise self.writer_error
            return {"hint": self.hint}
        if kind == "check":
            return {"gives_away": self.gives_away, "reason": self.reason}
        if kind == "explain":
            return {"explanation": self.explanation}
        return {}


class SpecCase(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="edu4self-lh-")
        self.addCleanup(shutil.rmtree, self.tmp, ignore_errors=True)

    def helper(self):
        self.assertIsNotNone(live_help, "app/live_help.py is missing")
        return live_help

    def vault(self, **kwargs):
        return make_vault(tempfile.mkdtemp(dir=self.tmp), **kwargs)

    def hint(self, vault, n=1, complete=None, cfg=None):
        return self.helper().hint(vault, TOPIC, TASK, n, cfg if cfg is not None else {},
                                  complete=complete, now=NOW)

    def explain(self, vault, selection=SELECTION, complete=None, cfg=None):
        return self.helper().explain(vault, TOPIC, TASK, selection, cfg if cfg is not None else {},
                                     complete=complete, now=NOW)


class PersonalHintTest(SpecCase):
    def test_a_hint_passing_both_checks_is_personal_and_logged(self):
        vault = self.vault()
        fake = Fake()
        result = self.hint(vault, complete=fake)

        self.assertEqual(result["source"], "personal")
        self.assertEqual(result["text"], GOOD_HINT)
        self.assertEqual(fake.kinds(), ["hint", "check"])

        lines = hint_lines(vault)
        self.assertEqual(len(lines), 1)
        line = lines[0]
        self.assertRegex(line.get("id", ""), r"^h-[0-9a-f]{12}$")
        self.assertTrue(isinstance(line.get("ts"), str) and line["ts"])
        self.assertEqual(line.get("topic"), TOPIC)
        self.assertEqual(line.get("task"), TASK)
        self.assertEqual(line.get("question"), 1)
        self.assertTrue(line.get("key_hash"))
        self.assertEqual(line.get("text"), GOOD_HINT)
        self.assertEqual(line.get("source"), "personal")
        self.assertIsInstance(line.get("check"), dict)
        self.assertIs(line["check"].get("gives_away"), False)
        self.assertIsNone(line.get("rejected"))

    def test_the_writer_prompt_holds_the_lesson_and_question_but_never_the_key(self):
        vault = self.vault()
        fake = Fake()
        self.hint(vault, complete=fake)

        writer = fake.prompts("hint")[0]
        self.assertIn(LESSON_MARKER, writer)
        self.assertIn(QUESTION, writer)
        self.assertNotIn(KEY_POINT_ONE, writer)
        self.assertNotIn("Wrong answers to watch for", writer)

    def test_the_check_prompt_holds_the_key_question_and_hint_but_not_the_lesson(self):
        vault = self.vault()
        fake = Fake()
        self.hint(vault, complete=fake)

        check = fake.prompts("check")[0]
        self.assertIn(KEY_POINT_ONE, check)
        self.assertIn(QUESTION, check)
        self.assertIn(GOOD_HINT, check)
        self.assertNotIn(LESSON_MARKER, check)

    def test_a_hint_that_copies_a_key_point_is_rejected_without_a_check_call(self):
        vault = self.vault()
        fake = Fake(hint=KEY_POINT_ONE)
        result = self.hint(vault, complete=fake)

        self.assertEqual(fake.kinds(), ["hint"])
        self.assertEqual(result["source"], "static")
        self.assertEqual(result["text"], STATIC_HINT)

        line = hint_lines(vault)[-1]
        self.assertEqual(line.get("source"), "static")
        self.assertEqual(line.get("rejected"), "copies the key")
        self.assertIsNone(line.get("check"))

    def test_a_gives_away_verdict_falls_back_to_the_static_hint(self):
        vault = self.vault()
        fake = Fake(gives_away=True, reason="it names the second point")
        result = self.hint(vault, complete=fake)

        self.assertEqual(fake.kinds(), ["hint", "check"])
        self.assertEqual(result["source"], "static")
        self.assertEqual(result["text"], STATIC_HINT)

        line = hint_lines(vault)[-1]
        self.assertEqual(line.get("source"), "static")
        self.assertTrue(str(line.get("rejected", "")).startswith("gives away: "))
        self.assertIn("it names the second point", line["rejected"])

    def test_a_gives_away_verdict_without_a_static_hint_answers_none(self):
        vault = self.vault(static=False)
        fake = Fake(gives_away=True, reason="it names the second point")
        result = self.hint(vault, complete=fake)

        self.assertEqual(result["source"], "none")
        self.assertFalse(result["text"])
        self.assertEqual(hint_lines(vault)[-1].get("source"), "none")

    def test_a_repeat_request_makes_no_call(self):
        vault = self.vault()
        fake = Fake()
        first = self.hint(vault, complete=fake)
        calls = len(fake.calls)
        second = self.hint(vault, complete=fake)

        self.assertEqual(len(fake.calls), calls)
        self.assertEqual(second["source"], "personal")
        self.assertEqual(second["text"], first["text"])

    def test_after_the_key_changes_a_new_personal_hint_is_written(self):
        vault = self.vault()
        fake = Fake()
        self.hint(vault, complete=fake)
        first_hash = hint_lines(vault)[0]["key_hash"]
        calls = len(fake.calls)

        changed = KEY_TEXT.replace(
            "Rereading makes the material feel familiar, and that ease feels like learning.",
            "Rereading makes the page feel familiar, and that ease feels like knowing.")
        write_text(os.path.join(vault, "_system", "keys", TOPIC, TASK + ".md"), changed)

        result = self.hint(vault, complete=fake)
        self.assertEqual(len(fake.calls), calls + 2)
        self.assertEqual(result["source"], "personal")
        personal = [line for line in hint_lines(vault) if line.get("source") == "personal"]
        hashes = [line.get("key_hash") for line in personal]
        self.assertIn(first_hash, hashes)
        self.assertTrue(any(value and value != first_hash for value in hashes), hashes)

    def test_a_writer_exception_falls_back_to_static_without_raising(self):
        vault = self.vault()
        fake = Fake(writer_error=RuntimeError("the writer exploded"))
        result = self.hint(vault, complete=fake)

        self.assertEqual(result["source"], "static")
        self.assertEqual(result["text"], STATIC_HINT)
        line = hint_lines(vault)[-1]
        self.assertEqual(line.get("source"), "static")
        self.assertTrue(str(line.get("rejected", "")).startswith("error: "))

    def test_no_key_file_means_no_model_call(self):
        vault = self.vault(key=False)
        fake = Fake()
        result = self.hint(vault, complete=fake)

        self.assertEqual(fake.calls, [])
        self.assertEqual(result["source"], "static")
        self.assertEqual(result["text"], STATIC_HINT)


class KeySectionTest(unittest.TestCase):
    def key_section_text(self):
        helper = getattr(content, "key_section_text", None)
        self.assertTrue(callable(helper), "app/content.py has no key_section_text")
        return helper

    def test_section_n_keeps_reference_and_wrong_answer_lines(self):
        section = self.key_section_text()(KEY_OPEN_TEXT, 1)
        self.assertIsInstance(section, str)
        self.assertTrue(section.lstrip().startswith("## 1."), section)
        self.assertIn("1a.", section)
        self.assertIn("REFERENCE-MARKER", section)
        self.assertIn("CONTRADICTION-MARKER", section)
        self.assertNotIn("POINT-TWO-MARKER", section)

    def test_a_missing_section_or_no_key_answers_none(self):
        helper = self.key_section_text()
        self.assertIsNone(helper(KEY_OPEN_TEXT, 5))
        self.assertIsNone(helper(KEY_OPEN_TEXT, 0))
        self.assertIsNone(helper("", 1))
        self.assertIsNone(helper(None, 1))


class TypedUnitLessonTest(SpecCase):
    def typed_unit(self):
        return {
            "schema": 1,
            "id": TASK,
            "topic": TOPIC,
            "title": "A typed lesson",
            "steps": [
                {"kind": "explain", "heading": "First", "body": "BODY-MARKER"},
                {"kind": "worked", "prompt": "Work it", "steps": ["WORKED-ONE-MARKER", "WORKED-TWO-MARKER"]},
                {"kind": "predict", "prompt": "Guess", "reveal": "REVEAL-MARKER"},
                {"kind": "faded", "prompt": "Try", "ask": "Which?", "explain": "FADED-MARKER",
                 "check": {"type": "number", "value": 2}},
            ],
        }

    def test_lesson_text_returns_unit_step_text_for_a_typed_unit(self):
        vault = self.vault()
        write_json(os.path.join(vault, TOPIC, "units", TASK + ".json"), self.typed_unit())
        task = {"id": TASK, "unit": "%s/units/%s.json" % (TOPIC, TASK)}

        text = grader._lesson_text(vault, task)
        for marker in ("BODY-MARKER", "WORKED-ONE-MARKER", "WORKED-TWO-MARKER",
                       "REVEAL-MARKER", "FADED-MARKER"):
            self.assertIn(marker, text)
        self.assertLess(text.index("BODY-MARKER"), text.index("WORKED-ONE-MARKER"))
        self.assertLess(text.index("WORKED-ONE-MARKER"), text.index("REVEAL-MARKER"))
        self.assertLess(text.index("REVEAL-MARKER"), text.index("FADED-MARKER"))


class ExplainTest(SpecCase):
    def test_explain_returns_and_logs_with_selection_and_lesson_in_the_prompt(self):
        vault = self.vault()
        fake = Fake()
        result = self.explain(vault, complete=fake)

        self.assertEqual(result["text"], EXPLANATION)
        self.assertEqual(fake.kinds(), ["explain"])
        prompt = fake.prompts("explain")[0]
        self.assertIn(SELECTION, prompt)
        self.assertIn(LESSON_MARKER, prompt)

        lines = explain_lines(vault)
        self.assertEqual(len(lines), 1)
        line = lines[0]
        self.assertRegex(line.get("id", ""), r"^x-[0-9a-f]{12}$")
        self.assertTrue(isinstance(line.get("ts"), str) and line["ts"])
        self.assertEqual(line.get("topic"), TOPIC)
        self.assertEqual(line.get("task"), TASK)
        self.assertEqual(line.get("selection"), SELECTION)
        self.assertEqual(line.get("text"), EXPLANATION)


def free_port():
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        return sock.getsockname()[1]


class ServerTest(SpecCase):
    def setUp(self):
        super().setUp()
        self.vault_root = self.vault()
        self.port = free_port()
        self.httpd = server.make_server(self.vault_root, self.port)
        self.addCleanup(self.httpd.server_close)
        self.addCleanup(self.httpd.shutdown)
        threading.Thread(target=self.httpd.serve_forever, daemon=True).start()
        for key, value in {
            "EDU4SELF_CLAUDE": os.path.join(self.tmp, "no-claude"),
            "EDU4SELF_CODEX": os.path.join(self.tmp, "no-codex"),
            "EDU4SELF_GEMINI": os.path.join(self.tmp, "no-gemini"),
            "EDU4SELF_LLM_CONFIG": os.path.join(self.tmp, "no-llm.json"),
        }.items():
            patcher = mock.patch.dict(os.environ, {key: value})
            patcher.start()
            self.addCleanup(patcher.stop)

    def request(self, method, path, body=None):
        conn = http.client.HTTPConnection("127.0.0.1", self.port, timeout=10)
        headers = {"Host": "127.0.0.1:%d" % self.port}
        raw = None
        if body is not None:
            raw = json.dumps(body).encode("utf-8")
            headers["Content-Type"] = "application/json"
        conn.request(method, path, body=raw, headers=headers)
        response = conn.getresponse()
        data = response.read()
        conn.close()
        return response.status, data

    def post_json(self, path, body):
        status, data = self.request("POST", path, body)
        return status, json.loads(data.decode("utf-8"))

    def test_explain_rejects_a_selection_outside_two_to_a_thousand(self):
        for selection in ("", "x", "x" * 1001):
            with self.subTest(length=len(selection)):
                status, _ = self.post_json("/api/explain", {
                    "topic": TOPIC, "task": TASK, "selection": selection})
                self.assertEqual(status, 400)

    def test_explain_without_a_provider_answers_503(self):
        status, payload = self.post_json("/api/explain", {
            "topic": TOPIC, "task": TASK, "selection": "a short passage"})
        self.assertEqual(status, 503)
        self.assertTrue(payload.get("error"))

    def test_question_hint_without_a_provider_shows_the_static_hint(self):
        status, payload = self.post_json("/api/question-hint", {
            "topic": TOPIC, "task": TASK, "n": 1})
        self.assertEqual(status, 200)
        self.assertEqual(payload.get("text"), STATIC_HINT)
        self.assertEqual(payload.get("source"), "static")

    def test_question_hint_rejects_an_unknown_task_or_number(self):
        for body in (
            {"topic": TOPIC, "task": "no-such-task", "n": 1},
            {"topic": TOPIC, "task": TASK, "n": 0},
            {"topic": TOPIC, "task": TASK, "n": 99},
        ):
            with self.subTest(body=body):
                status, _ = self.post_json("/api/question-hint", body)
                self.assertEqual(status, 400)

    def test_a_served_lesson_page_carries_the_explain_script(self):
        status, body = self.request("GET", "/vault/%s/lessons/0001-retrieval.html?embed=1" % TOPIC)
        self.assertEqual(status, 200)
        self.assertIn(b"edu-explain", body)
        self.assertNotIn(b"/api/explain", body)
        self.assertRegex(body.decode("utf-8"), r'data-[a-z_-]+="%s"' % re.escape(TASK))
        self.assertRegex(body.decode("utf-8"), r'data-[a-z_-]+="%s"' % re.escape(TOPIC))

    def test_a_page_without_a_task_gets_no_explain_script(self):
        status, body = self.request("GET", "/vault/%s/lessons/0002-free.html?embed=1" % TOPIC)
        self.assertEqual(status, 200)
        self.assertIn(LESSON_FREE_MARKER.encode("utf-8"), body)
        self.assertNotIn(b"edu-explain", body)


if __name__ == "__main__":
    unittest.main()
