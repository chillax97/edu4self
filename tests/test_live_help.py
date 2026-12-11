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
from unittest import mock

HERE = os.path.dirname(os.path.abspath(__file__))
ENGINE = os.path.dirname(HERE)
APP = os.path.join(ENGINE, "app")
sys.path.insert(0, APP)
sys.path.insert(0, HERE)

import content  # noqa: E402
import grader  # noqa: E402
import live_help  # noqa: E402
import server  # noqa: E402
import state_view  # noqa: E402
import vault_pages  # noqa: E402
from test_answer_reuse_spec import make_vault, write_json, write_text  # noqa: E402

KEY_TEXT = """# Answer key: sp-01

## 1. Question one

Skill: skill-alpha

Required:
- 1a. Retrieval strength is how easily something comes to mind right now.
- 1b. Storage strength is how deeply it is learned and how well it survives time.

Wrong answers to watch for:
- The two strengths are the same: they move apart over time.

Not required:
- The names of the researchers.

## 2. Question two

Skill: none

Required:
- 2a. Rereading raises retrieval strength and barely moves storage strength.
"""

STATIC_HINT = "Ask yourself which strength fades after a week."
PERSONAL_HINT = "Notice what feels easy now and what survives a week."
LESSON_SENTENCE = "A memory has two strengths that move apart over time."


def free_port():
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


def read_jsonl(path):
    try:
        with open(path, encoding="utf-8") as fh:
            return [json.loads(line) for line in fh if line.strip()]
    except OSError:
        return []


class Fake(object):
    def __init__(self, hint=PERSONAL_HINT, verdict=None, explanation="It means the idea in plain words.",
                 error=None, bad_explanations=0):
        self.hint = hint
        self.verdict = verdict if verdict is not None else {"gives_away": False, "reason": ""}
        self.explanation = explanation
        self.error = error
        self.bad_explanations = bad_explanations
        self.calls = []

    def __call__(self, prompt, schema):
        properties = (schema or {}).get("properties") or {}
        self.calls.append({"prompt": prompt, "schema": schema})
        if self.error is not None:
            raise self.error
        if "hint" in properties:
            return {"hint": self.hint}
        if "gives_away" in properties:
            return dict(self.verdict)
        if self.bad_explanations > 0:
            self.bad_explanations -= 1
            return {"explanation": ""}
        return {"explanation": self.explanation}

    def prompts(self):
        return [call["prompt"] for call in self.calls]


def hint_calls(fake):
    return [call for call in fake.calls if "hint" in (call["schema"].get("properties") or {})]


def check_calls(fake):
    return [call for call in fake.calls if "gives_away" in (call["schema"].get("properties") or {})]


def explain_calls(fake):
    return [call for call in fake.calls if "explanation" in (call["schema"].get("properties") or {})]


class VaultCase(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="edu4self-live-help-")
        self.addCleanup(shutil.rmtree, self.tmp, ignore_errors=True)
        self.vault = make_vault(tempfile.mkdtemp(dir=self.tmp))
        self.key_path = os.path.join(self.vault, "_system", "keys", "spanish", "sp-01.md")
        self.write_key(KEY_TEXT)
        self.write_state()

    def write_key(self, text):
        write_text(self.key_path, text)

    def state(self):
        with open(os.path.join(self.vault, "_system", "state.json"), encoding="utf-8") as fh:
            return json.load(fh)

    def write_state(self, hints=None, href=None, unit=None):
        state = self.state()
        task = state["topics"][0]["queue"][0]
        if hints is not None:
            task["submit"]["hints"] = list(hints)
        if href is not None:
            task["href"] = href
        if unit is not None:
            task["unit"] = unit
        write_json(os.path.join(self.vault, "_system", "state.json"), state)

    def give_lesson(self):
        self.write_state(href="/vault/spanish/lessons/one.html")
        write_text(os.path.join(self.vault, "spanish", "lessons", "one.html"),
                   "<html><body><p>%s</p></body></html>" % LESSON_SENTENCE)
        return LESSON_SENTENCE

    def give_profile(self):
        write_json(os.path.join(self.vault, "_system", "profile.json"), {
            "updated": "2026-06-01T11:00:00+00:00",
            "knows": [{"id": "p-1", "skill_id": "skill-alpha", "text": "You can name retrieval strength.",
                       "evidence_ids": ["obs-1"]}],
            "misconceptions": [{"id": "p-2", "skill_id": "skill-alpha",
                                "text": "You treat familiarity as learning.", "evidence_ids": ["obs-2"]}],
            "habits": [{"id": "p-3", "skill_id": None, "text": "You study late at night.",
                        "evidence_ids": ["obs-3"]}],
            "resolved": [],
        })

    def hints_log(self):
        return read_jsonl(os.path.join(self.vault, "_system", "hints.jsonl"))

    def explains_log(self):
        return read_jsonl(os.path.join(self.vault, "_system", "explains.jsonl"))


class HintTest(VaultCase):
    def test_a_hint_that_passes_both_checks_is_personal_and_logged(self):
        self.give_profile()
        fake = Fake()
        result = live_help.hint(self.vault, "spanish", "sp-01", 1, {}, complete=fake)

        self.assertEqual(result, {"text": PERSONAL_HINT, "source": "personal"})
        self.assertEqual(len(hint_calls(fake)), 1)
        self.assertEqual(len(check_calls(fake)), 1)
        writer = hint_calls(fake)[0]["prompt"]
        self.assertIn("You can name retrieval strength.", writer)
        self.assertIn("You treat familiarity as learning.", writer)
        logged = self.hints_log()
        self.assertEqual(len(logged), 1)
        line = logged[0]
        self.assertRegex(line["id"], r"^h-[0-9a-f]{12}$")
        self.assertEqual((line["topic"], line["task"], line["question"]), ("spanish", "sp-01", 1))
        self.assertEqual((line["text"], line["source"]), (PERSONAL_HINT, "personal"))
        self.assertEqual(line["check"], {"gives_away": False, "reason": ""})
        self.assertIsNone(line["rejected"])
        self.assertRegex(line["key_hash"], r"^[0-9a-f]{64}$")

    def test_a_hint_that_copies_a_key_point_is_rejected_with_no_check_call(self):
        self.write_state(hints=[STATIC_HINT])
        fake = Fake(hint="Retrieval strength is how easily something comes to mind right now.")
        result = live_help.hint(self.vault, "spanish", "sp-01", 1, {}, complete=fake)

        self.assertEqual(result, {"text": STATIC_HINT, "source": "static"})
        self.assertEqual(len(hint_calls(fake)), 1)
        self.assertEqual(check_calls(fake), [])
        line = self.hints_log()[-1]
        self.assertEqual(line["source"], "static")
        self.assertEqual(line["rejected"], "copies the key")
        self.assertIsNone(line["check"])

    def test_a_gives_away_verdict_falls_back_to_the_static_hint(self):
        self.write_state(hints=[STATIC_HINT])
        fake = Fake(verdict={"gives_away": True, "reason": "it names the difference outright"})
        result = live_help.hint(self.vault, "spanish", "sp-01", 1, {}, complete=fake)

        self.assertEqual(result, {"text": STATIC_HINT, "source": "static"})
        line = self.hints_log()[-1]
        self.assertEqual(line["rejected"], "gives away: it names the difference outright")
        self.assertEqual(line["check"], {"gives_away": True, "reason": "it names the difference outright"})

    def test_a_gives_away_verdict_without_a_static_hint_is_none(self):
        fake = Fake(verdict={"gives_away": True, "reason": "it gives the answer"})
        result = live_help.hint(self.vault, "spanish", "sp-01", 1, {}, complete=fake)

        self.assertEqual(result, {"text": "", "source": "none"})
        self.assertEqual(self.hints_log()[-1]["source"], "none")

    def test_the_writer_prompt_never_contains_the_key(self):
        self.give_lesson()
        fake = Fake()
        live_help.hint(self.vault, "spanish", "sp-01", 1, {}, complete=fake)

        writer = hint_calls(fake)[0]["prompt"]
        self.assertNotIn("Required:", writer)
        self.assertNotIn("Retrieval strength is how easily something comes to mind right now.", writer)
        self.assertNotIn("Answer key", writer)
        self.assertIn(LESSON_SENTENCE, writer)

    def test_the_check_prompt_has_the_key_question_and_hint_but_not_the_lesson(self):
        self.give_lesson()
        fake = Fake()
        live_help.hint(self.vault, "spanish", "sp-01", 1, {}, complete=fake)

        check = check_calls(fake)[0]["prompt"]
        self.assertIn("Retrieval strength is how easily something comes to mind right now.", check)
        self.assertIn("Question 1", check)
        self.assertIn("1. Prompt 1", check)
        self.assertIn(PERSONAL_HINT, check)
        self.assertNotIn(LESSON_SENTENCE, check)

    def test_a_repeat_request_makes_no_call(self):
        fake = Fake()
        first = live_help.hint(self.vault, "spanish", "sp-01", 1, {}, complete=fake)
        calls = len(fake.calls)
        second = live_help.hint(self.vault, "spanish", "sp-01", 1, {}, complete=fake)

        self.assertEqual(first["source"], "personal")
        self.assertEqual(second, {"text": PERSONAL_HINT, "source": "personal"})
        self.assertEqual(len(fake.calls), calls)

    def test_after_the_key_changes_a_new_hint_is_written(self):
        fake = Fake()
        live_help.hint(self.vault, "spanish", "sp-01", 1, {}, complete=fake)
        calls = len(fake.calls)
        self.write_key(KEY_TEXT.replace("- 1b. Storage strength",
                                        "- 1b. Storage strength, the deeper and slower kind,"))
        result = live_help.hint(self.vault, "spanish", "sp-01", 1, {}, complete=fake)

        self.assertEqual(result["source"], "personal")
        self.assertEqual(len(fake.calls), calls + 2)
        self.assertNotEqual(self.hints_log()[0]["key_hash"], self.hints_log()[-1]["key_hash"])

    def test_a_writer_exception_falls_back_without_raising(self):
        self.write_state(hints=[STATIC_HINT])
        fake = Fake(error=RuntimeError("the model exploded"))
        result = live_help.hint(self.vault, "spanish", "sp-01", 1, {}, complete=fake)

        self.assertEqual(result, {"text": STATIC_HINT, "source": "static"})
        self.assertTrue(self.hints_log()[-1]["rejected"].startswith("error:"))

    def test_a_too_long_hint_is_rejected(self):
        fake = Fake(hint="a" * 301)
        result = live_help.hint(self.vault, "spanish", "sp-01", 1, {}, complete=fake)

        self.assertEqual(result, {"text": "", "source": "none"})
        self.assertEqual(self.hints_log()[-1]["rejected"], "too long")
        self.assertEqual(check_calls(fake), [])

    def test_no_key_file_means_no_model_call(self):
        os.remove(self.key_path)
        self.write_state(hints=[STATIC_HINT])
        fake = Fake()
        result = live_help.hint(self.vault, "spanish", "sp-01", 1, {}, complete=fake)

        self.assertEqual(result, {"text": STATIC_HINT, "source": "static"})
        self.assertEqual(fake.calls, [])

    def test_a_typed_unit_takes_its_hint_and_label_from_the_unit(self):
        unit = {
            "schema": 1, "id": "sp-01", "topic": "spanish", "title": "Unit",
            "steps": [{"kind": "produce", "closed_book": True, "questions": [
                {"n": 1, "prompt": "What is the first strength?", "hint": "Think of right now."},
            ]}],
        }
        write_json(os.path.join(self.vault, "spanish", "units", "sp-01.json"), unit)
        self.write_state(hints=[STATIC_HINT], unit="spanish/units/sp-01.json")
        fake = Fake(error=RuntimeError("no call wanted"))
        result = live_help.hint(self.vault, "spanish", "sp-01", 1, {}, complete=fake)

        self.assertEqual(result, {"text": "Think of right now.", "source": "static"})
        self.assertIn("What is the first strength?", fake.prompts()[0])


class LessonTextTest(VaultCase):
    def test_lesson_text_returns_the_unit_step_text(self):
        unit = {
            "schema": 1, "id": "sp-01", "topic": "spanish", "title": "Unit",
            "steps": [
                {"kind": "predict", "prompt": "Guess.", "reveal": "The reveal sentence."},
                {"kind": "explain", "heading": "Heading", "body": "The explain body."},
                {"kind": "worked", "prompt": "Try it.", "steps": ["First worked line.", "Second worked line."]},
                {"kind": "faded", "prompt": "Partly done.", "ask": "Finish it.", "explain": "The faded explanation.",
                 "check": {"type": "mcq", "options": ["A", "B"], "answer": 0}},
                {"kind": "produce", "closed_book": True, "questions": [{"n": 1, "prompt": "Say it."}]},
            ],
        }
        rel = "spanish/units/sp-01.json"
        write_json(os.path.join(self.vault, rel), unit)
        task = {"id": "sp-01", "unit": rel, "href": "/vault/spanish/lessons/one.html"}

        text = grader._lesson_text(self.vault, task)

        self.assertIn("The reveal sentence.", text)
        self.assertIn("The explain body.", text)
        self.assertIn("First worked line.\nSecond worked line.", text)
        self.assertIn("The faded explanation.", text)
        self.assertNotIn("closed_book", text)
        order = [text.index(part) for part in
                 ("The reveal sentence.", "The explain body.", "First worked line.", "The faded explanation.")]
        self.assertEqual(order, sorted(order))


class KeySectionTest(unittest.TestCase):
    def test_a_section_keeps_its_reference_and_wrong_answer_lines(self):
        section = content.key_section_text(KEY_TEXT, 1)
        self.assertIn("## 1. Question one", section)
        self.assertIn("Retrieval strength is how easily something comes to mind right now.", section)
        self.assertIn("Wrong answers to watch for", section)
        self.assertIn("The two strengths are the same", section)
        self.assertIn("Not required", section)
        self.assertNotIn("## 2.", section)
        second = content.key_section_text(KEY_TEXT, 2)
        self.assertIn("2a. Rereading raises", second)
        self.assertNotIn("## 1.", second)

    def test_a_missing_section_or_key_is_none(self):
        self.assertIsNone(content.key_section_text(KEY_TEXT, 9))
        self.assertIsNone(content.key_section_text("", 1))
        self.assertIsNone(content.key_section_text(None, 1))

    def test_points_are_only_the_point_lines(self):
        points = content.key_points_text(KEY_TEXT, 1)
        self.assertIn("1a. Retrieval strength is how easily", points)
        self.assertIn("1b. Storage strength is how deeply", points)
        self.assertNotIn("Wrong answers", points)
        self.assertNotIn("The two strengths are the same", points)


class ExplainTest(VaultCase):
    def test_explain_returns_its_text_and_logs_it(self):
        lesson = self.give_lesson()
        fake = Fake(explanation="It says a memory has two kinds of strength.")
        result = live_help.explain(self.vault, "spanish", "sp-01", LESSON_SENTENCE, {}, complete=fake)

        self.assertEqual(result, {"text": "It says a memory has two kinds of strength."})
        prompt = explain_calls(fake)[0]["prompt"]
        self.assertIn(LESSON_SENTENCE, prompt)
        self.assertIn(lesson, prompt)
        logged = self.explains_log()
        self.assertEqual(len(logged), 1)
        self.assertRegex(logged[0]["id"], r"^x-[0-9a-f]{12}$")
        self.assertEqual(logged[0]["selection"], LESSON_SENTENCE)
        self.assertEqual(logged[0]["text"], "It says a memory has two kinds of strength.")

    def test_explain_retries_once_then_raises(self):
        fake = Fake(bad_explanations=2)
        with self.assertRaises(live_help.LiveHelpError) as ctx:
            live_help.explain(self.vault, "spanish", "sp-01", "Some selected text", {}, complete=fake)

        self.assertEqual(ctx.exception.code, 502)
        self.assertEqual(len(explain_calls(fake)), 2)
        self.assertEqual(self.explains_log(), [])

    def test_a_selection_out_of_range_is_a_400(self):
        fake = Fake()
        for bad in ("", "x", "y" * 1001):
            with self.assertRaises(live_help.LiveHelpError) as ctx:
                live_help.explain(self.vault, "spanish", "sp-01", bad, {}, complete=fake)
            self.assertEqual(ctx.exception.code, 400)
        self.assertEqual(fake.calls, [])

    def test_no_provider_is_a_503(self):
        with mock.patch.dict(os.environ, {
                "EDU4SELF_CLAUDE": os.path.join(self.tmp, "no-claude"),
                "EDU4SELF_CODEX": os.path.join(self.tmp, "no-codex"),
                "EDU4SELF_GEMINI": os.path.join(self.tmp, "no-gemini"),
                "EDU4SELF_LLM_CONFIG": os.path.join(self.tmp, "no-llm.json")}):
            with self.assertRaises(live_help.LiveHelpError) as ctx:
                live_help.explain(self.vault, "spanish", "sp-01", "Some selected text", {})
            self.assertEqual(ctx.exception.code, 503)
            self.assertEqual(str(ctx.exception), live_help.NO_PROVIDER)


class ServerTest(VaultCase):
    def setUp(self):
        super(ServerTest, self).setUp()
        self.give_lesson()
        self.write_state(hints=[STATIC_HINT])
        write_text(os.path.join(self.vault, "spanish", "Home.md"), "# Notes\n")
        self.port = free_port()
        self.httpd = server.make_server(self.vault, self.port)
        threading.Thread(target=self.httpd.serve_forever, daemon=True).start()
        self.addCleanup(self.httpd.server_close)
        self.addCleanup(self.httpd.shutdown)
        patcher = mock.patch.dict(os.environ, {
            "EDU4SELF_CLAUDE": os.path.join(self.tmp, "no-claude"),
            "EDU4SELF_CODEX": os.path.join(self.tmp, "no-codex"),
            "EDU4SELF_GEMINI": os.path.join(self.tmp, "no-gemini"),
            "EDU4SELF_LLM_CONFIG": os.path.join(self.tmp, "no-llm.json"),
        })
        patcher.start()
        self.addCleanup(patcher.stop)

    def request(self, method, path, body=None, origin=None):
        conn = http.client.HTTPConnection("127.0.0.1", self.port, timeout=10)
        headers = {"Host": "127.0.0.1:%d" % self.port}
        if origin is not None:
            headers["Origin"] = origin
        raw = None
        if body is not None:
            raw = json.dumps(body).encode()
            headers["Content-Type"] = "application/json"
        conn.request(method, path, body=raw, headers=headers)
        response = conn.getresponse()
        data = response.read()
        conn.close()
        try:
            return response.status, json.loads(data), response
        except ValueError:
            return response.status, data, response

    def test_the_hint_route_answers_with_the_static_hint_and_no_provider(self):
        code, data, _ = self.request("POST", "/api/question-hint",
                                     {"topic": "spanish", "task": "sp-01", "n": 1})
        self.assertEqual(code, 200, data)
        self.assertEqual(data, {"text": STATIC_HINT, "source": "static"})

    def test_an_invalid_task_or_number_is_a_400(self):
        code, _, _ = self.request("POST", "/api/question-hint", {"topic": "spanish", "task": "sp-01", "n": 0})
        self.assertEqual(code, 400)
        code, _, _ = self.request("POST", "/api/question-hint", {"topic": "spanish", "task": "nope", "n": 1})
        self.assertEqual(code, 400)

    def test_a_short_or_absent_selection_is_a_400(self):
        code, data, _ = self.request("POST", "/api/explain",
                                     {"topic": "spanish", "task": "sp-01", "selection": "x"})
        self.assertEqual(code, 400, data)
        code, _, _ = self.request("POST", "/api/explain", {"topic": "spanish", "task": "sp-01"})
        self.assertEqual(code, 400)

    def test_explain_without_a_provider_is_a_503(self):
        code, data, _ = self.request("POST", "/api/explain",
                                     {"topic": "spanish", "task": "sp-01", "selection": "A selected passage."})
        self.assertEqual(code, 503, data)
        self.assertEqual(data["error"], live_help.NO_PROVIDER)

    def test_the_lesson_page_gets_the_explain_script_and_a_plain_page_does_not(self):
        code, body, _ = self.request("GET", "/vault/spanish/lessons/one.html")
        self.assertEqual(code, 200)
        page = body.decode("utf-8")
        self.assertIn("data-edu-explain", page)
        self.assertIn('data-task="sp-01"', page)
        self.assertIn('data-topic="spanish"', page)
        self.assertRegex(page, r'data-token="[0-9a-f]{32}"')
        self.assertIn("data-edu-back", page)

        code, body, _ = self.request("GET", "/vault/spanish/Home.md")
        self.assertEqual(code, 200)
        self.assertNotIn("data-edu-explain", body.decode("utf-8"))

    def test_a_sandboxed_page_needs_the_token_its_lesson_gave_it(self):
        code, body, _ = self.request("GET", "/vault/spanish/lessons/one.html")
        token = re.search(r'data-token="([0-9a-f]{32})"', body.decode("utf-8")).group(1)
        selection = {"topic": "spanish", "task": "sp-01", "selection": "A selected passage."}

        code, data, response = self.request("POST", "/api/explain", selection, origin="null")
        self.assertEqual(code, 403, data)

        code, data, response = self.request("POST", "/api/explain", dict(selection, token=token), origin="null")
        self.assertEqual(code, 503, data)
        self.assertEqual(response.getheader("Access-Control-Allow-Origin"), "null")

    def test_the_explain_preflight_is_answered(self):
        code, _, response = self.request("OPTIONS", "/api/explain", origin="null")
        self.assertEqual(code, 204)
        self.assertEqual(response.getheader("Access-Control-Allow-Origin"), "null")
        self.assertIn("POST", response.getheader("Access-Control-Allow-Methods"))


class PageScriptTest(unittest.TestCase):
    def test_with_explain_needs_a_task_and_a_token(self):
        page = b"<html><body><p>x</p></body></html>"
        self.assertIs(vault_pages.with_explain(page, None, "spanish", "tok"), page)
        self.assertIs(vault_pages.with_explain(page, "sp-01", "spanish", ""), page)
        self.assertIn(b"data-edu-explain", vault_pages.with_explain(page, "sp-01", "spanish", "tok"))


if __name__ == "__main__":
    unittest.main()
