import copy
import json
import os
import shutil
import socket
import subprocess
import sys
import tempfile
import unittest
from datetime import datetime, timezone

HERE = os.path.dirname(os.path.abspath(__file__))
ENGINE = os.path.dirname(HERE)
APP = os.path.join(ENGINE, "app")
CLI = os.path.join(ENGINE, "edu4self")
sys.path.insert(0, APP)

import learner
import submissions
from vault import Vault

NOW = datetime(2026, 6, 1, 12, 0, 0, tzinfo=timezone.utc)
SECTIONS = ("knows", "misconceptions", "habits", "said")
LINE_ID = r"^p-[0-9a-f]{12}$"
TOPIC = "how-learning-works"
SKILL = "storage-vs-retrieval-strength"
INTAKE_REL = "how-learning-works/learning-records/intake.md"

QUESTIONS = [
    ("What do you want to learn, and by when?", "Order dinner and rent a flat in Madrid by June."),
    ("What do you already know?", "I can order coffee and ask for directions."),
    ("What do you think you know but are not sure of?", "I think I know the past tense."),
    ("Where do you feel weak?", "Speaking on the phone."),
    ("How much time do you have?", "Twenty minutes a day."),
]

INTAKE_TEXT = "# Intake\n\n" + "\n\n".join("## %s\n\n%s" % pair for pair in QUESTIONS) + "\n"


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


def read_json(path):
    with open(path, encoding="utf-8") as fh:
        return json.load(fh)


def read_jsonl(path):
    if not os.path.exists(path):
        return []
    with open(path, encoding="utf-8") as fh:
        return [json.loads(line) for line in fh if line.strip()]


def read_text(path):
    with open(path, encoding="utf-8") as fh:
        return fh.read()


def free_port():
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        return sock.getsockname()[1]


def output(result):
    return ((result.stdout or "") + "\n" + (result.stderr or "")).lower()


def stored_observation(obs_id, kind="strength"):
    return {
        "id": obs_id,
        "ts": "2026-06-01T10:00:00+00:00",
        "kind": kind,
        "skill_id": "skill-alpha",
        "statement": "One seeded observation.",
        "evidence": {"attempt": "a1", "question": 1, "quote": "First answer text."},
        "passed": kind == "strength",
    }


def profile_line(text, evidence_ids=("obs-1",), line_id=None):
    item = {"skill_id": "skill-alpha", "text": text, "evidence_ids": list(evidence_ids)}
    if line_id is not None:
        item["id"] = line_id
    return item


def four_sections():
    return {
        "knows": [profile_line("You can greet people.", ("obs-1",))],
        "misconceptions": [profile_line("You think the past tense is one form.", ("obs-2",))],
        "habits": [profile_line("You answer in short sentences.", ("obs-3",))],
        "said": [profile_line("You want to order dinner in Madrid by June.", ("obs-4",))],
        "resolved": [],
    }


def empty_profile():
    return {"knows": [], "misconceptions": [], "habits": [], "said": [], "resolved": []}


def seed_observations():
    return [stored_observation("obs-1"), stored_observation("obs-2", "misconception"),
            stored_observation("obs-3", "habit"), stored_observation("obs-4")]


def stated(question, quote, skill=SKILL, statement="You want to order dinner in Madrid by June."):
    return {
        "kind": "stated",
        "skill_id": skill,
        "statement": statement,
        "evidence": {"source": "intake", "file": INTAKE_REL, "question": question, "quote": quote},
    }


class ProfileIdCase(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="edu4self-pf-")
        self.addCleanup(shutil.rmtree, self.tmp, ignore_errors=True)

    def vault(self, profile=None):
        vault = os.path.join(tempfile.mkdtemp(dir=self.tmp), "vault")
        write_jsonl(os.path.join(vault, "_system", "observations.jsonl"), seed_observations())
        if profile is not None:
            write_json(os.path.join(vault, "_system", "profile.json"), profile)
        return vault

    def rebuild(self, vault, data):
        complete = lambda prompt, schema: copy.deepcopy(data)
        return learner.rebuild_profile(vault, complete=complete, now=NOW)

    def current(self, vault):
        return read_json(os.path.join(vault, "_system", "profile.json"))


class ProfileLineIdTest(ProfileIdCase):
    def test_every_written_line_gets_a_p_id(self):
        vault = self.vault()
        self.rebuild(vault, four_sections())

        profile = self.current(vault)
        for section in SECTIONS:
            self.assertEqual(len(profile.get(section) or []), 1, section)
            self.assertRegex(profile[section][0]["id"], LINE_ID)
        ids = [line["id"] for section in SECTIONS for line in profile.get(section) or []]
        self.assertEqual(len(ids), len(set(ids)))

    def test_a_new_line_with_an_invented_id_gets_a_fresh_p_id(self):
        vault = self.vault()
        data = empty_profile()
        data["said"] = [profile_line("You want to order dinner in Madrid by June.", ("obs-4",),
                                     line_id="said-1")]
        self.rebuild(vault, data)

        line = self.current(vault)["said"][0]
        self.assertNotEqual(line["id"], "said-1")
        self.assertRegex(line["id"], LINE_ID)

    def test_a_new_line_with_no_id_gets_a_fresh_p_id(self):
        vault = self.vault()
        data = empty_profile()
        data["habits"] = [profile_line("You answer in short sentences.", ("obs-3",))]
        self.rebuild(vault, data)

        self.assertRegex(self.current(vault)["habits"][0]["id"], LINE_ID)

    def test_a_line_that_keeps_an_old_id_keeps_it(self):
        old_id = "p-0123456789ab"
        text = "You can greet people."
        old = empty_profile()
        old["updated"] = "2026-05-01T00:00:00+00:00"
        old["knows"] = [profile_line(text, ("obs-1",), line_id=old_id)]
        vault = self.vault(profile=old)

        data = empty_profile()
        data["knows"] = [profile_line(text, ("obs-1",), line_id=old_id)]
        self.rebuild(vault, data)

        self.assertEqual(self.current(vault)["knows"][0]["id"], old_id)

    def test_a_profile_dispute_against_the_written_id_is_accepted(self):
        vault = self.vault()
        data = empty_profile()
        data["said"] = [profile_line("You want to order dinner in Madrid by June.", ("obs-4",),
                                     line_id="said-1")]
        self.rebuild(vault, data)
        written_id = self.current(vault)["said"][0]["id"]
        self.assertRegex(written_id, LINE_ID)

        entry = submissions.clean_submission(Vault(vault), {
            "kind": "profile-dispute", "ref": written_id, "note": "I never said that."}, {"topics": []})

        self.assertEqual(entry["kind"], "profile-dispute")
        self.assertEqual(entry["ref"], written_id)


class CliCase(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="edu4self-dup-")
        self.addCleanup(shutil.rmtree, self.tmp, ignore_errors=True)
        self.bin = os.path.join(self.tmp, "bin")
        os.makedirs(self.bin)
        self.env = dict(os.environ, EDU4SELF_CONFIG_HOME=os.path.join(self.tmp, "cfg"), HOME=self.tmp,
                        CLAUDE_CONFIG_DIR=os.path.join(self.tmp, "claude"), PATH=self.bin,
                        EDU4SELF_NO_UPDATE_CHECK="1")
        for key in ("EDU4SELF_CLAUDE", "EDU4SELF_CODEX", "EDU4SELF_GEMINI", "EDU4SELF_LLM_CONFIG",
                    "EDU4SELF_VAULT", "EDU4SELF_PORT"):
            self.env.pop(key, None)
        self.vault = os.path.join(self.tmp, "vault")
        result = self.run_cli("init", self.vault, "--name", "Kim", "--port", str(free_port()))
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        write_text(os.path.join(self.vault, INTAKE_REL), INTAKE_TEXT)
        self.calls = 0

    def run_cli(self, *args):
        return subprocess.run([sys.executable, CLI, *args], env=self.env, stdin=subprocess.DEVNULL,
                              stdout=subprocess.PIPE, stderr=subprocess.PIPE, encoding="utf-8", timeout=120)

    def observe(self, observations):
        self.calls += 1
        path = os.path.join(self.tmp, "observations-%d.json" % self.calls)
        write_json(path, observations)
        return self.run_cli("observe", "--vault", self.vault, "--topic", TOPIC, "--file", path)

    def log_path(self):
        return os.path.join(self.vault, "_system", "observations.jsonl")

    def observations(self):
        return read_jsonl(self.log_path())


class ObserveDuplicateTest(CliCase):
    def test_running_the_same_file_twice_appends_nothing_and_says_already_recorded(self):
        items = [stated(QUESTIONS[0][0], QUESTIONS[0][1]),
                 stated(QUESTIONS[1][0], QUESTIONS[1][1])]
        first = self.observe(items)
        self.assertEqual(first.returncode, 0, first.stdout + first.stderr)
        self.assertEqual(len(self.observations()), 2)
        before = read_text(self.log_path())

        second = self.observe(items)

        self.assertEqual(second.returncode, 0, second.stdout + second.stderr)
        self.assertEqual(read_text(self.log_path()), before)
        self.assertIn("already recorded", output(second))

    def test_a_file_with_one_duplicate_and_one_new_appends_only_the_new_one(self):
        first_item = stated(QUESTIONS[0][0], QUESTIONS[0][1])
        first = self.observe([first_item])
        self.assertEqual(first.returncode, 0, first.stdout + first.stderr)

        new_item = stated(QUESTIONS[3][0], "Speaking on the phone.", skill=None,
                          statement="You feel weak speaking on the phone.")
        second = self.observe([first_item, new_item])

        self.assertEqual(second.returncode, 0, second.stdout + second.stderr)
        written = self.observations()
        self.assertEqual(len(written), 2)
        self.assertEqual([item["statement"] for item in written],
                         [first_item["statement"], new_item["statement"]])
        self.assertEqual(written[1]["skill_id"], None)
        self.assertEqual(written[1]["evidence"]["quote"], "Speaking on the phone.")


if __name__ == "__main__":
    unittest.main()
