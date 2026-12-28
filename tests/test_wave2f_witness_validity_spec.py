import json
import os
import re
import shutil
import sys
import tempfile
import unittest
from unittest import mock

HERE = os.path.dirname(os.path.abspath(__file__))
ENGINE = os.path.dirname(HERE)
APP = os.path.join(ENGINE, "app")
sys.path.insert(0, APP)
sys.path.insert(0, HERE)

from test_authoring_gate import (
    init_vault, read_json, run_cli, snapshot, write_json, write_text)

from test_wave2c_spec import CHECK_PY, SLOW_WRONG_CHECK_PY, WITNESS_42

import gate
import llm

WEAK_CHECK_PY = '''import sys

try:
    with open("solution.py", encoding="utf-8") as fh:
        text = fh.read()
except OSError:
    print("FAIL: missing solution.py")
    sys.exit(1)
if "ANSWER = 42" in text or "ANSWER = 7" in text:
    print("PASS")
    sys.exit(0)
print("FAIL: solution.py needs ANSWER")
sys.exit(1)
'''

LESSON_SENTENCE = "A function returns the total of the numbers in its list."
LESSON_HTML = "<html><body><p>%s</p></body></html>" % LESSON_SENTENCE
DISCARD_REASON = "witness SPEC quote missing or not found in lesson or starter"


def witness_with_spec(spec, body=WITNESS_42):
    return "SPEC = " + repr(spec) + "\n" + body


WITNESS_LESSON = witness_with_spec(LESSON_SENTENCE)


def judge_reply(verdicts, schema=None):
    key = "verdicts"
    if isinstance(schema, dict):
        props = schema.get("properties")
        if isinstance(props, dict):
            for name, spec in props.items():
                if not isinstance(spec, dict) or spec.get("type") != "array":
                    continue
                items = spec.get("items")
                if isinstance(items, dict) and "required_by_spec" in (items.get("properties") or {}):
                    key = name
                    break
    return {key: verdicts}


def squash(text):
    return re.sub(r"\s+", "", text)


def fake_claude_script(verdicts):
    payload = json.dumps({
        "type": "result",
        "is_error": False,
        "session_id": "fake-judge-session",
        "structured_output": {"verdicts": verdicts},
    })
    return (
        "import json, sys\n"
        "args = sys.argv[1:]\n"
        "if \"auth\" in args:\n"
        "    print(json.dumps({\"loggedIn\": True}))\n"
        "    sys.exit(0)\n"
        "if \"--help\" in args:\n"
        "    print(\"  auth   manage authentication\")\n"
        "    sys.exit(0)\n"
        "sys.stdin.read()\n"
        "print(" + json.dumps(payload) + ")\n"
    )


class WitnessCase(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="edu4self-w2f-")
        self.addCleanup(shutil.rmtree, self.tmp, ignore_errors=True)
        self.vault, self.env = init_vault(self.tmp)
        patch = mock.patch.dict(os.environ, self.env, clear=False)
        patch.start()
        self.addCleanup(patch.stop)
        state = self.read_state()
        topic = state["topics"][0]
        self.topic_id = topic["id"]
        self.topic_path = topic.get("path") or topic["id"]

    def read_state(self):
        return read_json(os.path.join(self.vault, "_system", "state.json"))

    def write_state(self, state):
        write_json(os.path.join(self.vault, "_system", "state.json"), state)

    def task(self, task_id):
        for topic in self.read_state()["topics"]:
            for item in topic.get("queue") or []:
                if item.get("id") == task_id:
                    return item
        raise AssertionError("no task %s" % task_id)

    def add_task(self, task_id, **fields):
        state = self.read_state()
        task = {"id": task_id, "kind": "lesson", "status": "todo",
                "label": task_id, "title": task_id}
        task.update(fields)
        state["topics"][0]["queue"].append(task)
        self.write_state(state)
        return task

    def solutions_dir(self, task_id):
        return os.path.join(self.vault, "_system", "solutions",
                            *self.topic_path.split("/"), task_id)

    def wrong_dir(self, task_id):
        return os.path.join(self.vault, "_system", "wrong",
                            *self.topic_path.split("/"), task_id)

    def lesson(self, task_id, html):
        rel = "%s/lessons/%s.html" % (self.topic_path, task_id)
        write_text(os.path.join(self.vault, *rel.split("/")), html)
        return "/vault/" + rel

    def write_exercise(self, task_id, check_py=WEAK_CHECK_PY, starter_files=None,
                       solution_files=None):
        rel = "%s/exercises/%s" % (self.topic_path, task_id)
        folder = os.path.join(self.vault, *rel.split("/"))
        os.makedirs(folder, exist_ok=True)
        write_text(os.path.join(folder, "check.py"), check_py)
        if starter_files is None:
            starter_files = {"solution.py": "ANSWER = 0\n"}
        for name, content in starter_files.items():
            write_text(os.path.join(folder, *name.split("/")), content)
        write_text(os.path.join(folder, "HINTS.md"), "remember the number\n")
        sol = self.solutions_dir(task_id)
        os.makedirs(sol, exist_ok=True)
        if solution_files is None:
            solution_files = {"solution.py": "ANSWER = 42\n"}
        for name, content in solution_files.items():
            write_text(os.path.join(sol, *name.split("/")), content)
        return rel

    def add_exercise_task(self, task_id, href=None, **kwargs):
        rel = self.write_exercise(task_id, **kwargs)
        fields = {"exercise": rel}
        if href is not None:
            fields["href"] = href
        self.add_task(task_id, **fields)
        return rel

    def add_wrong(self, task_id, name, files):
        cand = os.path.join(self.wrong_dir(task_id), name)
        os.makedirs(cand, exist_ok=True)
        for rel, content in files.items():
            write_text(os.path.join(cand, *rel.split("/")), content)
        return cand

    def add_lesson_task(self, task_id, check_py=WEAK_CHECK_PY, html=LESSON_HTML):
        href = self.lesson(task_id, html)
        return self.add_exercise_task(task_id, check_py=check_py, href=href)

    def approve(self, name, why="tests the stated rule"):
        def complete(prompt, schema):
            return judge_reply([{"name": name, "required_by_spec": True,
                                 "honest_mistake": True, "why": why}], schema)
        return complete

    def test_caught_wrong_solution_needs_no_spec_and_makes_no_llm_calls(self):
        task_id = "w2f-caught"
        self.add_exercise_task(task_id, check_py=CHECK_PY)
        self.add_wrong(task_id, "bad", {"witness.py": WITNESS_42,
                                        "solution.py": "ANSWER = 7\n"})
        calls = []

        def complete(prompt, schema):
            calls.append(prompt)
            raise AssertionError("a caught wrong solution needs no judge")

        record = gate.gate_task(self.vault, task_id, {}, complete=complete)
        self.assertEqual(calls, [])
        self.assertEqual(record["status"], "ok", record)
        self.assertEqual(record["problems"], [])
        self.assertIsNone(record.get("wrong_audit"))
        self.assertEqual(record["exercise"]["wrong"],
                         [{"name": "bad", "status": "caught"}])

    def test_survived_and_timeout_without_valid_spec_are_discarded_without_llm(self):
        cases = [
            ("missing", WEAK_CHECK_PY, WITNESS_42, 30),
            ("not-found", WEAK_CHECK_PY,
             witness_with_spec("The witness tests unrelated behavior of the function."), 30),
            ("timeout-missing", SLOW_WRONG_CHECK_PY, WITNESS_42, 2),
        ]
        for case, check_py, witness, timeout in cases:
            with self.subTest(case=case):
                task_id = "w2f-discard-" + case
                self.add_lesson_task(task_id, check_py=check_py)
                self.add_wrong(task_id, "cand", {"witness.py": witness,
                                                 "solution.py": "ANSWER = 7\n"})
                calls = []

                def complete(prompt, schema):
                    calls.append(prompt)
                    raise AssertionError("discarded candidates need no judge")

                with mock.patch.object(gate, "TIMEOUT", timeout):
                    record = gate.gate_task(self.vault, task_id, {}, complete=complete)
                self.assertEqual(calls, [])
                self.assertEqual(record["status"], "ok", record)
                self.assertEqual(record["problems"], [])
                self.assertEqual(record["exercise"]["problems"], [])
                self.assertEqual(record["exercise"]["wrong"], [
                    {"name": "cand", "status": "discarded", "reason": DISCARD_REASON},
                ])
                self.assertEqual(record.get("notes"), [])
                for note in record.get("notes") or []:
                    self.assertNotIn("cand", note)
                    self.assertNotIn(DISCARD_REASON, note)
                    self.assertNotIn("SPEC", note)

    def test_spec_quote_inside_exercises_list_matches_across_html_differences(self):
        raw = ("<html><body><script>var secret = \"skip me\";</script>"
               "<style>.x{color:red}</style>"
               "<ol class=\"exercises\">"
               "<li>Write a function that returns <code>X &amp; Y</code>\n"
               "    when the <em>input&nbsp;list</em> is empty.</li>"
               "</ol></body></html>")
        quote = "Write a function that returns X & Y when the input list is empty."
        full = gate._full_page_text(raw)
        self.assertIn(squash(quote), squash(full))
        self.assertNotIn("skip me", full)
        self.assertNotIn("color:red", full)
        self.assertNotIn("<li>", full)
        self.assertNotIn(squash(quote), squash(gate._html_text(raw)))
        task_id = "w2f-exercises"
        self.add_lesson_task(task_id, html=raw)
        self.add_wrong(task_id, "cand", {
            "witness.py": witness_with_spec(quote),
            "solution.py": "ANSWER = 7\n",
        })
        task = self.task(task_id)
        self.assertTrue(gate._spec_quote_in_sources(quote, self.vault, task))
        record = gate.gate_task(self.vault, task_id, {}, complete=self.approve("cand"))
        self.assertEqual(record["status"], "fail", record)
        self.assertEqual(record["exercise"]["wrong"], [
            {"name": "cand", "status": "survived", "why": "tests the stated rule"},
        ])

    def test_spec_quote_in_starter_docstring_matches_without_lesson_page(self):
        quote = "Return the total of all items in the list."
        starter = '"""%s\n"""\nANSWER = 0\n' % quote
        task_id = "w2f-starter"
        self.add_exercise_task(task_id, starter_files={"solution.py": starter})
        self.add_wrong(task_id, "cand", {
            "witness.py": witness_with_spec(quote),
            "solution.py": "ANSWER = 7\n",
        })
        task = self.task(task_id)
        self.assertTrue(gate._spec_quote_in_sources(quote, self.vault, task))
        self.assertFalse(gate._spec_quote_in_sources(
            "solution.py needs ANSWER", self.vault, task))
        self.assertFalse(gate._spec_quote_in_sources(
            "remember the number", self.vault, task))
        record = gate.gate_task(self.vault, task_id, {}, complete=self.approve("cand"))
        self.assertEqual(record["status"], "fail", record)
        self.assertEqual(record["exercise"]["wrong"], [
            {"name": "cand", "status": "survived", "why": "tests the stated rule"},
        ])

    def test_witness_spec_extraction_uses_ast_and_never_executes(self):
        marker = os.path.join(self.tmp, "executed.txt")
        path = os.path.join(self.tmp, "witness_side_effect.py")
        spec = "The function returns the sum of every number in the list."
        write_text(path,
                   "import pathlib\n"
                   "pathlib.Path(%r).write_text(\"ran\")\n"
                   "SPEC = %r\n"
                   "raise SystemExit(99)\n" % (marker, spec))
        self.assertEqual(gate._witness_spec_quote(path), spec)
        self.assertFalse(os.path.exists(marker))
        variants = [
            ("padded", 'SPEC = "  padded quote here  "\n', "padded quote here"),
            ("int", "SPEC = 42\n", None),
            ("call", "SPEC = get_spec()\n", None),
            ("nested", 'if True:\n    SPEC = "nested spec quote"\n', None),
            ("absent", "X = 1\n", None),
        ]
        for name, source, expected in variants:
            with self.subTest(variant=name):
                variant_path = os.path.join(self.tmp, "witness_%s.py" % name)
                write_text(variant_path, source)
                self.assertEqual(gate._witness_spec_quote(variant_path), expected)
        task_id = "w2f-short-spec"
        self.add_lesson_task(
            task_id, html="<html><body><p>a b c appears in this lesson</p></body></html>")
        task = self.task(task_id)
        self.assertFalse(gate._spec_quote_in_sources("a b c", self.vault, task))
        self.assertFalse(gate._spec_quote_in_sources(None, self.vault, task))
        self.assertFalse(gate._spec_quote_in_sources(42, self.vault, task))
        self.add_wrong(task_id, "short", {
            "witness.py": 'SPEC = "  a b c  "\n' + WITNESS_42,
            "solution.py": "ANSWER = 7\n",
        })
        calls = []

        def complete(prompt, schema):
            calls.append(prompt)
            raise AssertionError("a short SPEC quote must be discarded before the judge")

        record = gate.gate_task(self.vault, task_id, {}, complete=complete)
        self.assertEqual(calls, [])
        self.assertEqual(record["status"], "ok", record)
        self.assertEqual(record["exercise"]["wrong"], [
            {"name": "short", "status": "discarded", "reason": DISCARD_REASON},
        ])

    def test_batched_judge_holds_approved_and_rejects_unapproved(self):
        task_id = "w2f-batch"
        self.add_lesson_task(task_id)
        for name in ("alpha", "beta"):
            self.add_wrong(task_id, name, {
                "witness.py": WITNESS_LESSON,
                "solution.py": "ANSWER = 7\n",
            })
        calls = []

        def complete(prompt, schema):
            calls.append(prompt)
            return judge_reply([
                {"name": "alpha", "required_by_spec": True,
                 "honest_mistake": True, "why": "tests the stated rule"},
                {"name": "beta", "required_by_spec": False,
                 "honest_mistake": True, "why": "tests behavior the lesson never states"},
            ], schema)

        record = gate.gate_task(self.vault, task_id, {}, complete=complete)
        self.assertEqual(len(calls), 1)
        prompt = calls[0]
        self.assertIn("alpha", prompt)
        self.assertIn("beta", prompt)
        self.assertIn(LESSON_SENTENCE, prompt)
        self.assertIn("ANSWER = 42", prompt)
        self.assertIn("ANSWER = 0", prompt)
        self.assertIn("ANSWER = 7", prompt)
        self.assertIn("SPEC =", prompt)
        self.assertEqual(record["status"], "fail", record)
        self.assertEqual(record["problems"],
                         ["wrong solution alpha passes the checker"])
        self.assertEqual(record["exercise"]["problems"],
                         ["wrong solution alpha passes the checker"])
        self.assertEqual(
            {item["name"]: item for item in record["exercise"]["wrong"]},
            {
                "alpha": {"name": "alpha", "status": "survived",
                          "why": "tests the stated rule"},
                "beta": {"name": "beta", "status": "rejected",
                         "reason": "tests behavior the lesson never states",
                         "required_by_spec": False, "honest_mistake": True},
            })
        self.assertEqual(record.get("notes"), [])
        self.assertEqual(record["wrong_audit"]["status"], "fail")
        self.assertEqual(record["wrong_audit"].get("notes"), [])

    def test_rejected_candidates_do_not_hold_the_task(self):
        cases = [
            ("not-required", False, True, "tests behavior the lesson never states"),
            ("not-honest", True, False, "a lookup table, not an honest mistake"),
        ]
        for case, required, honest, why in cases:
            with self.subTest(case=case):
                task_id = "w2f-reject-" + case
                self.add_lesson_task(task_id)
                self.add_wrong(task_id, "cand", {
                    "witness.py": WITNESS_LESSON,
                    "solution.py": "ANSWER = 7\n",
                })
                calls = []

                def complete(prompt, schema, required=required, honest=honest, why=why):
                    calls.append(prompt)
                    return judge_reply([{
                        "name": "cand",
                        "required_by_spec": required,
                        "honest_mistake": honest,
                        "why": why,
                    }], schema)

                record = gate.gate_task(self.vault, task_id, {}, complete=complete)
                self.assertEqual(len(calls), 1)
                self.assertEqual(record["status"], "ok", record)
                self.assertEqual(record["problems"], [])
                self.assertEqual(record["exercise"]["problems"], [])
                self.assertEqual(record["exercise"]["wrong"], [{
                    "name": "cand", "status": "rejected", "reason": why,
                    "required_by_spec": required, "honest_mistake": honest,
                }])
                self.assertEqual(record.get("notes"), [])
                for note in record.get("notes") or []:
                    self.assertNotIn(why, note)
                    self.assertNotIn("cand", note)
                self.assertEqual(record["wrong_audit"]["status"], "ok")
                self.assertEqual(record["wrong_audit"].get("notes"), [])

    def test_approved_timeout_candidate_stays_timeout_and_holds(self):
        task_id = "w2f-timeout-hold"
        self.add_lesson_task(task_id, check_py=SLOW_WRONG_CHECK_PY)
        self.add_wrong(task_id, "slow", {
            "witness.py": WITNESS_LESSON,
            "solution.py": "ANSWER = 7\n",
        })
        calls = []

        def complete(prompt, schema):
            calls.append(prompt)
            return judge_reply([{
                "name": "slow", "required_by_spec": True,
                "honest_mistake": True, "why": "tests the stated rule",
            }], schema)

        with mock.patch.object(gate, "TIMEOUT", 2):
            record = gate.gate_task(self.vault, task_id, {}, complete=complete)
        self.assertEqual(len(calls), 1)
        self.assertEqual(record["status"], "fail", record)
        self.assertEqual(record["problems"],
                         ["checker timed out on wrong solution slow after 2 s"])
        self.assertEqual(record["exercise"]["wrong"], [
            {"name": "slow", "status": "timeout", "why": "tests the stated rule"},
        ])
        self.assertEqual(record["wrong_audit"]["status"], "fail")

    def test_judge_retries_once_on_invalid_reply(self):
        task_id = "w2f-retry"
        self.add_lesson_task(task_id)
        self.add_wrong(task_id, "cand", {
            "witness.py": WITNESS_LESSON,
            "solution.py": "ANSWER = 7\n",
        })
        calls = []

        def complete(prompt, schema):
            calls.append(prompt)
            if len(calls) == 1:
                return "this is not a JSON object"
            return judge_reply([{
                "name": "cand", "required_by_spec": True,
                "honest_mistake": True, "why": "tests the stated rule",
            }], schema)

        record = gate.gate_task(self.vault, task_id, {}, complete=complete)
        self.assertEqual(len(calls), 2)
        self.assertEqual(record["status"], "fail", record)
        self.assertEqual(record["exercise"]["wrong"], [
            {"name": "cand", "status": "survived", "why": "tests the stated rule"},
        ])
        self.assertEqual(record["wrong_audit"]["status"], "fail")
        self.assertEqual(record.get("notes"), [])

    def test_judge_invalid_after_retry_removes_problem_and_marks_error(self):
        task_id = "w2f-invalid"
        self.add_lesson_task(task_id)
        self.add_wrong(task_id, "cand", {
            "witness.py": WITNESS_LESSON,
            "solution.py": "ANSWER = 7\n",
        })
        calls = []

        def complete(prompt, schema):
            calls.append(prompt)
            return judge_reply([], schema)

        record = gate.gate_task(self.vault, task_id, {}, complete=complete)
        self.assertEqual(len(calls), 2)
        self.assertEqual(record["status"], "error", record)
        self.assertEqual(record["problems"], [])
        self.assertEqual(record["exercise"]["problems"], [])
        self.assertEqual(record["exercise"]["wrong"], [
            {"name": "cand", "status": "survived"},
        ])
        wrong_audit = record["wrong_audit"]
        self.assertEqual(wrong_audit["status"], "error")
        self.assertEqual(wrong_audit.get("verdicts"), [])
        self.assertTrue(wrong_audit.get("notes"))
        self.assertTrue(any(note.startswith("wrong solution audit failed")
                            for note in wrong_audit["notes"]))
        self.assertEqual(record.get("notes"), wrong_audit["notes"])

    def test_judge_exception_removes_problem_and_marks_error(self):
        task_id = "w2f-exception"
        self.add_lesson_task(task_id)
        self.add_wrong(task_id, "cand", {
            "witness.py": WITNESS_LESSON,
            "solution.py": "ANSWER = 7\n",
        })
        calls = []

        def complete(prompt, schema):
            calls.append(prompt)
            raise RuntimeError("judge exploded")

        record = gate.gate_task(self.vault, task_id, {}, complete=complete)
        self.assertGreaterEqual(len(calls), 1)
        self.assertLessEqual(len(calls), 2)
        self.assertEqual(record["status"], "error", record)
        self.assertEqual(record["problems"], [])
        self.assertEqual(record["exercise"]["problems"], [])
        self.assertEqual(record["exercise"]["wrong"], [
            {"name": "cand", "status": "survived"},
        ])
        wrong_audit = record["wrong_audit"]
        self.assertEqual(wrong_audit["status"], "error")
        self.assertEqual(wrong_audit.get("verdicts"), [])
        self.assertTrue(any(note.startswith("wrong solution audit failed")
                            for note in wrong_audit.get("notes") or []))
        self.assertEqual(record.get("notes"), wrong_audit["notes"])

    def test_judge_without_model_available_removes_problem_and_marks_error(self):
        task_id = "w2f-no-model"
        self.add_lesson_task(task_id)
        self.add_wrong(task_id, "cand", {
            "witness.py": WITNESS_LESSON,
            "solution.py": "ANSWER = 7\n",
        })
        with mock.patch.object(llm, "complete_json",
                               side_effect=AssertionError("no model is available")):
            record = gate.gate_task(self.vault, task_id, {})
        self.assertEqual(record["status"], "error", record)
        self.assertEqual(record["problems"], [])
        self.assertEqual(record["exercise"]["problems"], [])
        self.assertEqual(record["exercise"]["wrong"], [
            {"name": "cand", "status": "survived"},
        ])
        wrong_audit = record["wrong_audit"]
        self.assertEqual(wrong_audit["status"], "error")
        self.assertEqual(wrong_audit.get("verdicts"), [])
        self.assertEqual(wrong_audit.get("notes"),
                         ["wrong solution audit skipped: no model available"])
        self.assertEqual(record["notes"],
                         ["wrong solution audit skipped: no model available"])

    def test_exercise_check_makes_zero_llm_calls(self):
        task_id = "w2f-free"
        self.add_lesson_task(task_id)
        self.add_wrong(task_id, "cand", {
            "witness.py": WITNESS_LESSON,
            "solution.py": "ANSWER = 7\n",
        })
        with mock.patch.object(llm, "resolve_provider",
                               side_effect=AssertionError("exercise_check called the LLM")), \
                mock.patch.object(llm, "complete_json",
                                  side_effect=AssertionError("exercise_check called the LLM")):
            result = gate.exercise_check(self.vault, self.task(task_id))
        self.assertEqual(result["wrong"], [{"name": "cand", "status": "survived"}])
        self.assertEqual(result["problems"],
                         ["wrong solution cand passes the checker"])

    def test_recheck_leaves_held_gate_untouched_for_survived_wrong(self):
        task_id = "w2f-recheck-survived"
        self.add_lesson_task(task_id)
        self.add_wrong(task_id, "w1", {
            "witness.py": WITNESS_LESSON,
            "solution.py": "ANSWER = 7\n",
        })
        held = gate.gate_task(self.vault, task_id, {}, complete=self.approve("w1"))
        self.assertEqual(held["status"], "fail", held)
        path = os.path.join(self.vault, "_system", "gate", task_id + ".json")
        folder = os.path.dirname(path)
        before = snapshot(folder)
        before_mtime = os.stat(path).st_mtime_ns
        self.add_wrong(task_id, "w2", {
            "witness.py": WITNESS_LESSON,
            "solution.py": "ANSWER = 7\n",
        })
        with mock.patch.object(llm, "resolve_provider",
                               side_effect=AssertionError("recheck called the LLM")), \
                mock.patch.object(llm, "complete_json",
                                  side_effect=AssertionError("recheck called the LLM")):
            cleared = gate.recheck_held_exercises(self.vault)
        self.assertEqual(cleared, [])
        self.assertEqual(snapshot(folder), before)
        self.assertEqual(os.stat(path).st_mtime_ns, before_mtime)

    def test_recheck_leaves_held_gate_untouched_for_timeout_wrong(self):
        task_id = "w2f-recheck-timeout"
        self.add_lesson_task(task_id, check_py=SLOW_WRONG_CHECK_PY)
        self.add_wrong(task_id, "slow", {
            "witness.py": WITNESS_LESSON,
            "solution.py": "ANSWER = 7\n",
        })
        with mock.patch.object(gate, "TIMEOUT", 2):
            held = gate.gate_task(self.vault, task_id, {}, complete=self.approve("slow"))
        self.assertEqual(held["status"], "fail", held)
        self.assertEqual(held["problems"],
                         ["checker timed out on wrong solution slow after 2 s"])
        path = os.path.join(self.vault, "_system", "gate", task_id + ".json")
        folder = os.path.dirname(path)
        before = snapshot(folder)
        before_mtime = os.stat(path).st_mtime_ns
        with mock.patch.object(gate, "TIMEOUT", 3), \
                mock.patch.object(llm, "resolve_provider",
                                  side_effect=AssertionError("recheck called the LLM")), \
                mock.patch.object(llm, "complete_json",
                                  side_effect=AssertionError("recheck called the LLM")):
            cleared = gate.recheck_held_exercises(self.vault)
        self.assertEqual(cleared, [])
        self.assertEqual(snapshot(folder), before)
        self.assertEqual(os.stat(path).st_mtime_ns, before_mtime)

    def test_gate_cli_prints_rejected_wrong_solution_and_exits_zero(self):
        task_id = "w2f-cli"
        self.add_lesson_task(task_id)
        name = "w-rej"
        reason = "tests behavior the lesson never states"
        self.add_wrong(task_id, name, {
            "witness.py": WITNESS_LESSON,
            "solution.py": "ANSWER = 7\n",
        })
        fake = os.path.join(self.tmp, "fake-claude.py")
        write_text(fake, fake_claude_script([{
            "name": name, "required_by_spec": False,
            "honest_mistake": True, "why": reason,
        }]))
        os.chmod(fake, 0o755)
        env = dict(self.env)
        env["EDU4SELF_CLAUDE"] = fake
        cli = run_cli(["gate", "--vault", self.vault, "--task", task_id], env)
        self.assertEqual(cli.returncode, 0, cli.stdout + cli.stderr)
        self.assertIn("%s: OK" % task_id, cli.stdout)
        self.assertIn("rejected wrong solution %s: %s" % (name, reason), cli.stdout)


if __name__ == "__main__":
    unittest.main()
