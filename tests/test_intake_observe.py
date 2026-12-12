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

import content
import learner
import submissions
from test_answer_reuse_spec import make_vault
from vault import Vault

NOW = datetime(2026, 6, 1, 12, 0, 0, tzinfo=timezone.utc)
LATER = NOW + timedelta(hours=1)
TOPIC = "spanish"
QUESTION_ONE = "What do you want to learn, and by when?"
QUESTION_TWO = "What do you already know?"
REPLY_ONE = "I want to order dinner in Madrid by June."
REPLY_TWO = "I took two years of Spanish at school, but I have not spoken it since."

INTAKE = """# Intake: Spanish

## {one}
{reply_one}

## {two}
{reply_two}
""".format(one=QUESTION_ONE, reply_one=REPLY_ONE, two=QUESTION_TWO, reply_two=REPLY_TWO)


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


def stated(question=QUESTION_ONE, quote="order dinner in Madrid", skill_id=None,
           statement="You want to order dinner in Madrid by June.", kind="stated"):
    return {
        "kind": kind,
        "skill_id": skill_id,
        "statement": statement,
        "evidence": {"question": question, "quote": quote},
    }


def intake_vault(root):
    return make_vault(root)


def profile_line(line_id, text, evidence_ids, skill_id=None):
    return {"id": line_id, "skill_id": skill_id, "text": text, "evidence_ids": list(evidence_ids)}


class IntakeCase(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="edu4self-intake-")
        self.addCleanup(shutil.rmtree, self.tmp, ignore_errors=True)
        self.vault = intake_vault(tempfile.mkdtemp(dir=self.tmp))
        write_text(os.path.join(self.vault, TOPIC, "learning-records", "intake.md"), INTAKE)

    def observations(self):
        return learner.read_observations(self.vault)

    def observe(self, items, skills=("skill-alpha",)):
        return learner.observe_intake(self.vault, TOPIC, items, set(skills), now=NOW)


class StatedCheckTest(IntakeCase):
    def test_a_valid_intake_observation_is_appended_with_its_evidence(self):
        written, rejected, skipped = self.observe([stated()])

        self.assertEqual(rejected, [])
        self.assertEqual(len(written), 1)
        stored = self.observations()
        self.assertEqual(len(stored), 1)
        self.assertEqual(stored[0]["kind"], "stated")
        self.assertRegex(stored[0]["id"], r"^obs-[0-9a-f]{12}$")
        self.assertEqual(stored[0]["ts"], NOW.isoformat(timespec="seconds"))
        self.assertEqual(stored[0]["evidence"], {
            "source": "intake",
            "file": "spanish/learning-records/intake.md",
            "question": QUESTION_ONE,
            "quote": "order dinner in Madrid",
        })
        self.assertNotIn("passed", stored[0])

    def test_a_quote_outside_the_reply_is_rejected_and_written_nowhere(self):
        written, rejected, skipped = self.observe([stated(quote="words the learner never wrote")])

        self.assertEqual(written, [])
        self.assertEqual(len(rejected), 1)
        self.assertEqual(rejected[0][0], 1)
        self.assertIn("not part of the reply", rejected[0][1][0])
        self.assertEqual(self.observations(), [])

    def test_an_unknown_skill_id_is_rejected(self):
        written, rejected, skipped = self.observe([stated(skill_id="skill-nope")])

        self.assertEqual(written, [])
        self.assertIn("not a skill in the topic's graph.json", rejected[0][1][0])

    def test_a_known_skill_id_is_kept(self):
        written, rejected, skipped = self.observe([stated(skill_id="skill-alpha")])

        self.assertEqual(rejected, [])
        self.assertEqual(self.observations()[0]["skill_id"], "skill-alpha")

    def test_a_missing_question_is_rejected(self):
        written, rejected, skipped = self.observe([stated(question="What is your favourite colour?")])

        self.assertEqual(written, [])
        self.assertIn("must be a heading in intake.md", rejected[0][1][0])

    def test_question_and_quote_may_sit_at_the_top_level(self):
        written, rejected, skipped = self.observe([{"kind": "stated", "skill_id": None,
                                           "statement": "You want to order dinner in Madrid.",
                                           "question": QUESTION_ONE,
                                           "quote": "order dinner in Madrid"}])

        self.assertEqual(rejected, [])
        self.assertEqual(len(written), 1)
        self.assertEqual(self.observations()[0]["evidence"]["quote"], "order dinner in Madrid")

    def test_a_kind_other_than_stated_is_rejected(self):
        written, rejected, skipped = self.observe([stated(kind="strength")])

        self.assertEqual(written, [])
        self.assertEqual(rejected[0][1][0], "kind must be stated")

    def test_a_multi_line_reply_still_quotes_across_its_lines(self):
        write_text(os.path.join(self.vault, TOPIC, "learning-records", "intake.md"),
                   "## %s\nFirst line.\nSecond line.\n" % QUESTION_ONE)
        written, rejected, skipped = self.observe([stated(quote="First line.\nSecond line.")])

        self.assertEqual(rejected, [])
        self.assertEqual(len(written), 1)


class IntakeFileTest(unittest.TestCase):
    def test_intake_replies_are_keyed_by_heading_and_kept_verbatim(self):
        replies = learner.intake_replies(INTAKE)

        self.assertEqual(replies[QUESTION_ONE], REPLY_ONE)
        self.assertEqual(replies[QUESTION_TWO], REPLY_TWO)

    def test_a_file_without_headings_has_no_replies(self):
        self.assertEqual(learner.intake_replies("just a note\n"), {})


def cli_env(tmp):
    env = dict(os.environ, EDU4SELF_CONFIG_HOME=os.path.join(tmp, "cfg"), HOME=tmp,
               EDU4SELF_LLM_CONFIG=os.path.join(tmp, "cfg", "llm.json"),
               EDU4SELF_CLAUDE=os.path.join(tmp, "missing-claude"),
               EDU4SELF_CODEX=os.path.join(tmp, "missing-codex"),
               EDU4SELF_GEMINI=os.path.join(tmp, "missing-gemini"),
               EDU4SELF_NO_UPDATE_CHECK="1")
    env.pop("EDU4SELF_VAULT", None)
    env.pop("EDU4SELF_PORT", None)
    return env


class ObserveCliTest(IntakeCase):
    def run_observe(self, body):
        path = os.path.join(self.vault, TOPIC, "learning-records", "intake-observations.json")
        write_text(path, json.dumps(body))
        return subprocess.run(
            [sys.executable, CLI, "observe", "--vault", self.vault, "--topic", TOPIC, "--file", path],
            env=cli_env(self.tmp), stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
            stderr=subprocess.PIPE, encoding="utf-8", timeout=60)

    def test_a_valid_file_exits_zero_and_says_where_the_line_lands(self):
        result = self.run_observe({"observations": [stated()]})

        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertIn("1 observation added.", result.stdout)
        self.assertIn("The You page updates after the next grade.", result.stdout)
        self.assertEqual(self.observations()[0]["kind"], "stated")

    def test_a_bad_quote_exits_one_with_a_line_naming_the_reason(self):
        result = self.run_observe({"observations": [stated(quote="not in the reply")]})

        self.assertEqual(result.returncode, 1, result.stdout + result.stderr)
        self.assertIn("observation 1:", result.stdout)
        self.assertIn("not part of the reply", result.stdout)
        self.assertIn("0 observations added.", result.stdout)
        self.assertEqual(self.observations(), [])

    def test_a_bare_list_is_accepted_too(self):
        result = self.run_observe([stated()])

        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertEqual(len(self.observations()), 1)

    def test_an_unknown_topic_exits_one(self):
        path = os.path.join(self.vault, TOPIC, "learning-records", "intake-observations.json")
        write_text(path, json.dumps([stated()]))
        result = subprocess.run(
            [sys.executable, CLI, "observe", "--vault", self.vault, "--topic", "nope", "--file", path],
            env=cli_env(self.tmp), stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
            stderr=subprocess.PIPE, encoding="utf-8", timeout=60)

        self.assertEqual(result.returncode, 1)
        self.assertIn("unknown topic: nope", result.stderr)


class Script:
    def __init__(self, profiles=()):
        self.profiles = list(profiles)
        self.calls = 0

    def __call__(self, prompt, schema):
        self.calls += 1
        item = self.profiles.pop(0) if self.profiles else {"knows": [], "misconceptions": [],
                                                           "habits": [], "said": [], "resolved": []}
        return json.loads(json.dumps(item))


class ProfileSaidTest(IntakeCase):
    def seed(self, with_dispute=False):
        stated_obs = {
            "id": "obs-intake01", "ts": NOW.isoformat(), "kind": "stated", "skill_id": None,
            "statement": "You want to order dinner in Madrid by June.",
            "evidence": {"source": "intake", "file": "spanish/learning-records/intake.md",
                         "question": QUESTION_ONE, "quote": "order dinner in Madrid"},
        }
        write_text(os.path.join(self.vault, "_system", "observations.jsonl"),
                   json.dumps(stated_obs) + "\n")
        write_json(os.path.join(self.vault, "_system", "profile.json"), {
            "updated": NOW.isoformat(), "knows": [], "misconceptions": [], "habits": [],
            "said": [profile_line("p-said", "You want to order dinner in Madrid by June.",
                                  ["obs-intake01"])],
            "resolved": []})
        if with_dispute:
            with open(os.path.join(self.vault, "_system", "inbox.jsonl"), "a", encoding="utf-8") as fh:
                fh.write(json.dumps({"id": "pd1", "kind": "profile-dispute", "ref": "p-said",
                                     "note": "June is too late, I need it by April."}) + "\n")

    def test_the_profile_payload_shows_the_intake_question_and_reply(self):
        self.seed()

        payload = learner.profile_payload(self.vault)

        self.assertEqual(payload["evidence"]["obs-intake01"],
                         {"question": QUESTION_ONE, "quote": "order dinner in Madrid"})
        self.assertEqual(payload["profile"]["said"][0]["id"], "p-said")

    def test_a_dispute_can_name_a_said_line(self):
        self.seed()
        state = read_json(os.path.join(self.vault, "_system", "state.json"))
        entry = submissions.clean_submission(Vault(self.vault), {
            "kind": "profile-dispute", "ref": "p-said", "note": "I said April, not June."}, state)

        self.assertEqual(entry["ref"], "p-said")

    def test_a_dropped_said_line_needs_a_resolved_entry(self):
        self.seed()
        before = read_json(os.path.join(self.vault, "_system", "profile.json"))
        dropped = {"knows": [], "misconceptions": [], "habits": [], "said": [], "resolved": []}
        complete = Script([dropped, dropped])

        result = learner.rebuild_profile(self.vault, complete=complete, now=LATER)

        self.assertEqual(complete.calls, 2)
        self.assertEqual(read_json(os.path.join(self.vault, "_system", "profile.json")), before)
        self.assertEqual(result["said"][0]["id"], "p-said")

    def test_a_disputed_said_line_is_resolved_as_disputed(self):
        self.seed(with_dispute=True)
        resolved = {"knows": [], "misconceptions": [], "habits": [], "said": [],
                    "resolved": [{"misconception_id": "p-said", "reason": "disputed",
                                  "evidence_id": "pd1"}]}
        complete = Script([resolved])

        written = learner.rebuild_profile(self.vault, complete=complete, now=LATER)

        self.assertEqual(complete.calls, 1)
        self.assertEqual(written["said"], [])
        self.assertEqual(written["resolved"], resolved["resolved"])
        self.assertEqual(read_json(os.path.join(self.vault, "_system", "profile.json"))["resolved"],
                         resolved["resolved"])


RESOURCES_OK = """# Spanish Resources

## Sources

- Aprendo Spanish grammar, by Ana Ruiz. The grammar the first units build on.
  See [the book](https://example.org/grammar).
- Academia Madrid. A community to practise with. https://example.org/community

## Notes

- Common phrases for ordering food are on the menu sheet.
  https://example.org/phrases
- Word order in questions, from my own knowledge. [model knowledge]
- The learner's two school years, see [[spanish/learning-records/intake]].
"""


class ResourcesCheckTest(unittest.TestCase):
    def test_a_url_a_model_knowledge_tag_and_a_vault_link_all_pass(self):
        self.assertEqual(content.resources_problems(RESOURCES_OK), [])

    def test_a_note_with_no_source_fails_with_its_line(self):
        text = RESOURCES_OK + "- A note that points nowhere.\n"

        problems = content.resources_problems(text)

        self.assertEqual(len(problems), 1)
        self.assertEqual(problems[0][0], len(RESOURCES_OK.splitlines()) + 1)
        self.assertIn("names no source", problems[0][1])

    def test_a_gap_note_carries_the_gap_tag_instead_of_a_source(self):
        tagged = "# Resources\n\n## Missing\n- No trusted C++ resource yet. [gap]\n"
        untagged = "# Resources\n\n## Gaps\n- No trusted C++ resource yet.\n"

        self.assertEqual(content.resources_problems(tagged), [])
        self.assertEqual([line for line, _ in content.resources_problems(untagged)], [4])

    def test_a_link_at_the_start_of_a_note_is_its_source(self):
        text = ("# Resources\n\n## Docs\n- [vLLM docs](https://docs.vllm.ai/) The engine.\n"
                "  **Use for:** scheduler and block manager.\n")

        self.assertEqual(content.resources_problems(text), [])

    def test_the_check_command_names_the_line_of_a_sourceless_note(self):
        tmp = tempfile.mkdtemp(prefix="edu4self-resources-")
        self.addCleanup(shutil.rmtree, tmp, ignore_errors=True)
        vault = os.path.join(tmp, "vault")
        init = subprocess.run([sys.executable, CLI, "init", vault, "--name", "Kim"],
                              env=cli_env(tmp), stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
                              stderr=subprocess.PIPE, encoding="utf-8", timeout=120)
        self.assertEqual(init.returncode, 0, init.stdout + init.stderr)
        ok = subprocess.run([sys.executable, CLI, "check", "--vault", vault], env=cli_env(tmp),
                            stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                            encoding="utf-8", timeout=120)
        self.assertEqual(ok.returncode, 0, ok.stdout + ok.stderr)

        path = os.path.join(vault, "how-learning-works", "RESOURCES.md")
        with open(path, encoding="utf-8") as fh:
            lines = fh.read().splitlines()
        with open(path, "a", encoding="utf-8") as fh:
            fh.write("\n## More\n- A note with no source at all.\n")
        bad = subprocess.run([sys.executable, CLI, "check", "--vault", vault], env=cli_env(tmp),
                             stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                             encoding="utf-8", timeout=120)

        self.assertEqual(bad.returncode, 1, bad.stdout + bad.stderr)
        note_line = len(lines) + 3
        self.assertIn("RESOURCES.md:%d" % note_line, bad.stdout)
        self.assertIn("names no source", bad.stdout)


if __name__ == "__main__":
    unittest.main()
