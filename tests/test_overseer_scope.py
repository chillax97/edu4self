import http.client
import json
import os
import shutil
import sys
import tempfile
import threading
import unittest
from datetime import datetime, timedelta, timezone

HERE = os.path.dirname(os.path.abspath(__file__))
ENGINE = os.path.dirname(HERE)
APP = os.path.join(ENGINE, "app")
sys.path.insert(0, APP)

import grader
import overseer
import server

NOW = datetime(2026, 6, 1, 12, 0, 0, tzinfo=timezone.utc)
FIELDS = ["1. First question", "2. Second question"]

KEY_TEXT = """# Answer key: sp-01

## 1. First question

Skill: none

Required:
- 1a. Lower air pressure lowers the boiling point of water.

## 2. Second question

Skill: none

Required:
- 2a. A cold window cools the air next to it.
"""

SOURCE_MARKERS = ["SOURCE-ONE", "SOURCE-TWO", "SOURCE-THREE"]
HELD_MET_MARKERS = ["HELD-MET-ONE", "HELD-MET-TWO"]
HELD_MISS_MARKERS = ["HELD-MISS-ONE", "HELD-MISS-TWO"]

ANSWERS = {
    "a1": (SOURCE_MARKERS[0] + " it is the pressure.", ""),
    "a2": (SOURCE_MARKERS[1] + " it is the pressure.", ""),
    "a3": (SOURCE_MARKERS[2] + " it is the pressure.", ""),
    "a4": ("", HELD_MET_MARKERS[0] + " the air next to it."),
    "a5": ("", HELD_MET_MARKERS[1] + " the air next to it."),
    "a6": ("", HELD_MISS_MARKERS[0] + " the air next to it."),
    "a7": ("", HELD_MISS_MARKERS[1] + " the air next to it."),
}

RULE_TEXT = "When a step is written in different words but means the same thing, count the point as met."
HINT_RULE_TEXT = "When a hint states an answer, point to the question instead."


def stamp(minutes):
    return (datetime(2026, 6, 1, 9, 0, tzinfo=timezone.utc) + timedelta(minutes=minutes)).isoformat()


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


def make_vault():
    root = tempfile.mkdtemp(prefix="edu4self-scope-")
    vault = os.path.join(root, "vault")
    state = {"schema": 2, "topics": [{
        "id": "spanish", "title": "Spanish", "path": "spanish",
        "queue": [{"id": "sp-01", "kind": "lesson", "status": "todo", "label": "sp-01",
                   "title": "sp-01",
                   "submit": {"type": "answers", "intro": "From memory.", "fields": list(FIELDS)}}],
    }]}
    write_json(os.path.join(vault, "_system", "state.json"), state)
    write_json(os.path.join(vault, "spanish", "graph.json"),
               {"schema": 1, "topic": "spanish", "version": 1,
                "regions": [{"code": "A", "name": "Core"}], "skills": []})
    write_text(os.path.join(vault, "_system", "keys", "spanish", "sp-01.md"), KEY_TEXT)
    write_jsonl(os.path.join(vault, "_system", "inbox.jsonl"),
                [{"id": name, "ts": stamp(0), "topic": "spanish", "task": "sp-01",
                  "kind": "answers", "fields": dict(zip(FIELDS, ANSWERS[name]))} for name in ANSWERS])
    return vault


def lesson(gid, attempt, ts, q="sp-01#1", points=None, regrade_of=None):
    points = {"1a": False} if points is None else points
    outcome = "met" if all(points.values()) else "missed"
    record = {"type": "grade", "id": gid, "ts": ts, "attempt": attempt, "topic": "spanish",
              "task": "sp-01", "kind": "answers", "questions": [
                  {"q": q, "points": points, "errors": [], "outcome": outcome}]}
    if regrade_of is not None:
        record["regrade_of"] = regrade_of
    return record


def source_grades():
    grades = []
    for index, name in enumerate(("a1", "a2", "a3"), start=1):
        grades.append(lesson("g%d" % index, name, stamp(index)))
        grades.append(lesson("r%d" % index, name, stamp(index + 10), points={"1a": True},
                             regrade_of="g%d" % index))
    for offset, name in enumerate(("a4", "a5", "a6", "a7"), start=4):
        met = name in ("a4", "a5")
        grades.append(lesson("h%d" % offset, name, stamp(offset + 10), q="sp-01#2",
                             points={"2a": met}))
    return grades


def cases_for_sources():
    return overseer._dispute_cases(source_grades())


_RULE_COUNT = [0]


def rule(pattern, status="active", decided_at=stamp(0), **extra):
    _RULE_COUNT[0] += 1
    item = {"id": "t-%012d" % _RULE_COUNT[0],
            "pattern": pattern, "applies_to": overseer.APPLIES[pattern], "text": "A rule.",
            "status": status, "cases": [], "replay": None, "proposed_at": stamp(0),
            "decided_at": decided_at}
    item.update(extra)
    return item


def seed_rules(vault, rules):
    write_json(os.path.join(vault, "_system", "overseer", "rules.json"), {"rules": rules})


def read_rules(vault):
    return overseer.read_rules(vault)


def hint(entry_id, ts, rejected_text):
    return {"id": entry_id, "ts": ts, "topic": "spanish", "task": "sp-01", "question": 1,
            "key_hash": "x", "text": "", "source": "none", "check": None,
            "rejected": "gives away: it names the answer", "rejected_text": rejected_text}


def seed_hints(vault, records):
    write_jsonl(os.path.join(vault, "_system", "hints.jsonl"), records)


class GradeFake:
    def __init__(self, plain, ruled):
        self.sequences = {"plain": plain, "ruled": ruled}
        self.called = {"plain": {}, "ruled": {}}
        self.calls = []

    def __call__(self, prompt, schema):
        self.calls.append(prompt)
        mode = "ruled" if grader.RULES_LINE in prompt else "plain"
        marker = next((name for name in SOURCE_MARKERS + HELD_MET_MARKERS + HELD_MISS_MARKERS
                       if name in prompt), None)
        if marker is None:
            raise AssertionError("unknown grade prompt")
        sequence = self.sequences[mode][marker]
        index = self.called[mode].get(marker, 0)
        self.called[mode][marker] = index + 1
        value = sequence[min(index, len(sequence) - 1)]
        if value is None:
            raise RuntimeError("the model call failed")
        return {"title": "Graded", "detail": "Checked.", "teach": None,
                "questions": [{"n": 1, "points": dict(value), "errors": [], "unsure": False}],
                "follow_up": None}


def steady(plain_point, ruled_point):
    plain, ruled = {}, {}
    for marker in SOURCE_MARKERS:
        plain[marker] = [{"1a": plain_point}]
        ruled[marker] = [{"1a": ruled_point}]
    for marker in HELD_MET_MARKERS:
        plain[marker] = [{"2a": True}]
        ruled[marker] = [{"2a": True}]
    for marker in HELD_MISS_MARKERS:
        plain[marker] = [{"2a": False}]
        ruled[marker] = [{"2a": False}]
    return plain, ruled


def replay(vault, fake):
    inbox = grader._read_jsonl(os.path.join(vault, "_system", "inbox.jsonl"))
    return overseer._replay(vault, cases_for_sources(), source_grades(), inbox, fake, RULE_TEXT)


class ReplayRunsTest(unittest.TestCase):
    def setUp(self):
        self.vault = make_vault()
        self.addCleanup(shutil.rmtree, os.path.dirname(self.vault), ignore_errors=True)

    def test_each_condition_runs_three_times(self):
        plain, ruled = steady(False, True)
        fake = GradeFake(plain, ruled)
        result, passed = replay(self.vault, fake)
        self.assertEqual(result["runs"], 3)
        self.assertEqual(len(fake.calls), 3 * 6 + 4 * 6)
        self.assertTrue(passed)

    def test_a_majority_fix_proposes_the_rule(self):
        plain, ruled = steady(False, True)
        result, passed = replay(self.vault, GradeFake(plain, ruled))
        self.assertEqual(result["fixed"], 3)
        self.assertEqual(result["of"], 3)
        self.assertEqual(result["held_kept"], 4)
        self.assertTrue(passed)

    def test_two_of_three_missing_is_a_fix(self):
        plain, ruled = steady(False, True)
        plain[SOURCE_MARKERS[0]] = [{"1a": False}, {"1a": False}, {"1a": True}]
        ruled[SOURCE_MARKERS[0]] = [{"1a": True}, {"1a": True}, {"1a": False}]
        result, passed = replay(self.vault, GradeFake(plain, ruled))
        self.assertEqual(result["fixed"], 3)
        self.assertTrue(passed)

    def test_a_source_the_rule_does_not_reach_fails_the_replay(self):
        plain, ruled = steady(False, True)
        ruled[SOURCE_MARKERS[1]] = [{"1a": True}, {"1a": False}, {"1a": False}]
        result, passed = replay(self.vault, GradeFake(plain, ruled))
        self.assertFalse(passed)

    def test_one_noisy_held_flip_is_still_kept(self):
        plain, ruled = steady(False, True)
        plain[HELD_MET_MARKERS[0]] = [{"2a": True}, {"2a": True}, {"2a": False}]
        ruled[HELD_MET_MARKERS[0]] = [{"2a": True}, {"2a": False}, {"2a": True}]
        result, passed = replay(self.vault, GradeFake(plain, ruled))
        self.assertEqual(result["held_kept"], 4)
        self.assertTrue(passed)

    def test_no_majority_counts_as_changed(self):
        plain, ruled = steady(False, True)
        plain[HELD_MET_MARKERS[0]] = [{"2a": True}, {"2a": True, "2b": True}, {"2a": False}]
        result, passed = replay(self.vault, GradeFake(plain, ruled))
        self.assertEqual(result["held_kept"], 3)
        self.assertFalse(passed)

    def test_none_never_counts_toward_a_majority(self):
        plain, ruled = steady(False, True)
        plain[SOURCE_MARKERS[0]] = [None, None, None]
        ruled[SOURCE_MARKERS[0]] = [None, None, None]
        plain[HELD_MET_MARKERS[0]] = [None, None, {"2a": True}]
        result, passed = replay(self.vault, GradeFake(plain, ruled))
        self.assertEqual(result["fixed"], 2)
        self.assertEqual(result["held_kept"], 3)
        self.assertFalse(passed)


class RetireTest(unittest.TestCase):
    def setUp(self):
        self.vault = make_vault()
        self.addCleanup(shutil.rmtree, os.path.dirname(self.vault), ignore_errors=True)
        seed_hints(self.vault, [hint("h%d" % n, stamp(n + 1), "TEXT-%d" % n) for n in range(1, 5)])

    def test_a_rule_seen_three_times_is_marked_for_retirement(self):
        seed_rules(self.vault, [rule("hints:giveaway_caught", decided_at=stamp(0))])
        overseer._propose_retire(self.vault, NOW)
        saved = read_rules(self.vault)[0]
        self.assertEqual(saved["retire"]["seen"], 4)
        self.assertEqual(saved["retire"]["proposed_at"], NOW.isoformat(timespec="seconds"))

    def test_one_carries_retirement_and_the_highest_seen_wins(self):
        low = rule("hints:giveaway_caught", decided_at=stamp(2))
        low["id"] = "t-low"
        high = rule("hints:giveaway_caught", decided_at=stamp(0))
        high["id"] = "t-high"
        seed_rules(self.vault, [low, high])
        overseer._propose_retire(self.vault, NOW)
        saved = {item["id"]: item for item in read_rules(self.vault)}
        self.assertEqual(saved["t-high"]["retire"]["seen"], 4)
        self.assertNotIn("retire", saved["t-low"])

    def test_a_later_winner_clears_the_old_proposal(self):
        low = rule("hints:giveaway_caught", decided_at=stamp(2),
                   retire={"proposed_at": stamp(0), "seen": 2})
        low["id"] = "t-low"
        high = rule("hints:giveaway_caught", decided_at=stamp(0))
        high["id"] = "t-high"
        seed_rules(self.vault, [low, high])
        overseer._propose_retire(self.vault, NOW)
        saved = {item["id"]: item for item in read_rules(self.vault)}
        self.assertNotIn("retire", saved["t-low"])
        self.assertEqual(saved["t-high"]["retire"]["seen"], 4)

    def test_retire_after_seen_raises_the_bar(self):
        seed_rules(self.vault, [rule("hints:giveaway_caught", decided_at=stamp(0),
                                     retire_after_seen=5)])
        overseer._propose_retire(self.vault, NOW)
        self.assertNotIn("retire", read_rules(self.vault)[0])

    def test_a_retired_rule_is_proposed_after_the_review_records_its_cases(self):
        seed_hints(self.vault, [])
        seed_rules(self.vault, [rule("grading:right_idea_other_words", decided_at=stamp(0))])
        write_jsonl(os.path.join(self.vault, "_system", "grades.jsonl"),
                    [lesson("g%d" % n, "a%d" % n, stamp(n)) for n in (1, 2, 3)])
        earlier = [{"key": "grading:right_idea_other_words|g%d|sp-01#1" % n, "grade": "g%d" % n,
                    "hint": None, "q": "sp-01#1", "quote": "q", "point": "1a"} for n in (1, 2)]
        write_jsonl(os.path.join(self.vault, "_system", "overseer", "reviews.jsonl"),
                    [{"id": "r-old", "ts": stamp(0), "status": "done", "error": None,
                      "proposed": None, "judged": earlier}])
        fresh = ANSWERS["a3"][0]

        def complete(prompt, schema):
            if "items" in (schema.get("properties") or {}):
                return {"items": [{"grade": "g3", "q": "sp-01#1", "point": "1a", "quote": fresh}]}
            raise AssertionError("unexpected call")

        overseer.review_if_due(self.vault, {}, complete=complete, now=NOW)
        self.assertEqual(read_rules(self.vault)[0]["retire"]["seen"], 3)

    def test_a_proposed_rule_does_not_block_retirement(self):
        seed_rules(self.vault, [
            rule("hints:giveaway_caught", decided_at=stamp(0)),
            rule("grading:dispute_won", status="proposed", decided_at=None)])
        overseer._propose_retire(self.vault, NOW)
        saved = {item["status"]: item for item in read_rules(self.vault)}
        self.assertEqual(saved["active"]["retire"]["seen"], 4)
        self.assertNotIn("retire", saved["proposed"])

    def test_retirement_does_not_block_a_new_rule(self):
        seed_rules(self.vault, [rule("grading:dispute_won", decided_at=stamp(0))])
        write_jsonl(os.path.join(self.vault, "_system", "grades.jsonl"), source_grades())

        def complete(prompt, schema):
            if set(schema.get("properties") or {}) == {"text"}:
                return {"text": HINT_RULE_TEXT}
            if "items" in (schema.get("properties") or {}):
                return {"items": []}
            raise AssertionError("unexpected call")

        overseer.review_if_due(self.vault, {}, complete=complete, now=NOW)
        statuses = sorted(item["status"] for item in read_rules(self.vault))
        self.assertEqual(statuses, ["active", "proposed"])
        active = next(item for item in read_rules(self.vault) if item["status"] == "active")
        self.assertEqual(active["retire"]["seen"], 3)


class RetireApiTest(unittest.TestCase):
    def setUp(self):
        self.vault = make_vault()
        self.addCleanup(shutil.rmtree, os.path.dirname(self.vault), ignore_errors=True)
        seed_hints(self.vault, [hint("h%d" % n, stamp(n + 1), "TEXT-%d" % n) for n in range(1, 5)])
        seed_rules(self.vault, [
            rule("hints:giveaway_caught", decided_at=stamp(0),
                 retire={"proposed_at": stamp(0), "seen": 4}),
            rule("grading:dispute_won", decided_at=stamp(0))])
        self.port = self.free_port()
        self.httpd = server.make_server(self.vault, self.port)
        threading.Thread(target=self.httpd.serve_forever, daemon=True).start()
        self.addCleanup(self.httpd.server_close)
        self.addCleanup(self.httpd.shutdown)

    def free_port(self):
        import socket
        sock = socket.socket()
        sock.bind(("127.0.0.1", 0))
        port = sock.getsockname()[1]
        sock.close()
        return port

    def request(self, method, path, body=None):
        conn = http.client.HTTPConnection("127.0.0.1", self.port, timeout=5)
        headers = {"Host": "127.0.0.1:%d" % self.port}
        data = None
        if body is not None:
            data = json.dumps(body)
            headers["Content-Type"] = "application/json"
        conn.request(method, path, body=data, headers=headers)
        response = conn.getresponse()
        payload = json.loads(response.read())
        conn.close()
        return response.status, payload

    def active_id(self, carrier=True):
        for item in read_rules(self.vault):
            has = isinstance(item.get("retire"), dict)
            if item["status"] == "active" and has == carrier:
                return item["id"]
        raise AssertionError("no such rule")

    def test_get_tutor_carries_the_retire_rule_and_the_status_line(self):
        status, data = self.request("GET", "/api/tutor")
        self.assertEqual(status, 200)
        self.assertEqual(data["retire"]["id"], self.active_id())
        self.assertEqual(data["status_line"], overseer.RETIRE_LINE)
        self.assertEqual(data["notes"], [])

    def test_retire_is_409_without_a_proposal(self):
        status, _ = self.request("POST", "/api/tutor/retire",
                                 {"id": self.active_id(False), "decision": "remove"})
        self.assertEqual(status, 409)

    def test_remove_it_marks_the_rule_removed(self):
        status, data = self.request("POST", "/api/tutor/retire",
                                    {"id": self.active_id(), "decision": "remove"})
        self.assertEqual(status, 200)
        self.assertEqual(data["rule"]["status"], "removed")
        self.assertTrue(data["rule"]["decided_at"])
        self.assertNotIn("retire", data["rule"])

    def test_keep_it_clears_the_proposal_and_raises_the_bar(self):
        status, data = self.request("POST", "/api/tutor/retire",
                                    {"id": self.active_id(), "decision": "keep"})
        self.assertEqual(status, 200)
        self.assertNotIn("retire", data["rule"])
        self.assertEqual(data["rule"]["retire_after_seen"], 4 + overseer.RETIRE_AFTER_SEEN)

    def test_a_bad_decision_is_400(self):
        status, _ = self.request("POST", "/api/tutor/retire",
                                 {"id": self.active_id(), "decision": "maybe"})
        self.assertEqual(status, 400)


class NoteFake:
    def __init__(self, replies):
        self.replies = list(replies)
        self.calls = []

    def __call__(self, prompt, schema):
        self.calls.append(prompt)
        if "examples" not in (schema.get("properties") or {}):
            raise AssertionError("not a note call")
        value = self.replies.pop(0)
        if isinstance(value, BaseException):
            raise value
        return value


def note_reply(examples=None, change="Change the grader's prompt."):
    return {"examples": examples or ["TEXT-1", "TEXT-2", "TEXT-3"], "change": change}


class NotesTest(unittest.TestCase):
    def setUp(self):
        self.vault = make_vault()
        self.addCleanup(shutil.rmtree, os.path.dirname(self.vault), ignore_errors=True)
        seed_hints(self.vault, [hint("h%d" % n, stamp(n), "TEXT-%d-SEEN" % n) for n in (1, 2, 3)])

    def notes_dir(self):
        return os.path.join(self.vault, "_system", "overseer", "engine-notes")

    def write_note_file(self, name):
        write_text(os.path.join(self.notes_dir(), name), "old")

    def test_a_tried_rule_with_three_newer_cases_writes_a_note(self):
        seed_rules(self.vault, [rule("hints:giveaway_caught", status="dismissed",
                                     decided_at=stamp(0))])
        fake = NoteFake([note_reply(["TEXT-1-SEEN", "TEXT-2-SEEN", "TEXT-3-SEEN"])])
        overseer._write_notes(self.vault, fake, NOW)
        self.assertEqual(len(fake.calls), 1)
        self.assertEqual(overseer.note_files(self.vault),
                         ["hints-giveaway_caught-2026-06-01.md"])
        with open(os.path.join(self.notes_dir(), "hints-giveaway_caught-2026-06-01.md"),
                  encoding="utf-8") as fh:
            text = fh.read()
        self.assertIn("hints:giveaway_caught", text)
        self.assertIn("Cases since the rules were tried: 3", text)
        self.assertIn("TEXT-1-SEEN", text)
        self.assertIn("dismissed", text)
        self.assertIn("Change the grader's prompt.", text)

    def test_two_newer_cases_are_not_enough(self):
        seed_rules(self.vault, [rule("hints:giveaway_caught", status="active",
                                     decided_at=stamp(1))])
        fake = NoteFake([])
        overseer._write_notes(self.vault, fake, NOW)
        self.assertEqual(fake.calls, [])
        self.assertEqual(overseer.note_files(self.vault), [])

    def test_a_proposed_rule_is_not_a_tried_rule(self):
        seed_rules(self.vault, [rule("hints:giveaway_caught", status="proposed",
                                     decided_at=stamp(0))])
        fake = NoteFake([])
        overseer._write_notes(self.vault, fake, NOW)
        self.assertEqual(fake.calls, [])
        self.assertEqual(overseer.note_files(self.vault), [])

    def test_no_note_within_thirty_days(self):
        seed_rules(self.vault, [rule("hints:giveaway_caught", status="removed",
                                     decided_at=stamp(0))])
        self.write_note_file("hints-giveaway_caught-2026-05-20.md")
        fake = NoteFake([])
        overseer._write_notes(self.vault, fake, NOW)
        self.assertEqual(fake.calls, [])
        self.assertEqual(overseer.note_files(self.vault),
                         ["hints-giveaway_caught-2026-05-20.md"])

    def test_a_note_older_than_thirty_days_allows_the_next(self):
        seed_rules(self.vault, [rule("hints:giveaway_caught", status="active",
                                     decided_at=stamp(0))])
        self.write_note_file("hints-giveaway_caught-2026-04-01.md")
        fake = NoteFake([note_reply()])
        overseer._write_notes(self.vault, fake, NOW)
        self.assertEqual(len(fake.calls), 1)
        self.assertEqual(overseer.note_files(self.vault),
                         ["hints-giveaway_caught-2026-06-01.md",
                          "hints-giveaway_caught-2026-04-01.md"])

    def test_a_bad_quote_gets_one_retry(self):
        seed_rules(self.vault, [rule("hints:giveaway_caught", status="active",
                                     decided_at=stamp(0))])
        fake = NoteFake([note_reply(["nowhere in the records", "TEXT-2-SEEN", "TEXT-3-SEEN"]),
                         note_reply()])
        overseer._write_notes(self.vault, fake, NOW)
        self.assertEqual(len(fake.calls), 2)
        self.assertIn("rejected", fake.calls[1])
        self.assertEqual(overseer.note_files(self.vault),
                         ["hints-giveaway_caught-2026-06-01.md"])

    def test_two_bad_quotes_write_nothing(self):
        seed_rules(self.vault, [rule("hints:giveaway_caught", status="active",
                                     decided_at=stamp(0))])
        fake = NoteFake([note_reply(["nowhere in the records", "TEXT-2-SEEN", "TEXT-3-SEEN"]),
                         note_reply(["still nowhere", "TEXT-2-SEEN", "TEXT-3-SEEN"])])
        overseer._write_notes(self.vault, fake, NOW)
        self.assertEqual(len(fake.calls), 2)
        self.assertEqual(overseer.note_files(self.vault), [])

    def test_a_failed_model_call_gets_one_retry(self):
        seed_rules(self.vault, [rule("hints:giveaway_caught", status="active",
                                     decided_at=stamp(0))])
        fake = NoteFake([RuntimeError("offline"), note_reply()])
        overseer._write_notes(self.vault, fake, NOW)
        self.assertEqual(len(fake.calls), 2)
        self.assertEqual(overseer.note_files(self.vault),
                         ["hints-giveaway_caught-2026-06-01.md"])

    def test_note_names_are_newest_first(self):
        self.write_note_file("hints-giveaway_caught-2026-06-01.md")
        self.write_note_file("grading-dispute_won-2026-06-02.md")
        seed_rules(self.vault, [])
        self.assertEqual(overseer.note_files(self.vault),
                         ["grading-dispute_won-2026-06-02.md",
                          "hints-giveaway_caught-2026-06-01.md"])
        self.assertEqual(overseer.tutor_payload(self.vault)["notes"],
                         ["grading-dispute_won-2026-06-02.md",
                          "hints-giveaway_caught-2026-06-01.md"])

    def test_check_inbox_tells_the_learner_about_a_note(self):
        path = os.path.join(ENGINE, "plugin", "skills", "check-inbox", "SKILL.md")
        with open(path, encoding="utf-8") as fh:
            text = fh.read()
        self.assertIn("engine-notes", text)
        self.assertIn("share it if they want", text)


if __name__ == "__main__":
    unittest.main()
