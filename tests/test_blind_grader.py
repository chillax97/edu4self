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
sys.path.insert(0, HERE)

from test_answer_reuse_spec import (add_attempt, grade, grade_lines, make_entry,
                                    make_vault, recorder)

LESSON_SENTENCE = "A variable stores a value under a name."
TEACH_TEXT = "Here is the idea again, with an example on a different case."


def write_text(path, text):
    parent = os.path.dirname(path)
    if parent:
        os.makedirs(parent, exist_ok=True)
    with open(path, "w", encoding="utf-8") as fh:
        fh.write(text)


def write_json(path, data):
    write_text(path, json.dumps(data, indent=1))


def checklist(points=None, teach=None):
    values = {"1a": True, "1b": True, "2a": True}
    values.update(points or {})
    return {
        "title": "Graded",
        "detail": "Checked against the key.",
        "teach": teach,
        "questions": [
            {"n": 1, "points": {"1a": values["1a"], "1b": values["1b"]}, "errors": []},
            {"n": 2, "points": {"2a": values["2a"]}, "errors": []},
        ],
        "follow_up": None,
    }


def blind_complete(grade_data, teach=TEACH_TEXT):
    calls = []

    def complete(prompt, schema):
        calls.append({"prompt": prompt, "schema": schema})
        if "questions" in (schema.get("properties") or {}):
            return json.loads(json.dumps(grade_data))
        return {"teach": teach}

    complete.calls = calls
    return complete


def grade_calls(calls):
    return [call for call in calls
            if "questions" in (call["schema"].get("properties") or {})]


def teach_calls(calls):
    return [call for call in calls
            if set(call["schema"].get("properties") or {}) == {"teach"}]


def stored_question(grade_line, number):
    for question in grade_line.get("questions") or []:
        if str(question.get("q", "")).rpartition("#")[2] == str(number):
            return question
    return None


class BlindGraderTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="edu4self-blind-")
        self.addCleanup(shutil.rmtree, self.tmp, ignore_errors=True)

    def vault(self):
        return make_vault(tempfile.mkdtemp(dir=self.tmp))

    def give_lesson(self, vault, href="/vault/spanish/sp-01.md"):
        path = os.path.join(vault, "_system", "state.json")
        with open(path, encoding="utf-8") as fh:
            state = json.load(fh)
        state["topics"][0]["queue"][0]["href"] = href
        write_json(path, state)
        write_text(os.path.join(vault, "spanish", "sp-01.md"),
                   "# Lesson\n\n" + LESSON_SENTENCE + "\n")

    def test_the_grading_prompt_does_not_carry_earlier_misses(self):
        vault = self.vault()
        grade(vault, "a1", recorder(checklist({"1b": False})))
        add_attempt(vault, make_entry("b1", first="A changed first answer.",
                                      second="A changed second answer."))
        complete = recorder(checklist())
        grade(vault, "b1", complete)

        prompt = complete.calls[0]["prompt"]
        self.assertNotIn("missed before", prompt)
        self.assertNotIn("Points missed in earlier grades of this task", prompt)
        self.assertNotIn("question 1 point 1b", prompt)

    def test_the_grading_prompt_carries_the_lesson_text(self):
        vault = self.vault()
        self.give_lesson(vault)
        complete = recorder(checklist())
        grade(vault, "a1", complete)

        prompt = complete.calls[0]["prompt"]
        self.assertIn("The lesson the learner studied", prompt)
        self.assertIn(LESSON_SENTENCE, prompt)

    def test_a_repeat_miss_without_teach_is_taught_without_regrading(self):
        vault = self.vault()
        grade(vault, "a1", recorder(checklist({"1b": False})))
        add_attempt(vault, make_entry("a2", first="Another first answer.",
                                      second="Another second answer."))
        complete = blind_complete(checklist({"1b": False}))
        result = grade(vault, "a2", complete)

        self.assertEqual(result["grade"]["attempt"], "a2")
        self.assertEqual(len(grade_calls(complete.calls)), 1)
        self.assertEqual(len(teach_calls(complete.calls)), 1)

        stored = grade_lines(vault)[-1]
        self.assertEqual(stored["attempt"], "a2")
        self.assertEqual(stored["teach"], TEACH_TEXT)
        question = stored_question(stored, 1)
        self.assertEqual(question["points"], {"1a": True, "1b": False})

    def test_a_task_with_no_lesson_page_still_grades(self):
        vault = self.vault()
        complete = recorder(checklist())
        result = grade(vault, "a1", complete)

        self.assertEqual(result["grade"]["attempt"], "a1")
        self.assertNotIn("The lesson the learner studied", complete.calls[0]["prompt"])


if __name__ == "__main__":
    unittest.main()
