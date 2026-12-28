import copy
import json
import os
import shutil
import sys
import tempfile
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
ENGINE = os.path.dirname(HERE)
APP = os.path.join(ENGINE, "app")
sys.path.insert(0, APP)

import gate


def write_text(path, text):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w", encoding="utf-8") as fh:
        fh.write(text)


def write_json(path, data):
    write_text(path, json.dumps(data, indent=1))


def read_json(path):
    with open(path, encoding="utf-8") as fh:
        return json.load(fh)


POINTS = ("2a", "2b", "2c")


def points_reply(taught=None, terms=None, gives=None):
    taught = taught or {}
    return {"sections": [{
        "n": 2,
        "points": [{"id": pid, "taught": taught.get(pid, True), "why": "why for " + pid}
                   for pid in POINTS],
        "undefined_terms": list(terms or []),
        "hint_gives": list(gives or []),
    }]}


class FakeTaught:
    def __init__(self, replies):
        self.replies = list(replies)
        self.calls = 0

    def __call__(self, body, schema):
        data = copy.deepcopy(self.replies[min(self.calls, len(self.replies) - 1)])
        self.calls += 1
        return data, {"agent": "fake", "model": "fake-fast", "session": "fake-session"}


class SkillNoneSpecTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="edu4self-w2e-")
        self.addCleanup(shutil.rmtree, self.tmp, ignore_errors=True)
        self.vault = self.tmp
        self.cfg = {"llm": {"fast_model": "fake-fast"}}
        self.task_id = "t1"
        self.topic = "topic"
        self.write_state()
        self.write_lesson_page()
        self.write_glossary()
        self.write_key(["Skill: none"])

    def write_state(self, fields=None, hints=None):
        task = {
            "id": self.task_id,
            "kind": "lesson",
            "status": "todo",
            "label": self.task_id,
            "title": self.task_id,
            "href": "/vault/%s/lessons/0002-current.html" % self.topic,
            "submit": {
                "type": "answers",
                "fields": fields or ["Warm-up question", "What is a tick in a trading pair?"],
                "hints": hints or [None, None],
            },
        }
        write_json(os.path.join(self.vault, "_system", "state.json"), {
            "schema": 2,
            "topics": [{"id": self.topic, "path": self.topic, "queue": [task]}],
        })

    def task(self):
        return read_json(os.path.join(self.vault, "_system", "state.json"))["topics"][0]["queue"][0]

    def set_hint(self, hint):
        path = os.path.join(self.vault, "_system", "state.json")
        state = read_json(path)
        state["topics"][0]["queue"][0]["submit"]["hints"][1] = hint
        write_json(path, state)

    def write_key(self, skill_lines, points=POINTS):
        lines = ["# Answer key: %s" % self.task_id, "", "## 2. Question two", ""]
        if skill_lines is not None:
            lines.extend(skill_lines)
            lines.append("")
        lines.append("Required:")
        lines.extend("- %s. A claim for %s." % (pid, pid) for pid in points)
        write_text(os.path.join(self.vault, "_system", "keys", self.topic,
                                self.task_id + ".md"), "\n".join(lines) + "\n")

    def write_lesson_page(self):
        page = (
            "<!doctype html><html><body>"
            "<h2>Lesson body</h2>"
            "<p>Teaching text about trading pairs.</p>"
            "</body></html>"
        )
        write_text(os.path.join(self.vault, self.topic, "lessons", "0002-current.html"), page)

    def write_glossary(self):
        write_text(os.path.join(self.vault, self.topic, "GLOSSARY.md"),
                   "# Glossary\n\n**pair**: two currencies.\n")

    def test_declared_none_section_skips_points_voted_false_in_all_three_runs(self):
        complete = FakeTaught([
            points_reply({"2a": False, "2b": False, "2c": False}),
            points_reply({"2a": False, "2b": False, "2c": False}),
            points_reply({"2a": False, "2b": False, "2c": False}),
        ])
        result = gate.taught_audit(self.vault, self.task(), self.cfg, complete=complete)
        self.assertEqual(result["status"], "ok", result)
        self.assertEqual(result["votes"], [])
        self.assertEqual(result["splits"], [])
        self.assertEqual(result["flagged"], [])
        self.assertEqual(result["problems"], [])
        self.assertEqual(complete.calls, 3)

    def test_declared_none_section_still_flags_undefined_term(self):
        complete = FakeTaught([
            points_reply({}, terms=["tick"]),
            points_reply({}, terms=["tick"]),
            points_reply({}, terms=[]),
        ])
        result = gate.taught_audit(self.vault, self.task(), self.cfg, complete=complete)
        self.assertEqual(result["status"], "fail", result)
        self.assertIn({"n": 2, "term": "tick"}, result["flagged"])
        self.assertIn('section 2 uses "tick", which no lesson or glossary explains',
                      result["problems"])

    def test_declared_none_section_still_flags_hint_gives(self):
        self.set_hint("It keeps its own last price.")
        complete = FakeTaught([
            points_reply({}, gives=["2c"]),
            points_reply({}, gives=["2c"]),
            points_reply({}, gives=[]),
        ])
        result = gate.taught_audit(self.vault, self.task(), self.cfg, complete=complete)
        self.assertEqual(result["status"], "fail", result)
        self.assertIn({"n": 2, "id": "2c", "hint": True}, result["flagged"])
        self.assertIn("section 2 hint gives away point 2c", result["problems"])

    def test_missing_skill_line_is_not_treated_as_declared_none(self):
        self.write_key([])
        complete = FakeTaught([
            points_reply({"2c": False}),
            points_reply({"2c": False}),
            points_reply({}),
        ])
        result = gate.taught_audit(self.vault, self.task(), self.cfg, complete=complete)
        self.assertEqual(result["status"], "fail", result)
        self.assertIn({"n": 2, "id": "2c", "why": "why for 2c"}, result["flagged"])
        self.assertIn("section 2 point 2c is tested but not taught: why for 2c",
                      result["problems"])

    def test_duplicate_skill_lines_are_not_treated_as_declared_none(self):
        self.write_key(["Skill: none", "Skill: none"])
        complete = FakeTaught([
            points_reply({"2c": False}),
            points_reply({"2c": False}),
            points_reply({}),
        ])
        result = gate.taught_audit(self.vault, self.task(), self.cfg, complete=complete)
        self.assertEqual(result["status"], "fail", result)
        self.assertIn({"n": 2, "id": "2c", "why": "why for 2c"}, result["flagged"])
        self.assertIn("section 2 point 2c is tested but not taught: why for 2c",
                      result["problems"])

    def test_points_audited_only_on_real_skill_section(self):
        self.write_state(fields=["What is a pair?", "What is a tick?"])
        key_text = (
            "# Answer key: %s\n\n"
            "## 1. Question one\n\n"
            "Skill: skill-a\n\n"
            "Required:\n"
            "- 1a. First real-skill point.\n"
            "- 1b. Second real-skill point.\n\n"
            "## 2. Question two\n\n"
            "Skill: none\n\n"
            "Required:\n"
            "- 2a. First none point.\n"
            "- 2b. Second none point.\n"
            "- 2c. Third none point.\n"
        ) % self.task_id
        write_text(os.path.join(self.vault, "_system", "keys", self.topic,
                                self.task_id + ".md"), key_text)

        def reply(one_false):
            return {"sections": [
                {"n": 1, "points": [
                    {"id": "1a", "taught": not one_false, "why": "why 1a"},
                    {"id": "1b", "taught": True, "why": "why 1b"}],
                 "undefined_terms": [], "hint_gives": []},
                {"n": 2, "points": [
                    {"id": pid, "taught": False, "why": "why " + pid} for pid in POINTS],
                 "undefined_terms": [], "hint_gives": []},
            ]}

        complete = FakeTaught([reply(True), reply(True), reply(False)])
        result = gate.taught_audit(self.vault, self.task(), self.cfg, complete=complete)
        self.assertEqual(result["status"], "fail", result)
        self.assertEqual(result["flagged"], [{"n": 1, "id": "1a", "why": "why 1a"}])
        self.assertEqual(result["problems"],
                         ["section 1 point 1a is tested but not taught: why 1a"])
        self.assertEqual(result["votes"], [
            {"n": 1, "id": "1a", "taught": [False, False, True],
             "whys": ["why 1a", "why 1a", "why 1a"]},
            {"n": 1, "id": "1b", "taught": [True, True, True],
             "whys": ["why 1b", "why 1b", "why 1b"]},
        ])
        self.assertEqual(result["splits"], [])


if __name__ == "__main__":
    unittest.main()
