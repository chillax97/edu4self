import copy
import http.client
import json
import os
import shutil
import socket
import sys
import tempfile
import threading
import unittest
from datetime import datetime, timezone

HERE = os.path.dirname(os.path.abspath(__file__))
ENGINE = os.path.dirname(HERE)
APP = os.path.join(ENGINE, "app")
sys.path.insert(0, APP)

import grader
import server

NOW = datetime(2026, 6, 1, 12, 0, 0, tzinfo=timezone.utc)
FIELDS = ["1. Prompt 1", "2. Prompt 2"]
PROFILE_KEYS = {"knows", "misconceptions", "habits", "resolved", "profile"}

KEY_TEXT = """# Answer key: sp-01

## 1. Question one

Skill: skill-alpha

Required:
- 1a. First required point.
- 1b. Second required point.

## 2. Question two

Skill: none

Required:
- 2a. Third required point.
"""


def write_text(path, text):
    parent = os.path.dirname(path)
    if parent:
        os.makedirs(parent, exist_ok=True)
    with open(path, "w", encoding="utf-8") as fh:
        fh.write(text)


def write_json(path, data):
    write_text(path, json.dumps(data, indent=1))


def write_jsonl(path, items):
    write_text(path, "".join(json.dumps(item) + "\n" for item in items))


def make_entry(entry_id, first="First answer text.", second="Second answer text."):
    return {
        "id": entry_id,
        "ts": "2026-06-01T10:00:00+00:00",
        "topic": "spanish",
        "task": "sp-01",
        "kind": "answers",
        "honor": True,
        "fields": {FIELDS[0]: first, FIELDS[1]: second},
        "note": "",
        "title": "",
    }


def make_dispute(entry_id, ref, note="That line is wrong."):
    return {
        "id": entry_id,
        "ts": "2026-06-01T10:30:00+00:00",
        "kind": "profile-dispute",
        "ref": ref,
        "note": note,
    }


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


def make_vault(root, entries=None):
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
    write_jsonl(os.path.join(vault, "_system", "inbox.jsonl"),
                entries if entries is not None else [make_entry("a1")])
    return vault


def add_attempt(vault, entry):
    path = os.path.join(vault, "_system", "inbox.jsonl")
    with open(path, "a", encoding="utf-8") as fh:
        fh.write(json.dumps(entry) + "\n")


def seed_observations(vault, items):
    write_jsonl(os.path.join(vault, "_system", "observations.jsonl"), items)


def seed_profile(vault, profile):
    write_json(os.path.join(vault, "_system", "profile.json"), profile)


def observations(vault):
    path = os.path.join(vault, "_system", "observations.jsonl")
    if not os.path.exists(path):
        return []
    with open(path, encoding="utf-8") as fh:
        return [json.loads(line) for line in fh if line.strip()]


def read_profile(vault):
    path = os.path.join(vault, "_system", "profile.json")
    if not os.path.exists(path):
        return None
    with open(path, encoding="utf-8") as fh:
        return json.load(fh)


def grade_lines(vault):
    path = os.path.join(vault, "_system", "grades.jsonl")
    if not os.path.exists(path):
        return []
    with open(path, encoding="utf-8") as fh:
        return [json.loads(line) for line in fh if line.strip()]


def free_port():
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        return sock.getsockname()[1]


def met_checklist():
    return {
        "title": "Graded",
        "detail": "Checked against the key.",
        "teach": "Here is the idea again, with an example.",
        "questions": [
            {"n": 1, "points": {"1a": True, "1b": True}, "errors": []},
            {"n": 2, "points": {"2a": True}, "errors": []},
        ],
        "follow_up": None,
    }


def observation(number, quote, skill_id="skill-alpha", kind="strength", attempt="a1"):
    return {
        "kind": kind,
        "skill_id": skill_id,
        "statement": "One sentence about question %d." % number,
        "evidence": {"attempt": attempt, "question": number, "quote": quote},
    }


def valid_observations():
    return [
        observation(1, "First answer text."),
        observation(2, "Second answer text.", skill_id=None),
    ]


def empty_profile(updated="2026-06-01T12:00:00+00:00"):
    return {"updated": updated, "knows": [], "misconceptions": [], "habits": [], "resolved": []}


def stored_observation(obs_id, ts, kind, skill_id, attempt, number, quote, passed):
    return {
        "id": obs_id,
        "ts": ts,
        "kind": kind,
        "skill_id": skill_id,
        "statement": "One seeded observation.",
        "evidence": {"attempt": attempt, "question": number, "quote": quote},
        "passed": passed,
    }


def call_kind(schema):
    props = (schema or {}).get("properties") or {}
    names = set(props)
    if "questions" in names:
        return "grade"
    if names & PROFILE_KEYS:
        return "profile"
    return "observe"


def observation_payload(schema, items):
    if (schema or {}).get("type") == "array":
        return copy.deepcopy(items)
    props = (schema or {}).get("properties") or {}
    key = None
    for name, subschema in props.items():
        if isinstance(subschema, dict) and subschema.get("type") == "array":
            key = name
            break
    return {key or "observations": copy.deepcopy(items)}


def profile_payload(schema, profile):
    props = (schema or {}).get("properties") or {}
    if not props:
        return copy.deepcopy(profile)
    if set(props) == {"profile"}:
        inner = props.get("profile") if isinstance(props.get("profile"), dict) else {}
        return {"profile": profile_payload(inner, profile)}
    return {name: copy.deepcopy(profile[name]) for name in props if name in profile}


class Script:
    def __init__(self, grading=None, observer=None, profiler=None):
        self.grading = grading if grading is not None else met_checklist()
        self.observer = list(observer or [valid_observations()])
        self.profiler = list(profiler or [empty_profile()])
        self.calls = []
        self.seen = {"grade": 0, "observe": 0, "profile": 0}

    def count(self, kind):
        return self.seen[kind]

    def __call__(self, prompt, schema):
        kind = call_kind(schema)
        self.calls.append({"kind": kind, "prompt": prompt, "schema": copy.deepcopy(schema)})
        index = self.seen[kind]
        self.seen[kind] += 1
        if kind == "grade":
            value = self.grading
        elif kind == "observe":
            value = self.observer[min(index, len(self.observer) - 1)]
        else:
            value = self.profiler[min(index, len(self.profiler) - 1)]
        if isinstance(value, BaseException):
            raise value
        if kind == "grade":
            return copy.deepcopy(value)
        if kind == "observe":
            return observation_payload(schema, value)
        return profile_payload(schema, value)


def grade(vault, attempt_id, complete):
    return grader.grade_attempt(vault, attempt_id, {}, now=NOW, complete=complete)


class SpecCase(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="edu4self-lp-")
        self.addCleanup(shutil.rmtree, self.tmp, ignore_errors=True)

    def vault(self, entries=None):
        return make_vault(tempfile.mkdtemp(dir=self.tmp), entries=entries)


class ObservationCheckTest(SpecCase):
    def test_a_quote_not_in_the_answer_is_not_written(self):
        vault = self.vault()
        bad = [
            observation(1, "This quote is not in the answer at all."),
            observation(2, "Second answer text.", skill_id=None),
        ]
        script = Script(observer=[bad, bad])
        grade(vault, "a1", script)

        self.assertEqual(script.count("observe"), 2)
        self.assertEqual(observations(vault), [])

    def test_a_graded_question_without_an_observation_triggers_one_retry(self):
        vault = self.vault()
        partial = [observation(1, "First answer text.")]
        full = valid_observations()
        script = Script(observer=[partial, full])
        grade(vault, "a1", script)

        self.assertEqual(script.count("observe"), 2)
        written = observations(vault)
        self.assertEqual(len(written), 2)
        self.assertEqual(sorted(int(item["evidence"]["question"]) for item in written), [1, 2])

    def test_a_written_observation_gets_its_own_id_time_and_pass(self):
        vault = self.vault()
        script = Script(observer=[valid_observations()])
        grade(vault, "a1", script)

        written = observations(vault)
        self.assertEqual(len(written), 2)
        for item in written:
            self.assertTrue(str(item.get("id", "")).startswith("obs-"))
            self.assertTrue(item.get("ts"))
            self.assertIs(item.get("passed"), True)

    def test_an_observer_exception_does_not_fail_the_grade(self):
        vault = self.vault()
        script = Script(observer=[RuntimeError("the observer exploded")])
        result = grade(vault, "a1", script)

        self.assertTrue(result["grade"].get("id"))
        self.assertGreaterEqual(script.count("observe"), 1)
        stored = grade_lines(vault)
        self.assertEqual(stored[-1]["attempt"], "a1")

    def test_a_fully_reused_regrade_makes_no_observer_call(self):
        vault = self.vault()
        script = Script(observer=[valid_observations()])
        grade(vault, "a1", script)
        self.assertGreater(script.count("observe"), 0)

        before = dict(script.seen)
        add_attempt(vault, make_entry("b1"))
        grade(vault, "b1", script)

        self.assertEqual(script.seen, before)


class ProfileCheckTest(SpecCase):
    def test_a_dropped_misconception_without_resolved_keeps_the_old_profile(self):
        rows = [stored_observation("obs-1", "2026-05-01T00:00:00+00:00", "misconception",
                                   "skill-alpha", "a0", 1, "First answer text.", False)]
        old = empty_profile(updated="2026-05-01T00:00:00+00:00")
        old["misconceptions"] = [{"id": "p-m1", "skill_id": "skill-alpha",
                                  "text": "You think the bell rings once.", "evidence_ids": ["obs-1"]}]
        vault = self.vault()
        seed_observations(vault, rows)
        seed_profile(vault, old)
        dropped = empty_profile()
        script = Script(observer=[valid_observations()], profiler=[dropped])
        grade(vault, "a1", script)

        self.assertEqual(script.count("profile"), 2)
        current = read_profile(vault)
        self.assertEqual([item.get("id") for item in current.get("misconceptions") or []], ["p-m1"])
        self.assertEqual(current.get("resolved"), [])

    def test_resolved_passed_with_a_later_passing_observation_is_accepted(self):
        rows = [
            stored_observation("obs-old", "2026-05-01T00:00:00+00:00", "misconception",
                               "skill-alpha", "a0", 1, "First answer text.", False),
            stored_observation("obs-new", "2026-05-02T00:00:00+00:00", "strength",
                               "skill-alpha", "a0", 1, "First answer text.", True),
        ]
        old = empty_profile(updated="2026-05-01T00:00:00+00:00")
        old["misconceptions"] = [{"id": "p-m1", "skill_id": "skill-alpha",
                                  "text": "You think the bell rings once.", "evidence_ids": ["obs-old"]}]
        vault = self.vault()
        seed_observations(vault, rows)
        seed_profile(vault, old)
        resolved = [{"misconception_id": "p-m1", "reason": "passed", "evidence_id": "obs-new"}]
        new = empty_profile()
        new["resolved"] = resolved
        script = Script(observer=[valid_observations()], profiler=[new])
        grade(vault, "a1", script)

        self.assertEqual(script.count("profile"), 1)
        current = read_profile(vault)
        self.assertEqual(current.get("misconceptions"), [])
        self.assertEqual(current.get("resolved"), resolved)

    def test_resolved_disputed_with_a_matching_dispute_is_accepted(self):
        rows = [stored_observation("obs-1", "2026-05-01T00:00:00+00:00", "misconception",
                                   "skill-alpha", "a0", 1, "First answer text.", False)]
        old = empty_profile(updated="2026-05-01T00:00:00+00:00")
        old["misconceptions"] = [{"id": "p-m2", "skill_id": "skill-alpha",
                                  "text": "You think the bell rings once.", "evidence_ids": ["obs-1"]}]
        vault = self.vault(entries=[make_entry("a1"), make_dispute("d-1", "p-m2")])
        seed_observations(vault, rows)
        seed_profile(vault, old)
        resolved = [{"misconception_id": "p-m2", "reason": "disputed", "evidence_id": "d-1"}]
        new = empty_profile()
        new["resolved"] = resolved
        script = Script(observer=[valid_observations()], profiler=[new])
        grade(vault, "a1", script)

        self.assertEqual(script.count("profile"), 1)
        current = read_profile(vault)
        self.assertEqual(current.get("misconceptions"), [])
        self.assertEqual(current.get("resolved"), resolved)


class ProfileApiTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="edu4self-lp-api-")
        self.addCleanup(shutil.rmtree, self.tmp, ignore_errors=True)
        self.vault = make_vault(tempfile.mkdtemp(dir=self.tmp))
        self.port = free_port()
        self.httpd = server.make_server(self.vault, self.port)
        threading.Thread(target=self.httpd.serve_forever, daemon=True).start()
        self.addCleanup(self.httpd.server_close)
        self.addCleanup(self.httpd.shutdown)

    def request(self, path):
        conn = http.client.HTTPConnection("127.0.0.1", self.port, timeout=5)
        conn.request("GET", path, headers={"Host": "127.0.0.1:%d" % self.port})
        response = conn.getresponse()
        body = response.read()
        conn.close()
        return response.status, json.loads(body)

    def test_profile_is_null_before_any_profile_exists(self):
        status, data = self.request("/api/profile")
        self.assertEqual(status, 200)
        self.assertIsNone(data.get("profile"))
        self.assertFalse(os.path.exists(os.path.join(self.vault, "_system", "profile.json")))


if __name__ == "__main__":
    unittest.main()
