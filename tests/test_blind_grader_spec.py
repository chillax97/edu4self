import json
import os
import shutil
import sys
import tempfile
import unittest
from datetime import datetime, timezone

HERE = os.path.dirname(os.path.abspath(__file__))
ENGINE = os.path.dirname(HERE)
APP = os.path.join(ENGINE, "app")
sys.path.insert(0, APP)

import grader

NOW = datetime(2026, 6, 1, 12, 0, 0, tzinfo=timezone.utc)
TEACH_TEXT = "Here is the idea again, with an example."
LESSON_SENTENCE = "The harbour bell rang twice at dawn."
EXERCISE_MARKER = "ZZQUILL exercise marker"

KEY_TEXT = """# Answer key: sp-01

## 1. Question one

Skill: skill-alpha

Required:
- 1a. First required point.
- 1b. Second required point.

## 2. Question two

Skill: none

Required:
- 2a. Third required point.
"""

LESSON_HTML = """<!doctype html>
<html>
<head><title>A lesson</title></head>
<body>
<h1>Retrieval</h1>
<p>The harbour bell rang twice at dawn.</p>
<p>Trying to recall an answer strengthens the memory of it.</p>
<ol class="exercises">
<li>ZZQUILL exercise marker listing every question of the lesson</li>
</ol>
</body>
</html>
"""


def write_text(path, text):
    parent = os.path.dirname(path)
    if parent:
        os.makedirs(parent, exist_ok=True)
    with open(path, "w", encoding="utf-8") as fh:
        fh.write(text)


def write_json(path, data):
    write_text(path, json.dumps(data, indent=1))


def make_entry(entry_id, answer="My answer from memory."):
    return {
        "id": entry_id,
        "ts": "2026-06-01T10:00:00+00:00",
        "topic": "spanish",
        "task": "sp-01",
        "kind": "answers",
        "honor": True,
        "fields": {"1. Prompt 1": answer},
        "note": "",
        "title": "",
    }


def make_graph():
    return {
        "schema": 1,
        "topic": "spanish",
        "version": 1,
        "regions": [{"code": "A", "name": "Core"}],
        "skills": [
            {"id": "skill-alpha", "name": "Alpha", "region": "A", "can": "Show alpha.", "requires": []},
        ],
        "changes": [{"version": 1, "date": "2026-06-01", "why": "Initial."}],
    }


def make_vault(root, lesson=True, entries=None):
    vault = os.path.join(root, "vault")
    task = {
        "id": "sp-01",
        "kind": "lesson",
        "status": "todo",
        "label": "sp-01",
        "title": "Title sp-01",
        "submit": {"type": "answers", "intro": "From memory.", "fields": ["1. Prompt 1"]},
    }
    if lesson:
        task["href"] = "/vault/spanish/lessons/0001-retrieval.html"
        write_text(os.path.join(vault, "spanish", "lessons", "0001-retrieval.html"), LESSON_HTML)
    state = {"schema": 2, "topics": [{
        "id": "spanish",
        "title": "Spanish",
        "path": "spanish",
        "queue": [task],
    }]}
    write_json(os.path.join(vault, "_system", "state.json"), state)
    write_json(os.path.join(vault, "spanish", "graph.json"), make_graph())
    write_text(os.path.join(vault, "_system", "keys", "spanish", "sp-01.md"), KEY_TEXT)
    lines = entries if entries is not None else [make_entry("a1")]
    write_text(os.path.join(vault, "_system", "inbox.jsonl"),
               "".join(json.dumps(entry) + "\n" for entry in lines))
    return vault


def add_attempt(vault, entry):
    path = os.path.join(vault, "_system", "inbox.jsonl")
    with open(path, "a", encoding="utf-8") as fh:
        fh.write(json.dumps(entry) + "\n")


def grade_lines(vault):
    path = os.path.join(vault, "_system", "grades.jsonl")
    with open(path, encoding="utf-8") as fh:
        return [json.loads(line) for line in fh if line.strip()]


def miss_checklist(teach=None):
    return {
        "title": "Graded",
        "detail": "One required point is missing.",
        "teach": teach,
        "questions": [
            {"n": 1, "points": {"1a": False, "1b": True}, "errors": [],
             "missing": {"1a": "You left out the first point."}},
            {"n": 2, "points": {"2a": True}, "errors": []},
        ],
        "follow_up": None,
    }


def met_checklist():
    return {
        "title": "Graded",
        "detail": "Checked against the key.",
        "teach": TEACH_TEXT,
        "questions": [
            {"n": 1, "points": {"1a": True, "1b": True}, "errors": []},
            {"n": 2, "points": {"2a": True}, "errors": []},
        ],
        "follow_up": None,
    }


def recorder(data):
    calls = []

    def complete(prompt, schema):
        properties = (schema or {}).get("properties") or {}
        if "questions" not in properties and set(properties) != {"teach"}:
            return {}
        calls.append({"prompt": prompt, "schema": schema})
        return json.loads(json.dumps(data))

    complete.calls = calls
    return complete


def teach_then_checklist(checklist, teach=TEACH_TEXT):
    calls = []

    def complete(prompt, schema):
        properties = (schema or {}).get("properties") or {}
        if set(properties) == {"teach"}:
            calls.append({"prompt": prompt, "schema": schema})
            return {"teach": teach}
        if "questions" not in properties:
            return {}
        calls.append({"prompt": prompt, "schema": schema})
        return json.loads(json.dumps(checklist))

    complete.calls = calls
    return complete


def grade(vault, attempt_id, complete):
    return grader.grade_attempt(vault, attempt_id, {}, now=NOW, complete=complete)


def points_by_question(stored):
    result = {}
    for question in stored.get("questions") or []:
        number = str(question.get("q")).rpartition("#")[2]
        result[number] = question.get("points")
    return result


class SpecCase(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="edu4self-bg-")
        self.addCleanup(shutil.rmtree, self.tmp, ignore_errors=True)

    def vault(self, **kwargs):
        return make_vault(tempfile.mkdtemp(dir=self.tmp), **kwargs)


class NoHistoryTest(SpecCase):
    def test_an_earlier_miss_is_not_in_the_next_grading_prompt(self):
        vault = self.vault()
        grade(vault, "a1", recorder(miss_checklist()))

        add_attempt(vault, make_entry("b1", answer="A different answer entirely."))
        complete = recorder(met_checklist())
        grade(vault, "b1", complete)

        prompt = complete.calls[0]["prompt"]
        self.assertNotIn("missed before", prompt.lower())
        self.assertNotIn("points missed in earlier grades", prompt.lower())
        naming = [line for line in prompt.splitlines()
                  if "1a" in line and "miss" in line.lower()]
        self.assertEqual(naming, [], prompt)


class LessonTest(SpecCase):
    def test_the_grading_prompt_contains_the_lesson(self):
        vault = self.vault()
        complete = recorder(met_checklist())
        grade(vault, "a1", complete)

        prompt = complete.calls[0]["prompt"]
        self.assertIn(LESSON_SENTENCE, prompt)

    def test_the_exercise_list_is_not_in_the_grading_prompt(self):
        vault = self.vault()
        complete = recorder(met_checklist())
        grade(vault, "a1", complete)

        prompt = complete.calls[0]["prompt"]
        self.assertNotIn(EXERCISE_MARKER, prompt)


class RepeatMissTest(SpecCase):
    def test_a_repeat_miss_writes_the_teach_and_keeps_the_points(self):
        vault = self.vault()
        grade(vault, "a1", recorder(miss_checklist()))

        add_attempt(vault, make_entry("b1", answer="A different answer entirely."))
        complete = teach_then_checklist(miss_checklist())
        grade(vault, "b1", complete)

        self.assertEqual(len(complete.calls), 2)
        self.assertIn("questions", (complete.calls[0]["schema"] or {}).get("properties") or {})
        self.assertEqual(set((complete.calls[1]["schema"] or {}).get("properties") or {}), {"teach"})

        stored = grade_lines(vault)[-1]
        self.assertEqual(stored["attempt"], "b1")
        self.assertEqual(points_by_question(stored), {
            "1": {"1a": False, "1b": True},
            "2": {"2a": True},
        })
        self.assertEqual(stored.get("teach"), TEACH_TEXT)


class NoLessonTest(SpecCase):
    def test_a_task_without_a_lesson_page_still_records_a_grade(self):
        vault = self.vault(lesson=False)
        complete = recorder(met_checklist())
        result = grade(vault, "a1", complete)

        self.assertTrue(result["grade"].get("id"))
        stored = grade_lines(vault)[-1]
        self.assertEqual(stored["attempt"], "a1")
        self.assertEqual(points_by_question(stored), {
            "1": {"1a": True, "1b": True},
            "2": {"2a": True},
        })


if __name__ == "__main__":
    unittest.main()
