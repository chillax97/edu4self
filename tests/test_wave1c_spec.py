import copy
import http.server
import json
import os
import shutil
import signal
import socket
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from datetime import datetime, timedelta, timezone
from unittest import mock

HERE = os.path.dirname(os.path.abspath(__file__))
ENGINE = os.path.dirname(HERE)
APP = os.path.join(ENGINE, "app")
CLI = os.path.join(ENGINE, "edu4self")
sys.path.insert(0, APP)
sys.path.insert(0, HERE)

import gate
import learner
import llm
import progress
import server
import state_view
import test_authoring_gate as tag
import test_learner_profile_spec as lp
import test_overseer as ov
from vault import Vault

NOW = datetime(2026, 6, 1, 12, 0, 0, tzinfo=timezone.utc)


def free_port():
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        return sock.getsockname()[1]


def llm_env(**overrides):
    env = dict(os.environ)
    for name in ("EDU4SELF_CLAUDE", "EDU4SELF_CODEX", "EDU4SELF_GEMINI", "EDU4SELF_LLM_CONFIG"):
        env.pop(name, None)
    env.update(overrides)
    return env


def process_alive(pid):
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    except PermissionError:
        return True
    try:
        result = subprocess.run(
            ["ps", "-o", "stat=", "-p", str(pid)],
            stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, encoding="utf-8", timeout=5,
        )
    except Exception:
        return True
    stat = (result.stdout or "").strip()
    if result.returncode != 0 or not stat:
        return False
    return not stat.startswith("Z")


def wait_dead(pid, timeout=5.0):
    end = time.time() + timeout
    while time.time() < end:
        if not process_alive(pid):
            return True
        time.sleep(0.05)
    return not process_alive(pid)


def kill_pid(pid):
    try:
        os.kill(pid, signal.SIGKILL)
    except OSError:
        pass


def read_pid_list(path):
    if not os.path.isfile(path):
        return []
    with open(path, encoding="utf-8") as fh:
        return [int(token) for token in fh.read().split() if token.isdigit()]


def wait_pids(path, count=2, timeout=5.0):
    end = time.time() + timeout
    while time.time() < end:
        pids = read_pid_list(path)
        if len(pids) >= count:
            return pids
        time.sleep(0.05)
    return read_pid_list(path)


class GateBase(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="edu4self-w1c-gate-")
        self.addCleanup(shutil.rmtree, self.tmp, ignore_errors=True)
        self.vault, self.env = tag.init_vault(self.tmp)
        patcher = mock.patch.dict(os.environ, self.env, clear=False)
        patcher.start()
        self.addCleanup(patcher.stop)
        state = self.state()
        topic = state["topics"][0]
        self.topic_id = topic["id"]
        self.topic_path = topic.get("path") or topic["id"]
        self.cfg = {"llm": {"fast_model": "fake-fast"}}

    def state_file(self):
        return os.path.join(self.vault, "_system", "state.json")

    def state(self):
        return tag.read_json(self.state_file())

    def task(self, task_id):
        for topic in self.state()["topics"]:
            for item in topic.get("queue") or []:
                if item.get("id") == task_id:
                    return item
        raise AssertionError("no task %s" % task_id)

    def add_exercise_task(self, task_id, starter="fails", reference="passes", check_py=None):
        rel = "%s/exercises/%s" % (self.topic_path, task_id)
        folder = os.path.join(self.vault, *rel.split("/"))
        tag.write_text(os.path.join(folder, "check.py"), check_py or tag.CHECK_PY)
        tag.write_text(os.path.join(folder, "solution.py"),
                       "ANSWER = 42\n" if starter == "passes" else "ANSWER = 0\n")
        tag.write_text(os.path.join(folder, "HINTS.md"), "## 1 - remember the number\n")
        solution = os.path.join(self.vault, "_system", "solutions",
                                *self.topic_path.split("/"), task_id)
        tag.write_text(os.path.join(solution, "solution.py"),
                       "ANSWER = 42\n" if reference == "passes" else "ANSWER = 7\n")
        state = self.state()
        state["topics"][0]["queue"].append({
            "id": task_id,
            "kind": "lesson",
            "status": "todo",
            "label": task_id,
            "title": task_id,
            "exercise": rel,
        })
        tag.write_json(self.state_file(), state)
        return folder, rel

    def add_trace_run(self, rel, task_id, code, exit_code=1, output="FAIL"):
        folder = os.path.join(self.vault, *rel.split("/"), "trace")
        os.makedirs(folder, exist_ok=True)
        tag.write_json(
            os.path.join(folder, "2026-11-06T10-05-00.000-run.json"),
            {
                "kind": "run",
                "ts": "2026-11-06T10:05:00+03:00",
                "task": task_id,
                "exit": exit_code,
                "output": output,
                "code": code,
            },
        )


class StarterSnapshotTest(GateBase):
    def test_failing_starter_still_fails_after_learner_run(self):
        folder, rel = self.add_exercise_task("gate-snap-fail", starter="fails")
        first = gate.gate_task(self.vault, "gate-snap-fail", self.cfg)
        self.assertEqual(first["status"], "ok", first)
        starters = os.path.join(self.vault, "_system", "gate", "starters", "gate-snap-fail")
        self.assertTrue(os.path.isdir(starters), "the gate must save a starter snapshot")
        self.assertTrue(os.path.isfile(os.path.join(starters, "solution.py")))
        self.assertFalse(os.path.exists(os.path.join(starters, "trace")),
                         "the starter snapshot must ignore trace/")
        tag.write_text(os.path.join(folder, "solution.py"), "ANSWER = 42\n")
        self.add_trace_run(rel, "gate-snap-fail", {"solution.py": "ANSWER = 42\n"}, exit_code=0, output="PASS")
        second = gate.gate_task(self.vault, "gate-snap-fail", self.cfg)
        self.assertEqual(second["exercise"]["starter"], "fails", second)
        self.assertEqual(second["status"], "ok", second)

    def test_passing_starter_still_fails_gate_after_learner_run(self):
        folder, rel = self.add_exercise_task("gate-snap-pass", starter="passes")
        first = gate.gate_task(self.vault, "gate-snap-pass", self.cfg)
        self.assertEqual(first["status"], "fail", first)
        self.assertEqual(first["exercise"]["starter"], "passes", first)
        starters = os.path.join(self.vault, "_system", "gate", "starters", "gate-snap-pass")
        self.assertTrue(os.path.isdir(starters), "the gate must save a starter snapshot")
        tag.write_text(os.path.join(folder, "solution.py"), "ANSWER = 0\n")
        self.add_trace_run(rel, "gate-snap-pass", {"solution.py": "ANSWER = 0\n"}, exit_code=1)
        second = gate.gate_task(self.vault, "gate-snap-pass", self.cfg)
        self.assertEqual(second["status"], "fail", second)
        self.assertEqual(second["exercise"]["starter"], "passes", second)
        self.assertTrue(any(p.startswith("starter passes the checker") for p in second["problems"]),
                        second["problems"])

    def test_exercise_check_alone_does_not_mutate_vault(self):
        _folder, rel = self.add_exercise_task("gate-readonly", starter="fails")
        before = tag.snapshot(self.vault)
        result = gate.exercise_check(self.vault, self.task("gate-readonly"))
        after = tag.snapshot(self.vault)
        self.assertEqual(result["starter"], "fails", result)
        self.assertEqual(sorted(before), sorted(after), "exercise_check added or removed vault files")
        self.assertEqual(before, after, "exercise_check changed the vault")
        self.assertFalse(os.path.exists(os.path.join(
            self.vault, "_system", "gate", "starters", "gate-readonly")))
        gate.gate_task(self.vault, "gate-readonly", self.cfg)
        self.add_trace_run(rel, "gate-readonly", {"solution.py": "ANSWER = 42\n"}, exit_code=0)
        before = tag.snapshot(self.vault)
        gate.exercise_check(self.vault, self.task("gate-readonly"))
        after = tag.snapshot(self.vault)
        self.assertEqual(before, after, "exercise_check changed the vault when a snapshot exists")


class CheckerProcessTest(GateBase):
    def test_checker_env_is_scrubbed_and_keeps_path_and_virtual_env(self):
        env_log = os.path.join(self.tmp, "checker-env.jsonl")
        check_py = (
            "import json\n"
            "import os\n"
            "import sys\n"
            "with open(" + repr(env_log) + ", 'a', encoding='utf-8') as fh:\n"
            "    fh.write(json.dumps(dict(os.environ)) + '\\n')\n"
            "try:\n"
            "    text = open('solution.py', encoding='utf-8').read()\n"
            "except OSError:\n"
            "    text = ''\n"
            "sys.exit(0 if 'ANSWER = 42' in text else 1)\n"
        )
        self.add_exercise_task("gate-env", starter="fails", check_py=check_py)
        path_value = os.environ.get("PATH", "")
        updates = {
            "EDU4SELF_SECRET_VALUE": "secret",
            "PYTHONPATH": os.path.join(self.tmp, "evil"),
            "MY_API_KEY": "key",
            "GITHUB_TOKEN": "token",
            "CLIENT_SECRET": "secret",
            "DB_PASSWORD": "password",
            "VIRTUAL_ENV": os.path.join(self.tmp, "venv"),
            "CARGO_HOME": os.path.join(self.tmp, "cargo"),
            "JAVA_HOME": os.path.join(self.tmp, "java"),
            "PATH": path_value,
        }
        with mock.patch.dict(os.environ, updates, clear=False):
            result = gate.exercise_check(self.vault, self.task("gate-env"))
        self.assertEqual(result["starter"], "fails", result)
        self.assertEqual(result["reference"], "passes", result)
        with open(env_log, encoding="utf-8") as fh:
            entries = [json.loads(line) for line in fh if line.strip()]
        self.assertTrue(entries, "the checker never ran")
        forbidden_terms = ("KEY", "TOKEN", "SECRET", "PASSWORD")
        for env in entries:
            self.assertFalse(any(name.startswith("EDU4SELF_") for name in env),
                             "EDU4SELF_* leaked into check.py: %r" % sorted(env))
            self.assertNotIn("PYTHONPATH", env)
            for name in ("MY_API_KEY", "GITHUB_TOKEN", "CLIENT_SECRET", "DB_PASSWORD"):
                self.assertNotIn(name, env)
            for name in env:
                upper = name.upper()
                for term in forbidden_terms:
                    self.assertNotIn(term, upper, "secret-like variable %s leaked" % name)
            self.assertEqual(env.get("PATH"), path_value)
            self.assertEqual(env.get("VIRTUAL_ENV"), os.path.join(self.tmp, "venv"))

    def test_checker_timeout_kills_grandchildren(self):
        pid_log = os.path.join(self.tmp, "checker-pids.jsonl")
        check_py = (
            "import json\n"
            "import os\n"
            "import subprocess\n"
            "import sys\n"
            "import time\n"
            "child = subprocess.Popen([sys.executable, '-c', 'import time; time.sleep(60)'])\n"
            "with open(" + repr(pid_log) + ", 'a', encoding='utf-8') as fh:\n"
            "    fh.write(json.dumps([os.getpid(), child.pid]) + '\\n')\n"
            "print('checker started', flush=True)\n"
            "time.sleep(60)\n"
        )
        self.add_exercise_task("gate-grandchild", starter="fails", check_py=check_py)
        pairs = []
        try:
            with mock.patch.object(gate, "TIMEOUT", 2):
                result = gate.exercise_check(self.vault, self.task("gate-grandchild"))
            if os.path.isfile(pid_log):
                with open(pid_log, encoding="utf-8") as fh:
                    pairs = [json.loads(line) for line in fh if line.strip()]
            self.assertTrue(pairs, "the checker did not record its grandchild")
            self.assertEqual(result["starter"], "timeout", result)
            for pair in pairs:
                for pid in pair:
                    self.assertTrue(wait_dead(pid, 4.0),
                                    "checker process %d still alive after timeout" % pid)
        finally:
            remaining = list(pairs)
            if os.path.isfile(pid_log):
                with open(pid_log, encoding="utf-8") as fh:
                    remaining += [json.loads(line) for line in fh if line.strip()]
            for pair in remaining:
                for pid in pair:
                    kill_pid(pid)


AUTHOR_FAKE = r'''#!/usr/bin/env python3
import json
import os
import subprocess
import sys
import time

args = sys.argv[1:]
if "--help" in args or "-h" in args:
    print("Usage: claude [options]\n\nCommands:\n  auth   Manage authentication", flush=True)
    sys.exit(0)
if len(args) >= 2 and args[0] == "auth" and args[1] == "status":
    print(json.dumps({"loggedIn": True, "authMethod": "claude.ai"}), flush=True)
    sys.exit(0)
mode = os.environ.get("FAKE_AUTHOR_MODE", "ok")
pidfile = os.environ.get("FAKE_AUTHOR_PIDS")
if pidfile:
    with open(pidfile, "a", encoding="utf-8") as fh:
        fh.write(str(os.getpid()) + "\n")
if mode in ("hang", "timeout"):
    child = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(120)"])
    with open(pidfile, "a", encoding="utf-8") as fh:
        fh.write(str(child.pid) + "\n")
    print(json.dumps({"type": "system", "subtype": "init", "session_id": "fake-author"}), flush=True)
    time.sleep(120)
    sys.exit(0)
if mode == "stderr":
    sys.stderr.write("e" * 300000)
    sys.stderr.flush()
if mode == "bad_number":
    print("123", flush=True)
if mode == "bad_array":
    print("[]", flush=True)
print(json.dumps({"type": "system", "subtype": "init", "session_id": "fake-author"}), flush=True)
print(json.dumps({"type": "assistant", "message": {"content": [{"type": "text", "text": "Done."}]}}), flush=True)
print(json.dumps({"type": "result", "subtype": "success", "is_error": False, "result": "done",
                  "total_cost_usd": 0.0, "session_id": "fake-author"}), flush=True)
'''


class AuthorProcessTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="edu4self-w1c-author-")
        self.addCleanup(shutil.rmtree, self.tmp, ignore_errors=True)
        self.pidfile = os.path.join(self.tmp, "author-pids.txt")
        self.fake = os.path.join(self.tmp, "fake-authoring.py")
        tag.write_text(self.fake, AUTHOR_FAKE)
        os.chmod(self.fake, 0o755)
        self.vault, self.env = tag.init_vault(self.tmp)
        self.env["EDU4SELF_CLAUDE"] = self.fake
        self.env["FAKE_AUTHOR_PIDS"] = self.pidfile
        patcher = mock.patch.dict(os.environ, self.env, clear=False)
        patcher.start()
        self.addCleanup(patcher.stop)
        self.old_root = llm.ROOT
        self.old_run = dict(llm.RUN)
        self.old_login = dict(llm.LOGIN)
        self.addCleanup(self.restore)
        now = lambda: datetime.now().astimezone().isoformat(timespec="seconds")
        llm.configure(self.vault, now, lambda: [])
        with llm.RUN_LOCK:
            llm.RUN.update(proc=None, busy=False, kind=None, session=None, events=[], started=None)
        llm.LOGIN.update(cmd=None, at=0.0, logged_in=None)

    def kill_all(self):
        for pid in read_pid_list(self.pidfile):
            kill_pid(pid)

    def restore(self):
        self.kill_all()
        try:
            llm.author_stop()
        except Exception:
            pass
        time.sleep(0.2)
        self.kill_all()
        llm.ROOT = self.old_root
        with llm.RUN_LOCK:
            llm.RUN.update(self.old_run)
        llm.LOGIN.update(self.old_login)

    def start_author(self, mode):
        os.environ["FAKE_AUTHOR_MODE"] = mode
        code, payload = llm.author_start({"kind": "grade"})
        self.assertEqual(code, 202, payload)

    def wait_not_busy(self, timeout=12.0):
        end = time.time() + timeout
        while time.time() < end:
            status = llm.author_status()
            if not status["busy"]:
                return status
            time.sleep(0.05)
        return llm.author_status()

    def test_large_stderr_is_drained_without_hanging(self):
        self.start_author("stderr")
        status = self.wait_not_busy(12.0)
        self.assertFalse(status["busy"], status)

    def test_non_dict_number_json_line_does_not_strand_busy(self):
        self.start_author("bad_number")
        status = self.wait_not_busy(10.0)
        self.assertFalse(status["busy"], status)

    def test_non_dict_array_json_line_does_not_strand_busy(self):
        self.start_author("bad_array")
        status = self.wait_not_busy(10.0)
        self.assertFalse(status["busy"], status)

    def test_author_stop_kills_child_and_grandchild(self):
        self.start_author("hang")
        pids = wait_pids(self.pidfile, 2, 5.0)
        self.assertEqual(len(pids), 2, "the hanging child did not record its pids")
        llm.author_stop()
        for pid in pids:
            self.assertTrue(wait_dead(pid, 5.0), "process %d survived author_stop" % pid)
        status = self.wait_not_busy(5.0)
        self.assertFalse(status["busy"], status)

    def test_author_timeout_kills_child_and_grandchild_and_records_timeout(self):
        self.assertTrue(hasattr(llm, "AUTHOR_TIMEOUT"), "llm.AUTHOR_TIMEOUT is missing")
        with mock.patch.object(llm, "AUTHOR_TIMEOUT", 1):
            self.start_author("timeout")
            pids = wait_pids(self.pidfile, 2, 5.0)
            self.assertEqual(len(pids), 2, "the hanging child did not record its pids")
            for pid in pids:
                self.assertTrue(wait_dead(pid, 8.0), "process %d survived the author timeout" % pid)
            status = llm.author_status()
            end = time.time() + 8.0
            while time.time() < end:
                status = llm.author_status()
                texts = [event.get("text", "") for event in status.get("events") or []]
                if not status["busy"] and any("Claude timed out." in text for text in texts):
                    break
                time.sleep(0.05)
            self.assertFalse(status["busy"], status)
            texts = [event.get("text", "") for event in status.get("events") or []]
            self.assertTrue(any("Claude timed out." in text for text in texts), status.get("events"))


FAKE_STDIN_CLI = r'''#!/usr/bin/env python3
import json
import os
import sys

args = sys.argv[1:]
if "--help" in args or "-h" in args:
    sys.stdout.write("Usage: fake-cli\n")
    sys.exit(0)
if "--version" in args or "-V" in args:
    sys.stdout.write("fake-cli 1.0.0")
    sys.exit(0)
if "auth" in args:
    sys.stdout.write(json.dumps({"loggedIn": True}))
    sys.exit(0)
stdin = ""
if not sys.stdin.isatty():
    stdin = sys.stdin.read()
log = os.environ.get("FAKE_STDIN_LOG")
if log:
    with open(log, "a", encoding="utf-8") as fh:
        fh.write(json.dumps({"argv": args, "stdin": stdin}) + "\n")
obj = {"answer": 42}
if os.environ.get("FAKE_CLI_KIND") == "gemini":
    print(json.dumps({"response": json.dumps(obj), "session_id": "sess-g", "model": "gemini-x"}))
else:
    print(json.dumps({"type": "result", "session_id": "sess-c", "modelUsage": {"claude": {"input_tokens": 1}},
                      "structured_output": obj}))
'''


class StdinPromptTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="edu4self-w1c-stdin-")
        self.addCleanup(shutil.rmtree, self.tmp, ignore_errors=True)

    def make_fake(self, kind):
        folder = tempfile.mkdtemp(dir=self.tmp)
        path = os.path.join(folder, "fake-%s.py" % kind)
        tag.write_text(path, FAKE_STDIN_CLI)
        os.chmod(path, 0o755)
        return path, os.path.join(folder, "calls.jsonl")

    def test_large_claude_prompt_goes_through_stdin(self):
        prompt = "BIG_PROMPT_START " + "x" * 1200000 + " BIG_PROMPT_END"
        fake, log = self.make_fake("claude")
        env = llm_env(EDU4SELF_CLAUDE=fake, FAKE_STDIN_LOG=log, FAKE_CLI_KIND="claude")
        try:
            data, _info = llm.complete_json("claude", prompt, {"type": "object"}, model="haiku", env=env)
        except Exception as exc:
            self.fail("the large claude prompt failed: %r" % (exc,))
        self.assertEqual(data, {"answer": 42})
        with open(log, encoding="utf-8") as fh:
            calls = [json.loads(line) for line in fh if line.strip()]
        self.assertEqual(len(calls), 1)
        self.assertIn(prompt, calls[0]["stdin"])
        argv = calls[0]["argv"]
        self.assertIn("-p", argv)
        self.assertFalse(any(prompt in arg for arg in argv), "the claude prompt must not be in argv")
        self.assertEqual(argv[argv.index("--output-format") + 1], "json")

    def test_large_gemini_prompt_goes_through_stdin(self):
        prompt = "BIG_PROMPT_START " + "y" * 1200000 + " BIG_PROMPT_END"
        fake, log = self.make_fake("gemini")
        env = llm_env(EDU4SELF_GEMINI=fake, FAKE_STDIN_LOG=log, FAKE_CLI_KIND="gemini")
        try:
            data, _info = llm.complete_json("gemini", prompt, {"type": "object"}, env=env)
        except Exception as exc:
            self.fail("the large gemini prompt failed: %r" % (exc,))
        self.assertEqual(data, {"answer": 42})
        with open(log, encoding="utf-8") as fh:
            calls = [json.loads(line) for line in fh if line.strip()]
        self.assertEqual(len(calls), 1)
        self.assertIn(prompt, calls[0]["stdin"])
        argv = calls[0]["argv"]
        self.assertNotIn("-p", argv)
        self.assertFalse(any(prompt in arg for arg in argv), "the gemini prompt must not be in argv")
        self.assertEqual(argv[argv.index("-o") + 1], "json")
        self.assertEqual(argv[argv.index("--approval-mode") + 1], "plan")


class ProfilePromptBoundTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="edu4self-w1c-profile-")
        self.addCleanup(shutil.rmtree, self.tmp, ignore_errors=True)

    def vault(self):
        return lp.make_vault(tempfile.mkdtemp(dir=self.tmp))

    def observation(self, index, kind="strength"):
        ts = (datetime(2026, 5, 1, tzinfo=timezone.utc) + timedelta(seconds=index)).isoformat()
        marker = "OBSMARK-%04d" % index
        if kind == "stated":
            evidence = {"source": "intake", "file": "spanish/learning-records/intake.md",
                        "question": "What do you know?", "quote": marker}
        else:
            evidence = {"attempt": "a1", "question": 1, "quote": "quote %d" % index}
        return {
            "id": "obs-%04d" % index,
            "ts": ts,
            "kind": kind,
            "skill_id": "skill-alpha",
            "statement": marker,
            "evidence": evidence,
            "passed": True,
        }

    def old_profile(self):
        return {
            "updated": "2026-05-01T00:00:00+00:00",
            "knows": [{"id": "p-111111111111", "skill_id": "skill-alpha",
                       "text": "You know the first idea.", "evidence_ids": ["obs-0001"]}],
            "misconceptions": [],
            "habits": [],
            "said": [],
            "resolved": [],
        }

    def test_rebuild_profile_sends_only_recent_cited_and_stated_observations(self):
        vault = self.vault()
        rows = [self.observation(index, "stated" if index == 2 else "strength")
                for index in range(2000)]
        lp.seed_observations(vault, rows)
        old = self.old_profile()
        lp.seed_profile(vault, old)
        profile = {
            "knows": copy.deepcopy(old["knows"]),
            "misconceptions": [],
            "habits": [],
            "said": [],
            "resolved": [],
        }
        prompts = []

        def complete(prompt, schema):
            prompts.append(prompt)
            return copy.deepcopy(profile)

        learner.rebuild_profile(vault, complete=complete, now=NOW + timedelta(hours=1))
        self.assertEqual(len(prompts), 1)
        prompt = prompts[0]
        for marker in ("OBSMARK-0001", "OBSMARK-0002", "OBSMARK-1900", "OBSMARK-1999"):
            self.assertIn(marker, prompt)
        for marker in ("OBSMARK-0003", "OBSMARK-1000", "OBSMARK-1899"):
            self.assertNotIn(marker, prompt)
        self.assertLess(len(prompt), 100000)

    def test_rebuild_profile_rejects_evidence_outside_the_bounded_set(self):
        vault = self.vault()
        rows = [self.observation(index) for index in range(150)]
        lp.seed_observations(vault, rows)
        old = self.old_profile()
        lp.seed_profile(vault, old)
        profile = {
            "knows": copy.deepcopy(old["knows"]),
            "misconceptions": [],
            "habits": [{"skill_id": "skill-alpha", "text": "A habit from an old answer.",
                        "evidence_ids": ["obs-0003"]}],
            "said": [],
            "resolved": [],
        }
        prompts = []

        def complete(prompt, schema):
            prompts.append(prompt)
            return copy.deepcopy(profile)

        learner.rebuild_profile(vault, complete=complete, now=NOW + timedelta(hours=1))
        self.assertEqual(len(prompts), 2)
        self.assertNotIn("OBSMARK-0003", prompts[0])
        stored = tag.read_json(os.path.join(vault, "_system", "profile.json"))
        self.assertEqual(stored, old)


class GateStatesTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="edu4self-w1c-unchecked-")
        self.addCleanup(shutil.rmtree, self.tmp, ignore_errors=True)
        self.root = os.path.join(self.tmp, "vault")
        self.system = os.path.join(self.root, "_system")
        os.makedirs(self.system, exist_ok=True)
        tasks = []
        for task_id in ("lesson-01", "lesson-02", "lesson-03"):
            tasks.append({"id": task_id, "kind": "lesson", "status": "todo", "label": task_id,
                          "title": task_id, "skill": "sk-base",
                          "href": "/vault/alpha/lessons/%s.html" % task_id})
            tag.write_text(os.path.join(self.root, "alpha", "lessons", task_id + ".html"), "<p>x</p>")
            tag.write_text(os.path.join(self.system, "keys", "alpha", task_id + ".md"),
                           "# Answer key: %s\n\n## 1. Q\n\nSkill: sk-base\n\nRequired:\n- 1a. Point.\n" % task_id)
        state = {
            "schema": 2,
            "updated": NOW.isoformat(),
            "learner": "Kim",
            "topics": [{"id": "alpha", "title": "Alpha", "path": "alpha",
                        "milestones": [], "queue": tasks}],
            "linked_topics": [],
        }
        tag.write_json(os.path.join(self.system, "state.json"), state)
        tag.write_json(os.path.join(self.root, "alpha", "graph.json"), {
            "schema": 1, "topic": "alpha", "version": 1,
            "regions": [{"code": "A", "name": "Core"}],
            "skills": [{"id": "sk-base", "name": "Base skill", "region": "A",
                        "can": "Do it.", "requires": []}],
            "changes": [{"version": 1, "date": "2026-06-01", "why": "Initial."}],
        })
        self.write_gate("lesson-01", {"status": "error", "notes": ["No model was available."], "problems": []})
        self.write_gate("lesson-02", {"status": "error", "notes": [], "problems": []})
        self.write_gate("lesson-03", {"status": "fail", "problems": ["broken"], "notes": []})

    def write_gate(self, task_id, record):
        row = {"task": task_id, "at": "2026-06-01T12:00:00+00:00"}
        row.update(record)
        tag.write_json(os.path.join(self.system, "gate", task_id + ".json"), row)

    def test_error_records_are_unchecked_and_fail_records_are_held(self):
        self.assertTrue(hasattr(progress, "gate_states"), "progress.gate_states is missing")
        holds, unchecked = progress.gate_states(self.root)
        self.assertEqual(unchecked.get("lesson-01"), ["No model was available."])
        self.assertEqual(unchecked.get("lesson-02"), ["audit could not run"])
        self.assertNotIn("lesson-03", unchecked)
        self.assertEqual(holds.get("lesson-03"), ["broken"])
        self.assertNotIn("lesson-01", holds)
        self.assertNotIn("lesson-02", holds)
        self.assertEqual(progress.gate_holds(self.root), holds)

    def test_error_record_surfaces_unchecked_on_task_projection_without_holding(self):
        state = tag.read_json(os.path.join(self.system, "state.json"))
        view, _projection = state_view.project_state(Vault(self.root), state, NOW)
        tasks = {task["id"]: task for task in view["topics"][0]["queue"]}
        for task_id in ("lesson-01", "lesson-02"):
            task = tasks[task_id]
            self.assertNotIn("held", task)
            value = task.get("unchecked")
            if isinstance(value, dict):
                value = value.get("notes")
            self.assertIsInstance(value, list, task)
        first = tasks["lesson-01"].get("unchecked")
        if isinstance(first, dict):
            first = first.get("notes")
        self.assertEqual(first, ["No model was available."])
        second = tasks["lesson-02"].get("unchecked")
        if isinstance(second, dict):
            second = second.get("notes")
        self.assertEqual(second, ["audit could not run"])
        self.assertIn("held", tasks["lesson-03"])


class OverseerWaitingTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="edu4self-w1c-overseer-")
        self.addCleanup(shutil.rmtree, self.tmp, ignore_errors=True)
        self.vault = ov.make_vault(tempfile.mkdtemp(dir=self.tmp))

    def test_not_enough_answers_records_waiting_and_waits_for_three_lessons(self):
        grades = ov.dispute_grades(held_ids=("a4", "a6"))
        ov.write_jsonl(os.path.join(self.vault, "_system", "grades.jsonl"), grades)
        fake = ov.Fake(texts=[ov.GOOD_TEXT],
                       grade=ov.replay_grade({"1a": False, "1b": True}, {"1a": True, "1b": True}))
        ov.review(self.vault, fake)
        reviews = ov.overseer.read_reviews(self.vault)
        self.assertEqual(len(reviews), 1)
        self.assertEqual(reviews[0]["status"], "waiting")
        self.assertEqual(reviews[0]["error"], "not enough past answers to test on")
        self.assertEqual(ov.overseer.read_rules(self.vault), [])
        line = ov.overseer.status_line(self.vault)
        self.assertNotIn("didn't finish", line)
        self.assertIn("wait", line.lower())
        later = ov.lesson("g-one-more", "a5", ov.stamp(220))
        ov.write_jsonl(os.path.join(self.vault, "_system", "grades.jsonl"), list(grades) + [later])
        ov.review(self.vault, ov.Fake(), when=NOW + timedelta(hours=1))
        self.assertEqual(len(ov.overseer.read_reviews(self.vault)), 1)


class McpProtocolVersionTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.mkdtemp(prefix="edu4self-w1c-mcp-")
        cls.vault, cls.env = tag.init_vault(cls.tmp)
        cls.port = free_port()
        cls.httpd = server.make_server(cls.vault, cls.port)
        cls.thread = threading.Thread(target=cls.httpd.serve_forever, daemon=True)
        cls.thread.start()

    @classmethod
    def tearDownClass(cls):
        cls.httpd.shutdown()
        cls.httpd.server_close()
        cls.thread.join(5)
        shutil.rmtree(cls.tmp, ignore_errors=True)

    def test_initialize_returns_the_supported_protocol_version(self):
        messages = [
            {"jsonrpc": "2.0", "id": 0, "method": "initialize",
             "params": {"protocolVersion": "2026-07-28", "capabilities": {},
                        "clientInfo": {"name": "spec-client", "version": "1"}}},
            {"jsonrpc": "2.0", "method": "notifications/initialized"},
        ]
        result = subprocess.run(
            [sys.executable, CLI, "mcp", "--port", str(self.port)],
            input="\n".join(json.dumps(message) for message in messages) + "\n",
            stdout=subprocess.PIPE, stderr=subprocess.PIPE, encoding="utf-8",
            timeout=60, env=self.env,
        )
        self.assertEqual(result.returncode, 0, result.stderr)
        replies = [json.loads(line) for line in result.stdout.splitlines() if line.strip()]
        init = next(reply for reply in replies if reply.get("id") == 0)
        self.assertEqual(init["result"]["protocolVersion"], "2025-06-18")


class ReadmeModelTest(unittest.TestCase):
    def test_readme_names_sonnet_as_the_fast_model(self):
        with open(os.path.join(ENGINE, "README.md"), encoding="utf-8") as fh:
            lines = fh.read().splitlines()
        self.assertGreaterEqual(len(lines), 24)
        line = lines[23]
        self.assertIn("sonnet", line.lower())
        self.assertNotIn("haiku", line.lower())


class ClaudeArgsLockTest(unittest.TestCase):
    def test_claude_args_locks_profile_observations_disputes_and_overseer(self):
        args = llm.claude_args("grade this answer", None, "grade")
        self.assertIn("--disallowedTools", args)
        denied = args[args.index("--disallowedTools") + 1].split(",")

        def locked(tool, path):
            return any(rule.startswith(tool + "(") and path in rule for rule in denied)

        for tool in ("Edit", "Write"):
            for path in ("_system/observations.jsonl", "_system/profile.json",
                         "_system/disputes.json", "_system/overseer/**"):
                self.assertTrue(locked(tool, path),
                                "%s(%s) missing from %s" % (tool, path, denied))


class ApiStubHandler(http.server.BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"

    def log_message(self, *args):
        pass

    def send_payload(self, status, payload):
        data = json.dumps(payload).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def do_GET(self):
        self.server.calls.append({"method": "GET", "path": self.path, "body": None})
        self.send_payload(200, {"data": []})

    def do_POST(self):
        length = int(self.headers.get("Content-Length", "0") or 0)
        raw = self.rfile.read(length) if length else b""
        try:
            body = json.loads(raw.decode("utf-8")) if raw else None
        except ValueError:
            body = None
        self.server.calls.append({"method": "POST", "path": self.path, "body": body})
        if self.path.endswith("/messages"):
            self.send_payload(200, {
                "id": "msg_1", "type": "message", "role": "assistant",
                "model": "claude-sonnet-4-6",
                "content": [{"type": "text", "text": json.dumps({"answer": 42})}],
                "stop_reason": "end_turn",
                "usage": {"input_tokens": 1, "output_tokens": 2},
            })
        else:
            text = json.dumps({"answer": 42})
            self.send_payload(200, {
                "id": "chatcmpl-test", "object": "chat.completion",
                "choices": [{"index": 0, "message": {"role": "assistant", "content": text},
                             "finish_reason": "stop"}],
                "output_text": text,
            })


class ApiCase(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="edu4self-w1c-api-")
        self.addCleanup(shutil.rmtree, self.tmp, ignore_errors=True)
        self.httpd = http.server.ThreadingHTTPServer(("127.0.0.1", 0), ApiStubHandler)
        self.httpd.daemon_threads = True
        self.httpd.calls = []
        self.thread = threading.Thread(target=self.httpd.serve_forever, daemon=True)
        self.thread.start()

        def stop():
            self.httpd.shutdown()
            self.httpd.server_close()
            self.thread.join(5)

        self.addCleanup(stop)
        self.port = self.httpd.server_address[1]


class AnthropicDefaultsTest(ApiCase):
    def test_default_model_max_tokens_and_schema_in_prompt(self):
        config = os.path.join(self.tmp, "llm.json")
        tag.write_json(config, {
            "provider": "anthropic",
            "api_key": "test-key",
            "base_url": "http://127.0.0.1:%d" % self.port,
            "fast_model": "",
            "deep_model": "",
        })
        schema = {"type": "object", "properties": {"distinctive_field_xyz": {"type": "string"}}}
        data, _info = llm.complete_json(
            "api", "PROMPT", schema, env=llm_env(EDU4SELF_LLM_CONFIG=config))
        self.assertEqual(data, {"answer": 42})
        posts = [call for call in self.httpd.calls
                 if call["method"] == "POST" and call["path"].endswith("/messages")]
        self.assertTrue(posts, self.httpd.calls)
        body = posts[0]["body"]
        self.assertEqual(body["model"], "claude-sonnet-4-6")
        self.assertGreaterEqual(body["max_tokens"], 4096)
        self.assertIn("distinctive_field_xyz", json.dumps(body.get("messages")))


class ResolveProviderTest(ApiCase):
    def test_pinned_api_provider_does_not_probe_other_clis(self):
        log = os.path.join(self.tmp, "probe.log")

        def fake_cli(name):
            path = os.path.join(self.tmp, "fake-" + name)
            script = (
                "#!/usr/bin/env python3\n"
                "import json\n"
                "import sys\n"
                "args = sys.argv[1:]\n"
                "with open(" + repr(log) + ", 'a', encoding='utf-8') as fh:\n"
                "    fh.write(" + repr(name) + " + ' ' + ' '.join(args) + '\\n')\n"
                "if '--help' in args or '-h' in args:\n"
                "    print('Usage: fake')\n"
                "elif 'auth' in args:\n"
                "    print(json.dumps({'loggedIn': True}))\n"
                "else:\n"
                "    print('fake-cli 1.0.0')\n"
            )
            tag.write_text(path, script)
            os.chmod(path, 0o755)
            return path

        claude = fake_cli("claude")
        codex = fake_cli("codex")
        gemini = fake_cli("gemini")
        config = os.path.join(self.tmp, "llm.json")
        tag.write_json(config, {
            "provider": "openai",
            "api_key": "test-key",
            "base_url": "http://127.0.0.1:%d/v1" % self.port,
            "fast_model": "gpt-fast",
            "deep_model": "gpt-deep",
        })
        env = llm_env(
            EDU4SELF_CLAUDE=claude,
            EDU4SELF_CODEX=codex,
            EDU4SELF_GEMINI=gemini,
            EDU4SELF_LLM_CONFIG=config,
        )
        with mock.patch.dict(os.environ, env, clear=True):
            result = llm.resolve_provider({"llm": {"provider": "api"}})
        self.assertTrue(result, "resolve_provider did not resolve the pinned api provider")
        probed = ""
        if os.path.isfile(log):
            with open(log, encoding="utf-8") as fh:
                probed = fh.read().strip()
        self.assertEqual(probed, "", "resolve_provider probed other CLIs: " + probed)


if __name__ == "__main__":
    unittest.main()
