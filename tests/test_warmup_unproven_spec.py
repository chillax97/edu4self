import json
import os
import shutil
import sys
import tempfile
import unittest
from datetime import datetime, timedelta

HERE = os.path.dirname(os.path.abspath(__file__))
ENGINE = os.path.dirname(HERE)
APP = os.path.join(ENGINE, "app")
sys.path.insert(0, APP)

import content
import progress

NOW = datetime(2026, 12, 5, 12, 0).astimezone()


def write_text(path, text):
    parent = os.path.dirname(path)
    if parent:
        os.makedirs(parent, exist_ok=True)
    with open(path, "w", encoding="utf-8") as fh:
        fh.write(text)


def write_json(path, data):
    write_text(path, json.dumps(data, indent=1))


def when(days_ago):
    value = NOW - timedelta(days=days_ago)
    return value.replace(hour=12, minute=0, second=0, microsecond=0).isoformat()


def graph_of(topic, skills):
    return {
        "schema": 1,
        "topic": topic,
        "version": 1,
        "regions": [{"code": "A", "name": "Core"}],
        "skills": [
            {
                "id": skill["id"],
                "name": skill.get("name", skill["id"]),
                "region": "A",
                "can": "Can do it.",
                "requires": list(skill.get("requires") or []),
            }
            for skill in skills
        ],
        "changes": [{"version": 1, "date": "2026-06-01", "why": "Initial."}],
    }


def key_text(task_id, skills):
    lines = ["# Answer key: %s" % task_id, ""]
    for index, skill in enumerate(skills, start=1):
        lines.append("## %d. Question %d" % (index, index))
        lines.append("")
        lines.append("Skill: %s" % skill)
        lines.append("")
        lines.append("Required:")
        lines.append("- %da. Core point." % index)
        lines.append("")
    return "\n".join(lines) + "\n"


def unit_of(topic, task_id, prompts):
    return {
        "schema": 1,
        "id": task_id,
        "topic": topic,
        "title": task_id,
        "steps": [
            {
                "kind": "produce",
                "closed_book": True,
                "calculator": False,
                "questions": [{"n": n, "prompt": prompt} for n, prompt in sorted(prompts.items())],
            }
        ],
    }


def grade(grade_id, topic, task, skill, outcome, days_ago=0, kind=None):
    ts = when(days_ago)
    entry = {
        "type": "grade",
        "id": grade_id,
        "ts": ts,
        "answered": ts,
        "topic": topic,
        "task": task,
        "attempt": grade_id,
        "passed": outcome == "met",
        "questions": [{"q": "%s#1" % task, "skill": skill, "outcome": outcome}],
    }
    if kind is not None:
        entry["kind"] = kind
    return entry


def due_grades(topic, task, skill):
    return [
        grade("due-%d" % index, topic, task, skill, "met", days_ago=day)
        for index, day in enumerate((24, 21))
    ]


class SpecCase(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="edu4self-warmup-spec-")
        self.vault = os.path.join(self.tmp, "vault")
        os.makedirs(os.path.join(self.vault, "_system"), exist_ok=True)

    def tearDown(self):
        shutil.rmtree(self.tmp, ignore_errors=True)

    def build(self, topics):
        state = {
            "schema": 2,
            "updated": NOW.isoformat(),
            "learner": "Kim",
            "topics": [],
            "linked_topics": [],
        }
        for spec in topics:
            tid = spec["id"]
            path = spec.get("path", tid)
            queue = []
            for task in spec.get("tasks") or []:
                if isinstance(task, str):
                    task = {"id": task}
                item = {
                    "id": task["id"],
                    "kind": task.get("kind", "lesson"),
                    "status": task.get("status", "todo"),
                    "label": task["id"],
                    "title": task.get("title", task["id"]),
                }
                if task.get("unit"):
                    item["unit"] = path + "/units/" + task["id"] + ".json"
                    write_json(
                        os.path.join(self.vault, item["unit"]),
                        unit_of(tid, task["id"], task["unit"]),
                    )
                queue.append(item)
            state["topics"].append(
                {"id": tid, "title": tid, "path": path, "color": "#13a38b", "queue": queue}
            )
            write_json(os.path.join(self.vault, path, "graph.json"), graph_of(tid, spec["skills"]))
            for task_id, skills in (spec.get("keys") or {}).items():
                write_text(
                    os.path.join(self.vault, "_system", "keys", path, task_id + ".md"),
                    key_text(task_id, skills),
                )
        write_json(os.path.join(self.vault, "_system", "state.json"), state)
        self.state = state
        return content.load_content(self.vault, state)

    def project(self, content_map, entries=(), grades=()):
        return progress.project(self.state, content_map, list(entries), list(grades), NOW)

    def pick(self, content_map, projection, entries=(), blocks=(), grades=()):
        return progress.pick_recall(
            self.state,
            list(entries),
            list(blocks),
            list(grades),
            NOW,
            projection=projection,
            content_map=content_map,
            vault=self.vault,
        )


class UnprovenRulesTest(SpecCase):
    def test_probe_only_miss_is_not_unproven(self):
        content_map = self.build(
            [
                {
                    "id": "alpha",
                    "skills": [{"id": "sk-a", "name": "Retrieval strength"}],
                    "tasks": [{"id": "p1", "kind": "probe"}],
                    "keys": {"p1": ["sk-a"]},
                }
            ]
        )
        grades = [grade("g1", "alpha", "p1", "sk-a", "missed", kind="probe")]
        topic = self.project(content_map, grades=grades)["topics"]["alpha"]
        self.assertEqual(topic["skills"]["sk-a"]["missed"], 1)
        self.assertLess(topic["skills"]["sk-a"]["level"], 2)
        self.assertIn("unproven", topic)
        self.assertEqual(topic["unproven"], [])

    def test_recall_miss_that_drops_a_proven_skill_is_unproven(self):
        content_map = self.build(
            [
                {
                    "id": "alpha",
                    "skills": [{"id": "sk-a", "name": "Retrieval strength"}],
                    "tasks": ["a1"],
                    "keys": {"a1": ["sk-a"]},
                }
            ]
        )
        proven = self.project(
            content_map, grades=[grade("g1", "alpha", "a1", "sk-a", "met", days_ago=10)]
        )
        self.assertGreaterEqual(proven["topics"]["alpha"]["skills"]["sk-a"]["level"], 2)
        grades = [
            grade("g1", "alpha", "a1", "sk-a", "met", days_ago=10),
            grade("g2", "alpha", "a1", "sk-a", "missed", kind="recall"),
        ]
        topic = self.project(content_map, grades=grades)["topics"]["alpha"]
        self.assertLess(topic["skills"]["sk-a"]["level"], 2)
        self.assertIn("unproven", topic)
        self.assertEqual(topic["unproven"], ["sk-a"])


class WarmupUnprovenTest(SpecCase):
    def test_unproven_skill_with_an_auto_question_is_picked_outside_recall_due(self):
        content_map = self.build(
            [
                {
                    "id": "alpha",
                    "skills": [{"id": "sk-a", "name": "Retrieval strength"}],
                    "tasks": [{"id": "a1", "unit": {1: "What is retrieval strength?"}}],
                    "keys": {"a1": ["sk-a"]},
                }
            ]
        )
        grades = [grade("g1", "alpha", "a1", "sk-a", "missed")]
        projection = self.project(content_map, grades=grades)
        self.assertEqual(projection["recall_due"], [])
        self.assertEqual(projection["topics"]["alpha"]["unproven"], ["sk-a"])
        picked = self.pick(content_map, projection, grades=grades)
        self.assertEqual([q["id"] for q in picked["questions"]], ["auto:a1#1"])

    def test_a_due_skill_comes_before_an_unproven_skill(self):
        content_map = self.build(
            [
                {
                    "id": "alpha",
                    "skills": [
                        {"id": "sk-a", "name": "Skill A"},
                        {"id": "sk-b", "name": "Skill B"},
                    ],
                    "tasks": [
                        {"id": "t1", "unit": {1: "Prompt A"}},
                        {"id": "a1", "unit": {1: "Prompt B"}},
                    ],
                    "keys": {"t1": ["sk-a"], "a1": ["sk-b"]},
                }
            ]
        )
        grades = due_grades("alpha", "t1", "sk-a") + [
            grade("m1", "alpha", "a1", "sk-b", "missed")
        ]
        projection = self.project(content_map, grades=grades)
        self.assertEqual([row["skill"] for row in projection["recall_due"]], ["sk-a"])
        self.assertEqual(projection["topics"]["alpha"]["unproven"], ["sk-b"])
        picked = self.pick(content_map, projection, grades=grades)
        self.assertEqual([q["id"] for q in picked["questions"]], ["auto:t1#1", "auto:a1#1"])

    def test_an_unproven_skill_asked_today_is_not_picked(self):
        content_map = self.build(
            [
                {
                    "id": "alpha",
                    "skills": [
                        {"id": "sk-b", "name": "Skill B"},
                        {"id": "sk-c", "name": "Skill C"},
                    ],
                    "tasks": [
                        {"id": "b1", "unit": {1: "Prompt B"}},
                        {"id": "c1", "unit": {1: "Prompt C"}},
                    ],
                    "keys": {"b1": ["sk-b"], "c1": ["sk-c"]},
                }
            ]
        )
        grades = [
            grade("g1", "alpha", "b1", "sk-b", "missed"),
            grade("g2", "alpha", "c1", "sk-c", "missed"),
        ]
        projection = self.project(content_map, grades=grades)
        self.assertEqual(projection["topics"]["alpha"]["unproven"], ["sk-b", "sk-c"])
        entries = [{"id": "r1", "ts": when(0), "kind": "recall", "recall": ["auto:b1#1"]}]
        picked = self.pick(content_map, projection, entries=entries, grades=grades)
        self.assertEqual([q["id"] for q in picked["questions"]], ["auto:c1#1"])

    def test_an_unproven_skill_without_a_recall_question_is_missing(self):
        content_map = self.build(
            [
                {
                    "id": "alpha",
                    "skills": [{"id": "sk-b", "name": "Retrieval strength"}],
                    "tasks": ["a1"],
                    "keys": {},
                }
            ]
        )
        grades = [grade("g1", "alpha", "a1", "sk-b", "missed")]
        projection = self.project(content_map, grades=grades)
        self.assertEqual(projection["topics"]["alpha"]["unproven"], ["sk-b"])
        picked = self.pick(content_map, projection, grades=grades)
        self.assertEqual(picked["questions"], [])
        self.assertEqual(
            [(row["topic"], row["skill"], row["name"]) for row in picked["missing"]],
            [("alpha", "sk-b", "Retrieval strength")],
        )


if __name__ == "__main__":
    unittest.main()
