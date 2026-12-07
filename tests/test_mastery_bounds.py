"""Spec-only bounds tests for the mastery model: a skill passed many times must still
keep a reachable, valid recall date.

Public interface under test (app/mastery.py): Obs, estimate, due, MAX_STABILITY_DAYS.
"""
import http.client
import json
import math
import os
import shutil
import socket
import subprocess
import sys
import tempfile
import threading
import unittest
from datetime import datetime, timedelta, timezone

HERE = os.path.dirname(os.path.abspath(__file__))
ENGINE = os.path.dirname(HERE)
APP = os.path.join(ENGINE, "app")
CLI = os.path.join(ENGINE, "edu4self")
sys.path.insert(0, APP)

import mastery  # noqa: E402
import server  # noqa: E402

DAY = 86400.0


def passes(count, step, start=20000.0):
    """`count` passes of one skill, `step` days apart (0 for the same day)."""
    return [mastery.Obs(start + index * step, True, "answers") for index in range(count)]


def valid_day(day):
    """The day number must convert to a real datetime, or raise."""
    return datetime.fromtimestamp(day * DAY, timezone.utc)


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


class BoundsTest(unittest.TestCase):
    def cap(self):
        value = getattr(mastery, "MAX_STABILITY_DAYS", None)
        if value is None:
            self.fail("mastery.MAX_STABILITY_DAYS is missing")
        return value

    # ---------------------------------------------------------------- 1
    def test_many_passes_keep_stability_bounded_and_due_a_valid_date(self):
        cap = getattr(mastery, "MAX_STABILITY_DAYS", None)
        problems = [] if cap is not None else ["mastery.MAX_STABILITY_DAYS is missing"]
        for count in (20, 100, 1000):
            for step, shape in ((0.0, "same day"), (1.0, "consecutive days")):
                obs = passes(count, step)
                est = mastery.estimate(obs, obs[-1].day)
                if cap is not None and est.stability > cap:
                    problems.append("%d passes %s gave stability %r" % (count, shape, est.stability))
                due_day = mastery.due(obs, est)
                if due_day is not None:
                    try:
                        valid_day(due_day)
                    except (ValueError, OverflowError, OSError) as exc:
                        problems.append(
                            "%d passes %s gave due day %r that is not a real date: %s"
                            % (count, shape, due_day, exc)
                        )
        self.assertFalse(problems, "; ".join(problems))

    # ---------------------------------------------------------------- 2
    def test_due_is_never_more_than_the_ceiling_after_the_last_pass(self):
        cap = self.cap()
        for count in (20, 100, 1000):
            for step, shape in ((0.0, "same day"), (1.0, "consecutive days")):
                with self.subTest(count=count, shape=shape):
                    obs = passes(count, step)
                    est = mastery.estimate(obs, obs[-1].day)
                    due_day = mastery.due(obs, est)
                    if due_day is not None:
                        last_pass = obs[-1].day
                        self.assertLessEqual(
                            due_day,
                            last_pass + cap,
                            "%d passes %s gave due %r, more than %r days after the last pass"
                            % (count, shape, due_day, cap),
                        )

    # ---------------------------------------------------------------- 3
    def test_few_passes_stay_under_the_ceiling_and_grow(self):
        # The ceiling is not what this test is about; growth is. When the constant
        # exists, the ceiling is asserted too.
        cap = getattr(mastery, "MAX_STABILITY_DAYS", None)
        previous = None
        for count in range(1, 8):
            with self.subTest(count=count):
                obs = passes(count, 1.0)
                est = mastery.estimate(obs, obs[-1].day)
                self.assertTrue(math.isfinite(est.stability), est.stability)
                if cap is not None:
                    self.assertLess(est.stability, cap)
                if previous is not None:
                    self.assertGreater(
                        est.stability,
                        previous,
                        "%d passes did not grow stability past %r" % (count, previous),
                    )
                previous = est.stability

    # ---------------------------------------------------------------- 4
    def test_a_failure_after_many_passes_lowers_stability(self):
        many = passes(10, 1.0)
        failure_day = many[-1].day + 1
        without = mastery.estimate(many, failure_day)
        with_failure = mastery.estimate(many + [mastery.Obs(failure_day, False, "answers")], failure_day)
        self.assertLess(
            with_failure.stability,
            without.stability,
            "a miss did not lower stability: %r vs %r" % (with_failure.stability, without.stability),
        )


class ManyPassesHttpTest(unittest.TestCase):
    """30 passed grades for one skill must still let GET /api/state answer 200."""

    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.mkdtemp(prefix="edu4self-mastery-http-")
        cls.env = dict(
            os.environ,
            EDU4SELF_CONFIG_HOME=os.path.join(cls.tmp, "cfg"),
            HOME=cls.tmp,
            CLAUDE_CONFIG_DIR=os.path.join(cls.tmp, "claude"),
            EDU4SELF_NO_UPDATE_CHECK="1",
        )
        cls.env.pop("EDU4SELF_PORT", None)
        cls.env.pop("EDU4SELF_VAULT", None)
        cls.vault = os.path.join(cls.tmp, "vault")
        res = subprocess.run(
            [sys.executable, CLI, "init", cls.vault, "--name", "Kim", "--port", "4800"],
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

        for rel in ("how-learning-works", os.path.join("_system", "keys", "how-learning-works")):
            target = os.path.join(cls.vault, rel)
            if os.path.exists(target):
                shutil.rmtree(target)

        topic = "spanish"
        skill = "skill-alpha"
        task = "sp-01"
        write_json(
            os.path.join(cls.vault, "_system", "state.json"),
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
                        "id": topic,
                        "title": "Spanish",
                        "tagline": "Small daily steps.",
                        "path": topic,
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
                                "id": task,
                                "kind": "lesson",
                                "status": "todo",
                                "label": task,
                                "title": "Title " + task,
                                "why": "Why " + task,
                                "href": "/vault/%s/%s.md" % (topic, task),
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
            os.path.join(cls.vault, topic, "graph.json"),
            {
                "schema": 1,
                "topic": topic,
                "version": 1,
                "regions": [{"code": "A", "name": "Core"}],
                "skills": [
                    {
                        "id": skill,
                        "name": "Skill " + skill,
                        "region": "A",
                        "can": "Demonstrate " + skill + ".",
                        "requires": [],
                    }
                ],
                "changes": [{"version": 1, "date": "2026-12-01", "why": "Initial."}],
            },
        )
        write_text(os.path.join(cls.vault, topic, task + ".md"), "# %s\n\nExercise.\n" % task)
        write_text(
            os.path.join(cls.vault, "_system", "keys", topic, task + ".md"),
            "# Answer key: %s\n\n## 1. Question 1\n\nSkill: %s\n\nRequired:\n- 1a. Core point.\n"
            % (task, skill),
        )

        end = datetime.now(timezone.utc).replace(hour=12, minute=0, second=0, microsecond=0) - timedelta(days=2)
        grades = []
        for index in range(30):
            answered = (end - timedelta(days=29 - index)).isoformat()
            grades.append(
                {
                    "type": "grade",
                    "id": "g-%010d" % (index + 1),
                    "ts": answered,
                    "attempt": "a-%d" % (index + 1),
                    "answered": answered,
                    "topic": topic,
                    "task": task,
                    "kind": "answers",
                    "honor": True,
                    "passed": True,
                    "questions": [{"q": task + "#1", "skill": skill, "outcome": "met"}],
                }
            )
        write_jsonl(os.path.join(cls.vault, "_system", "grades.jsonl"), grades)

        cls.port = free_port()
        cls.httpd = server.make_server(cls.vault, cls.port)
        threading.Thread(target=cls.httpd.serve_forever, daemon=True).start()

    @classmethod
    def tearDownClass(cls):
        cls.httpd.shutdown()
        cls.httpd.server_close()
        shutil.rmtree(cls.tmp, ignore_errors=True)

    def get_state(self):
        conn = http.client.HTTPConnection("127.0.0.1", self.port, timeout=10)
        try:
            conn.request("GET", "/api/state", headers={"Host": "127.0.0.1:%d" % self.port})
            response = conn.getresponse()
            body = response.read()
            return response.status, body
        finally:
            conn.close()

    # ---------------------------------------------------------------- 5
    def test_thirty_passes_keep_api_state_at_200(self):
        try:
            status, body = self.get_state()
        except (http.client.HTTPException, OSError) as exc:
            self.fail("GET /api/state dropped the connection instead of answering: %r" % (exc,))
        self.assertEqual(
            status,
            200,
            "GET /api/state answered %d: %s" % (status, body[:500]),
        )


if __name__ == "__main__":
    unittest.main()
