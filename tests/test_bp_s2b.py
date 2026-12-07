import http.client
import json
import os
import shutil
import socket
import subprocess
import sys
import tempfile
import threading
import unittest
from datetime import datetime, timedelta

HERE = os.path.dirname(os.path.abspath(__file__))
ENGINE = os.path.dirname(HERE)
APP = os.path.join(ENGINE, "app")
CLI = os.path.join(ENGINE, "edu4self")
sys.path.insert(0, APP)

import content  # noqa: E402
import progress  # noqa: E402
import server  # noqa: E402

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


def write_jsonl(path, items):
    write_text(path, "".join(json.dumps(item) + "\n" for item in items))


def read_jsonl(path):
    if not os.path.isfile(path):
        return []
    with open(path, encoding="utf-8") as fh:
        return [json.loads(line) for line in fh if line.strip()]


def free_port():
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        return sock.getsockname()[1]


def met_grade(topic, task, skill, q, days_ago, attempt):
    ts = iso(days_ago)
    return {
        "type": "grade", "id": "g-" + attempt, "ts": ts, "answered": ts,
        "topic": topic, "task": task, "attempt": attempt, "passed": True,
        "questions": [{"q": q, "skill": skill, "points": {}, "errors": [], "outcome": "met"}],
    }


def seen_grade(topic, task, skill, q, days_ago, attempt):
    ts = iso(days_ago)
    return {
        "type": "grade", "id": "g-" + attempt, "ts": ts, "answered": ts,
        "topic": topic, "task": task, "attempt": attempt, "passed": True,
        "questions": [{"q": q, "skill": skill, "points": {}, "errors": [], "outcome": "unsure"}],
    }


def key_text(task, sections):
    lines = ["# Answer key: %s" % task, ""]
    for n, skill, heading, points in sections:
        lines.append("## %d. %s" % (n, heading))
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
        "skills": [{"id": skill["id"], "name": skill.get("name", skill["id"]),
                    "region": "A", "can": "Can do it.", "requires": []} for skill in skills],
    }


def unit_of(topic, task, prompts, calculator=False):
    return {
        "schema": 1,
        "id": task,
        "topic": topic,
        "title": task,
        "steps": [{
            "kind": "produce",
            "closed_book": True,
            "calculator": bool(calculator),
            "questions": [{"n": n, "prompt": prompt} for n, prompt in sorted(prompts.items())],
        }],
    }


FAKE_CLAUDE = r'''#!/usr/bin/env python3
import json
import os
import sys

args = sys.argv[1:]
if "--help" in args or "-h" in args:
    print("Usage: claude [options] [prompt]\n\nCommands:\n  auth   Manage authentication")
    sys.exit(0)
if args[:2] == ["auth", "status"]:
    print(json.dumps({"loggedIn": True, "authMethod": "claude.ai", "apiProvider": "firstParty"}))
    sys.exit(0)
prompt = args[args.index("-p") + 1] if "-p" in args else ""
schema = {}
if "--json-schema" in args:
    try:
        schema = json.loads(args[args.index("--json-schema") + 1])
    except ValueError:
        schema = {}
log = os.environ.get("FAKE_CLAUDE_LOG")
if log:
    with open(log, "a", encoding="utf-8") as fh:
        fh.write(json.dumps({"prompt": prompt, "args": args}) + "\n")

items = []


def walk(node):
    if isinstance(node, dict):
        props = node.get("properties")
        if isinstance(props, dict) and "recall" in props and "points" in props:
            enum = (props.get("recall") or {}).get("enum") or []
            point_ids = list(((props.get("points") or {}).get("properties") or {}).keys())
            if enum:
                items.append({"recall": enum[0], "points": {pid: True for pid in point_ids},
                              "errors": [], "unsure": False})
            return
        for value in node.values():
            walk(value)
    elif isinstance(node, list):
        for value in node:
            walk(value)


walk(schema)
print(json.dumps({
    "type": "result", "subtype": "success", "is_error": False, "session_id": "fake-s2b",
    "modelUsage": {"fake-model": {"input_tokens": 1}},
    "structured_output": {"title": "Checked", "detail": "Graded against the answer key.",
                          "questions": items, "follow_up": None},
}))
'''


class VaultCase(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.base_tmp = tempfile.mkdtemp(prefix="bp-s2b-base-")
        cls.base_env = dict(
            os.environ,
            EDU4SELF_CONFIG_HOME=os.path.join(cls.base_tmp, "cfg"),
            HOME=cls.base_tmp,
            CLAUDE_CONFIG_DIR=os.path.join(cls.base_tmp, "claude"),
            EDU4SELF_NO_UPDATE_CHECK="1",
        )
        cls.base_env.pop("EDU4SELF_VAULT", None)
        cls.base_env.pop("EDU4SELF_PORT", None)
        cls.base_vault = os.path.join(cls.base_tmp, "vault")
        result = subprocess.run(
            [sys.executable, CLI, "init", cls.base_vault, "--name", "Kim", "--port", "4747"],
            env=cls.base_env, stdin=subprocess.DEVNULL,
            stdout=subprocess.PIPE, stderr=subprocess.PIPE, encoding="utf-8", timeout=120,
        )
        if result.returncode != 0:
            raise RuntimeError("init failed: " + result.stdout + result.stderr)

    @classmethod
    def tearDownClass(cls):
        shutil.rmtree(cls.base_tmp, ignore_errors=True)

    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="bp-s2b-")
        self.vault = os.path.join(self.tmp, "vault")
        shutil.copytree(self.base_vault, self.vault)
        for name in ("grades.jsonl", "inbox.jsonl"):
            path = os.path.join(self.vault, "_system", name)
            if os.path.exists(path):
                os.remove(path)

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
                item = {"id": task["id"], "kind": "lesson", "status": task.get("status", "done"),
                        "label": task["id"].upper(), "title": task["id"]}
                if task.get("unit"):
                    item["unit"] = path + "/units/" + task["id"] + ".json"
                    write_json(os.path.join(self.vault, path, "units", task["id"] + ".json"),
                               unit_of(topic_id, task["id"], task["unit"],
                                       task.get("unit_calculator", False)))
                if task.get("calculator"):
                    item["calculator"] = True
                if task.get("fields") is not None:
                    item["submit"] = {"type": "answers", "fields": list(task["fields"])}
                queue.append(item)
            state["topics"].append({"id": topic_id, "title": spec["title"], "path": path,
                                    "color": "#13a38b", "queue": queue})
            write_json(os.path.join(self.vault, path, "graph.json"),
                       graph_of(topic_id, spec.get("skills", [])))
            for task_id, sections in (spec.get("keys") or {}).items():
                write_text(os.path.join(self.vault, "_system", "keys", path, task_id + ".md"),
                           key_text(task_id, sections))
        write_json(os.path.join(self.vault, "_system", "state.json"), state)
        write_jsonl(os.path.join(self.vault, "_system", "grades.jsonl"), list(grades))
        write_jsonl(os.path.join(self.vault, "_system", "inbox.jsonl"), list(inbox))
        self.state = state
        return content.load_content(self.vault, state)

    def project(self, content_map, entries=(), grades=()):
        return progress.project(self.state, content_map, list(entries), list(grades), NOW)

    def pick(self, content_map, projection, entries=(), blocks=(), grades=()):
        return progress.pick_recall(self.state, list(entries), list(blocks), list(grades), NOW,
                                    projection=projection, content_map=content_map, vault=self.vault)

    def due_grades(self, topic, task, skill, q, days=(24, 21), prefix="due"):
        return [met_grade(topic, task, skill, q, day, "%s-%d" % (prefix, index))
                for index, day in enumerate(days)]


class ParseAutoRecallIdTest(VaultCase):
    def test_item1_parse_auto_recall_id_accepts_valid_ids(self):
        cases = {
            "auto:lesson-01#1": ("lesson-01", 1),
            "auto:hlw-lesson-01#3": ("hlw-lesson-01", 3),
            "auto:task#12": ("task", 12),
        }
        for rid, expected in cases.items():
            got = progress.parse_auto_recall_id(rid)
            self.assertIsInstance(got, tuple)
            self.assertEqual(tuple(got), expected, rid)

    def test_item1_parse_auto_recall_id_rejects_invalid_ids(self):
        for rid in (None, "", "lesson-01#1", "auto:", "auto:task", "auto:task#",
                    "auto:task#0", "auto:task#-2", "auto:task#x", "auto:#1",
                    "auto:task#1#2"):
            self.assertEqual(tuple(progress.parse_auto_recall_id(rid)), (None, None), repr(rid))


class QuestionTextTest(VaultCase):
    def test_item2_unit_produce_prompt_is_used_and_calculator_flag_set(self):
        content_map = self.build([{
            "id": "alpha", "title": "Alpha Topic",
            "skills": [{"id": "sk", "name": "Skill"}],
            "tasks": [{"id": "t1", "unit": {1: "  Unit prompt for one  "},
                       "unit_calculator": True, "fields": ["1. Field text"]}],
            "keys": {"t1": [(1, "sk", "Heading", ["1a"])]},
        }], grades=self.due_grades("alpha", "t1", "sk", "t1#1"))
        projection = self.project(content_map, grades=self.due_grades("alpha", "t1", "sk", "t1#1"))
        picked = self.pick(content_map, projection,
                           grades=self.due_grades("alpha", "t1", "sk", "t1#1"))
        self.assertEqual([q["id"] for q in picked["questions"]], ["auto:t1#1"])
        question = picked["questions"][0]
        self.assertEqual(question["q"], "Unit prompt for one")
        self.assertIs(question["auto"], True)
        self.assertIs(question["calculator"], True)
        self.assertEqual(question["from"], "t1")
        self.assertEqual(question["topic"], "alpha")
        self.assertEqual(question["skill"], "sk")
        self.assertEqual(set(question), {"id", "q", "from", "topic", "skill", "due", "auto", "calculator"})

    def test_item2_submit_fields_strip_numbering_and_carry_task_calculator(self):
        content_map = self.build([{
            "id": "alpha", "title": "Alpha Topic",
            "skills": [{"id": "sk", "name": "Skill"}],
            "tasks": [{"id": "t1", "fields": ["1. First question", "2. Second question"],
                       "calculator": True}],
            "keys": {"t1": [(2, "sk", "Heading", ["2a"])]},
        }], grades=self.due_grades("alpha", "t1", "sk", "t1#2"))
        grades = self.due_grades("alpha", "t1", "sk", "t1#2")
        projection = self.project(content_map, grades=grades)
        picked = self.pick(content_map, projection, grades=grades)
        self.assertEqual(len(picked["questions"]), 1)
        question = picked["questions"][0]
        self.assertEqual(question["id"], "auto:t1#2")
        self.assertEqual(question["q"], "Second question")
        self.assertIs(question["calculator"], True)

    def test_item2_question_text_is_capped_at_1000_characters(self):
        long_prompt = "x" * 1200
        grades = self.due_grades("alpha", "t1", "sk", "t1#1")
        content_map = self.build([{
            "id": "alpha", "title": "Alpha Topic",
            "skills": [{"id": "sk", "name": "Skill"}],
            "tasks": [{"id": "t1", "unit": {1: long_prompt}}],
            "keys": {"t1": [(1, "sk", "Heading", ["1a"])]},
        }], grades=grades)
        projection = self.project(content_map, grades=grades)
        question = self.pick(content_map, projection, grades=grades)["questions"][0]
        self.assertEqual(len(question["q"]), 1000)
        self.assertEqual(question["q"], long_prompt[:1000])

    def test_item2_the_heading_is_never_the_question_text(self):
        grades = self.due_grades("alpha", "t1", "sk", "t1#1")
        content_map = self.build([{
            "id": "alpha", "title": "Alpha Topic",
            "skills": [{"id": "sk", "name": "Skill"}],
            "tasks": [{"id": "t1"}],
            "keys": {"t1": [(1, "sk", "A heading that must not be shown", ["1a"])]},
        }], grades=grades)
        projection = self.project(content_map, grades=grades)
        picked = self.pick(content_map, projection, grades=grades)
        self.assertEqual(picked["questions"], [])
        self.assertEqual([row["skill"] for row in picked["missing"]], ["sk"])

    def test_item2_a_manual_prompt_covers_its_section_and_wins_the_tie(self):
        grades = self.due_grades("alpha", "t1", "sk", "t1#1")
        content_map = self.build([{
            "id": "alpha", "title": "Alpha Topic",
            "skills": [{"id": "sk", "name": "Skill"}],
            "tasks": [{"id": "t1", "unit": {1: "Unit prompt"}}, {"id": "t2", "unit": {1: "Other unit prompt"}}],
            "keys": {"t1": [(1, "sk", "Heading", ["1a"])],
                     "t2": [(1, "sk", "Heading", ["1a"])]},
        }], grades=grades)
        self.state["recall"] = [{"id": "manual-1", "q": "Hand-written prompt", "from": "t1",
                                 "key": "t1#1", "added": iso(30)}]
        write_json(os.path.join(self.vault, "_system", "state.json"), self.state)
        projection = self.project(content_map, grades=grades)
        tied = [{"id": "e0", "ts": iso(21), "kind": "recall", "recall": ["auto:t2#1"]}]
        picked = self.pick(content_map, projection, entries=tied, grades=grades)
        ids = [q["id"] for q in picked["questions"]]
        self.assertIn("manual-1", ids)
        manual = next(q for q in picked["questions"] if q["id"] == "manual-1")
        self.assertEqual(manual["q"], "Hand-written prompt")
        self.assertNotIn("auto", manual)
        self.assertNotIn("auto:t1#1", ids)


class LeastRecentlySeenTest(VaultCase):
    def fixture(self):
        grades = self.due_grades("alpha", "t1", "sk", "t1#1")
        content_map = self.build([{
            "id": "alpha", "title": "Alpha Topic",
            "skills": [{"id": "sk", "name": "Skill"}],
            "tasks": [{"id": "t1", "unit": {1: "Prompt one"}}, {"id": "t2", "unit": {1: "Prompt two"}}],
            "keys": {"t1": [(1, "sk", "Heading", ["1a"])],
                     "t2": [(1, "sk", "Heading", ["1a"])]},
        }], grades=grades)
        return content_map, grades

    def asked(self, rid, days_ago, entry_id):
        return {"id": entry_id, "ts": iso(days_ago), "kind": "recall", "recall": [rid]}

    def test_item3_the_question_answered_most_recently_is_avoided(self):
        content_map, grades = self.fixture()
        entries = [self.asked("auto:t2#1", 10, "e0")]
        projection = self.project(content_map, grades=grades)
        picked = self.pick(content_map, projection, entries=entries, grades=grades)
        self.assertEqual([q["id"] for q in picked["questions"]], ["auto:t1#1"])

    def test_item3_a_recent_recall_entry_marks_its_candidate_seen(self):
        content_map, grades = self.fixture()
        entries = [self.asked("auto:t2#1", 10, "e0"), self.asked("auto:t1#1", 1, "r1")]
        projection = self.project(content_map, grades=grades)
        picked = self.pick(content_map, projection, entries=entries, grades=grades)
        self.assertEqual([q["id"] for q in picked["questions"]], ["auto:t2#1"])

    def test_item3_an_exact_tie_prefers_the_hand_written_prompt(self):
        grades = self.due_grades("alpha", "t1", "sk", "t1#1")
        content_map = self.build([{
            "id": "alpha", "title": "Alpha Topic",
            "skills": [{"id": "sk", "name": "Skill"}],
            "tasks": [{"id": "t1", "unit": {1: "Unit prompt know"}}, {"id": "t2", "unit": {1: "Unit prompt two"}}],
            "keys": {"t1": [(1, "sk", "Heading", ["1a"])],
                     "t2": [(1, "sk", "Heading", ["1a"])]},
        }], grades=grades)
        self.state["recall"] = [{"id": "manual-1", "q": "Hand-written prompt", "from": "t1",
                                 "key": "t1#1", "added": iso(40)}]
        write_json(os.path.join(self.vault, "_system", "state.json"), self.state)
        projection = self.project(content_map, grades=grades)
        tied = [{"id": "e0", "ts": iso(21), "kind": "recall", "recall": ["auto:t2#1"]}]
        picked = self.pick(content_map, projection, entries=tied, grades=grades)
        self.assertEqual([q["id"] for q in picked["questions"]], ["manual-1"])


class DailyCapAndOrderTest(VaultCase):
    def test_item4_manual_and_auto_questions_share_the_cap_of_three(self):
        grades = self.due_grades("alpha", "t1", "sk", "t1#1")
        content_map = self.build([{
            "id": "alpha", "title": "Alpha Topic",
            "skills": [{"id": "sk", "name": "Skill"}],
            "tasks": [{"id": "t1", "unit": {1: "Prompt one"}},
                      {"id": "t2"}, {"id": "t3"}],
            "keys": {"t1": [(1, "sk", "Heading", ["1a"])]},
        }], grades=grades)
        self.state["recall"] = [
            {"id": "m1", "q": "Manual one", "from": "t2", "added": iso(40)},
            {"id": "m2", "q": "Manual two", "from": "t3", "added": iso(40)},
        ]
        projection = self.project(content_map, grades=grades)
        entries = [{"id": "r1", "ts": iso(0, hour=9), "kind": "recall", "recall": ["m1"]},
                   {"id": "r2", "ts": iso(0, hour=9), "kind": "recall", "recall": ["m2"]}]
        two_asked = self.pick(content_map, projection, entries=entries, grades=grades)
        self.assertEqual([q["id"] for q in two_asked["questions"]], ["auto:t1#1"])
        entries.append({"id": "r3", "ts": iso(0, hour=9), "kind": "recall", "recall": ["m3"]})
        three_asked = self.pick(content_map, projection, entries=entries, grades=grades)
        self.assertEqual(three_asked["questions"], [])

    def test_item4_withdrawn_questions_do_not_count_today(self):
        grades = self.due_grades("alpha", "t1", "sk", "t1#1")
        content_map = self.build([{
            "id": "alpha", "title": "Alpha Topic",
            "skills": [{"id": "sk", "name": "Skill"}],
            "tasks": [{"id": "t1", "unit": {1: "Prompt one"}}, {"id": "t2"}],
            "keys": {"t1": [(1, "sk", "Heading", ["1a"])]},
        }], grades=grades)
        self.state["recall"] = [{"id": "m1", "q": "Manual one", "from": "t2", "added": iso(40)}]
        projection = self.project(content_map, grades=grades)
        entries = [{"id": "r1", "ts": iso(0, hour=9), "kind": "recall", "recall": ["m1"]},
                   {"id": "w1", "ts": iso(0, hour=9), "kind": "withdraw", "ref": "r1"}]
        picked = self.pick(content_map, projection, entries=entries, grades=grades)
        self.assertEqual([q["id"] for q in picked["questions"]][:1], ["auto:t1#1"])
        self.assertIn("m1", [q["id"] for q in picked["questions"]])

    def test_item4_a_skill_asked_today_is_excluded_from_the_pick(self):
        grades = self.due_grades("alpha", "t1", "sk-a", "t1#1")
        grades += self.due_grades("alpha", "t2", "sk-b", "t2#1", days=(22, 19), prefix="b")
        content_map = self.build([{
            "id": "alpha", "title": "Alpha Topic",
            "skills": [{"id": "sk-a", "name": "Skill A"}, {"id": "sk-b", "name": "Skill B"}],
            "tasks": [{"id": "t1", "unit": {1: "Prompt A"}}, {"id": "t2", "unit": {1: "Prompt B"}}],
            "keys": {"t1": [(1, "sk-a", "Heading", ["1a"])],
                     "t2": [(1, "sk-b", "Heading", ["1a"])]},
        }], grades=grades)
        self.state["recall"] = [{"id": "m1", "q": "Manual about A", "from": "t1",
                                 "key": "t1#1", "added": iso(40)}]
        projection = self.project(content_map, grades=grades)
        entries = [{"id": "r1", "ts": iso(0, hour=9), "kind": "recall", "recall": ["m1"]}]
        picked = self.pick(content_map, projection, entries=entries, grades=grades)
        self.assertEqual([q["id"] for q in picked["questions"]], ["auto:t2#1"])

    def test_item4_without_a_projection_the_manual_list_keeps_the_cap(self):
        content_map = self.build([{
            "id": "alpha", "title": "Alpha Topic",
            "skills": [], "tasks": [{"id": "t1"}, {"id": "t2"}, {"id": "t3"}, {"id": "t4"}],
            "keys": {},
        }])
        self.state["recall"] = [{"id": "q%d" % i, "q": "Question %d" % i,
                                 "from": "t%d" % i, "added": iso(40)} for i in (1, 2, 3, 4)]
        write_json(os.path.join(self.vault, "_system", "state.json"), self.state)
        entries = [{"id": "r1", "ts": iso(0, hour=9), "kind": "recall", "recall": ["q1"]}]
        picked = progress.pick_recall(self.state, entries, [], [], NOW)
        self.assertEqual(len(picked["questions"]), 2)
        self.assertNotIn("q1", [q["id"] for q in picked["questions"]])
        self.assertEqual(picked["missing"], [])

    def test_item4_a_normal_day_orders_due_skills_first_then_manual(self):
        grades = self.due_grades("alpha", "t1", "sk-a", "t1#1", days=(24, 21), prefix="a")
        grades += self.due_grades("alpha", "t2", "sk-b", "t2#1", days=(20, 17), prefix="b")
        content_map = self.build([{
            "id": "alpha", "title": "Alpha Topic",
            "skills": [{"id": "sk-a", "name": "Skill A"}, {"id": "sk-b", "name": "Skill B"}],
            "tasks": [{"id": "t1", "unit": {1: "Prompt A"}}, {"id": "t2", "unit": {1: "Prompt B"}},
                      {"id": "t3"}],
            "keys": {"t1": [(1, "sk-a", "Heading", ["1a"])],
                     "t2": [(1, "sk-b", "Heading", ["1a"])]},
        }], grades=grades)
        self.state["recall"] = [{"id": "m-old", "q": "Old manual", "from": "t3", "added": iso(90)}]
        projection = self.project(content_map, grades=grades)
        self.assertEqual([row["skill"] for row in projection["recall_due"]], ["sk-a", "sk-b"])
        picked = self.pick(content_map, projection, grades=grades)
        self.assertEqual([q["id"] for q in picked["questions"]],
                         ["auto:t1#1", "auto:t2#1", "m-old"])

    def test_item4_a_comeback_day_orders_by_the_most_recent_pass(self):
        grades = self.due_grades("alpha", "t1", "sk", "t1#1")
        grades += [seen_grade("alpha", "t1", "sk", "t1#1", 1, "pass-recent"),
                   seen_grade("alpha", "t2", "sk", "t2#1", 10, "pass-old")]
        content_map = self.build([{
            "id": "alpha", "title": "Alpha Topic",
            "skills": [{"id": "sk", "name": "Skill"}],
            "tasks": [{"id": "t1", "unit": {1: "Prompt one"}}, {"id": "t2"}],
            "keys": {"t1": [(1, "sk", "Heading", ["1a"])]},
        }], grades=grades)
        self.state["recall"] = [{"id": "m-old", "q": "Old manual", "from": "t2", "added": iso(90)}]
        write_json(os.path.join(self.vault, "_system", "state.json"), self.state)
        projection = self.project(content_map, grades=grades)
        blocks = [{"ts": iso(4), "minutes": 25}]
        picked = self.pick(content_map, projection, blocks=blocks, grades=grades)
        self.assertIs(picked["comeback"], True)
        self.assertEqual([q["id"] for q in picked["questions"]], ["auto:t1#1", "m-old"])


class MissingTest(VaultCase):
    def test_item5_missing_names_every_due_skill_without_a_question(self):
        grades = self.due_grades("alpha", "t1", "sk-real", "t1#1")
        content_map = self.build([{
            "id": "alpha", "title": "Alpha Topic",
            "skills": [{"id": "sk-real", "name": "Real Skill"},
                       {"id": "ghost", "name": "Ghost Skill"}],
            "tasks": [{"id": "t1", "unit": {1: "Prompt one"}}],
            "keys": {"t1": [(1, "sk-real", "Heading", ["1a"])]},
        }], grades=grades)
        projection = {
            "recall_due": [
                {"topic": "alpha", "skill": "ghost", "due": "2026-11-20"},
                {"topic": "alpha", "skill": "mystery", "due": "2026-11-19"},
                {"topic": "alpha", "skill": "sk-real", "due": "2026-11-18"},
            ],
            "topics": {"alpha": {"skills": {}}},
        }
        picked = self.pick(content_map, projection, grades=grades)
        self.assertEqual([q["id"] for q in picked["questions"]], ["auto:t1#1"])
        self.assertEqual(picked["missing"], [
            {"topic": "alpha", "skill": "ghost", "name": "Ghost Skill", "due": "2026-11-20"},
            {"topic": "alpha", "skill": "mystery", "name": "mystery", "due": "2026-11-19"},
        ])

    def test_item5_a_skill_asked_today_is_not_missing(self):
        content_map = self.build([{
            "id": "alpha", "title": "Alpha Topic",
            "skills": [{"id": "ghost", "name": "Ghost Skill"}],
            "tasks": [{"id": "g1", "status": "todo"}],
            "keys": {"g1": [(1, "ghost", "Heading", ["1a"])]},
        }])
        projection = {"recall_due": [{"topic": "alpha", "skill": "ghost", "due": "2026-11-20"}],
                      "topics": {"alpha": {"skills": {}}}}
        entries = [{"id": "r1", "ts": iso(0, hour=9), "kind": "recall", "recall": ["auto:g1#1"]}]
        picked = self.pick(content_map, projection, entries=entries)
        self.assertEqual(picked["missing"], [])
        self.assertEqual(picked["questions"], [])

    def test_item5_missing_is_always_present_even_when_empty(self):
        content_map = self.build([{
            "id": "alpha", "title": "Alpha Topic", "skills": [],
            "tasks": [{"id": "t1"}], "keys": {},
        }])
        picked = self.pick(content_map, {"recall_due": [], "topics": {}})
        self.assertEqual(picked["missing"], [])


class ApiAndGradingTest(VaultCase):
    def setUp(self):
        super().setUp()
        self.fake = os.path.join(self.tmp, "fake-claude.py")
        write_text(self.fake, FAKE_CLAUDE)
        os.chmod(self.fake, 0o755)
        self.log = os.path.join(self.tmp, "fake-claude.log")
        saved = {}
        overrides = {
            "EDU4SELF_CLAUDE": self.fake,
            "EDU4SELF_CODEX": os.path.join(self.tmp, "missing-codex"),
            "EDU4SELF_GEMINI": os.path.join(self.tmp, "missing-gemini"),
            "EDU4SELF_LLM_CONFIG": os.path.join(self.tmp, "missing-llm.json"),
            "FAKE_CLAUDE_LOG": self.log,
        }
        for name, value in overrides.items():
            saved[name] = os.environ.get(name)
            os.environ[name] = value

        def restore():
            for name, value in saved.items():
                if value is None:
                    os.environ.pop(name, None)
                else:
                    os.environ[name] = value

        self.addCleanup(restore)
        try:
            self.port = free_port()
            self.httpd = server.make_server(self.vault, self.port)
        except PermissionError:
            self.skipTest("local port binding is blocked in this sandbox")
        self.thread = threading.Thread(target=self.httpd.serve_forever, daemon=True)
        self.thread.start()
        self.addCleanup(self.thread.join, 5)
        self.addCleanup(self.httpd.server_close)
        self.addCleanup(self.httpd.shutdown)

    def request(self, method, path, body=None):
        conn = http.client.HTTPConnection("127.0.0.1", self.port, timeout=60)
        headers = {"Host": "127.0.0.1:%d" % self.port}
        raw = None
        if body is not None:
            raw = json.dumps(body).encode()
            headers["Content-Type"] = "application/json"
        conn.request(method, path, body=raw, headers=headers)
        response = conn.getresponse()
        data = response.read()
        status = response.status
        conn.close()
        try:
            return status, json.loads(data)
        except ValueError:
            return status, data

    def submission(self, recall_ids, topic="alpha"):
        return {"topic": topic, "task": "recall", "kind": "recall",
                "fields": {"1": "An answer from memory."}, "recall": list(recall_ids)}

    def test_item6_the_api_accepts_auto_recall_ids_without_state_entries(self):
        content_map = self.build([{
            "id": "alpha", "title": "Alpha Topic",
            "skills": [{"id": "sk", "name": "Skill"}],
            "tasks": [{"id": "t1"}],
            "keys": {"t1": [(1, "sk", "Heading", ["1a"])]},
        }])
        self.assertEqual(content_map["alpha"].keys["t1"][0].skill, "sk")
        status, payload = self.request("POST", "/api/inbox", self.submission(["auto:t1#1"]))
        self.assertEqual(status, 201, payload)
        entry = read_jsonl(os.path.join(self.vault, "_system", "inbox.jsonl"))[-1]
        self.assertEqual(entry["recall"], ["auto:t1#1"])

    def test_item6_the_api_rejects_auto_recall_ids_without_a_usable_section(self):
        self.build([{
            "id": "alpha", "title": "Alpha Topic",
            "skills": [{"id": "sk", "name": "Skill"}],
            "tasks": [{"id": "t1"}, {"id": "t2"}, {"id": "t3"}],
            "keys": {
                "t1": [(1, "sk", "Heading", ["1a"])],
                "t2": [(1, None, "Heading", ["1a"])],
                "t3": [(1, "sk", "Heading", [])],
                "orphan": [(1, "sk", "Heading", ["1a"])],
            },
        }])
        bad = ["auto:orphan#1", "auto:t1#9", "auto:t2#1", "auto:t3#1",
               "auto:t1#0", "auto:t1#x", "auto:#1", "not-an-auto-id"]
        for rid in bad:
            status, payload = self.request("POST", "/api/inbox", self.submission([rid]))
            self.assertEqual(status, 400, (rid, payload))
            self.assertTrue(payload.get("error"), (rid, payload))

    def test_item6_grading_records_q_recall_skill_and_updates_the_due_date(self):
        grades = self.due_grades("alpha", "t1", "sk", "t1#1")
        content_map = self.build([{
            "id": "alpha", "title": "Alpha Topic",
            "skills": [{"id": "sk", "name": "Skill"}],
            "tasks": [{"id": "t1"}],
            "keys": {"t1": [(1, "sk", "Heading", ["1a"]),
                            (2, "sk", "Heading", ["2a"])]},
        }], grades=grades)
        before = self.project(content_map, grades=grades)["topics"]["alpha"]["skills"]["sk"]
        self.assertIsNotNone(before["due"])
        self.assertLessEqual(before["due"], NOW.date().isoformat())

        status, receipt = self.request("POST", "/api/inbox",
                                       self.submission(["auto:t1#1", "auto:t1#2"]))
        self.assertEqual(status, 201, receipt)
        status, payload = self.request("POST", "/api/grade", {"attempt": receipt["id"]})
        self.assertEqual(status, 200, payload)
        self.assertIs(payload.get("ok"), True)
        self.assertIs(payload["grade"]["passed"], True)
        stored = payload["grade"]["questions"]
        self.assertEqual([item["q"] for item in stored], ["t1#1", "t1#2"])
        self.assertEqual([item["recall"] for item in stored], ["auto:t1#1", "auto:t1#2"])
        self.assertEqual([item["skill"] for item in stored], ["sk", "sk"])

        graded_on = payload["grade"]["ts"][:10]
        after = payload["progress"]["topics"]["alpha"]["skills"]["sk"]
        self.assertGreaterEqual(after["level"], 2)
        self.assertIsNotNone(after["due"])
        self.assertGreater(after["due"], graded_on)
        self.assertEqual(after["last_tried"], graded_on)

        with open(self.log, encoding="utf-8") as fh:
            prompts = [json.loads(line)["prompt"] for line in fh if line.strip()]
        graded = [prompt for prompt in prompts if "auto:t1#1" in prompt]
        self.assertTrue(graded)
        prompt = graded[-1]
        mapping = [line for line in prompt.splitlines() if "auto:t1#1" in line]
        self.assertTrue(any("t1.md section 1" in line for line in mapping), mapping)
        mapping2 = [line for line in prompt.splitlines() if "auto:t1#2" in line]
        self.assertTrue(any("t1.md section 2" in line for line in mapping2), mapping2)
        self.assertEqual(prompt.count("Point 1a."), 1)
        self.assertEqual(prompt.count("Point 2a."), 1)


class ProtocolTest(unittest.TestCase):
    def test_item8_both_protocol_copies_document_auto_recall_ids_identically(self):
        with open(os.path.join(ENGINE, "docs", "PROTOCOL.md"), "rb") as fh:
            main = fh.read()
        with open(os.path.join(ENGINE, "plugin", "skills", "check-inbox", "PROTOCOL.md"), "rb") as fh:
            plugin = fh.read()
        self.assertEqual(main, plugin, "the two PROTOCOL.md copies must be byte-identical")
        text = main.decode("utf-8")
        self.assertIn("auto:<task-id>#<n>", text)
        self.assertIn("state.json", text)
        first = text.find("## 1.")
        second = text.find("## 2.")
        third = text.find("## 3.")
        fourth = text.find("## 4.")
        self.assertGreater(first, -1)
        self.assertGreater(second, first)
        self.assertGreater(third, second)
        self.assertGreater(fourth, third)
        self.assertIn("auto:<task-id>#<n>", text[first:second])
        self.assertIn("auto:<task-id>#<n>", text[third:fourth])


if __name__ == "__main__":
    unittest.main()
