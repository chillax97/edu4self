"""The authoring gate (app/gate.py): an exercise's starter fails and its reference passes, the key
audit flags a point the question never asks, and a run through the panel or the CLI records it.

Every test builds its own throwaway vault with `./edu4self init`, under a private
EDU4SELF_CONFIG_HOME, so nothing touches the learner's real configuration.

The key audit is given a fake `complete` with the same contract as llm.complete_json (it returns
(data, {"agent", "model", "session"}) and records each call), the way the grader's tests inject one.
The author-panel tests use a fake Claude CLI written into the test's temp folder and pointed at by
EDU4SELF_CLAUDE.
"""
import datetime
import json
import os
import shutil
import subprocess
import sys
import tempfile
import time
import unittest
from unittest import mock

HERE = os.path.dirname(os.path.abspath(__file__))
ENGINE = os.path.dirname(HERE)
APP = os.path.join(ENGINE, "app")
CLI = os.path.join(ENGINE, "edu4self")
sys.path.insert(0, APP)

import gate  # noqa: E402
import llm  # noqa: E402  (only used to drive the author panel; importing it touches nothing)


# ---------------------------------------------------------------- fixtures

CHECK_PY = '''import sys

try:
    with open("solution.py", encoding="utf-8") as fh:
        text = fh.read()
except OSError:
    text = ""
if "ANSWER = 42" in text:
    print("PASS")
    sys.exit(0)
print("FAIL: solution.py needs ANSWER = 42")
sys.exit(1)
'''

SLEEP_CHECK_PY = '''import time

print("starting the slow checker", flush=True)
time.sleep(60)
print("never reached", flush=True)
'''

STARTER_FAIL = "ANSWER = 0\n"
STARTER_PASS = "ANSWER = 42\n"
REFERENCE_FAIL = "ANSWER = 7\n"
REFERENCE_PASS = "ANSWER = 42\n"


def write_text(path, text):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w", encoding="utf-8") as fh:
        fh.write(text)


def write_json(path, data):
    write_text(path, json.dumps(data, indent=1))


def read_json(path):
    with open(path, encoding="utf-8") as fh:
        return json.load(fh)


def snapshot(root):
    """Every file under root, by relative path, with its bytes."""
    out = {}
    for dirpath, _dirnames, filenames in os.walk(root):
        for name in sorted(filenames):
            path = os.path.join(dirpath, name)
            with open(path, "rb") as fh:
                out[os.path.relpath(path, root)] = fh.read()
    return out


def clean_env(tmp):
    env = dict(os.environ)
    env["EDU4SELF_CONFIG_HOME"] = os.path.join(tmp, "cfg")
    env["HOME"] = tmp
    env["CLAUDE_CONFIG_DIR"] = os.path.join(tmp, "claude")
    env["EDU4SELF_NO_UPDATE_CHECK"] = "1"
    env.pop("EDU4SELF_VAULT", None)
    env.pop("EDU4SELF_PORT", None)
    # No model anywhere: the audit tests inject `complete`, and the CLI tests are meant to see
    # "no model available" rather than reach the real Claude on this machine.
    for key, name in (("EDU4SELF_CLAUDE", "no-claude"), ("EDU4SELF_CODEX", "no-codex"),
                      ("EDU4SELF_GEMINI", "no-gemini"), ("EDU4SELF_LLM_CONFIG", "no-llm.json")):
        env[key] = os.path.join(tmp, name)
    return env


def run_cli(args, env, timeout=120):
    return subprocess.run([sys.executable, CLI] + list(args), env=env, stdin=subprocess.DEVNULL,
                          stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, timeout=timeout)


def init_vault(tmp):
    env = clean_env(tmp)
    vault = os.path.join(tmp, "vault")
    result = run_cli(["init", vault, "--name", "Dev", "--port", "4800"], env)
    if result.returncode != 0:
        raise RuntimeError("init failed: " + result.stdout + result.stderr)
    return vault, env


# A fake Claude CLI for tests 12 and 13. On an ordinary authoring run it appends a new exercise
# task to state.json (the files are laid out by the test); on the repair run it quietly succeeds.
PANEL_FAKE = r'''#!/usr/bin/env python3
import json
import os
import sys

args = sys.argv[1:]
if "-p" not in args:
    print("Usage: claude [options] [command] [prompt]")
    sys.exit(0)
prompt = ""
try:
    prompt = sys.stdin.read()
except (OSError, ValueError, AttributeError):
    prompt = ""
log = os.environ.get("FAKE_CLAUDE_LOG")
if log:
    with open(log, "a", encoding="utf-8") as fh:
        fh.write(json.dumps({"args": args, "cwd": os.getcwd(), "prompt": prompt}) + "\n")


def say(obj):
    print(json.dumps(obj), flush=True)


def read_json(path, default):
    try:
        with open(path, encoding="utf-8") as fh:
            return json.load(fh)
    except (OSError, ValueError):
        return default


def write_json(path, obj):
    with open(path, "w", encoding="utf-8") as fh:
        json.dump(obj, fh, indent=1)


session = "fake-gate-session"
say({"type": "system", "subtype": "init", "session_id": session})

if prompt.startswith("Fix the gate problems"):
    say({"type": "assistant", "message": {"content": [{"type": "text", "text": "Fixing the gate problems."}]}})
elif "check my inbox" in prompt:
    say({"type": "assistant", "message": {"content": [{"type": "text", "text": "Checked the inbox."}]}})
else:
    task_id = os.environ.get("FAKE_GATE_TASK_ID")
    state = read_json(os.path.join("_system", "state.json"), {})
    topic = (state.get("topics") or [{}])[0]
    queue = topic.setdefault("queue", [])
    if task_id and not any(t.get("id") == task_id for t in queue):
        queue.append({
            "id": task_id,
            "kind": "lesson",
            "status": "todo",
            "label": "Gate panel exercise",
            "title": "Gate panel exercise",
            "href": os.environ.get("FAKE_GATE_HREF", ""),
            "exercise": os.environ.get("FAKE_GATE_EXERCISE", ""),
        })
        write_json(os.path.join("_system", "state.json"), state)
    say({"type": "assistant", "message": {"content": [{"type": "text", "text": "I wrote a new exercise."}]}})

say({"type": "result", "subtype": "success", "is_error": False, "result": "done",
     "total_cost_usd": 0.0, "session_id": session})
'''


class GateCase(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="edu4self-p4-gate-")
        self.addCleanup(shutil.rmtree, self.tmp, ignore_errors=True)
        self.vault, self.env = init_vault(self.tmp)
        patch = mock.patch.dict(os.environ, self.env, clear=False)
        patch.start()
        self.addCleanup(patch.stop)
        state = self.read_state()
        topic = state["topics"][0]
        self.topic_id = topic["id"]
        self.topic_path = topic.get("path") or topic["id"]
        self.cfg = {"llm": {"fast_model": "fake-fast"}}

    # ---- vault helpers -------------------------------------------------

    def state_file(self):
        return os.path.join(self.vault, "_system", "state.json")

    def read_state(self):
        return read_json(self.state_file())

    def write_state(self, state):
        write_json(self.state_file(), state)

    def task(self, task_id):
        for topic in self.read_state()["topics"]:
            for item in topic.get("queue") or []:
                if item.get("id") == task_id:
                    return item
        raise AssertionError("no task %s" % task_id)

    def lesson_href(self):
        return "/vault/%s/lessons/0001-retrieval-beats-rereading.html" % self.topic_path

    def add_task(self, task_id, **fields):
        state = self.read_state()
        task = {"id": task_id, "kind": "lesson", "status": "todo",
                "label": task_id, "title": task_id}
        task.update(fields)
        state["topics"][0]["queue"].append(task)
        self.write_state(state)
        return task

    def write_exercise(self, task_id, starter="fails", reference="passes",
                       reference_exists=True, sleep=False, live_trace=False):
        rel = "%s/exercises/%s" % (self.topic_path, task_id)
        folder = os.path.join(self.vault, *rel.split("/"))
        os.makedirs(folder, exist_ok=True)
        write_text(os.path.join(folder, "check.py"), SLEEP_CHECK_PY if sleep else CHECK_PY)
        write_text(os.path.join(folder, "solution.py"),
                   STARTER_PASS if starter == "passes" else STARTER_FAIL)
        write_text(os.path.join(folder, "HINTS.md"), "## 1 · remember the number\n")
        if live_trace:
            trace = os.path.join(folder, "trace")
            os.makedirs(trace, exist_ok=True)
            write_json(os.path.join(trace, "20260101-000000-run.json"),
                       {"kind": "run", "exit": 0, "args": []})
        if reference_exists:
            sol = os.path.join(self.vault, "_system", "solutions",
                               *self.topic_path.split("/"), task_id)
            os.makedirs(sol, exist_ok=True)
            write_text(os.path.join(sol, "solution.py"),
                       REFERENCE_PASS if reference == "passes" else REFERENCE_FAIL)
        return rel

    def add_exercise_task(self, task_id, **kwargs):
        rel = self.write_exercise(task_id, **kwargs)
        self.add_task(task_id, exercise=rel, href=self.lesson_href())
        return rel

    def add_unit(self, task_id, questions):
        rel = "%s/units/%s.json" % (self.topic_path, task_id)
        unit = {
            "schema": 1,
            "id": task_id,
            "topic": self.topic_id,
            "title": "Gate test unit",
            "skills": [],
            "minutes": 10,
            "steps": [{
                "kind": "produce",
                "closed_book": True,
                "questions": [{"n": i, "prompt": text}
                              for i, text in enumerate(questions, 1)],
            }],
        }
        write_json(os.path.join(self.vault, *rel.split("/")), unit)
        state = self.read_state()
        for topic in state["topics"]:
            for item in topic.get("queue") or []:
                if item.get("id") == task_id:
                    item["unit"] = rel
        self.write_state(state)
        return rel

    def add_key(self, task_id, sections):
        """sections: [(n, [point ids])]; the question text lives in the unit."""
        lines = ["# Answer key: %s" % task_id, ""]
        for n, points in sections:
            lines += ["## %d. Question %d" % (n, n), "", "Required:"]
            for point_id in points:
                lines.append("- %s. A claim you can check in an answer." % point_id)
            lines.append("")
        path = os.path.join(self.vault, "_system", "keys",
                            *self.topic_path.split("/"), task_id + ".md")
        write_text(path, "\n".join(lines))

    def add_key_task(self, task_id, points=("1a", "1b")):
        self.add_task(task_id, href=self.lesson_href())
        self.add_unit(task_id, ["What is the total, in your own words?"])
        self.add_key(task_id, [(1, list(points))])

    # ---- gate and fake complete ----------------------------------------

    @staticmethod
    def gate():
        import importlib
        return importlib.import_module("gate")

    @staticmethod
    def fake_complete(data):
        calls = []

        def complete(*args, **kwargs):
            calls.append({"args": args, "kwargs": kwargs})
            return json.loads(json.dumps(data)), {
                "agent": "fake", "model": "fake-fast", "session": "fake-audit"}

        complete.calls = calls
        return complete

    @staticmethod
    def audit_data(sections):
        return {"sections": [
            {"n": n, "points": [{"id": pid, "asked": asked, "why": why}
                                for pid, asked, why in points]}
            for n, points in sections
        ]}

    # ---- author panel --------------------------------------------------

    def make_panel_fake(self):
        folder = os.path.join(self.tmp, "panel-fake")
        os.makedirs(folder, exist_ok=True)
        path = os.path.join(folder, "fake-claude.py")
        write_text(path, PANEL_FAKE)
        os.chmod(path, 0o755)
        log = os.path.join(self.tmp, "panel-calls.jsonl")
        os.environ["EDU4SELF_CLAUDE"] = path
        os.environ["FAKE_CLAUDE_LOG"] = log
        now = lambda: datetime.datetime.now().astimezone().isoformat(timespec="seconds")
        llm.configure(self.vault, now, lambda: [])
        llm.RUN.update(proc=None, busy=False, kind=None, session=None, events=[], started=None)
        llm.LOGIN.update(cmd=None, at=0.0, logged_in=None)
        return path, log

    def panel_calls(self, log):
        if not os.path.exists(log):
            return []
        with open(log, encoding="utf-8") as fh:
            return [json.loads(line) for line in fh if line.strip()]

    def wait_stable(self, timeout=25.0, quiet=1.5):
        """Wait until the author run (and any repair run) has been idle for `quiet` seconds."""
        end = time.time() + timeout
        signature, changed = None, time.time()
        while time.time() < end:
            status = llm.author_status()
            current = (status["busy"], status["next"])
            if current != signature:
                signature, changed = current, time.time()
            if not status["busy"] and time.time() - changed >= quiet:
                return status
            time.sleep(0.05)
        return llm.author_status()

    # ---- tests, one per row of the spec's verification table -----------

    def test_01_starter_fails_reference_passes_is_ok(self):
        gate = self.gate()
        self.add_exercise_task("gate-ok-01")
        record = gate.gate_task(self.vault, "gate-ok-01", self.cfg)
        self.assertEqual(record["task"], "gate-ok-01")
        self.assertEqual(record["status"], "ok", record)
        self.assertEqual(record["problems"], [])

    def test_02_starter_passes_is_fail(self):
        gate = self.gate()
        self.add_exercise_task("gate-starter-02", starter="passes")
        record = gate.gate_task(self.vault, "gate-starter-02", self.cfg)
        self.assertEqual(record["status"], "fail", record)
        self.assertTrue(any(p.startswith("starter passes the checker")
                            for p in record["problems"]), record["problems"])

    def test_03_reference_fails_names_last_output(self):
        gate = self.gate()
        self.add_exercise_task("gate-reference-03", reference="fails")
        record = gate.gate_task(self.vault, "gate-reference-03", self.cfg)
        self.assertEqual(record["status"], "fail", record)
        problems = [p for p in record["problems"]
                    if p.startswith("reference solution fails the checker")]
        self.assertTrue(problems, record["problems"])
        self.assertIn("FAIL: solution.py needs ANSWER = 42", problems[0])

    def test_04_missing_reference_names_expected_path(self):
        gate = self.gate()
        self.add_exercise_task("gate-missing-04", reference_exists=False)
        record = gate.gate_task(self.vault, "gate-missing-04", self.cfg)
        self.assertEqual(record["status"], "fail", record)
        problems = [p for p in record["problems"]
                    if p.startswith("no reference solution at")]
        self.assertTrue(problems, record["problems"])
        expected = "_system/solutions/%s/gate-missing-04" % self.topic_path
        self.assertIn(expected, problems[0].replace(os.sep, "/"))

    def test_05_checker_timeout_returns_quickly(self):
        gate = self.gate()
        self.add_exercise_task("gate-slow-05", sleep=True)
        started = time.time()
        with mock.patch.object(gate, "TIMEOUT", 2):
            record = gate.gate_task(self.vault, "gate-slow-05", self.cfg)
        elapsed = time.time() - started
        self.assertLess(elapsed, 10, "the 60 s checker must be stopped by the 2 s timeout")
        self.assertEqual(record["status"], "fail", record)
        self.assertTrue(any(p.startswith("checker timed out")
                            for p in record["problems"]), record["problems"])
        self.assertEqual(record["exercise"]["starter"], "timeout", record["exercise"])

    def test_06_learner_trace_skips_starter(self):
        gate = self.gate()
        self.add_exercise_task("gate-trace-06", starter="passes", reference="passes",
                               live_trace=True)
        result = gate.exercise_check(self.vault, self.task("gate-trace-06"))
        self.assertTrue(str(result["starter"]).startswith("skipped"), result)
        self.assertEqual(result["reference"], "passes", result)
        self.assertEqual(result["problems"], [])

    def test_07_live_exercise_folder_is_untouched(self):
        gate = self.gate()
        rel = self.add_exercise_task("gate-clean-07", starter="fails", reference="passes",
                                     live_trace=True)
        folder = os.path.join(self.vault, *rel.split("/"))
        before = snapshot(folder)
        gate.gate_task(self.vault, "gate-clean-07", self.cfg)
        after = snapshot(folder)
        self.assertEqual(sorted(before), sorted(after), "the gate added or removed files")
        self.assertEqual(before, after, "the gate changed the learner's exercise or trace")

    def test_08_unasked_key_point_is_a_failure(self):
        gate = self.gate()
        self.add_key_task("gate-key-08", points=("1a", "1b"))
        complete = self.fake_complete(self.audit_data([
            (1, [("1a", True, ""), ("1b", False, "the question never asks for it")]),
        ]))
        result = gate.key_audit(self.vault, self.task("gate-key-08"), self.cfg,
                                complete=complete)
        self.assertEqual(result["status"], "fail", result)
        problems = [p for p in result["problems"]
                    if p.startswith("section 1 point 1b is not asked by the question")]
        self.assertTrue(problems, result["problems"])
        self.assertIn("the question never asks for it", problems[0])
        self.assertGreaterEqual(len(complete.calls), 2, "a point is flagged only when runs agree")

    def test_09_wrong_key_ids_are_an_error(self):
        gate = self.gate()
        self.add_key_task("gate-badids-09", points=("1a",))
        complete = self.fake_complete(self.audit_data([
            (1, [("not-a-key-point", True, "")]),
        ]))
        result = gate.key_audit(self.vault, self.task("gate-badids-09"), self.cfg,
                                complete=complete)
        self.assertEqual(result["status"], "error", result)
        self.assertNotEqual(result["status"], "ok")

    def test_10_no_provider_is_an_error_with_exercise(self):
        gate = self.gate()
        self.add_exercise_task("gate-nomodel-10", starter="fails", reference="passes")
        self.add_unit("gate-nomodel-10", ["What is the total?"])
        self.add_key("gate-nomodel-10", [(1, ["1a"])])
        record = gate.gate_task(self.vault, "gate-nomodel-10", self.cfg)
        self.assertEqual(record["status"], "error", record)
        self.assertEqual(record["key_audit"]["status"], "error", record["key_audit"])
        notes = " ".join((record.get("notes") or [])
                         + (record["key_audit"].get("notes") or []))
        self.assertIn("no model available", notes)
        self.assertEqual(record["exercise"]["starter"], "fails", record["exercise"])
        self.assertEqual(record["exercise"]["reference"], "passes", record["exercise"])

    def test_11_task_without_unit_skips_notes(self):
        gate = self.gate()
        self.add_task("gate-nounit-11", href=self.lesson_href())
        self.add_key("gate-nounit-11", [(1, ["1a"])])
        complete = self.fake_complete(self.audit_data([(1, [("1a", True, "")])]))
        result = gate.key_audit(self.vault, self.task("gate-nounit-11"), self.cfg,
                                complete=complete)
        self.assertEqual(result["status"], "skipped", result)
        self.assertEqual(result["problems"], [])
        self.assertTrue(any("no question text" in note for note in result["notes"]),
                        result["notes"])

    def test_12_panel_gate_failure_and_one_repair(self):
        _fake, log = self.make_panel_fake()
        task_id = "gate-panel-12"
        rel = self.write_exercise(task_id, starter="fails", reference="fails")
        os.environ["FAKE_GATE_TASK_ID"] = task_id
        os.environ["FAKE_GATE_EXERCISE"] = rel
        os.environ["FAKE_GATE_HREF"] = self.lesson_href()

        code, payload = llm.author_start(
            {"kind": "chat", "text": "Write a practice exercise about totals."})
        self.assertEqual(code, 202, payload)
        status = self.wait_stable()
        events = status["events"]

        gate_events = [(i, e) for i, e in enumerate(events) if e.get("kind") == "gate"]
        self.assertTrue(gate_events, events)
        self.assertTrue(gate_events[0][1]["text"].startswith("Gate FAILED: %s" % task_id),
                        gate_events[0][1])

        repairs = [(i, e) for i, e in enumerate(events)
                   if e.get("kind") == "you"
                   and e.get("text", "").startswith("Fix the gate problems")]
        self.assertEqual(len(repairs), 1, events)
        self.assertGreaterEqual(len(gate_events), 2, events)
        self.assertTrue(gate_events[-1][1]["text"].startswith("Gate FAILED: %s" % task_id),
                        gate_events[-1][1])
        self.assertLess(gate_events[0][0], repairs[0][0])
        self.assertLess(repairs[0][0], gate_events[-1][0])

        calls = self.panel_calls(log)
        later = [i for i, call in enumerate(calls)
                 if call.get("prompt", "").startswith("Fix the gate problems")]
        self.assertEqual(len(later), 1, calls)
        self.assertGreater(later[0], 0)

    def test_13_grade_run_with_no_changed_files_has_no_gate(self):
        _fake, log = self.make_panel_fake()
        code, payload = llm.author_start({"kind": "grade"})
        self.assertEqual(code, 202, payload)
        status = self.wait_stable()
        events = status["events"]
        self.assertFalse([e for e in events if e.get("kind") == "gate"], events)
        self.assertFalse(any(e.get("text", "").startswith("Fix the gate problems")
                             for e in events), events)
        calls = self.panel_calls(log)
        self.assertEqual(len(calls), 1, calls)

    def test_14_gate_cli_exit_codes_and_record(self):
        self.add_exercise_task("gate-cli-ok-14")
        self.add_exercise_task("gate-cli-fail-14", reference="fails")
        self.add_exercise_task("gate-cli-error-14", starter="fails", reference="passes")
        self.add_unit("gate-cli-error-14", ["What is the total?"])
        self.add_key("gate-cli-error-14", [(1, ["1a"])])

        ok = run_cli(["gate", "--vault", self.vault, "--task", "gate-cli-ok-14"], self.env)
        self.assertEqual(ok.returncode, 0, ok.stdout + ok.stderr)
        record = read_json(os.path.join(self.vault, "_system", "gate", "gate-cli-ok-14.json"))
        self.assertEqual(record["status"], "ok", record)
        for field in ("task", "at", "status", "exercise", "key_audit", "problems", "notes"):
            self.assertIn(field, record)

        failed = run_cli(["gate", "--vault", self.vault, "--task", "gate-cli-fail-14"], self.env)
        self.assertEqual(failed.returncode, 1, failed.stdout + failed.stderr)
        record = read_json(os.path.join(self.vault, "_system", "gate", "gate-cli-fail-14.json"))
        self.assertEqual(record["status"], "fail", record)
        self.assertTrue(record["problems"], record)

        errored = run_cli(["gate", "--vault", self.vault, "--task", "gate-cli-error-14"], self.env)
        self.assertEqual(errored.returncode, 1, errored.stdout + errored.stderr)
        self.assertIn("the audit could not run", errored.stdout)
        record = read_json(os.path.join(self.vault, "_system", "gate", "gate-cli-error-14.json"))
        self.assertEqual(record["status"], "error", record)

    def test_15_grade_claude_args_lock_solutions_and_gate(self):
        args = llm.claude_args("grade this answer", None, "grade")
        self.assertIn("--disallowedTools", args)
        denied = args[args.index("--disallowedTools") + 1].split(",")

        def locked(tool, path):
            return any(rule.startswith(tool + "(") and path in rule for rule in denied)

        for tool in ("Edit", "Write"):
            for path in ("_system/solutions/**", "_system/gate/**"):
                self.assertTrue(locked(tool, path),
                                "%s(%s) missing from %s" % (tool, path, denied))


if __name__ == "__main__":
    unittest.main()


# ---------------------------------------------------------------- unit-level gate helpers

class GateTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.vault = self.tmp.name
        self.task = {"id": "task-1", "kind": "lesson", "status": "todo",
                     "exercise": "topic/exercises/task-1", "unit": "topic/units/task-1.json"}
        self.write_state()
        self.folder = os.path.join(self.vault, "topic", "exercises", "task-1")

    def tearDown(self):
        self.tmp.cleanup()

    def write_state(self):
        state = {"schema": 2, "topics": [{"id": "topic", "path": "topic", "queue": [self.task]}]}
        write_text(os.path.join(self.vault, "_system", "state.json"),
                   json.dumps(state, indent=1))

    def write_units(self, prompt="Why is it so?"):
        unit = {"schema": 1, "id": "task-1", "topic": "topic", "title": "Task one",
                "steps": [{"kind": "produce", "closed_book": True,
                           "questions": [{"n": 1, "prompt": prompt}]}]}
        write_text(os.path.join(self.vault, "topic", "units", "task-1.json"),
                   json.dumps(unit, indent=1))

    def write_key(self, text):
        write_text(os.path.join(self.vault, "_system", "keys", "topic", "task-1.md"), text)

    def key(self):
        return ("# Answer key: task-1\n\n## 1. Why\n\n"
                "Required:\n- 1a. First claim.\n- 1b. Second claim.\n\n"
                "Not required:\n- A name.\n")

    def reply(self, first_asked, second_asked=True):
        return {"sections": [{"n": 1, "points": [
            {"id": "1a", "asked": first_asked, "why": "the question never asks this"},
            {"id": "1b", "asked": second_asked, "why": "the question asks this"},
        ]}]}

    def test_key_audit_flags_with_a_majority(self):
        self.write_key(self.key())
        self.write_units()
        replies = [self.reply(False), self.reply(True), self.reply(False)]
        calls = []

        def complete(prompt, schema):
            calls.append(prompt)
            return replies[len(calls) - 1]

        result = gate.key_audit(self.vault, self.task, {}, complete=complete)
        self.assertEqual(result["status"], "fail")
        self.assertEqual([(f["n"], f["id"]) for f in result["flagged"]], [(1, "1a")])
        self.assertTrue(any(p.startswith("section 1 point 1a is not asked by the question") for p in result["problems"]))
        self.assertEqual(len(calls), 3)

    def test_one_false_reply_does_not_flag(self):
        self.write_key(self.key())
        self.write_units()
        replies = [self.reply(False), self.reply(True), self.reply(True)]
        calls = []

        def complete(prompt, schema):
            calls.append(prompt)
            return replies[len(calls) - 1]

        result = gate.key_audit(self.vault, self.task, {}, complete=complete)
        self.assertEqual(result["status"], "ok")
        self.assertEqual(result["flagged"], [])
        self.assertEqual(result["problems"], [])

    def test_wrong_ids_after_retry_are_an_error(self):
        self.write_key(self.key())
        self.write_units()

        def complete(prompt, schema):
            return {"sections": [{"n": 1, "points": [
                {"id": "9z", "asked": False, "why": "wrong id"},
            ]}]}

        result = gate.key_audit(self.vault, self.task, {}, complete=complete)
        self.assertEqual(result["status"], "error")
        self.assertTrue(any(note.startswith("key audit failed") for note in result["notes"]))

    def test_section_without_question_text_is_a_note(self):
        self.write_key(self.key())
        result = gate.key_audit(self.vault, self.task, {}, complete=lambda prompt, schema: self.reply(False))
        self.assertEqual(result["status"], "skipped")
        self.assertTrue(any(note == "key audit skipped for section 1: no question text" for note in result["notes"]))


if __name__ == "__main__":
    unittest.main()
