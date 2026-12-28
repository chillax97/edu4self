import json
import os
import shutil
import sys
import tempfile
import unittest
from datetime import datetime, timezone

HERE = os.path.dirname(os.path.abspath(__file__))
ENGINE = os.path.dirname(HERE)
APP = os.path.join(ENGINE, "app")
sys.path.insert(0, APP)
sys.path.insert(0, HERE)

import grader

NOW = datetime(2026, 6, 1, 12, 0, 0, tzinfo=timezone.utc)

KEY_TEXT = """# Answer key: sp-01

## 1. Question one

Skill: skill-alpha

Required:
- 1a. First required point.
"""

FIELDS = ["1. Prompt 1"]

ERRORS_RULE = (
    '- "errors" holds only wrong claims that block the pass. A wrong claim blocks when it '
    'contradicts a required point or criterion, when it is a wrong answer or wrong reason for '
    'something a required point or criterion asks, or when it matches a specific mistake listed '
    'under "Wrong answers to watch for". Write each as a short string; use [] when none.'
)
SIDE_REMARK_RULE = (
    '- Any other wrong claim is a side remark. Correct it in "detail" in one plain sentence and '
    'leave it out of "errors". A side remark never makes a point false and never makes the answer '
    '"unsure".'
)
DISTINGUISH_RULE = (
    "- To tell them apart, ask: is this claim part of the learner's answer to what a required "
    "point or criterion asks? If yes, it blocks, even when every point is also met. If no, it is "
    'a side remark. A general line in the key such as "Anything that contradicts the notes" does '
    "not turn a side remark into an error."
)
OLD_ERRORS_RULE = (
    '- Put every factual error, wrong claim or missing correction in "errors" as a short string; '
    "use [] when none."
)
NEW_NOT_YET_RULE = (
    "- A missing required point, a skipped part or any entry in errors is a plain not-yet: unsure false."
)
OLD_NOT_YET_RULE = (
    "- A missing required point, a skipped part or any error is a plain not-yet: unsure false."
)
OPEN_RULES_CLAIM_LINE = (
    "- In an open section, a claim is an error only when it clearly contradicts a Reference line "
    "or is plainly false. Write such an error as the claim, then the Reference fact it contradicts."
)


def write_text(path, text):
    parent = os.path.dirname(path)
    if parent:
        os.makedirs(parent, exist_ok=True)
    with open(path, "w", encoding="utf-8") as fh:
        fh.write(text)


def write_json(path, data):
    write_text(path, json.dumps(data, indent=1))


def read_jsonl(path):
    if not os.path.isfile(path):
        return []
    with open(path, encoding="utf-8") as fh:
        return [json.loads(line) for line in fh if line.strip()]


def make_graph():
    return {
        "schema": 1,
        "topic": "spanish",
        "version": 1,
        "regions": [{"code": "A", "name": "Core"}],
        "skills": [
            {"id": "skill-alpha", "name": "Alpha", "region": "A", "can": "Show alpha.", "requires": []},
        ],
        "changes": [{"version": 1, "date": "2026-06-01", "why": "Initial."}],
    }


def make_vault(root):
    vault = os.path.join(root, "vault")
    state = {
        "schema": 2,
        "topics": [{
            "id": "spanish",
            "title": "Spanish",
            "path": "spanish",
            "queue": [{
                "id": "sp-01",
                "kind": "lesson",
                "status": "todo",
                "label": "sp-01",
                "title": "Title sp-01",
                "submit": {"type": "answers", "intro": "From memory.", "fields": list(FIELDS)},
            }],
        }],
    }
    write_json(os.path.join(vault, "_system", "state.json"), state)
    write_json(os.path.join(vault, "spanish", "graph.json"), make_graph())
    write_text(os.path.join(vault, "_system", "keys", "spanish", "sp-01.md"), KEY_TEXT)
    entry = {
        "id": "a1",
        "ts": "2026-06-01T10:00:00+00:00",
        "topic": "spanish",
        "task": "sp-01",
        "kind": "answers",
        "honor": True,
        "fields": {FIELDS[0]: "The first required point."},
        "note": "",
        "title": "",
    }
    write_text(os.path.join(vault, "_system", "inbox.jsonl"), json.dumps(entry) + "\n")
    return vault


def fake_complete(response, prompts):
    def complete(prompt, schema):
        properties = (schema or {}).get("properties") or {}
        if "questions" not in properties and set(properties) != {"teach"}:
            return {}
        prompts.append(prompt)
        return json.loads(json.dumps(response))
    return complete


def checklist(detail, errors, points=None, teach=None):
    return {
        "title": "Graded",
        "detail": detail,
        "teach": teach,
        "questions": [{
            "n": 1,
            "points": {"1a": True} if points is None else points,
            "errors": list(errors),
            "unsure": False,
        }],
        "follow_up": None,
    }


class SideErrorSpecTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="edu4self-wave2d-")
        self.addCleanup(shutil.rmtree, self.tmp, ignore_errors=True)

    def vault(self):
        return make_vault(tempfile.mkdtemp(dir=self.tmp))

    def grade(self, vault, response):
        prompts = []
        result = grader.grade_attempt(
            vault, "a1", {}, now=NOW, complete=fake_complete(response, prompts),
            later=lambda task: None)
        return result, prompts

    def test_prompt_has_exact_side_error_rules_and_drops_old_rule(self):
        vault = self.vault()
        response = checklist("All good.", [])
        _, prompts = self.grade(vault, response)
        self.assertEqual(len(prompts), 1)
        lines = prompts[0].splitlines()
        self.assertTrue(ERRORS_RULE in lines, "prompt lacks the blocking-claims errors rule line")
        self.assertTrue(SIDE_REMARK_RULE in lines, "prompt lacks the side-remark rule line")
        self.assertTrue(DISTINGUISH_RULE in lines, "prompt lacks the distinguish rule line")
        self.assertTrue(OLD_ERRORS_RULE not in lines, "prompt still has the old errors rule line")
        self.assertTrue(OLD_ERRORS_RULE not in prompts[0], "prompt still has the old errors rule text")

    def test_prompt_not_yet_line_uses_any_entry_in_errors(self):
        vault = self.vault()
        response = checklist("All good.", [])
        _, prompts = self.grade(vault, response)
        lines = prompts[0].splitlines()
        self.assertTrue(NEW_NOT_YET_RULE in lines, "prompt lacks the any-entry-in-errors not-yet line")
        self.assertTrue(OLD_NOT_YET_RULE not in lines, "prompt still has the old any-error not-yet line")
        self.assertTrue(OLD_NOT_YET_RULE not in prompts[0], "prompt still has the old any-error not-yet text")

    def test_open_rules_claim_line_keeps_plainly_false_unchanged(self):
        self.assertTrue(OPEN_RULES_CLAIM_LINE in grader.OPEN_RULES, "OPEN_RULES claim line changed")
        self.assertTrue(any("or is plainly false." in line for line in grader.OPEN_RULES),
                        "OPEN_RULES lost the plainly-false clause")

    def test_side_remark_in_detail_with_no_errors_passes_and_keeps_detail(self):
        vault = self.vault()
        detail = "All required points are met. One side note: water boils at 100 degrees, not 90."
        result, _ = self.grade(vault, checklist(detail, []))
        grade = result["grade"]
        self.assertTrue(grade["passed"])
        self.assertEqual(grade["detail"], detail)
        self.assertEqual(grade["questions"][0]["outcome"], "met")
        self.assertEqual(grade["questions"][0]["errors"], [])
        stored = read_jsonl(os.path.join(vault, "_system", "grades.jsonl"))[-1]
        self.assertEqual(stored["detail"], detail)
        self.assertTrue(stored["passed"])

    def test_blocking_claim_in_errors_fails_even_when_all_points_true(self):
        vault = self.vault()
        errors = ["You said water boils at 90 degrees."]
        result, _ = self.grade(vault, checklist("One wrong claim.", errors, points={"1a": True}))
        grade = result["grade"]
        self.assertFalse(grade["passed"])
        self.assertEqual(grade["questions"][0]["outcome"], "missed")
        self.assertEqual(grade["questions"][0]["points"], {"1a": True})
        self.assertEqual(grade["questions"][0]["errors"], errors)
        stored = read_jsonl(os.path.join(vault, "_system", "grades.jsonl"))[-1]
        self.assertFalse(stored["passed"])
        self.assertEqual(stored["questions"][0]["outcome"], "missed")

    def test_protocol_copies_are_identical_and_document_side_remarks(self):
        docs_path = os.path.join(ENGINE, "docs", "PROTOCOL.md")
        plugin_path = os.path.join(ENGINE, "plugin", "skills", "check-inbox", "PROTOCOL.md")
        with open(docs_path, "rb") as fh:
            docs = fh.read()
        with open(plugin_path, "rb") as fh:
            plugin = fh.read()
        self.assertTrue(docs == plugin, "PROTOCOL copies differ")
        text = docs.decode("utf-8")
        self.assertTrue("however minor or beside the point" not in text,
                        "PROTOCOL still has the old however-minor-or-beside-the-point rule")
        lower = text.lower()
        positions = []
        start = 0
        while True:
            index = lower.find("side remark", start)
            if index == -1:
                break
            positions.append(index)
            start = index + 1
        self.assertTrue(positions, "PROTOCOL does not mention side remarks")
        documented = False
        for index in positions:
            window = text[max(0, index - 300):index + 600]
            if "detail" in window and "errors" in window and any(
                    phrase in window for phrase in ("out of", "not in", "never in", "outside")):
                documented = True
                break
        self.assertTrue(documented,
                        "PROTOCOL does not document correcting side remarks in detail and leaving them out of errors")


if __name__ == "__main__":
    unittest.main()
