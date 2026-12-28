import json
import os
import shutil
import socket
import sys
import tempfile
import threading
import time
import unittest
from datetime import datetime, timedelta, timezone
from unittest import mock

HERE = os.path.dirname(os.path.abspath(__file__))
ENGINE = os.path.dirname(HERE)
APP = os.path.join(ENGINE, "app")
sys.path.insert(0, APP)
sys.path.insert(0, HERE)

import gate
import learner
import llm
import postgrade
import server
from test_answer_reuse_spec import make_vault, write_json, write_text

NOW = datetime(2026, 6, 1, 12, 0, 0, tzinfo=timezone.utc)
LATER = NOW + timedelta(hours=1)

CHECK_PY = '''import sys

try:
    with open("solution.py", encoding="utf-8") as fh:
        text = fh.read()
except OSError:
    text = ""
if "ANSWER = 42" in text:
    sys.exit(0)
sys.exit(1)
'''


def write_jsonl(path, items):
    write_text(path, "".join(json.dumps(item) + "\n" for item in items))


def read_json(path):
    with open(path, encoding="utf-8") as fh:
        return json.load(fh)


def read_jsonl(path):
    if not os.path.isfile(path):
        return []
    with open(path, encoding="utf-8") as fh:
        return [json.loads(line) for line in fh if line.strip()]


def clone(value):
    return json.loads(json.dumps(value))


def empty_profile():
    return {"knows": [], "misconceptions": [], "habits": [], "said": [], "resolved": []}


def profile(updated, knows=(), misconceptions=(), habits=(), said=(), resolved=()):
    return {
        "updated": updated,
        "knows": list(knows),
        "misconceptions": list(misconceptions),
        "habits": list(habits),
        "said": list(said),
        "resolved": list(resolved),
    }


def line(line_id, text, evidence_ids, skill_id="skill-alpha"):
    return {"id": line_id, "skill_id": skill_id, "text": text, "evidence_ids": list(evidence_ids)}


def observation_record(obs_id, ts, statement, passed, kind="misconception",
                       skill_id="skill-alpha", grade_id=None):
    item = {
        "id": obs_id,
        "ts": ts,
        "kind": kind,
        "skill_id": skill_id,
        "statement": statement,
        "evidence": {"attempt": "a1", "question": 1, "quote": "First answer text."},
        "passed": passed,
    }
    if grade_id is not None:
        item["grade_id"] = grade_id
    return item


def stated_observation(obs_id, ts, statement):
    return {
        "id": obs_id,
        "ts": ts,
        "kind": "stated",
        "skill_id": None,
        "statement": statement,
        "evidence": {
            "source": "intake",
            "file": "spanish/learning-records/intake.md",
            "question": "How do you learn best?",
            "quote": "Examples help me.",
        },
    }


class Fake:
    def __init__(self, observer=None, observer_error=None, profiles=(), profile_error=None):
        self.observer = observer
        self.observer_error = observer_error
        self.profiles = list(profiles)
        self.profile_error = profile_error
        self.observer_calls = 0
        self.profile_calls = 0
        self.prompts = []

    def __call__(self, prompt, schema):
        properties = sorted((schema or {}).get("properties") or {})
        self.prompts.append({"prompt": prompt, "properties": properties})
        if "observations" in properties:
            self.observer_calls += 1
            if self.observer_error is not None:
                raise self.observer_error
            value = self.observer
            if isinstance(value, list):
                value = value.pop(0) if value else {"observations": []}
            if callable(value):
                value = value(prompt)
            return clone(value if value is not None else {"observations": []})
        if "knows" in properties:
            self.profile_calls += 1
            if self.profile_error is not None:
                raise self.profile_error
            value = self.profiles.pop(0) if self.profiles else empty_profile()
            if callable(value):
                value = value(prompt)
            return clone(value)
        return {}


class ObservePassedTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="edu4self-w2a-observe-")
        self.addCleanup(shutil.rmtree, self.tmp, ignore_errors=True)

    def test_observe_attempt_records_true_false_and_none_for_passed(self):
        vault = make_vault(tempfile.mkdtemp(dir=self.tmp))
        entry = {
            "id": "a1",
            "ts": "2026-06-01T10:00:00+00:00",
            "topic": "spanish",
            "task": "sp-01",
            "kind": "answers",
            "honor": True,
            "fields": {
                "1. Prompt 1": "alpha answer",
                "2. Prompt 2": "beta answer",
                "3. Prompt 3": "gamma answer",
                "4. Prompt 4": "delta answer",
            },
            "note": "",
            "title": "",
        }
        grade = {
            "id": "g1",
            "type": "grade",
            "attempt": "a1",
            "questions": [
                {"q": "spanish/sp-01#1", "outcome": "met"},
                {"q": "spanish/sp-01#2", "outcome": "missed"},
                {"q": "spanish/sp-01#3", "outcome": "unsure"},
                {"q": "spanish/sp-01#4"},
            ],
        }
        reply = {"observations": [
            {"kind": "strength", "skill_id": "skill-alpha", "statement": "You know alpha.",
             "evidence": {"attempt": "a1", "question": 1, "quote": "alpha answer"}},
            {"kind": "misconception", "skill_id": "skill-alpha", "statement": "You miss beta.",
             "evidence": {"attempt": "a1", "question": 2, "quote": "beta answer"}},
            {"kind": "misconception", "skill_id": "skill-alpha", "statement": "You are unsure of gamma.",
             "evidence": {"attempt": "a1", "question": 3, "quote": "gamma answer"}},
            {"kind": "misconception", "skill_id": "skill-alpha", "statement": "You left delta ungraded.",
             "evidence": {"attempt": "a1", "question": 4, "quote": "delta answer"}},
        ]}
        complete = Fake(observer=reply)
        written = learner.observe_attempt(vault, entry, grade, complete=complete, now=NOW)

        self.assertEqual(len(written), 4)
        self.assertEqual([item["passed"] for item in written], [True, False, None, None])
        stored = read_jsonl(os.path.join(vault, "_system", "observations.jsonl"))
        self.assertEqual([item["passed"] for item in stored], [True, False, None, None])
        self.assertTrue(all(item.get("grade_id") == "g1" for item in stored))


class UnsureResolveTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="edu4self-w2a-unsure-")
        self.addCleanup(shutil.rmtree, self.tmp, ignore_errors=True)

    def test_rebuild_rejects_resolving_with_an_unsure_observation_and_prompt_has_rule(self):
        vault = make_vault(tempfile.mkdtemp(dir=self.tmp))
        write_jsonl(os.path.join(vault, "_system", "observations.jsonl"), [
            observation_record("obs-old", (NOW - timedelta(hours=2)).isoformat(),
                               "You think rereading is enough.", False, grade_id="g1"),
            observation_record("obs-unsure", LATER.isoformat(),
                               "You can explain why rereading fails.", None, grade_id="g2"),
        ])
        before = profile(
            NOW.isoformat(),
            misconceptions=[line("p-old", "You think rereading is enough.", ["obs-old"])],
        )
        write_json(os.path.join(vault, "_system", "profile.json"), before)
        resolving = profile(
            None,
            resolved=[{"misconception_id": "p-old", "reason": "passed", "evidence_id": "obs-unsure"}],
        )
        complete = Fake(profiles=[resolving, resolving])

        result = learner.rebuild_profile(vault, complete=complete, now=LATER)

        self.assertEqual(complete.profile_calls, 2)
        self.assertIn(
            "An observation with passed null is still undecided (waiting on a follow-up), not a fail.",
            complete.prompts[0]["prompt"])
        self.assertIn("did not pass", complete.prompts[1]["prompt"])
        self.assertEqual(read_json(os.path.join(vault, "_system", "profile.json")), before)
        self.assertEqual(result["updated"], before["updated"])


class RegradeHelpersTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="edu4self-w2a-helpers-")
        self.addCleanup(shutil.rmtree, self.tmp, ignore_errors=True)

    def test_replaced_grade_ids_has_regrade_targets_and_superseded_grades(self):
        grades = [
            {"type": "grade", "id": "g-old-key", "topic": "spanish", "task": "sp-01",
             "attempt": "a1", "ts": "2026-06-01T09:00:00+00:00"},
            {"type": "grade", "id": "g-new-key", "topic": "spanish", "task": "sp-01",
             "attempt": "a1", "ts": "2026-06-01T10:00:00+00:00"},
            {"type": "grade", "id": "g-target", "topic": "spanish", "task": "sp-01",
             "attempt": "a2", "ts": "2026-06-01T09:00:00+00:00"},
            {"type": "grade", "id": "g-regrade", "topic": "spanish", "task": "sp-01",
             "attempt": "a3", "ts": "2026-06-01T11:00:00+00:00", "regrade_of": "g-target"},
            {"type": "grade", "id": "g-keep", "topic": "spanish", "task": "sp-01",
             "attempt": "a4", "ts": "2026-06-01T12:00:00+00:00"},
            {"type": "grade", "id": "g-empty-ref", "topic": "spanish", "task": "sp-01",
             "attempt": "a5", "ts": "2026-06-01T12:00:00+00:00", "regrade_of": ""},
            {"type": "dispute", "id": "d1", "regrade_of": "g-keep"},
        ]

        self.assertEqual(learner.replaced_grade_ids(grades), {"g-old-key", "g-target"})

    def test_active_observations_filters_replaced_grades_only(self):
        grades = [
            {"type": "grade", "id": "g-old", "topic": "spanish", "task": "sp-01",
             "attempt": "a1", "ts": "2026-06-01T09:00:00+00:00"},
            {"type": "grade", "id": "g-new", "topic": "spanish", "task": "sp-01",
             "attempt": "a1", "ts": "2026-06-01T10:00:00+00:00"},
            {"type": "grade", "id": "g-re", "topic": "spanish", "task": "sp-01",
             "attempt": "a2", "ts": "2026-06-01T10:00:00+00:00", "regrade_of": "g-other"},
        ]
        observations = [
            observation_record("obs-replaced", NOW.isoformat(), "Old idea.", False, grade_id="g-old"),
            observation_record("obs-target", NOW.isoformat(), "Target idea.", False, grade_id="g-other"),
            observation_record("obs-active", NOW.isoformat(), "Active idea.", False, grade_id="g-new"),
            observation_record("obs-no-grade", NOW.isoformat(), "Legacy idea.", False),
            stated_observation("obs-stated", NOW.isoformat(), "Examples help me."),
        ]
        before = clone(observations)

        filtered = learner.active_observations(observations, grades)
        empty_grades = learner.active_observations(observations, [])

        self.assertEqual([item["id"] for item in filtered],
                         ["obs-active", "obs-no-grade", "obs-stated"])
        self.assertEqual(observations, before)
        self.assertEqual([item["id"] for item in empty_grades],
                         ["obs-replaced", "obs-target", "obs-active", "obs-no-grade", "obs-stated"])

    def test_observed_grade_ids_stays_unfiltered(self):
        vault = make_vault(tempfile.mkdtemp(dir=self.tmp))
        write_jsonl(os.path.join(vault, "_system", "observations.jsonl"), [
            observation_record("obs-a", NOW.isoformat(), "Old idea.", False, grade_id="g-old"),
            observation_record("obs-b", LATER.isoformat(), "New idea.", False, grade_id="g-new"),
        ])
        write_jsonl(os.path.join(vault, "_system", "grades.jsonl"), [
            {"type": "grade", "id": "g-old", "topic": "spanish", "task": "sp-01",
             "attempt": "a1", "ts": NOW.isoformat()},
            {"type": "grade", "id": "g-new", "topic": "spanish", "task": "sp-01",
             "attempt": "a1", "ts": LATER.isoformat(), "regrade_of": "g-old"},
        ])

        self.assertEqual(learner.observed_grade_ids(vault), {"g-old", "g-new"})


class PruneProfileEvidenceTest(unittest.TestCase):
    def test_empty_dropped_ids_returns_old_itself(self):
        old = profile(NOW.isoformat(), misconceptions=[
            line("p-old", "You think rereading is enough.", ["obs-old"])])

        self.assertIs(learner._prune_profile_evidence(old, set()), old)
        self.assertIs(learner._prune_profile_evidence(None, {"obs-x"}), None)

    def test_prune_strips_dropped_ids_drops_empty_lines_and_resolved_without_mutating(self):
        old = profile(
            NOW.isoformat(),
            knows=[
                line("p-k1", "You know alpha.", ["obs-keep", "obs-drop"]),
                line("p-k2", "You know beta.", ["obs-drop"]),
            ],
            misconceptions=[line("p-m1", "You miss alpha.", ["obs-drop"])],
            habits=[line("p-h1", "You answer fast.", ["obs-keep"])],
            said=[line("p-s1", "You like examples.", ["obs-drop", "obs-keep2"], skill_id=None)],
            resolved=[
                {"misconception_id": "p-m-old", "reason": "passed", "evidence_id": "obs-drop"},
                {"misconception_id": "p-m-keep", "reason": "passed", "evidence_id": "obs-keep"},
            ],
        )
        before = clone(old)

        pruned = learner._prune_profile_evidence(old, {"obs-drop"})

        self.assertEqual(old, before)
        self.assertIsNot(pruned, old)
        self.assertEqual(pruned["updated"], old["updated"])
        self.assertEqual([(item["id"], item["evidence_ids"]) for item in pruned["knows"]],
                         [("p-k1", ["obs-keep"])])
        self.assertEqual(pruned["misconceptions"], [])
        self.assertEqual([item["id"] for item in pruned["habits"]], ["p-h1"])
        self.assertEqual(pruned["said"][0]["evidence_ids"], ["obs-keep2"])
        self.assertEqual([item["misconception_id"] for item in pruned["resolved"]],
                         ["p-m-keep"])


class RegradeProfileTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="edu4self-w2a-regrade-")
        self.addCleanup(shutil.rmtree, self.tmp, ignore_errors=True)

    def vault_with_regrade(self):
        vault = make_vault(tempfile.mkdtemp(dir=self.tmp))
        write_jsonl(os.path.join(vault, "_system", "observations.jsonl"), [
            observation_record("obs-replaced", NOW.isoformat(),
                               "You think rereading works.", False, grade_id="g-old"),
            observation_record("obs-surviving", (NOW - timedelta(minutes=5)).isoformat(),
                               "You think rereading works.", False, grade_id="g-new"),
        ])
        write_jsonl(os.path.join(vault, "_system", "grades.jsonl"), [
            {"type": "grade", "id": "g-old", "topic": "spanish", "task": "sp-01",
             "attempt": "a1", "ts": NOW.isoformat()},
            {"type": "grade", "id": "g-new", "topic": "spanish", "task": "sp-01",
             "attempt": "a1", "ts": LATER.isoformat(), "regrade_of": "g-old"},
        ])
        return vault

    def profile_path(self, vault):
        return os.path.join(vault, "_system", "profile.json")

    def test_drops_misconception_backed_only_by_replaced_grade_without_resolved(self):
        vault = self.vault_with_regrade()
        write_json(self.profile_path(vault), profile(
            NOW.isoformat(),
            misconceptions=[line("p-old", "You think rereading works.", ["obs-replaced"])],
        ))
        with open(os.path.join(vault, "_system", "inbox.jsonl"), "a", encoding="utf-8") as fh:
            fh.write(json.dumps({"id": "pd-hidden", "kind": "profile-dispute",
                                 "ref": "p-old", "note": "NOT-SHOWN-NOTE"}) + "\n")
        complete = Fake(profiles=[empty_profile()])

        written = learner.rebuild_profile(vault, complete=complete, now=LATER)

        self.assertEqual(complete.profile_calls, 1)
        prompt = complete.prompts[0]["prompt"]
        self.assertNotIn("pd-hidden", prompt)
        self.assertNotIn("NOT-SHOWN-NOTE", prompt)
        self.assertNotIn("p-old", prompt)
        self.assertNotIn("obs-replaced", prompt)
        self.assertEqual(written["updated"], LATER.isoformat(timespec="seconds"))
        self.assertEqual(written["misconceptions"], [])
        self.assertEqual(read_json(self.profile_path(vault)), written)
        raw_ids = [item["id"] for item in read_jsonl(
            os.path.join(vault, "_system", "observations.jsonl"))]
        self.assertEqual(raw_ids, ["obs-replaced", "obs-surviving"])

    def test_keeps_requiring_misconception_with_surviving_observation(self):
        vault = self.vault_with_regrade()
        write_json(self.profile_path(vault), profile(
            NOW.isoformat(),
            misconceptions=[line("p-keep", "You think rereading works.",
                                 ["obs-replaced", "obs-surviving"])],
        ))
        complete = Fake(profiles=[empty_profile(), empty_profile()])
        rejected = []

        result = learner.rebuild_profile(vault, complete=complete, now=LATER,
                                         on_reject=lambda: rejected.append(True))

        self.assertEqual(complete.profile_calls, 2)
        self.assertIn("p-keep is gone without a resolved entry", complete.prompts[1]["prompt"])
        self.assertNotIn("obs-replaced", complete.prompts[0]["prompt"])
        self.assertEqual(rejected, [True])
        self.assertEqual([item["id"] for item in result["misconceptions"]], ["p-keep"])
        self.assertEqual(result["misconceptions"][0]["evidence_ids"], ["obs-surviving"])
        self.assertEqual(result["updated"], LATER.isoformat(timespec="seconds"))
        self.assertEqual(read_json(self.profile_path(vault)), result)

    def test_rejects_profile_citing_a_replaced_observation_id(self):
        vault = self.vault_with_regrade()
        write_json(self.profile_path(vault), profile(
            NOW.isoformat(),
            misconceptions=[line("p-old", "You think rereading works.", ["obs-replaced"])],
        ))
        bad = profile(None, knows=[line(None, "You know alpha.", ["obs-replaced"])])
        complete = Fake(profiles=[bad, bad])

        result = learner.rebuild_profile(vault, complete=complete, now=LATER)

        self.assertEqual(complete.profile_calls, 2)
        self.assertIn("obs-replaced is not an observation", complete.prompts[1]["prompt"])
        self.assertEqual(result["knows"], [])
        self.assertEqual(result["misconceptions"], [])
        self.assertEqual(result["updated"], LATER.isoformat(timespec="seconds"))
        self.assertEqual(read_json(self.profile_path(vault)), result)


class RebuildFallbackTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="edu4self-w2a-fallback-")
        self.addCleanup(shutil.rmtree, self.tmp, ignore_errors=True)

    def profile_path(self, vault):
        return os.path.join(vault, "_system", "profile.json")

    def test_failure_with_dropped_ids_writes_effective_old_and_calls_on_reject(self):
        vault = make_vault(tempfile.mkdtemp(dir=self.tmp))
        write_jsonl(os.path.join(vault, "_system", "observations.jsonl"), [
            observation_record("obs-replaced", NOW.isoformat(),
                               "You think rereading works.", False, grade_id="g-old"),
        ])
        write_jsonl(os.path.join(vault, "_system", "grades.jsonl"), [
            {"type": "grade", "id": "g-old", "topic": "spanish", "task": "sp-01",
             "attempt": "a1", "ts": NOW.isoformat()},
            {"type": "grade", "id": "g-new", "topic": "spanish", "task": "sp-01",
             "attempt": "a1", "ts": LATER.isoformat(), "regrade_of": "g-old"},
        ])
        write_json(self.profile_path(vault), profile(
            NOW.isoformat(),
            misconceptions=[line("p-old", "You think rereading works.", ["obs-replaced"])],
        ))
        complete = Fake(profile_error=RuntimeError("profiler down"))
        rejected = []

        result = learner.rebuild_profile(vault, complete=complete, now=LATER,
                                         on_reject=lambda: rejected.append(True))

        self.assertEqual(complete.profile_calls, 2)
        self.assertEqual(rejected, [True])
        self.assertEqual(result["misconceptions"], [])
        self.assertEqual(result["updated"], LATER.isoformat(timespec="seconds"))
        self.assertEqual(read_json(self.profile_path(vault)), result)

    def test_failure_without_dropped_ids_does_not_overwrite_profile(self):
        vault = make_vault(tempfile.mkdtemp(dir=self.tmp))
        write_jsonl(os.path.join(vault, "_system", "observations.jsonl"), [
            observation_record("obs-keep", NOW.isoformat(),
                               "You think rereading works.", False, grade_id="g-keep"),
        ])
        write_jsonl(os.path.join(vault, "_system", "grades.jsonl"), [
            {"type": "grade", "id": "g-keep", "topic": "spanish", "task": "sp-01",
             "attempt": "a1", "ts": NOW.isoformat()},
        ])
        before = profile(
            NOW.isoformat(),
            misconceptions=[line("p-old", "You think rereading works.", ["obs-keep"])],
        )
        write_json(self.profile_path(vault), before)
        complete = Fake(profile_error=RuntimeError("profiler down"))
        rejected = []

        result = learner.rebuild_profile(vault, complete=complete, now=LATER,
                                         on_reject=lambda: rejected.append(True))

        self.assertEqual(complete.profile_calls, 2)
        self.assertEqual(rejected, [True])
        self.assertEqual(result, before)
        self.assertEqual(result["updated"], before["updated"])
        self.assertEqual(read_json(self.profile_path(vault)), before)


class PostgradeRegradeRebuildTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="edu4self-w2a-postgrade-")
        self.addCleanup(shutil.rmtree, self.tmp, ignore_errors=True)
        postgrade.RUNNING = False
        postgrade.AGAIN = False

    def regrade_vault(self):
        vault = make_vault(tempfile.mkdtemp(dir=self.tmp))
        write_jsonl(os.path.join(vault, "_system", "observations.jsonl"), [
            observation_record("obs-old", NOW.isoformat(),
                               "You miss the first idea.", False, grade_id="g-old"),
        ])
        write_jsonl(os.path.join(vault, "_system", "grades.jsonl"), [
            {"type": "grade", "id": "g-old", "attempt": "a1", "topic": "spanish",
             "task": "sp-01", "ts": NOW.isoformat(),
             "questions": [{"q": "spanish/sp-01#1", "skill": "skill-alpha", "outcome": "missed"}]},
            {"type": "grade", "id": "g-new", "attempt": "a1", "topic": "spanish",
             "task": "sp-01", "ts": LATER.isoformat(), "regrade_of": "g-old",
             "questions": [{"q": "spanish/sp-01#1", "skill": "skill-alpha", "outcome": "met"}]},
        ])
        write_json(os.path.join(vault, "_system", "postgrade.json"), {"through": 1})
        write_json(os.path.join(vault, "_system", "profile.json"), profile(
            NOW.isoformat(),
            misconceptions=[line("p-old", "You miss the first idea.", ["obs-old"])],
        ))
        return vault

    def test_regrade_rebuilds_profile_when_observer_returns_empty_list(self):
        vault = self.regrade_vault()
        complete = Fake(profiles=[empty_profile()])

        with mock.patch.object(learner, "observe_attempt", return_value=[]) as observe:
            count = postgrade.run_pending(vault, {}, complete=complete, now=LATER)

        self.assertEqual(count, 1)
        self.assertEqual(observe.call_count, 1)
        self.assertEqual(complete.profile_calls, 1)
        written = read_json(os.path.join(vault, "_system", "profile.json"))
        self.assertEqual(written["misconceptions"], [])
        self.assertEqual(written["updated"], LATER.isoformat(timespec="seconds"))

    def test_regrade_rebuilds_profile_when_observer_fails(self):
        vault = self.regrade_vault()
        complete = Fake(observer_error=RuntimeError("observer down"),
                        profiles=[empty_profile()])

        count = postgrade.run_pending(vault, {}, complete=complete, now=LATER)

        self.assertEqual(count, 1)
        self.assertEqual(complete.observer_calls, 2)
        self.assertEqual(complete.profile_calls, 1)
        written = read_json(os.path.join(vault, "_system", "profile.json"))
        self.assertEqual(written["misconceptions"], [])
        self.assertEqual(written["updated"], LATER.isoformat(timespec="seconds"))


class GateRecheckTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="edu4self-w2a-gate-")
        self.addCleanup(shutil.rmtree, self.tmp, ignore_errors=True)
        self.vault = os.path.join(self.tmp, "vault")
        os.makedirs(self.vault, exist_ok=True)

    def task_entry(self, task_id, with_exercise=True):
        item = {"id": task_id, "kind": "lesson", "status": "todo",
                "label": task_id, "title": task_id}
        if with_exercise:
            item["exercise"] = "spanish/exercises/" + task_id
        return item

    def set_tasks(self, tasks):
        write_json(os.path.join(self.vault, "_system", "state.json"), {
            "schema": 2,
            "topics": [{"id": "spanish", "title": "Spanish", "path": "spanish", "queue": tasks}],
        })

    def write_exercise(self, task_id, starter="ANSWER = 0\n", reference="ANSWER = 42\n"):
        folder = os.path.join(self.vault, "spanish", "exercises", task_id)
        write_text(os.path.join(folder, "check.py"), CHECK_PY)
        write_text(os.path.join(folder, "solution.py"), starter)
        write_text(os.path.join(self.vault, "_system", "solutions", "spanish", task_id,
                                "solution.py"), reference)

    def gate_path(self, task_id):
        return os.path.join(self.vault, "_system", "gate", task_id + ".json")

    def record(self, task_id, **overrides):
        problem = "reference solution fails the checker: old bug"
        record = {
            "task": task_id,
            "at": "2026-06-01T09:00:00+00:00",
            "status": "fail",
            "exercise": {"starter": "fails", "reference": "passes", "problems": [problem]},
            "key_audit": {"status": "ok", "flagged": [], "problems": [], "notes": []},
            "taught_audit": {"status": "ok", "flagged": [], "problems": [], "notes": []},
            "step_trace": {"problems": []},
            "problems": [problem],
            "notes": ["kept note"],
        }
        record.update(overrides)
        return record

    def write_gate(self, task_id, record):
        write_json(self.gate_path(task_id), record)

    def test_clears_exercise_only_failure_to_ok_and_preserves_fields(self):
        self.set_tasks([self.task_entry("sp-01")])
        self.write_exercise("sp-01")
        old = self.record("sp-01")
        self.write_gate("sp-01", old)

        cleared = gate.recheck_held_exercises(self.vault, now=NOW)

        self.assertEqual(cleared, ["sp-01"])
        record = read_json(self.gate_path("sp-01"))
        self.assertEqual(record["status"], "ok")
        self.assertEqual(record["problems"], [])
        self.assertEqual(record["exercise"]["starter"], "fails")
        self.assertEqual(record["exercise"]["reference"], "passes")
        self.assertEqual(record["exercise"]["problems"], [])
        self.assertEqual(record["at"], NOW.isoformat(timespec="seconds"))
        self.assertEqual(record["task"], "sp-01")
        self.assertEqual(record["key_audit"], old["key_audit"])
        self.assertEqual(record["taught_audit"], old["taught_audit"])
        self.assertEqual(record["step_trace"], old["step_trace"])
        self.assertEqual(record["notes"], old["notes"])

    def test_records_error_status_when_key_or_taught_audit_had_error(self):
        self.set_tasks([self.task_entry("sp-01"), self.task_entry("sp-02")])
        self.write_exercise("sp-01")
        self.write_exercise("sp-02")
        key_error = self.record("sp-01", key_audit={
            "status": "error", "flagged": [], "problems": [], "notes": ["no model available"]})
        taught_error = self.record("sp-02", taught_audit={
            "status": "error", "flagged": [], "problems": [], "notes": ["no model available"]})
        self.write_gate("sp-01", key_error)
        self.write_gate("sp-02", taught_error)

        cleared = gate.recheck_held_exercises(self.vault, now=NOW)

        self.assertEqual(cleared, ["sp-01", "sp-02"])
        first = read_json(self.gate_path("sp-01"))
        self.assertEqual(first["status"], "error")
        self.assertEqual(first["problems"], [])
        self.assertEqual(first["exercise"]["problems"], [])
        self.assertEqual(first["key_audit"], key_error["key_audit"])
        second = read_json(self.gate_path("sp-02"))
        self.assertEqual(second["status"], "error")
        self.assertEqual(second["problems"], [])
        self.assertEqual(second["exercise"]["problems"], [])
        self.assertEqual(second["taught_audit"], taught_error["taught_audit"])

    def test_leaves_record_untouched_when_another_check_also_failed(self):
        self.set_tasks([self.task_entry("sp-01"), self.task_entry("sp-02"),
                        self.task_entry("sp-03"), self.task_entry("sp-04")])
        for task_id in ("sp-01", "sp-02", "sp-03", "sp-04"):
            self.write_exercise(task_id)
        problem = "reference solution fails the checker: old bug"
        key_fail = self.record("sp-01",
                               key_audit={"status": "fail", "flagged": [],
                                          "problems": ["key problem"], "notes": []})
        taught_fail = self.record("sp-02",
                                  taught_audit={"status": "fail", "flagged": [],
                                                "problems": ["taught problem"], "notes": []})
        trace_fail = self.record("sp-03",
                                 step_trace={"problems": ["trace 1: no run"]})
        mismatch = self.record("sp-04", problems=[problem, "extra problem"])
        records = {"sp-01": key_fail, "sp-02": taught_fail,
                   "sp-03": trace_fail, "sp-04": mismatch}
        for task_id, record in records.items():
            self.write_gate(task_id, record)

        with mock.patch.object(gate, "exercise_check",
                               side_effect=AssertionError("must not run")):
            cleared = gate.recheck_held_exercises(self.vault, now=NOW)

        self.assertEqual(cleared, [])
        for task_id, before in records.items():
            self.assertEqual(read_json(self.gate_path(task_id)), before)

    def test_leaves_corrupt_and_non_dict_gate_files_untouched(self):
        self.set_tasks([self.task_entry("sp-01")])
        self.write_exercise("sp-01")
        self.write_gate("sp-01", self.record("sp-01"))
        gate_dir = os.path.join(self.vault, "_system", "gate")
        broken_path = os.path.join(gate_dir, "broken.json")
        list_path = os.path.join(gate_dir, "list.json")
        string_path = os.path.join(gate_dir, "string.json")
        write_text(broken_path, "{not json")
        write_text(list_path, "[1, 2, 3]")
        write_text(string_path, '"just a string"')

        cleared = gate.recheck_held_exercises(self.vault, now=NOW)

        self.assertEqual(cleared, ["sp-01"])
        self.assertEqual(read_json(self.gate_path("sp-01"))["status"], "ok")
        with open(broken_path, encoding="utf-8") as fh:
            self.assertEqual(fh.read(), "{not json")
        self.assertEqual(read_json(list_path), [1, 2, 3])
        self.assertEqual(read_json(string_path), "just a string")

    def test_leaves_record_untouched_when_new_starter_is_skipped_and_old_was_not(self):
        self.set_tasks([self.task_entry("sp-01")])
        self.write_exercise("sp-01")
        old = self.record("sp-01")
        self.write_gate("sp-01", old)

        with mock.patch.object(gate, "exercise_check", return_value={
                "starter": "skipped", "reference": "passes", "problems": []}):
            cleared = gate.recheck_held_exercises(self.vault, now=NOW)

        self.assertEqual(cleared, [])
        self.assertEqual(read_json(self.gate_path("sp-01")), old)

    def test_race_guard_skips_write_when_gate_file_changes_between_read_and_write(self):
        self.set_tasks([self.task_entry("sp-01")])
        self.write_exercise("sp-01")
        self.write_gate("sp-01", self.record("sp-01"))
        newer = self.record("sp-01", at="2026-06-01T10:00:00+00:00",
                            notes=["written by a newer gate run"])

        def exercise_check(vault, task):
            write_json(self.gate_path("sp-01"), newer)
            return {"starter": "fails", "reference": "passes", "problems": []}

        with mock.patch.object(gate, "exercise_check", side_effect=exercise_check):
            cleared = gate.recheck_held_exercises(self.vault, now=NOW)

        self.assertEqual(cleared, [])
        self.assertEqual(read_json(self.gate_path("sp-01")), newer)

    def test_skips_missing_task_and_task_without_exercise(self):
        self.set_tasks([self.task_entry("sp-01", with_exercise=False)])
        missing = self.record("sp-03")
        no_exercise = self.record("sp-01")
        self.write_gate("sp-03", missing)
        self.write_gate("sp-01", no_exercise)

        cleared = gate.recheck_held_exercises(self.vault, now=NOW)

        self.assertEqual(cleared, [])
        self.assertEqual(read_json(self.gate_path("sp-03")), missing)
        self.assertEqual(read_json(self.gate_path("sp-01")), no_exercise)

    def test_uses_filename_stem_when_record_has_no_task(self):
        self.set_tasks([self.task_entry("sp-01")])
        self.write_exercise("sp-01")
        record = self.record("sp-01")
        del record["task"]
        self.write_gate("sp-01", record)

        cleared = gate.recheck_held_exercises(self.vault, now=NOW)

        self.assertEqual(cleared, ["sp-01"])
        self.assertEqual(read_json(self.gate_path("sp-01"))["status"], "ok")


def free_port():
    sock = socket.socket()
    try:
        sock.bind(("127.0.0.1", 0))
        return sock.getsockname()[1]
    finally:
        sock.close()


class ServerStartupRecheckTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="edu4self-w2a-server-")
        self.addCleanup(shutil.rmtree, self.tmp, ignore_errors=True)

    def build_vault(self):
        vault = make_vault(tempfile.mkdtemp(dir=self.tmp))
        state_path = os.path.join(vault, "_system", "state.json")
        state = read_json(state_path)
        state["topics"][0]["queue"][0]["exercise"] = "spanish/exercises/sp-01"
        write_json(state_path, state)
        folder = os.path.join(vault, "spanish", "exercises", "sp-01")
        write_text(os.path.join(folder, "check.py"), CHECK_PY)
        write_text(os.path.join(folder, "solution.py"), "ANSWER = 0\n")
        write_text(os.path.join(vault, "_system", "solutions", "spanish", "sp-01",
                                "solution.py"), "ANSWER = 42\n")
        problem = "reference solution fails the checker: old bug"
        write_json(os.path.join(vault, "_system", "gate", "sp-01.json"), {
            "task": "sp-01",
            "at": "2026-06-01T09:00:00+00:00",
            "status": "fail",
            "exercise": {"starter": "fails", "reference": "passes", "problems": [problem]},
            "key_audit": {"status": "ok", "flagged": [], "problems": [], "notes": []},
            "taught_audit": {"status": "ok", "flagged": [], "problems": [], "notes": []},
            "step_trace": {"problems": []},
            "problems": [problem],
            "notes": [],
        })
        return vault

    def test_startup_recheck_clears_stale_exercise_hold_without_calling_a_model(self):
        vault = self.build_vault()
        calls = []

        def fail_model(*args, **kwargs):
            calls.append(args)
            raise AssertionError("model called")

        with mock.patch.object(llm, "complete_json", side_effect=fail_model):
            httpd = server.make_server(vault, free_port())
        try:
            gate_path = os.path.join(vault, "_system", "gate", "sp-01.json")
            deadline = time.time() + 5
            record = None
            while time.time() < deadline:
                try:
                    record = read_json(gate_path)
                except (OSError, ValueError):
                    record = None
                if isinstance(record, dict) and record.get("status") == "ok":
                    break
                time.sleep(0.05)
        finally:
            httpd.server_close()

        self.assertIsInstance(record, dict)
        self.assertEqual(record.get("status"), "ok")
        self.assertEqual(record.get("problems"), [])
        self.assertEqual(calls, [])

    def test_startup_recheck_runs_in_the_background(self):
        vault = self.build_vault()
        started = threading.Event()
        release = threading.Event()

        def slow_recheck(root):
            started.set()
            release.wait(5)
            return []

        with mock.patch.object(gate, "recheck_held_exercises", side_effect=slow_recheck):
            httpd = server.make_server(vault, free_port())
        try:
            self.assertTrue(started.wait(5), "the startup recheck never started")
        finally:
            release.set()
            httpd.server_close()


if __name__ == "__main__":
    unittest.main()
