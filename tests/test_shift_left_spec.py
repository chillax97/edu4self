import argparse
import contextlib
import importlib.machinery
import importlib.util
import io
import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from unittest import mock

HERE = os.path.dirname(os.path.abspath(__file__))
ENGINE = os.path.dirname(HERE)
APP = os.path.join(ENGINE, "app")
CLI = os.path.join(ENGINE, "edu4self")
VALIDATE = os.path.join(APP, "validate_state.py")
PROTOCOL = os.path.join(ENGINE, "docs", "PROTOCOL.md")
CHECK_INBOX_PROTOCOL = os.path.join(ENGINE, "plugin", "skills", "check-inbox", "PROTOCOL.md")
WRITE_PROBE = os.path.join(ENGINE, "plugin", "skills", "write-probe", "SKILL.md")
WRITE_LESSON = os.path.join(ENGINE, "plugin", "skills", "write-lesson", "SKILL.md")
CODE_QUESTION_RULE = (
    "When the key grades the learner's code, the question asks for that code and its rules, "
    "not only the checker's last line. Show the form of that line on the page."
)
sys.path.insert(0, APP)

import gate

loader = importlib.machinery.SourceFileLoader("edu4self_shift_left_spec_cli", CLI)
cli = importlib.util.module_from_spec(importlib.util.spec_from_loader("edu4self_shift_left_spec_cli", loader))
loader.exec_module(cli)


def write_text(path, text):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w", encoding="utf-8") as fh:
        fh.write(text)


def write_json(path, data):
    write_text(path, json.dumps(data, indent=1))


def read_json(path):
    with open(path, encoding="utf-8") as fh:
        return json.load(fh)


def read_text(path):
    with open(path, encoding="utf-8") as fh:
        return fh.read()


def clean_env(tmp):
    env = dict(
        os.environ,
        EDU4SELF_CONFIG_HOME=os.path.join(tmp, "cfg"),
        HOME=tmp,
        CLAUDE_CONFIG_DIR=os.path.join(tmp, "claude"),
        EDU4SELF_NO_UPDATE_CHECK="1",
    )
    env.pop("EDU4SELF_PORT", None)
    env.pop("EDU4SELF_VAULT", None)
    for key, name in (("EDU4SELF_CLAUDE", "no-claude"), ("EDU4SELF_CODEX", "no-codex"),
                      ("EDU4SELF_GEMINI", "no-gemini"), ("EDU4SELF_LLM_CONFIG", "no-llm.json")):
        env[key] = os.path.join(tmp, name)
    return env


class GateSourcesTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="edu4self-w2g-gate-")
        self.addCleanup(shutil.rmtree, self.tmp, ignore_errors=True)
        self.vault = os.path.join(self.tmp, "vault")

    def write_state(self, task):
        write_json(os.path.join(self.vault, "_system", "state.json"), {
            "schema": 2,
            "topics": [{"id": "topic", "path": "topic", "queue": [task]}],
        })

    def lesson_task(self, href, task_id="t1"):
        return {
            "id": task_id,
            "kind": "lesson",
            "status": "todo",
            "label": task_id,
            "title": task_id,
            "href": href,
            "submit": {"type": "answers", "fields": ["Warm-up question", "Question two"]},
        }

    def test_taught_source_cap_is_80000(self):
        self.assertEqual(gate.TAUGHT_SOURCE_CAP, 80000)

    def test_refresher_outside_lessons_includes_same_number_lesson(self):
        write_text(os.path.join(self.vault, "topic", "refreshers", "0006-kv-cache.html"),
                   "<html><body><p>REFRESHER BODY</p></body></html>")
        write_text(os.path.join(self.vault, "topic", "lessons", "0005-earlier.html"),
                   "<html><body><p>LESSON FIVE</p></body></html>")
        write_text(os.path.join(self.vault, "topic", "lessons", "0006-the-kv-cache.html"),
                   "<html><body><p>LESSON SIX THE</p></body></html>")
        write_text(os.path.join(self.vault, "topic", "lessons", "0007-later.html"),
                   "<html><body><p>LESSON SEVEN</p></body></html>")
        task = self.lesson_task("/vault/topic/refreshers/0006-kv-cache.html")
        self.write_state(task)
        entries, dropped = gate._taught_sources_with_dropped(self.vault, task)
        self.assertEqual(dropped, [])
        kinds = {name: kind for kind, name, _text in entries}
        self.assertEqual(kinds.get("0006-kv-cache.html"), "current")
        self.assertEqual(kinds.get("0006-the-kv-cache.html"), "earlier")
        self.assertEqual(kinds.get("0005-earlier.html"), "earlier")
        self.assertNotIn("0007-later.html", kinds)
        direct = gate._taught_sources(self.vault, task)
        self.assertEqual(direct, entries)
        names = [name for kind, name, _text in direct if kind == "earlier"]
        self.assertEqual(names, ["0005-earlier.html", "0006-the-kv-cache.html"])

    def test_page_inside_lessons_excludes_itself_and_later(self):
        write_text(os.path.join(self.vault, "topic", "lessons", "0005-earlier.html"),
                   "<html><body><p>LESSON FIVE</p></body></html>")
        write_text(os.path.join(self.vault, "topic", "lessons", "0006-kv-cache.html"),
                   "<html><body><p>LESSON SIX SHORT</p></body></html>")
        write_text(os.path.join(self.vault, "topic", "lessons", "0006-the-kv-cache.html"),
                   "<html><body><p>LESSON SIX THE</p></body></html>")
        write_text(os.path.join(self.vault, "topic", "lessons", "0007-later.html"),
                   "<html><body><p>LESSON SEVEN</p></body></html>")
        task = self.lesson_task("/vault/topic/lessons/0006-kv-cache.html")
        self.write_state(task)
        entries, dropped = gate._taught_sources_with_dropped(self.vault, task)
        self.assertEqual(dropped, [])
        names = [name for kind, name, _text in entries if kind == "earlier"]
        self.assertEqual(names, ["0005-earlier.html"])
        self.assertEqual(gate._taught_sources(self.vault, task), entries)

    def test_over_cap_reports_dropped_earlier_lessons(self):
        write_text(os.path.join(self.vault, "topic", "lessons", "0003-current.html"),
                   "<html><body><p>CURR</p></body></html>")
        write_text(os.path.join(self.vault, "topic", "lessons", "0001-first.html"),
                   "<html><body><p>%s</p></body></html>" % ("A" * 100))
        write_text(os.path.join(self.vault, "topic", "lessons", "0002-second.html"),
                   "<html><body><p>%s</p></body></html>" % ("B" * 100))
        task = self.lesson_task("/vault/topic/lessons/0003-current.html")
        self.write_state(task)
        with mock.patch.object(gate, "TAUGHT_SOURCE_CAP", 150):
            entries, dropped = gate._taught_sources_with_dropped(self.vault, task)
        self.assertEqual(dropped, ["0001-first.html"])
        self.assertEqual([name for kind, name, _text in entries if kind == "earlier"],
                         ["0002-second.html"])
        with mock.patch.object(gate, "TAUGHT_SOURCE_CAP", 50):
            entries, dropped = gate._taught_sources_with_dropped(self.vault, task)
        self.assertEqual(dropped, ["0001-first.html", "0002-second.html"])
        self.assertEqual([name for kind, name, _text in entries if kind == "earlier"], [])

    def test_taught_audit_notes_dropped_lessons(self):
        write_text(os.path.join(self.vault, "topic", "lessons", "0003-current.html"),
                   "<html><body><p>CURR</p></body></html>")
        write_text(os.path.join(self.vault, "topic", "lessons", "0001-first.html"),
                   "<html><body><p>%s</p></body></html>" % ("A" * 100))
        write_text(os.path.join(self.vault, "topic", "lessons", "0002-second.html"),
                   "<html><body><p>%s</p></body></html>" % ("B" * 100))
        task = self.lesson_task("/vault/topic/lessons/0003-current.html")
        self.write_state(task)
        write_text(os.path.join(self.vault, "_system", "keys", "topic", "t1.md"),
                   "# Answer key: t1\n\n## 2. Question two\n\nSkill: skill-a\n\nRequired:\n"
                   "- 2a. A pair holds two currencies.\n")

        def complete(body, schema):
            return {"sections": [{"n": 2, "points": [
                {"id": "2a", "taught": True, "why": "taught"}]}]}, {
                "agent": "fake", "model": "fake-fast", "session": "fake-session"}

        with mock.patch.object(gate, "TAUGHT_SOURCE_CAP", 50):
            result = gate.taught_audit(self.vault, task, {"llm": {"fast_model": "fake-fast"}},
                                       complete=complete)
        self.assertEqual(result["status"], "ok", result)
        note_text = " ".join(result["notes"])
        self.assertIn("0001-first.html", note_text)
        self.assertIn("0002-second.html", note_text)
        self.assertIn("dropped", note_text)


class GateCliNotesTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="edu4self-w2g-cli-")
        self.addCleanup(shutil.rmtree, self.tmp, ignore_errors=True)
        self.vault = os.path.join(self.tmp, "vault")
        write_json(os.path.join(self.vault, "_system", "state.json"),
                   {"schema": 2, "topics": []})
        patch = mock.patch.dict(os.environ, clean_env(self.tmp), clear=True)
        patch.start()
        self.addCleanup(patch.stop)

    def test_fail_prints_notes_and_exits_one(self):
        record = {
            "task": "t1",
            "at": "2026-01-01T00:00:00+00:00",
            "status": "fail",
            "exercise": None,
            "key_audit": {"status": "ok", "flagged": [], "problems": [], "notes": [],
                          "votes": [], "splits": []},
            "taught_audit": {"status": "ok", "flagged": [], "problems": [], "notes": [],
                             "votes": [], "splits": []},
            "step_trace": {"problems": []},
            "problems": ["section 2 point 2a is tested but not taught: no"],
            "notes": ["taught audit dropped earlier lesson(s) over cap: 0001-first.html",
                      "second note"],
        }
        with mock.patch.object(gate, "gate_task", return_value=record) as patched:
            out = io.StringIO()
            with contextlib.redirect_stdout(out):
                code = cli.cmd_gate(argparse.Namespace(vault=self.vault, task=["t1"], port=None))
        text = out.getvalue()
        self.assertEqual(patched.call_count, 1)
        self.assertEqual(code, 1, text)
        self.assertIn("t1: FAILED:", text)
        note_lines = [line for line in text.splitlines() if "note:" in line]
        self.assertTrue(any("0001-first.html" in line for line in note_lines), text)
        self.assertTrue(any("second note" in line for line in note_lines), text)
        self.assertLess(text.find("t1: FAILED:"), text.find("0001-first.html"))


class ProbeMarkdownValidationTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="edu4self-w2g-probe-")
        self.addCleanup(shutil.rmtree, self.tmp, ignore_errors=True)
        self.env = clean_env(self.tmp)
        self.vault = os.path.join(self.tmp, "vault")
        res = subprocess.run(
            [sys.executable, CLI, "init", self.vault, "--name", "Kim", "--port", "4800"],
            env=self.env, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
            stderr=subprocess.PIPE, encoding="utf-8", timeout=60,
        )
        self.assertEqual(res.returncode, 0, res.stdout + res.stderr)

    def validate(self):
        res = subprocess.run(
            [sys.executable, VALIDATE, self.vault], stdout=subprocess.PIPE,
            stderr=subprocess.PIPE, encoding="utf-8", timeout=60,
        )
        return res.returncode, res.stdout + res.stderr

    def put_probe(self, relpath, content, fields, task_id="spec-probe-01"):
        write_text(os.path.join(self.vault, *relpath.split("/")), content)
        state_path = os.path.join(self.vault, "_system", "state.json")
        state = read_json(state_path)
        state["topics"][0]["queue"] = [{
            "id": task_id,
            "kind": "probe",
            "status": "todo",
            "label": "Quick check",
            "title": "Quick check",
            "href": "/vault/" + relpath,
            "submit": {"type": "answers", "intro": "From memory.",
                       "fields": list(fields)},
        }]
        write_json(state_path, state)
        return task_id

    def test_rejects_shortened_question(self):
        page = ("## Questions\n\n"
                "1. Why does a binary search need a sorted list? Explain in one sentence.\n"
                "2. What does a stack do that a queue does not?\n")
        fields = ["1. Why does a binary search need a sorted list?",
                  "2. What does a stack do that a queue does not?"]
        task_id = self.put_probe("how-learning-works/probes/0002-spec.md", page, fields)
        rc, out = self.validate()
        self.assertNotEqual(rc, 0, out)
        self.assertIn(task_id, out)
        self.assertIn("Why does a binary search need a sorted list?", out)

    def test_rejects_reworded_question(self):
        page = ("## Questions\n\n"
                "1. When did you last test yourself without looking at the material?\n")
        fields = ["1. When did you last test yourself without looking at your notes?"]
        task_id = self.put_probe("how-learning-works/probes/0002-spec.md", page, fields)
        rc, out = self.validate()
        self.assertNotEqual(rc, 0, out)
        self.assertIn(task_id, out)

    def test_accepts_multiline_question_word_for_word(self):
        page = ("## Questions\n\n"
                "1. Explain why `halving` finds a bug:\n\n"
                "   (a) what each comparison rules out;\n"
                "   (b) why the range still shrinks.\n\n"
                "   Give one example from the page.\n"
                "2. What is a queue?\n")
        joined = ("Explain why halving finds a bug: (a) what each comparison rules out; "
                  "(b) why the range still shrinks. Give one example from the page.")
        self.put_probe("how-learning-works/probes/0002-spec.md", page,
                       ["1. " + joined, "2. What is a queue?"])
        rc, out = self.validate()
        self.assertEqual(rc, 0, out)
        with_backticks = ("Explain why `halving` finds a bug: (a) what each comparison rules out; "
                          "(b) why the range still shrinks. Give one example from the page.")
        self.put_probe("how-learning-works/probes/0002-spec.md", page,
                       ["1. " + with_backticks, "2. What is a queue?"])
        rc, out = self.validate()
        self.assertEqual(rc, 0, out)

    def test_accepts_backtick_difference(self):
        page = ("## Questions\n\n"
                "1. Why does `halving` need the list sorted?\n")
        self.put_probe("how-learning-works/probes/0002-spec.md", page,
                       ["1. Why does halving need the list sorted?"])
        rc, out = self.validate()
        self.assertEqual(rc, 0, out)

    def test_ignores_fenced_code_block_under_question(self):
        page = ("## Questions\n\n"
                "1. What does this code print?\n"
                "```\n"
                "1. This is a comment, not a question\n"
                "print(\"hello\")\n"
                "```\n"
                "2. Name one rule of this code.\n")
        self.put_probe("how-learning-works/probes/0002-spec.md", page,
                       ["1. What does this code print?", "2. Name one rule of this code."])
        rc, out = self.validate()
        self.assertEqual(rc, 0, out)
        self.put_probe("how-learning-works/probes/0002-spec.md", page,
                       ["1. This is a comment, not a question"])
        rc, out = self.validate()
        self.assertNotEqual(rc, 0, out)
        self.put_probe("how-learning-works/probes/0002-spec.md", page,
                       ['1. What does this code print? print("hello")'])
        rc, out = self.validate()
        self.assertNotEqual(rc, 0, out)

    def test_skips_markdown_without_questions_heading(self):
        page = ("# Study notes\n\n"
                "## Practice\n\n"
                "1. This is a note, not a probe question.\n")
        self.put_probe("how-learning-works/probes/0002-spec.md", page,
                       ["1. Something entirely different."])
        rc, out = self.validate()
        self.assertEqual(rc, 0, out)

    def test_skips_markdown_questions_without_numbered_items(self):
        page = "## Questions\n\nNo numbered questions here.\n"
        self.put_probe("how-learning-works/probes/0002-spec.md", page, ["1. Anything"])
        rc, out = self.validate()
        self.assertEqual(rc, 0, out)

    def test_template_probe_fields_match_page_and_vault_passes(self):
        expected = [
            "1. When you want to remember something you read, what do you usually do afterwards?",
            "2. When did you last test yourself on something without looking at the material? What was it?",
            "3. Think of something you studied hard and then forgot. How did you study it?",
            "4. How long are your usual study sessions, and how often do you have one?",
            "5. What do you want to learn next, and why?",
        ]
        state = read_json(os.path.join(self.vault, "_system", "state.json"))
        probe = None
        for topic in state["topics"]:
            for task in topic.get("queue") or []:
                if task.get("id") == "hlw-probe-01":
                    probe = task
        self.assertIsNotNone(probe)
        self.assertEqual(probe["submit"]["fields"], expected)
        page = read_text(os.path.join(self.vault, "how-learning-works", "probes",
                                      "0001-how-you-study-now.md"))
        for field in expected:
            self.assertIn(field, page)
        rc, out = self.validate()
        self.assertEqual(rc, 0, out)


class ShiftLeftAuthoringDocsTest(unittest.TestCase):
    def test_write_probe_skill_asks_one_claim_each(self):
        phrase = "each checkable yes or no, one claim each, and only what the question asks for"
        self.assertTrue(phrase in read_text(WRITE_PROBE), "missing: " + phrase)

    def test_write_lesson_skill_requires_code_and_rules_question(self):
        text = read_text(WRITE_LESSON)
        self.assertTrue(CODE_QUESTION_RULE in text, "missing: " + CODE_QUESTION_RULE)

    def test_protocol_has_code_question_rule_and_redo_note(self):
        text = read_text(PROTOCOL)
        self.assertTrue(CODE_QUESTION_RULE in text, "missing: " + CODE_QUESTION_RULE)
        self.assertTrue("## 7. Answer keys" in text, "missing section 7")
        section = text.split("## 7. Answer keys", 1)[1].split("## 8.", 1)[0]
        self.assertTrue("**Taught before tested.**" in section, "missing taught-before-tested paragraph")
        para = section.split("**Taught before tested.**", 1)[1].split("\n\n", 1)[0].lower()
        self.assertRegex(para, r"redo[^.]*\binclude\b[^.]*re-?teach")

    def test_check_inbox_protocol_is_byte_identical_to_protocol(self):
        with open(PROTOCOL, "rb") as fh:
            doc = fh.read()
        with open(CHECK_INBOX_PROTOCOL, "rb") as fh:
            inbox = fh.read()
        self.assertEqual(doc, inbox)


if __name__ == "__main__":
    unittest.main()
