import http.client
import json
import os
import shutil
import socket
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from datetime import date, datetime, timedelta, timezone

HERE = os.path.dirname(os.path.abspath(__file__))
ENGINE = os.path.dirname(HERE)
APP = os.path.join(ENGINE, "app")
CLI = os.path.join(ENGINE, "edu4self")
FAKE_CLAUDE = os.path.join(HERE, "fake_claude.py")
sys.path.insert(0, APP)

import content
import llm
import progress
import server
import state_view
from vault import Vault

NOW = datetime(2026, 12, 9, 12, 0, tzinfo=timezone.utc)
ZEROS = {"proved": 0, "needs_look": 0, "graded": 0, "focus_minutes": 0}


def write_text(path, text):
    folder = os.path.dirname(path)
    if folder:
        os.makedirs(folder, exist_ok=True)
    with open(path, "w", encoding="utf-8") as fh:
        fh.write(text)


def write_json(path, data):
    write_text(path, json.dumps(data, indent=1))


def write_jsonl(path, rows):
    write_text(path, "".join(json.dumps(row) + "\n" for row in rows))


def free_port():
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        return sock.getsockname()[1]


def http_request(port, method, path, body=None):
    conn = http.client.HTTPConnection("127.0.0.1", port, timeout=30)
    headers = {"Host": "127.0.0.1:%d" % port}
    raw = None
    if body is not None:
        raw = json.dumps(body).encode("utf-8")
        headers["Content-Type"] = "application/json"
    conn.request(method, path, body=raw, headers=headers)
    response = conn.getresponse()
    data = response.read()
    conn.close()
    try:
        return response.status, json.loads(data), response
    except ValueError:
        return response.status, data, response


def task(task_id, kind="lesson", **extra):
    item = {"id": task_id, "kind": kind, "status": "todo", "label": task_id, "title": task_id}
    item.update(extra)
    return item


def graph_of(topic, skills):
    rows = []
    for skill in skills:
        row = {
            "id": skill["id"],
            "name": skill.get("name", skill["id"]),
            "region": "A",
            "can": "Can do it.",
            "requires": list(skill.get("requires") or []),
        }
        if skill.get("retired"):
            row["retired"] = True
        rows.append(row)
    return {
        "schema": 1,
        "topic": topic,
        "version": 1,
        "regions": [{"code": "A", "name": "Core"}],
        "skills": rows,
        "changes": [{"version": 1, "date": "2026-06-01", "why": "Initial."}],
    }


def topic_state(topics):
    return {
        "schema": 2,
        "updated": "2026-12-09T12:00:00+00:00",
        "learner": "Kim",
        "topics": topics,
        "linked_topics": [],
    }


def question(skill, outcome, task_id="lesson-1", n=1, unsure=None):
    item = {"q": "%s#%d" % (task_id, n), "skill": skill, "outcome": outcome}
    if unsure is not None:
        item["unsure"] = unsure
    return item


def grade_line(gid, questions, topic="alpha", task_id="lesson-1", attempt=None,
               answered="2026-12-09T09:00:00+00:00", ts=None, honor=True,
               passed=None, regrade_of=None):
    line = {
        "type": "grade",
        "id": gid,
        "ts": ts or answered,
        "answered": answered,
        "topic": topic,
        "task": task_id,
        "attempt": gid if attempt is None else attempt,
        "honor": honor,
        "passed": (all(q.get("outcome") == "met" for q in questions)
                   if passed is None else passed),
        "questions": questions,
    }
    if regrade_of is not None:
        line["regrade_of"] = regrade_of
    return line


def skill_entry(name, due, skipped=False):
    entry = {
        "region": "A",
        "level": 3,
        "estimate": 0.924,
        "p_learned": 0.925,
        "stability_days": 18.75,
        "met": 2,
        "missed": 0,
        "first_met": "2026-12-01",
        "last_met": "2026-12-09",
        "last_tried": "2026-12-09",
        "due": due,
        "skipped": skipped,
    }
    if name is not None:
        entry["name"] = name
    return entry


class Wave3ProgressSpecTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls._base = tempfile.mkdtemp(prefix="edu4self-w3a-base-")
        env = dict(os.environ, EDU4SELF_CONFIG_HOME=os.path.join(cls._base, "cfg"))
        cls._template = os.path.join(cls._base, "vault")
        subprocess.run(
            [sys.executable, CLI, "init", cls._template, "--name", "Kim"],
            env=env,
            check=True,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
        )

    @classmethod
    def tearDownClass(cls):
        shutil.rmtree(cls._base, ignore_errors=True)

    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="edu4self-w3a-")
        self.addCleanup(shutil.rmtree, self.tmp, True)
        self.root = os.path.join(self.tmp, "vault")
        shutil.copytree(self._template, self.root)

    def write_vault(self, state, grades=(), blocks=(), entries=()):
        system = os.path.join(self.root, "_system")
        write_json(os.path.join(system, "state.json"), state)
        write_jsonl(os.path.join(system, "grades.jsonl"), list(grades))
        write_jsonl(os.path.join(system, "blocks.jsonl"), list(blocks))
        write_jsonl(os.path.join(system, "inbox.jsonl"), list(entries))
        progress_path = os.path.join(system, "progress.json")
        if os.path.exists(progress_path):
            os.remove(progress_path)

    def direct_state(self, tasks=None, skills=None, topic="alpha"):
        if skills is None:
            skills = [
                {"id": "sk-a", "name": "Skill A"},
                {"id": "sk-b", "name": "Skill B"},
            ]
        folder = os.path.join(self.tmp, "direct-" + topic)
        write_json(os.path.join(folder, "graph.json"), graph_of(topic, skills))
        if tasks is None:
            tasks = [task("lesson-1", "lesson")]
        return topic_state([{
            "id": topic,
            "title": topic.title(),
            "path": folder,
            "queue": tasks,
        }])

    def api_topic(self, skills=None, tasks=None, topic="alpha", path=None):
        if skills is None:
            skills = [
                {"id": "sk-a", "name": "Skill A"},
                {"id": "sk-b", "name": "Skill B"},
            ]
        rel = path or topic
        write_json(os.path.join(self.root, rel, "graph.json"), graph_of(topic, skills))
        if tasks is None:
            tasks = [task("lesson-1", "lesson")]
        return {"id": topic, "title": topic.title(), "path": rel, "queue": tasks}

    def test_1_empty_vault_zeros_and_no_fading(self):
        self.assertEqual(progress.weekly({}, [], [], NOW), ZEROS)
        self.assertEqual(progress.fading_soon({}, {}, NOW), [])
        self.write_vault(topic_state([]))
        api = state_view.api_state(Vault(self.root, 4800), "test")
        self.assertEqual(api["derived"]["fading_soon"], [])
        self.assertEqual(api["derived"]["weekly"], ZEROS)

    def test_2_empty_week_before_monday_is_all_zeros(self):
        state = self.direct_state()
        grades = [
            grade_line(
                "g-old",
                [question("sk-a", "met")],
                answered="2026-12-06T23:30:00+00:00",
            )
        ]
        blocks = [{"ts": "2026-12-06T10:00:00+00:00", "minutes": 30}]
        self.assertEqual(progress.weekly(state, grades, blocks, NOW), ZEROS)

    def test_3_focus_only_week(self):
        state = self.direct_state()
        blocks = [
            {"ts": "2026-12-07T09:00:00+00:00", "minutes": 15},
            {"started": "2026-12-07T10:00:00+00:00", "minutes": 5},
            {"ts": "2026-12-09T10:00:00+00:00", "minutes": 10},
            {"ts": "2026-12-06T10:00:00+00:00", "minutes": 40},
            {"ts": "2026-12-10T10:00:00+00:00", "minutes": 50},
            {"ts": "2026-12-08T10:00:00+00:00", "minutes": 0},
            {"ts": "2026-12-08T11:00:00+00:00", "minutes": "5"},
            {"ts": "2026-12-08T12:00:00+00:00", "minutes": -3},
        ]
        self.assertEqual(
            progress.weekly(state, [], blocks, NOW),
            {"proved": 0, "needs_look": 0, "graded": 0, "focus_minutes": 30},
        )

    def test_4_failed_probe_only_week_counts_as_graded_not_missed(self):
        state = self.direct_state(tasks=[
            task("probe-1", "probe"),
            task("lesson-1", "lesson"),
        ])
        grades = [
            grade_line(
                "g-probe",
                [question("sk-a", "missed", task_id="probe-1")],
                task_id="probe-1",
                answered="2026-12-09T09:00:00+00:00",
                passed=False,
            )
        ]
        self.assertEqual(
            progress.weekly(state, grades, [], NOW),
            {"proved": 0, "needs_look": 0, "graded": 1, "focus_minutes": 0},
        )
        now = datetime.now().astimezone()
        stamp = now.isoformat(timespec="seconds")
        topic = self.api_topic(
            skills=[{"id": "sk-a", "name": "Skill A"}],
            tasks=[task("probe-1", "probe"), task("lesson-1", "lesson")],
        )
        self.write_vault(
            topic_state([topic]),
            grades=[
                grade_line(
                    "g-probe",
                    [question("sk-a", "missed", task_id="probe-1")],
                    task_id="probe-1",
                    answered=stamp,
                    ts=stamp,
                    passed=False,
                )
            ],
        )
        api = state_view.api_state(Vault(self.root, 4800), "test")
        self.assertEqual(
            api["derived"]["weekly"],
            {"proved": 0, "needs_look": 0, "graded": 1, "focus_minutes": 0},
        )

    def test_5_missed_then_proved_this_week(self):
        state = self.direct_state()
        grades = [
            grade_line(
                "g-missed",
                [question("sk-a", "missed")],
                answered="2026-12-07T09:00:00+00:00",
            ),
            grade_line(
                "g-met",
                [question("sk-a", "met")],
                answered="2026-12-09T09:00:00+00:00",
            ),
        ]
        self.assertEqual(
            progress.weekly(state, grades, [], NOW),
            {"proved": 1, "needs_look": 0, "graded": 2, "focus_minutes": 0},
        )

    def test_6_proved_then_missed_this_week(self):
        state = self.direct_state()
        grades = [
            grade_line(
                "g-met",
                [question("sk-a", "met")],
                answered="2026-12-07T09:00:00+00:00",
            ),
            grade_line(
                "g-missed",
                [question("sk-a", "missed")],
                answered="2026-12-09T09:00:00+00:00",
            ),
        ]
        self.assertEqual(
            progress.weekly(state, grades, [], NOW),
            {"proved": 0, "needs_look": 1, "graded": 2, "focus_minutes": 0},
        )

    def test_6b_equal_answered_time_uses_file_order_as_latest(self):
        state = self.direct_state()
        stamp = "2026-12-08T09:00:00+00:00"
        grades = [
            grade_line("g-met", [question("sk-a", "met")], answered=stamp, ts=stamp),
            grade_line("g-missed", [question("sk-a", "missed")], answered=stamp, ts=stamp),
        ]
        self.assertEqual(
            progress.weekly(state, grades, [], NOW),
            {"proved": 0, "needs_look": 1, "graded": 2, "focus_minutes": 0},
        )

    def test_7_two_passes_on_same_skill_count_once(self):
        state = self.direct_state()
        grades = [
            grade_line(
                "g-first",
                [question("sk-a", "met")],
                attempt="att-1",
                answered="2026-12-07T09:00:00+00:00",
            ),
            grade_line(
                "g-second",
                [question("sk-a", "met")],
                attempt="att-2",
                answered="2026-12-09T09:00:00+00:00",
            ),
        ]
        self.assertEqual(
            progress.weekly(state, grades, [], NOW),
            {"proved": 1, "needs_look": 0, "graded": 2, "focus_minutes": 0},
        )

    def test_8_dispute_won_regrade_replaces_original(self):
        state = self.direct_state()
        original = grade_line(
            "g-orig",
            [question("sk-a", "missed")],
            attempt="att-1",
            answered="2026-12-09T09:00:00+00:00",
            ts="2026-12-09T09:00:00+00:00",
        )
        regrade = grade_line(
            "g-reg",
            [question("sk-a", "met")],
            attempt="att-1",
            answered="2026-12-09T09:00:00+00:00",
            ts="2026-12-09T10:00:00+00:00",
            regrade_of="g-orig",
        )
        self.assertEqual(
            progress.weekly(state, [original, regrade], [], NOW),
            {"proved": 1, "needs_look": 0, "graded": 1, "focus_minutes": 0},
        )

    def test_9_regrade_written_this_week_for_old_answer_not_counted(self):
        state = self.direct_state()
        original = grade_line(
            "g-orig",
            [question("sk-a", "missed")],
            attempt="att-1",
            answered="2026-12-06T23:30:00+00:00",
            ts="2026-12-06T23:30:00+00:00",
        )
        regrade = grade_line(
            "g-reg",
            [question("sk-a", "met")],
            attempt="att-1",
            answered="2026-12-06T23:30:00+00:00",
            ts="2026-12-08T10:00:00+00:00",
            regrade_of="g-orig",
        )
        self.assertEqual(progress.weekly(state, [original, regrade], [], NOW), ZEROS)
        now = datetime.now().astimezone()
        old = (now - timedelta(days=8)).isoformat(timespec="seconds")
        recent = now.isoformat(timespec="seconds")
        topic = self.api_topic(skills=[{"id": "sk-a", "name": "Skill A"}])
        self.write_vault(
            topic_state([topic]),
            grades=[
                grade_line(
                    "g-orig",
                    [question("sk-a", "missed")],
                    attempt="att-1",
                    answered=old,
                    ts=old,
                ),
                grade_line(
                    "g-reg",
                    [question("sk-a", "met")],
                    attempt="att-1",
                    answered=old,
                    ts=recent,
                    regrade_of="g-orig",
                ),
            ],
        )
        api = state_view.api_state(Vault(self.root, 4800), "test")
        self.assertEqual(api["derived"]["weekly"], ZEROS)

    def test_10_ignored_questions_skills_and_grades(self):
        now = datetime.now().astimezone()
        stamp = now.isoformat(timespec="seconds")
        topic = self.api_topic(skills=[
            {"id": "sk-a", "name": "Active A"},
            {"id": "sk-b", "name": "Active B"},
            {"id": "sk-retired", "name": "Old Skill", "retired": True},
        ])
        entries = [{
            "id": "skip-1",
            "ts": stamp,
            "kind": "skip",
            "topic": "alpha",
            "skill": "sk-b",
        }]
        grades = [
            grade_line(
                "g1",
                [
                    question("sk-a", "unsure", n=1, unsure=True),
                    question("sk-a", "met", n=2),
                    question("sk-b", "missed", n=3),
                    question("sk-retired", "missed", n=4),
                    question("sk-ghost", "missed", n=5),
                ],
                attempt="a1",
                answered=stamp,
                ts=stamp,
                honor=True,
            ),
            grade_line(
                "g2",
                [question("sk-a", "missed", n=1)],
                attempt="a2",
                answered=stamp,
                ts=stamp,
                honor=False,
            ),
            grade_line(
                "g3",
                [question("sk-a", "missed", task_id="first-try", n=1)],
                task_id="first-try",
                attempt="a3",
                answered=stamp,
                ts=stamp,
                honor=True,
            ),
        ]
        self.write_vault(topic_state([topic]), grades=grades, entries=entries)
        api = state_view.api_state(Vault(self.root, 4800), "test")
        self.assertEqual(
            api["derived"]["weekly"],
            {"proved": 1, "needs_look": 0, "graded": 1, "focus_minutes": 0},
        )

    def test_11_monday_boundary_in_fixed_non_utc_timezone(self):
        tz = timezone(timedelta(hours=3))
        now = datetime(2026, 12, 9, 12, 0, tzinfo=tz)
        state = self.direct_state()
        sunday_late = datetime(2026, 12, 6, 20, 30, tzinfo=timezone.utc).isoformat()
        monday_early = datetime(2026, 12, 6, 21, 15, tzinfo=timezone.utc).isoformat()
        grades = [
            grade_line(
                "g-sunday",
                [question("sk-a", "met")],
                answered=sunday_late,
                ts=sunday_late,
            ),
            grade_line(
                "g-monday",
                [question("sk-b", "met")],
                answered=monday_early,
                ts=monday_early,
            ),
        ]
        blocks = [
            {"ts": sunday_late, "minutes": 50},
            {"ts": monday_early, "minutes": 10},
        ]
        self.assertEqual(
            progress.weekly(state, grades, blocks, now),
            {"proved": 1, "needs_look": 0, "graded": 1, "focus_minutes": 10},
        )

    def test_12_fading_soon_window_order_fields_and_skips(self):
        state = topic_state([
            {"id": "beta", "path": "beta", "queue": []},
            {"id": "alpha", "path": "alpha", "queue": []},
        ])
        projection = {
            "topics": {
                "beta": {
                    "skills": {
                        "sk-b": skill_entry("Skill B", "2026-12-16"),
                        "sk-x": skill_entry("Skill X", "2026-12-17"),
                        "sk-skip": skill_entry("Skipped", "2026-12-09", skipped=True),
                    }
                },
                "alpha": {
                    "skills": {
                        "sk-today": skill_entry(None, "2026-12-09"),
                        "sk-overdue": skill_entry("Overdue skill", "2026-12-05"),
                        "sk-none": skill_entry("No due", None),
                        "sk-empty": skill_entry("Empty due", ""),
                    }
                },
            }
        }
        got = progress.fading_soon(state, projection, NOW)
        expected = [
            {
                "topic": "alpha",
                "skill": "sk-overdue",
                "name": "Overdue skill",
                "due": "2026-12-05",
                "days_until_due": -4,
            },
            {
                "topic": "alpha",
                "skill": "sk-today",
                "name": "sk-today",
                "due": "2026-12-09",
                "days_until_due": 0,
            },
            {
                "topic": "beta",
                "skill": "sk-b",
                "name": "Skill B",
                "due": "2026-12-16",
                "days_until_due": 7,
            },
        ]
        self.assertEqual(got, expected)
        for item in got:
            self.assertEqual(
                set(item),
                {"topic", "skill", "name", "due", "days_until_due"},
            )

    def test_12_fading_soon_capped_at_three_with_full_tie_sort(self):
        state = topic_state([
            {"id": "zeta", "path": "zeta", "queue": []},
            {"id": "alpha", "path": "alpha", "queue": []},
            {"id": "beta", "path": "beta", "queue": []},
        ])
        projection = {
            "topics": {
                "zeta": {
                    "skills": {
                        "sk-b": skill_entry("Zeta B", "2026-12-10"),
                        "sk-a": skill_entry("Zeta A", "2026-12-09"),
                    }
                },
                "alpha": {
                    "skills": {
                        "sk-z": skill_entry("Alpha Z", "2026-12-09"),
                        "sk-a": skill_entry("Alpha A", "2026-12-09"),
                        "sk-b": skill_entry("Alpha B", "2026-12-10"),
                    }
                },
                "beta": {
                    "skills": {
                        "sk-a": skill_entry("Beta A", "2026-12-10"),
                    }
                },
            }
        }
        got = progress.fading_soon(state, projection, NOW)
        self.assertEqual(
            [(item["topic"], item["skill"]) for item in got],
            [("alpha", "sk-a"), ("alpha", "sk-z"), ("zeta", "sk-a")],
        )

    def test_12_fading_soon_excludes_skipped_and_retired_from_projection(self):
        state = self.direct_state(skills=[
            {"id": "sk-a", "name": "Skill A"},
            {"id": "sk-b", "name": "Skill B"},
            {"id": "sk-retired", "name": "Old Skill", "retired": True},
        ])
        content_map = content.load_content(self.tmp, state)
        grades = [
            grade_line(
                "g-a1",
                [question("sk-a", "met")],
                attempt="a1",
                answered="2026-12-02T12:00:00+00:00",
                ts="2026-12-02T12:00:00+00:00",
            ),
            grade_line(
                "g-a2",
                [question("sk-a", "met")],
                attempt="a2",
                answered="2026-12-05T12:00:00+00:00",
                ts="2026-12-05T12:00:00+00:00",
            ),
            grade_line(
                "g-b1",
                [question("sk-b", "met")],
                attempt="b1",
                answered="2026-12-02T12:00:00+00:00",
                ts="2026-12-02T12:00:00+00:00",
            ),
            grade_line(
                "g-b2",
                [question("sk-b", "met")],
                attempt="b2",
                answered="2026-12-05T12:00:00+00:00",
                ts="2026-12-05T12:00:00+00:00",
            ),
        ]
        entries = [{"kind": "skip", "topic": "alpha", "skill": "sk-a"}]
        projection = progress.project(state, content_map, entries, grades, NOW)
        skills = projection["topics"]["alpha"]["skills"]
        self.assertNotIn("sk-retired", skills)
        self.assertTrue(skills["sk-a"]["skipped"])
        self.assertIsNotNone(skills["sk-a"]["due"])
        self.assertFalse(skills["sk-b"]["skipped"])
        self.assertIsNotNone(skills["sk-b"]["due"])
        got = progress.fading_soon(state, projection, NOW)
        self.assertEqual(len(got), 1)
        self.assertEqual(got[0]["topic"], "alpha")
        self.assertEqual(got[0]["skill"], "sk-b")
        self.assertEqual(got[0]["name"], "Skill B")
        self.assertEqual(got[0]["due"], "2026-12-08")
        self.assertEqual(got[0]["days_until_due"], -1)

    def test_13_api_state_and_http_expose_derived_but_progress_json_does_not(self):
        now = datetime.now().astimezone()
        stamp = now.isoformat(timespec="seconds")
        topic = self.api_topic(skills=[{"id": "sk-a", "name": "Skill A"}])
        self.write_vault(
            topic_state([topic]),
            grades=[
                grade_line(
                    "g1",
                    [question("sk-a", "met")],
                    answered=stamp,
                    ts=stamp,
                )
            ],
            blocks=[{"ts": stamp, "minutes": 25}],
        )
        api = state_view.api_state(Vault(self.root, 4800), "test")
        self.assertIn("fading_soon", api["derived"])
        self.assertIn("weekly", api["derived"])
        fading = [{
            "topic": "alpha",
            "skill": "sk-a",
            "name": "Skill A",
            "due": (now.date() + timedelta(days=3)).isoformat(),
            "days_until_due": 3,
        }]
        self.assertEqual(api["derived"]["fading_soon"], fading)
        self.assertEqual(
            api["derived"]["weekly"],
            {"proved": 1, "needs_look": 0, "graded": 1, "focus_minutes": 25},
        )
        progress_path = os.path.join(self.root, "_system", "progress.json")
        with open(progress_path, encoding="utf-8") as fh:
            stored = json.load(fh)
        self.assertNotIn("fading_soon", stored)
        self.assertNotIn("weekly", stored)
        port = free_port()
        httpd = server.make_server(self.root, port)
        threading.Thread(target=httpd.serve_forever, daemon=True).start()

        def stop_server():
            httpd.shutdown()
            httpd.server_close()

        self.addCleanup(stop_server)
        code, data, _ = http_request(port, "GET", "/api/state")
        self.assertEqual(code, 200)
        self.assertIn("fading_soon", data["derived"])
        self.assertIn("weekly", data["derived"])
        self.assertEqual(data["derived"]["fading_soon"], fading)
        self.assertEqual(
            data["derived"]["weekly"],
            {"proved": 1, "needs_look": 0, "graded": 1, "focus_minutes": 25},
        )
        with open(progress_path, encoding="utf-8") as fh:
            stored = json.load(fh)
        self.assertNotIn("fading_soon", stored)
        self.assertNotIn("weekly", stored)

    def test_13_api_state_fading_soon_lists_proven_due_skill(self):
        now = datetime.now().astimezone()
        stamp = now.isoformat(timespec="seconds")
        old = (now - timedelta(days=3)).isoformat(timespec="seconds")
        topic = self.api_topic(skills=[{"id": "sk-a", "name": "Skill A"}])
        self.write_vault(
            topic_state([topic]),
            grades=[
                grade_line(
                    "g1",
                    [question("sk-a", "met")],
                    attempt="a1",
                    answered=old,
                    ts=old,
                ),
                grade_line(
                    "g2",
                    [question("sk-a", "met")],
                    attempt="a2",
                    answered=stamp,
                    ts=stamp,
                ),
            ],
        )
        api = state_view.api_state(Vault(self.root, 4800), "test")
        got = api["derived"]["fading_soon"]
        self.assertEqual(len(got), 1)
        item = got[0]
        self.assertEqual(
            set(item),
            {"topic", "skill", "name", "due", "days_until_due"},
        )
        self.assertEqual(item["topic"], "alpha")
        self.assertEqual(item["skill"], "sk-a")
        self.assertEqual(item["name"], "Skill A")
        today = datetime.now().astimezone().date()
        self.assertEqual(
            item["days_until_due"],
            (date.fromisoformat(item["due"]) - today).days,
        )
        self.assertLessEqual(item["days_until_due"], 7)

    def test_13_author_started_numeric_while_busy_and_null_when_idle(self):
        self.write_vault(topic_state([]))
        log = os.path.join(self.tmp, "claude.jsonl")
        keys = (
            "EDU4SELF_CLAUDE",
            "FAKE_CLAUDE_SLEEP",
            "FAKE_CLAUDE_LOG",
            "EDU4SELF_NO_UPDATE_CHECK",
            "EDU4SELF_CODEX",
            "EDU4SELF_GEMINI",
            "EDU4SELF_LLM_CONFIG",
        )
        saved = {key: os.environ.get(key) for key in keys}
        os.environ.update({
            "EDU4SELF_CLAUDE": FAKE_CLAUDE,
            "FAKE_CLAUDE_SLEEP": "1.5",
            "FAKE_CLAUDE_LOG": log,
            "EDU4SELF_NO_UPDATE_CHECK": "1",
            "EDU4SELF_CODEX": os.path.join(self.tmp, "no-codex"),
            "EDU4SELF_GEMINI": os.path.join(self.tmp, "no-gemini"),
            "EDU4SELF_LLM_CONFIG": os.path.join(self.tmp, "no-llm.json"),
        })

        def restore_env():
            for key, value in saved.items():
                if value is None:
                    os.environ.pop(key, None)
                else:
                    os.environ[key] = value

        self.addCleanup(restore_env)
        old_login = dict(llm.LOGIN)
        llm.LOGIN.update(cmd=None, at=0.0, logged_in=None)
        self.addCleanup(lambda: llm.LOGIN.update(old_login))
        llm.RUN.update(
            proc=None,
            busy=False,
            kind=None,
            session=None,
            events=[],
            started=None,
        )
        port = free_port()
        httpd = server.make_server(self.root, port)
        threading.Thread(target=httpd.serve_forever, daemon=True).start()

        def stop_server():
            if llm.RUN.get("proc") is not None:
                llm.author_stop()
            httpd.shutdown()
            httpd.server_close()

        self.addCleanup(stop_server)
        code, idle, _ = http_request(port, "GET", "/api/author")
        self.assertEqual(code, 200)
        self.assertIs(idle["busy"], False)
        self.assertIn("started", idle)
        self.assertIsNone(idle["started"])
        direct_idle = llm.author_status()
        self.assertIn("started", direct_idle)
        self.assertIsNone(direct_idle["started"])
        code, started, _ = http_request(
            port,
            "POST",
            "/api/author",
            {"kind": "chat", "text": "hello"},
        )
        self.assertEqual(code, 202, started)
        code, busy, _ = http_request(port, "GET", "/api/author")
        self.assertEqual(code, 200)
        self.assertIs(busy["busy"], True)
        self.assertIn("started", busy)
        self.assertIsInstance(busy["started"], (int, float))
        self.assertNotIsInstance(busy["started"], bool)
        current = time.time()
        self.assertLess(busy["started"], current + 5)
        self.assertGreater(busy["started"], current - 120)
        direct_busy = llm.author_status()
        self.assertIs(direct_busy["busy"], True)
        self.assertIsInstance(direct_busy["started"], (int, float))
        self.assertNotIsInstance(direct_busy["started"], bool)
        deadline = time.time() + 30
        while time.time() < deadline:
            code, idle, _ = http_request(port, "GET", "/api/author")
            if idle.get("busy") is False:
                break
            time.sleep(0.05)
        else:
            self.fail("author run never finished")
        self.assertIs(idle["busy"], False)
        self.assertIsNone(idle["started"])
        self.assertIsNone(llm.author_status()["started"])


if __name__ == "__main__":
    unittest.main()
