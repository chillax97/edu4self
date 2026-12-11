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


def read_json(path):
    with open(path, encoding="utf-8") as fh:
        return json.load(fh)


def read_jsonl(path):
    if not os.path.exists(path):
        return []
    with open(path, encoding="utf-8") as fh:
        return [json.loads(line) for line in fh if line.strip()]


def free_port():
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        return sock.getsockname()[1]


def output(result):
    return ((result.stdout or "") + "\n" + (result.stderr or "")).lower()


def stated(question, quote, skill=SKILL, statement="You want to order dinner in Madrid by June."):
    return {
        "kind": "stated",
        "skill_id": skill,
        "statement": statement,
        "evidence": {"source": "intake", "file": INTAKE_REL, "question": question, "quote": quote},
    }


def stated_row():
    return {
        "id": "obs-stated",
        "ts": "2026-06-01T10:00:00+00:00",
        "kind": "stated",
        "skill_id": SKILL,
        "statement": "You want to order dinner in Madrid by June.",
        "evidence": {"source": "intake", "file": INTAKE_REL,
                     "question": QUESTIONS[0][0], "quote": QUESTIONS[0][1]},
    }


def said_line(line_id="p-s1"):
    return {"id": line_id, "skill_id": SKILL, "text": "You want to order dinner in Madrid by June.",
            "evidence_ids": ["obs-stated"]}


class CliCase(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="edu4self-observe-")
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

    def observations(self):
        return read_jsonl(os.path.join(self.vault, "_system", "observations.jsonl"))

    def seed_profile(self, sections):
        write_json(os.path.join(self.vault, "_system", "profile.json"), sections)

    def seed_observations(self, items):
        write_text(os.path.join(self.vault, "_system", "observations.jsonl"),
                   "".join(json.dumps(item) + "\n" for item in items))

    def add_inbox(self, entry):
        with open(os.path.join(self.vault, "_system", "inbox.jsonl"), "a", encoding="utf-8") as fh:
            fh.write(json.dumps(entry) + "\n")

    def state(self):
        return read_json(os.path.join(self.vault, "_system", "state.json"))

    def resources(self, body):
        write_text(os.path.join(self.vault, TOPIC, "RESOURCES.md"), "# Spanish Resources\n\n" + body + "\n")

    def check(self):
        return self.run_cli("check", "--vault", self.vault)


class ObserveAppendTest(CliCase):
    def test_a_valid_stated_observation_is_appended_and_exits_zero(self):
        first = stated(QUESTIONS[0][0], QUESTIONS[0][1])
        second = stated(QUESTIONS[3][0], "Speaking on the phone.", skill=None,
                        statement="You feel weak speaking on the phone.")
        result = self.observe([first, second])

        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        written = self.observations()
        self.assertEqual(len(written), 2)
        self.assertEqual(written[0]["kind"], "stated")
        self.assertEqual(written[0]["skill_id"], SKILL)
        self.assertEqual(written[0]["statement"], first["statement"])
        self.assertEqual(written[0]["evidence"], first["evidence"])
        self.assertEqual(written[1]["skill_id"], None)
        for item in written:
            self.assertTrue(str(item.get("id", "")).startswith("obs-"), item)
            self.assertTrue(item.get("ts"), item)


class ObserveRejectTest(CliCase):
    def assert_rejected(self, result, word):
        self.assertEqual(result.returncode, 1, result.stdout + result.stderr)
        self.assertEqual(self.observations(), [])
        lines = [line for line in ((result.stdout or "") + "\n" + (result.stderr or "")).splitlines()
                 if word in line.lower()]
        self.assertTrue(lines, "no rejected line names %r: %r" % (word, result.stdout + result.stderr))

    def test_a_quote_that_is_not_in_the_reply_is_rejected(self):
        result = self.observe([stated(QUESTIONS[0][0], "This sentence is nowhere in the reply.")])
        self.assert_rejected(result, "quote")

    def test_an_unknown_skill_id_is_rejected(self):
        result = self.observe([stated(QUESTIONS[0][0], QUESTIONS[0][1], skill="not-a-skill")])
        self.assert_rejected(result, "skill")

    def test_a_missing_question_is_rejected(self):
        item = stated(QUESTIONS[0][0], QUESTIONS[0][1])
        del item["evidence"]["question"]
        result = self.observe([item])
        self.assert_rejected(result, "question")

    def test_a_valid_observation_is_kept_when_another_is_rejected(self):
        result = self.observe([stated(QUESTIONS[0][0], QUESTIONS[0][1]),
                               stated(QUESTIONS[0][0], "This sentence is nowhere in the reply.")])

        self.assertEqual(result.returncode, 1, result.stdout + result.stderr)
        written = self.observations()
        self.assertEqual(len(written), 1)
        self.assertEqual(written[0]["evidence"]["quote"], QUESTIONS[0][1])
        self.assertTrue([line for line in ((result.stdout or "") + "\n" + (result.stderr or "")).splitlines()
                         if "quote" in line.lower()], result.stdout + result.stderr)


class ProfileSaidTest(CliCase):
    def test_profile_payload_shows_question_and_quote_for_a_stated_line(self):
        self.seed_observations([stated_row()])
        self.seed_profile({"updated": "2026-06-01T12:00:00+00:00", "knows": [], "misconceptions": [],
                           "habits": [], "said": [said_line()], "resolved": []})

        payload = learner.profile_payload(self.vault)

        self.assertEqual([line["id"] for line in payload["profile"]["said"]], ["p-s1"])
        self.assertEqual(payload["profile"]["said"][0]["evidence_ids"], ["obs-stated"])
        evidence = payload["evidence"]["obs-stated"]
        self.assertEqual(evidence["question"], QUESTIONS[0][0])
        self.assertEqual(evidence["quote"], QUESTIONS[0][1])

    def test_a_said_line_can_be_disputed(self):
        self.seed_profile({"updated": "2026-06-01T12:00:00+00:00", "knows": [], "misconceptions": [],
                           "habits": [], "said": [said_line()], "resolved": []})

        entry = submissions.clean_submission(Vault(self.vault), {
            "kind": "profile-dispute", "ref": "p-s1", "note": "I never said that."}, self.state())

        self.assertEqual(entry["kind"], "profile-dispute")
        self.assertEqual(entry["ref"], "p-s1")

    def test_a_said_line_resolves_as_disputed(self):
        self.seed_observations([stated_row()])
        self.seed_profile({"updated": "2026-06-01T12:00:00+00:00", "knows": [], "misconceptions": [],
                           "habits": [], "said": [said_line()], "resolved": []})
        self.add_inbox({"id": "pd1", "kind": "profile-dispute", "ref": "p-s1", "note": "I never said that."})
        resolved = [{"misconception_id": "p-s1", "reason": "disputed", "evidence_id": "pd1"}]

        def complete(prompt, schema):
            return {"knows": [], "misconceptions": [], "habits": [], "said": [], "resolved": resolved}

        written = learner.rebuild_profile(self.vault, complete=complete, now=NOW)

        self.assertEqual(written.get("said"), [])
        self.assertEqual(written.get("resolved"), resolved)
        stored = read_json(os.path.join(self.vault, "_system", "profile.json"))
        self.assertEqual(stored.get("said"), [])
        self.assertEqual(stored.get("resolved"), resolved)


class ResourcesCheckTest(CliCase):
    def test_url_model_knowledge_and_vault_link_notes_pass(self):
        self.resources("## Knowledge\n"
                       "- A dictionary https://example.com/dictionary\n"
                       "- What I already know about greetings [model knowledge]\n"
                       "- My own notes [[how-learning-works/NOTES.md]]\n")

        result = self.check()

        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)

    def test_a_bare_note_fails_and_names_the_line(self):
        body = ("## Knowledge\n"
                "- A dictionary https://example.com/dictionary\n"
                "- A note with no source at all\n")
        self.resources(body)
        line_number = body.splitlines().index("- A note with no source at all") + 3

        result = self.check()

        self.assertNotEqual(result.returncode, 0, result.stdout + result.stderr)
        text = result.stdout + result.stderr
        named = ("A note with no source at all" in text or
                 ("RESOURCES.md" in text and ("line %d" % line_number in text or ":%d" % line_number in text)))
        self.assertTrue(named, text)


if __name__ == "__main__":
    unittest.main()
