import os
import shutil
import sys
import tempfile
import time
import unittest
from unittest import mock

HERE = os.path.dirname(os.path.abspath(__file__))
ENGINE = os.path.dirname(HERE)
APP = os.path.join(ENGINE, "app")
sys.path.insert(0, APP)
sys.path.insert(0, HERE)

from test_authoring_gate import (
    CHECK_PY, clean_env, init_vault, read_json, run_cli, snapshot, write_json, write_text)

import gate
import llm

WITNESS_42 = '''import sys

with open("solution.py", encoding="utf-8") as fh:
    text = fh.read()
if "ANSWER = 42" in text:
    sys.exit(0)
sys.exit(1)
'''

WEAK_CHECK_PY = '''import sys

try:
    with open("solution.py", encoding="utf-8") as fh:
        text = fh.read()
except OSError:
    text = ""
if "ANSWER =" in text:
    print("PASS")
    sys.exit(0)
print("FAIL: solution.py needs ANSWER")
sys.exit(1)
'''

SLOW_WRONG_CHECK_PY = '''import sys
import time

try:
    with open("solution.py", encoding="utf-8") as fh:
        text = fh.read()
except OSError:
    text = ""
if "ANSWER = 42" in text:
    print("PASS")
    sys.exit(0)
if "ANSWER = 7" in text:
    time.sleep(60)
print("FAIL")
sys.exit(1)
'''

MULTI_CHECK_PY = '''import sys

try:
    with open("a.py", encoding="utf-8") as fh:
        a = fh.read()
    with open("b.py", encoding="utf-8") as fh:
        b = fh.read()
except OSError:
    print("FAIL: missing file")
    sys.exit(1)
if "B_OK" in b and ("A_OK" in a or "A_BAD" in a):
    print("PASS")
    sys.exit(0)
print("FAIL")
sys.exit(1)
'''

MULTI_WITNESS_PY = '''import sys

try:
    with open("a.py", encoding="utf-8") as fh:
        a = fh.read()
    with open("b.py", encoding="utf-8") as fh:
        b = fh.read()
except OSError:
    sys.exit(1)
if "A_OK" in a and "B_OK" in b:
    sys.exit(0)
sys.exit(1)
'''

NESTED_CHECK_PY = '''import os
import sys

try:
    with open("solution.py", encoding="utf-8") as fh:
        text = fh.read()
except OSError:
    text = ""
nested = os.path.join("sub", "witness.py")
bad = False
if os.path.isfile(nested):
    with open(nested, encoding="utf-8") as fh:
        bad = "NESTED_BAD" in fh.read()
if "ANSWER = 42" in text and not bad:
    print("PASS")
    sys.exit(0)
print("FAIL")
sys.exit(1)
'''

NESTED_WITNESS_PY = '''import os
import sys

nested = os.path.join("sub", "witness.py")
if os.path.isfile(nested):
    with open(nested, encoding="utf-8") as fh:
        if "NESTED_BAD" in fh.read():
            sys.exit(1)
sys.exit(0)
'''

WITNESS_WRITES_IN_CWD = '''import os
import sys

os.makedirs("trace", exist_ok=True)
with open(os.path.join("trace", "witness.json"), "w", encoding="utf-8") as fh:
    fh.write("{}")
with open("trace_attempt.txt", "w", encoding="utf-8") as fh:
    fh.write("temp only")
with open("solution.py", encoding="utf-8") as fh:
    text = fh.read()
if "ANSWER = 42" in text:
    sys.exit(0)
sys.exit(1)
'''

WITNESS_TIMEOUT_WRONG = '''import sys
import time

with open("solution.py", encoding="utf-8") as fh:
    text = fh.read()
if "ANSWER = 42" in text:
    sys.exit(0)
time.sleep(60)
sys.exit(1)
'''


class VaultCase(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="edu4self-w2c-")
        self.addCleanup(shutil.rmtree, self.tmp, ignore_errors=True)
        self.vault, self.env = init_vault(self.tmp)
        patch = mock.patch.dict(os.environ, self.env, clear=False)
        patch.start()
        self.addCleanup(patch.stop)
        state = self.read_state()
        topic = state["topics"][0]
        self.topic_id = topic["id"]
        self.topic_path = topic.get("path") or topic["id"]

    def read_state(self):
        return read_json(os.path.join(self.vault, "_system", "state.json"))

    def write_state(self, state):
        write_json(os.path.join(self.vault, "_system", "state.json"), state)

    def task(self, task_id):
        for topic in self.read_state()["topics"]:
            for item in topic.get("queue") or []:
                if item.get("id") == task_id:
                    return item
        raise AssertionError("no task %s" % task_id)

    def add_task(self, task_id, **fields):
        state = self.read_state()
        task = {"id": task_id, "kind": "lesson", "status": "todo",
                "label": task_id, "title": task_id}
        task.update(fields)
        state["topics"][0]["queue"].append(task)
        self.write_state(state)
        return task

    def solutions_dir(self, task_id):
        return os.path.join(self.vault, "_system", "solutions",
                            *self.topic_path.split("/"), task_id)

    def wrong_dir(self, task_id):
        return os.path.join(self.vault, "_system", "wrong",
                            *self.topic_path.split("/"), task_id)

    def write_exercise(self, task_id, check_py=CHECK_PY, starter_files=None,
                       solution_files=None):
        rel = "%s/exercises/%s" % (self.topic_path, task_id)
        folder = os.path.join(self.vault, *rel.split("/"))
        os.makedirs(folder, exist_ok=True)
        write_text(os.path.join(folder, "check.py"), check_py)
        if starter_files is None:
            starter_files = {"solution.py": "ANSWER = 0\n"}
        for name, content in starter_files.items():
            write_text(os.path.join(folder, *name.split("/")), content)
        write_text(os.path.join(folder, "HINTS.md"), "## 1 - remember the number\n")
        sol = self.solutions_dir(task_id)
        os.makedirs(sol, exist_ok=True)
        if solution_files is None:
            solution_files = {"solution.py": "ANSWER = 42\n"}
        for name, content in solution_files.items():
            write_text(os.path.join(sol, *name.split("/")), content)
        return rel

    def add_exercise_task(self, task_id, **kwargs):
        rel = self.write_exercise(task_id, **kwargs)
        self.add_task(task_id, exercise=rel)
        return rel

    def add_wrong(self, task_id, name, files):
        cand = os.path.join(self.wrong_dir(task_id), name)
        os.makedirs(cand, exist_ok=True)
        for rel, content in files.items():
            write_text(os.path.join(cand, *rel.split("/")), content)
        return cand

    def test_no_wrong_directory_returns_empty_wrong_and_no_problems(self):
        task_id = "w2c-none"
        self.add_exercise_task(task_id)
        self.assertFalse(os.path.exists(self.wrong_dir(task_id)))
        result = gate.exercise_check(self.vault, self.task(task_id))
        self.assertIn("wrong", result)
        self.assertEqual(result["wrong"], [])
        self.assertEqual(result["problems"], [])
        self.assertEqual(result["starter"], "fails")
        self.assertEqual(result["reference"], "passes")

    def test_caught_wrong_solution_has_no_problems(self):
        task_id = "w2c-caught"
        self.add_exercise_task(task_id)
        self.add_wrong(task_id, "bad", {"witness.py": WITNESS_42,
                                        "solution.py": "ANSWER = 7\n"})
        result = gate.exercise_check(self.vault, self.task(task_id))
        self.assertEqual(result.get("wrong"), [{"name": "bad", "status": "caught"}])
        self.assertEqual(result["problems"], [])
        record = gate.gate_task(self.vault, task_id, {})
        self.assertEqual(record["status"], "ok", record)
        self.assertEqual(record["problems"], [])
        self.assertEqual(record["exercise"].get("wrong"),
                         [{"name": "bad", "status": "caught"}])

    def test_survived_wrong_solution_fails_gate_with_problem(self):
        task_id = "w2c-survived"
        witness = 'SPEC = "ANSWER = 0"\n' + WITNESS_42
        self.add_exercise_task(task_id, check_py=WEAK_CHECK_PY)
        self.add_wrong(task_id, "weak-wrong", {"witness.py": witness,
                                               "solution.py": "ANSWER = 7\n"})
        result = gate.exercise_check(self.vault, self.task(task_id))
        self.assertEqual(result.get("wrong"),
                         [{"name": "weak-wrong", "status": "survived"}])
        self.assertIn("wrong solution weak-wrong passes the checker", result["problems"])
        calls = []

        def complete(prompt, schema):
            calls.append((prompt, schema))
            return {"verdicts": [{"name": "weak-wrong", "required_by_spec": True,
                                  "honest_mistake": True,
                                  "why": "the answer must be 42"}]}

        record = gate.gate_task(self.vault, task_id, {}, complete=complete)
        self.assertEqual(record["status"], "fail", record)
        self.assertTrue(any(p == "wrong solution weak-wrong passes the checker"
                            for p in record["problems"]), record["problems"])
        self.assertEqual(len(calls), 1)

    def test_discarded_candidates_never_hold_task(self):
        task_id = "w2c-discards"
        self.add_exercise_task(task_id)
        cases = [
            ("ref_fails", {"witness.py": "import sys\nsys.exit(1)\n",
                           "solution.py": "ANSWER = 7\n"},
             "witness did not pass reference"),
            ("passes_wrong", {"witness.py": "import sys\nsys.exit(0)\n",
                              "solution.py": "ANSWER = 7\n"},
             "witness passed on wrong solution"),
            ("times_out", {"witness.py": WITNESS_TIMEOUT_WRONG,
                           "solution.py": "ANSWER = 7\n"},
             "witness timed out on wrong solution"),
            ("no_witness", {"solution.py": "ANSWER = 7\n"},
             "missing witness.py or replacement file"),
            ("no_replacement", {"witness.py": WITNESS_42},
             "missing witness.py or replacement file"),
            ("junk_only", {"witness.py": WITNESS_42,
                           "__pycache__/foo.pyc": "x",
                           ".DS_Store": "x"},
             "missing witness.py or replacement file"),
            ("has_check", {"witness.py": WITNESS_42,
                           "solution.py": "ANSWER = 7\n",
                           "check.py": "import sys\nsys.exit(1)\n"},
             "candidate cannot include check.py"),
        ]
        folder = os.path.join(self.vault, *("%s/exercises/%s" % (self.topic_path, task_id)).split("/"))
        before = snapshot(folder)
        with mock.patch.object(gate, "TIMEOUT", 2):
            for name, files, reason in cases:
                with self.subTest(name=name):
                    cand = self.add_wrong(task_id, name, files)
                    result = gate.exercise_check(self.vault, self.task(task_id))
                    self.assertEqual(result.get("wrong"), [
                        {"name": name, "status": "discarded", "reason": reason},
                    ])
                    self.assertEqual(result["problems"], [])
                    shutil.rmtree(cand)
        self.assertEqual(snapshot(folder), before)

    def test_dot_candidates_and_loose_files_are_ignored(self):
        task_id = "w2c-dots"
        self.add_exercise_task(task_id)
        self.add_wrong(task_id, ".hidden", {"witness.py": WITNESS_42,
                                            "solution.py": "ANSWER = 7\n"})
        write_text(os.path.join(self.wrong_dir(task_id), "loose.py"), "ANSWER = 7\n")
        result = gate.exercise_check(self.vault, self.task(task_id))
        self.assertIn("wrong", result)
        self.assertEqual(result["wrong"], [])
        self.assertEqual(result["problems"], [])

    def test_multi_file_reference_base_overlay_before_candidate(self):
        task_id = "w2c-multi"
        self.add_exercise_task(
            task_id,
            check_py=MULTI_CHECK_PY,
            starter_files={"a.py": 'VALUE = "A_0"\n', "b.py": 'B_VAL = "B_0"\n'},
            solution_files={"a.py": 'VALUE = "A_OK"\n', "b.py": 'B_VAL = "B_OK"\n'},
        )
        self.add_wrong(task_id, "broken_a", {
            "witness.py": MULTI_WITNESS_PY,
            "a.py": 'VALUE = "A_BAD"\n',
        })
        result = gate.exercise_check(self.vault, self.task(task_id))
        self.assertEqual(result["starter"], "fails")
        self.assertEqual(result["reference"], "passes")
        self.assertEqual(result.get("wrong"),
                         [{"name": "broken_a", "status": "survived"}])
        self.assertIn("wrong solution broken_a passes the checker", result["problems"])

    def test_nested_witness_py_is_preserved_as_replacement(self):
        task_id = "w2c-nested"
        self.add_exercise_task(task_id, check_py=NESTED_CHECK_PY)
        self.add_wrong(task_id, "nested", {
            "witness.py": NESTED_WITNESS_PY,
            "sub/witness.py": "NESTED_BAD = True\n",
        })
        result = gate.exercise_check(self.vault, self.task(task_id))
        self.assertEqual(result.get("wrong"),
                         [{"name": "nested", "status": "caught"}])
        self.assertEqual(result["problems"], [])

    def test_checker_timeout_on_proven_wrong_solution(self):
        task_id = "w2c-check-timeout"
        self.add_exercise_task(task_id, check_py=SLOW_WRONG_CHECK_PY)
        self.add_wrong(task_id, "slow", {"witness.py": WITNESS_42,
                                         "solution.py": "ANSWER = 7\n"})
        started = time.time()
        with mock.patch.object(gate, "TIMEOUT", 2):
            result = gate.exercise_check(self.vault, self.task(task_id))
        elapsed = time.time() - started
        self.assertLess(elapsed, 10)
        self.assertEqual(result.get("wrong"),
                         [{"name": "slow", "status": "timeout"}])
        self.assertEqual(result["problems"],
                         ["checker timed out on wrong solution slow after 2 s"])

    def test_discards_stay_out_of_notes_and_cli_prints_them(self):
        task_id = "w2c-notes"
        self.add_exercise_task(task_id)
        self.add_wrong(task_id, "w-discard", {
            "witness.py": "import sys\nsys.exit(0)\n",
            "solution.py": "ANSWER = 7\n",
        })
        record = gate.gate_task(self.vault, task_id, {})
        self.assertEqual(record["status"], "ok", record)
        self.assertEqual(record["exercise"].get("wrong"), [
            {"name": "w-discard", "status": "discarded",
             "reason": "witness passed on wrong solution"},
        ])
        self.assertEqual(record.get("notes"), [])
        for note in record.get("notes") or []:
            self.assertNotIn("w-discard", note)
            self.assertNotIn("discarded", note.lower())
        cli = run_cli(["gate", "--vault", self.vault, "--task", task_id], self.env)
        self.assertEqual(cli.returncode, 0, cli.stdout + cli.stderr)
        self.assertIn("discarded wrong solution w-discard: witness passed on wrong solution",
                      cli.stdout)

    def test_gate_task_with_exercise_none_still_works(self):
        task_id = "w2c-no-exercise"
        self.add_task(task_id)
        record = gate.gate_task(self.vault, task_id, {})
        self.assertEqual(record["status"], "ok", record)
        self.assertIsNone(record["exercise"])
        self.assertEqual(record["problems"], [])
        self.assertEqual(record.get("notes"), [])

    def test_touched_tasks_detects_wrong_solution_files(self):
        task_id = "w2c-touched"
        self.add_exercise_task(task_id)
        wrong_file = os.path.join(self.add_wrong(task_id, "w1", {
            "solution.py": "ANSWER = 7\n"}), "solution.py")
        old = time.time() - 3600
        for dirpath, _dirnames, names in os.walk(self.vault):
            for name in names:
                os.utime(os.path.join(dirpath, name), (old, old))
        since = time.time() - 60
        before_ids = {item.get("id") for topic in self.read_state()["topics"]
                      for item in topic.get("queue") or []}
        self.assertEqual(gate.touched_tasks(self.vault, since, before_ids), [])
        extra = os.path.join(os.path.dirname(wrong_file), "extra.py")
        write_text(extra, "X = 1\n")
        self.assertEqual(gate.touched_tasks(self.vault, since, before_ids), [task_id])
        os.remove(extra)
        write_text(os.path.join(os.path.dirname(wrong_file), "__pycache__", "x.pyc"), "x")
        write_text(os.path.join(os.path.dirname(wrong_file), ".hidden"), "x")
        self.assertEqual(gate.touched_tasks(self.vault, since, before_ids), [])
        os.utime(wrong_file, None)
        self.assertEqual(gate.touched_tasks(self.vault, since, before_ids), [task_id])

    def test_wrong_runs_leave_real_exercise_and_solutions_untouched(self):
        task_id = "w2c-untouched"
        rel = self.add_exercise_task(task_id)
        cand = self.add_wrong(task_id, "w", {
            "witness.py": WITNESS_WRITES_IN_CWD,
            "solution.py": "ANSWER = 7\n",
        })
        folder = os.path.join(self.vault, *rel.split("/"))
        sol = self.solutions_dir(task_id)
        before_folder = snapshot(folder)
        before_sol = snapshot(sol)
        before_cand = snapshot(cand)
        result = gate.exercise_check(self.vault, self.task(task_id))
        self.assertEqual(result.get("wrong"), [{"name": "w", "status": "caught"}])
        record = gate.gate_task(self.vault, task_id, {})
        self.assertEqual(record["status"], "ok", record)
        self.assertEqual(snapshot(folder), before_folder)
        self.assertEqual(snapshot(sol), before_sol)
        self.assertEqual(snapshot(cand), before_cand)
        self.assertFalse(os.path.exists(os.path.join(folder, "trace")))
        self.assertFalse(os.path.exists(os.path.join(folder, "trace_attempt.txt")))

    def test_overlay_candidate_contract(self):
        task_id = "w2c-overlay"
        self.add_task(task_id)
        expected = os.path.join(self.vault, "_system", "wrong",
                                *self.topic_path.split("/"), task_id)
        self.assertEqual(gate._wrong_path(self.vault, task_id), expected)
        cand = os.path.join(self.tmp, "cand")
        dest = os.path.join(self.tmp, "dest")
        write_text(os.path.join(cand, "witness.py"), "root")
        write_text(os.path.join(cand, "sub", "witness.py"), "nested")
        write_text(os.path.join(cand, "check.py"), "bad")
        write_text(os.path.join(cand, "a.py"), "a")
        write_text(os.path.join(cand, ".DS_Store"), "dot")
        write_text(os.path.join(cand, "__pycache__", "a.pyc"), "pyc")
        os.makedirs(dest, exist_ok=True)
        gate._overlay_candidate(cand, dest, include_witness=False)
        files = sorted(os.path.relpath(os.path.join(root, name), dest)
                       for root, _dirs, names in os.walk(dest) for name in names)
        self.assertEqual(files, [os.path.join("a.py"), os.path.join("sub", "witness.py")])
        gate._overlay_candidate(cand, dest, include_witness=True)
        files = sorted(os.path.relpath(os.path.join(root, name), dest)
                       for root, _dirs, names in os.walk(dest) for name in names)
        self.assertEqual(files, [os.path.join("a.py"), os.path.join("sub", "witness.py"),
                                 os.path.join("witness.py")])


class PureCase(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="edu4self-w2c-pure-")
        self.addCleanup(shutil.rmtree, self.tmp, ignore_errors=True)
        patch = mock.patch.dict(os.environ, clean_env(self.tmp), clear=False)
        patch.start()
        self.addCleanup(patch.stop)

    def test_claude_args_locks_wrong_dir_for_fenced_kinds_only(self):
        def denied(kind):
            args = llm.claude_args("do work", None, kind)
            self.assertIn("--disallowedTools", args)
            return args[args.index("--disallowedTools") + 1].split(",")

        for kind in ("grade", "first"):
            rules = denied(kind)
            for tool in ("Edit", "Write", "MultiEdit"):
                self.assertIn("%s(./_system/wrong/**)" % tool, rules)
        chat = denied("chat")
        self.assertFalse(any("_system/wrong" in rule for rule in chat), chat)

    def test_start_repair_prompt_strengthens_checker_and_never_weakens_wrong(self):
        captured = {}

        def fake_spawn(prompt, resume, kind):
            captured["prompt"] = prompt
            captured["resume"] = resume
            captured["kind"] = kind
            raise OSError("stop before spawning")

        with mock.patch.object(llm, "ROOT", self.tmp):
            with mock.patch.object(llm, "claude_event"):
                with mock.patch.object(llm, "_spawn_author", side_effect=fake_spawn):
                    ok = llm._start_repair(
                        "session-1", [("task-1", ["wrong solution w1 passes the checker"])])
        self.assertFalse(ok)
        prompt = captured["prompt"]
        self.assertIn("task-1", prompt)
        self.assertIn("wrong solution w1 passes the checker", prompt)
        lower = prompt.lower()
        self.assertIn("check.py", lower)
        self.assertIn("strengthen", lower)
        self.assertIn("wrong solution", lower)
        self.assertIn("weaken", lower)
        self.assertTrue(any(phrase in lower for phrase in (
            "never delete", "do not delete", "never remove", "do not remove")))
        self.assertTrue("delete" in lower or "remove" in lower)


if __name__ == "__main__":
    unittest.main()
