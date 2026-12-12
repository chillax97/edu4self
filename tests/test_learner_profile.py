import http.client
import json
import os
import shutil
import socket
import sys
import tempfile
import threading
import unittest
from datetime import datetime, timedelta, timezone

HERE = os.path.dirname(os.path.abspath(__file__))
ENGINE = os.path.dirname(HERE)
APP = os.path.join(ENGINE, "app")
sys.path.insert(0, APP)
sys.path.insert(0, HERE)

import evidence
import grader
import learner
import server
import submissions
from test_answer_reuse_spec import add_attempt, make_entry, make_vault
from vault import Vault

NOW = datetime(2026, 6, 1, 12, 0, 0, tzinfo=timezone.utc)
LATER = NOW + timedelta(hours=1)


def write_text(path, text):
    parent = os.path.dirname(path)
    if parent:
        os.makedirs(parent, exist_ok=True)
    with open(path, "w", encoding="utf-8") as fh:
        fh.write(text)


def write_json(path, data):
    write_text(path, json.dumps(data, indent=1))


def read_json(path):
    with open(path, encoding="utf-8") as fh:
        return json.load(fh)


def clone(value):
    return json.loads(json.dumps(value))


def checklist(first=True, second=True, teach="Here is the idea again, with an example."):
    return {
        "title": "Graded",
        "detail": "Checked against the key.",
        "teach": teach,
        "questions": [
            {"n": 1, "points": {"1a": first, "1b": True}, "errors": []},
            {"n": 2, "points": {"2a": second}, "errors": []},
        ],
        "follow_up": None,
    }


def observation(kind, number, quote, statement, skill=None, attempt="a1"):
    return {
        "kind": kind,
        "skill_id": skill,
        "statement": statement,
        "evidence": {"attempt": attempt, "question": number, "quote": quote},
    }


class Script:
    def __init__(self, grades=(), observations=(), profiles=(), observer_error=None, profile_error=None):
        self.grades = list(grades)
        self.observations = list(observations)
        self.profiles = list(profiles)
        self.observer_error = observer_error
        self.profile_error = profile_error
        self.observer_calls = 0
        self.profile_calls = 0
        self.grade_calls = 0
        self.prompts = []

    def __call__(self, prompt, schema):
        properties = (schema or {}).get("properties") or {}
        self.prompts.append({"prompt": prompt, "properties": sorted(properties)})
        if "observations" in properties:
            self.observer_calls += 1
            if self.observer_error is not None:
                raise self.observer_error
            item = self.observations.pop(0) if self.observations else {"observations": []}
            return item() if callable(item) else clone(item)
        if "knows" in properties:
            self.profile_calls += 1
            if self.profile_error is not None:
                raise self.profile_error
            item = self.profiles.pop(0) if self.profiles else {
                "knows": [], "misconceptions": [], "habits": [], "resolved": []}
            return item() if callable(item) else clone(item)
        self.grade_calls += 1
        return clone(self.grades.pop(0)) if self.grades else {}


def profile(*, knows=(), misconceptions=(), habits=(), resolved=()):
    return {"knows": list(knows), "misconceptions": list(misconceptions),
            "habits": list(habits), "resolved": list(resolved)}


def line(line_id, text, evidence_ids, skill_id=None):
    return {"id": line_id, "skill_id": skill_id, "text": text, "evidence_ids": list(evidence_ids)}


def obs_line(obs_id, statement, ts, passed, skill_id=None, quote="First answer text.", number=1, attempt="a1"):
    return {"id": obs_id, "ts": ts, "kind": "misconception", "skill_id": skill_id,
            "statement": statement,
            "evidence": {"attempt": attempt, "question": number, "quote": quote}, "passed": passed}


class LearnerCase(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="edu4self-profile-")
        self.addCleanup(shutil.rmtree, self.tmp, ignore_errors=True)

    def vault(self):
        return make_vault(tempfile.mkdtemp(dir=self.tmp))

    def grade(self, vault, attempt, complete, now=NOW):
        return grader.grade_attempt(vault, attempt, {}, now=now, complete=complete)

    def observations(self, vault):
        return learner.read_observations(vault)

    def profile_file(self, vault):
        return os.path.join(vault, "_system", "profile.json")


class ObservationCheckTest(LearnerCase):
    def test_a_quote_outside_the_answer_is_rejected_and_written_nowhere(self):
        vault = self.vault()
        bad = {"observations": [
            observation("strength", 1, "words the learner never wrote", "You know the first idea."),
            observation("misconception", 2, "Second answer text.", "You think the second idea is wrong."),
        ]}
        complete = Script(grades=[checklist()], observations=[bad, bad])
        result = self.grade(vault, "a1", complete)

        self.assertEqual(result["grade"]["attempt"], "a1")
        self.assertEqual(complete.observer_calls, 2)
        self.assertEqual(self.observations(vault), [])
        self.assertFalse(os.path.exists(os.path.join(vault, "_system", "observations.jsonl")))

    def test_a_graded_question_without_an_observation_triggers_the_retry(self):
        vault = self.vault()
        partial = {"observations": [
            observation("strength", 1, "First answer text.", "You know the first idea."),
        ]}
        full = {"observations": [
            observation("strength", 1, "First answer text.", "You know the first idea."),
            observation("misconception", 2, "Second answer text.", "You still mix up the second idea."),
        ]}
        complete = Script(grades=[checklist()], observations=[partial, full])
        self.grade(vault, "a1", complete)

        self.assertEqual(complete.observer_calls, 2)
        retries = [item["prompt"] for item in complete.prompts if "previous JSON was rejected" in item["prompt"]]
        self.assertTrue(retries)
        self.assertIn("no observation covers question 2", retries[0])
        stored = self.observations(vault)
        self.assertEqual(len(stored), 2)
        self.assertEqual([item["evidence"]["question"] for item in stored], [1, 2])

    def test_the_engine_fills_the_id_time_and_pass(self):
        vault = self.vault()
        complete = Script(grades=[checklist(second=False)], observations=[{"observations": [
            observation("strength", 1, "First answer text.", "You know the first idea.", skill="skill-alpha"),
            observation("misconception", 2, "Second answer text.", "You miss the second idea."),
        ]}])
        self.grade(vault, "a1", complete)

        stored = self.observations(vault)
        self.assertRegex(stored[0]["id"], r"^obs-[0-9a-f]{12}$")
        self.assertEqual(stored[0]["ts"], NOW.isoformat(timespec="seconds"))
        self.assertIs(stored[0]["passed"], True)
        self.assertIs(stored[1]["passed"], False)
        self.assertEqual(stored[0]["evidence"]["attempt"], "a1")


class ProfileCheckTest(LearnerCase):
    def seeded_vault(self):
        vault = self.vault()
        write_text(os.path.join(vault, "_system", "observations.jsonl"),
                   json.dumps(obs_line("obs-old", "You think rereading is enough.", NOW.isoformat(),
                                       False, skill_id="skill-alpha")) + "\n")
        write_json(self.profile_file(vault), {
            "updated": NOW.isoformat(),
            "knows": [],
            "misconceptions": [line("p-old", "You think rereading is enough.",
                                    ["obs-old"], skill_id="skill-alpha")],
            "habits": [],
            "resolved": [],
        })
        return vault

    def test_a_misconception_that_vanishes_without_resolved_keeps_the_old_profile(self):
        vault = self.seeded_vault()
        before = read_json(self.profile_file(vault))
        dropped = profile()
        complete = Script(profiles=[dropped, dropped])
        result = learner.rebuild_profile(vault, complete=complete, now=LATER)

        self.assertEqual(complete.profile_calls, 2)
        self.assertIn("p-old is gone without a resolved entry", complete.prompts[1]["prompt"])
        self.assertEqual(read_json(self.profile_file(vault)), before)
        self.assertEqual(result["updated"], before["updated"])

    def test_a_passing_observation_that_is_newer_resolves_a_misconception(self):
        vault = self.seeded_vault()
        later_obs = obs_line("obs-new", "You can say why rereading fails.", LATER.isoformat(),
                             True, skill_id="skill-alpha")
        with open(os.path.join(vault, "_system", "observations.jsonl"), "a", encoding="utf-8") as fh:
            fh.write(json.dumps(later_obs) + "\n")
        resolved = profile(resolved=[{"misconception_id": "p-old", "reason": "passed",
                                      "evidence_id": "obs-new"}])
        complete = Script(profiles=[resolved])
        written = learner.rebuild_profile(vault, complete=complete, now=LATER)

        self.assertEqual(written["resolved"][0]["evidence_id"], "obs-new")
        self.assertEqual(written["misconceptions"], [])
        self.assertEqual(read_json(self.profile_file(vault))["resolved"], written["resolved"])

    def test_an_older_passing_observation_does_not_resolve(self):
        vault = self.seeded_vault()
        older = obs_line("obs-new", "You can say why rereading fails.",
                         (NOW - timedelta(hours=1)).isoformat(), True, skill_id="skill-alpha")
        with open(os.path.join(vault, "_system", "observations.jsonl"), "a", encoding="utf-8") as fh:
            fh.write(json.dumps(older) + "\n")
        resolved = profile(resolved=[{"misconception_id": "p-old", "reason": "passed",
                                      "evidence_id": "obs-new"}])
        complete = Script(profiles=[resolved, resolved])
        learner.rebuild_profile(vault, complete=complete, now=LATER)

        self.assertEqual(complete.profile_calls, 2)
        self.assertIn("not newer than its evidence", complete.prompts[1]["prompt"])
        self.assertEqual(read_json(self.profile_file(vault))["resolved"], [])

    def test_a_matching_dispute_resolves_a_misconception(self):
        vault = self.seeded_vault()
        with open(os.path.join(vault, "_system", "inbox.jsonl"), "a", encoding="utf-8") as fh:
            fh.write(json.dumps({"id": "pd1", "kind": "profile-dispute", "ref": "p-old",
                                 "note": "I do not think that any more."}) + "\n")
        resolved = profile(resolved=[{"misconception_id": "p-old", "reason": "disputed",
                                      "evidence_id": "pd1"}])
        complete = Script(profiles=[resolved])
        written = learner.rebuild_profile(vault, complete=complete, now=LATER)

        self.assertEqual(written["resolved"][0]["reason"], "disputed")
        self.assertEqual(written["misconceptions"], [])

    def test_a_dispute_about_another_line_does_not_resolve(self):
        vault = self.seeded_vault()
        with open(os.path.join(vault, "_system", "inbox.jsonl"), "a", encoding="utf-8") as fh:
            fh.write(json.dumps({"id": "pd1", "kind": "profile-dispute", "ref": "p-other",
                                 "note": "Wrong."}) + "\n")
        resolved = profile(resolved=[{"misconception_id": "p-old", "reason": "disputed",
                                      "evidence_id": "pd1"}])
        complete = Script(profiles=[resolved, resolved])
        learner.rebuild_profile(vault, complete=complete, now=LATER)

        self.assertEqual(complete.profile_calls, 2)
        self.assertIn("cites no dispute about it", complete.prompts[1]["prompt"])


class GradeHookTest(LearnerCase):
    def test_an_observer_error_does_not_fail_the_grade(self):
        vault = self.vault()
        complete = Script(grades=[checklist()], observer_error=RuntimeError("observer is down"))
        result = self.grade(vault, "a1", complete)

        self.assertEqual(result["grade"]["attempt"], "a1")
        self.assertIs(result["grade"]["passed"], True)
        self.assertEqual(self.observations(vault), [])

    def test_the_grade_returns_before_the_observer_and_profiler_run(self):
        vault = self.vault()
        complete = Script(grades=[checklist(second=False)], observations=[{"observations": [
            observation("strength", 1, "First answer text.", "You know the first idea."),
            observation("misconception", 2, "Second answer text.", "You miss the second idea."),
        ]}])
        deferred = []
        result = grader.grade_attempt(vault, "a1", {}, now=NOW, complete=complete, later=deferred.append)

        self.assertEqual(result["grade"]["attempt"], "a1")
        self.assertEqual((complete.observer_calls, complete.profile_calls), (0, 0))
        self.assertEqual(len(deferred), 1)
        deferred[0]()
        self.assertEqual((complete.observer_calls, complete.profile_calls), (1, 1))
        self.assertEqual(len(self.observations(vault)), 2)

    def test_a_fully_reused_grade_runs_neither_the_observer_nor_the_profiler(self):
        vault = self.vault()
        first = Script(grades=[checklist()], observations=[{"observations": [
            observation("strength", 1, "First answer text.", "You know the first idea."),
            observation("strength", 2, "Second answer text.", "You know the second idea."),
        ]}])
        self.grade(vault, "a1", first)
        observer_after_first = first.observer_calls
        profile_after_first = first.profile_calls
        self.assertEqual(observer_after_first, 1)

        add_attempt(vault, make_entry("b1"))
        second = Script(grades=[checklist()])
        reused = self.grade(vault, "b1", second)

        self.assertEqual(second.grade_calls, 0)
        self.assertEqual(second.observer_calls, 0)
        self.assertEqual(second.profile_calls, 0)
        self.assertEqual(reused["grade"]["reused"], first_id(vault))
        self.assertEqual(first.observer_calls, observer_after_first)
        self.assertEqual(first.profile_calls, profile_after_first)


def first_id(vault):
    with open(os.path.join(vault, "_system", "grades.jsonl"), encoding="utf-8") as fh:
        return [json.loads(line) for line in fh if line.strip()][0]["id"]


class E3ScenarioTest(LearnerCase):
    def test_unfixed_misconceptions_stay_and_fixed_ones_need_evidence(self):
        vault = self.vault()
        first = make_entry("a1", first="Rereading is enough to remember it.",
                           second="A test only measures what you know.")
        write_text(os.path.join(vault, "_system", "inbox.jsonl"), json.dumps(first) + "\n")

        a1_observations = {"observations": [
            observation("misconception", 1, "Rereading is enough",
                        "You think rereading is enough to remember.", skill="skill-alpha", attempt="a1"),
            observation("misconception", 2, "only measures",
                        "You think a test only measures what you know.", attempt="a1"),
        ]}

        def first_profile():
            found = {item["statement"]: item["id"] for item in learner.read_observations(vault)}
            return profile(misconceptions=[
                line(None, "You think rereading is enough to remember.",
                     [found["You think rereading is enough to remember."]], skill_id="skill-alpha"),
                line(None, "You think a test only measures what you know.",
                     [found["You think a test only measures what you know."]]),
            ])

        first_run = Script(grades=[checklist(first=False, second=False)],
                           observations=[a1_observations], profiles=[first_profile])
        self.grade(vault, "a1", first_run, now=NOW)
        stored = read_json(self.profile_file(vault))
        first_ids = {item["text"]: item["id"] for item in stored["misconceptions"]}
        self.assertEqual(len(first_ids), 2)
        for line_id in first_ids.values():
            self.assertRegex(line_id, r"^p-[0-9a-f]{12}$")
        rereading_id = first_ids["You think rereading is enough to remember."]
        test_id = first_ids["You think a test only measures what you know."]

        second = make_entry("a2", first="Testing yourself builds memory better.",
                            second="A test only measures what you know.")
        add_attempt(vault, second)
        a2_observations = {"observations": [
            observation("strength", 1, "builds memory better",
                        "You can explain that testing yourself builds memory.", skill="skill-alpha", attempt="a2"),
            observation("misconception", 2, "only measures",
                        "You still think a test only measures what you know.", attempt="a2"),
        ]}

        def second_profile():
            found = {item["statement"]: item for item in learner.read_observations(vault)}
            fixed = found["You can explain that testing yourself builds memory."]
            planted = found["You think a test only measures what you know."]
            still = found["You still think a test only measures what you know."]
            return profile(
                knows=[line(None, "You can explain that testing yourself builds memory.",
                            [fixed["id"]], skill_id="skill-alpha")],
                misconceptions=[line(test_id, "You think a test only measures what you know.",
                                     [planted["id"], still["id"]])],
                resolved=[{"misconception_id": rereading_id, "reason": "passed",
                           "evidence_id": fixed["id"]}],
            )

        second_run = Script(grades=[checklist(first=True, second=False)],
                            observations=[a2_observations], profiles=[second_profile])
        self.grade(vault, "a2", second_run, now=LATER)

        final = read_json(self.profile_file(vault))
        self.assertEqual([item["id"] for item in final["misconceptions"]], [test_id])
        self.assertEqual(final["resolved"][0]["misconception_id"], rereading_id)
        self.assertEqual(final["resolved"][0]["reason"], "passed")
        self.assertRegex(final["knows"][0]["id"], r"^p-[0-9a-f]{12}$")
        self.assertEqual(final["knows"][0]["evidence_ids"][0],
                         final["resolved"][0]["evidence_id"])
        self.assertEqual(len(final["misconceptions"][0]["evidence_ids"]), 2)

        observer_prompts = [item["prompt"] for item in second_run.prompts if item["properties"] == ["observations"]]
        self.assertTrue(observer_prompts)
        for prompt in observer_prompts:
            self.assertNotIn(rereading_id, prompt)
            self.assertNotIn(test_id, prompt)
            self.assertNotIn("resolved", prompt)
        profiler_prompts = [item["prompt"] for item in second_run.prompts if "knows" in item["properties"]]
        self.assertIn("The current profile:", profiler_prompts[0])


class ProfileDisputeTest(LearnerCase):
    def seeded(self):
        vault = self.vault()
        write_text(os.path.join(vault, "_system", "observations.jsonl"),
                   json.dumps(obs_line("obs-old", "You think rereading is enough.", NOW.isoformat(),
                                       False, skill_id="skill-alpha")) + "\n")
        write_json(self.profile_file(vault), {
            "updated": NOW.isoformat(), "knows": [],
            "misconceptions": [line("p-old", "You think rereading is enough.",
                                    ["obs-old"], skill_id="skill-alpha")],
            "habits": [], "resolved": []})
        return vault

    def test_a_dispute_names_a_profile_line_and_is_never_graded(self):
        vault = self.seeded()
        state = read_json(os.path.join(vault, "_system", "state.json"))
        entry = submissions.clean_submission(Vault(vault), {
            "kind": "profile-dispute", "ref": "p-old", "note": "I know this now."}, state)

        self.assertEqual(entry["kind"], "profile-dispute")
        self.assertEqual(entry["ref"], "p-old")
        with open(os.path.join(vault, "_system", "inbox.jsonl"), "a", encoding="utf-8") as fh:
            fh.write(json.dumps(entry) + "\n")
        loaded = learner._read_jsonl(os.path.join(vault, "_system", "inbox.jsonl"))
        self.assertNotIn(entry["id"], {item["id"] for item in evidence.pending(loaded, [])})
        with self.assertRaises(grader.GraderError) as caught:
            grader.grade_attempt(vault, entry["id"], {}, now=NOW, complete=Script())
        self.assertEqual(caught.exception.code, 409)

    def test_a_dispute_must_name_a_line_of_the_profile(self):
        vault = self.seeded()
        state = read_json(os.path.join(vault, "_system", "state.json"))
        with self.assertRaises(ValueError):
            submissions.clean_submission(Vault(vault), {
                "kind": "profile-dispute", "ref": "p-missing", "note": "Wrong."}, state)

    def test_posting_a_dispute_rebuilds_the_profile_once(self):
        vault = self.seeded()
        with open(os.path.join(vault, "_system", "inbox.jsonl"), "a", encoding="utf-8") as fh:
            fh.write(json.dumps({"id": "pd1", "kind": "profile-dispute", "ref": "p-old",
                                 "note": "I know this now."}) + "\n")
        resolved = profile(resolved=[{"misconception_id": "p-old", "reason": "disputed",
                                      "evidence_id": "pd1"}])
        complete = Script(profiles=[resolved])
        written = learner.profile_after_learner_input(vault, {}, complete=complete, now=LATER)

        self.assertEqual(complete.profile_calls, 1)
        self.assertEqual(written["misconceptions"], [])
        self.assertEqual(written["resolved"][0]["evidence_id"], "pd1")


def free_port():
    sock = socket.socket()
    try:
        sock.bind(("127.0.0.1", 0))
        return sock.getsockname()[1]
    finally:
        sock.close()


class ProfileApiTest(LearnerCase):
    def serve(self, vault):
        port = free_port()
        httpd = server.make_server(vault, port)
        thread = threading.Thread(target=httpd.serve_forever, daemon=True)
        thread.start()
        self.addCleanup(thread.join, 5)
        self.addCleanup(httpd.server_close)
        self.addCleanup(httpd.shutdown)
        return port

    def get_profile(self, port):
        conn = http.client.HTTPConnection("127.0.0.1", port, timeout=10)
        conn.request("GET", "/api/profile", headers={"Host": "127.0.0.1:%d" % port})
        response = conn.getresponse()
        body = json.loads(response.read().decode("utf-8"))
        conn.close()
        return response.status, body

    def test_profile_is_null_before_any_exists(self):
        vault = self.vault()
        port = self.serve(vault)
        code, body = self.get_profile(port)

        self.assertEqual(code, 200)
        self.assertIsNone(body["profile"])
        self.assertEqual(body["evidence"], {})

    def test_the_profile_carries_its_evidence_question_and_quote(self):
        vault = self.vault()
        write_text(os.path.join(vault, "_system", "observations.jsonl"),
                   json.dumps(obs_line("obs-1", "You know the first idea.", NOW.isoformat(),
                                       True, skill_id="skill-alpha")) + "\n")
        written = {"updated": NOW.isoformat(), "knows": [
            line("p-1", "You can explain the first idea.", ["obs-1"], skill_id="skill-alpha")],
            "misconceptions": [], "habits": [], "resolved": []}
        write_json(self.profile_file(vault), written)
        port = self.serve(vault)
        code, body = self.get_profile(port)

        self.assertEqual(code, 200)
        self.assertEqual(body["profile"], written)
        self.assertEqual(body["evidence"]["obs-1"],
                         {"question": "1. Prompt 1", "quote": "First answer text."})


if __name__ == "__main__":
    unittest.main()
