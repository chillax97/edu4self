import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from datetime import datetime, timedelta, timezone

HERE = os.path.dirname(os.path.abspath(__file__))
ENGINE = os.path.dirname(HERE)
APP = os.path.join(ENGINE, "app")
CLI = os.path.join(ENGINE, "edu4self")
sys.path.insert(0, APP)
sys.path.insert(0, HERE)

import learner
import submissions
from test_answer_reuse_spec import make_vault
from test_intake_observe import cli_env
from vault import Vault

NOW = datetime(2026, 6, 1, 12, 0, 0, tzinfo=timezone.utc)
LATER = NOW + timedelta(hours=1)
TOPIC = "spanish"
QUESTION = "What do you already know?"
REPLY = "I took two years of Spanish at school, but I have not spoken it since."
INTAKE = "# Intake\n\n## %s\n%s\n" % (QUESTION, REPLY)
LINE_ID = r"^p-[0-9a-f]{12}$"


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


def stated(statement="You studied Spanish at school but have not spoken it since.",
           quote="two years of Spanish", skill_id=None):
    return {"kind": "stated", "skill_id": skill_id, "statement": statement,
            "evidence": {"question": QUESTION, "quote": quote}}


def observation(obs_id="obs-old", statement="You studied Spanish at school.", passed=False):
    return {"id": obs_id, "ts": NOW.isoformat(), "kind": "strength", "skill_id": None,
            "statement": statement,
            "evidence": {"attempt": "a1", "question": 1, "quote": "two years"}, "passed": passed}


def profile_line(line_id, text, evidence_ids):
    return {"id": line_id, "skill_id": None, "text": text, "evidence_ids": list(evidence_ids)}


def profile(*, knows=(), misconceptions=(), habits=(), said=(), resolved=()):
    return {"knows": list(knows), "misconceptions": list(misconceptions),
            "habits": list(habits), "said": list(said), "resolved": list(resolved)}


class PilotCase(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="edu4self-pilot-")
        self.addCleanup(shutil.rmtree, self.tmp, ignore_errors=True)
        self.vault = make_vault(os.path.join(self.tmp, "vault-root"))
        write_text(os.path.join(self.vault, TOPIC, "learning-records", "intake.md"), INTAKE)
        write_text(os.path.join(self.vault, "_system", "observations.jsonl"),
                   json.dumps(observation()) + "\n")

    def observe(self, items):
        return learner.observe_intake(self.vault, TOPIC, items, {"skill-alpha"}, now=NOW)

    def observations(self):
        return learner.read_observations(self.vault)

    def profile_file(self):
        return os.path.join(self.vault, "_system", "profile.json")

    def seed_profile(self, lines):
        write_json(self.profile_file(), dict(profile(said=lines), updated=NOW.isoformat()))

    def rebuild(self, reply):
        calls = []

        def complete(prompt, schema):
            calls.append(prompt)
            return json.loads(json.dumps(reply))

        written = learner.rebuild_profile(self.vault, complete=complete, now=LATER)
        return written, calls


class ObserveDuplicatesTest(PilotCase):
    def test_the_same_observation_twice_is_recorded_once(self):
        first = self.observe([stated()])
        second = self.observe([stated()])

        self.assertEqual(len(first[0]), 1)
        self.assertEqual(second[0], [])
        self.assertEqual(second[2], [1])
        self.assertEqual(len(self.observations()), 2)

    def test_a_repeat_inside_one_file_is_recorded_once(self):
        written, rejected, skipped = self.observe([stated(), stated()])

        self.assertEqual((len(written), rejected, skipped), (1, [], [2]))
        self.assertEqual(len(self.observations()), 2)

    def test_a_changed_quote_is_a_new_observation(self):
        self.observe([stated()])
        written, rejected, skipped = self.observe([stated(quote="I have not spoken it since")])

        self.assertEqual((len(written), skipped), (1, []))
        quotes = [item["evidence"]["quote"] for item in self.observations()]
        self.assertEqual(quotes, ["two years", "two years of Spanish", "I have not spoken it since"])

    def test_a_changed_skill_or_statement_is_a_new_observation(self):
        self.observe([stated()])
        written, rejected, skipped = self.observe([stated(skill_id="skill-alpha")])
        self.assertEqual((len(written), skipped), (1, []))
        written, rejected, skipped = self.observe([stated(statement="You know two years of school Spanish.")])
        self.assertEqual((len(written), skipped), (1, []))
        self.assertEqual(len(self.observations()), 4)

    def test_the_observe_command_exits_zero_when_the_only_skips_are_duplicates(self):
        first = self.cli_observe("first")
        second = self.cli_observe("second")

        self.assertEqual(first.returncode, 0, first.stdout + first.stderr)
        self.assertIn("1 observation added.", first.stdout)
        self.assertEqual(second.returncode, 0, second.stdout + second.stderr)
        self.assertIn("observation 1: already recorded.", second.stdout)
        self.assertIn("0 observations added.", second.stdout)
        self.assertEqual(len(self.observations()), 2)

    def cli_observe(self, name):
        path = os.path.join(self.tmp, "%s.json" % name)
        write_json(path, {"observations": [stated()]})
        return subprocess.run(
            [sys.executable, CLI, "observe", "--vault", self.vault, "--topic", TOPIC, "--file", path],
            env=cli_env(self.tmp), stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
            stderr=subprocess.PIPE, encoding="utf-8", timeout=60)


class ProfileIdTest(PilotCase):
    def test_a_line_without_an_id_gets_an_engine_id(self):
        written, calls = self.rebuild(profile(said=[
            {"skill_id": None, "text": "You studied Spanish at school.", "evidence_ids": ["obs-old"]}]))

        self.assertEqual(len(calls), 1)
        self.assertRegex(written["said"][0]["id"], LINE_ID)

    def test_a_malformed_id_the_model_makes_up_gets_an_engine_id(self):
        written, calls = self.rebuild(profile(said=[
            profile_line("said-3", "You studied Spanish at school.", ["obs-old"])]))

        self.assertEqual(len(calls), 1)
        self.assertRegex(written["said"][0]["id"], LINE_ID)
        self.assertNotEqual(written["said"][0]["id"], "said-3")

    def test_a_valid_engine_id_is_kept(self):
        written, calls = self.rebuild(profile(said=[
            profile_line("p-0123456789ab", "You studied Spanish at school.", ["obs-old"])]))

        self.assertEqual(len(calls), 1)
        self.assertEqual(written["said"][0]["id"], "p-0123456789ab")

    def test_an_id_kept_from_the_old_profile_is_kept(self):
        self.seed_profile([profile_line("said-7", "You studied Spanish at school.", ["obs-old"])])
        written, calls = self.rebuild(profile(said=[
            profile_line("said-7", "You studied Spanish at school.", ["obs-old"])]))

        self.assertEqual(len(calls), 1)
        self.assertEqual(written["said"][0]["id"], "said-7")

    def test_the_check_rejects_a_malformed_id_that_is_not_in_the_old_profile(self):
        bad = profile(misconceptions=[
            profile_line("said-3", "You studied Spanish at school.", ["obs-old"])])

        reasons = learner._profile_reasons(bad, self.observations(), [], None)

        self.assertTrue([reason for reason in reasons if "p- id" in reason], reasons)

    def test_a_resolved_entry_must_cite_an_old_profile_id(self):
        self.seed_profile([profile_line("p-0123456789ab", "You studied Spanish at school.", ["obs-old"])])
        resolved = profile(resolved=[{"misconception_id": "p-ffffffffffff", "reason": "disputed",
                                      "evidence_id": "pd1"}])
        written, calls = self.rebuild(resolved)

        self.assertEqual(len(calls), 2)
        self.assertIn("names no line in the current profile", calls[1])
        self.assertEqual(written["said"][0]["id"], "p-0123456789ab")

    def test_a_new_profile_line_can_be_disputed_by_its_p_id(self):
        written, calls = self.rebuild(profile(said=[
            {"skill_id": None, "text": "You studied Spanish at school.", "evidence_ids": ["obs-old"]}]))
        line_id = written["said"][0]["id"]
        state = read_json(os.path.join(self.vault, "_system", "state.json"))
        dispute = submissions.clean_submission(
            Vault(self.vault), {"kind": "profile-dispute", "ref": line_id, "note": "I never said that."}, state)

        self.assertEqual(dispute["ref"], line_id)


if __name__ == "__main__":
    unittest.main()
