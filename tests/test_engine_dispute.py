import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from datetime import datetime, timezone
from unittest import mock

HERE = os.path.dirname(os.path.abspath(__file__))
ENGINE = os.path.dirname(HERE)
APP = os.path.join(ENGINE, "app")
sys.path.insert(0, APP)

import disputes
import evidence
import grader
import llm
import overseer
import progress
import server
import state_view
from vault import Vault

NOW = datetime(2026, 6, 1, 12, 0, 0, tzinfo=timezone.utc)

KEY_TEXT = """# Answer key: sp-01

## 1. Question one

Skill: none

Required:
- 1a. First required point.
- 1b. Second required point.

## 2. Question two

Skill: none

Required:
- 2a. Third required point.
"""


def write_text(path, text):
    parent = os.path.dirname(path)
    if parent:
        os.makedirs(parent, exist_ok=True)
    with open(path, "w", encoding="utf-8") as fh:
        fh.write(text)


def write_json(path, data):
    write_text(path, json.dumps(data, indent=1))


def write_jsonl(path, items):
    write_text(path, "".join(json.dumps(item) + "\n" for item in items))


def read_jsonl(path):
    try:
        with open(path, encoding="utf-8") as fh:
            return [json.loads(line) for line in fh if line.strip()]
    except OSError:
        return []


def make_entry(entry_id, kind="answers", first="Alpha answer text.", second="Beta answer text.",
               **extra):
    entry = {"id": entry_id, "ts": "2026-06-01T10:00:00+00:00", "topic": "spanish",
             "task": "sp-01", "kind": kind, "honor": True,
             "fields": {"1. Prompt 1": first, "2. Prompt 2": second}, "note": "", "title": ""}
    entry.update(extra)
    return entry


def make_vault(root, entries, recall=False):
    vault = os.path.join(root, "vault")
    state = {"schema": 2, "topics": [{
        "id": "spanish", "title": "Spanish", "path": "spanish",
        "queue": [{"id": "sp-01", "kind": "lesson", "status": "todo", "label": "sp-01",
                   "title": "Title sp-01",
                   "submit": {"type": "answers", "intro": "From memory.",
                              "fields": ["1. Prompt 1", "2. Prompt 2"]}}],
    }]}
    if recall:
        state["recall"] = [{"id": "r1", "q": "Recall one", "from": "sp-01", "key": "sp-01#1"}]
    write_json(os.path.join(vault, "_system", "state.json"), state)
    write_json(os.path.join(vault, "spanish", "graph.json"),
               {"schema": 1, "topic": "spanish", "version": 1,
                "regions": [{"code": "A", "name": "Core"}], "skills": []})
    write_text(os.path.join(vault, "_system", "keys", "spanish", "sp-01.md"), KEY_TEXT)
    write_jsonl(os.path.join(vault, "_system", "inbox.jsonl"), entries)
    return vault


def record(vault, attempt, questions, session="tutor-1", **extra):
    request = {"attempt": attempt,
               "grader": {"agent": "claude-code", "model": "claude-fast", "session": session},
               "title": "Checked", "detail": "Checked against the key.",
               "questions": questions}
    request.update(extra)
    event, reasons = evidence.record_grade(vault, request, NOW)
    if reasons:
        raise AssertionError(reasons)
    return event


def add_dispute(vault, grade_id, note="Point 1b was there, in other words."):
    path = os.path.join(vault, "_system", "inbox.jsonl")
    entry = {"id": "d1", "ts": "2026-06-01T11:00:00+00:00", "topic": "spanish",
             "task": "sp-01", "kind": "dispute", "ref": grade_id, "note": note,
             "fields": {}, "title": "", "honor": False}
    with open(path, "a", encoding="utf-8") as fh:
        fh.write(json.dumps(entry) + "\n")


def missed_questions():
    return [
        {"n": 1, "points": {"1a": True, "1b": False}, "errors": [],
         "missing": {"1b": "You left out the second point."}},
        {"n": 2, "points": {"2a": True}, "errors": []},
    ]


def met_checklist(teach="Here is the idea again, with a different example."):
    return {"title": "You were right", "detail": "The point is there.",
            "teach": teach,
            "questions": [
                {"n": 1, "points": {"1a": True, "1b": True}, "errors": []},
                {"n": 2, "points": {"2a": True}, "errors": []},
            ],
            "follow_up": None}


def plan(*responses):
    remaining = [json.loads(json.dumps(response)) for response in responses]
    calls = []

    def complete(prompt, schema):
        calls.append({"prompt": prompt, "schema": schema})
        return remaining.pop(0) if remaining else {}

    complete.calls = calls
    return complete


def grades_of(vault):
    return read_jsonl(os.path.join(vault, "_system", "grades.jsonl"))


class DisputeCase(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="edu4self-dispute-")
        self.addCleanup(shutil.rmtree, self.tmp, ignore_errors=True)

    def vault(self, entries=None, recall=False):
        return make_vault(tempfile.mkdtemp(dir=self.tmp),
                          entries if entries is not None else [make_entry("a1")], recall=recall)


class RegradeWonTest(DisputeCase):
    def test_a_won_regrade_records_the_state_and_the_note_in_the_prompt(self):
        vault = self.vault()
        first = record(vault, "a1", missed_questions())
        add_dispute(vault, first["id"], note="The second point was in my last sentence.")
        complete = plan(met_checklist())

        result = grader.regrade_dispute(vault, first["id"], {}, complete=complete, now=NOW)

        self.assertEqual(result["state"], "won")
        second = result["regrade"]
        self.assertEqual(second["regrade_of"], first["id"])
        self.assertEqual(second["attempt"], "a1")
        self.assertIs(second["passed"], True)
        self.assertTrue(second["grader"]["session"].startswith("regrade-"))
        self.assertNotIn("reused_questions", second)
        self.assertEqual(disputes.read(vault)[first["id"]]["state"], "won")
        self.assertEqual(disputes.read(vault)[first["id"]]["regrade"], second["id"])

        prompt = complete.calls[0]["prompt"]
        self.assertIn("The learner disputes this grade: The second point was in my last sentence.", prompt)
        self.assertIn("Alpha answer text.", prompt)
        self.assertIn("Beta answer text.", prompt)
        self.assertIn("never add a follow_up", prompt)
        schema = complete.calls[0]["schema"]
        self.assertEqual(schema["properties"]["follow_up"], {"type": "null"})
        item = schema["properties"]["questions"]["items"]
        for member in item.get("anyOf") or [item]:
            self.assertNotIn("unsure", member["properties"])
            self.assertNotIn("unsure", member["required"])

    def test_a_stand_stays_the_original_grade(self):
        vault = self.vault()
        first = record(vault, "a1", missed_questions())
        add_dispute(vault, first["id"])
        same = {"title": "Checked again", "detail": "Still the same.",
                "teach": "Here is the idea again.", "questions": missed_questions(),
                "follow_up": None}

        result = grader.regrade_dispute(vault, first["id"], {}, complete=plan(same), now=NOW)

        self.assertEqual(result["state"], "stands")
        self.assertEqual(len(grades_of(vault)), 2)
        self.assertEqual(disputes.read(vault)[first["id"]]["state"], "stands")


class SharedWinTest(unittest.TestCase):
    def test_the_overseer_uses_the_engines_one_definition(self):
        cases = [
            ({"points": {"a": False, "b": True}, "outcome": "missed", "errors": []},
             {"points": {"a": True, "b": True}, "outcome": "met", "errors": []}),
            ({"points": {"a": True}, "outcome": "missed", "errors": ["one", "two"]},
             {"points": {"a": True}, "outcome": "missed", "errors": ["one"]}),
            ({"points": {"a": True}, "outcome": "missed", "errors": []},
             {"points": {"a": True}, "outcome": "met", "errors": []}),
            ({"points": {"a": True}, "outcome": "met", "errors": []},
             {"points": {"a": True}, "outcome": "met", "errors": []}),
            ({"points": {"a": True}, "outcome": "met", "errors": []},
             {"points": {"a": False}, "outcome": "missed", "errors": []}),
        ]
        for before, after in cases:
            self.assertEqual(overseer._improved(before, after), evidence.improved(before, after))
        self.assertTrue(evidence.improved(*cases[0]))
        self.assertTrue(evidence.improved(*cases[1]))
        self.assertFalse(evidence.improved(*cases[3]))
        self.assertFalse(evidence.improved(*cases[4]))


class TutorAnsweredFirstTest(DisputeCase):
    def test_an_answered_dispute_is_not_a_failure(self):
        vault = self.vault()
        first = record(vault, "a1", missed_questions())
        add_dispute(vault, first["id"])
        answered = record(vault, "a1", met_checklist()["questions"], session="tutor-2",
                          regrade_of=first["id"], teach="Here is the idea again.")

        result = grader.regrade_dispute(vault, first["id"], {}, complete=plan(met_checklist()),
                                        now=NOW)

        self.assertEqual(result["state"], "answered")
        self.assertEqual(disputes.read(vault)[first["id"]]["state"], "answered")
        self.assertEqual(len(grades_of(vault)), 2)
        self.assertEqual(grades_of(vault)[-1]["id"], answered["id"])


class GradableKindsTest(DisputeCase):
    def test_a_done_attempt_is_regraded(self):
        vault = self.vault([make_entry("d1", kind="done")])
        first = record(vault, "d1", missed_questions())
        add_dispute(vault, first["id"])

        result = grader.regrade_dispute(vault, first["id"], {}, complete=plan(met_checklist()),
                                        now=NOW)

        self.assertEqual(result["state"], "won")

    def test_a_recall_attempt_is_regraded_without_unsure(self):
        vault = self.vault([make_entry("c1", kind="recall", recall=["r1"])], recall=True)
        first = record(vault, "c1", [{"recall": "r1", "points": {"1a": True, "1b": False},
                                      "errors": []}])
        add_dispute(vault, first["id"])
        reply = {"title": "You were right", "detail": "The point is there.",
                 "teach": "Here is the idea again.",
                 "questions": [{"recall": "r1", "points": {"1a": True, "1b": True}, "errors": []}],
                 "follow_up": None}
        complete = plan(reply)

        result = grader.regrade_dispute(vault, first["id"], {}, complete=complete, now=NOW)

        self.assertEqual(result["state"], "won")
        item = complete.calls[0]["schema"]["properties"]["questions"]["items"]
        self.assertNotIn("unsure", item["properties"])
        self.assertEqual(item["properties"]["recall"]["enum"], ["r1"])

    def test_a_follow_up_attempt_is_regraded(self):
        vault = self.vault([make_entry("a1")])
        original = record(vault, "a1", [
            {"n": 1, "points": {"1a": True, "1b": True}, "errors": [], "unsure": True},
            {"n": 2, "points": {"2a": True}, "errors": []},
        ], follow_up={"n": 1, "point": "1a", "q": "What makes the pressure fall?"})
        with open(os.path.join(vault, "_system", "inbox.jsonl"), "a", encoding="utf-8") as fh:
            fh.write(json.dumps(make_entry("f1", kind="follow-up", second="",
                                           fields={"What makes the pressure fall?": "Higher air."},
                                           ref=original["attempt"])) + "\n")
        first = record(vault, "f1", [{"n": 1, "points": {"1a": True, "1b": False},
                                      "errors": []}], teach="Here is the idea again.")
        add_dispute(vault, first["id"])
        reply = {"title": "You were right", "detail": "The point is there.",
                 "teach": "Here is the idea again.",
                 "questions": [{"n": 1, "points": {"1a": True, "1b": True}, "errors": []}],
                 "follow_up": None}

        result = grader.regrade_dispute(vault, first["id"], {}, complete=plan(reply), now=NOW)

        self.assertEqual(result["state"], "won")
        self.assertEqual(result["regrade"]["kind"], "follow-up")


class FailureTest(DisputeCase):
    def test_the_server_marks_a_regrade_that_raised_failed(self):
        vault = self.vault()
        first = record(vault, "a1", missed_questions())
        add_dispute(vault, first["id"])
        with mock.patch.object(grader, "regrade_dispute", side_effect=RuntimeError("boom")):
            server._regrade(Vault(vault, 4900), {"ref": first["id"]})

        self.assertEqual(disputes.read(vault)[first["id"]]["state"], "failed")

    def test_a_model_timeout_is_a_plain_llm_error(self):
        with mock.patch.object(llm, "claude_cmd", return_value=["claude"]), \
                mock.patch.object(llm.subprocess, "run",
                                  side_effect=subprocess.TimeoutExpired(["claude"], 60)):
            with self.assertRaises(llm.LlmError):
                llm.complete_json("claude", "prompt", {"type": "object"})


class HistoryStateTest(DisputeCase):
    def view(self, vault):
        with open(os.path.join(vault, "_system", "state.json"), encoding="utf-8") as fh:
            state = json.load(fh)
        return progress.view(state, grades_of(vault), {}, disputes.read(vault))

    def test_the_disputed_grade_shows_running_until_the_regrade_lands(self):
        vault = self.vault()
        first = record(vault, "a1", missed_questions())
        add_dispute(vault, first["id"])
        disputes.put(vault, first["id"], "running", None, NOW)

        item = self.view(vault)["topics"][0]["history"][0]
        self.assertEqual(item["grade"], first["id"])
        self.assertEqual(item["dispute"], "running")
        self.assertNotIn("regrade_of", item)

    def test_the_regrade_replaces_the_disputed_grade_and_carries_its_state(self):
        vault = self.vault()
        first = record(vault, "a1", missed_questions())
        add_dispute(vault, first["id"])
        second = record(vault, "a1", met_checklist()["questions"], session="tutor-2",
                        regrade_of=first["id"])
        disputes.put(vault, first["id"], "won", second["id"], NOW)

        entries = self.view(vault)["topics"][0]["history"]
        self.assertEqual(len(entries), 1)
        self.assertEqual(entries[0]["grade"], second["id"])
        self.assertEqual(entries[0]["regrade_of"], first["id"])
        self.assertEqual(entries[0]["dispute"], "won")

    def test_the_change_stamp_watches_disputes_json(self):
        vault = self.vault()
        paths = state_view.change_stamp_paths(Vault(vault, 4900))
        self.assertIn(os.path.join(vault, "_system", "disputes.json"), paths)


if __name__ == "__main__":
    unittest.main()
