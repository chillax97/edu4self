import json
import os
import shutil
import sys
import tempfile
import unittest
from datetime import datetime

HERE = os.path.dirname(os.path.abspath(__file__))
ENGINE = os.path.dirname(HERE)
APP = os.path.join(ENGINE, "app")
sys.path.insert(0, APP)

import content  # noqa: E402
import progress  # noqa: E402
import state_view  # noqa: E402
from vault import Vault  # noqa: E402

NOW = datetime(2026, 12, 5, 12, 0).astimezone()
HOLD_MESSAGE = "This lesson didn't pass its checks. Ask your tutor to fix it."


def write_text(path, text):
    parent = os.path.dirname(path)
    if parent:
        os.makedirs(parent, exist_ok=True)
    with open(path, "w", encoding="utf-8") as fh:
        fh.write(text)


def write_json(path, data):
    write_text(path, json.dumps(data, indent=1))


def write_jsonl(path, rows):
    write_text(path, "".join(json.dumps(row) + "\n" for row in rows))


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
        lines += ["## %d. Question %d" % (index, index), "", "Skill: %s" % skill, "",
                  "Required:", "- %da. Core point." % index, ""]
    return "\n".join(lines) + "\n"


def lesson(task_id, status, skill=None, href=True):
    task = {"id": task_id, "kind": "lesson", "status": status, "label": task_id,
            "title": task_id}
    if href:
        task["href"] = "/vault/alpha/lessons/%s.html" % task_id
    if skill is not None:
        task["skill"] = skill
    return task


def with_key(vault, task_id, skill):
    write_text(os.path.join(vault, "_system", "keys", "alpha", task_id + ".md"),
               key_text(task_id, [skill]))
    write_text(os.path.join(vault, "alpha", "lessons", task_id + ".html"), "<p>lesson</p>")


def grade(task, skill, outcome="met", days_ago=0):
    from datetime import timedelta
    ts = (NOW - timedelta(days=days_ago)).replace(hour=12, minute=0, second=0,
                                                  microsecond=0).isoformat()
    return {"type": "grade", "id": "g-" + task, "ts": ts, "answered": ts, "topic": "alpha",
            "task": task, "attempt": "a-" + task, "passed": outcome == "met",
            "questions": [{"q": "%s#1" % task, "skill": skill, "outcome": outcome}]}


class HeldAndUnlockCase(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="edu4self-held-unlock-")
        self.root = os.path.join(self.tmp, "vault")
        os.makedirs(os.path.join(self.root, "_system"), exist_ok=True)
        self.vault = Vault(self.root)
        self.state = self.build()
        write_json(self.vault.state, self.state)

    def tearDown(self):
        shutil.rmtree(self.tmp, ignore_errors=True)

    def build(self, lesson_02_status="locked", held=None):
        skills = [
            {"id": "sk-base", "name": "Base skill"},
            {"id": "sk-next", "name": "Next skill", "requires": ["sk-base"]},
        ]
        write_json(os.path.join(self.root, "alpha", "graph.json"), graph_of("alpha", skills))
        queue = [
            lesson("lesson-01", "todo", "sk-base"),
            lesson("lesson-02", lesson_02_status, "sk-next"),
            {"id": "check-01", "kind": "checkpoint", "status": "locked", "title": "Check",
             "href": "/vault/alpha/lessons/check-01.html", "skill": "sk-next"},
            {"id": "probe-01", "kind": "probe", "status": "locked", "title": "Probe",
             "href": "/vault/alpha/lessons/probe-01.html", "skill": "sk-next"},
            lesson("lesson-free", "locked", "sk-base"),
            lesson("lesson-missing", "locked", "sk-next", href=False),
            lesson("lesson-nokey", "locked", "sk-next"),
            lesson("lesson-deep", "locked", "sk-next"),
            lesson("lesson-held", "locked", "sk-next"),
        ]
        for task_id, skill in (("lesson-01", "sk-base"), ("lesson-02", "sk-next"),
                               ("check-01", "sk-next"), ("probe-01", "sk-next"),
                               ("lesson-free", "sk-base"), ("lesson-deep", "sk-next")):
            with_key(self.root, task_id, skill)
        write_jsonl(self.vault.grades, [grade("lesson-01", "sk-base")])
        state = {
            "schema": 2,
            "updated": NOW.isoformat(),
            "learner": "Kim",
            "topics": [{"id": "alpha", "title": "Alpha", "path": "alpha", "color": "#13a38b",
                        "milestones": [], "queue": queue}],
            "linked_topics": [],
        }
        if held:
            self.write_gate(held, "fail")
        return state

    def write_gate(self, task_id, status, problems=None, at="2026-12-05T12:00:00+00:00"):
        write_json(os.path.join(self.vault.system, "gate", task_id + ".json"),
                   {"task": task_id, "at": at, "status": status,
                    "problems": problems if problems is not None else ["broken"]})

    def read_state(self):
        with open(self.vault.state, encoding="utf-8") as fh:
            return json.load(fh)

    def read_state_text(self):
        with open(self.vault.state, encoding="utf-8") as fh:
            return fh.read()

    def view(self, held=None):
        state = self.read_state()
        out, _projection = state_view.project_state(self.vault, state, NOW)
        return {task["id"]: task for task in out["topics"][0]["queue"]}

    def project(self, grades=(), held=None):
        state = self.read_state()
        loaded = content.load_content(self.root, state)
        return progress.project(state, loaded, [], list(grades), NOW, held=held)


class UnlockTest(HeldAndUnlockCase):
    def test_locked_lesson_unlocks_when_prerequisite_proven(self):
        tasks = self.view()
        self.assertEqual(tasks["lesson-02"]["status"], "todo")
        self.assertEqual(tasks["lesson-02"]["unlocked"], ["Base skill"])

    def test_probe_and_checkpoint_stay_locked(self):
        tasks = self.view()
        self.assertEqual(tasks["check-01"]["status"], "locked")
        self.assertEqual(tasks["probe-01"]["status"], "locked")
        self.assertNotIn("unlocked", tasks["check-01"])
        self.assertNotIn("unlocked", tasks["probe-01"])

    def test_lesson_without_requires_stays_locked(self):
        tasks = self.view()
        self.assertEqual(tasks["lesson-free"]["status"], "locked")

    def test_lesson_without_content_on_disk_stays_locked(self):
        tasks = self.view()
        self.assertEqual(tasks["lesson-missing"]["status"], "locked")

    def test_lesson_without_key_stays_locked(self):
        tasks = self.view()
        self.assertEqual(tasks["lesson-nokey"]["status"], "locked")

    def test_unproven_prerequisite_stays_locked(self):
        state = self.read_state()
        os.remove(self.vault.grades)
        out, _projection = state_view.project_state(self.vault, state, NOW)
        tasks = {task["id"]: task for task in out["topics"][0]["queue"]}
        self.assertEqual(tasks["lesson-02"]["status"], "locked")

    def test_a_submission_hides_the_unlocked_line(self):
        inbox = [{"id": "i1", "ts": NOW.isoformat(), "topic": "alpha", "task": "lesson-02",
                  "kind": "answers"}]
        write_jsonl(self.vault.inbox, inbox)
        tasks = self.view()
        self.assertEqual(tasks["lesson-02"]["status"], "todo")
        self.assertNotIn("unlocked", tasks["lesson-02"])

    def test_a_tutor_todo_write_changes_nothing(self):
        locked = self.view()["lesson-02"]
        self.state = self.build(lesson_02_status="todo")
        write_json(self.vault.state, self.state)
        todo = self.view()["lesson-02"]
        self.assertEqual(locked, todo)

    def test_engine_does_not_write_state(self):
        before = self.read_state_text()
        self.view()
        after = self.read_state_text()
        self.assertEqual(before, after)


class HeldTest(HeldAndUnlockCase):
    def test_a_failed_gate_holds_the_task_and_its_problems(self):
        with_key(self.root, "lesson-held", "sk-next")
        self.write_gate("lesson-held", "fail", ["reference solution fails the checker"])
        tasks = self.view()
        self.assertEqual(tasks["lesson-held"]["held"],
                         {"problems": ["reference solution fails the checker"]})
        self.assertEqual(tasks["lesson-held"]["status"], "locked")
        self.assertNotIn("unlocked", tasks["lesson-held"])

    def test_a_newer_ok_status_clears_the_hold(self):
        self.write_gate("lesson-held", "fail", ["old"])
        self.write_gate("lesson-held", "ok", [])
        self.assertNotIn("held", self.view()["lesson-held"])

    def test_an_old_fail_record_still_holds(self):
        self.write_gate("lesson-held", "fail", ["still broken"], at="2000-01-01T00:00:00+00:00")
        self.assertIn("held", self.view()["lesson-held"])

    def test_error_status_is_not_a_hold(self):
        self.write_gate("lesson-held", "error", [])
        self.assertNotIn("held", self.view()["lesson-held"])

    def test_unit_payload_answers_409_for_a_held_task(self):
        self.write_gate("lesson-held", "fail", ["broken"])
        state = self.read_state()
        code, payload = state_view.unit_payload(self.vault, state, "lesson-held")
        self.assertEqual(code, 409)
        self.assertEqual(payload["error"], HOLD_MESSAGE)
        self.assertEqual(payload["problems"], ["broken"])

    def test_unit_payload_is_ok_after_a_new_status(self):
        self.write_gate("lesson-held", "fail", ["broken"])
        self.write_gate("lesson-held", "ok", [])
        state = self.read_state()
        code, payload = state_view.unit_payload(self.vault, state, "lesson-held")
        self.assertEqual(code, 200)

    def test_change_stamp_paths_include_the_gate_folder(self):
        self.write_gate("lesson-held", "fail")
        path = os.path.join(self.vault.system, "gate", "lesson-held.json")
        self.assertIn(path, state_view.change_stamp_paths(self.vault))

    def test_blocked_skips_a_held_task(self):
        with_key(self.root, "lesson-held", "sk-next")
        os.remove(self.vault.grades)
        state = self.read_state()
        state["topics"][0]["queue"] = [lesson("lesson-held", "locked", "sk-next")]
        loaded = content.load_content(self.root, state)
        without = progress.project(state, loaded, [], [], NOW)["topics"]["alpha"]
        with_hold = progress.project(state, loaded, [], [], NOW,
                                     held={"lesson-held": ["broken"]})["topics"]["alpha"]
        self.assertIn("blocked", without)
        self.assertNotIn("blocked", with_hold)


if __name__ == "__main__":
    unittest.main()
