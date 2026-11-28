import http.client
import json
import os
import re
import shutil
import socket
import subprocess
import sys
import tempfile
import time
import unittest
from datetime import datetime, timedelta

HERE = os.path.dirname(os.path.abspath(__file__))
ENGINE = os.path.dirname(HERE)
APP = os.path.join(ENGINE, "app")
CLI = os.path.join(ENGINE, "edu4self")
VALIDATE_SCRIPT = os.path.join(APP, "validate_state.py")
PINNED_NOW = "2026-06-05T12:00:00+00:00"
NOW = datetime(2026, 11, 6, 20, 0).astimezone()

if APP not in sys.path:
    sys.path.insert(0, APP)

import evidence  # noqa: E402
import progress  # noqa: E402
import server  # noqa: E402


def iso(days_ago, hour=12):
    return (NOW - timedelta(days=days_ago)).replace(hour=hour).isoformat(timespec="seconds")


def write_text(path, text):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w", encoding="utf-8") as fh:
        fh.write(text)


def read_text(path):
    with open(path, encoding="utf-8") as fh:
        return fh.read()


def read_bytes(path):
    with open(path, "rb") as fh:
        return fh.read()


def write_json(path, data):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w", encoding="utf-8") as fh:
        json.dump(data, fh, indent=1)


def read_json(path):
    with open(path, encoding="utf-8") as fh:
        return json.load(fh)


def write_jsonl(path, entries):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    lines = [entry if isinstance(entry, str) else json.dumps(entry) for entry in entries]
    with open(path, "w", encoding="utf-8") as fh:
        fh.write("\n".join(lines) + ("\n" if lines else ""))


def read_jsonl(path):
    with open(path, encoding="utf-8") as fh:
        return [json.loads(line) for line in fh if line.strip()]


def snapshot_vault(root):
    snap = {}
    for dirpath, dirnames, filenames in os.walk(root):
        dirnames.sort()
        for fn in sorted(filenames):
            full = os.path.join(dirpath, fn)
            rel = os.path.relpath(full, root)
            with open(full, "rb") as fh:
                snap[rel] = fh.read()
    return snap


def free_port():
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        return sock.getsockname()[1]


def make_key(task_id, sections):
    parts = [f"# Answer key: {task_id}\n"]
    for idx, (skill, point_ids) in enumerate(sections, start=1):
        pts = "".join(f"- {pid}. Required point {pid}.\n" for pid in point_ids)
        parts.append(
            f"\n## {idx}. Question {idx}\n\n"
            f"Skill: {skill}\n\n"
            f"Required:\n"
            f"{pts}"
        )
    return "".join(parts)


def make_task(topic_id, task_id, kind="lesson", status="todo", num_fields=1, locked=False, with_submit=True):
    task = {
        "id": task_id,
        "kind": kind,
        "status": "locked" if locked else status,
        "label": task_id,
        "title": f"Title {task_id}",
        "why": f"Why {task_id}",
    }
    if locked:
        task["unlock"] = "Locked until ready."
    else:
        task["href"] = f"/vault/{topic_id}/{task_id}.md"
        task["effort"] = "10 min"
        if with_submit:
            task["submit"] = {
                "type": "answers",
                "intro": "Answer from memory.",
                "fields": [f"{i}. Prompt {i}" for i in range(1, num_fields + 1)],
            }
    return task


def write_task_page(vault, topic_id, task_id):
    write_text(os.path.join(vault, topic_id, f"{task_id}.md"), f"# {task_id}\n\nExercise content.\n")


def make_graph(topic_id):
    return {
        "schema": 1,
        "topic": topic_id,
        "version": 1,
        "regions": [
            {"code": "A", "name": "Core"},
            {"code": "B", "name": "Applied"},
        ],
        "skills": [
            {
                "id": "skill-alpha",
                "name": "Alpha",
                "region": "A",
                "can": "Demonstrate alpha.",
                "requires": [],
            },
            {
                "id": "skill-beta",
                "name": "Beta",
                "region": "B",
                "can": "Demonstrate beta.",
                "requires": ["skill-alpha"],
            },
        ],
        "changes": [{"version": 1, "date": "2026-06-01", "why": "Initial."}],
    }


def make_topic(topic_id, queue, regions=None, history=None):
    topic = {
        "id": topic_id,
        "title": f"Topic {topic_id}",
        "tagline": f"Tagline for {topic_id}",
        "path": topic_id,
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
        "queue": queue,
    }
    if regions is not None:
        topic["regions"] = regions
    if history is not None:
        topic["history"] = history
    return topic


def make_state(topics, schema=2, processed_inbox=None):
    state = {
        "schema": schema,
        "updated": "2026-06-01T09:00:00+00:00",
        "learner": "Kim",
        "pace": {"hours_per_step": 2},
        "coach": {
            "date": "2026-06-01",
            "headline": "Welcome.",
            "body": "Start with the first task.",
            "voices": [{"voice": "logic", "text": "Begin."}],
        },
        "topics": topics,
        "linked_topics": [],
    }
    if processed_inbox is not None:
        state["processed_inbox"] = list(processed_inbox)
    return state


def make_inbox_entry(
    entry_id,
    topic="spanish",
    task="sp-01",
    kind="answers",
    ts="2026-06-01T10:00:00+00:00",
    honor=True,
    fields=None,
    note="",
    ref=None,
    confidence=None,
):
    entry = {
        "id": entry_id,
        "ts": ts,
        "topic": topic,
        "task": task,
        "kind": kind,
        "honor": honor,
        "fields": fields if fields is not None else {"1. Prompt 1": "My answer"},
        "note": note,
        "title": "",
    }
    if ref is not None:
        entry["ref"] = ref
    if confidence is not None:
        entry["confidence"] = confidence
    return entry


def make_grade_event(
    grade_id,
    attempt,
    topic="spanish",
    task="sp-01",
    passed=True,
    ts="2026-06-02T10:00:00+00:00",
    answered=None,
    kind="answers",
    title="Graded",
    detail="Checked against key.",
    follow_up=None,
    regrade_of=None,
    follows=None,
):
    ev = {
        "type": "grade",
        "id": grade_id,
        "ts": ts,
        "answered": answered or ts,
        "attempt": attempt,
        "topic": topic,
        "task": task,
        "kind": kind,
        "title": title,
        "detail": detail,
        "passed": passed,
        "questions": [],
    }
    if follow_up is not None:
        ev["follow_up"] = follow_up
    if regrade_of is not None:
        ev["regrade_of"] = regrade_of
    if follows is not None:
        ev["follows"] = follows
    return ev


class Step7TestBase(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.class_tmp = tempfile.mkdtemp(prefix="edu4self-step7-base-")
        cls.base_env = dict(
            os.environ,
            EDU4SELF_CONFIG_HOME=os.path.join(cls.class_tmp, "cfg"),
            HOME=cls.class_tmp,
            CLAUDE_CONFIG_DIR=os.path.join(cls.class_tmp, "claude"),
            EDU4SELF_NO_UPDATE_CHECK="1",
            EDU4SELF_REMINDERS="0",
        )
        cls.base_env.pop("EDU4SELF_PORT", None)
        cls.base_env.pop("EDU4SELF_VAULT", None)
        cls.base_vault = os.path.join(cls.class_tmp, "base-vault")
        res = subprocess.run(
            [sys.executable, CLI, "init", cls.base_vault, "--name", "Kim", "--port", "4800"],
            env=cls.base_env,
            stdin=subprocess.DEVNULL,
            timeout=60,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            encoding="utf-8",
        )
        if res.returncode != 0:
            shutil.rmtree(cls.class_tmp, ignore_errors=True)
            raise RuntimeError(res.stdout + res.stderr)

    @classmethod
    def tearDownClass(cls):
        shutil.rmtree(cls.class_tmp, ignore_errors=True)

    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="edu4self-step7-")
        self.env = dict(
            os.environ,
            EDU4SELF_CONFIG_HOME=os.path.join(self.tmp, "cfg"),
            HOME=self.tmp,
            CLAUDE_CONFIG_DIR=os.path.join(self.tmp, "claude"),
            EDU4SELF_NO_UPDATE_CHECK="1",
            EDU4SELF_REMINDERS="0",
        )
        self.env.pop("EDU4SELF_PORT", None)
        self.env.pop("EDU4SELF_VAULT", None)
        self.servers = []

    def tearDown(self):
        for proc in self.servers:
            self.stop_server(proc)
        shutil.rmtree(self.tmp, ignore_errors=True)

    def stop_server(self, proc):
        if proc.poll() is None:
            proc.terminate()
            try:
                proc.wait(timeout=5)
            except subprocess.TimeoutExpired:
                proc.kill()
                proc.wait(timeout=5)
        out = proc.stdout.read() if proc.stdout is not None and not proc.stdout.closed else ""
        err = proc.stderr.read() if proc.stderr is not None and not proc.stderr.closed else ""
        for stream in (proc.stdout, proc.stderr):
            if stream is not None and not stream.closed:
                stream.close()
        return out, err

    def start_server(self, vault, extra_env=None):
        port = free_port()
        env = dict(self.env)
        if extra_env:
            env.update(extra_env)
        proc = subprocess.Popen(
            [sys.executable, CLI, "serve", "--vault", vault, "--port", str(port)],
            env=env,
            stdin=subprocess.DEVNULL,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            encoding="utf-8",
        )
        self.servers.append(proc)
        deadline = time.time() + 10.0
        while time.time() < deadline:
            if proc.poll() is not None:
                out, err = proc.communicate()
                self.fail(f"server exited early ({proc.returncode}): {out} {err}")
            try:
                with socket.create_connection(("127.0.0.1", port), timeout=0.2):
                    return port, proc
            except OSError:
                time.sleep(0.05)
        self.fail("server did not start listening in time")

    def http_req(self, port, method, path, body=None):
        conn = http.client.HTTPConnection("127.0.0.1", port, timeout=10)
        headers = {"Host": f"127.0.0.1:{port}"}
        raw = None
        if body is not None:
            raw = json.dumps(body).encode("utf-8")
            headers["Content-Type"] = "application/json"
        conn.request(method, path, body=raw, headers=headers)
        resp = conn.getresponse()
        data = resp.read()
        conn.close()
        try:
            parsed = json.loads(data)
        except ValueError:
            parsed = data
        return resp.status, parsed

    def run_cli(self, *args):
        return subprocess.run(
            [sys.executable, CLI, *args],
            env=self.env,
            stdin=subprocess.DEVNULL,
            timeout=60,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            encoding="utf-8",
        )

    def run_check(self, vault):
        res = self.run_cli("check", "--vault", vault)
        return res.returncode, res.stdout + res.stderr

    def fresh_init_vault(self, name="fresh-vault"):
        vault = os.path.join(self.tmp, name)
        shutil.copytree(self.base_vault, vault)
        return vault

    def build_schema1_fixture(self, name="schema1-fixture"):
        vault = os.path.join(self.tmp, name)
        shutil.copytree(self.base_vault, vault)
        for rel in ("how-learning-works", os.path.join("_system", "keys", "how-learning-works")):
            target = os.path.join(vault, rel)
            if os.path.exists(target):
                shutil.rmtree(target)
        for fn in ("inbox.jsonl", "grades.jsonl", "progress.json"):
            path = os.path.join(vault, "_system", fn)
            if os.path.exists(path):
                os.remove(path)
        for folder in ("grading", "backup"):
            target = os.path.join(vault, "_system", folder)
            if os.path.exists(target):
                shutil.rmtree(target)

        spanish = make_topic(
            "spanish",
            queue=[
                make_task("spanish", "sp-01", status="done", num_fields=2),
                make_task("spanish", "sp-02", status="todo", num_fields=1),
                make_task("spanish", "sp-locked", kind="checkpoint", locked=True),
            ],
            regions=[
                {"code": "A", "name": "Core", "level": 2, "note": "Solid basics."},
                {"code": "B", "name": "Applied", "level": 1, "note": "Started."},
            ],
            history=[
                {
                    "date": "2026-06-02",
                    "kind": "lesson",
                    "title": "Completed sp-01",
                    "detail": "Answered both prompts.",
                    "evidence": True,
                    "inbox": "in-1",
                },
                {
                    "date": "2026-06-01",
                    "kind": "setup",
                    "title": "Spanish created",
                    "detail": "Ready to start.",
                    "evidence": False,
                },
            ],
        )
        rust = make_topic(
            "rust",
            queue=[
                make_task("rust", "rs-01", status="done", num_fields=1),
                make_task("rust", "rs-02", status="todo", num_fields=1),
            ],
            regions=[
                {"code": "R1", "name": "Ownership", "level": 1, "note": "Intro done."},
            ],
            history=[
                {
                    "date": "2026-06-01",
                    "kind": "setup",
                    "title": "Rust created",
                    "detail": "Initial plan.",
                    "evidence": False,
                },
            ],
        )
        state = make_state([spanish, rust], schema=1, processed_inbox=["in-1", "in-ack"])
        write_json(os.path.join(vault, "_system", "state.json"), state)

        write_json(os.path.join(vault, "spanish", "graph.json"), make_graph("spanish"))
        write_task_page(vault, "spanish", "sp-01")
        write_task_page(vault, "spanish", "sp-02")
        write_text(
            os.path.join(vault, "_system", "keys", "spanish", "sp-01.md"),
            make_key("sp-01", [("skill-alpha", ["1a", "1b"]), ("none", ["2a"])]),
        )
        write_text(
            os.path.join(vault, "_system", "keys", "spanish", "sp-02.md"),
            make_key("sp-02", [("skill-beta", ["1a"])]),
        )
        write_task_page(vault, "rust", "rs-01")
        write_task_page(vault, "rust", "rs-02")

        inbox = [
            make_inbox_entry(
                "in-1",
                topic="spanish",
                task="sp-01",
                kind="answers",
                ts="2026-06-02T10:00:00+00:00",
                honor=True,
                fields={"1. Prompt 1": "Alpha", "2. Prompt 2": "Extra"},
            ),
            make_inbox_entry(
                "in-ack",
                topic="spanish",
                task="note",
                kind="note",
                ts="2026-06-02T11:00:00+00:00",
                honor=False,
                fields={},
                note="Quick question before migration.",
            ),
        ]
        write_jsonl(os.path.join(vault, "_system", "inbox.jsonl"), inbox)
        return vault

    def build_schema2_vault(self, name="schema2-vault"):
        vault = os.path.join(self.tmp, name)
        shutil.copytree(self.base_vault, vault)
        for rel in ("how-learning-works", os.path.join("_system", "keys", "how-learning-works")):
            target = os.path.join(vault, rel)
            if os.path.exists(target):
                shutil.rmtree(target)
        for fn in ("inbox.jsonl", "grades.jsonl", "progress.json"):
            path = os.path.join(vault, "_system", fn)
            if os.path.exists(path):
                os.remove(path)
        for folder in ("grading", "backup"):
            target = os.path.join(vault, "_system", folder)
            if os.path.exists(target):
                shutil.rmtree(target)

        spanish = make_topic(
            "spanish",
            queue=[
                make_task("spanish", "sp-01", status="todo", num_fields=2, with_submit=True),
                make_task("spanish", "sp-read", kind="reading", status="todo", with_submit=False),
            ],
        )
        write_json(os.path.join(vault, "_system", "state.json"), make_state([spanish], schema=2))
        write_json(os.path.join(vault, "spanish", "graph.json"), make_graph("spanish"))
        write_task_page(vault, "spanish", "sp-01")
        write_task_page(vault, "spanish", "sp-read")
        write_text(
            os.path.join(vault, "_system", "keys", "spanish", "sp-01.md"),
            make_key("sp-01", [("skill-alpha", ["1a", "1b"]), ("none", ["2a"])]),
        )
        return vault


class OverruleRemovedTest(Step7TestBase):
    def test_cli_check_overrule_exits_2_as_unrecognized(self):
        vault = self.fresh_init_vault(name="overrule-cli")
        state_path = os.path.join(vault, "_system", "state.json")
        before = read_bytes(state_path)

        res = self.run_cli("check", "--overrule", "--vault", vault)
        self.assertEqual(res.returncode, 2, res.stdout + res.stderr)
        self.assertIn("--overrule", res.stdout + res.stderr)
        self.assertEqual(read_bytes(state_path), before)

    def test_validate_state_overrule_exits_nonzero_and_never_modifies_state(self):
        for label, builder in (("schema2", self.build_schema2_vault), ("schema1", self.build_schema1_fixture)):
            with self.subTest(vault=label):
                vault = builder(name=f"overrule-script-{label}")
                state_path = os.path.join(vault, "_system", "state.json")
                before = read_bytes(state_path)

                res = subprocess.run(
                    [sys.executable, VALIDATE_SCRIPT, vault, "--overrule"],
                    env=self.env,
                    stdin=subprocess.DEVNULL,
                    timeout=60,
                    stdout=subprocess.PIPE,
                    stderr=subprocess.PIPE,
                    encoding="utf-8",
                )
                self.assertNotEqual(res.returncode, 0, res.stdout + res.stderr)
                self.assertEqual(read_bytes(state_path), before)


class Schema2OnlyValidationTest(Step7TestBase):
    def test_schema1_state_fails_check_requiring_schema_2(self):
        vault = self.build_schema1_fixture(name="check-s1")
        state_path = os.path.join(vault, "_system", "state.json")
        st = read_json(state_path)
        st["topics"][0]["history"] = [
            {
                "date": "2026-06-01",
                "kind": "setup",
                "title": "Spanish created",
                "detail": "Ready to start.",
                "evidence": False,
            }
        ]
        write_json(state_path, st)

        rc, out = self.run_check(vault)
        self.assertEqual(rc, 1, out)
        self.assertRegex(out, re.compile(r"schema.*2", re.IGNORECASE))

        res = subprocess.run(
            [sys.executable, VALIDATE_SCRIPT, vault],
            env=self.env,
            stdin=subprocess.DEVNULL,
            timeout=60,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            encoding="utf-8",
        )
        self.assertEqual(res.returncode, 1, res.stdout + res.stderr)
        self.assertRegex(res.stdout + res.stderr, re.compile(r"schema.*2", re.IGNORECASE))

    def test_schema2_forbidden_fields_fail_check_naming_grading_dir(self):
        cases = (
            ("processed_inbox", lambda st: st.__setitem__("processed_inbox", [])),
            ("history", lambda st: st["topics"][0].__setitem__("history", [])),
            ("regions", lambda st: st["topics"][0].__setitem__("regions", [])),
        )
        for field, mutate in cases:
            with self.subTest(field=field):
                vault = self.build_schema2_vault(name=f"check-s2-{field}")
                rc_ok, out_ok = self.run_check(vault)
                self.assertEqual(rc_ok, 0, out_ok)

                state_path = os.path.join(vault, "_system", "state.json")
                state = read_json(state_path)
                mutate(state)
                write_json(state_path, state)

                rc, out = self.run_check(vault)
                self.assertEqual(rc, 1, out)
                self.assertIn("_system/grading/", out)

    def test_schema2_done_status_rejected_on_submit_task_allowed_without_submit(self):
        vault = self.build_schema2_vault(name="check-s2-done")
        state_path = os.path.join(vault, "_system", "state.json")

        state = read_json(state_path)
        next(t for t in state["topics"][0]["queue"] if t["id"] == "sp-read")["status"] = "done"
        write_json(state_path, state)
        rc_reading, out_reading = self.run_check(vault)
        self.assertEqual(rc_reading, 0, out_reading)

        next(t for t in state["topics"][0]["queue"] if t["id"] == "sp-01")["status"] = "done"
        write_json(state_path, state)
        rc_submit, out_submit = self.run_check(vault)
        self.assertEqual(rc_submit, 1, out_submit)

    def test_fresh_init_vault_passes_check(self):
        vault = self.fresh_init_vault(name="check-fresh")
        rc, out = self.run_check(vault)
        self.assertEqual(rc, 0, out)


class RuntimeSchema1RemovalTest(Step7TestBase):
    def test_serve_migrates_schema1_fixture_before_first_state(self):
        vault = self.build_schema1_fixture(name="serve-migrate")
        state_path = os.path.join(vault, "_system", "state.json")
        old_state = read_json(state_path)
        old_bytes = read_bytes(state_path)

        expected_titles = {t["id"]: [h["title"] for h in t["history"]] for t in old_state["topics"]}
        expected_done = {t["id"]: [q["id"] for q in t["queue"] if q["status"] == "done"] for t in old_state["topics"]}
        expected_regions = {
            t["id"]: {r["code"]: r["level"] for r in t["regions"]} for t in old_state["topics"]
        }

        port, proc = self.start_server(vault)
        code, data = self.http_req(port, "GET", "/api/state")
        self.stop_server(proc)
        self.assertEqual(code, 200, data)

        backup_dir = os.path.join(vault, "_system", "backup")
        self.assertTrue(os.path.isdir(backup_dir))
        backup_files = [os.path.join(backup_dir, fn) for fn in os.listdir(backup_dir)]
        self.assertTrue(any(read_bytes(p) == old_bytes for p in backup_files), backup_files)

        grades_events = read_jsonl(os.path.join(vault, "_system", "grades.jsonl"))
        event_types = {ev.get("type") for ev in grades_events}
        self.assertTrue({"legacy", "legacy_topic", "ack"}.issubset(event_types), event_types)

        disk_state = read_json(state_path)
        self.assertEqual(disk_state["schema"], 2)
        self.assertNotIn("processed_inbox", disk_state)
        for topic in disk_state["topics"]:
            self.assertNotIn("history", topic)
            self.assertNotIn("regions", topic)

        rc, out = self.run_check(vault)
        self.assertEqual(rc, 0, out)

        topics_view = {t["id"]: t for t in data["state"]["topics"]}
        for tid in expected_titles:
            tview = topics_view[tid]
            self.assertEqual([h["title"] for h in tview["history"]], expected_titles[tid])
            self.assertEqual([q["id"] for q in tview["queue"] if q["status"] == "done"], expected_done[tid])
            by_code = {r["code"]: r for r in tview["regions"]}
            for rcode, lvl in expected_regions[tid].items():
                self.assertEqual(by_code[rcode]["level"], lvl)
                self.assertEqual(by_code[rcode]["legacy_level"], lvl)

    def test_failed_startup_migration_returns_error_on_state_and_500_on_inbox(self):
        vault = self.build_schema1_fixture(name="serve-blocked-migrate")
        state_path = os.path.join(vault, "_system", "state.json")
        old_bytes = read_bytes(state_path)
        write_text(os.path.join(vault, "_system", "backup"), "regular file blocking backup directory")

        port, proc = self.start_server(vault)
        state_code, state_data = self.http_req(port, "GET", "/api/state")
        inbox_code, inbox_data = self.http_req(
            port,
            "POST",
            "/api/inbox",
            {
                "topic": "spanish",
                "task": "sp-02",
                "kind": "answers",
                "fields": {"1. Prompt 1": "My answer"},
                "confidence": "solid",
            },
        )
        self.stop_server(proc)

        self.assertEqual(read_bytes(state_path), old_bytes)
        self.assertIsInstance(state_data, dict, (state_code, state_data))
        self.assertIsInstance(state_data.get("error"), str, state_data)
        self.assertTrue(state_data["error"].strip(), state_data)
        serialized = json.dumps(state_data)
        self.assertNotIn("Completed sp-01", serialized)
        self.assertNotIn("Solid basics.", serialized)
        self.assertEqual(inbox_code, 500, inbox_data)

    def test_runtime_schema1_overwrite_returns_error_on_state_and_500_on_inbox(self):
        vault = self.build_schema2_vault(name="serve-live-s1-overwrite")
        port, proc = self.start_server(vault)
        ok_code, ok_data = self.http_req(port, "GET", "/api/state")
        self.assertEqual(ok_code, 200, ok_data)

        s1_topic = make_topic(
            "spanish",
            queue=[make_task("spanish", "sp-01", status="todo", num_fields=2)],
            regions=[{"code": "A", "name": "Core", "level": 3, "note": "Raw schema1 region note."}],
            history=[
                {
                    "date": "2026-06-03",
                    "kind": "lesson",
                    "title": "Raw schema1 history title",
                    "detail": "Must never be served.",
                    "evidence": True,
                }
            ],
        )
        write_json(
            os.path.join(vault, "_system", "state.json"),
            make_state([s1_topic], schema=1, processed_inbox=["stale-in"]),
        )

        state_code, state_data = self.http_req(port, "GET", "/api/state")
        inbox_code, inbox_data = self.http_req(
            port,
            "POST",
            "/api/inbox",
            {
                "topic": "spanish",
                "task": "sp-01",
                "kind": "answers",
                "fields": {"1. Prompt 1": "Answer 1", "2. Prompt 2": "Answer 2"},
                "confidence": "solid",
            },
        )
        self.stop_server(proc)

        self.assertIsInstance(state_data, dict, (state_code, state_data))
        self.assertIsInstance(state_data.get("error"), str, state_data)
        self.assertTrue(state_data["error"].strip(), state_data)
        serialized = json.dumps(state_data)
        self.assertNotIn("Raw schema1 history title", serialized)
        self.assertNotIn("Raw schema1 region note.", serialized)
        self.assertEqual(inbox_code, 500, inbox_data)

    def test_progress_view_unconditionally_builds_from_grades_and_projection(self):
        projection = {
            "topics": {
                "spanish": {
                    "regions": {
                        "A": {"name": "Core", "level": 2, "skills": ["skill-alpha"], "started": True},
                    },
                    "tasks": {
                        "sp-01": {"passed": True},
                    },
                }
            }
        }
        grades = [
            make_grade_event(
                "g-real",
                attempt="a-real",
                topic="spanish",
                task="sp-01",
                passed=True,
                title="Grade-derived title",
                detail="From grades.jsonl.",
            )
        ]

        for schema_ver in (1, 2):
            with self.subTest(schema=schema_ver):
                topic = make_topic(
                    "spanish",
                    queue=[make_task("spanish", "sp-01", status="todo", num_fields=1)],
                    regions=[{"code": "Z", "name": "Leaked Region", "level": 3, "note": "leaked"}],
                    history=[
                        {
                            "date": "2026-06-04",
                            "kind": "note",
                            "title": "Leaked raw history",
                            "detail": "Should not appear.",
                            "evidence": False,
                        }
                    ],
                )
                state = make_state([topic], schema=schema_ver, processed_inbox=["stale-id"])
                out = progress.view(state, grades, projection)

                self.assertNotIn("processed_inbox", out)
                tview = out["topics"][0]
                titles = [h["title"] for h in tview["history"]]
                self.assertEqual(titles, ["Grade-derived title"])
                self.assertNotIn("Leaked raw history", titles)
                region_codes = [r["code"] for r in tview["regions"]]
                self.assertEqual(region_codes, ["A"])
                self.assertNotIn("Z", region_codes)
                self.assertEqual(tview["queue"][0]["status"], "done")

        empty_topic = make_topic(
            "spanish",
            queue=[make_task("spanish", "sp-01", status="todo", num_fields=1)],
            regions=[{"code": "Z", "name": "Leaked Region", "level": 2, "note": "leaked"}],
            history=[
                {
                    "date": "2026-06-04",
                    "kind": "note",
                    "title": "Leaked empty history",
                    "detail": "Should not appear.",
                    "evidence": False,
                }
            ],
        )
        empty_state = make_state([empty_topic], schema=1, processed_inbox=["stale-id"])
        empty_out = progress.view(empty_state, [], {"topics": {}})
        self.assertNotIn("processed_inbox", empty_out)
        self.assertEqual(empty_out["topics"][0]["history"], [])
        self.assertEqual(empty_out["topics"][0]["regions"], [])


class PureHelpersTest(unittest.TestCase):
    def test_evidence_pending_filters_non_pending_withdrawn_and_handled_attempts(self):
        inbox = [
            make_inbox_entry("a-open", task="sp-01", kind="answers"),
            make_inbox_entry("a-graded", task="sp-01", kind="answers"),
            make_inbox_entry("a-acked", task="note", kind="note"),
            make_inbox_entry("a-legacy", task="sp-01", kind="answers"),
            make_inbox_entry("a-withdrawn", task="sp-02", kind="answers"),
            {"id": "w-1", "kind": "withdraw", "ref": "a-withdrawn", "ts": "2026-06-01T10:05:00+00:00"},
            {"id": "d-1", "kind": "dispute", "ref": "g-1", "topic": "spanish", "task": "sp-01", "note": "Why?"},
            {"id": "s-1", "kind": "skip", "topic": "spanish", "task": "sp-02", "skill": "skill-alpha"},
            make_inbox_entry("fu-open", task="sp-01", kind="follow-up", ref="a-open"),
            make_inbox_entry("rec-open", task="recall", kind="recall"),
            make_inbox_entry("note-open", task="note", kind="note"),
        ]
        grades = [
            make_grade_event("g-1", attempt="a-graded", passed=True),
            {"type": "ack", "id": "ack-1", "ts": "2026-06-02T10:00:00+00:00", "attempt": "a-acked"},
            {
                "type": "legacy",
                "id": "legacy-spanish-001",
                "ts": "2026-06-02T10:00:00+00:00",
                "topic": "spanish",
                "entry": {"date": "2026-06-01", "kind": "lesson", "title": "Old", "evidence": True, "inbox": "a-legacy"},
            },
        ]

        pending = evidence.pending(inbox, grades)
        self.assertEqual([e["id"] for e in pending], ["a-open", "fu-open", "rec-open", "note-open"])

    def test_evidence_follow_up_target_grade_legacy_errors_and_retry_after_withdraw(self):
        fu_grade = make_grade_event(
            "g-fu",
            attempt="a1",
            topic="spanish",
            task="sp-01",
            passed=False,
            follow_up={"q": "sp-01#1", "point": "1a", "text": "Why does it hold?"},
        )
        plain_grade = make_grade_event("g-plain", attempt="a2", topic="spanish", task="sp-01", passed=False)
        legacy_fu = {
            "type": "legacy",
            "id": "legacy-spanish-001",
            "ts": "2026-06-02T10:00:00+00:00",
            "topic": "spanish",
            "entry": {
                "date": "2026-06-01",
                "kind": "lesson",
                "title": "Almost",
                "detail": "One check",
                "evidence": False,
                "inbox": "a-leg",
                "follow_up": {"q": "Explain step 2.", "point": "2a"},
            },
        }
        grades = [fu_grade, plain_grade, legacy_fu]
        base_inbox = [
            make_inbox_entry("a1", topic="spanish", task="sp-01", kind="answers"),
            make_inbox_entry("a2", topic="spanish", task="sp-01", kind="answers"),
            make_inbox_entry("a-leg", topic="spanish", task="sp-01", kind="answers"),
        ]

        evidence.follow_up_target("a1", "spanish", "sp-01", grades, base_inbox)
        evidence.follow_up_target("a-leg", "spanish", "sp-01", grades, base_inbox)

        for bad_ref, topic, task in (
            (None, "spanish", "sp-01"),
            ("", "spanish", "sp-01"),
            ("missing", "spanish", "sp-01"),
            ("a2", "spanish", "sp-01"),
            ("a1", "rust", "sp-01"),
            ("a1", "spanish", "sp-02"),
            ("a-leg", "rust", "sp-01"),
            ("a-leg", "spanish", "sp-02"),
        ):
            with self.subTest(bad_ref=bad_ref, topic=topic, task=task):
                with self.assertRaises(ValueError):
                    evidence.follow_up_target(bad_ref, topic, task, grades, base_inbox)

        answered_inbox = base_inbox + [
            make_inbox_entry("f1", topic="spanish", task="sp-01", kind="follow-up", ref="a1"),
            make_inbox_entry("f-leg", topic="spanish", task="sp-01", kind="follow-up", ref="a-leg"),
        ]
        with self.assertRaises(ValueError):
            evidence.follow_up_target("a1", "spanish", "sp-01", grades, answered_inbox)
        with self.assertRaises(ValueError):
            evidence.follow_up_target("a-leg", "spanish", "sp-01", grades, answered_inbox)

        withdrawn_inbox = answered_inbox + [
            {"id": "w1", "kind": "withdraw", "ref": "f1"},
            {"id": "w-leg", "kind": "withdraw", "ref": "f-leg"},
        ]
        evidence.follow_up_target("a1", "spanish", "sp-01", grades, withdrawn_inbox)
        evidence.follow_up_target("a-leg", "spanish", "sp-01", grades, withdrawn_inbox)

    def test_progress_calibration_grades_legacy_follow_ups_and_regrades(self):
        fu = {"q": "sp-01#1", "point": "1a", "text": "Why?"}
        inbox = [
            make_inbox_entry("a-pass", confidence="solid"),
            make_inbox_entry("a-fail", confidence="solid"),
            make_inbox_entry("a-unrated"),
            make_inbox_entry("a-ungraded", confidence="guessed"),
            make_inbox_entry("a-leg-pass", confidence="shaky"),
            make_inbox_entry("a-leg-fail", confidence="guessed"),
            make_inbox_entry("a-fu-pass", confidence="solid"),
            make_inbox_entry("f-pass", kind="follow-up", ref="a-fu-pass"),
            make_inbox_entry("a-fu-fail", confidence="shaky"),
            make_inbox_entry("f-fail", kind="follow-up", ref="a-fu-fail"),
            make_inbox_entry("a-fu-open", confidence="guessed"),
            make_inbox_entry("a-regrade-up", confidence="guessed"),
            make_inbox_entry("a-regrade-down", confidence="shaky"),
        ]
        grades = [
            make_grade_event("g1", attempt="a-pass", passed=True),
            make_grade_event("g2", attempt="a-fail", passed=False),
            make_grade_event("g3", attempt="a-unrated", passed=True),
            {
                "type": "legacy",
                "id": "legacy-spanish-001",
                "ts": "2026-06-01T10:00:00+00:00",
                "topic": "spanish",
                "entry": {"date": "2026-06-01", "evidence": True, "inbox": "a-leg-pass"},
            },
            {
                "type": "legacy",
                "id": "legacy-spanish-002",
                "ts": "2026-06-01T10:00:00+00:00",
                "topic": "spanish",
                "entry": {"date": "2026-06-01", "evidence": False, "inbox": "a-leg-fail"},
            },
            make_grade_event("g-fu1", attempt="a-fu-pass", passed=False, follow_up=fu),
            make_grade_event("g-fu1-reply", attempt="f-pass", kind="follow-up", passed=True, follows="g-fu1"),
            make_grade_event("g-fu2", attempt="a-fu-fail", passed=False, follow_up=fu),
            make_grade_event("g-fu2-reply", attempt="f-fail", kind="follow-up", passed=False, follows="g-fu2"),
            make_grade_event("g-fu3", attempt="a-fu-open", passed=False, follow_up=fu),
            make_grade_event("g-old-up", attempt="a-regrade-up", passed=False, ts="2026-06-02T10:00:00+00:00"),
            make_grade_event(
                "g-new-up",
                attempt="a-regrade-up",
                passed=True,
                ts="2026-06-03T10:00:00+00:00",
                regrade_of="g-old-up",
            ),
            make_grade_event("g-old-down", attempt="a-regrade-down", passed=True, ts="2026-06-02T10:00:00+00:00"),
            make_grade_event(
                "g-new-down",
                attempt="a-regrade-down",
                passed=False,
                ts="2026-06-03T10:00:00+00:00",
                regrade_of="g-old-down",
            ),
        ]

        cal = progress.calibration(inbox, grades)
        self.assertEqual(cal["solid"], {"n": 3, "passed": 2})
        self.assertEqual(cal["shaky"], {"n": 3, "passed": 1})
        self.assertEqual(cal["guessed"], {"n": 2, "passed": 1})
        self.assertEqual(cal["rated"], 8)

    def _recall_state(self, *questions):
        return {
            "schema": 2,
            "recall": list(questions),
            "topics": [
                {
                    "id": "spanish",
                    "queue": [
                        {"id": "a", "status": "done"},
                        {"id": "b", "status": "done"},
                        {"id": "c", "status": "done"},
                        {"id": "open", "status": "todo"},
                    ],
                }
            ],
        }

    def _rq(self, qid, task, **extra):
        item = {"id": qid, "q": f"What does {qid} do?", "from": task}
        item.update(extra)
        return item

    def test_progress_pick_recall_normal_day_ordering_withdrawn_and_calculator(self):
        st = self._recall_state(
            self._rq("q1", "a", calculator=True),
            self._rq("q2", "b", calculator="yes"),
            self._rq("q3", "c"),
            self._rq("q4", "open"),
        )
        inbox = [
            make_inbox_entry("s-a", task="a", ts=iso(10)),
            make_inbox_entry("s-b", task="b", ts=iso(10)),
            make_inbox_entry("s-c", task="c", ts=iso(10)),
            {"id": "r1", "ts": iso(5), "kind": "recall", "recall": ["q2"]},
            {"id": "r2", "ts": iso(2), "kind": "recall", "recall": ["q1"]},
            {"id": "r3", "ts": iso(1), "kind": "recall", "recall": ["q3"]},
            {"id": "w3", "ts": iso(1), "kind": "withdraw", "ref": "r3"},
            {"id": "n1", "ts": iso(1), "kind": "note"},
        ]
        grades = [
            make_grade_event("g-a", attempt="s-a", task="a", passed=True, ts=iso(10), answered=iso(10)),
            make_grade_event("g-b", attempt="s-b", task="b", passed=True, ts=iso(10), answered=iso(10)),
            make_grade_event("g-c", attempt="s-c", task="c", passed=True, ts=iso(10), answered=iso(10)),
        ]

        picked = progress.pick_recall(st, inbox, [], grades, NOW)
        self.assertFalse(picked["comeback"])
        self.assertFalse(picked["sent_today"])
        self.assertIn("days_away", picked)
        self.assertEqual([x["id"] for x in picked["questions"]], ["q3", "q2", "q1"])
        by_id = {x["id"]: x for x in picked["questions"]}
        self.assertIs(by_id["q1"].get("calculator"), True)
        self.assertIsNone(by_id["q2"].get("calculator"))

        sent_today = progress.pick_recall(
            st,
            inbox + [{"id": "rt", "ts": iso(0, hour=9), "kind": "recall", "recall": ["q3"]}],
            [],
            grades,
            NOW,
        )
        self.assertTrue(sent_today["sent_today"])

    def test_progress_pick_recall_min_age_and_comeback_from_grades(self):
        st = self._recall_state(self._rq("q1", "a"))

        recent_inbox = [make_inbox_entry("s-a", task="a", ts=(NOW - timedelta(days=2, hours=23)).isoformat(timespec="seconds"))]
        recent_grades = [
            make_grade_event(
                "g-a",
                attempt="s-a",
                task="a",
                passed=True,
                ts=(NOW - timedelta(days=2, hours=23)).isoformat(timespec="seconds"),
                answered=(NOW - timedelta(days=2, hours=23)).isoformat(timespec="seconds"),
            )
        ]
        self.assertEqual(progress.pick_recall(st, recent_inbox, [], recent_grades, NOW)["questions"], [])

        three_days_ts = (NOW - timedelta(days=3)).isoformat(timespec="seconds")
        due_inbox = [make_inbox_entry("s-a", task="a", ts=three_days_ts)]
        due_grades = [
            make_grade_event("g-a", attempt="s-a", task="a", passed=True, ts=three_days_ts, answered=three_days_ts)
        ]
        self.assertEqual([x["id"] for x in progress.pick_recall(st, due_inbox, [], due_grades, NOW)["questions"]], ["q1"])

        late_grade_inbox = [make_inbox_entry("s-a", task="a", ts=iso(10))]
        late_grades = [
            make_grade_event("g-a", attempt="s-a", task="a", passed=True, ts=iso(1), answered=iso(10))
        ]
        self.assertEqual(progress.pick_recall(st, late_grade_inbox, [], late_grades, NOW)["questions"], [])

        st_comeback = self._recall_state(
            self._rq("q-open", "open"),
            self._rq("q-a", "a"),
            self._rq("q-b", "b"),
            self._rq("q-c", "c"),
        )
        cb_inbox = [
            make_inbox_entry("s-a", task="a", ts=iso(20)),
            make_inbox_entry("s-c", task="c", ts=iso(9)),
            make_inbox_entry("s-b", task="b", ts=iso(4)),
            {"id": "r-old", "ts": iso(30), "kind": "recall", "recall": ["q-b"]},
        ]
        cb_grades = [
            make_grade_event("g-a", attempt="s-a", task="a", passed=True, ts=iso(20), answered=iso(20)),
            make_grade_event("g-c", attempt="s-c", task="c", passed=True, ts=iso(9), answered=iso(9)),
            make_grade_event("g-b", attempt="s-b", task="b", passed=True, ts=iso(4), answered=iso(4)),
        ]
        cb = progress.pick_recall(st_comeback, cb_inbox, [], cb_grades, NOW)
        self.assertTrue(cb["comeback"])
        self.assertEqual(cb["days_away"], 4)
        self.assertEqual([x["id"] for x in cb["questions"]], ["q-b", "q-c", "q-a"])

        self.assertFalse(progress.pick_recall(st, [], [{"ts": iso(2), "minutes": 25}], [], NOW)["comeback"])
        self.assertTrue(progress.pick_recall(st, [], [{"ts": iso(3), "minutes": 25}], [], NOW)["comeback"])

    def test_server_no_longer_defines_moved_helpers(self):
        for name in (
            "pending_entries",
            "follow_up_ref",
            "recall_passed_at",
            "recall_due",
            "pick_recall",
            "calibration",
        ):
            with self.subTest(name=name):
                self.assertFalse(hasattr(server, name), f"server.{name} should be removed")


class CompareLegacyGradesOnlyTest(Step7TestBase):
    def test_compare_legacy_on_migrated_vault_prints_old_levels_without_modifying_vault(self):
        vault = self.build_schema1_fixture(name="cmp-migrated")
        mig = self.run_cli("migrate", "--vault", vault, "--now", PINNED_NOW)
        self.assertEqual(mig.returncode, 0, mig.stdout + mig.stderr)

        snap_before = snapshot_vault(vault)
        res = self.run_cli("progress", "--compare-legacy", "--vault", vault, "--now", PINNED_NOW)
        self.assertEqual(res.returncode, 0, res.stdout + res.stderr)
        self.assertEqual(snapshot_vault(vault), snap_before)

        out = res.stdout
        self.assertIn("spanish A Core: old 2 -> now 0", out)
        self.assertIn("spanish B Applied: old 1 -> now 0", out)
        self.assertIn("rust R1 Ownership: old 1 -> now unlinked", out)

    def test_compare_legacy_on_unmigrated_schema1_vault_ignores_state_json_regions(self):
        vault = self.build_schema1_fixture(name="cmp-unmigrated")
        snap_before = snapshot_vault(vault)

        res = self.run_cli("progress", "--compare-legacy", "--vault", vault, "--now", PINNED_NOW)
        self.assertEqual(res.returncode, 0, res.stdout + res.stderr)
        self.assertEqual(snapshot_vault(vault), snap_before)

        out = res.stdout
        self.assertNotIn("old 2", out)
        self.assertNotIn("old 1", out)


class StaticStructuralChecksTest(unittest.TestCase):
    def test_e2e_harness_does_not_export_legacy(self):
        harness_path = os.path.join(ENGINE, "tests", "e2e", "harness.js")
        text = read_text(harness_path)
        self.assertIsNone(
            re.search(r"\bexport\s+(?:async\s+)?(?:function|const|let|var)\s+legacy\b", text),
            "tests/e2e/harness.js must not export legacy",
        )
        self.assertIsNone(
            re.search(r"\bexport\s*\{[^}]*\blegacy\b[^}]*\}", text),
            "tests/e2e/harness.js must not export legacy",
        )

    def test_no_runtime_python_file_or_cli_references_overrule(self):
        migrate_path = os.path.abspath(os.path.join(APP, "migrate.py"))
        targets = [CLI]
        for dirpath, _, filenames in os.walk(APP):
            for fn in sorted(filenames):
                if fn.endswith(".py"):
                    full = os.path.abspath(os.path.join(dirpath, fn))
                    if full != migrate_path:
                        targets.append(full)

        offenders = [path for path in targets if "--overrule" in read_text(path)]
        self.assertEqual(offenders, [], f"unexpected --overrule reference in: {offenders}")


if __name__ == "__main__":
    unittest.main()
