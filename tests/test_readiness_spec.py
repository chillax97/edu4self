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

import content  # noqa: E402
import progress  # noqa: E402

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


def grade(grade_id, topic, task, skill, outcome, days_ago=0):
    ts = when(days_ago)
    return {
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


def skip(entry_id, topic, skill, days_ago=0):
    return {"id": entry_id, "kind": "skip", "topic": topic, "skill": skill, "ts": when(days_ago)}


class SpecCase(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="edu4self-readiness-spec-")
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
            queue = [
                {"id": task, "kind": "lesson", "status": "todo", "label": task, "title": task}
                for task in spec.get("tasks") or []
            ]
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

    def project(self, content_map, inbox=(), grades=()):
        return progress.project(self.state, content_map, list(inbox), list(grades), NOW)


def one_skill_topic(skills=None):
    return {
        "id": "alpha",
        "skills": skills or [{"id": "sk-a", "name": "Retrieval strength"}],
        "tasks": ["a1"],
        "keys": {"a1": ["sk-a"]},
    }


class UnprovenTest(SpecCase):
    def test_missed_once_and_never_met_is_unproven(self):
        content_map = self.build([one_skill_topic()])
        data = self.project(content_map, grades=[grade("g1", "alpha", "a1", "sk-a", "missed")])
        topic = data["topics"]["alpha"]
        self.assertEqual(topic["skills"]["sk-a"]["missed"], 1)
        self.assertLess(topic["skills"]["sk-a"]["level"], 2)
        self.assertEqual(topic["unproven"], ["sk-a"])

    def test_met_later_to_level_two_leaves_unproven(self):
        content_map = self.build([one_skill_topic()])
        grades = [
            grade("g1", "alpha", "a1", "sk-a", "missed", days_ago=3),
            grade("g2", "alpha", "a1", "sk-a", "met", days_ago=0),
        ]
        data = self.project(content_map, grades=grades)
        topic = data["topics"]["alpha"]
        self.assertEqual(topic["skills"]["sk-a"]["level"], 2)
        self.assertEqual(topic["unproven"], [])

    def test_skipped_missed_skill_not_listed(self):
        content_map = self.build([one_skill_topic()])
        data = self.project(
            content_map,
            inbox=[skip("s1", "alpha", "sk-a")],
            grades=[grade("g1", "alpha", "a1", "sk-a", "missed")],
        )
        topic = data["topics"]["alpha"]
        self.assertIs(topic["skills"]["sk-a"]["skipped"], True)
        self.assertEqual(topic["unproven"], [])

    def test_never_tried_skill_not_listed(self):
        content_map = self.build(
            [
                one_skill_topic(
                    skills=[
                        {"id": "sk-a", "name": "Retrieval strength"},
                        {"id": "sk-b", "name": "Interleaving"},
                    ]
                )
            ]
        )
        data = self.project(content_map, grades=[grade("g1", "alpha", "a1", "sk-a", "missed")])
        self.assertEqual(data["topics"]["alpha"]["unproven"], ["sk-a"])

    def test_empty_list_when_computed_has_no_misses(self):
        content_map = self.build([one_skill_topic()])
        data = self.project(content_map)
        topic = data["topics"]["alpha"]
        self.assertIn("unproven", topic)
        self.assertEqual(topic["unproven"], [])

    def test_ids_are_in_graph_order_not_sorted(self):
        skills = [
            {"id": "sk-z", "name": "Zeta"},
            {"id": "sk-a", "name": "Alpha"},
        ]
        topic = {
            "id": "alpha",
            "skills": skills,
            "tasks": ["a1"],
            "keys": {"a1": ["sk-z", "sk-a"]},
        }
        content_map = self.build([topic])
        grades = [
            grade("g1", "alpha", "a1", "sk-z", "missed"),
            grade("g2", "alpha", "a1", "sk-a", "missed"),
        ]
        data = self.project(content_map, grades=grades)
        self.assertEqual(data["topics"]["alpha"]["unproven"], ["sk-z", "sk-a"])


class ReadinessTest(SpecCase):
    def graph_topic(self):
        return {
            "id": "alpha",
            "skills": [
                {"id": "sk-06", "name": "Retrieval strength"},
                {
                    "id": "sk-07a",
                    "name": "Spacing",
                    "requires": ["sk-06"],
                },
            ],
            "tasks": ["06", "07a"],
            "keys": {"06": ["sk-06"], "07a": ["sk-07a"]},
        }

    def test_missed_prerequisite_blocks_07a_and_needs_names_it(self):
        content_map = self.build([self.graph_topic()])
        data = self.project(content_map, grades=[grade("g1", "alpha", "06", "sk-06", "missed")])
        task = data["topics"]["alpha"]["tasks"]["07a"]
        self.assertIs(task["ready"], False)
        self.assertEqual(task["needs"], ["sk-06"])

    def test_skip_of_missed_prerequisite_makes_07a_ready(self):
        content_map = self.build([self.graph_topic()])
        data = self.project(
            content_map,
            inbox=[skip("s1", "alpha", "sk-06")],
            grades=[grade("g1", "alpha", "06", "sk-06", "missed")],
        )
        task = data["topics"]["alpha"]["tasks"]["07a"]
        self.assertIs(task["ready"], True)
        self.assertEqual(task["needs"], [])


if __name__ == "__main__":
    unittest.main()
