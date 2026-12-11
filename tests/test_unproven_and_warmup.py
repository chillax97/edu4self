"""Skills not proven yet, and how a missed skill comes back in the next warm-up."""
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


def iso(days_ago, hour=12):
    value = NOW - timedelta(days=days_ago)
    return value.replace(hour=hour, minute=0, second=0, microsecond=0).isoformat()


def write_text(path, text):
    parent = os.path.dirname(path)
    if parent:
        os.makedirs(parent, exist_ok=True)
    with open(path, "w", encoding="utf-8") as fh:
        fh.write(text)


def write_json(path, data):
    write_text(path, json.dumps(data, indent=1))


def key_text(task, sections):
    lines = ["# Answer key: %s" % task, ""]
    for n, skill, points in sections:
        lines.append("## %d. Heading" % n)
        lines.append("")
        lines.append("Skill: %s" % ("none" if skill is None else skill))
        lines.append("")
        if points:
            lines.append("Required:")
            lines.extend("- %s. Point %s." % (point, point) for point in points)
            lines.append("")
    return "\n".join(lines) + "\n"


def graph_of(topic, skills):
    return {
        "schema": 1,
        "topic": topic,
        "version": 1,
        "regions": [{"code": "A", "name": "Core"}],
        "skills": [
            {"id": skill["id"], "name": skill.get("name", skill["id"]), "region": "A",
             "can": "Can do it.", "requires": list(skill.get("requires", []))}
            for skill in skills
        ],
    }


def unit_of(topic, task, prompts):
    return {
        "schema": 1,
        "id": task,
        "topic": topic,
        "title": task,
        "steps": [{
            "kind": "produce",
            "closed_book": True,
            "questions": [{"n": n, "prompt": prompt} for n, prompt in sorted(prompts.items())],
        }],
    }


def grade(topic, task, skill, outcome, days_ago, attempt, kind="answers", passed=None):
    ts = iso(days_ago)
    if passed is None:
        passed = outcome == "met"
    entry = {
        "type": "grade", "id": "g-" + attempt, "ts": ts, "answered": ts,
        "topic": topic, "task": task, "attempt": attempt, "kind": kind, "passed": passed,
        "questions": [{"q": 1, "skill": skill, "points": {}, "errors": [], "outcome": outcome}],
    }
    return entry


class VaultCase(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="edu4self-unproven-")
        self.vault = os.path.join(self.tmp, "vault")
        os.makedirs(self.vault)

    def tearDown(self):
        shutil.rmtree(self.tmp, ignore_errors=True)

    def build(self, topics, grades=(), inbox=()):
        state = {"schema": 2, "updated": iso(0), "learner": "Kim",
                 "topics": [], "recall": [], "linked_topics": []}
        for spec in topics:
            topic_id = spec["id"]
            path = spec.get("path", topic_id)
            queue = []
            for task in spec.get("tasks", []):
                item = {"id": task["id"], "kind": task.get("kind", "lesson"),
                        "status": task.get("status", "done"),
                        "label": task["id"].upper(), "title": task["id"]}
                if task.get("unit"):
                    item["unit"] = path + "/units/" + task["id"] + ".json"
                    write_json(os.path.join(self.vault, path, "units", task["id"] + ".json"),
                               unit_of(topic_id, task["id"], task["unit"]))
                queue.append(item)
            state["topics"].append({"id": topic_id, "title": spec.get("title", topic_id),
                                    "path": path, "color": "#13a38b", "queue": queue})
            write_json(os.path.join(self.vault, path, "graph.json"),
                       graph_of(topic_id, spec.get("skills", [])))
            for task_id, sections in (spec.get("keys") or {}).items():
                write_text(os.path.join(self.vault, "_system", "keys", path, task_id + ".md"),
                           key_text(task_id, sections))
        write_json(os.path.join(self.vault, "_system", "state.json"), state)
        self.state = state
        return content.load_content(self.vault, state)

    def project(self, content_map, grades=(), inbox=()):
        return progress.project(self.state, content_map, list(inbox), list(grades), NOW)

    def pick(self, content_map, projection, entries=(), grades=()):
        return progress.pick_recall(self.state, list(entries), [], list(grades), NOW,
                                    projection=projection, content_map=content_map,
                                    vault=self.vault)


class UnprovenTest(VaultCase):
    def two_skill_topic(self, grades, inbox=()):
        content_map = self.build([{
            "id": "alpha", "title": "Alpha",
            "skills": [{"id": "skill-a", "name": "Skill A"},
                       {"id": "skill-b", "name": "Skill B"}],
            "tasks": [{"id": "t1"}, {"id": "t2", "kind": "probe"}, {"id": "t3"}],
            "keys": {"t1": [(1, "skill-a", ["1a"])],
                     "t2": [(1, "skill-b", ["1a"])],
                     "t3": [(1, "skill-b", ["1a"])]},
        }], grades=grades, inbox=inbox)
        return content_map, self.project(content_map, grades=grades, inbox=inbox)

    def test_item1_a_lesson_miss_is_listed_and_an_untried_skill_is_not(self):
        grades = [grade("alpha", "t1", "skill-a", "missed", 2, "a1")]
        content_map, projection = self.two_skill_topic(grades)
        topic = projection["topics"]["alpha"]
        self.assertEqual(topic["unproven"], ["skill-a"])
        self.assertEqual(topic["skills"]["skill-b"]["level"], 0)
        self.assertIn("skill-b", topic["skills"])

    def test_item1_an_empty_list_is_present_with_no_misses(self):
        content_map = self.build([{
            "id": "alpha", "title": "Alpha",
            "skills": [{"id": "skill-a", "name": "Skill A"}],
            "tasks": [{"id": "t1"}], "keys": {"t1": [(1, "skill-a", ["1a"])]},
        }])
        projection = self.project(content_map)
        self.assertEqual(projection["topics"]["alpha"]["unproven"], [])

    def test_item1_meeting_the_skill_later_to_level_two_clears_it(self):
        grades = [grade("alpha", "t1", "skill-a", "missed", 5, "a1"),
                  grade("alpha", "t1", "skill-a", "met", 4, "a2", passed=True)]
        content_map, projection = self.two_skill_topic(grades)
        self.assertEqual(projection["topics"]["alpha"]["skills"]["skill-a"]["level"], 2)
        self.assertEqual(projection["topics"]["alpha"]["unproven"], [])

    def test_item1_a_skipped_skill_is_not_listed(self):
        grades = [grade("alpha", "t1", "skill-a", "missed", 2, "a1")]
        inbox = [{"kind": "skip", "topic": "alpha", "skill": "skill-a"}]
        content_map, projection = self.two_skill_topic(grades, inbox)
        self.assertEqual(projection["topics"]["alpha"]["skills"]["skill-a"]["level"], 1)
        self.assertEqual(projection["topics"]["alpha"]["unproven"], [])

    def test_item1_a_probe_miss_does_not_count(self):
        grades = [grade("alpha", "t2", "skill-b", "missed", 2, "p1", kind="answers")]
        content_map, projection = self.two_skill_topic(grades)
        self.assertEqual(projection["topics"]["alpha"]["unproven"], [])

    def test_item1_a_miss_from_a_task_outside_the_queue_does_not_count(self):
        grades = [grade("alpha", "ghost", "skill-a", "missed", 2, "g1")]
        content_map, projection = self.two_skill_topic(grades)
        self.assertEqual(projection["topics"]["alpha"]["unproven"], [])

    def test_item1_a_recall_miss_that_drops_a_proven_skill_is_listed(self):
        grades = [grade("alpha", "t1", "skill-a", "met", 24, "a1", passed=True),
                  grade("alpha", "t1", "skill-a", "met", 21, "a2", passed=True)]
        content_map, projection = self.two_skill_topic(grades)
        self.assertEqual(projection["topics"]["alpha"]["skills"]["skill-a"]["level"], 2)
        self.assertEqual(projection["topics"]["alpha"]["unproven"], [])

        grades.append(grade("alpha", "recall", "skill-a", "missed", 2, "r1", kind="recall"))
        grades.append(grade("alpha", "recall", "skill-a", "missed", 1, "r2", kind="recall"))
        content_map, projection = self.two_skill_topic(grades)
        skill = projection["topics"]["alpha"]["skills"]["skill-a"]
        self.assertLess(skill["level"], 2)
        self.assertEqual(projection["topics"]["alpha"]["unproven"], ["skill-a"])

    def test_item1_the_list_follows_graph_order(self):
        grades = [grade("alpha", "t3", "skill-b", "missed", 2, "b1"),
                  grade("alpha", "t1", "skill-a", "missed", 2, "a1")]
        content_map, projection = self.two_skill_topic(grades)
        self.assertEqual(projection["topics"]["alpha"]["unproven"], ["skill-a", "skill-b"])


class ReadinessTest(VaultCase):
    def build_06_07a(self, inbox=()):
        content_map = self.build([{
            "id": "alpha", "title": "Alpha",
            "skills": [{"id": "retrieval", "name": "Retrieval strength"},
                       {"id": "spacing", "name": "Spacing", "requires": ["retrieval"]}],
            "tasks": [{"id": "lesson-06"}, {"id": "lesson-07a"}, {"id": "lesson-08"}],
            "keys": {"lesson-06": [(1, "retrieval", ["1a"])],
                     "lesson-07a": [(1, "spacing", ["1a"])],
                     "lesson-08": [(1, "retrieval", ["1a"])]},
        }], inbox=inbox)
        return content_map

    def test_item2_07a_needs_the_06_skill(self):
        grades = [grade("alpha", "lesson-06", "retrieval", "missed", 1, "a1")]
        content_map = self.build_06_07a()
        projection = self.project(content_map, grades=grades)
        tasks = projection["topics"]["alpha"]["tasks"]
        self.assertEqual(tasks["lesson-07a"]["needs"], ["retrieval"])
        self.assertIs(tasks["lesson-07a"]["ready"], False)
        self.assertEqual(tasks["lesson-08"]["needs"], [])
        self.assertIs(tasks["lesson-08"]["ready"], True)

    def test_item2_a_skip_makes_07a_ready(self):
        grades = [grade("alpha", "lesson-06", "retrieval", "missed", 1, "a1")]
        inbox = [{"kind": "skip", "topic": "alpha", "skill": "retrieval"}]
        content_map = self.build_06_07a(inbox)
        projection = self.project(content_map, grades=grades, inbox=inbox)
        tasks = projection["topics"]["alpha"]["tasks"]
        self.assertEqual(tasks["lesson-07a"]["needs"], [])
        self.assertIs(tasks["lesson-07a"]["ready"], True)


class WarmupTest(VaultCase):
    def test_item3_an_unproven_skill_is_asked_from_the_lesson_key(self):
        grades = [grade("alpha", "t1", "sk", "missed", 2, "a1")]
        content_map = self.build([{
            "id": "alpha", "title": "Alpha",
            "skills": [{"id": "sk", "name": "Skill"}],
            "tasks": [{"id": "t1", "unit": {1: "Prompt from the lesson"}}],
            "keys": {"t1": [(1, "sk", ["1a"])]},
        }], grades=grades)
        projection = self.project(content_map, grades=grades)
        self.assertEqual(projection["topics"]["alpha"]["unproven"], ["sk"])
        self.assertEqual(projection["recall_due"], [])
        picked = self.pick(content_map, projection, grades=grades)
        self.assertEqual([q["id"] for q in picked["questions"]], ["auto:t1#1"])
        self.assertEqual(picked["questions"][0]["skill"], "sk")
        self.assertEqual(picked["missing"], [])

    def test_item3_a_due_skill_still_comes_first(self):
        grades = [grade("alpha", "t1", "due-sk", "met", 24, "d1", passed=True),
                  grade("alpha", "t1", "due-sk", "met", 21, "d2", passed=True),
                  grade("alpha", "t2", "unproven-sk", "missed", 2, "u1")]
        content_map = self.build([{
            "id": "alpha", "title": "Alpha",
            "skills": [{"id": "due-sk", "name": "Due skill"},
                       {"id": "unproven-sk", "name": "Unproven skill"}],
            "tasks": [{"id": "t1", "unit": {1: "Due prompt"}},
                      {"id": "t2", "unit": {1: "Unproven prompt"}}],
            "keys": {"t1": [(1, "due-sk", ["1a"])],
                     "t2": [(1, "unproven-sk", ["1a"])]},
        }], grades=grades)
        projection = self.project(content_map, grades=grades)
        self.assertEqual([row["skill"] for row in projection["recall_due"]], ["due-sk"])
        self.assertEqual(projection["topics"]["alpha"]["unproven"], ["unproven-sk"])
        picked = self.pick(content_map, projection, grades=grades)
        self.assertEqual([q["id"] for q in picked["questions"]], ["auto:t1#1", "auto:t2#1"])

    def test_item3_an_unproven_skill_asked_today_is_not_asked_again(self):
        grades = [grade("alpha", "t1", "sk", "missed", 2, "a1")]
        content_map = self.build([{
            "id": "alpha", "title": "Alpha",
            "skills": [{"id": "sk", "name": "Skill"}],
            "tasks": [{"id": "t1", "unit": {1: "Prompt"}}],
            "keys": {"t1": [(1, "sk", ["1a"])]},
        }], grades=grades)
        projection = self.project(content_map, grades=grades)
        entries = [{"id": "r1", "ts": iso(0, hour=9), "kind": "recall", "recall": ["auto:t1#1"]}]
        picked = self.pick(content_map, projection, entries=entries, grades=grades)
        self.assertEqual(picked["questions"], [])
        self.assertEqual(picked["missing"], [])

    def test_item3_an_unproven_skill_without_a_question_is_missing(self):
        grades = [grade("alpha", "t1", "sk", "missed", 2, "a1")]
        content_map = self.build([{
            "id": "alpha", "title": "Alpha",
            "skills": [{"id": "sk", "name": "Skill"}],
            "tasks": [{"id": "t1"}],
            "keys": {"t1": [(1, "sk", ["1a"])]},
        }], grades=grades)
        projection = self.project(content_map, grades=grades)
        picked = self.pick(content_map, projection, grades=grades)
        self.assertEqual(picked["questions"], [])
        self.assertEqual(len(picked["missing"]), 1)
        gap = picked["missing"][0]
        self.assertEqual((gap["topic"], gap["skill"], gap["name"]), ("alpha", "sk", "Skill"))
        self.assertEqual(gap["due"], NOW.date().isoformat())


if __name__ == "__main__":
    unittest.main()
