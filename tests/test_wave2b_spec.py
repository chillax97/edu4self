import argparse
import contextlib
import copy
import importlib.machinery
import importlib.util
import io
import json
import os
import shutil
import sys
import tempfile
import unittest
from unittest import mock

HERE = os.path.dirname(os.path.abspath(__file__))
ENGINE = os.path.dirname(HERE)
APP = os.path.join(ENGINE, "app")
CLI = os.path.join(ENGINE, "edu4self")
sys.path.insert(0, APP)

import gate
import progress

loader = importlib.machinery.SourceFileLoader("edu4self_wave2b_cli", CLI)
cli = importlib.util.module_from_spec(importlib.util.spec_from_loader("edu4self_wave2b_cli", loader))
loader.exec_module(cli)


def write_text(path, text):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w", encoding="utf-8") as fh:
        fh.write(text)


def write_json(path, data):
    write_text(path, json.dumps(data, indent=1))


def read_json(path):
    with open(path, encoding="utf-8") as fh:
        return json.load(fh)


def clean_env(tmp):
    env = dict(os.environ)
    env["EDU4SELF_CONFIG_HOME"] = os.path.join(tmp, "cfg")
    env["HOME"] = tmp
    env["CLAUDE_CONFIG_DIR"] = os.path.join(tmp, "claude")
    env["EDU4SELF_NO_UPDATE_CHECK"] = "1"
    env.pop("EDU4SELF_VAULT", None)
    env.pop("EDU4SELF_PORT", None)
    for key, name in (("EDU4SELF_CLAUDE", "no-claude"), ("EDU4SELF_CODEX", "no-codex"),
                      ("EDU4SELF_GEMINI", "no-gemini"), ("EDU4SELF_LLM_CONFIG", "no-llm.json")):
        env[key] = os.path.join(tmp, name)
    return env


def write_state(vault, task):
    write_json(os.path.join(vault, "_system", "state.json"), {
        "schema": 2,
        "topics": [{"id": "topic", "path": "topic", "queue": [task]}],
    })


def write_key(vault, task_id, heading, points, section=1):
    lines = ["# Answer key: %s" % task_id, "",
             "## %d. Question %d" % (section, section), "", heading]
    lines += ["- %s. A claim you can check in an answer." % pid for pid in points]
    write_text(os.path.join(vault, "_system", "keys", "topic", task_id + ".md"),
               "\n".join(lines) + "\n")


def key_reply(points, section=1):
    return {"sections": [{"n": section, "points": [
        {"id": pid, "asked": asked, "why": why} for pid, asked, why in points]}]}


def taught_reply(points, section=2, terms=None, gives=None):
    return {"sections": [{
        "n": section,
        "points": [{"id": pid, "taught": taught, "why": why}
                   for pid, taught, why in points],
        "undefined_terms": list(terms or []),
        "hint_gives": list(gives or []),
    }]}


def lesson_task(task_id, kind="lesson"):
    return {
        "id": task_id,
        "kind": kind,
        "status": "todo",
        "label": task_id,
        "title": task_id,
        "href": "/vault/topic/lessons/0002-current.html",
        "submit": {
            "type": "answers",
            "fields": ["Warm-up question", "What is a tick in a trading pair?"],
            "hints": [None, None],
        },
    }


def write_lesson_vault(vault, task_id, heading="Required:", kind="lesson"):
    task = lesson_task(task_id, kind=kind)
    write_state(vault, task)
    write_key(vault, task_id, heading, ["2a", "2b", "2c"], section=2)
    write_text(os.path.join(vault, "topic", "lessons", "0002-current.html"),
               "<!doctype html><html><body><h2>Lesson body</h2>"
               "<p>Teaching text about trading pairs.</p></body></html>")
    write_text(os.path.join(vault, "topic", "GLOSSARY.md"),
               "# Glossary\n\n**tick**: smallest price move\n")
    return task


class FakeComplete:
    def __init__(self, replies):
        self.replies = list(replies)
        self.calls = 0

    def __call__(self, body, schema):
        if self.calls >= len(self.replies):
            raise AssertionError("unexpected model call")
        item = self.replies[self.calls]
        self.calls += 1
        if isinstance(item, Exception):
            raise item
        return copy.deepcopy(item), {
            "agent": "fake", "model": "fake-fast", "session": "fake-session"}


class SplitComplete:
    def __init__(self, key_replies, taught_replies):
        self.key_replies = list(key_replies)
        self.taught_replies = list(taught_replies)
        self.key_calls = 0
        self.taught_calls = 0

    def __call__(self, body, schema):
        if "taught" in json.dumps(schema):
            return self._next(self.taught_replies, "taught")
        return self._next(self.key_replies, "key")

    def _next(self, queue, name):
        index = self.key_calls if name == "key" else self.taught_calls
        if index >= len(queue):
            raise AssertionError("unexpected %s audit call" % name)
        if name == "key":
            self.key_calls += 1
        else:
            self.taught_calls += 1
        item = queue[index]
        if isinstance(item, Exception):
            raise item
        return copy.deepcopy(item), {
            "agent": "fake", "model": "fake-fast", "session": "fake-session"}


class BaseCase(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="edu4self-w2b-")
        self.addCleanup(shutil.rmtree, self.tmp, ignore_errors=True)
        self.vault = os.path.join(self.tmp, "vault")
        os.makedirs(os.path.join(self.vault, "_system"))
        patch = mock.patch.dict(os.environ, clean_env(self.tmp), clear=True)
        patch.start()
        self.addCleanup(patch.stop)
        self.cfg = {"llm": {"fast_model": "fake-fast"}}


class KeyAuditCase(BaseCase):
    def setUp(self):
        super().setUp()
        self.task_id = "k1"
        self.task = {
            "id": self.task_id,
            "kind": "lesson",
            "status": "todo",
            "label": self.task_id,
            "title": self.task_id,
            "href": "/vault/topic/lessons/0001-key.html",
            "submit": {"type": "answers", "fields": ["What is the total?"]},
        }
        write_state(self.vault, self.task)
        write_key(self.vault, self.task_id, "Required:", ["1a", "1b"])

    def test_ok_returns_votes_with_no_splits(self):
        complete = FakeComplete([
            key_reply([("1a", True, "a1"), ("1b", True, "b1")]),
            key_reply([("1a", True, "a2"), ("1b", True, "b2")]),
            key_reply([("1a", True, "a3"), ("1b", True, "b3")]),
        ])
        result = gate.key_audit(self.vault, self.task, self.cfg, complete=complete)
        self.assertEqual(result["status"], "ok", result)
        self.assertEqual(result["flagged"], [])
        self.assertEqual(result["problems"], [])
        self.assertEqual(result["splits"], [])
        self.assertEqual(result["votes"], [
            {"n": 1, "id": "1a", "asked": [True, True, True], "whys": ["a1", "a2", "a3"]},
            {"n": 1, "id": "1b", "asked": [True, True, True], "whys": ["b1", "b2", "b3"]},
        ])
        self.assertEqual(complete.calls, 3)

    def test_two_of_three_false_blocks_and_is_not_a_split(self):
        complete = FakeComplete([
            key_reply([("1a", False, "block-why-1"), ("1b", True, "b1")]),
            key_reply([("1a", False, "block-why-2"), ("1b", True, "b2")]),
            key_reply([("1a", True, "ok-why"), ("1b", True, "b3")]),
        ])
        result = gate.key_audit(self.vault, self.task, self.cfg, complete=complete)
        self.assertEqual(result["status"], "fail", result)
        self.assertEqual(result["flagged"], [
            {"n": 1, "id": "1a", "why": "block-why-1"}])
        self.assertEqual(result["problems"], [
            "section 1 point 1a is not asked by the question: block-why-1"])
        self.assertEqual(result["splits"], [])
        self.assertEqual(result["votes"], [
            {"n": 1, "id": "1a", "asked": [False, False, True],
             "whys": ["block-why-1", "block-why-2", "ok-why"]},
            {"n": 1, "id": "1b", "asked": [True, True, True], "whys": ["b1", "b2", "b3"]},
        ])

    def test_one_of_three_split_is_ok_and_not_leaked_to_notes(self):
        complete = FakeComplete([
            key_reply([("1a", False, "KEY-SPLIT-ONE"), ("1b", True, "b1")]),
            key_reply([("1a", True, "r2"), ("1b", True, "b2")]),
            key_reply([("1a", True, "r3"), ("1b", True, "b3")]),
        ])
        result = gate.key_audit(self.vault, self.task, self.cfg, complete=complete)
        self.assertEqual(result["status"], "ok", result)
        self.assertEqual(result["flagged"], [])
        self.assertEqual(result["problems"], [])
        self.assertEqual(result["splits"], [
            {"n": 1, "id": "1a", "asked": [False, True, True], "why": "KEY-SPLIT-ONE"}])
        self.assertEqual(result["votes"], [
            {"n": 1, "id": "1a", "asked": [False, True, True],
             "whys": ["KEY-SPLIT-ONE", "r2", "r3"]},
            {"n": 1, "id": "1b", "asked": [True, True, True], "whys": ["b1", "b2", "b3"]},
        ])
        self.assertNotIn("KEY-SPLIT-ONE", json.dumps(result["notes"]))
        self.assertNotIn("split", " ".join(result["notes"]).lower())

    def test_one_of_two_split_when_a_run_fails_is_ok_and_not_leaked(self):
        complete = FakeComplete([
            key_reply([("1a", False, "KEY-SPLIT-TWO"), ("1b", True, "b1")]),
            RuntimeError("run failed"),
            RuntimeError("run failed"),
            key_reply([("1a", True, "r3"), ("1b", True, "b3")]),
        ])
        result = gate.key_audit(self.vault, self.task, self.cfg, complete=complete)
        self.assertEqual(result["status"], "ok", result)
        self.assertEqual(result["flagged"], [])
        self.assertEqual(result["problems"], [])
        self.assertEqual(result["splits"], [
            {"n": 1, "id": "1a", "asked": [False, True], "why": "KEY-SPLIT-TWO"}])
        self.assertEqual(result["votes"], [
            {"n": 1, "id": "1a", "asked": [False, True], "whys": ["KEY-SPLIT-TWO", "r3"]},
            {"n": 1, "id": "1b", "asked": [True, True], "whys": ["b1", "b3"]},
        ])
        self.assertNotIn("KEY-SPLIT-TWO", json.dumps(result["notes"]))
        self.assertNotIn("split", " ".join(result["notes"]).lower())
        self.assertEqual(complete.calls, 4)

    def test_skipped_and_error_returns_have_empty_votes_and_splits(self):
        missing = dict(self.task, id="k-missing")
        result = gate.key_audit(self.vault, missing, self.cfg,
                                complete=FakeComplete([]))
        self.assertEqual(result["status"], "skipped", result)
        self.assertEqual(result["votes"], [])
        self.assertEqual(result["splits"], [])

        no_question = {"id": self.task_id, "kind": "lesson", "status": "todo"}
        result = gate.key_audit(self.vault, no_question, self.cfg,
                                complete=FakeComplete([]))
        self.assertEqual(result["status"], "skipped", result)
        self.assertEqual(result["votes"], [])
        self.assertEqual(result["splits"], [])

        bad = key_reply([("9z", True, "wrong id")])
        result = gate.key_audit(self.vault, self.task, self.cfg,
                                complete=FakeComplete([bad] * 6))
        self.assertEqual(result["status"], "error", result)
        self.assertEqual(result["votes"], [])
        self.assertEqual(result["splits"], [])

        result = gate.key_audit(self.vault, self.task, {}, complete=None)
        self.assertEqual(result["status"], "error", result)
        self.assertEqual(result["votes"], [])
        self.assertEqual(result["splits"], [])


class TaughtAuditCase(BaseCase):
    def setUp(self):
        super().setUp()
        self.task_id = "t1"
        self.task = write_lesson_vault(self.vault, self.task_id)

    def test_ok_returns_votes_with_no_splits(self):
        complete = FakeComplete([
            taught_reply([("2a", True, "a1"), ("2b", True, "b1"), ("2c", True, "c1")]),
            taught_reply([("2a", True, "a2"), ("2b", True, "b2"), ("2c", True, "c2")]),
            taught_reply([("2a", True, "a3"), ("2b", True, "b3"), ("2c", True, "c3")]),
        ])
        result = gate.taught_audit(self.vault, self.task, self.cfg, complete=complete)
        self.assertEqual(result["status"], "ok", result)
        self.assertEqual(result["flagged"], [])
        self.assertEqual(result["problems"], [])
        self.assertEqual(result["splits"], [])
        self.assertEqual(result["votes"], [
            {"n": 2, "id": "2a", "taught": [True, True, True], "whys": ["a1", "a2", "a3"]},
            {"n": 2, "id": "2b", "taught": [True, True, True], "whys": ["b1", "b2", "b3"]},
            {"n": 2, "id": "2c", "taught": [True, True, True], "whys": ["c1", "c2", "c3"]},
        ])
        self.assertEqual(complete.calls, 3)

    def test_two_of_three_false_blocks_and_is_not_a_split(self):
        complete = FakeComplete([
            taught_reply([("2a", True, "a1"), ("2b", True, "b1"),
                          ("2c", False, "TAUGHT-BLOCK-1")]),
            taught_reply([("2a", True, "a2"), ("2b", True, "b2"),
                          ("2c", False, "TAUGHT-BLOCK-2")]),
            taught_reply([("2a", True, "a3"), ("2b", True, "b3"), ("2c", True, "c3")]),
        ])
        result = gate.taught_audit(self.vault, self.task, self.cfg, complete=complete)
        self.assertEqual(result["status"], "fail", result)
        self.assertEqual(result["flagged"], [
            {"n": 2, "id": "2c", "why": "TAUGHT-BLOCK-1"}])
        self.assertEqual(result["problems"], [
            "section 2 point 2c is tested but not taught: TAUGHT-BLOCK-1"])
        self.assertEqual(result["splits"], [])
        self.assertEqual(result["votes"], [
            {"n": 2, "id": "2a", "taught": [True, True, True], "whys": ["a1", "a2", "a3"]},
            {"n": 2, "id": "2b", "taught": [True, True, True], "whys": ["b1", "b2", "b3"]},
            {"n": 2, "id": "2c", "taught": [False, False, True],
             "whys": ["TAUGHT-BLOCK-1", "TAUGHT-BLOCK-2", "c3"]},
        ])

    def test_one_of_three_split_is_ok_and_not_leaked_to_notes(self):
        complete = FakeComplete([
            taught_reply([("2a", True, "a1"), ("2b", True, "b1"),
                          ("2c", False, "TAUGHT-SPLIT-ONE")]),
            taught_reply([("2a", True, "a2"), ("2b", True, "b2"), ("2c", True, "c2")]),
            taught_reply([("2a", True, "a3"), ("2b", True, "b3"), ("2c", True, "c3")]),
        ])
        result = gate.taught_audit(self.vault, self.task, self.cfg, complete=complete)
        self.assertEqual(result["status"], "ok", result)
        self.assertEqual(result["flagged"], [])
        self.assertEqual(result["problems"], [])
        self.assertEqual(result["splits"], [
            {"n": 2, "id": "2c", "taught": [False, True, True],
             "why": "TAUGHT-SPLIT-ONE"}])
        self.assertEqual(result["votes"], [
            {"n": 2, "id": "2a", "taught": [True, True, True], "whys": ["a1", "a2", "a3"]},
            {"n": 2, "id": "2b", "taught": [True, True, True], "whys": ["b1", "b2", "b3"]},
            {"n": 2, "id": "2c", "taught": [False, True, True],
             "whys": ["TAUGHT-SPLIT-ONE", "c2", "c3"]},
        ])
        self.assertNotIn("TAUGHT-SPLIT-ONE", json.dumps(result["notes"]))
        self.assertNotIn("split", " ".join(result["notes"]).lower())

    def test_open_sections_emit_no_point_votes_or_splits(self):
        write_key(self.vault, self.task_id, "Criteria:", ["2a", "2b", "2c"], section=2)
        complete = FakeComplete([
            taught_reply([("2a", True, "a1"), ("2b", True, "b1"),
                          ("2c", False, "OPEN-SECTION-WHY-1")]),
            taught_reply([("2a", True, "a2"), ("2b", True, "b2"),
                          ("2c", False, "OPEN-SECTION-WHY-2")]),
            taught_reply([("2a", True, "a3"), ("2b", True, "b3"), ("2c", True, "c3")]),
        ])
        result = gate.taught_audit(self.vault, self.task, self.cfg, complete=complete)
        self.assertEqual(result["status"], "ok", result)
        self.assertEqual(result["flagged"], [])
        self.assertEqual(result["problems"], [])
        self.assertEqual(result["votes"], [])
        self.assertEqual(result["splits"], [])

    def test_skipped_and_error_returns_have_empty_votes_and_splits(self):
        probe = dict(self.task, kind="probe")
        result = gate.taught_audit(self.vault, probe, self.cfg, complete=FakeComplete([]))
        self.assertEqual(result["status"], "skipped", result)
        self.assertEqual(result["votes"], [])
        self.assertEqual(result["splits"], [])

        missing = dict(self.task, id="t-missing")
        result = gate.taught_audit(self.vault, missing, self.cfg, complete=FakeComplete([]))
        self.assertEqual(result["status"], "skipped", result)
        self.assertEqual(result["votes"], [])
        self.assertEqual(result["splits"], [])

        bad = taught_reply([("9z", True, "wrong id")])
        result = gate.taught_audit(self.vault, self.task, self.cfg,
                                   complete=FakeComplete([bad] * 6))
        self.assertEqual(result["status"], "error", result)
        self.assertEqual(result["votes"], [])
        self.assertEqual(result["splits"], [])

        result = gate.taught_audit(self.vault, self.task, {}, complete=None)
        self.assertEqual(result["status"], "error", result)
        self.assertEqual(result["votes"], [])
        self.assertEqual(result["splits"], [])


class GateTaskCase(BaseCase):
    def setUp(self):
        super().setUp()
        self.task_id = "gt1"
        self.task = write_lesson_vault(self.vault, self.task_id)

    def test_error_gate_persists_votes_and_splits_without_leaking_notes(self):
        key_replies = [
            key_reply([("2a", True, "a1"), ("2b", True, "b1"),
                       ("2c", False, "KEY-SPLIT-ERROR-LEAK")], section=2),
            key_reply([("2a", True, "a2"), ("2b", True, "b2"), ("2c", True, "c2")], section=2),
            key_reply([("2a", True, "a3"), ("2b", True, "b3"), ("2c", True, "c3")], section=2),
        ]
        bad_taught = taught_reply([("9z", True, "wrong id")], section=2)
        complete = SplitComplete(key_replies, [bad_taught] * 6)
        record = gate.gate_task(self.vault, self.task_id, self.cfg, complete=complete)

        self.assertEqual(record["status"], "error", record)
        self.assertEqual(record["problems"], [])
        self.assertEqual(record["key_audit"]["status"], "ok")
        expected_splits = [
            {"n": 2, "id": "2c", "asked": [False, True, True],
             "why": "KEY-SPLIT-ERROR-LEAK"}]
        expected_votes = [
            {"n": 2, "id": "2a", "asked": [True, True, True], "whys": ["a1", "a2", "a3"]},
            {"n": 2, "id": "2b", "asked": [True, True, True], "whys": ["b1", "b2", "b3"]},
            {"n": 2, "id": "2c", "asked": [False, True, True],
             "whys": ["KEY-SPLIT-ERROR-LEAK", "c2", "c3"]},
        ]
        self.assertEqual(record["key_audit"]["splits"], expected_splits)
        self.assertEqual(record["key_audit"]["votes"], expected_votes)
        self.assertEqual(record["taught_audit"]["status"], "error")
        self.assertEqual(record["taught_audit"]["votes"], [])
        self.assertEqual(record["taught_audit"]["splits"], [])
        self.assertNotIn("KEY-SPLIT-ERROR-LEAK", json.dumps(record["notes"]))
        self.assertNotIn("split", " ".join(record["notes"]).lower())

        saved = read_json(os.path.join(self.vault, "_system", "gate",
                                       self.task_id + ".json"))
        self.assertEqual(saved["status"], "error")
        self.assertEqual(saved["key_audit"]["splits"], expected_splits)
        self.assertEqual(saved["key_audit"]["votes"], expected_votes)
        self.assertNotIn("KEY-SPLIT-ERROR-LEAK", json.dumps(saved["notes"]))

        holds, unchecked = progress.gate_states(self.vault)
        self.assertNotIn(self.task_id, holds)
        self.assertIn(self.task_id, unchecked)
        self.assertNotIn("KEY-SPLIT-ERROR-LEAK", json.dumps(unchecked))
        self.assertNotIn("KEY-SPLIT-ERROR-LEAK", json.dumps(holds))

    def test_ok_gate_persists_both_audits_votes_and_splits_with_clean_notes(self):
        key_replies = [
            key_reply([("2a", True, "a1"), ("2b", True, "b1"),
                       ("2c", False, "KEY-SPLIT-OK-LEAK")], section=2),
            key_reply([("2a", True, "a2"), ("2b", True, "b2"), ("2c", True, "c2")], section=2),
            key_reply([("2a", True, "a3"), ("2b", True, "b3"), ("2c", True, "c3")], section=2),
        ]
        taught_replies = [
            taught_reply([("2a", True, "a1"), ("2b", False, "TAUGHT-SPLIT-OK-LEAK"),
                          ("2c", True, "c1")]),
            taught_reply([("2a", True, "a2"), ("2b", True, "b2"), ("2c", True, "c2")]),
            taught_reply([("2a", True, "a3"), ("2b", True, "b3"), ("2c", True, "c3")]),
        ]
        complete = SplitComplete(key_replies, taught_replies)
        record = gate.gate_task(self.vault, self.task_id, self.cfg, complete=complete)

        self.assertEqual(record["status"], "ok", record)
        self.assertEqual(record["problems"], [])
        self.assertEqual(record["notes"], [])
        key_splits = [
            {"n": 2, "id": "2c", "asked": [False, True, True],
             "why": "KEY-SPLIT-OK-LEAK"}]
        taught_splits = [
            {"n": 2, "id": "2b", "taught": [False, True, True],
             "why": "TAUGHT-SPLIT-OK-LEAK"}]
        self.assertEqual(record["key_audit"]["splits"], key_splits)
        self.assertEqual(record["taught_audit"]["splits"], taught_splits)
        self.assertEqual(len(record["key_audit"]["votes"]), 3)
        self.assertEqual(len(record["taught_audit"]["votes"]), 3)
        self.assertNotIn("KEY-SPLIT-OK-LEAK", json.dumps(record["notes"]))
        self.assertNotIn("TAUGHT-SPLIT-OK-LEAK", json.dumps(record["notes"]))

        saved = read_json(os.path.join(self.vault, "_system", "gate",
                                       self.task_id + ".json"))
        self.assertEqual(saved["status"], "ok")
        self.assertEqual(saved["key_audit"]["splits"], key_splits)
        self.assertEqual(saved["taught_audit"]["splits"], taught_splits)
        self.assertEqual(saved["key_audit"]["votes"], record["key_audit"]["votes"])
        self.assertEqual(saved["taught_audit"]["votes"], record["taught_audit"]["votes"])
        self.assertNotIn("KEY-SPLIT-OK-LEAK", json.dumps(saved["notes"]))
        self.assertNotIn("TAUGHT-SPLIT-OK-LEAK", json.dumps(saved["notes"]))

        holds, unchecked = progress.gate_states(self.vault)
        self.assertNotIn(self.task_id, holds)
        self.assertNotIn(self.task_id, unchecked)


class GateCliSplitCase(BaseCase):
    def record(self, key_splits, taught_splits):
        return {
            "task": "gt-cli",
            "at": "2026-01-01T00:00:00+00:00",
            "status": "ok",
            "exercise": None,
            "key_audit": {
                "status": "ok", "flagged": [], "problems": [], "notes": [],
                "votes": [], "splits": key_splits,
            },
            "taught_audit": {
                "status": "ok", "flagged": [], "problems": [], "notes": [],
                "votes": [], "splits": taught_splits,
            },
            "step_trace": {"problems": []},
            "problems": [],
            "notes": [],
        }

    def run_gate(self, record):
        with mock.patch.object(gate, "gate_task", return_value=record) as patched:
            out = io.StringIO()
            with contextlib.redirect_stdout(out):
                code = cli.cmd_gate(argparse.Namespace(
                    vault=self.vault, task=["gt-cli"], port=None))
        return code, out.getvalue(), patched

    def test_cmd_gate_prints_splits_and_exits_zero_for_ok(self):
        write_json(os.path.join(self.vault, "_system", "state.json"),
                   {"schema": 2, "topics": []})
        record = self.record(
            [{"n": 2, "id": "2a", "asked": [False, True, True],
              "why": "KEY-CLI-SPLIT-WHY"}],
            [{"n": 3, "id": "3c", "taught": [True, True, False],
              "why": "TAUGHT-CLI-SPLIT-WHY"}],
        )
        code, text, patched = self.run_gate(record)
        self.assertEqual(code, 0, text)
        self.assertEqual(patched.call_count, 1)
        self.assertIn("gt-cli: OK", text)
        lines = text.splitlines()
        self.assertTrue(any("split" in line.lower() and "2a" in line
                            and "KEY-CLI-SPLIT-WHY" in line for line in lines), text)
        self.assertTrue(any("split" in line.lower() and "3c" in line
                            and "TAUGHT-CLI-SPLIT-WHY" in line for line in lines), text)
        self.assertLess(text.find("gt-cli: OK"), text.find("KEY-CLI-SPLIT-WHY"))

    def test_cmd_gate_prints_no_split_lines_when_there_are_none(self):
        write_json(os.path.join(self.vault, "_system", "state.json"),
                   {"schema": 2, "topics": []})
        code, text, patched = self.run_gate(self.record([], []))
        self.assertEqual(code, 0, text)
        self.assertEqual(patched.call_count, 1)
        self.assertIn("gt-cli: OK", text)
        self.assertNotIn("split", text.lower())


if __name__ == "__main__":
    unittest.main()
