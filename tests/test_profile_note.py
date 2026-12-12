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
from datetime import datetime, timedelta, timezone

HERE = os.path.dirname(os.path.abspath(__file__))
ENGINE = os.path.dirname(HERE)
APP = os.path.join(ENGINE, "app")
sys.path.insert(0, APP)
sys.path.insert(0, HERE)

import evidence
import grader
import learner
import postgrade
import server
import submissions
from test_answer_reuse_spec import make_vault
from vault import Vault

NOW = datetime(2026, 6, 1, 12, 0, 0, tzinfo=timezone.utc)
LATER = NOW + timedelta(hours=1)
EMPTY = {"knows": [], "misconceptions": [], "habits": [], "said": [], "resolved": []}


def write_text(path, text):
    parent = os.path.dirname(path)
    if parent:
        os.makedirs(parent, exist_ok=True)
    with open(path, "w", encoding="utf-8") as fh:
        fh.write(text)


def write_json(path, data):
    write_text(path, json.dumps(data, indent=1))


def read_json(path):
    with open(path, encoding="utf-8") as fh:
        return json.load(fh)


def read_lines(path):
    with open(path, encoding="utf-8") as fh:
        return [json.loads(line) for line in fh if line.strip()]


def note_entry(note, entry_id="n1", ts="2026-06-01T10:00:00+00:00"):
    return {"id": entry_id, "ts": ts, "topic": "general", "task": "profile",
            "kind": "profile-note", "note": note}


def add_inbox(vault, entry):
    with open(os.path.join(vault, "_system", "inbox.jsonl"), "a", encoding="utf-8") as fh:
        fh.write(json.dumps(entry) + "\n")


def note_observation_id(entry_id):
    return "obs-" + hashlib.sha1(("note:" + entry_id).encode("utf-8")).hexdigest()[:12]


def inbox_path(vault):
    return os.path.join(vault, "_system", "inbox.jsonl")


def observations_path(vault):
    return os.path.join(vault, "_system", "observations.jsonl")


class NoteCase(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="edu4self-note-")
        self.addCleanup(shutil.rmtree, self.tmp, ignore_errors=True)

    def vault(self):
        return make_vault(tempfile.mkdtemp(dir=self.tmp))

    def state(self, vault):
        return read_json(os.path.join(vault, "_system", "state.json"))


class PostingTest(NoteCase):
    def test_a_note_is_stripped_and_gets_the_profile_defaults(self):
        vault = self.vault()
        entry = submissions.clean_submission(Vault(vault), {
            "kind": "profile-note", "note": "  I already know C pointers  "}, self.state(vault))

        self.assertEqual(entry["kind"], "profile-note")
        self.assertEqual(entry["note"], "I already know C pointers")
        self.assertEqual((entry["topic"], entry["task"]), ("general", "profile"))
        self.assertEqual(entry["fields"], {})
        self.assertIn("profile-note", submissions.KINDS)

    def test_five_hundred_characters_is_the_last_note_that_fits(self):
        vault = self.vault()
        entry = submissions.clean_submission(Vault(vault), {
            "kind": "profile-note", "note": "x" * 500}, self.state(vault))
        self.assertEqual(len(entry["note"]), 500)

    def test_the_errors_name_the_plain_messages(self):
        vault = self.vault()
        cases = [
            ("", "write a note for your tutor"),
            ("   ", "write a note for your tutor"),
            (42, "write a note for your tutor"),
            ("x" * 501, "keep the note under 500 characters"),
        ]
        for note, message in cases:
            with self.assertRaises(ValueError) as caught:
                submissions.clean_submission(Vault(vault), {"kind": "profile-note", "note": note},
                                             self.state(vault))
            self.assertEqual(str(caught.exception), message)


class ObservationTest(NoteCase):
    def test_the_note_reads_as_one_stable_stated_observation(self):
        vault = self.vault()
        original = json.dumps({"id": "obs-keep", "kind": "strength", "statement": "You know it."}) + "\n"
        write_text(observations_path(vault), original)
        add_inbox(vault, note_entry("I already know C pointers"))

        first = learner.read_observations(vault)
        second = learner.read_observations(vault)

        notes = [item for item in first
                 if isinstance(item.get("evidence"), dict) and item["evidence"].get("source") == "note"]
        self.assertEqual(len(notes), 1)
        self.assertEqual(notes[0]["id"], note_observation_id("n1"))
        self.assertEqual(notes[0]["kind"], "stated")
        self.assertIsNone(notes[0]["skill_id"])
        self.assertEqual(notes[0]["statement"], "I already know C pointers")
        self.assertEqual(notes[0]["evidence"],
                         {"source": "note", "attempt": "n1", "quote": "I already know C pointers"})
        self.assertEqual([item["id"] for item in first], [item["id"] for item in second])
        self.assertEqual(first[1], notes[0])
        with open(observations_path(vault), encoding="utf-8") as fh:
            self.assertEqual(fh.read(), original)


class RebuildTest(NoteCase):
    def test_the_profiler_reads_the_note_and_the_status_brackets_the_run(self):
        vault = self.vault()
        add_inbox(vault, note_entry("I already know C pointers"))
        prompts = []
        starts = []

        def complete(prompt, schema):
            prompts.append(prompt)
            starts.append(learner.read_status(vault))
            return json.loads(json.dumps(EMPTY))

        written = learner.profile_after_learner_input(vault, {}, complete=complete, now=LATER)

        self.assertEqual(len(prompts), 1)
        self.assertIn("I already know C pointers", prompts[0])
        self.assertIs(starts[0]["running"], True)
        status = learner.read_status(vault)
        self.assertIs(status["running"], False)
        self.assertIs(status["ok"], True)
        self.assertEqual(status["ts"], LATER.isoformat(timespec="seconds"))
        self.assertGreaterEqual(datetime.fromisoformat(status["ts"]),
                                datetime.fromisoformat(starts[0]["ts"]))
        self.assertEqual(written["updated"], LATER.isoformat(timespec="seconds"))

    def test_a_note_rebuild_waits_out_a_long_held_lock(self):
        vault = self.vault()
        add_inbox(vault, note_entry("I already know C pointers"))
        started = threading.Event()
        release = threading.Event()

        def hold():
            with learner.LearnerLock(vault, wait=60):
                started.set()
                release.wait(30)

        holder = threading.Thread(target=hold, daemon=True)
        holder.start()
        self.assertTrue(started.wait(5))
        timer = threading.Timer(5.3, release.set)
        timer.start()
        try:
            written = learner.profile_after_learner_input(
                vault, {}, complete=lambda prompt, schema: json.loads(json.dumps(EMPTY)), now=LATER)
        finally:
            release.set()
            timer.cancel()
            holder.join(5)

        self.assertIsNotNone(written)
        status = learner.read_status(vault)
        self.assertIs(status["running"], False)
        self.assertIs(status["ok"], True)


class PayloadTest(NoteCase):
    def test_the_evidence_question_is_your_note(self):
        vault = self.vault()
        add_inbox(vault, note_entry("I already know C pointers"))

        payload = learner.profile_payload(vault)

        self.assertEqual(payload["evidence"][note_observation_id("n1")],
                         {"question": "Your note", "quote": "I already know C pointers"})


class GradingTest(NoteCase):
    def test_a_note_is_never_graded_and_never_waits_for_a_grade(self):
        vault = self.vault()
        add_inbox(vault, note_entry("I already know C pointers"))

        pending = evidence.pending(read_lines(inbox_path(vault)), [])
        self.assertNotIn("n1", [entry.get("id") for entry in pending])
        with self.assertRaises(grader.GraderError) as caught:
            grader.grade_attempt(vault, "n1", {}, now=NOW)
        self.assertEqual(caught.exception.code, 409)

        def complete(prompt, schema):
            raise AssertionError("post-grade work must not run for a note")

        postgrade.after_grade(vault, "n1", {}, complete=complete, now=NOW)
        self.assertFalse(os.path.exists(observations_path(vault)))


def free_port():
    sock = socket.socket()
    try:
        sock.bind(("127.0.0.1", 0))
        return sock.getsockname()[1]
    finally:
        sock.close()


class ApiTest(NoteCase):
    def serve(self, vault):
        port = free_port()
        httpd = server.make_server(vault, port)
        thread = threading.Thread(target=httpd.serve_forever, daemon=True)
        thread.start()
        self.addCleanup(thread.join, 5)
        self.addCleanup(httpd.server_close)
        self.addCleanup(httpd.shutdown)
        return port

    def request(self, port, method, path, body=None):
        conn = http.client.HTTPConnection("127.0.0.1", port, timeout=10)
        headers = {"Host": "127.0.0.1:%d" % port}
        raw = None
        if body is not None:
            raw = json.dumps(body)
            headers["Content-Type"] = "application/json"
        conn.request(method, path, raw, headers)
        response = conn.getresponse()
        payload = json.loads(response.read().decode("utf-8"))
        conn.close()
        return response.status, payload

    def fake_rebuild(self):
        calls = []
        original = learner.profile_after_learner_input

        def fake(vault, cfg, **kwargs):
            calls.append(vault)

        learner.profile_after_learner_input = fake
        self.addCleanup(setattr, learner, "profile_after_learner_input", original)
        return calls

    def test_a_note_answers_201_and_starts_the_rebuild(self):
        vault = self.vault()
        calls = self.fake_rebuild()
        port = self.serve(vault)

        code, body = self.request(port, "POST", "/api/inbox", {
            "kind": "profile-note", "note": "  I already know C pointers  "})

        self.assertEqual(code, 201)
        self.assertIs(body["ok"], True)
        self.assertTrue(body["id"])
        self.assertTrue(body["ts"])
        stored = read_lines(inbox_path(vault))[-1]
        self.assertEqual(stored["kind"], "profile-note")
        self.assertEqual(stored["note"], "I already know C pointers")
        self.assertEqual((stored["topic"], stored["task"]), ("general", "profile"))
        for _ in range(100):
            if calls:
                break
            time.sleep(0.02)
        self.assertEqual(len(calls), 1)

    def test_bad_notes_answer_400_with_the_plain_messages(self):
        vault = self.vault()
        self.fake_rebuild()
        port = self.serve(vault)
        cases = [
            ("", "write a note for your tutor"),
            ("   ", "write a note for your tutor"),
            (42, "write a note for your tutor"),
            ("x" * 501, "keep the note under 500 characters"),
        ]
        for note, message in cases:
            code, body = self.request(port, "POST", "/api/inbox", {"kind": "profile-note", "note": note})
            self.assertEqual(code, 400)
            self.assertEqual(body["error"], message)

    def test_get_profile_shows_your_note_as_the_evidence(self):
        vault = self.vault()
        add_inbox(vault, note_entry("I already know C pointers"))
        port = self.serve(vault)

        code, body = self.request(port, "GET", "/api/profile")

        self.assertEqual(code, 200)
        self.assertEqual(body["evidence"][note_observation_id("n1")],
                         {"question": "Your note", "quote": "I already know C pointers"})


if __name__ == "__main__":
    unittest.main()
