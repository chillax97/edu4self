import json
import os
import shutil
import sys
import tempfile
import threading
import unittest
from datetime import datetime, timedelta, timezone
from unittest import mock

HERE = os.path.dirname(os.path.abspath(__file__))
ENGINE = os.path.dirname(HERE)
APP = os.path.join(ENGINE, "app")
sys.path.insert(0, APP)
sys.path.insert(0, HERE)

import evidence
import grader
import learner
import postgrade
from test_answer_reuse_spec import add_attempt, make_entry, make_vault, met_checklist, write_text

NOW = datetime(2026, 6, 1, 12, 0, 0, tzinfo=timezone.utc)
LATER = NOW + timedelta(hours=1)

SP02_KEY = """# Answer key: sp-02

## 1. Question one

Skill: skill-alpha

Required:
- 1a. First required point.
"""


def clone(value):
    return json.loads(json.dumps(value))


def empty_profile():
    return {"knows": [], "misconceptions": [], "habits": [], "said": [], "resolved": []}


def observation(question, quote, statement, attempt, kind="strength"):
    return {"kind": kind, "skill_id": "skill-alpha", "statement": statement,
            "evidence": {"attempt": attempt, "question": question, "quote": quote}}


def answers_observer(attempt="a1"):
    return {"observations": [
        observation(1, "First answer text.", "You know the first idea.", attempt),
        observation(2, "Second answer text.", "You know the second idea.", attempt),
    ]}


class Fake:
    def __init__(self, grades=(), observer=None, profiles=(), observer_error=None):
        self.grades = list(grades)
        self.observer = observer
        self.profiles = list(profiles)
        self.observer_error = observer_error
        self.grade_calls = 0
        self.observer_calls = 0
        self.profile_calls = 0
        self.prompts = []

    def __call__(self, prompt, schema):
        properties = sorted((schema or {}).get("properties") or {})
        self.prompts.append(prompt)
        if "observations" in properties:
            self.observer_calls += 1
            if self.observer_error is not None:
                raise self.observer_error
            if callable(self.observer):
                return clone(self.observer(prompt))
            return clone(self.observer or {"observations": []})
        if "knows" in properties:
            self.profile_calls += 1
            return clone(self.profiles.pop(0) if self.profiles else empty_profile())
        self.grade_calls += 1
        return clone(self.grades.pop(0) if self.grades else met_checklist())


class Case(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="edu4self-postgrade-")
        self.addCleanup(shutil.rmtree, self.tmp, ignore_errors=True)
        postgrade.RUNNING = False
        postgrade.AGAIN = False

    def vault(self, entries=None):
        return make_vault(tempfile.mkdtemp(dir=self.tmp), entries=entries)

    def status(self, vault):
        return learner.read_status(vault)

    def through(self, vault):
        with open(os.path.join(vault, "_system", "postgrade.json"), encoding="utf-8") as fh:
            return json.load(fh)["through"]

    def grades(self, vault):
        path = os.path.join(vault, "_system", "grades.jsonl")
        if not os.path.exists(path):
            return []
        with open(path, encoding="utf-8") as fh:
            return [json.loads(line) for line in fh if line.strip()]

    def observe(self, vault, complete, now=LATER):
        return postgrade.run_pending(vault, {}, complete=complete, now=now)


class OnceTest(Case):
    def test_the_tutor_review_runs_after_the_learner_lock_is_released(self):
        vault = self.vault()
        held = []

        def review(vault_path, cfg, env=None, now=None):
            held.append(dict(getattr(learner.HELD, "paths", None) or {}))

        with mock.patch("overseer.review_if_due", side_effect=review):
            grader.grade_attempt(vault, "a1", {}, now=NOW, complete=Fake(observer=answers_observer()))

        self.assertEqual(held, [{}])

    def test_a_grade_recorded_by_the_engine_is_processed_once(self):
        vault = self.vault()
        complete = Fake(observer=answers_observer())
        grader.grade_attempt(vault, "a1", {}, now=NOW, complete=complete)

        self.assertEqual((complete.observer_calls, complete.profile_calls), (1, 1))
        self.assertEqual(self.through(vault), 1)
        self.assertEqual(self.observe(vault, complete), 0)
        self.assertEqual((complete.observer_calls, complete.profile_calls), (1, 1))

    def test_a_grade_ingested_from_a_file_waits_for_the_server(self):
        vault = self.vault()
        postgrade.start(vault)
        request = dict(met_checklist(), attempt="a1", grader={"agent": "x", "model": "y", "session": "s-1"})
        write_text(os.path.join(vault, "_system", "grading", "a1.json"), json.dumps(request))
        complete = Fake(observer=answers_observer())

        report = evidence.ingest(vault, NOW)

        self.assertEqual(report["accepted"], ["a1.json"])
        self.assertEqual(complete.observer_calls, 0)
        self.assertEqual(self.through(vault), 0)

        self.assertEqual(self.observe(vault, complete), 1)
        self.assertEqual(complete.observer_calls, 1)
        self.assertEqual(self.through(vault), 1)

    def test_a_new_vault_starts_after_the_history_it_already_has(self):
        request = dict(met_checklist(), attempt="a1", grader={"agent": "x", "model": "y", "session": "s-1"})
        vault = self.vault()
        write_text(os.path.join(vault, "_system", "grading", "a1.json"), json.dumps(request))
        evidence.ingest(vault, NOW)
        complete = Fake()

        self.assertEqual(self.observe(vault, complete), 0)

        self.assertEqual(complete.observer_calls, 0)
        self.assertEqual(self.through(vault), 1)
        self.assertIsNone(self.status(vault))

    def test_a_fully_reused_grade_is_not_observed_again(self):
        vault = self.vault()
        first = Fake(observer=answers_observer())
        grader.grade_attempt(vault, "a1", {}, now=NOW, complete=first)
        add_attempt(vault, make_entry("b1"))
        second = Fake()

        grader.grade_attempt(vault, "b1", {}, now=LATER, complete=second)

        self.assertEqual(second.observer_calls, 0)
        self.assertEqual(second.profile_calls, 0)
        self.assertEqual(self.through(vault), 2)

    def test_the_kick_starts_the_runner_in_the_background(self):
        vault = self.vault()
        seen = threading.Event()
        with mock.patch.object(postgrade, "run_pending", lambda vault, cfg: seen.set()):
            postgrade.kick(vault, {})
            self.assertTrue(seen.wait(10), "the kick started no runner")

    def test_the_review_runs_after_the_profile_update(self):
        vault = self.vault()
        order = []
        complete = Fake(observer=answers_observer())
        called = complete.__call__

        def record(prompt, schema):
            if "observations" in ((schema or {}).get("properties") or {}):
                order.append("observer")
            return called(prompt, schema)

        with mock.patch("overseer.review_if_due", side_effect=lambda *a, **k: order.append("review")):
            grader.grade_attempt(vault, "a1", {}, now=NOW, complete=record)

        self.assertEqual(order, ["observer", "review"])


class MappingTest(Case):
    def recall_vault(self):
        vault = self.vault(entries=[])
        write_text(os.path.join(vault, "_system", "keys", "spanish", "sp-02.md"), SP02_KEY)
        entry = {
            "id": "r1", "ts": NOW.isoformat(), "topic": "spanish", "task": "recall", "kind": "recall",
            "fields": {"Q one": "alpha answer", "Q two": "beta answer"},
            "recall": ["auto:sp-01#1", "auto:sp-02#1"], "note": "", "title": "", "honor": True,
        }
        add_attempt(vault, entry)
        return vault

    def recall_grade(self):
        return dict(met_checklist(questions=[
            {"recall": "auto:sp-01#1", "points": {"1a": True, "1b": True}, "errors": [], "unsure": False},
            {"recall": "auto:sp-02#1", "points": {"1a": True}, "errors": [], "unsure": False},
        ]), attempt="r1", grader={"agent": "x", "model": "y", "session": "s-1"})

    def test_a_recall_answer_is_observed_at_its_own_position(self):
        vault = self.recall_vault()
        complete = Fake(grades=[self.recall_grade()], observer=lambda prompt: {"observations": [
            observation(1, "alpha answer", "You know alpha.", "r1"),
            observation(2, "beta answer", "You know beta.", "r1"),
        ]})

        grader.grade_attempt(vault, "r1", {}, now=NOW, complete=complete)

        stored = learner.read_observations(vault)
        self.assertEqual([item["evidence"]["question"] for item in stored], [1, 2])
        observer_prompt = [p for p in complete.prompts if "You are the edu4self observer" in p][0]
        self.assertIn("Q one", observer_prompt)
        self.assertIn("beta answer", observer_prompt)

    def test_two_recall_questions_from_different_tasks_do_not_collide(self):
        vault = self.recall_vault()
        complete = Fake(grades=[self.recall_grade()], observer=lambda prompt: {"observations": [
            observation(1, "alpha answer", "You know alpha.", "r1"),
            observation(2, "beta answer", "You know beta.", "r1"),
        ]})

        result = grader.grade_attempt(vault, "r1", {}, now=NOW, complete=complete)

        graded = result["grade"]["questions"]
        self.assertEqual([item["q"].rpartition("#")[2] for item in graded], ["1", "1"])
        self.assertEqual([item["evidence"]["question"] for item in learner.read_observations(vault)], [1, 2])
        self.assertEqual(complete.observer_calls, 1)

    def follow_up_vault(self):
        vault = self.vault()
        unsure = met_checklist(questions=[
            {"n": 1, "points": {"1a": True, "1b": True}, "errors": [], "unsure": True},
            {"n": 2, "points": {"2a": True}, "errors": [], "unsure": False},
        ])
        unsure["follow_up"] = {"n": 1, "point": "1a", "q": "What did you mean?"}
        add_attempt(vault, {
            "id": "f1", "ts": NOW.isoformat(), "topic": "spanish", "task": "sp-01", "kind": "follow-up",
            "ref": "a1", "fields": {"What did you mean?": "I mean the effort of recall."},
            "note": "", "title": "", "honor": True,
        })
        return vault, unsure

    def test_a_follow_up_reply_is_observed_against_its_question(self):
        vault, unsure = self.follow_up_vault()
        def observer(prompt):
            if "Attempt: f1" in prompt:
                return {"observations": [
                    observation(1, "the effort of recall", "You know what recall costs.", "f1")]}
            return answers_observer()["observations"] and answers_observer()

        complete = Fake(grades=[unsure, met_checklist(questions=[
            {"n": 1, "points": {"1a": True, "1b": True}, "errors": [], "unsure": False},
        ])], observer=observer)

        grader.grade_attempt(vault, "a1", {}, now=NOW, complete=complete)
        grader.grade_attempt(vault, "f1", {}, now=LATER, complete=complete)

        stored = [item for item in learner.read_observations(vault) if item["evidence"]["attempt"] == "f1"]
        self.assertEqual(len(stored), 1)
        self.assertEqual(stored[0]["evidence"]["question"], 1)
        prompt = [p for p in complete.prompts if 'Attempt: f1' in p][0]
        self.assertIn("What did you mean?", prompt)
        self.assertIn("I mean the effort of recall.", prompt)

    def test_a_blank_answer_needs_no_observation_and_is_never_cited(self):
        vault = self.vault(entries=[make_entry("a1", first="First answer text.", second="")])
        complete = Fake(observer=lambda prompt: {"observations": [
            observation(1, "First answer text.", "You know the first idea.", "a1"),
        ]})

        grader.grade_attempt(vault, "a1", {}, now=NOW, complete=complete)

        self.assertEqual(complete.observer_calls, 1)
        stored = learner.read_observations(vault)
        self.assertEqual([item["evidence"]["question"] for item in stored], [1])
        prompt = [p for p in complete.prompts if "You are the edu4self observer" in p][0]
        self.assertNotIn("Question 2", prompt)

    def test_a_blank_answer_cannot_be_cited(self):
        vault = self.vault(entries=[make_entry("a1", first="First answer text.", second="")])
        complete = Fake(observer=lambda prompt: {"observations": [
            observation(1, "First answer text.", "You know the first idea.", "a1"),
            observation(2, "  ", "You know the second idea.", "a1"),
        ]})

        grader.grade_attempt(vault, "a1", {}, now=NOW, complete=complete)

        self.assertEqual(complete.observer_calls, 2)
        self.assertEqual(learner.read_observations(vault), [])
        self.assertEqual(self.status(vault)["error"], "the answer quotes didn't check out")


class RetryTest(Case):
    def test_a_failed_observer_is_retried_first_and_then_dropped(self):
        vault = self.vault()
        complete = Fake(observer_error=RuntimeError("the pipe broke"))
        grader.grade_attempt(vault, "a1", {}, now=NOW, complete=complete)

        status = self.status(vault)
        self.assertEqual(status["retry"], [{"attempt": "a1", "tries": 1}])
        self.assertIs(status["running"], False)
        self.assertIs(status["ok"], False)
        self.assertEqual(status["error"], "the model didn't answer")
        self.assertNotIn("pipe", json.dumps(status))

        self.observe(vault, complete, now=LATER)
        self.assertEqual(self.status(vault)["retry"], [{"attempt": "a1", "tries": 2}])

        self.observe(vault, complete, now=LATER)
        status = self.status(vault)
        self.assertEqual(status["retry"], [])
        self.assertEqual(status["error"], "one answer could not be added to your profile")

    def test_a_retry_that_succeeds_clears_the_retry(self):
        vault = self.vault()
        failing = Fake(observer_error=RuntimeError("down"))
        grader.grade_attempt(vault, "a1", {}, now=NOW, complete=failing)
        self.assertEqual(len(self.status(vault)["retry"]), 1)

        working = Fake(observer=answers_observer())
        self.observe(vault, working, now=LATER)

        status = self.status(vault)
        self.assertEqual(status["retry"], [])
        self.assertIs(status["ok"], True)
        self.assertIsNone(status["error"])
        self.assertEqual(len(learner.read_observations(vault)), 2)

    def test_the_status_says_running_while_the_update_runs(self):
        vault = self.vault()
        seen = []

        def observer(prompt):
            seen.append(self.status(vault))
            return answers_observer()

        grader.grade_attempt(vault, "a1", {}, now=NOW, complete=Fake(observer=observer))

        self.assertIs(seen[0]["running"], True)
        self.assertIs(self.status(vault)["running"], False)


if __name__ == "__main__":
    unittest.main()
