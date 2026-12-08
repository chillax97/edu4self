"""The grader checklist: missed points stay separate, the prompt asks for them, and the protocol copies match."""
import json
import os
import re
import shutil
import sys
import tempfile
import unittest
from datetime import datetime, timezone

HERE = os.path.dirname(os.path.abspath(__file__))
ENGINE = os.path.dirname(HERE)
APP = os.path.join(ENGINE, "app")
sys.path.insert(0, APP)

import grader  # noqa: E402

NOW = datetime(2026, 6, 1, 12, 0, 0, tzinfo=timezone.utc)

FAKE_CLAUDE = r'''#!/usr/bin/env python3
import json
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
args = sys.argv[1:]

if "--help" in args or "-h" in args:
    print("Usage: fake-claude\n\nCommands:\n  auth    Manage authentication\n  doctor  Check the installation")
    sys.exit(0)

if args[:2] == ["auth", "status"]:
    print(json.dumps({"loggedIn": True, "authMethod": "claude.ai"}))
    sys.exit(0)

try:
    with open(os.path.join(HERE, "response.json"), encoding="utf-8") as fh:
        data = json.load(fh)
except (OSError, ValueError):
    data = {}

print(json.dumps({
    "type": "result",
    "subtype": "success",
    "is_error": False,
    "session_id": "bp-s1-run",
    "modelUsage": {"fake-model": {"input_tokens": 1}},
    "structured_output": data,
}))
'''

KEY_TEXT = """# Answer key: sp-01

## 1. Question 1

Skill: skill-alpha

Required:
- 1a. First required point.
- 1b. Second required point.

## 2. Question 2

Skill: none

Required:
- 2a. Third required point.

## 3. Question 3

Skill: none

Required:
- 3a. Fourth required point.
"""


def write_text(path, text):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w", encoding="utf-8") as fh:
        fh.write(text)


def write_json(path, value):
    write_text(path, json.dumps(value))


def make_graph(topic_id):
    return {
        "schema": 1,
        "topic": topic_id,
        "version": 1,
        "regions": [{"code": "A", "name": "Core"}],
        "skills": [
            {"id": "skill-alpha", "name": "Alpha", "region": "A", "can": "Demonstrate alpha.", "requires": []},
            {"id": "skill-beta", "name": "Beta", "region": "A", "can": "Demonstrate beta.", "requires": []},
        ],
        "changes": [{"version": 1, "date": "2026-06-01", "why": "Initial."}],
    }


def make_entry(entry_id="a1"):
    return {
        "id": entry_id,
        "ts": "2026-06-01T10:00:00+00:00",
        "topic": "spanish",
        "task": "sp-01",
        "kind": "answers",
        "honor": True,
        "fields": {"1. Prompt 1": "My answer from memory."},
        "note": "",
        "title": "",
    }


def make_vault(root, entry=None):
    vault = os.path.join(root, "vault")
    state = {
        "schema": 2,
        "updated": "2026-06-01T09:00:00+00:00",
        "learner": "Kim",
        "pace": {"hours_per_step": 2},
        "coach": {"date": "2026-06-01", "headline": "Welcome.", "body": "Start.", "voices": []},
        "topics": [{
            "id": "spanish",
            "title": "Spanish",
            "tagline": "Learn Spanish.",
            "path": "spanish",
            "color": "#13a38b",
            "phase": "Core",
            "block": "lessons",
            "milestones": [{
                "id": "M1",
                "title": "Milestone 1",
                "goal": "Reach the goal",
                "estimate": "1 lesson",
                "status": "active",
                "steps": [{"title": "Step 1", "done": False, "current": True}],
            }],
            "queue": [{
                "id": "sp-01",
                "kind": "lesson",
                "status": "todo",
                "label": "sp-01",
                "title": "Title sp-01",
                "why": "Why sp-01",
                "href": "/vault/spanish/sp-01.md",
                "effort": "10 min",
                "submit": {"type": "answers", "intro": "Answer from memory.", "fields": ["1. Prompt 1"]},
            }],
        }],
        "linked_topics": [],
    }
    write_json(os.path.join(vault, "_system", "state.json"), state)
    write_json(os.path.join(vault, "spanish", "graph.json"), make_graph("spanish"))
    write_text(os.path.join(vault, "_system", "keys", "spanish", "sp-01.md"), KEY_TEXT)
    write_text(os.path.join(vault, "_system", "inbox.jsonl"),
               json.dumps(entry or make_entry()) + "\n")
    return vault


class BpS1Test(unittest.TestCase):
    def setUp(self):
        self.root = tempfile.mkdtemp(prefix="edu4self-bp-s1-")
        self.addCleanup(shutil.rmtree, self.root, ignore_errors=True)
        self.bin = os.path.join(self.root, "bin")
        os.makedirs(self.bin)
        self.fake = os.path.join(self.bin, "fake_claude.py")
        write_text(self.fake, FAKE_CLAUDE)
        os.chmod(self.fake, 0o755)
        self.env = dict(
            os.environ,
            EDU4SELF_CLAUDE=self.fake,
            EDU4SELF_LLM_CONFIG=os.path.join(self.root, "no-llm.json"),
            EDU4SELF_CODEX=os.path.join(self.root, "no-codex"),
            EDU4SELF_GEMINI=os.path.join(self.root, "no-gemini"),
            EDU4SELF_NO_UPDATE_CHECK="1",
        )
        self.env.pop("EDU4SELF_VAULT", None)
        self.env.pop("EDU4SELF_PORT", None)

    def respond(self, title="Not yet.", questions=None, follow_up=None):
        write_json(os.path.join(self.bin, "response.json"), {
            "title": title,
            "detail": "Checked against the key.",
            "questions": questions or [],
            "follow_up": follow_up,
        })

    def grade(self, vault):
        return grader.grade_attempt(vault, "a1", {}, now=NOW, env=self.env)

    def read_grades(self, vault):
        path = os.path.join(vault, "_system", "grades.jsonl")
        with open(path, encoding="utf-8") as fh:
            return [json.loads(line) for line in fh if line.strip()]

    def test_01_grader_schema(self):
        for qid_key, qid_value, point_ids in (
            ("n", 1, ["1a", "1b"]),
            ("recall", "r12", ["2a", "2b"]),
        ):
            schema = grader._question_item_schema(qid_key, qid_value, point_ids)
            properties = schema.get("properties") or {}
            self.assertIn("missing", properties, "question item schema must offer an optional missing object")
            missing = properties["missing"]
            self.assertEqual(missing.get("type"), "object")
            self.assertEqual(set(missing.get("properties") or {}), set(point_ids))
            for point_id in point_ids:
                self.assertEqual(missing["properties"][point_id], {"type": "string"})
            self.assertIs(missing.get("additionalProperties"), False)
            self.assertNotIn("missing", schema.get("required") or [])
            self.assertEqual(set(missing.get("required") or []), set())

    def test_02_grader_prompt(self):
        prompt = grader._build_grade_prompt(make_entry(), KEY_TEXT, "")
        self.assertIn('"missing"', prompt)
        self.assertIn("140", prompt)
        self.assertIn("false", prompt)
        self.assertIn("You named the two strengths but not which one rereading raises.", prompt)
        self.assertIn("never quote the key", prompt.lower())

    def test_03_validation_drops_true_and_unknown_and_cuts_140(self):
        long_line = ("M" * 200)
        self.respond(questions=[
            {"n": 1, "points": {"1a": False, "1b": True}, "errors": [], "unsure": False,
             "missing": {"1a": long_line, "1b": "a true point must be dropped", "9z": "not in this item"}},
            {"n": 2, "points": {"2a": False}, "errors": [], "unsure": False,
             "missing": "not an object"},
            {"n": 3, "points": {"3a": True}, "errors": [], "unsure": False},
        ])
        vault = make_vault(self.root)
        result = self.grade(vault)
        event = result["grade"]
        questions = event["questions"]
        self.assertEqual(questions[0]["missing"], {"1a": long_line[:140]})
        self.assertEqual(len(questions[0]["missing"]["1a"]), 140)
        self.assertEqual(questions[2].get("missing") or {}, {})
        self.assertIs(event["passed"], False)
        self.assertEqual([q["outcome"] for q in questions], ["missed", "missed", "met"])

    def test_04_record_keeps_missing_and_progress_ignores_it(self):
        response_missing = [
            {"n": 1, "points": {"1a": False, "1b": True}, "errors": [], "unsure": False,
             "missing": {"1a": "You left out what the first point asks for."}},
            {"n": 2, "points": {"2a": True}, "errors": [], "unsure": False},
            {"n": 3, "points": {"3a": True}, "errors": [], "unsure": False},
        ]
        response_plain = [
            {"n": 1, "points": {"1a": False, "1b": True}, "errors": [], "unsure": False},
            {"n": 2, "points": {"2a": True}, "errors": [], "unsure": False},
            {"n": 3, "points": {"3a": True}, "errors": [], "unsure": False},
        ]
        vault_with = make_vault(self.root)
        self.respond(questions=response_missing)
        with_missing = self.grade(vault_with)
        other_root = os.path.join(self.root, "other")
        os.makedirs(other_root)
        vault_plain = make_vault(other_root)
        self.respond(questions=response_plain)
        plain = self.grade(vault_plain)

        kept = with_missing["grade"]["questions"][0]
        self.assertEqual(kept["missing"], {"1a": "You left out what the first point asks for."})
        self.assertEqual(with_missing["grade"]["questions"][2].get("missing") or {}, {})
        stored = self.read_grades(vault_with)[-1]
        self.assertEqual(stored["questions"], with_missing["grade"]["questions"])
        self.assertIs(with_missing["grade"]["passed"], plain["grade"]["passed"])
        self.assertEqual([q["outcome"] for q in with_missing["grade"]["questions"]],
                         [q["outcome"] for q in plain["grade"]["questions"]])
        self.assertEqual(self.stable_progress(with_missing["progress"]),
                         self.stable_progress(plain["progress"]))

    @staticmethod
    def stable_progress(value):
        text = json.dumps(value, sort_keys=True)
        text = re.sub(r"g-[0-9a-f]{10}", "g-id", text)
        return json.loads(text)

    def test_06_protocol_documents_missing_and_is_copied(self):
        main_path = os.path.join(ENGINE, "docs", "PROTOCOL.md")
        copy_path = os.path.join(ENGINE, "plugin", "skills", "check-inbox", "PROTOCOL.md")
        with open(main_path, "rb") as fh:
            main_bytes = fh.read()
        with open(copy_path, "rb") as fh:
            copy_bytes = fh.read()
        self.assertEqual(copy_bytes, main_bytes,
                         "plugin/skills/check-inbox/PROTOCOL.md must be a byte-for-byte copy")
        text = main_bytes.decode("utf-8")
        start = text.find("- `questions`")
        self.assertGreaterEqual(start, 0, "PROTOCOL.md must describe the questions in a grade record")
        end = text.find("Never in it", start)
        self.assertGreater(end, start, "PROTOCOL.md must end the questions list with the forbidden fields")
        self.assertIn("missing", text[start:end],
                      "the questions description must document the optional missing object")


CASES = [
    ("1", "grader schema (missing object per point, optional, additionalProperties false)",
     "test_01_grader_schema"),
    ("2", "grader prompt rule for missing lines (140 chars, example, never quote the key)",
     "test_02_grader_prompt"),
    ("3", "validation drops true/unknown ids, cuts strings to 140, tolerates malformed or absent missing",
     "test_03_validation_drops_true_and_unknown_and_cuts_140"),
    ("4", "grade record keeps missing; passed, outcomes and progress ignore it",
     "test_04_record_keeps_missing_and_progress_ignores_it"),
    ("6", "PROTOCOL.md documents the optional field and the plugin copy is byte for byte",
     "test_06_protocol_documents_missing_and_is_copied"),
]


def main():
    failed = 0
    for item, label, name in CASES:
        case = BpS1Test(name)
        result = unittest.TestResult()
        case.run(result)
        if result.skipped:
            print("SKIP %s: %s: %s" % (item, label, result.skipped[0][1]))
        elif result.wasSuccessful():
            print("PASS %s: %s" % (item, label))
        else:
            failed += 1
            detail = result.failures[0][1] if result.failures else result.errors[0][1]
            lines = [line.strip() for line in detail.strip().splitlines() if line.strip()]
            print("FAIL %s: %s: %s" % (item, label, lines[-1] if lines else "failed"))
    total = len(CASES)
    print("%d/%d PASS" % (total - failed, total))
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
