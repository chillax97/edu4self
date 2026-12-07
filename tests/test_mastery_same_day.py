"""Spec-only tests: passes within a day grow recall spacing once.

Public interface under test (app/mastery.py): Obs, estimate, due, STABILITY0, GROW.
Over HTTP the due date is read from GET /api/state at
derived.progress.topics.<topic>.skills.<skill>.due.
"""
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
from datetime import date, datetime, timezone

HERE = os.path.dirname(os.path.abspath(__file__))
ENGINE = os.path.dirname(HERE)
APP = os.path.join(ENGINE, "app")
CLI = os.path.join(ENGINE, "edu4self")
sys.path.insert(0, APP)

import mastery  # noqa: E402
import server  # noqa: E402

DAY = 86400.0
BASE_DAY = 20000.0


def observation(day, met=True, kind="answers"):
    return mastery.Obs(day, met, kind)


def one_pass(day=BASE_DAY):
    return [observation(day)]


def same_hour(day=BASE_DAY, count=5):
    """`count` passes ten minutes apart, inside one hour."""
    return [observation(day + index * (10.0 / 1440.0)) for index in range(count)]


def one_per_day(day=BASE_DAY, count=5):
    return [observation(day + index) for index in range(count)]


class SameDayMasteryTest(unittest.TestCase):
    # ---------------------------------------------------------------- 1
    def test_1_one_pass_still_grows_stability_once(self):
        passed = one_pass()
        est = mastery.estimate(passed, passed[-1].day)
        self.assertAlmostEqual(est.stability, mastery.STABILITY0 * mastery.GROW, places=6)

    # ---------------------------------------------------------------- 2
    def test_2_five_passes_in_one_hour_equal_one_pass_stability(self):
        single = one_pass()
        single_est = mastery.estimate(single, single[-1].day)
        crammed = same_hour()
        crammed_est = mastery.estimate(crammed, crammed[-1].day)
        self.assertAlmostEqual(
            crammed_est.stability,
            single_est.stability,
            places=6,
            msg="five same-hour passes gave stability %r, one pass gave %r"
            % (crammed_est.stability, single_est.stability),
        )

    # ---------------------------------------------------------------- 3
    def test_3_five_passes_one_per_day_grow_every_time(self):
        passed = one_per_day()
        est = mastery.estimate(passed, passed[-1].day)
        self.assertAlmostEqual(
            est.stability,
            mastery.STABILITY0 * mastery.GROW ** 5,
            places=6,
            msg="five daily passes gave stability %r" % (est.stability,),
        )

    # ---------------------------------------------------------------- 4
    def test_4_pass_inside_window_does_not_grow_but_a_day_later_does(self):
        passed = [observation(BASE_DAY), observation(BASE_DAY + 0.5), observation(BASE_DAY + 1.2)]
        est = mastery.estimate(passed, passed[-1].day)
        self.assertAlmostEqual(
            est.stability,
            mastery.STABILITY0 * mastery.GROW ** 2,
            places=6,
            msg="day 0, 0.5, 1.2 gave stability %r" % (est.stability,),
        )

    # ---------------------------------------------------------------- 5
    def test_5_several_passes_in_one_sitting_still_raise_p_learned(self):
        single = one_pass()
        single_est = mastery.estimate(single, single[-1].day)
        crammed = same_hour()
        crammed_est = mastery.estimate(crammed, crammed[-1].day)
        self.assertGreater(
            crammed_est.p_learned,
            single_est.p_learned,
            "five same-hour passes learned %r, one pass learned %r"
            % (crammed_est.p_learned, single_est.p_learned),
        )

    # ---------------------------------------------------------------- 6
    def test_6_failure_inside_window_still_lowers_stability(self):
        passed = one_pass()
        failure_day = passed[-1].day + 0.5
        without = mastery.estimate(passed, failure_day)
        with_failure = mastery.estimate(passed + [observation(failure_day, False)], failure_day)
        self.assertLess(
            with_failure.stability,
            without.stability,
            "a failure inside the window did not lower stability: %r vs %r"
            % (with_failure.stability, without.stability),
        )

    # ---------------------------------------------------------------- 7
    def test_7_due_after_five_same_hour_passes_matches_one_pass(self):
        single = one_pass()
        single_est = mastery.estimate(single, single[-1].day)
        single_due = mastery.due(single, single_est)
        crammed = same_hour()
        crammed_est = mastery.estimate(crammed, crammed[-1].day)
        crammed_due = mastery.due(crammed, crammed_est)
        self.assertIsNotNone(single_due, "one pass has no due day")
        self.assertIsNotNone(crammed_due, "five same-hour passes have no due day")
        self.assertLessEqual(
            abs(crammed_due - single_due),
            1.0,
            "five same-hour passes are due day %r, one pass is due day %r"
            % (crammed_due, single_due),
        )


def write_json(path, data):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w", encoding="utf-8") as fh:
        json.dump(data, fh, indent=1)


def write_text(path, text):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w", encoding="utf-8") as fh:
        fh.write(text)


def write_jsonl(path, entries):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w", encoding="utf-8") as fh:
        fh.write("\n".join(json.dumps(entry) for entry in entries) + "\n")


def free_port():
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        return sock.getsockname()[1]


TOPIC = "spanish"
SKILL = "skill-alpha"
TASK = "sp-01"


def fill_vault(vault, answered_times):
    for rel in ("how-learning-works", os.path.join("_system", "keys", "how-learning-works")):
        target = os.path.join(vault, rel)
        if os.path.exists(target):
            shutil.rmtree(target)

    write_json(
        os.path.join(vault, "_system", "state.json"),
        {
            "schema": 2,
            "updated": "2026-12-01T09:00:00+00:00",
            "learner": "Kim",
            "pace": {"hours_per_step": 2},
            "coach": {
                "date": "2026-12-01",
                "headline": "Welcome.",
                "body": "Start with the first task.",
                "voices": [{"voice": "logic", "text": "Begin."}],
            },
            "topics": [
                {
                    "id": TOPIC,
                    "title": "Spanish",
                    "tagline": "Small daily steps.",
                    "path": TOPIC,
                    "color": "#13a38b",
                    "phase": "Core",
                    "block": "lessons",
                    "milestones": [
                        {
                            "id": "M1",
                            "title": "Milestone 1",
                            "goal": "Reach the goal",
                            "estimate": "1 lesson",
                            "status": "active",
                            "steps": [{"title": "Step 1", "done": False, "current": True}],
                        }
                    ],
                    "queue": [
                        {
                            "id": TASK,
                            "kind": "lesson",
                            "status": "todo",
                            "label": TASK,
                            "title": "Title " + TASK,
                            "why": "Why " + TASK,
                            "href": "/vault/%s/%s.md" % (TOPIC, TASK),
                            "effort": "10 min",
                            "submit": {
                                "type": "answers",
                                "intro": "Answer from memory.",
                                "fields": ["1. Prompt 1"],
                            },
                        }
                    ],
                }
            ],
            "linked_topics": [],
        },
    )
    write_json(
        os.path.join(vault, TOPIC, "graph.json"),
        {
            "schema": 1,
            "topic": TOPIC,
            "version": 1,
            "regions": [{"code": "A", "name": "Core"}],
            "skills": [
                {
                    "id": SKILL,
                    "name": "Skill " + SKILL,
                    "region": "A",
                    "can": "Demonstrate " + SKILL + ".",
                    "requires": [],
                }
            ],
            "changes": [{"version": 1, "date": "2026-12-01", "why": "Initial."}],
        },
    )
    write_text(os.path.join(vault, TOPIC, TASK + ".md"), "# %s\n\nExercise.\n" % TASK)
    write_text(
        os.path.join(vault, "_system", "keys", TOPIC, TASK + ".md"),
        "# Answer key: %s\n\n## 1. Question 1\n\nSkill: %s\n\nRequired:\n- 1a. Core point.\n"
        % (TASK, SKILL),
    )
    grades = []
    for index, answered in enumerate(answered_times):
        grades.append(
            {
                "type": "grade",
                "id": "g-%010d" % (index + 1),
                "ts": answered,
                "attempt": "a-%d" % (index + 1),
                "answered": answered,
                "topic": TOPIC,
                "task": TASK,
                "kind": "answers",
                "honor": True,
                "passed": True,
                "questions": [{"q": TASK + "#1", "skill": SKILL, "outcome": "met"}],
            }
        )
    write_jsonl(os.path.join(vault, "_system", "grades.jsonl"), grades)


def skill_due_from_state(vault):
    port = free_port()
    httpd = server.make_server(vault, port)
    thread = threading.Thread(target=httpd.serve_forever, daemon=True)
    thread.start()
    try:
        conn = http.client.HTTPConnection("127.0.0.1", port, timeout=10)
        try:
            conn.request("GET", "/api/state", headers={"Host": "127.0.0.1:%d" % port})
            response = conn.getresponse()
            body = response.read()
            status = response.status
        finally:
            conn.close()
    finally:
        httpd.shutdown()
        httpd.server_close()
    if status != 200:
        raise AssertionError("GET /api/state answered %d: %s" % (status, body[:500]))
    data = json.loads(body)
    return data["derived"]["progress"]["topics"][TOPIC]["skills"][SKILL]["due"]


class SameDayHttpTest(unittest.TestCase):
    """Five passes in one sitting must not push the recall due date out."""

    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.mkdtemp(prefix="edu4self-same-day-http-")
        cls.env = dict(
            os.environ,
            EDU4SELF_CONFIG_HOME=os.path.join(cls.tmp, "cfg"),
            HOME=cls.tmp,
            CLAUDE_CONFIG_DIR=os.path.join(cls.tmp, "claude"),
            EDU4SELF_NO_UPDATE_CHECK="1",
        )
        cls.env.pop("EDU4SELF_PORT", None)
        cls.env.pop("EDU4SELF_VAULT", None)
        cls._old_config_home = os.environ.get("EDU4SELF_CONFIG_HOME")
        os.environ["EDU4SELF_CONFIG_HOME"] = os.path.join(cls.tmp, "cfg")
        cls.base_vault = os.path.join(cls.tmp, "base-vault")
        res = subprocess.run(
            [sys.executable, CLI, "init", cls.base_vault, "--name", "Kim", "--port", "4800"],
            env=cls.env,
            stdin=subprocess.DEVNULL,
            timeout=60,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            encoding="utf-8",
        )
        if res.returncode != 0:
            shutil.rmtree(cls.tmp, ignore_errors=True)
            raise RuntimeError(res.stdout + res.stderr)

    @classmethod
    def tearDownClass(cls):
        if cls._old_config_home is None:
            os.environ.pop("EDU4SELF_CONFIG_HOME", None)
        else:
            os.environ["EDU4SELF_CONFIG_HOME"] = cls._old_config_home
        shutil.rmtree(cls.tmp, ignore_errors=True)

    def make_vault(self, name, answered_times):
        vault = os.path.join(self.tmp, name)
        shutil.copytree(self.base_vault, vault)
        fill_vault(vault, answered_times)
        return vault

    # ---------------------------------------------------------------- 8
    def test_8_five_passes_in_one_sitting_do_not_move_the_due_date_out(self):
        one = self.make_vault("one-pass", ["2026-12-01T10:00:00+00:00"])
        five = self.make_vault(
            "five-pass",
            [
                "2026-12-01T10:00:00+00:00",
                "2026-12-01T10:10:00+00:00",
                "2026-12-01T10:20:00+00:00",
                "2026-12-01T10:30:00+00:00",
                "2026-12-01T10:40:00+00:00",
            ],
        )
        one_due = skill_due_from_state(one)
        five_due = skill_due_from_state(five)
        self.assertIsNotNone(one_due, "one pass has no recall due date")
        self.assertIsNotNone(five_due, "five passes have no recall due date")
        limit = date.fromisoformat(one_due).toordinal() + 1
        self.assertLessEqual(
            date.fromisoformat(five_due).toordinal(),
            limit,
            "five same-sitting passes are due %s, one pass is due %s" % (five_due, one_due),
        )


if __name__ == "__main__":
    unittest.main()
