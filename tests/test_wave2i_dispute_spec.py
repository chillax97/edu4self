import json
import os
import shutil
import sys
import tempfile
import unittest
from datetime import datetime, timezone

HERE = os.path.dirname(os.path.abspath(__file__))
ENGINE = os.path.dirname(HERE)
APP = os.path.join(ENGINE, "app")
sys.path.insert(0, APP)

import disputes
import evidence
import grader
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


def make_vault(root, entries):
    vault = os.path.join(root, "vault")
    state = {"schema": 2, "topics": [{
        "id": "spanish", "title": "Spanish", "path": "spanish",
        "queue": [{"id": "sp-01", "kind": "lesson", "status": "todo", "label": "sp-01",
                   "title": "Title sp-01",
                   "submit": {"type": "answers", "intro": "From memory.",
                              "fields": ["1. Prompt 1", "2. Prompt 2"]}}],
    }]}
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


def question(outcome, points=None, errors=None):
    return {"outcome": outcome,
            "points": dict(points) if points is not None else {},
            "errors": list(errors) if errors is not None else []}


def q_item(q=None, recall=None, outcome="met", points=None, errors=None):
    item = question(outcome, points, errors)
    if q is not None:
        item["q"] = q
    if recall is not None:
        item["recall"] = recall
    return item


def q1_missed():
    return {"n": 1, "points": {"1a": True, "1b": False}, "errors": [],
            "missing": {"1b": "You left out the second point."}}


def q1_met():
    return {"n": 1, "points": {"1a": True, "1b": True}, "errors": []}


def q2_met():
    return {"n": 2, "points": {"2a": True}, "errors": []}


def q2_missed():
    return {"n": 2, "points": {"2a": False}, "errors": ["Wrong."]}


def reply(questions):
    return {"title": "Checked again", "detail": "Checked again.",
            "teach": "Here is the idea again.", "questions": questions, "follow_up": None}


def disputes_path(vault):
    return os.path.join(vault, "_system", "disputes.json")


class QuestionChangeTest(unittest.TestCase):
    def test_gaining_met_is_up_for_missed_and_unsure(self):
        after = question("met", {"a": False, "b": True})
        self.assertEqual(
            evidence.question_change(question("missed", {"a": False, "b": True}), after), 1)
        self.assertEqual(
            evidence.question_change(question("unsure", {"a": False, "b": True}), after), 1)

    def test_losing_met_is_down_for_missed_and_unsure(self):
        before = question("met", {"a": True})
        self.assertEqual(evidence.question_change(before, question("missed", {"a": True})), -1)
        self.assertEqual(evidence.question_change(before, question("unsure", {"a": True})), -1)

    def test_points_count_decides_when_outcome_is_unchanged(self):
        self.assertEqual(
            evidence.question_change(question("missed", {"a": False, "b": True}),
                                     question("missed", {"a": True, "b": True})), 1)
        self.assertEqual(
            evidence.question_change(question("missed", {"a": True, "b": True}),
                                     question("missed", {"a": False, "b": True})), -1)

    def test_swapping_one_met_point_for_another_is_unchanged(self):
        before = question("missed", {"a": True, "b": False}, [])
        after = question("missed", {"a": False, "b": True}, [])
        self.assertEqual(evidence.question_change(before, after), 0)

    def test_error_count_decides_when_points_are_equal(self):
        self.assertEqual(
            evidence.question_change(question("missed", {"a": True}, ["x", "y"]),
                                     question("missed", {"a": True}, ["x"])), 1)
        self.assertEqual(
            evidence.question_change(question("missed", {"a": True}, ["x"]),
                                     question("missed", {"a": True}, ["x", "y"])), -1)
        self.assertEqual(
            evidence.question_change(question("missed", {"a": True}, ["x"]),
                                     question("missed", {"a": True}, ["y"])), 0)

    def test_points_decide_before_errors_on_the_same_question(self):
        before = question("missed", {"a": False}, ["x", "y"])
        after = question("missed", {"a": True}, ["x", "y", "z"])
        self.assertEqual(evidence.question_change(before, after), 1)

    def test_met_gained_beats_higher_errors(self):
        before = question("missed", {"a": False}, ["x"])
        after = question("met", {"a": False}, ["x", "y", "z"])
        self.assertEqual(evidence.question_change(before, after), 1)

    def test_met_lost_beats_more_points(self):
        before = question("met", {"a": False}, [])
        after = question("missed", {"a": True, "b": True}, [])
        self.assertEqual(evidence.question_change(before, after), -1)

    def test_improved_matches_positive_question_change(self):
        cases = [
            (question("missed", {"a": False}), question("met", {"a": False})),
            (question("unsure", {"a": True}), question("met", {"a": True})),
            (question("met", {"a": True}), question("missed", {"a": True})),
            (question("met", {"a": True}), question("unsure", {"a": True})),
            (question("missed", {"a": False}), question("missed", {"a": True})),
            (question("missed", {"a": True}), question("missed", {"a": False})),
            (question("missed", {"a": True}, ["x", "y"]),
             question("missed", {"a": True}, ["x"])),
            (question("missed", {"a": True}, ["x"]),
             question("missed", {"a": True}, ["x", "y"])),
            (question("missed", {"a": True, "b": False}),
             question("missed", {"a": False, "b": True})),
        ]
        for before, after in cases:
            delta = evidence.question_change(before, after)
            self.assertIn(delta, (-1, 0, 1))
            self.assertEqual(evidence.improved(before, after), delta > 0)


class DisputeOutcomeTest(unittest.TestCase):
    def test_won_when_only_questions_went_up(self):
        before = {"questions": [q_item("t#1", outcome="missed", points={"p": False})]}
        after = {"questions": [q_item("t#1", outcome="met", points={"p": True})]}
        self.assertEqual(grader.dispute_outcome(before, after), ("won", ["t#1"], []))

    def test_lowered_when_only_questions_went_down(self):
        before = {"questions": [q_item("t#1", outcome="met", points={"p": True})]}
        after = {"questions": [q_item("t#1", outcome="missed", points={"p": False})]}
        self.assertEqual(grader.dispute_outcome(before, after), ("lowered", [], ["t#1"]))

    def test_mixed_when_questions_went_up_and_down(self):
        before = {"questions": [
            q_item("t#1", outcome="missed", points={"p": False}),
            q_item("t#2", outcome="met", points={"p": True}),
        ]}
        after = {"questions": [
            q_item("t#1", outcome="met", points={"p": True}),
            q_item("t#2", outcome="missed", points={"p": False}),
        ]}
        self.assertEqual(grader.dispute_outcome(before, after), ("mixed", ["t#1"], ["t#2"]))

    def test_stands_when_nothing_changed(self):
        items = [q_item("t#1", outcome="missed", points={"p": False})]
        self.assertEqual(grader.dispute_outcome({"questions": items}, {"questions": items}),
                         ("stands", [], []))

    def test_recall_questions_match_by_the_recall_key(self):
        before = {"questions": [q_item(None, "r1", outcome="missed", points={"p": False})]}
        after = {"questions": [q_item(None, "r1", outcome="met", points={"p": True})]}
        self.assertEqual(grader.dispute_outcome(before, after), ("won", ["r1"], []))

    def test_questions_absent_from_before_are_skipped(self):
        before = {"questions": [q_item("t#1", outcome="missed", points={"p": False})]}
        after = {"questions": [
            q_item("t#1", outcome="met", points={"p": True}),
            q_item("t#2", outcome="met", points={"p": True}),
            q_item(None, "r9", outcome="met", points={"p": True}),
        ]}
        self.assertEqual(grader.dispute_outcome(before, after), ("won", ["t#1"], []))

    def test_dispute_won_helper_is_removed(self):
        self.assertFalse(hasattr(grader, "_dispute_won"))


class DisputeCase(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="edu4self-wave2i-")
        self.addCleanup(shutil.rmtree, self.tmp, ignore_errors=True)

    def vault(self, entries=None):
        return make_vault(tempfile.mkdtemp(dir=self.tmp),
                          entries if entries is not None else [make_entry("a1")])

    def first_with_dispute(self, questions):
        vault = self.vault()
        first = record(vault, "a1", questions)
        add_dispute(vault, first["id"])
        return vault, first


class RegradeDisputePersistenceTest(DisputeCase):
    def test_won_stores_only_up(self):
        vault, first = self.first_with_dispute([q1_missed(), q2_met()])
        result = grader.regrade_dispute(
            vault, first["id"], {}, complete=plan(reply([q1_met(), q2_met()])), now=NOW)

        self.assertEqual(result["state"], "won")
        self.assertEqual(result["up"], ["sp-01#1"])
        self.assertEqual(result["down"], [])
        entry = disputes.read(vault)[first["id"]]
        self.assertEqual(entry["state"], "won")
        self.assertEqual(entry["up"], ["sp-01#1"])
        self.assertNotIn("down", entry)
        self.assertEqual(entry["regrade"], result["regrade"]["id"])

    def test_lowered_stores_only_down(self):
        vault, first = self.first_with_dispute([q1_met(), q2_missed()])
        result = grader.regrade_dispute(
            vault, first["id"], {}, complete=plan(reply([q1_missed(), q2_missed()])), now=NOW)

        self.assertEqual(result["state"], "lowered")
        self.assertEqual(result["up"], [])
        self.assertEqual(result["down"], ["sp-01#1"])
        entry = disputes.read(vault)[first["id"]]
        self.assertEqual(entry["state"], "lowered")
        self.assertEqual(entry["down"], ["sp-01#1"])
        self.assertNotIn("up", entry)
        self.assertEqual(entry["regrade"], result["regrade"]["id"])

    def test_mixed_stores_up_and_down(self):
        vault, first = self.first_with_dispute([q1_missed(), q2_met()])
        result = grader.regrade_dispute(
            vault, first["id"], {}, complete=plan(reply([q1_met(), q2_missed()])), now=NOW)

        self.assertEqual(result["state"], "mixed")
        self.assertEqual(result["up"], ["sp-01#1"])
        self.assertEqual(result["down"], ["sp-01#2"])
        entry = disputes.read(vault)[first["id"]]
        self.assertEqual(entry["state"], "mixed")
        self.assertEqual(entry["up"], ["sp-01#1"])
        self.assertEqual(entry["down"], ["sp-01#2"])
        self.assertEqual(entry["regrade"], result["regrade"]["id"])

    def test_stands_omits_up_and_down(self):
        vault, first = self.first_with_dispute([q1_missed(), q2_met()])
        result = grader.regrade_dispute(
            vault, first["id"], {}, complete=plan(reply([q1_missed(), q2_met()])), now=NOW)

        self.assertEqual(result["state"], "stands")
        self.assertEqual(result["up"], [])
        self.assertEqual(result["down"], [])
        entry = disputes.read(vault)[first["id"]]
        self.assertEqual(entry["state"], "stands")
        self.assertNotIn("up", entry)
        self.assertNotIn("down", entry)


class ResumePendingDisputesTest(DisputeCase):
    def seed_and_resume(self, before_questions, after_questions):
        vault = self.vault()
        first = record(vault, "a1", before_questions)
        add_dispute(vault, first["id"])
        write_json(disputes_path(vault), {
            first["id"]: {"state": "running", "regrade": None,
                          "ts": NOW.isoformat(timespec="seconds")},
        })
        second = record(vault, "a1", after_questions, session="regrade-1",
                        regrade_of=first["id"], teach="Here is the idea again.")
        server.resume_pending_disputes(Vault(vault, 4900))
        return vault, first, second

    def test_resumes_a_running_mixed_dispute_with_up_and_down(self):
        vault, first, second = self.seed_and_resume(
            [q1_missed(), q2_met()], [q1_met(), q2_missed()])
        entry = disputes.read(vault)[first["id"]]
        self.assertEqual(entry["state"], "mixed")
        self.assertEqual(entry["up"], ["sp-01#1"])
        self.assertEqual(entry["down"], ["sp-01#2"])
        self.assertEqual(entry["regrade"], second["id"])

    def test_resumes_a_running_lowered_dispute_with_down(self):
        vault, first, second = self.seed_and_resume(
            [q1_met(), q2_missed()], [q1_missed(), q2_missed()])
        entry = disputes.read(vault)[first["id"]]
        self.assertEqual(entry["state"], "lowered")
        self.assertEqual(entry["down"], ["sp-01#1"])
        self.assertNotIn("up", entry)
        self.assertEqual(entry["regrade"], second["id"])


class ProgressProjectionTest(DisputeCase):
    def state_history(self, vault):
        payload = state_view.api_state(Vault(vault, 4900), 0)
        return payload["state"]["topics"][0]["history"]

    def test_dispute_state_prefers_the_rows_own_grade_id(self):
        item = {"grade": "g2"}
        grade = {"id": "g2", "regrade_of": "g1"}
        table = {
            "g1": {"state": "won", "regrade": "g2",
                   "ts": NOW.isoformat(timespec="seconds"), "up": ["sp-01#1"]},
            "g2": {"state": "lowered", "regrade": None,
                   "ts": NOW.isoformat(timespec="seconds"), "down": ["sp-01#2"]},
        }
        progress._dispute_state(item, grade, table)

        self.assertEqual(item["dispute"], "lowered")
        self.assertEqual(item["dispute_down"], ["sp-01#2"])
        self.assertNotIn("dispute_up", item)
        self.assertEqual(item["regrade_of"], "g1")

    def test_dispute_state_falls_back_to_regrade_of_and_projects_up(self):
        item = {"grade": "g2"}
        grade = {"id": "g2", "regrade_of": "g1"}
        table = {
            "g1": {"state": "won", "regrade": "g2",
                   "ts": NOW.isoformat(timespec="seconds"), "up": ["sp-01#1"]},
        }
        progress._dispute_state(item, grade, table)

        self.assertEqual(item["dispute"], "won")
        self.assertEqual(item["dispute_up"], ["sp-01#1"])
        self.assertNotIn("dispute_down", item)
        self.assertEqual(item["regrade_of"], "g1")

    def test_dispute_state_keeps_regrade_of_without_a_dispute(self):
        item = {"grade": "g2"}
        grade = {"id": "g2", "regrade_of": "g1"}
        progress._dispute_state(item, grade, {})

        self.assertEqual(item["regrade_of"], "g1")
        self.assertNotIn("dispute", item)

    def test_api_state_projects_mixed_up_and_down(self):
        vault = self.vault()
        first = record(vault, "a1", missed_questions())
        write_json(disputes_path(vault), {
            first["id"]: {"state": "mixed", "regrade": None,
                          "ts": NOW.isoformat(timespec="seconds"),
                          "up": ["sp-01#1"], "down": ["sp-01#2"]},
        })

        rows = [row for row in self.state_history(vault) if row["grade"] == first["id"]]
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0]["dispute"], "mixed")
        self.assertEqual(rows[0]["dispute_up"], ["sp-01#1"])
        self.assertEqual(rows[0]["dispute_down"], ["sp-01#2"])

    def test_api_state_shows_the_newer_dispute_on_a_disputed_regrade(self):
        vault = self.vault()
        first = record(vault, "a1", missed_questions())
        add_dispute(vault, first["id"])
        second = record(vault, "a1", met_checklist()["questions"], session="regrade-1",
                        regrade_of=first["id"], teach="Here is the idea again.")
        write_json(disputes_path(vault), {
            first["id"]: {"state": "won", "regrade": second["id"],
                          "ts": NOW.isoformat(timespec="seconds"), "up": ["sp-01#1"]},
            second["id"]: {"state": "lowered", "regrade": None,
                           "ts": NOW.isoformat(timespec="seconds"), "down": ["sp-01#2"]},
        })

        rows = [row for row in self.state_history(vault) if row["grade"] == second["id"]]
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0]["dispute"], "lowered")
        self.assertEqual(rows[0]["dispute_down"], ["sp-01#2"])
        self.assertNotIn("dispute_up", rows[0])
        self.assertEqual(rows[0]["regrade_of"], first["id"])


class ProtocolDocsTest(unittest.TestCase):
    def test_protocol_lists_mixed_and_lowered_and_matches_the_plugin_copy(self):
        docs = os.path.join(ENGINE, "docs", "PROTOCOL.md")
        plugin = os.path.join(ENGINE, "plugin", "skills", "check-inbox", "PROTOCOL.md")
        with open(docs, "rb") as fh:
            doc_bytes = fh.read()
        with open(plugin, "rb") as fh:
            plugin_bytes = fh.read()
        self.assertEqual(doc_bytes, plugin_bytes)

        lines = doc_bytes.decode("utf-8").splitlines()
        self.assertGreater(len(lines), 271)
        phrase = "`running`, `won`, `mixed`, `lowered`, `stands`, `failed` or `answered`"
        self.assertIn(phrase, lines[22])
        self.assertIn(phrase, lines[270])
        self.assertTrue(lines[22].startswith("| `_system/disputes.json`"))

    def test_overseer_description_names_turned_a_question_to_met(self):
        description = overseer.DESCRIPTIONS["grading:dispute_won"]
        self.assertIn("turned a question to met", description)
        self.assertNotIn("from missed to met", description)


if __name__ == "__main__":
    unittest.main()
