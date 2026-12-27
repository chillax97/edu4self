import json
import os
import shutil
import subprocess
import sys
import tempfile
import threading
import unittest
from datetime import datetime, timedelta, timezone
from unittest import mock

HERE = os.path.dirname(os.path.abspath(__file__))
ENGINE = os.path.dirname(HERE)
APP = os.path.join(ENGINE, "app")
CLI = os.path.join(ENGINE, "edu4self")
sys.path.insert(0, APP)
sys.path.insert(0, HERE)

import disputes
import evidence
import grader
import learner
import postgrade
import progress
import server
import state_view
import submissions
from vault import Vault
from test_answer_reuse_spec import make_entry, make_vault, met_checklist, write_text

NOW = datetime(2026, 6, 1, 12, 0, 0, tzinfo=timezone.utc)
LATER = NOW + timedelta(hours=1)


def read_json(path):
    with open(path, encoding="utf-8") as fh:
        return json.load(fh)


def nonempty_lines(path):
    with open(path, encoding="utf-8") as fh:
        return [line for line in fh.read().splitlines() if line.strip()]


def observation(number, quote, statement, attempt="a1"):
    return {
        "kind": "strength",
        "skill_id": "skill-alpha" if number == 1 else None,
        "statement": statement,
        "evidence": {"attempt": attempt, "question": number, "quote": quote},
    }


def answers_observations(attempt="a1"):
    return {"observations": [
        observation(1, "First answer text.", "You know the first idea.", attempt),
        observation(2, "Second answer text.", "You know the second idea.", attempt),
    ]}


class Fake:
    def __init__(self, observer=None, profile=None):
        self.observer = observer if observer is not None else {"observations": []}
        self.profile = profile if profile is not None else {
            "knows": [], "misconceptions": [], "habits": [], "said": [], "resolved": []
        }
        self.grade_calls = 0
        self.observer_calls = 0
        self.profile_calls = 0

    def __call__(self, prompt, schema):
        properties = sorted((schema or {}).get("properties") or {})
        if "observations" in properties:
            self.observer_calls += 1
            return json.loads(json.dumps(self.observer))
        if "knows" in properties:
            self.profile_calls += 1
            return json.loads(json.dumps(self.profile))
        self.grade_calls += 1
        return {}


def missed_questions():
    return [
        {"n": 1, "points": {"1a": True, "1b": False}, "errors": [],
         "missing": {"1b": "You left out the second point."}},
        {"n": 2, "points": {"2a": True}, "errors": []},
    ]


def make_request(attempt, questions, session="tutor-1", **extra):
    data = {
        "attempt": attempt,
        "grader": {"agent": "claude-code", "model": "claude-fast", "session": session},
        "title": "Checked",
        "detail": "Checked against the key.",
        "questions": questions,
    }
    data.update(extra)
    return data


def record(vault, attempt, questions, session="tutor-1", **extra):
    event, reasons = evidence.record_grade(vault, make_request(attempt, questions, session, **extra), NOW)
    if reasons:
        raise AssertionError(reasons)
    return event


def add_dispute(vault, grade_id, note="Point 1b was there in my last sentence."):
    path = os.path.join(vault, "_system", "inbox.jsonl")
    entry = {
        "id": "d-" + grade_id,
        "ts": NOW.isoformat(),
        "topic": "spanish",
        "task": "sp-01",
        "kind": "dispute",
        "ref": grade_id,
        "note": note,
        "fields": {},
        "title": "",
        "honor": False,
    }
    with open(path, "a", encoding="utf-8") as fh:
        fh.write(json.dumps(entry) + "\n")


class TempCase(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="edu4self-wave1b-")
        self.addCleanup(shutil.rmtree, self.tmp, ignore_errors=True)

    def vault(self):
        return make_vault(tempfile.mkdtemp(dir=self.tmp))


class JsonlDurabilityTest(TempCase):
    def test_truncated_inbox_line_does_not_swallow_the_next_entry(self):
        vault = self.vault()
        path = os.path.join(vault, "_system", "inbox.jsonl")
        write_text(path, json.dumps(make_entry("old")) + "\n" + '{"id": "half')
        entry = make_entry("new")
        submissions.append_inbox(Vault(vault), entry)
        lines = nonempty_lines(path)
        self.assertEqual(len(lines), 3)
        self.assertEqual(json.loads(lines[-1]), entry)
        self.assertEqual([json.loads(lines[0])["id"], json.loads(lines[-1])["id"]], ["old", "new"])

    def test_truncated_grades_line_does_not_swallow_the_next_entry(self):
        vault = self.vault()
        path = os.path.join(vault, "_system", "grades.jsonl")
        write_text(path, json.dumps({"type": "grade", "id": "old"}) + "\n" + '{"type": "grade", "id": "half')
        event = record(vault, "a1", met_checklist()["questions"])
        lines = nonempty_lines(path)
        self.assertEqual(len(lines), 3)
        parsed = json.loads(lines[-1])
        self.assertEqual(parsed["id"], event["id"])
        self.assertEqual(parsed["attempt"], "a1")

    def test_truncated_observations_line_does_not_swallow_the_next_entries(self):
        vault = self.vault()
        entry = make_entry("a1")
        grade = {
            "type": "grade", "id": "g-obs", "attempt": "a1", "topic": "spanish",
            "task": "sp-01", "kind": "answers", "passed": True,
            "questions": [
                {"q": "sp-01#1", "points": {"1a": True, "1b": True}, "errors": [], "outcome": "met"},
                {"q": "sp-01#2", "points": {"2a": True}, "errors": [], "outcome": "met"},
            ],
        }
        path = os.path.join(vault, "_system", "observations.jsonl")
        write_text(path, json.dumps({"id": "obs-old"}) + "\n" + '{"id": "obs-half')
        filled = learner.observe_attempt(vault, entry, grade, complete=Fake(observer=answers_observations()), now=NOW)
        self.assertEqual(len(filled), 2)
        lines = nonempty_lines(path)
        self.assertEqual(len(lines), 4)
        appended = [json.loads(line) for line in lines[2:]]
        self.assertEqual([item["evidence"]["question"] for item in appended], [1, 2])


class ProgressWriteTest(TempCase):
    def test_eight_concurrent_writers_all_succeed_with_valid_json(self):
        root = os.path.join(self.tmp, "vault")
        os.makedirs(os.path.join(root, "_system"))
        vault = Vault(root)
        barrier = threading.Barrier(8)
        errors = []
        for round_index in range(16):
            progress_path = vault.progress

            def write(index, round_index=round_index):
                now = NOW + timedelta(days=round_index * 8 + index)
                projection = {
                    "round": round_index,
                    "writer": index,
                    "blob": "x" * 20000,
                    "computed": now.isoformat(),
                }
                barrier.wait()
                try:
                    state_view.write_progress(vault, projection, {"rejected": {}}, [], [], now)
                except Exception as exc:
                    errors.append((round_index, index, repr(exc)))

            threads = [threading.Thread(target=write, args=(index,)) for index in range(8)]
            for thread in threads:
                thread.start()
            for thread in threads:
                thread.join()
            self.assertEqual(errors, [])
            on_disk = read_json(progress_path)
            self.assertEqual(on_disk["round"], round_index)
            self.assertIn(on_disk["writer"], range(8))


class GateHoldsTest(TempCase):
    def test_corrupt_and_non_dict_gate_records_hold_with_check_again(self):
        root = os.path.join(self.tmp, "vault")
        gate = os.path.join(root, "_system", "gate")
        os.makedirs(gate)
        write_text(os.path.join(gate, "task-bad.json"), "{not json")
        write_text(os.path.join(gate, "task-list.json"), "[1, 2, 3]")
        write_text(os.path.join(gate, "task-string.json"), json.dumps("nope"))
        write_text(os.path.join(gate, "task-fail.json"),
                   json.dumps({"status": "fail", "task": "task-fail", "problems": ["broken"]}))
        os.makedirs(os.path.join(gate, "task-dir.json"))
        holds = progress.gate_holds(root)
        self.assertEqual(holds.get("task-bad"), ["check again"])
        self.assertEqual(holds.get("task-list"), ["check again"])
        self.assertEqual(holds.get("task-string"), ["check again"])
        self.assertEqual(holds.get("task-fail"), ["broken"])
        self.assertNotIn("task-dir", holds)


class ValidateStateNotesTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.mkdtemp(prefix="edu4self-wave1b-validate-")
        env = dict(os.environ, EDU4SELF_CONFIG_HOME=os.path.join(cls.tmp, "cfg"))
        cls.vault = os.path.join(cls.tmp, "vault")
        subprocess.run(
            [sys.executable, CLI, "init", cls.vault, "--name", "Tester"],
            env=env, check=True, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
        )

    @classmethod
    def tearDownClass(cls):
        shutil.rmtree(cls.tmp, ignore_errors=True)

    def check(self):
        return subprocess.run(
            [sys.executable, os.path.join(APP, "validate_state.py"), self.vault],
            stdout=subprocess.PIPE, encoding="utf-8",
        )

    def test_unreadable_log_lines_are_notes_not_errors(self):
        for name in ("inbox.jsonl", "grades.jsonl", "blocks.jsonl", "observations.jsonl"):
            with self.subTest(file=name):
                path = os.path.join(self.vault, "_system", name)
                original = None
                if os.path.exists(path):
                    with open(path, "rb") as fh:
                        original = fh.read()
                try:
                    with open(path, "a", encoding="utf-8") as fh:
                        fh.write('{"broken": \n')
                    result = self.check()
                    self.assertEqual(result.returncode, 0, result.stdout)
                    notes = [line for line in result.stdout.splitlines()
                             if "note:" in line and name in line]
                    self.assertTrue(notes, result.stdout)
                finally:
                    if original is None:
                        if os.path.exists(path):
                            os.remove(path)
                    else:
                        with open(path, "wb") as fh:
                            fh.write(original)


class PostgradeRestartTest(TempCase):
    def setUp(self):
        super().setUp()
        postgrade.RUNNING = False
        postgrade.AGAIN = False

    def stored_observations(self, vault):
        path = os.path.join(vault, "_system", "observations.jsonl")
        if not os.path.exists(path):
            return []
        return [json.loads(line) for line in nonempty_lines(path)]

    def test_restart_after_observed_grade_skips_observer_and_rebuilds_profile_once(self):
        vault = self.vault()
        entry = make_entry("a1")
        event = record(vault, "a1", met_checklist()["questions"])
        write_text(os.path.join(vault, "_system", "postgrade.json"), json.dumps({"through": 0}))
        first = Fake(observer=answers_observations())
        filled = learner.observe_attempt(vault, entry, event, complete=first, now=NOW)
        self.assertEqual(len(filled), 2)
        self.assertEqual(first.observer_calls, 1)
        restarted = Fake(observer=answers_observations())
        postgrade.run_pending(vault, {}, complete=restarted, now=LATER)
        self.assertEqual(restarted.observer_calls, 0)
        self.assertEqual(restarted.profile_calls, 1)
        stored = self.stored_observations(vault)
        self.assertEqual(len(stored), 2)
        self.assertEqual([item.get("grade_id") for item in stored], [event["id"], event["id"]])

    def test_a_dispute_regrade_gets_a_new_id_and_is_observed_once(self):
        vault = self.vault()
        first = record(vault, "a1", missed_questions())
        write_text(os.path.join(vault, "_system", "postgrade.json"), json.dumps({"through": 0}))
        initial = Fake(observer=answers_observations())
        postgrade.run_pending(vault, {}, complete=initial, now=NOW)
        self.assertEqual(initial.observer_calls, 1)
        self.assertEqual(initial.profile_calls, 1)
        self.assertEqual(len(self.stored_observations(vault)), 2)
        add_dispute(vault, first["id"])
        second = record(
            vault, "a1", met_checklist()["questions"], session="tutor-regrade",
            regrade_of=first["id"], teach="Here is the idea again.",
        )
        self.assertNotEqual(first["id"], second["id"])
        self.assertEqual(second["regrade_of"], first["id"])
        regraded = Fake(observer=answers_observations())
        postgrade.run_pending(vault, {}, complete=regraded, now=LATER)
        self.assertEqual(regraded.observer_calls, 1)
        self.assertEqual(regraded.profile_calls, 1)
        stored = self.stored_observations(vault)
        self.assertEqual(len(stored), 4)
        self.assertEqual([item.get("grade_id") for item in stored if item.get("grade_id") == second["id"]],
                         [second["id"], second["id"]])


class ResumeDisputesTest(TempCase):
    def running_vault(self):
        vault = self.vault()
        first = record(vault, "a1", missed_questions())
        add_dispute(vault, first["id"])
        disputes.put(vault, first["id"], "running", None, NOW)
        return vault, first

    def test_running_dispute_with_existing_regrade_settles_without_a_model_call(self):
        self.assertTrue(hasattr(server, "resume_pending_disputes"),
                        "server.resume_pending_disputes is missing")
        cases = (("won", met_checklist()["questions"]), ("stands", missed_questions()))
        for expected, questions in cases:
            with self.subTest(state=expected):
                vault = self.vault()
                first = record(vault, "a1", missed_questions())
                add_dispute(vault, first["id"])
                second = record(
                    vault, "a1", questions, session="tutor-regrade",
                    regrade_of=first["id"], teach="Here is the idea again.",
                )
                disputes.put(vault, first["id"], "running", None, NOW)
                with mock.patch.object(grader, "regrade_dispute",
                                       side_effect=AssertionError("the model was called")) as regrade, \
                        mock.patch.object(server, "_regrade",
                                          side_effect=AssertionError("a regrade was launched")) as launched:
                    server.resume_pending_disputes(Vault(vault))
                self.assertEqual(regrade.call_count, 0)
                self.assertEqual(launched.call_count, 0)
                stored = disputes.read(vault)[first["id"]]
                self.assertEqual(stored["state"], expected)
                self.assertEqual(stored["regrade"], second["id"])

    def test_running_dispute_without_regrade_resumes_regrading(self):
        self.assertTrue(hasattr(server, "resume_pending_disputes"),
                        "server.resume_pending_disputes is missing")
        vault, first = self.running_vault()
        called = []
        done = threading.Event()

        def resume(vault_root, grade_id, cfg, **kwargs):
            called.append((os.path.realpath(vault_root), grade_id))
            disputes.put(vault, grade_id, "won", "g-resumed", NOW)
            done.set()
            return {"state": "won", "regrade": None}

        with mock.patch.object(grader, "regrade_dispute", side_effect=resume):
            server.resume_pending_disputes(Vault(vault))
            self.assertTrue(done.wait(10), "regrading did not start")
        self.assertEqual(called, [(os.path.realpath(vault), first["id"])])
        stored = disputes.read(vault)[first["id"]]
        self.assertEqual(stored["state"], "won")
        self.assertEqual(stored["regrade"], "g-resumed")


if __name__ == "__main__":
    unittest.main()
