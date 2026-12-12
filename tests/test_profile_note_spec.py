"""Spec tests for the tutor note box (SPEC-note-box.md v2).

Written against the spec, not the implementation: every test here fails until the
profile-note kind, the derived observation, profile_after_learner_input and the
note payload exist.
"""
import hashlib
import http.client
import json
import os
import shutil
import socket
import sys
import tempfile
import threading
import time
import unittest
from unittest import mock

HERE = os.path.dirname(os.path.abspath(__file__))
ENGINE = os.path.dirname(HERE)
APP = os.path.join(ENGINE, "app")
sys.path.insert(0, APP)

import evidence
import grader
import learner
import postgrade
import server

NOTE = "I already know C pointers"
PADDED_NOTE = "  " + NOTE + "  "
NO_NOTE = "write a note for your tutor"
TOO_LONG = "keep the note under 500 characters"
PROFILE_AFTER_INPUT = "profile_after_learner_input"

KEY_TEXT = """# Answer key: sp-01

## 1. Question one

Skill: none

Required:
- 1a. First required point.

## 2. Question two

Skill: none

Required:
- 2a. Second required point.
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


def read_jsonl(path):
    if not os.path.exists(path):
        return []
    with open(path, encoding="utf-8") as fh:
        return [json.loads(line) for line in fh if line.strip()]


def free_port():
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        return sock.getsockname()[1]


def make_vault(root, entries=None):
    vault = os.path.join(root, "vault")
    write_json(os.path.join(vault, "_system", "state.json"),
               {"schema": 2, "topics": []})
    write_json(os.path.join(vault, "spanish", "graph.json"),
               {"schema": 1, "topic": "spanish", "version": 1,
                "regions": [{"code": "A", "name": "Core"}], "skills": []})
    write_text(os.path.join(vault, "_system", "keys", "spanish", "sp-01.md"), KEY_TEXT)
    write_jsonl(os.path.join(vault, "_system", "inbox.jsonl"), entries or [])
    return vault


def note_entry(entry_id="n1", ts="2026-06-01T10:00:00+00:00", note=NOTE):
    return {"id": entry_id, "ts": ts, "topic": "general", "task": "profile",
            "kind": "profile-note", "note": note, "fields": {}, "title": "", "honor": False}


def append_inbox(vault, entry):
    path = os.path.join(vault, "_system", "inbox.jsonl")
    with open(path, "a", encoding="utf-8") as fh:
        fh.write(json.dumps(entry) + "\n")


def derived_id(entry_id):
    return "obs-" + hashlib.sha1(("note:" + entry_id).encode("utf-8")).hexdigest()[:12]


def inbox_entries(vault):
    return read_jsonl(os.path.join(vault, "_system", "inbox.jsonl"))


def grade_lines(vault):
    return read_jsonl(os.path.join(vault, "_system", "grades.jsonl"))


def notes_in(observations):
    return [item for item in observations
            if isinstance(item.get("evidence"), dict)
            and item["evidence"].get("source") == "note"]


def empty_profile():
    return {"knows": [], "misconceptions": [], "habits": [], "said": [], "resolved": []}


class VaultCase(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="edu4self-note-")
        self.addCleanup(shutil.rmtree, self.tmp, ignore_errors=True)

    def vault(self, entries=None):
        return make_vault(tempfile.mkdtemp(dir=self.tmp), entries)


class ApiCase(VaultCase):
    def setUp(self):
        super().setUp()
        self.vault = make_vault(tempfile.mkdtemp(dir=self.tmp))
        self.port = free_port()
        self.httpd = server.make_server(self.vault, self.port)
        self.addCleanup(self.httpd.server_close)
        self.addCleanup(self.httpd.shutdown)
        threading.Thread(target=self.httpd.serve_forever, daemon=True).start()

    def request(self, method, path, body=None):
        conn = http.client.HTTPConnection("127.0.0.1", self.port, timeout=10)
        headers = {"Host": "127.0.0.1:%d" % self.port}
        raw = None
        if body is not None:
            raw = json.dumps(body).encode("utf-8")
            headers["Content-Type"] = "application/json"
        conn.request(method, path, body=raw, headers=headers)
        response = conn.getresponse()
        data = response.read()
        conn.close()
        try:
            return response.status, json.loads(data)
        except ValueError:
            return response.status, data

    def post_note(self, note=NOTE):
        return self.request("POST", "/api/inbox", {"kind": "profile-note", "note": note})


class PostingTest(ApiCase):
    def test_a_note_answers_201_and_is_stored_stripped(self):
        code, receipt = self.post_note(PADDED_NOTE)

        self.assertEqual(code, 201, receipt)
        self.assertTrue(receipt.get("id"))
        self.assertTrue(receipt.get("ts"))

        stored = [entry for entry in inbox_entries(self.vault)
                  if entry.get("kind") == "profile-note"]
        self.assertEqual(len(stored), 1)
        entry = stored[0]
        self.assertEqual(entry["id"], receipt["id"])
        self.assertEqual(entry["ts"], receipt["ts"])
        self.assertEqual(entry["note"], NOTE, "the stored note must be stripped")
        self.assertEqual(entry["topic"], "general")
        self.assertEqual(entry["task"], "profile")

    def test_an_empty_note_is_refused(self):
        code, data = self.post_note("")
        self.assertEqual((code, data.get("error")), (400, NO_NOTE))

    def test_a_whitespace_only_note_is_refused(self):
        code, data = self.post_note("   \n\t ")
        self.assertEqual((code, data.get("error")), (400, NO_NOTE))

    def test_a_non_string_note_is_refused(self):
        code, data = self.post_note(5)
        self.assertEqual((code, data.get("error")), (400, NO_NOTE))

    def test_a_note_over_500_characters_is_refused(self):
        code, data = self.post_note("x" * 501)
        self.assertEqual((code, data.get("error")), (400, TOO_LONG))


class ObservationTest(ApiCase):
    def test_the_note_is_one_stated_observation_with_a_stable_id(self):
        seeded = {"id": "obs-seeded00000", "ts": "2026-05-01T00:00:00+00:00",
                  "kind": "strength", "skill_id": None,
                  "statement": "A seeded observation.",
                  "evidence": {"attempt": "a0", "question": 1, "quote": "An answer."}}
        write_jsonl(os.path.join(self.vault, "_system", "observations.jsonl"), [seeded])
        with open(os.path.join(self.vault, "_system", "observations.jsonl"), "rb") as fh:
            before = fh.read()

        code, receipt = self.post_note(PADDED_NOTE)
        self.assertEqual(code, 201, receipt)
        entry = next(item for item in inbox_entries(self.vault)
                     if item.get("kind") == "profile-note")

        first = learner.read_observations(self.vault)
        second = learner.read_observations(self.vault)
        third = learner.read_observations(self.vault)

        derived = notes_in(first)
        self.assertEqual(len(derived), 1, "exactly one observation comes from the note")
        item = derived[0]
        self.assertEqual(item["id"], derived_id(entry["id"]))
        self.assertEqual(item["ts"], entry["ts"])
        self.assertEqual(item["kind"], "stated")
        self.assertIsNone(item["skill_id"])
        self.assertEqual(item["statement"], NOTE)
        self.assertEqual(item["evidence"],
                         {"source": "note", "attempt": entry["id"], "quote": NOTE})
        self.assertEqual(notes_in(second)[0]["id"], item["id"], "the id must be stable")
        self.assertEqual(notes_in(third)[0]["id"], item["id"], "the id must be stable")
        self.assertEqual(first[0], seeded, "the stored observations still come first")

        with open(os.path.join(self.vault, "_system", "observations.jsonl"), "rb") as fh:
            after = fh.read()
        self.assertEqual(after, before, "observations.jsonl must not change")

    def test_the_profile_payload_calls_the_note_your_note(self):
        code, receipt = self.post_note(PADDED_NOTE)
        self.assertEqual(code, 201, receipt)
        entry = next(item for item in inbox_entries(self.vault)
                     if item.get("kind") == "profile-note")
        obs_id = derived_id(entry["id"])

        code, data = self.request("GET", "/api/profile")

        self.assertEqual(code, 200, data)
        self.assertIsNone(data.get("profile"))
        self.assertIn(obs_id, data.get("evidence") or {},
                      "the derived observation needs payload evidence")
        self.assertEqual(data["evidence"][obs_id]["question"], "Your note")
        self.assertEqual(data["evidence"][obs_id]["quote"], NOTE)


class RebuildTest(VaultCase):
    def profiler(self, seen):
        def complete(prompt, schema):
            seen["prompt"] = prompt
            seen["status"] = learner.read_status(self.vault)
            return empty_profile()
        return complete

    def test_the_rebuild_prompt_holds_the_note_and_the_status_settles(self):
        self.vault = self.vault([note_entry()])
        seen = {}

        written = getattr(learner, PROFILE_AFTER_INPUT)(
            self.vault, {}, complete=self.profiler(seen))

        self.assertIsNotNone(written)
        self.assertIn(NOTE, seen["prompt"], "the profiler must see the note")
        self.assertEqual(seen["status"]["running"], True, "the status starts running")
        status = learner.read_status(self.vault)
        self.assertEqual(status["running"], False)
        self.assertIs(status["ok"], True)
        self.assertGreaterEqual(status["ts"], seen["status"]["ts"],
                                "the final ts is fresh, not the start ts")

    def test_a_rebuild_waits_for_another_threads_lock_and_then_runs(self):
        vault = self.vault([note_entry()])
        holding = threading.Event()
        SIX_SECONDS = 6.0

        def hold():
            with learner.LearnerLock(vault):
                holding.set()
                time.sleep(SIX_SECONDS)

        holder = threading.Thread(target=hold, daemon=True)
        holder.start()
        self.assertTrue(holding.wait(5), "the helper thread never took the lock")

        started = time.monotonic()
        written = getattr(learner, PROFILE_AFTER_INPUT)(
            vault, {}, complete=lambda prompt, schema: empty_profile())
        elapsed = time.monotonic() - started
        holder.join(SIX_SECONDS * 2)

        self.assertIsNotNone(written, "the rebuild must run once the lock frees")
        self.assertGreaterEqual(elapsed, 5.0,
                                "the rebuild must wait past the old five second limit")
        status = learner.read_status(vault)
        self.assertEqual(status["running"], False)
        self.assertIs(status["ok"], True)


class GradingTest(VaultCase):
    def test_a_note_is_never_graded_and_does_not_count_as_an_attempt(self):
        self.vault = self.vault([note_entry()])
        self.assertIn("profile-note", evidence.NEVER_GRADED)

        inbox = inbox_entries(self.vault)
        pending = evidence.pending(inbox, grade_lines(self.vault))
        self.assertEqual([entry["id"] for entry in pending], [],
                         "a profile-note is not a pending attempt")

        calls = []

        def complete(prompt, schema):
            calls.append(prompt)
            raise AssertionError("a profile-note must never reach the model")

        with mock.patch.object(postgrade, "after_grade") as after_grade:
            with self.assertRaises(grader.GraderError) as raised:
                grader.grade_attempt(self.vault, "n1", {}, complete=complete)

        self.assertEqual(raised.exception.code, 409)
        self.assertEqual(calls, [])
        self.assertFalse(after_grade.called, "a note must not trigger post-grade work")
        self.assertEqual(grade_lines(self.vault), [], "a note never writes a grade")


class ProtocolTest(unittest.TestCase):
    def test_the_protocol_copy_is_identical_and_names_profile_notes(self):
        main = os.path.join(ENGINE, "docs", "PROTOCOL.md")
        copy = os.path.join(ENGINE, "plugin", "skills", "check-inbox", "PROTOCOL.md")
        with open(main, encoding="utf-8") as fh:
            main_text = fh.read()
        with open(copy, encoding="utf-8") as fh:
            copy_text = fh.read()
        self.assertEqual(copy_text, main_text, "the plugin copy must be exact")
        self.assertIn("profile-note", main_text)
        self.assertIn("profile-note", copy_text)


if __name__ == "__main__":
    unittest.main()
