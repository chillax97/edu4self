import json
import os
import shutil
import sys
import tempfile
import threading
import time
import unittest
from datetime import datetime, timezone
from unittest import mock

HERE = os.path.dirname(os.path.abspath(__file__))
ENGINE = os.path.dirname(HERE)
APP = os.path.join(ENGINE, "app")
sys.path.insert(0, APP)
sys.path.insert(0, HERE)

import evidence
import grader
import llm
from test_grading_api import ServerTestBase, TestBase, llm_env

NOW = datetime(2026, 6, 1, 12, 0, 0, tzinfo=timezone.utc)
FIELDS = ["1. Prompt 1", "2. Prompt 2", "3. Prompt 3"]

KEY_TEXT = """# Answer key: sp-01

## 1. Question one

Skill: none

Required:
- 1a. First required point.

## 2. Question two

Skill: none

Required:
- 2a. Second required point.

## 3. Question three

Skill: none

Required:
- 3a. Third required point.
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
    if not os.path.isfile(path):
        return []
    with open(path, encoding="utf-8") as fh:
        return [json.loads(line) for line in fh if line.strip()]


def make_entry(entry_id, task="sp-01", kind="answers", tag=None, ref=None, fields=None):
    if fields is None:
        tag = tag or "shared"
        fields = {
            FIELDS[0]: tag + " answer one.",
            FIELDS[1]: tag + " answer two.",
            FIELDS[2]: tag + " answer three.",
        }
    entry = {
        "id": entry_id,
        "ts": "2026-06-01T10:00:00+00:00",
        "topic": "spanish",
        "task": task,
        "kind": kind,
        "honor": True,
        "fields": fields,
        "note": "",
        "title": "",
    }
    if ref is not None:
        entry["ref"] = ref
    return entry


def make_graph():
    return {
        "schema": 1,
        "topic": "spanish",
        "version": 1,
        "regions": [{"code": "A", "name": "Core"}],
        "skills": [],
        "changes": [{"version": 1, "date": "2026-06-01", "why": "Initial."}],
    }


def make_vault(root, exercise=None, entries=None):
    vault = os.path.join(root, "vault")
    task = {
        "id": "sp-01",
        "kind": "lesson",
        "status": "todo",
        "label": "sp-01",
        "title": "Title sp-01",
        "submit": {"type": "answers", "intro": "From memory.", "fields": list(FIELDS)},
    }
    if exercise is not None:
        task["exercise"] = exercise
    state = {
        "schema": 2,
        "topics": [{"id": "spanish", "title": "Spanish", "path": "spanish", "queue": [task]}],
    }
    write_json(os.path.join(vault, "_system", "state.json"), state)
    write_json(os.path.join(vault, "spanish", "graph.json"), make_graph())
    write_text(os.path.join(vault, "_system", "keys", "spanish", "sp-01.md"), KEY_TEXT)
    lines = entries if entries is not None else [make_entry("a1")]
    write_text(
        os.path.join(vault, "_system", "inbox.jsonl"),
        "".join(json.dumps(entry) + "\n" for entry in lines),
    )
    return vault


def add_attempt(vault, entry):
    with open(os.path.join(vault, "_system", "inbox.jsonl"), "a", encoding="utf-8") as fh:
        fh.write(json.dumps(entry) + "\n")


def add_dispute(vault, grade_id, note="Point 1a was in my answer."):
    add_attempt(
        vault,
        {
            "id": "d1",
            "ts": "2026-06-01T10:30:00+00:00",
            "topic": "spanish",
            "task": "sp-01",
            "kind": "dispute",
            "ref": grade_id,
            "note": note,
            "fields": {},
            "title": "",
            "honor": False,
        },
    )


def put_trace(vault, rel, name, record):
    folder = os.path.join(vault, rel, "trace")
    os.makedirs(folder, exist_ok=True)
    data = dict(record)
    data.setdefault("edu4self_trace", 1)
    write_json(os.path.join(folder, name), data)


def put_run(vault, rel, code, exit_code=1, output="FAILED TRACE", name="2026-11-06T10-00-00.000-run.json", ts="2026-11-06T10:00:00+03:00"):
    record = {
        "kind": "run",
        "ts": ts,
        "task": "sp-01",
        "exit": exit_code,
        "output": output,
        "code": code,
    }
    put_trace(vault, rel, name, record)


def question(number, points, errors=None, unsure=None):
    item = {"n": number, "points": dict(points), "errors": list(errors or [])}
    if unsure is not None:
        item["unsure"] = unsure
    return item


def met(number):
    return question(number, {"%da" % number: True})


def miss(number):
    return question(number, {"%da" % number: False})


def checklist(*questions, follow_up=None, teach=None):
    return {
        "title": "Graded",
        "detail": "Checked against the key.",
        "teach": teach,
        "questions": list(questions),
        "follow_up": follow_up,
    }


def is_grading(schema, with_teach=True):
    properties = (schema or {}).get("properties") or {}
    if "questions" in properties:
        return True
    return with_teach and set(properties) == {"teach"}


def plan(*responses):
    items = [json.loads(json.dumps(response)) for response in responses]
    calls = []

    def complete(prompt, schema):
        if not is_grading(schema):
            return {}
        calls.append({"prompt": prompt, "schema": schema})
        value = items.pop(0) if items else {}
        return json.loads(json.dumps(value))

    complete.calls = calls
    return complete


def grade(vault, attempt_id, complete):
    return grader.grade_attempt(vault, attempt_id, {}, now=NOW, complete=complete)["grade"]


def format_error(message):
    try:
        return llm.LlmError(message, kind="format")
    except TypeError:
        error = llm.LlmError(message)
        error.kind = "format"
        return error


class VaultCase(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="edu4self-wave1a-")
        self.addCleanup(shutil.rmtree, self.tmp, ignore_errors=True)

    def vault(self, **kwargs):
        return make_vault(tempfile.mkdtemp(dir=self.tmp), **kwargs)


EXERCISE = "spanish/exercises/ex-01"


class TracePromptTest(VaultCase):
    def test_prompt_includes_latest_code_latest_output_and_timeline(self):
        vault = self.vault(exercise=EXERCISE)
        put_trace(
            vault,
            EXERCISE,
            "2026-11-06T10-00-00.000-run.json",
            {
                "kind": "run",
                "ts": "2026-11-06T10:00:00+03:00",
                "task": "sp-01",
                "exit": 1,
                "output": "OLD_OUTPUT_SENTINEL",
                "code": {"sol.py": "OLD_CODE_SENTINEL"},
            },
        )
        put_trace(
            vault,
            EXERCISE,
            "2026-11-06T10-01-00.000-hint-1.json",
            {
                "kind": "hint",
                "ts": "2026-11-06T10:01:00+03:00",
                "hint": 1,
                "title": "Look at the loop",
            },
        )
        put_trace(
            vault,
            EXERCISE,
            "2026-11-06T10-05-00.000-run.json",
            {
                "kind": "run",
                "ts": "2026-11-06T10:05:00+03:00",
                "task": "sp-01",
                "exit": 1,
                "output": "  First line.\nLATEST_OUTPUT_SENTINEL\n\n",
                "code": {
                    "b.py": "print('LATEST_BETA')\n",
                    "a.py": "print('LATEST_ALPHA')\n",
                },
            },
        )
        complete = plan(checklist(met(1), met(2), met(3)))
        grade(vault, "a1", complete)
        self.assertEqual(len(complete.calls), 1)
        prompt = complete.calls[0]["prompt"]
        self.assertIn("LATEST_OUTPUT_SENTINEL", prompt)
        self.assertNotIn("OLD_OUTPUT_SENTINEL", prompt)
        self.assertNotIn("OLD_CODE_SENTINEL", prompt)
        self.assertIn("Latest checker output:", prompt)
        self.assertIn("Latest code:", prompt)
        self.assertIn("print('LATEST_ALPHA')", prompt)
        self.assertIn("print('LATEST_BETA')", prompt)
        self.assertIn("--- a.py ---", prompt)
        self.assertIn("--- b.py ---", prompt)
        self.assertLess(prompt.index("--- a.py ---"), prompt.index("--- b.py ---"))
        self.assertIn("Hint 1 opened: Look at the loop.", prompt)
        self.assertIn("Run failed.", prompt)
        self.assertNotIn("2026-11-06T10:05:00", prompt)

    def test_checker_output_keeps_only_the_last_2500_characters(self):
        vault = self.vault(exercise=EXERCISE)
        output = "HEAD_OUTPUT_SENTINEL" + "x" * 4000 + "TAIL_OUTPUT_SENTINEL   \n\n"
        put_run(vault, EXERCISE, {"sol.py": "x = 1"}, output=output)
        complete = plan(checklist(met(1), met(2), met(3)))
        grade(vault, "a1", complete)
        prompt = complete.calls[0]["prompt"]
        self.assertIn("TAIL_OUTPUT_SENTINEL", prompt)
        self.assertNotIn("HEAD_OUTPUT_SENTINEL", prompt)

    def test_each_code_file_is_capped_at_3000_characters(self):
        vault = self.vault(exercise=EXERCISE)
        body = ["x"] * 8000
        start = "FILE_START_MARKER"
        middle = "FILE_MIDDLE_MARKER"
        end = "FILE_END_MARKER"
        body[0:len(start)] = list(start)
        body[4000:4000 + len(middle)] = list(middle)
        body[-len(end):] = list(end)
        content = "".join(body)
        put_run(vault, EXERCISE, {"sol.py": content})
        complete = plan(checklist(met(1), met(2), met(3)))
        grade(vault, "a1", complete)
        prompt = complete.calls[0]["prompt"]
        self.assertNotIn(middle, prompt)
        self.assertTrue(start in prompt or end in prompt)

    def test_total_code_block_is_capped_at_6000_characters(self):
        vault = self.vault(exercise=EXERCISE)
        code = {}
        for index in range(5):
            code["f%d.py" % index] = "x" * 2860 + "END_MARKER_f%d" % index
        put_run(vault, EXERCISE, code)
        complete = plan(checklist(met(1), met(2), met(3)))
        grade(vault, "a1", complete)
        prompt = complete.calls[0]["prompt"]
        markers = [index for index in range(5) if "END_MARKER_f%d" % index in prompt]
        self.assertGreaterEqual(len(markers), 1)
        self.assertLessEqual(len(markers), 2)

    def test_whole_trace_summary_is_capped_at_9000_characters(self):
        small = self.vault(exercise=EXERCISE)
        put_run(small, EXERCISE, {"a.py": "x"}, output="ok")
        small_complete = plan(checklist(met(1), met(2), met(3)))
        grade(small, "a1", small_complete)

        big = self.vault(exercise=EXERCISE)
        for index in range(8):
            put_trace(
                big,
                EXERCISE,
                "2026-11-06T09-%02d-00.000-hint-%d.json" % (index, index + 1),
                {
                    "kind": "hint",
                    "ts": "2026-11-06T09:%02d:00+03:00" % index,
                    "hint": index + 1,
                    "title": ("Long hint title %d " % index) + "h" * 120,
                },
            )
        big_code = {"f%d.py" % index: "y" * 2400 + "MARKER_%d" % index for index in range(5)}
        put_run(
            big,
            EXERCISE,
            big_code,
            output="HEAD_OUT_BIG" + "o" * 6000 + "TAIL_OUT_BIG",
            name="2026-11-06T10-00-00.000-run.json",
        )
        big_complete = plan(checklist(met(1), met(2), met(3)))
        grade(big, "a1", big_complete)

        small_prompt = small_complete.calls[0]["prompt"]
        big_prompt = big_complete.calls[0]["prompt"]
        self.assertIn("TAIL_OUT_BIG", big_prompt)
        self.assertNotIn("HEAD_OUT_BIG", big_prompt)
        self.assertLessEqual(len(big_prompt) - len(small_prompt), 9000)


class WorkHashTest(VaultCase):
    def test_changed_code_past_3000_forces_new_model_call(self):
        vault = self.vault(exercise=EXERCISE)
        put_run(vault, EXERCISE, {"sol.py": "A" * 3500 + "VERSION_ONE"}, exit_code=1)
        complete = plan(
            checklist(met(1), met(2), met(3)),
            checklist(met(1), met(2), met(3)),
        )
        grade(vault, "a1", complete)
        self.assertEqual(len(complete.calls), 1)

        put_run(vault, EXERCISE, {"sol.py": "A" * 3500 + "VERSION_TWO"}, exit_code=1)
        add_attempt(vault, make_entry("b1"))
        grade(vault, "b1", complete)
        self.assertEqual(len(complete.calls), 2)

    def test_identical_code_with_changed_checker_elapsed_reuses_the_grade(self):
        vault = self.vault(exercise=EXERCISE)
        code = {"sol.py": "def double(x):\n    return x + 1\n"}
        put_run(vault, EXERCISE, code, exit_code=1, output="Ran 3 tests in 0.002s")
        complete = plan(
            checklist(met(1), met(2), met(3)),
            checklist(met(1), met(2), met(3)),
        )
        grade(vault, "a1", complete)
        self.assertEqual(len(complete.calls), 1)

        put_run(vault, EXERCISE, code, exit_code=1, output="Ran 3 tests in 0.019s")
        add_attempt(vault, make_entry("b1"))
        second = grade(vault, "b1", complete)
        self.assertEqual(len(complete.calls), 1)
        self.assertTrue(second.get("id"))

    def test_changed_exit_code_with_identical_code_forces_new_model_call(self):
        vault = self.vault(exercise=EXERCISE)
        code = {"sol.py": "print('same')"}
        put_run(vault, EXERCISE, code, exit_code=1)
        complete = plan(
            checklist(met(1), met(2), met(3)),
            checklist(met(1), met(2), met(3)),
        )
        grade(vault, "a1", complete)

        put_run(vault, EXERCISE, code, exit_code=0)
        add_attempt(vault, make_entry("b1"))
        grade(vault, "b1", complete)
        self.assertEqual(len(complete.calls), 2)

    def test_met_stays_met_across_code_edits(self):
        vault = self.vault(exercise=EXERCISE)
        put_run(vault, EXERCISE, {"sol.py": "first try"}, exit_code=1)
        complete = plan(
            checklist(met(1), met(2), miss(3)),
            checklist(miss(1), miss(2), met(3)),
        )
        first = grade(vault, "a1", complete)
        self.assertIs(first["passed"], False)

        put_run(vault, EXERCISE, {"sol.py": "fixed try"}, exit_code=0)
        add_attempt(vault, make_entry("b1", tag="second"))
        second = grade(vault, "b1", complete)
        self.assertEqual(len(complete.calls), 2)
        self.assertIs(second["passed"], True)


class ProviderErrorTest(VaultCase):
    def assert_short_provider_message(self, message, raw):
        self.assertTrue(message.strip())
        self.assertNotIn(raw, message)
        self.assertNotIn("Your previous JSON was rejected", message)
        self.assertLessEqual(len(message), 200)
        self.assertNotIn("grade rejected", message)
        self.assertNotIn("socratic question rejected", message)

    def raising(self, message):
        calls = []

        def complete(prompt, schema):
            properties = (schema or {}).get("properties") or {}
            if not is_grading(schema) and "probe" not in properties:
                return {}
            calls.append({"prompt": prompt, "schema": schema})
            raise llm.LlmError(message)

        complete.calls = calls
        return complete

    def test_provider_error_is_503_with_plain_text_raw_reason_and_one_call(self):
        vault = self.vault()
        raw = "FAKE_RAW_PROVIDER_DETAIL: connection refused"
        complete = self.raising(raw)
        with self.assertRaises(grader.GraderError) as caught:
            grader.grade_attempt(vault, "a1", {}, now=NOW, complete=complete)
        exc = caught.exception
        self.assertEqual(exc.code, 503)
        self.assertEqual(len(complete.calls), 1)
        message = str(exc)
        self.assert_short_provider_message(message, raw)
        self.assertIn(raw, "\n".join(exc.reasons))
        self.assertEqual(read_jsonl(os.path.join(vault, "_system", "grades.jsonl")), [])

    def test_socratic_turn_provider_error_is_503_with_one_call(self):
        vault = self.vault()
        first = plan(checklist(met(1), met(2), miss(3)))
        grade(vault, "a1", first)
        raw = "FAKE_RAW_SOCRATIC_DETAIL"
        complete = self.raising(raw)
        with self.assertRaises(grader.GraderError) as caught:
            grader.socratic_turn(vault, "a1", "I think I was right.", [], {}, complete=complete)
        exc = caught.exception
        self.assertEqual(exc.code, 503)
        self.assertEqual(len(complete.calls), 1)
        self.assert_short_provider_message(str(exc), raw)
        self.assertIn(raw, "\n".join(exc.reasons))

    def test_teach_only_provider_error_is_503(self):
        vault = self.vault()
        first = plan(checklist(met(1), miss(2), miss(3)))
        grade(vault, "a1", first)
        add_attempt(vault, make_entry("b1", tag="second"))
        calls = []

        def complete(prompt, schema):
            if not is_grading(schema):
                return {}
            calls.append({"prompt": prompt, "schema": schema})
            properties = (schema or {}).get("properties") or {}
            if set(properties) == {"teach"}:
                raise llm.LlmError("FAKE_RAW_TEACH_DETAIL")
            return checklist(miss(1), miss(2), miss(3))

        with self.assertRaises(grader.GraderError) as caught:
            grader.grade_attempt(vault, "b1", {}, now=NOW, complete=complete)
        exc = caught.exception
        self.assertEqual(exc.code, 503)
        self.assertEqual(len(calls), 2)
        self.assert_short_provider_message(str(exc), "FAKE_RAW_TEACH_DETAIL")
        self.assertIn("FAKE_RAW_TEACH_DETAIL", "\n".join(exc.reasons))

    def test_regrade_provider_error_does_not_retry_the_model(self):
        vault = self.vault()
        first = grade(vault, "a1", plan(checklist(met(1), met(2), miss(3))))
        add_dispute(vault, first["id"])
        raw = "FAKE_RAW_REGRADE_DETAIL"
        complete = self.raising(raw)
        raised = None
        result = None
        try:
            result = grader.regrade_dispute(vault, first["id"], {}, complete=complete, now=NOW)
        except grader.GraderError as exc:
            raised = exc
        self.assertEqual(len(complete.calls), 1)
        if raised is not None:
            self.assertEqual(raised.code, 503)
            self.assertIn(raw, "\n".join(raised.reasons))
            self.assert_short_provider_message(str(raised), raw)
        else:
            self.assertEqual(result.get("state"), "failed")

    def test_format_error_retries_once_then_is_422(self):
        vault = self.vault()
        calls = []

        def complete(prompt, schema):
            if not is_grading(schema):
                return {}
            calls.append(prompt)
            raise format_error("the model's reply was not valid JSON")

        with self.assertRaises(grader.GraderError) as caught:
            grader.grade_attempt(vault, "a1", {}, now=NOW, complete=complete)
        self.assertEqual(caught.exception.code, 422)
        self.assertEqual(len(calls), 2)
        self.assertEqual(read_jsonl(os.path.join(vault, "_system", "grades.jsonl")), [])

    def test_format_error_then_valid_reply_succeeds_on_the_second_call(self):
        vault = self.vault()
        calls = []

        def complete(prompt, schema):
            if not is_grading(schema):
                return {}
            calls.append(prompt)
            if len(calls) == 1:
                raise format_error("the model's reply was not valid JSON")
            return checklist(met(1), met(2), met(3))

        result = grade(vault, "a1", complete)
        self.assertEqual(len(calls), 2)
        self.assertIs(result["passed"], True)

    def test_grade_lock_timeout_retries_record_grade_without_a_new_model_call(self):
        vault = self.vault()
        original = evidence.record_grade
        attempts = []

        def flaky(*args, **kwargs):
            attempts.append(1)
            if len(attempts) <= 2:
                return None, ["another process is writing grades; try again"]
            return original(*args, **kwargs)

        complete = plan(checklist(met(1), met(2), met(3)))
        with mock.patch.object(evidence, "record_grade", side_effect=flaky):
            result = grader.grade_attempt(vault, "a1", {}, now=NOW, complete=complete)
        self.assertTrue(result["grade"].get("id"))
        self.assertEqual(len(complete.calls), 1)
        self.assertEqual(len(attempts), 3)


class LlmErrorKindTest(TestBase):
    def test_default_kind_is_provider(self):
        error = llm.LlmError("boom")
        self.assertEqual(getattr(error, "kind", None), "provider")

    def test_malformed_json_is_a_format_error(self):
        fake = self.make_fake("claude", [{"raw": "{not json"}])
        env = llm_env(EDU4SELF_CLAUDE=fake)
        with self.assertRaises(llm.LlmError) as caught:
            llm.complete_json("claude", "prompt", {"type": "object"}, model="haiku", env=env)
        self.assertEqual(getattr(caught.exception, "kind", None), "format")

    def test_nonzero_exit_is_a_provider_error(self):
        fake = self.make_fake("claude", [{"raw": "", "exit": 3}])
        env = llm_env(EDU4SELF_CLAUDE=fake)
        with self.assertRaises(llm.LlmError) as caught:
            llm.complete_json("claude", "prompt", {"type": "object"}, model="haiku", env=env)
        self.assertEqual(getattr(caught.exception, "kind", None), "provider")

    def test_oserror_is_wrapped_as_a_provider_error(self):
        with mock.patch.object(llm, "claude_cmd", return_value=["claude"]), \
                mock.patch.object(llm.subprocess, "run", side_effect=OSError("exec failed")):
            with self.assertRaises(llm.LlmError) as caught:
                llm.complete_json(
                    "claude", "prompt", {"type": "object"}, model="haiku",
                    env=llm_env(EDU4SELF_CLAUDE="/bin/claude"),
                )
        self.assertEqual(getattr(caught.exception, "kind", None), "provider")
        self.assertIn("exec failed", str(caught.exception))


class IdempotentGradeApiTest(ServerTestBase):
    @classmethod
    def setUpClass(cls):
        cls.boot("edu4self-wave1a-idem-")

    def test_second_grade_is_200_with_same_grade_and_no_model_call(self):
        from test_grading_api import met_checklist
        self.use_fake_claude([{"object": met_checklist()}])
        attempt = self.submit_answers()
        code, first = self.grade(attempt)
        self.assertEqual(code, 200, first)
        calls_before = len(self.grading_calls())
        code, second = self.grade(attempt)
        self.assertEqual(code, 200, second)
        self.assertEqual(second["grade"]["id"], first["grade"]["id"])
        self.assertIn("progress", second)
        self.assertEqual(len(self.grading_calls()), calls_before)

    def test_provider_failure_is_503_with_short_error_raw_reasons_and_one_call(self):
        self.use_fake_claude([{"raw": "", "exit": 3}])
        attempt = self.submit_answers()
        code, payload = self.grade(attempt)
        self.assertEqual(code, 503, payload)
        self.assertIsInstance(payload.get("error"), str)
        error = payload["error"]
        self.assertTrue(error.strip())
        self.assertLessEqual(len(error), 200)
        self.assertNotIn("grade rejected", error)
        self.assertIsInstance(payload.get("reasons"), list)
        self.assertTrue(payload["reasons"])
        self.assertEqual(len(self.grading_calls()), 1)


class ConcurrentGradeTest(VaultCase):
    def make_complete(self, delay, calls, result=None):
        result = result or checklist(met(1), met(2), met(3))

        def complete(prompt, schema):
            if not is_grading(schema):
                return {}
            calls.append(prompt)
            time.sleep(delay)
            return json.loads(json.dumps(result))

        return complete

    def test_two_concurrent_grade_attempts_make_one_model_call_and_share_a_grade_id(self):
        vault = self.vault()
        calls = []
        complete = self.make_complete(0.3, calls)
        results = {}
        errors = []
        barrier = threading.Barrier(2)

        def worker(index):
            try:
                barrier.wait(5)
                results[index] = grader.grade_attempt(vault, "a1", {}, now=NOW, complete=complete)
            except Exception as exc:
                errors.append(exc)

        threads = [threading.Thread(target=worker, args=(index,), daemon=True) for index in (0, 1)]
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join(10)
        self.assertFalse(any(thread.is_alive() for thread in threads), "both concurrent calls must finish")
        self.assertEqual(errors, [])
        self.assertEqual(len(calls), 1)
        self.assertEqual(results[0]["grade"]["id"], results[1]["grade"]["id"])

    def test_a_failed_grade_releases_the_slot_for_a_later_retry(self):
        vault = self.vault()
        calls = []

        def failing(prompt, schema):
            if not is_grading(schema):
                return {}
            calls.append("fail")
            raise llm.LlmError("provider down")

        with self.assertRaises(grader.GraderError) as caught:
            grader.grade_attempt(vault, "a1", {}, now=NOW, complete=failing)
        self.assertEqual(caught.exception.code, 503)

        def working(prompt, schema):
            if not is_grading(schema):
                return {}
            calls.append("ok")
            return checklist(met(1), met(2), met(3))

        outcome = {}

        def retry():
            try:
                outcome["value"] = grader.grade_attempt(vault, "a1", {}, now=NOW, complete=working)
            except Exception as exc:
                outcome["error"] = exc

        thread = threading.Thread(target=retry, daemon=True)
        thread.start()
        thread.join(10)
        self.assertFalse(thread.is_alive(), "a failed grade must not leave the attempt locked")
        self.assertNotIn("error", outcome)
        self.assertIs(outcome["value"]["grade"]["passed"], True)
        self.assertEqual(len(calls), 2)


if __name__ == "__main__":
    unittest.main()
