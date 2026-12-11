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


def key_reply():
    return {"sections": [{"n": 2, "points": [
        {"id": pid, "asked": True, "why": "the question asks it"} for pid in POINTS]}]}


def taught_reply(taught=None, terms=()):
    taught = taught or {}
    return {"sections": [{
        "n": 2,
        "points": [{"id": pid, "taught": taught.get(pid, True), "why": "why for " + pid}
                   for pid in POINTS],
        "undefined_terms": list(terms),
    }]}


class FakeComplete:
    def __init__(self, replies):
        self.replies = list(replies)
        self.calls = 0
        self.bodies = []

    def __call__(self, body, schema):
        if "taught" in json.dumps(schema):
            data = copy.deepcopy(self.replies[self.calls])
            self.calls += 1
            self.bodies.append(body)
        else:
            data = key_reply()
        return data, {"agent": "fake", "model": "fake-fast", "session": "fake-session"}


def hint_leak_reply(schema, give):
    data = {"sections": [{
        "n": 2,
        "points": [{"id": pid, "taught": True, "why": "why for " + pid} for pid in POINTS],
        "undefined_terms": [],
    }]}
    try:
        properties = schema["properties"]["sections"]["items"]["properties"]
    except (KeyError, TypeError):
        properties = {}
    for key in properties:
        name = key.lower()
        if any(token in name for token in ("hint", "give", "leak")):
            data["sections"][0][key] = ["2c"] if give else []
    return data


class HintLeakComplete:
    def __init__(self, gives):
        self.gives = list(gives)
        self.calls = 0
        self.bodies = []

    def __call__(self, body, schema):
        give = self.gives[min(self.calls, len(self.gives) - 1)]
        self.calls += 1
        self.bodies.append(body)
        return hint_leak_reply(schema, give), {
            "agent": "fake", "model": "fake-fast", "session": "fake-session"}


class TaughtAuditTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="edu4self-taught-")
        self.addCleanup(shutil.rmtree, self.tmp, ignore_errors=True)
        self.vault = self.tmp
        self.cfg = {"llm": {"fast_model": "fake-fast"}}
        self.task_id = "t1"
        self.topic_path = "topic"
        self.write_state()
        self.write_unit()
        self.write_key()
        self.write_lesson_page()
        self.write_glossary()
        self.write_earlier_lesson()

    def write_state(self, kind="lesson"):
        task = {
            "id": self.task_id,
            "kind": kind,
            "status": "todo",
            "label": self.task_id,
            "title": self.task_id,
            "href": "/vault/%s/lessons/0002-current.html" % self.topic_path,
            "unit": "%s/units/%s.json" % (self.topic_path, self.task_id),
        }
        write_json(os.path.join(self.vault, "_system", "state.json"), {
            "schema": 2,
            "topics": [{"id": "topic", "path": self.topic_path, "queue": [task]}],
        })

    def task(self):
        return read_json(os.path.join(self.vault, "_system", "state.json"))["topics"][0]["queue"][0]

    def write_unit(self):
        unit = {
            "schema": 1,
            "id": self.task_id,
            "topic": "topic",
            "title": "Task one",
            "steps": [{
                "kind": "produce",
                "closed_book": True,
                "questions": [{"n": 2, "prompt": "What is a tick in a trading pair?"}],
            }],
        }
        write_json(os.path.join(self.vault, self.topic_path, "units", self.task_id + ".json"), unit)

    def write_key(self):
        text = (
            "# Answer key: %s\n\n"
            "## 2. Question two\n\n"
            "Skill: none\n\n"
            "Required:\n"
            "- 2a. A pair holds two currencies.\n"
            "- 2b. A tick is the smallest price move.\n"
            "- 2c. Each pair keeps its own last price.\n"
        ) % self.task_id
        write_text(os.path.join(self.vault, "_system", "keys", self.topic_path,
                                self.task_id + ".md"), text)

    def write_lesson_page(self):
        page = (
            "<!doctype html><html><body>"
            "<h2>Current lesson body marker DELTA</h2>"
            "<p>Teaching text about trading pairs.</p>"
            "<ol class=\"exercises\"><li>Exercise list marker ALPHA</li></ol>"
            "</body></html>"
        )
        write_text(os.path.join(self.vault, self.topic_path, "lessons", "0002-current.html"), page)

    def write_glossary(self):
        write_text(os.path.join(self.vault, self.topic_path, "GLOSSARY.md"),
                   "# Glossary\n\n**tick**: Glossary marker BRAVO\n")

    def write_earlier_lesson(self):
        write_text(os.path.join(self.vault, self.topic_path, "lessons", "0001-earlier.html"),
                   "<html><body><p>Earlier lesson marker CHARLIE</p></body></html>")

    def test_a_point_false_in_two_runs_is_flagged(self):
        complete = FakeComplete([
            taught_reply({"2c": False}),
            taught_reply({"2c": False}),
            taught_reply({}),
        ])
        result = gate.taught_audit(self.vault, self.task(), self.cfg, complete=complete)
        self.assertEqual(result["status"], "fail", result)
        problems = [p for p in result["problems"]
                    if p.startswith("section 2 point 2c is tested but not taught:")]
        self.assertTrue(problems, result["problems"])
        self.assertIn("why for 2c", problems[0])
        self.assertEqual(complete.calls, 3, "the taught audit runs three times")

    def test_a_point_false_in_one_run_is_not_flagged(self):
        complete = FakeComplete([
            taught_reply({"2c": False}),
            taught_reply({}),
            taught_reply({}),
        ])
        result = gate.taught_audit(self.vault, self.task(), self.cfg, complete=complete)
        self.assertEqual(result["status"], "ok", result)
        self.assertEqual(result["problems"], [])

    def test_a_term_is_flagged_case_insensitively_across_runs(self):
        complete = FakeComplete([
            taught_reply(terms=["Tick"]),
            taught_reply(terms=["tick "]),
            taught_reply(terms=[]),
        ])
        result = gate.taught_audit(self.vault, self.task(), self.cfg, complete=complete)
        self.assertEqual(result["status"], "fail", result)
        problems = [p for p in result["problems"]
                    if p.lower().startswith('section 2 uses "tick"')]
        self.assertTrue(problems, result["problems"])
        self.assertIn("no lesson or glossary explains", problems[0].lower())

    def test_a_probe_task_is_skipped(self):
        self.write_state(kind="probe")
        complete = FakeComplete([taught_reply({})])
        result = gate.taught_audit(self.vault, self.task(), self.cfg, complete=complete)
        self.assertEqual(result["status"], "skipped", result)
        self.assertEqual(complete.calls, 0, "a probe tests before teaching on purpose")

    def test_the_gate_record_carries_a_failing_taught_audit(self):
        complete = FakeComplete([
            taught_reply({"2c": False}),
            taught_reply({"2c": False}),
            taught_reply({}),
        ])
        record = gate.gate_task(self.vault, self.task_id, self.cfg, complete=complete)
        self.assertEqual(record["taught_audit"]["status"], "fail", record)
        self.assertEqual(record["status"], "fail", record)
        self.assertTrue(any("2c" in p for p in record["problems"]), record["problems"])
        saved = read_json(os.path.join(self.vault, "_system", "gate", self.task_id + ".json"))
        self.assertEqual(saved["taught_audit"]["status"], "fail", saved)

    def test_the_prompt_has_glossary_and_earlier_lessons_but_not_the_exercises(self):
        complete = FakeComplete([taught_reply({})])
        gate.taught_audit(self.vault, self.task(), self.cfg, complete=complete)
        self.assertTrue(complete.bodies, "the taught audit calls the model")
        body = complete.bodies[0]
        self.assertIn("Glossary marker BRAVO", body)
        self.assertIn("Earlier lesson marker CHARLIE", body)
        self.assertIn("Current lesson body marker DELTA", body)
        self.assertNotIn("Exercise list marker ALPHA", body)

    def write_lesson(self, text):
        write_text(os.path.join(self.vault, self.topic_path, "lessons", "0002-current.html"), text)

    def set_question(self, prompt):
        path = os.path.join(self.vault, self.topic_path, "units", self.task_id + ".json")
        unit = read_json(path)
        unit["steps"][0]["questions"][0]["prompt"] = prompt
        write_json(path, unit)

    def set_hint(self, hint):
        path = os.path.join(self.vault, self.topic_path, "units", self.task_id + ".json")
        unit = read_json(path)
        unit["steps"][0]["questions"][0]["hint"] = hint
        write_json(path, unit)

    def set_href(self, href):
        path = os.path.join(self.vault, "_system", "state.json")
        state = read_json(path)
        state["topics"][0]["queue"][0]["href"] = href
        write_json(path, state)

    def test_the_size_cap_keeps_the_current_page_and_glossary_whole(self):
        head = "CURRENT-HEAD-MARKER"
        tail = "CURRENT-TAIL-MARKER"
        body = "x" * (gate.TAUGHT_SOURCE_CAP + 500)
        self.write_lesson("<html><body><p>%s %s %s</p></body></html>" % (head, body, tail))
        write_text(os.path.join(self.vault, self.topic_path, "GLOSSARY.md"),
                   "# Glossary\n\nGLOSSARY-HEAD-MARKER\n")
        complete = FakeComplete([taught_reply({}), taught_reply({}), taught_reply({})])
        result = gate.taught_audit(self.vault, self.task(), self.cfg, complete=complete)
        self.assertEqual(result["status"], "ok", result)
        prompt = complete.bodies[0]
        self.assertIn(tail, prompt)
        self.assertIn("GLOSSARY-HEAD-MARKER", prompt)

    def test_the_topic_path_drives_glossary_earlier_lessons_and_markdown(self):
        self.set_href("/vault/%s/zzz-lesson.html" % self.topic_path)
        write_text(os.path.join(self.vault, self.topic_path, "zzz-lesson.html"),
                   "<html><body><p>Current page marker DELTA</p></body></html>")
        write_text(os.path.join(self.vault, self.topic_path, "MISSION.md"),
                   "# Mission\n\nMISSION marker\n")
        write_text(os.path.join(self.vault, self.topic_path, "lessons", "0001-earlier.md"),
                   "# Earlier\n\nPlain markdown with Vec<T> marker.\n")
        complete = FakeComplete([taught_reply({}), taught_reply({}), taught_reply({})])
        gate.taught_audit(self.vault, self.task(), self.cfg, complete=complete)
        prompt = complete.bodies[0]
        self.assertIn("Current page marker DELTA", prompt)
        self.assertIn("Topic glossary (GLOSSARY.md):", prompt)
        self.assertIn("Vec<T> marker", prompt)
        self.assertNotIn("MISSION marker", prompt)

    def test_a_term_only_inside_another_word_is_not_flagged(self):
        self.set_question("How do you reset the timer?")
        complete = FakeComplete([
            taught_reply(terms=["set"]),
            taught_reply(terms=["set"]),
            taught_reply(terms=["set"]),
        ])
        result = gate.taught_audit(self.vault, self.task(), self.cfg, complete=complete)
        self.assertEqual(result["status"], "ok", result)
        self.assertEqual(result["problems"], [])

    def test_a_point_in_an_open_section_is_not_flagged(self):
        write_text(os.path.join(self.vault, "_system", "keys", self.topic_path,
                                self.task_id + ".md"),
                   "# Answer key: %s\n\n## 2. Question two\n\nCriteria:\n"
                   "- 2a. The answer compares two currencies.\n"
                   "- 2b. It names a price move.\n"
                   "- 2c. It explains the last price.\n" % self.task_id)
        complete = FakeComplete([
            taught_reply({"2c": False}),
            taught_reply({"2c": False}),
            taught_reply({}),
        ])
        result = gate.taught_audit(self.vault, self.task(), self.cfg, complete=complete)
        self.assertEqual(result["status"], "ok", result)
        self.assertFalse(any("2c" in problem for problem in result["problems"]),
                         result["problems"])

    def test_a_hint_that_gives_away_a_point_in_two_runs_is_flagged(self):
        self.set_hint("It keeps its own last price.")
        complete = HintLeakComplete([True, True, False])
        result = gate.taught_audit(self.vault, self.task(), self.cfg, complete=complete)
        self.assertEqual(complete.calls, 3)
        self.assertEqual(result["status"], "fail", result)
        self.assertIn("section 2 hint gives away point 2c", result["problems"])

    def test_a_nested_exercises_list_is_removed_whole(self):
        self.write_lesson(
            "<html><body><p>PAGE-BEFORE</p>"
            "<ol class=\"exercises\">"
            "<li>EXERCISE-ONE"
            "<ol><li>NESTED-STEP</li></ol>"
            "EXERCISE-TRAILING</li>"
            "<li>EXERCISE-TWO</li>"
            "</ol>"
            "<p>PAGE-AFTER</p></body></html>"
        )
        complete = FakeComplete([taught_reply({})])
        gate.taught_audit(self.vault, self.task(), self.cfg, complete=complete)
        prompt = complete.bodies[0]
        self.assertIn("PAGE-BEFORE", prompt)
        self.assertIn("PAGE-AFTER", prompt)
        for marker in ("EXERCISE-ONE", "NESTED-STEP", "EXERCISE-TRAILING", "EXERCISE-TWO"):
            self.assertNotIn(marker, prompt)


if __name__ == "__main__":
    unittest.main()
