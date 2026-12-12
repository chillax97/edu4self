import http.client
import json
import os
import shutil
import socket
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from datetime import datetime, timedelta, timezone

HERE = os.path.dirname(os.path.abspath(__file__))
ENGINE = os.path.dirname(HERE)
APP = os.path.join(ENGINE, "app")
CLI = os.path.join(ENGINE, "edu4self")
sys.path.insert(0, APP)

import grader
import live_help
import overseer
import server

NOW = datetime(2026, 6, 1, 12, 0, 0, tzinfo=timezone.utc)
TOPIC = "spanish"
TASK_SRC = "sp-src"
TASK_HELD = "sp-held"
PATTERN_DISPUTE = "grading:dispute_won"
PATTERN_IDEA = "grading:right_idea_other_words"
PATTERN_HINTS = "hints:giveaway_caught"
RULE_TEXT = "When a step is written in different words but means the same thing, count the point as met."
IDEA_QUOTE = "the same idea in my own words."
GIVEAWAY_HINT = "Picture the moment you close the page and try to recall the main idea."

KEY_SRC = """# Answer key: sp-src

## 1. Source question

Skill: none

Required:
- 1a. Retrieval practice strengthens memory more than rereading does.
"""

KEY_HELD = """# Answer key: sp-held

## 1. Held-out question

Skill: none

Required:
- 1a. Spacing practice beats a single long session.
"""

FIELD_LABELS = {TASK_SRC: ["1. Source question"], TASK_HELD: ["1. Held-out question"]}
DEFAULT_TS = "2026-06-01T09:00:00+00:00"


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


def append_jsonl(path, items):
    parent = os.path.dirname(path)
    if parent:
        os.makedirs(parent, exist_ok=True)
    with open(path, "a", encoding="utf-8") as fh:
        for item in items:
            fh.write(json.dumps(item) + "\n")


def read_json(path):
    with open(path, encoding="utf-8") as fh:
        return json.load(fh)


def read_jsonl(path):
    if not os.path.isfile(path):
        return []
    with open(path, encoding="utf-8") as fh:
        return [json.loads(line) for line in fh if line.strip()]


def free_port():
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        return sock.getsockname()[1]


def stamp(base, minutes):
    return (datetime.fromisoformat(base) + timedelta(minutes=minutes)).isoformat()


def make_graph():
    return {
        "schema": 1,
        "topic": TOPIC,
        "version": 1,
        "regions": [{"code": "A", "name": "Core"}],
        "skills": [
            {"id": "skill-alpha", "name": "Alpha", "region": "A", "can": "Show alpha.", "requires": []},
        ],
        "changes": [{"version": 1, "date": "2026-06-01", "why": "Initial."}],
    }


def make_vault(root):
    vault = os.path.join(root, "vault")
    tasks = [
        {"id": TASK_SRC, "kind": "lesson", "status": "todo", "label": TASK_SRC, "title": TASK_SRC,
         "submit": {"type": "answers", "intro": "From memory.",
                    "fields": list(FIELD_LABELS[TASK_SRC]), "hints": ["Think about what feels easy."]}},
        {"id": TASK_HELD, "kind": "lesson", "status": "todo", "label": TASK_HELD, "title": TASK_HELD,
         "submit": {"type": "answers", "intro": "From memory.",
                    "fields": list(FIELD_LABELS[TASK_HELD])}},
    ]
    state = {"schema": 2, "topics": [{"id": TOPIC, "title": "Spanish", "path": TOPIC, "queue": tasks}]}
    write_json(os.path.join(vault, "_system", "state.json"), state)
    write_json(os.path.join(vault, TOPIC, "graph.json"), make_graph())
    write_text(os.path.join(vault, "_system", "keys", TOPIC, TASK_SRC + ".md"), KEY_SRC)
    write_text(os.path.join(vault, "_system", "keys", TOPIC, TASK_HELD + ".md"), KEY_HELD)
    write_jsonl(os.path.join(vault, "_system", "inbox.jsonl"), [])
    return vault


def attempt(attempt_id, task=TASK_SRC, answers=(), ts=DEFAULT_TS, kind="answers"):
    labels = FIELD_LABELS[task]
    fields = {labels[index]: answers[index] for index in range(min(len(labels), len(answers)))}
    return {"id": attempt_id, "ts": ts, "topic": TOPIC, "task": task, "kind": kind, "fields": fields}


def dispute(dispute_id, ref, note, ts=DEFAULT_TS):
    return {"id": dispute_id, "ts": ts, "kind": "dispute", "ref": ref, "note": note}


def outcome(points):
    return "met" if points and all(points.values()) else "missed"


def grade_line(grade_id, attempt_id, task=TASK_SRC, points=({"1a": True},), ts=DEFAULT_TS,
               kind="answers", regrade_of=None, reused=None):
    questions = []
    for index, item in enumerate(points, 1):
        item = dict(item)
        questions.append({"q": "%s#%d" % (task, index), "skill": None, "points": item,
                          "errors": [], "outcome": outcome(item)})
    line = {"type": "grade", "id": grade_id, "ts": ts, "attempt": attempt_id, "topic": TOPIC,
            "task": task, "kind": kind, "questions": questions,
            "passed": all(question["outcome"] == "met" for question in questions),
            "grader": {"agent": "fake", "model": "fake", "session": "s"}}
    if regrade_of is not None:
        line["regrade_of"] = regrade_of
    if reused is not None:
        line["reused_questions"] = reused
    return line


def plain_lessons(count, start=1, ts=DEFAULT_TS):
    return [grade_line("plain-%d" % index, "plain-attempt-%d" % index, ts=ts)
            for index in range(start, start + count)]


def review_line(review_id="r-abc123def456", status="done", ts=DEFAULT_TS, proposed=None, error=None):
    return {"id": review_id, "ts": ts, "status": status, "error": error, "proposed": proposed}


def hint_record(hint_id, rejected, text="A rejected hint line.", ts=DEFAULT_TS):
    return {"id": hint_id, "ts": ts, "topic": TOPIC, "task": TASK_SRC, "question": 1,
            "key_hash": None, "text": "", "source": "static",
            "check": None, "rejected": rejected,
            "rejected_text": text if rejected else None}


def rule_row(rule_id, status, applies_to, text, pattern=PATTERN_DISPUTE):
    return {"id": rule_id, "pattern": pattern, "applies_to": applies_to, "text": text,
            "status": status, "cases": [], "replay": None,
            "proposed_at": "2026-06-01T10:00:00+00:00",
            "decided_at": "2026-06-01T11:00:00+00:00" if status in ("active", "dismissed", "removed") else None}


def overseer_dir(vault):
    return os.path.join(vault, "_system", "overseer")


def rules_path(vault):
    return os.path.join(overseer_dir(vault), "rules.json")


def reviews_path(vault):
    return os.path.join(overseer_dir(vault), "reviews.jsonl")


def dispute_world(sources=("a1", "a2", "a3"), held=(("h1", True), ("h2", True), ("h3", False), ("h4", False)),
                  base=DEFAULT_TS, changed=True):
    inbox = []
    grades = []
    for name in sources:
        inbox.append(attempt(name, answers=("SOURCE-" + name.upper() + " the idea is the same.",), ts=base))
        inbox.append(dispute("d-" + name, "g-" + name, "DISPUTE-NOTE-" + name.upper(), ts=stamp(base, 5)))
        grades.append(grade_line("g-" + name, name, points=({"1a": False},), ts=stamp(base, 10)))
        grades.append(grade_line("r-" + name, name, points=({"1a": changed},), ts=stamp(base, 20),
                                 regrade_of="g-" + name))
    for name, met in held:
        inbox.append(attempt(name, task=TASK_HELD, answers=("HELD-" + name.upper() + " done.",),
                             ts=stamp(base, 25)))
        grades.append(grade_line("g-" + name, name, task=TASK_HELD, points=({"1a": met},),
                                 ts=stamp(base, 30)))
    return inbox, grades


def idea_world(held=(("k1", True), ("k2", True), ("k3", False), ("k4", False)), base=DEFAULT_TS):
    inbox = []
    grades = []
    for name in ("b1", "b2", "b3"):
        inbox.append(attempt(name, answers=("RIGHT-IDEA-" + name.upper() + " it is " + IDEA_QUOTE,), ts=base))
        grades.append(grade_line("g-" + name, name, points=({"1a": False},), ts=stamp(base, 10)))
    for name, met in held:
        inbox.append(attempt(name, task=TASK_HELD, answers=("HELD-" + name.upper() + " done.",),
                             ts=stamp(base, 20)))
        grades.append(grade_line("g-" + name, name, task=TASK_HELD, points=({"1a": met},),
                                 ts=stamp(base, 30)))
    return inbox, grades


def wrap_cases(schema, cases):
    if not isinstance(schema, dict):
        return {"cases": list(cases)}
    if schema.get("type") == "array":
        return list(cases)
    properties = schema.get("properties") or {}
    for name, value in properties.items():
        if isinstance(value, dict) and value.get("type") == "array":
            return {name: list(cases)}
    return {"cases": list(cases)}


def question_spec(schema):
    questions = ((schema or {}).get("properties") or {}).get("questions") or {}
    item = questions.get("items") or {}
    if "anyOf" in item:
        item = item["anyOf"][0]
    properties = item.get("properties") or {}
    number = None
    for name, value in properties.items():
        if name in ("points", "errors", "unsure", "missing"):
            continue
        enum = value.get("enum") if isinstance(value, dict) else None
        if enum:
            number = enum[0]
    point_ids = list(((properties.get("points") or {}).get("properties") or {}))
    return number, point_ids


def prompt_number(prompt):
    marker = "in this order:"
    if marker not in prompt:
        return None
    tail = prompt.split(marker, 1)[1].strip()
    digits = ""
    for character in tail:
        if character.isdigit():
            digits += character
        else:
            break
    return int(digits) if digits else None


def fix_sources_keep_held(prompt, number, point_ids):
    if "SOURCE-" in prompt or "RIGHT-IDEA-" in prompt:
        return {"1a": RULE_TEXT in prompt}
    return {"1a": any(marker in prompt for marker in ("HELD-H1", "HELD-H2", "HELD-K1", "HELD-K2"))}


class Fake:
    def __init__(self, judge=None, writer=None, grade=None):
        self.judge = judge
        self.writer = writer if writer is not None else [RULE_TEXT]
        self.grade = grade
        self.calls = []
        self.writer_index = 0

    @staticmethod
    def kind(schema):
        if not isinstance(schema, dict):
            return "judge"
        properties = schema.get("properties") or {}
        questions = properties.get("questions")
        if isinstance(questions, dict):
            item = questions.get("items") or {}
            if "anyOf" in item:
                item = item["anyOf"][0]
            if "points" in (item.get("properties") or {}):
                return "grade"
        if "text" in properties:
            return "writer"
        if schema.get("type") == "array":
            return "judge"
        for value in properties.values():
            if isinstance(value, dict) and value.get("type") == "array":
                return "judge"
        return "judge"

    def writer_calls(self):
        return [call for call in self.calls if call["kind"] == "writer"]

    def judge_calls(self):
        return [call for call in self.calls if call["kind"] == "judge"]

    def grade_calls(self):
        return [call for call in self.calls if call["kind"] == "grade"]

    def __call__(self, prompt, schema):
        kind = self.kind(schema)
        self.calls.append({"kind": kind, "prompt": prompt, "schema": schema})
        if kind == "grade":
            number, point_ids = question_spec(schema)
            if number is None:
                number = prompt_number(prompt)
            points = {}
            if self.grade is not None:
                points = dict(self.grade(prompt, number, point_ids))
            if point_ids:
                points = {pid: bool(points.get(pid)) for pid in point_ids}
            item = {"n": number if isinstance(number, int) else 1, "points": points,
                    "errors": [], "unsure": False}
            return {"title": "Graded", "detail": "Checked.", "teach": None,
                    "questions": [item], "follow_up": None}
        if kind == "writer":
            index = self.writer_index
            self.writer_index += 1
            return {"text": self.writer[min(index, len(self.writer) - 1)]}
        cases = self.judge(prompt) if self.judge is not None else []
        return wrap_cases(schema, cases)


class BlockingFake(Fake):
    def __init__(self, judge=None, writer=None, grade=None):
        super().__init__(judge=judge, writer=writer, grade=grade)
        self.entered = threading.Event()
        self.release = threading.Event()

    def __call__(self, prompt, schema):
        if not self.entered.is_set():
            self.entered.set()
            self.release.wait(10)
        return super().__call__(prompt, schema)


class SpecCase(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="edu4self-overseer-")
        self.addCleanup(shutil.rmtree, self.tmp, ignore_errors=True)

    def vault(self):
        return make_vault(tempfile.mkdtemp(dir=self.tmp))

    def review(self, vault, fake):
        return overseer.review_if_due(vault, {}, complete=fake, now=NOW)

    def rules(self, vault):
        path = rules_path(vault)
        if not os.path.isfile(path):
            return []
        return read_json(path).get("rules") or []

    def reviews(self, vault):
        return read_jsonl(reviews_path(vault))

    def seed_inbox(self, vault, entries):
        write_jsonl(os.path.join(vault, "_system", "inbox.jsonl"), entries)

    def seed_grades(self, vault, lines):
        write_jsonl(os.path.join(vault, "_system", "grades.jsonl"), lines)

    def append_grades(self, vault, lines):
        append_jsonl(os.path.join(vault, "_system", "grades.jsonl"), lines)

    def append_inbox(self, vault, entries):
        append_jsonl(os.path.join(vault, "_system", "inbox.jsonl"), entries)

    def seed_hints(self, vault, records):
        write_jsonl(os.path.join(vault, "_system", "hints.jsonl"), records)

    def append_hints(self, vault, records):
        append_jsonl(os.path.join(vault, "_system", "hints.jsonl"), records)

    def seed_reviews(self, vault, lines):
        write_jsonl(reviews_path(vault), lines)

    def seed_rules(self, vault, rules):
        write_json(rules_path(vault), {"rules": rules})


class TriggerTest(SpecCase):
    def test_two_graded_lessons_do_not_start_a_review(self):
        vault = self.vault()
        self.seed_grades(vault, plain_lessons(2))

        self.review(vault, Fake())

        self.assertEqual(self.reviews(vault), [])

    def test_three_graded_lessons_start_one_review(self):
        vault = self.vault()
        self.seed_grades(vault, plain_lessons(3))

        self.review(vault, Fake())

        lines = self.reviews(vault)
        self.assertEqual(len(lines), 1)
        self.assertEqual(lines[0].get("status"), "done")
        self.assertIsNone(lines[0].get("error"))
        self.assertIsNone(lines[0].get("proposed"))
        self.assertRegex(lines[0].get("id") or "", "^r-[0-9a-f]{12}$")
        self.assertTrue(lines[0].get("ts"))

    def test_a_review_needs_three_graded_lessons_since_the_last_one(self):
        vault = self.vault()
        self.seed_grades(vault, plain_lessons(2))
        self.seed_reviews(vault, [review_line(ts="2026-06-01T08:00:00+00:00")])

        self.review(vault, Fake())
        self.assertEqual(len(self.reviews(vault)), 1)

        self.append_grades(vault, plain_lessons(1, start=3))
        self.review(vault, Fake())
        self.assertEqual(len(self.reviews(vault)), 2)

    def test_regrades_follow_ups_done_grades_and_reused_grades_do_not_count(self):
        vault = self.vault()
        lines = plain_lessons(2)
        lines.append(grade_line("g-done", "done-attempt", kind="done"))
        lines.append(grade_line("g-follow", "follow-attempt", kind="follow-up"))
        lines.append(grade_line("g-regrade", "plain-attempt-1", regrade_of="plain-1"))
        lines.append(grade_line("g-reused", "reused-attempt", reused={"%s#1" % TASK_SRC: "plain-1"}))
        self.seed_grades(vault, lines)

        self.review(vault, Fake())
        self.assertEqual(self.reviews(vault), [])

        self.append_grades(vault, plain_lessons(1, start=3))
        self.review(vault, Fake())
        self.assertEqual(len(self.reviews(vault)), 1)


class RetryTest(SpecCase):
    def test_a_failed_review_retries_after_one_graded_lesson(self):
        vault = self.vault()
        self.seed_reviews(vault, [
            review_line("r-done00000001", ts="2026-06-01T08:00:00+00:00"),
            review_line("r-fail00000002", status="failed", ts="2026-06-01T09:00:00+00:00", error="boom"),
        ])
        self.seed_grades(vault, plain_lessons(1, ts="2026-06-01T09:30:00+00:00"))

        self.review(vault, Fake())

        self.assertEqual(len(self.reviews(vault)), 3)
        self.assertEqual(self.reviews(vault)[-1].get("status"), "done")

    def test_a_failed_review_waits_for_a_lesson_after_the_failure(self):
        vault = self.vault()
        self.seed_reviews(vault, [
            review_line("r-done00000001", ts="2026-06-01T08:00:00+00:00"),
            review_line("r-fail00000002", status="failed", ts="2026-06-01T09:00:00+00:00", error="boom"),
        ])
        self.seed_grades(vault, plain_lessons(3, ts="2026-06-01T08:30:00+00:00"))

        self.review(vault, Fake())

        self.assertEqual(len(self.reviews(vault)), 2)

    def test_the_retry_reviews_the_lessons_the_failure_skipped(self):
        vault = self.vault()
        inbox, grades = idea_world(base="2026-06-01T08:00:00+00:00")
        self.seed_inbox(vault, inbox)
        self.seed_grades(vault, grades + plain_lessons(1, ts="2026-06-01T09:30:00+00:00"))
        self.seed_reviews(vault, [
            review_line("r-done00000001", ts="2026-06-01T07:00:00+00:00"),
            review_line("r-fail00000002", status="failed", ts="2026-06-01T09:00:00+00:00", error="boom"),
        ])
        fake = Fake(judge=lambda prompt: [])

        self.review(vault, fake)

        self.assertEqual(self.reviews(vault)[-1].get("status"), "done")
        prompt = fake.judge_calls()[0]["prompt"]
        self.assertIn("RIGHT-IDEA-B1", prompt)
        self.assertIn("RIGHT-IDEA-B3", prompt)


class StatusLineTest(SpecCase):
    def test_after_a_clean_review_the_line_counts_down(self):
        vault = self.vault()
        self.seed_grades(vault, plain_lessons(3))
        self.review(vault, Fake())
        self.assertEqual(overseer.status_line(vault),
                         "Tutor review found nothing to change. Next after 3 more graded lessons.")

        self.append_grades(vault, plain_lessons(1, start=10, ts="2026-06-01T13:00:00+00:00"))
        self.assertEqual(overseer.status_line(vault),
                         "Tutor review found nothing to change. Next after 2 more graded lessons.")

        self.append_grades(vault, plain_lessons(1, start=11, ts="2026-06-01T13:01:00+00:00"))
        self.assertEqual(overseer.status_line(vault),
                         "Tutor review found nothing to change. Next after 1 more graded lesson.")

    def test_a_candidate_that_failed_replay_counts_as_clean(self):
        vault = self.vault()
        inbox, grades = dispute_world()
        self.seed_inbox(vault, inbox)
        self.seed_grades(vault, grades)
        fake = Fake(judge=lambda prompt: [], grade=lambda prompt, number, point_ids: {"1a": True})

        self.review(vault, fake)

        self.assertEqual([rule.get("status") for rule in self.rules(vault)], ["dismissed"])
        self.assertTrue(overseer.status_line(vault).startswith(
            "Tutor review found nothing to change. Next after 3 more graded lessons."))

    def test_the_line_names_what_the_rule_changes(self):
        for index, (applies, words) in enumerate((
                ("grading", "how it grades"),
                ("hints", "how it gives hints"),
                ("lessons", "how it writes lessons"),
                ("exams", "how it writes exams"))):
            vault = self.vault()
            self.seed_rules(vault, [rule_row("t-%012d" % index, "proposed", applies, "A rule.")])
            self.assertEqual(overseer.status_line(vault),
                             "Your tutor suggests a change to %s. Review it" % words)


class JudgeTest(SpecCase):
    def test_a_failed_grade_check_fails_the_review(self):
        vault = self.vault()
        inbox, grades = idea_world()
        self.seed_inbox(vault, inbox)
        self.seed_grades(vault, grades)

        class Broken(Fake):
            def __call__(self, prompt, schema):
                if self.kind(schema) == "judge":
                    raise RuntimeError("the model timed out")
                return super().__call__(prompt, schema)

        self.review(vault, Broken())

        review = self.reviews(vault)[-1]
        self.assertEqual(review.get("status"), "failed")
        self.assertEqual(review.get("error"), "the grade check did not come back")

    def test_the_judgment_sees_at_most_the_twenty_most_recent_missed_questions(self):
        vault = self.vault()
        inbox, grades = [], []
        for index in range(1, 26):
            name = "b%d" % index
            inbox.append(attempt(name, answers=("RIGHT-IDEA-%s it is %s" % (name.upper(), IDEA_QUOTE),),
                                 ts=stamp(DEFAULT_TS, index)))
            grades.append(grade_line("g-%s" % name, name, points=({"1a": False},),
                                     ts=stamp(DEFAULT_TS, index)))
        self.seed_inbox(vault, inbox)
        self.seed_grades(vault, grades)
        fake = Fake(judge=lambda prompt: [])

        self.review(vault, fake)

        prompt = fake.judge_calls()[0]["prompt"]
        self.assertNotIn("g-b5", prompt)
        self.assertIn("g-b6", prompt)
        self.assertIn("g-b25", prompt)


class ProposedHoldTest(SpecCase):
    def test_a_proposed_rule_holds_back_another_while_the_review_runs(self):
        vault = self.vault()
        inbox, grades = dispute_world()
        self.seed_inbox(vault, inbox)
        self.seed_grades(vault, grades)
        self.seed_rules(vault, [rule_row("t-000000000001", "proposed", "hints", "Wait for me.")])
        fake = Fake(judge=lambda prompt: [], grade=fix_sources_keep_held)

        self.review(vault, fake)

        rules = self.rules(vault)
        self.assertEqual([rule.get("id") for rule in rules], ["t-000000000001"])
        self.assertEqual(rules[0].get("status"), "proposed")
        self.assertEqual(fake.writer_calls(), [])
        self.assertEqual(self.reviews(vault)[-1].get("status"), "done")
        self.assertIsNone(self.reviews(vault)[-1].get("proposed"))


class WriterContextTest(SpecCase):
    def test_the_writer_sees_the_disputed_grade_and_the_regrade(self):
        vault = self.vault()
        inbox, grades = dispute_world()
        self.seed_inbox(vault, inbox)
        self.seed_grades(vault, grades)
        fake = Fake(judge=lambda prompt: [], grade=fix_sources_keep_held)

        self.review(vault, fake)

        prompt = fake.writer_calls()[0]["prompt"]
        self.assertIn("The grade the learner disputed:", prompt)
        self.assertIn("The regrade:", prompt)
        self.assertIn('"1a": false', prompt)
        self.assertIn('"1a": true', prompt)


class UnreadableRulesTest(SpecCase):
    def test_an_unreadable_rules_file_is_named_and_stops_the_review(self):
        vault = self.vault()
        self.seed_grades(vault, plain_lessons(3))
        write_text(rules_path(vault), "{not json")

        self.assertEqual(overseer.status_line(vault), overseer.UNREADABLE_RULES)
        self.assertIsNone(self.review(vault, Fake()))
        self.assertEqual(self.reviews(vault), [])
        with open(rules_path(vault), encoding="utf-8") as fh:
            self.assertEqual(fh.read(), "{not json")

    def test_an_unreadable_rules_file_leaves_the_page_without_rules(self):
        vault = self.vault()
        write_text(rules_path(vault), "[]")
        payload = overseer.tutor_payload(vault)
        self.assertEqual(payload["status_line"], overseer.UNREADABLE_RULES)
        self.assertIsNone(payload["suggested"])
        self.assertEqual(payload["active"], [])

    def test_a_missing_rules_file_still_counts_the_lessons(self):
        vault = self.vault()
        self.seed_grades(vault, plain_lessons(3))
        self.review(vault, Fake())
        self.assertEqual(len(self.reviews(vault)), 1)


class SeenSinceTest(SpecCase):
    def test_a_grading_rule_counts_the_cases_seen_since_it_started(self):
        vault = self.vault()
        inbox, grades = dispute_world(base="2026-06-01T12:00:00+00:00")
        self.seed_inbox(vault, inbox)
        self.seed_grades(vault, grades)
        self.seed_rules(vault, [rule_row("t-000000000001", "active", "grading", "A rule.")])

        payload = overseer.tutor_payload(vault)

        self.assertEqual(payload["active"][0].get("seen_since"), 3)

    def test_a_rule_sees_nothing_since_a_later_start(self):
        vault = self.vault()
        inbox, grades = dispute_world()
        self.seed_inbox(vault, inbox)
        self.seed_grades(vault, grades)
        rule = rule_row("t-000000000001", "active", "grading", "A rule.")
        rule["decided_at"] = "2026-06-01T13:00:00+00:00"
        self.seed_rules(vault, [rule])

        payload = overseer.tutor_payload(vault)

        self.assertEqual(payload["active"][0].get("seen_since"), 0)

    def test_a_hint_rule_counts_the_hints_seen_since_it_started(self):
        vault = self.vault()
        self.seed_hints(vault, [
            hint_record("h-1", "gives away: one", text="HINT-TEXT-ONE", ts="2026-06-01T12:00:00+00:00"),
            hint_record("h-2", "too long", text="HINT-TEXT-TWO", ts="2026-06-01T12:00:00+00:00"),
        ])
        self.seed_rules(vault, [rule_row("t-000000000001", "active", "hints", "A rule.",
                                         pattern=PATTERN_HINTS)])

        payload = overseer.tutor_payload(vault)

        self.assertEqual(payload["active"][0].get("seen_since"), 1)

    def test_a_judged_case_seen_in_two_reviews_counts_once(self):
        vault = self.vault()
        self.seed_grades(vault, [grade_line("g-1", "a1", ts="2026-06-01T12:00:00+00:00")])
        judged = [{"key": "%s|g-1|%s#1" % (PATTERN_IDEA, TASK_SRC), "grade": "g-1", "hint": None,
                   "q": "%s#1" % TASK_SRC, "quote": IDEA_QUOTE, "point": "1a"}]
        self.seed_reviews(vault, [
            dict(review_line("r-000000000001", ts="2026-06-01T11:30:00+00:00"), judged=judged),
            dict(review_line("r-000000000002", ts="2026-06-01T11:40:00+00:00"), judged=judged),
        ])
        self.seed_rules(vault, [rule_row("t-000000000001", "active", "grading", "A rule.",
                                         pattern=PATTERN_IDEA)])

        payload = overseer.tutor_payload(vault)

        self.assertEqual(payload["active"][0].get("seen_since"), 1)


class HintCacheTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="edu4self-overseer-hint-cache-")
        self.addCleanup(shutil.rmtree, self.tmp, ignore_errors=True)
        self.vault = make_vault(tempfile.mkdtemp(dir=self.tmp))

    def test_a_cached_hint_is_reused_only_for_the_same_hint_rules(self):
        calls = []

        class HintFake:
            def __call__(self, prompt, schema):
                properties = (schema or {}).get("properties") or {}
                if "hint" in properties:
                    calls.append(prompt)
                    return {"hint": "Ask yourself what still comes back tomorrow."}
                return {"gives_away": False, "reason": ""}

        first = live_help.hint(self.vault, TOPIC, TASK_SRC, 1, {}, complete=HintFake(), now=NOW)
        self.assertEqual(first["source"], "personal")
        self.assertEqual(len(calls), 1)

        second = live_help.hint(self.vault, TOPIC, TASK_SRC, 1, {}, complete=HintFake(), now=NOW)
        self.assertEqual(second["source"], "personal")
        self.assertEqual(len(calls), 1)

        write_json(rules_path(self.vault), {"rules": [
            rule_row("t-000000000001", "active", "hints", "HINT-RULE-TEXT", pattern=PATTERN_HINTS)]})
        third = live_help.hint(self.vault, TOPIC, TASK_SRC, 1, {}, complete=HintFake(), now=NOW)
        self.assertEqual(third["source"], "personal")
        self.assertEqual(len(calls), 2)

    def test_the_hint_writer_sees_every_profile_section(self):
        line = lambda text: {"skill_id": None, "text": text, "evidence_ids": []}
        write_json(os.path.join(self.vault, "_system", "profile.json"), {
            "knows": [line("KNOWS-MARKER")],
            "misconceptions": [line("MISCONCEPTION-MARKER")],
            "habits": [line("HABITS-MARKER")],
            "said": [line("SAID-MARKER")],
            "resolved": [],
        })
        prompts = []

        def complete(prompt, schema):
            prompts.append(prompt)
            if "hint" in schema["properties"]:
                return {"hint": "Try a short example first."}
            return {"gives_away": False, "reason": ""}

        live_help.hint(self.vault, TOPIC, TASK_SRC, 1, {}, complete=complete, now=NOW)

        for marker in ("KNOWS-MARKER", "MISCONCEPTION-MARKER", "HABITS-MARKER", "SAID-MARKER"):
            self.assertIn(marker, prompts[0])


class DisputeWonTest(SpecCase):
    def test_three_disputes_propose_a_grading_rule(self):
        vault = self.vault()
        inbox, grades = dispute_world()
        self.seed_inbox(vault, inbox)
        self.seed_grades(vault, grades)
        fake = Fake(judge=lambda prompt: [], grade=fix_sources_keep_held)

        self.review(vault, fake)

        rules = self.rules(vault)
        self.assertEqual(len(rules), 1)
        rule = rules[0]
        self.assertEqual(rule.get("pattern"), PATTERN_DISPUTE)
        self.assertEqual(rule.get("applies_to"), "grading")
        self.assertEqual(rule.get("status"), "proposed")
        self.assertEqual(rule.get("text"), RULE_TEXT)
        self.assertRegex(rule.get("id") or "", "^t-[0-9a-f]{12}$")
        self.assertTrue(rule.get("proposed_at"))
        self.assertIsNone(rule.get("decided_at"))
        self.assertEqual(rule.get("replay"), {"fixed": 3, "of": 3, "held_kept": 4, "held": 4, "runs": 3})
        keys = {case.get("key") for case in rule.get("cases") or []}
        self.assertEqual(keys, {"%s|r-%s|%s#1" % (PATTERN_DISPUTE, name, TASK_SRC) for name in ("a1", "a2", "a3")})
        for case in rule.get("cases") or []:
            self.assertIsNone(case.get("hint"))
            self.assertTrue(str(case.get("grade") or "").startswith("r-"))
        writer_calls = fake.writer_calls()
        self.assertEqual(len(writer_calls), 1)
        self.assertIn("DISPUTE-NOTE-A1", writer_calls[0]["prompt"])
        review = self.reviews(vault)[-1]
        self.assertEqual(review.get("status"), "done")
        self.assertEqual(review.get("proposed"), rule.get("id"))

    def test_a_regrade_with_no_changed_point_is_not_a_case(self):
        vault = self.vault()
        inbox, grades = dispute_world(changed=False)
        self.seed_inbox(vault, inbox)
        self.seed_grades(vault, grades)
        fake = Fake(judge=lambda prompt: [])

        self.review(vault, fake)

        self.assertEqual(fake.writer_calls(), [])
        self.assertEqual(self.rules(vault), [])
        self.assertEqual(self.reviews(vault)[-1].get("status"), "done")

    def test_two_cases_stay_unhandled_for_the_next_review(self):
        vault = self.vault()
        inbox, grades = dispute_world(sources=("a1", "a2"), held=())
        grades.append(grade_line("g-plain", "plain-attempt", points=({"1a": True},)))
        self.seed_inbox(vault, inbox)
        self.seed_grades(vault, grades)
        first = Fake(judge=lambda prompt: [])
        self.review(vault, first)
        self.assertEqual(first.writer_calls(), [])
        self.assertEqual(self.rules(vault), [])

        more_inbox, more_grades = dispute_world(sources=("a3",), base="2026-06-01T13:00:00+00:00")
        self.append_inbox(vault, more_inbox)
        self.append_grades(vault, more_grades)
        second = Fake(judge=lambda prompt: [], grade=fix_sources_keep_held)
        self.review(vault, second)

        proposed = [rule for rule in self.rules(vault) if rule.get("status") == "proposed"]
        self.assertEqual(len(proposed), 1)
        keys = {case.get("key") for case in proposed[0].get("cases") or []}
        self.assertEqual(keys, {"%s|r-%s|%s#1" % (PATTERN_DISPUTE, name, TASK_SRC) for name in ("a1", "a2", "a3")})


class RightIdeaTest(SpecCase):
    def test_three_judged_answers_propose_a_grading_rule(self):
        vault = self.vault()
        inbox, grades = idea_world()
        self.seed_inbox(vault, inbox)
        self.seed_grades(vault, grades)
        mapping = [("RIGHT-IDEA-B1", "g-b1"), ("RIGHT-IDEA-B2", "g-b2"), ("RIGHT-IDEA-B3", "g-b3")]

        def judge(prompt):
            return [{"grade": grade_id, "q": "%s#1" % TASK_SRC, "point": "1a", "quote": IDEA_QUOTE}
                    for marker, grade_id in mapping if marker in prompt]

        fake = Fake(judge=judge, grade=fix_sources_keep_held)

        self.review(vault, fake)

        rules = self.rules(vault)
        self.assertEqual(len(rules), 1)
        rule = rules[0]
        self.assertEqual(rule.get("pattern"), PATTERN_IDEA)
        self.assertEqual(rule.get("applies_to"), "grading")
        self.assertEqual(rule.get("status"), "proposed")
        self.assertEqual(rule.get("replay"), {"fixed": 3, "of": 3, "held_kept": 4, "held": 4, "runs": 3})
        keys = {case.get("key") for case in rule.get("cases") or []}
        self.assertEqual(keys, {"%s|g-%s|%s#1" % (PATTERN_IDEA, name, TASK_SRC) for name in ("b1", "b2", "b3")})

    def test_a_judged_answer_failing_the_code_checks_is_not_a_case(self):
        vault = self.vault()
        inbox, grades = idea_world()
        self.seed_inbox(vault, inbox)
        self.seed_grades(vault, grades)
        invalid = [
            {"grade": "g-b1", "q": "%s#1" % TASK_SRC, "point": "1a", "quote": "this quote is nowhere in the answer"},
            {"grade": "g-unknown", "q": "%s#1" % TASK_SRC, "point": "1a", "quote": IDEA_QUOTE},
            {"grade": "g-b3", "q": "%s#1" % TASK_HELD, "point": "1a", "quote": IDEA_QUOTE},
        ]
        extracted = [{"grade": "g-b3", "q": "%s#1" % TASK_SRC, "point": "2a", "quote": IDEA_QUOTE}]
        fake = Fake(judge=lambda prompt: invalid + extracted)

        self.review(vault, fake)

        self.assertEqual(fake.writer_calls(), [])
        self.assertEqual(self.rules(vault), [])
        self.assertEqual(self.reviews(vault)[-1].get("status"), "done")


class HintsTest(SpecCase):
    def test_three_giveaway_hints_propose_a_hint_rule(self):
        vault = self.vault()
        self.seed_grades(vault, plain_lessons(3))
        self.seed_hints(vault, [
            hint_record("h-1", "gives away: it names the point", text="HINT-TEXT-ONE"),
            hint_record("h-2", "copies the key", text="HINT-TEXT-TWO"),
            hint_record("h-3", "gives away: it states the answer", text="HINT-TEXT-THREE"),
        ])
        fake = Fake(judge=lambda prompt: [])

        self.review(vault, fake)

        rules = self.rules(vault)
        self.assertEqual(len(rules), 1)
        rule = rules[0]
        self.assertEqual(rule.get("pattern"), PATTERN_HINTS)
        self.assertEqual(rule.get("applies_to"), "hints")
        self.assertEqual(rule.get("status"), "proposed")
        self.assertIsNone(rule.get("replay"))
        keys = {case.get("key") for case in rule.get("cases") or []}
        self.assertEqual(keys, {"%s|h-%d|%s#1" % (PATTERN_HINTS, index, TASK_SRC) for index in (1, 2, 3)})
        for case in rule.get("cases") or []:
            self.assertIsNone(case.get("grade"))
        writer_calls = fake.writer_calls()
        self.assertEqual(len(writer_calls), 1)
        self.assertIn("HINT-TEXT-ONE", writer_calls[0]["prompt"])
        self.assertIn("gives away", writer_calls[0]["prompt"])

    def test_hints_rejected_for_other_reasons_are_not_cases(self):
        vault = self.vault()
        self.seed_grades(vault, plain_lessons(3))
        self.seed_hints(vault, [
            hint_record("h-1", "too long", text="HINT-TEXT-ONE"),
            hint_record("h-2", "error: the hint came back empty", text="HINT-TEXT-TWO"),
            hint_record("h-3", "too long", text="HINT-TEXT-THREE"),
        ])
        fake = Fake(judge=lambda prompt: [])

        self.review(vault, fake)

        self.assertEqual(fake.writer_calls(), [])
        self.assertEqual(self.rules(vault), [])
        self.assertEqual(self.reviews(vault)[-1].get("status"), "done")

    def test_a_handled_case_is_not_counted_again(self):
        vault = self.vault()
        self.seed_grades(vault, plain_lessons(3))
        self.seed_hints(vault, [
            hint_record("h-1", "gives away: one", text="HINT-TEXT-ONE"),
            hint_record("h-2", "gives away: two", text="HINT-TEXT-TWO"),
            hint_record("h-3", "gives away: three", text="HINT-TEXT-THREE"),
        ])
        first = Fake(judge=lambda prompt: [])
        self.review(vault, first)
        rules = self.rules(vault)
        self.assertEqual(len(rules), 1)
        self.assertEqual(len(rules[0].get("cases") or []), 3)
        rules[0]["status"] = "dismissed"
        rules[0]["decided_at"] = NOW.isoformat()
        self.seed_rules(vault, rules)

        self.append_hints(vault, [
            hint_record("h-4", "gives away: four", text="HINT-TEXT-FOUR", ts="2026-06-01T13:00:00+00:00"),
            hint_record("h-5", "gives away: five", text="HINT-TEXT-FIVE", ts="2026-06-01T13:00:00+00:00"),
            hint_record("h-6", "gives away: six", text="HINT-TEXT-SIX", ts="2026-06-01T13:00:00+00:00"),
        ])
        self.append_grades(vault, plain_lessons(3, start=10, ts="2026-06-01T13:00:00+00:00"))
        second = Fake(judge=lambda prompt: [])
        self.review(vault, second)

        proposed = [rule for rule in self.rules(vault) if rule.get("status") == "proposed"]
        self.assertEqual(len(proposed), 1)
        keys = {case.get("key") for case in proposed[0].get("cases") or []}
        self.assertEqual(keys, {"%s|h-%d|%s#1" % (PATTERN_HINTS, index, TASK_SRC) for index in (4, 5, 6)})


class WriterTest(SpecCase):
    def test_the_writer_gets_one_retry_with_the_reasons(self):
        vault = self.vault()
        self.seed_grades(vault, plain_lessons(3))
        self.seed_hints(vault, [
            hint_record("h-1", "gives away: one", text="HINT-TEXT-ONE"),
            hint_record("h-2", "gives away: two", text="HINT-TEXT-TWO"),
            hint_record("h-3", "gives away: three", text="HINT-TEXT-THREE"),
        ])
        too_long = "This rule repeats itself without end. " * 20
        fake = Fake(judge=lambda prompt: [], writer=[too_long, RULE_TEXT])

        self.review(vault, fake)

        writer_calls = fake.writer_calls()
        self.assertEqual(len(writer_calls), 2)
        retry = writer_calls[1]["prompt"].lower()
        self.assertTrue("300" in retry or "character" in retry, writer_calls[1]["prompt"])
        rules = self.rules(vault)
        self.assertEqual(len(rules), 1)
        self.assertEqual(rules[0].get("text"), RULE_TEXT)

    def test_a_second_writer_failure_fails_the_review_and_proposes_nothing(self):
        vault = self.vault()
        self.seed_grades(vault, plain_lessons(3))
        self.seed_hints(vault, [
            hint_record("h-1", "gives away: one", text="HINT-TEXT-ONE"),
            hint_record("h-2", "gives away: two", text="HINT-TEXT-TWO"),
            hint_record("h-3", "gives away: three", text="HINT-TEXT-THREE"),
        ])
        too_long = "This rule repeats itself without end. " * 20
        fake = Fake(judge=lambda prompt: [], writer=[too_long, too_long])

        self.review(vault, fake)

        self.assertEqual(len(fake.writer_calls()), 2)
        review = self.reviews(vault)[-1]
        self.assertEqual(review.get("status"), "failed")
        self.assertIsNone(review.get("proposed"))
        self.assertEqual([rule for rule in self.rules(vault) if rule.get("status") == "proposed"], [])


class ReplayTest(SpecCase):
    def prepare(self):
        vault = self.vault()
        inbox, grades = dispute_world()
        self.seed_inbox(vault, inbox)
        self.seed_grades(vault, grades)
        return vault

    def test_a_redundant_rule_is_not_proposed(self):
        vault = self.prepare()
        fake = Fake(judge=lambda prompt: [], grade=lambda prompt, number, point_ids: {"1a": True})

        self.review(vault, fake)

        self.assertEqual(len(fake.writer_calls()), 1)
        self.assertEqual([rule for rule in self.rules(vault) if rule.get("status") == "proposed"], [])
        self.assertEqual(self.reviews(vault)[-1].get("status"), "done")

    def test_a_rule_that_does_not_fix_every_source_is_not_proposed(self):
        vault = self.prepare()

        def grade(prompt, number, point_ids):
            if "SOURCE-" in prompt:
                return {"1a": "SOURCE-A2" not in prompt and RULE_TEXT in prompt}
            return {"1a": "HELD-H3" not in prompt and "HELD-H4" not in prompt}

        fake = Fake(judge=lambda prompt: [], grade=grade)

        self.review(vault, fake)

        self.assertEqual([rule for rule in self.rules(vault) if rule.get("status") == "proposed"], [])
        self.assertEqual(self.reviews(vault)[-1].get("status"), "done")

    def test_a_changed_held_out_question_rejects_the_rule(self):
        vault = self.prepare()

        def grade(prompt, number, point_ids):
            if "SOURCE-" in prompt:
                return {"1a": RULE_TEXT in prompt}
            if "HELD-H3" in prompt or "HELD-H4" in prompt:
                return {"1a": RULE_TEXT in prompt}
            return {"1a": True}

        fake = Fake(judge=lambda prompt: [], grade=grade)

        self.review(vault, fake)

        self.assertEqual([rule for rule in self.rules(vault) if rule.get("status") == "proposed"], [])
        self.assertEqual(self.reviews(vault)[-1].get("status"), "done")
        dismissed = [rule for rule in self.rules(vault) if rule.get("status") == "dismissed"]
        self.assertEqual(len(dismissed), 1)
        self.assertTrue(dismissed[0].get("decided_at"))
        self.assertIsInstance(dismissed[0].get("replay"), dict)
        self.assertEqual(len(dismissed[0].get("cases") or []), 3)

    def test_too_few_held_out_questions_fail_the_review(self):
        vault = self.vault()
        inbox, grades = dispute_world(held=(("h1", True), ("h2", False)))
        self.seed_inbox(vault, inbox)
        self.seed_grades(vault, grades)
        fake = Fake(judge=lambda prompt: [], grade=fix_sources_keep_held)

        self.review(vault, fake)

        review = self.reviews(vault)[-1]
        self.assertEqual(review.get("status"), "failed")
        self.assertEqual(review.get("error"), "not enough past answers to test on")
        self.assertIsNone(review.get("proposed"))
        self.assertEqual([rule for rule in self.rules(vault) if rule.get("status") == "proposed"], [])


class GradePromptTest(SpecCase):
    def test_active_grading_rules_enter_the_prompt_and_never_the_basis(self):
        vault = self.vault()
        self.seed_inbox(vault, [attempt("a1", answers=("My answer from memory.",))])
        self.seed_rules(vault, [
            rule_row("t-111111111111", "active", "grading", "GRADING-RULE-TEXT-MARKER"),
            rule_row("t-222222222222", "active", "hints", "HINTS-RULE-TEXT-MARKER"),
            rule_row("t-333333333333", "active", "lessons", "LESSONS-RULE-TEXT-MARKER"),
            rule_row("t-444444444444", "active", "exams", "EXAMS-RULE-TEXT-MARKER"),
            rule_row("t-555555555555", "proposed", "grading", "PROPOSED-RULE-TEXT-MARKER"),
        ])
        fake = Fake(grade=lambda prompt, number, point_ids: {"1a": True})

        result = grader.grade_attempt(vault, "a1", {}, now=NOW, complete=fake, later=lambda task: None)

        prompt = fake.grade_calls()[0]["prompt"]
        self.assertIn("Rules the learner accepted for their tutor:", prompt)
        self.assertIn("GRADING-RULE-TEXT-MARKER", prompt)
        for marker in ("HINTS-RULE-TEXT-MARKER", "LESSONS-RULE-TEXT-MARKER",
                       "EXAMS-RULE-TEXT-MARKER", "PROPOSED-RULE-TEXT-MARKER"):
            self.assertNotIn(marker, prompt)
        self.assertEqual(result["grade"].get("basis"), grader._basis(KEY_SRC, ""))


class ConcurrentReviewTest(SpecCase):
    def test_a_review_that_is_already_running_is_not_started_twice(self):
        vault = self.vault()
        self.seed_inbox(vault, [attempt("a3", answers=("A missed answer.",))])
        lines = plain_lessons(2)
        lines.append(grade_line("plain-3", "a3", points=({"1a": False},)))
        self.seed_grades(vault, lines)
        fake = BlockingFake(judge=lambda prompt: [])

        first = threading.Thread(target=lambda: overseer.review_if_due(vault, {}, complete=fake, now=NOW))
        first.start()
        self.assertTrue(fake.entered.wait(10), "the first review never made a model call")
        lock_files = [name for name in os.listdir(overseer_dir(vault))
                      if name not in ("rules.json", "reviews.jsonl")]
        self.assertTrue(lock_files, "no lock file in _system/overseer while a review is running")

        started = threading.Event()

        def second_review():
            started.set()
            overseer.review_if_due(vault, {}, complete=fake, now=NOW)

        second = threading.Thread(target=second_review)
        second.daemon = True
        second.start()
        self.assertTrue(started.wait(5))
        time.sleep(0.2)
        fake.release.set()
        first.join(20)
        second.join(20)

        self.assertEqual(len(self.reviews(vault)), 1)


class TutorApiTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="edu4self-overseer-api-")
        self.addCleanup(shutil.rmtree, self.tmp, ignore_errors=True)
        self.vault = make_vault(tempfile.mkdtemp(dir=self.tmp))
        self.port = free_port()
        self.httpd = server.make_server(self.vault, self.port)
        self.thread = threading.Thread(target=self.httpd.serve_forever, daemon=True)
        self.thread.start()
        self.addCleanup(self.thread.join, 5)
        self.addCleanup(self.httpd.server_close)
        self.addCleanup(self.httpd.shutdown)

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
        return response.status, (json.loads(data) if data else {})

    def stored_rules(self):
        return read_json(rules_path(self.vault)).get("rules") or []

    def test_the_tutor_page_lists_the_suggested_and_active_rules(self):
        self.seed({"rules": [
            rule_row("t-000000000001", "proposed", "grading", "PROPOSED-TEXT"),
            rule_row("t-000000000002", "active", "hints", "ACTIVE-TEXT"),
            rule_row("t-000000000003", "removed", "grading", "REMOVED-TEXT"),
        ]})

        status, payload = self.request("GET", "/api/tutor")

        self.assertEqual(status, 200, payload)
        self.assertIn("status_line", payload)
        self.assertTrue(payload["status_line"].startswith("Your tutor suggests"))
        self.assertEqual(payload["suggested"].get("id"), "t-000000000001")
        self.assertEqual([rule.get("id") for rule in payload["active"]], ["t-000000000002"])

    def test_deciding_a_rule_that_is_not_proposed_is_a_conflict(self):
        self.seed({"rules": [rule_row("t-000000000002", "active", "grading", "ACTIVE-TEXT")]})

        status, _ = self.request("POST", "/api/tutor/decide",
                                 {"id": "t-000000000002", "decision": "use"})

        self.assertEqual(status, 409)
        self.assertEqual(self.stored_rules()[0].get("status"), "active")

    def test_using_a_proposed_rule_makes_it_active(self):
        self.seed({"rules": [rule_row("t-000000000001", "proposed", "grading", "PROPOSED-TEXT")]})

        status, payload = self.request("POST", "/api/tutor/decide",
                                       {"id": "t-000000000001", "decision": "use"})

        self.assertEqual(status, 200, payload)
        self.assertEqual(self.stored_rules()[0].get("status"), "active")

    def test_dismissing_a_proposed_rule_marks_it_dismissed(self):
        self.seed({"rules": [rule_row("t-000000000001", "proposed", "grading", "PROPOSED-TEXT")]})

        status, payload = self.request("POST", "/api/tutor/decide",
                                       {"id": "t-000000000001", "decision": "dismiss"})

        self.assertEqual(status, 200, payload)
        self.assertEqual(self.stored_rules()[0].get("status"), "dismissed")

    def test_removing_a_rule_that_is_not_active_is_a_conflict(self):
        self.seed({"rules": [rule_row("t-000000000001", "proposed", "grading", "PROPOSED-TEXT")]})

        status, _ = self.request("POST", "/api/tutor/remove", {"id": "t-000000000001"})

        self.assertEqual(status, 409)
        self.assertEqual(self.stored_rules()[0].get("status"), "proposed")

    def test_removing_an_active_rule_marks_it_removed(self):
        self.seed({"rules": [rule_row("t-000000000002", "active", "grading", "ACTIVE-TEXT")]})

        status, payload = self.request("POST", "/api/tutor/remove", {"id": "t-000000000002"})

        self.assertEqual(status, 200, payload)
        self.assertEqual(self.stored_rules()[0].get("status"), "removed")

    def test_the_status_line_reports_a_failed_review(self):
        self.seed({"rules": []})
        write_jsonl(reviews_path(self.vault),
                    [review_line(status="failed", ts="2026-06-01T11:00:00+00:00", error="boom")])

        status, payload = self.request("GET", "/api/tutor")

        self.assertEqual(status, 200, payload)
        self.assertTrue(payload["status_line"].startswith("The last tutor review didn't finish"))

    def test_the_status_line_counts_graded_lessons(self):
        self.seed({"rules": []})
        write_jsonl(os.path.join(self.vault, "_system", "grades.jsonl"), plain_lessons(1))

        status, payload = self.request("GET", "/api/tutor")

        self.assertEqual(status, 200, payload)
        self.assertIn("2 more graded lessons", payload["status_line"])

    def test_an_active_rule_carries_what_it_saw_since_it_started(self):
        self.seed({"rules": [rule_row("t-000000000002", "active", "grading", "ACTIVE-TEXT")]})
        inbox, grades = dispute_world(base="2026-06-01T12:00:00+00:00")
        write_jsonl(os.path.join(self.vault, "_system", "inbox.jsonl"), inbox)
        write_jsonl(os.path.join(self.vault, "_system", "grades.jsonl"), grades)

        status, payload = self.request("GET", "/api/tutor")

        self.assertEqual(status, 200, payload)
        self.assertEqual(payload["active"][0].get("seen_since"), 3)

    def seed(self, data):
        write_json(rules_path(self.vault), data)


class RulesCliTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="edu4self-overseer-cli-")
        self.addCleanup(shutil.rmtree, self.tmp, ignore_errors=True)
        self.bin = os.path.join(self.tmp, "bin")
        os.makedirs(self.bin)
        self.env = dict(os.environ, EDU4SELF_CONFIG_HOME=os.path.join(self.tmp, "cfg"), HOME=self.tmp,
                        CLAUDE_CONFIG_DIR=os.path.join(self.tmp, "claude"), PATH=self.bin,
                        EDU4SELF_NO_UPDATE_CHECK="1")
        for key in ("EDU4SELF_CLAUDE", "EDU4SELF_CODEX", "EDU4SELF_GEMINI", "EDU4SELF_LLM_CONFIG",
                    "EDU4SELF_VAULT", "EDU4SELF_PORT"):
            self.env.pop(key, None)
        self.vault = os.path.join(self.tmp, "vault")
        result = subprocess.run([sys.executable, CLI, "init", self.vault, "--name", "Kim",
                                 "--port", str(free_port())], env=self.env, stdin=subprocess.DEVNULL,
                                stdout=subprocess.PIPE, stderr=subprocess.PIPE, encoding="utf-8", timeout=120)
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)

    def test_the_rules_command_prints_active_rules_grouped_by_what_they_apply_to(self):
        write_json(rules_path(self.vault), {"rules": [
            rule_row("t-000000000001", "active", "grading", "GRADING-MARKER-TEXT"),
            rule_row("t-000000000002", "active", "hints", "HINTS-MARKER-TEXT"),
            rule_row("t-000000000003", "active", "lessons", "LESSONS-MARKER-TEXT"),
            rule_row("t-000000000004", "active", "exams", "EXAMS-MARKER-TEXT"),
            rule_row("t-000000000005", "proposed", "grading", "PROPOSED-MARKER-TEXT"),
            rule_row("t-000000000006", "dismissed", "grading", "DISMISSED-MARKER-TEXT"),
            rule_row("t-000000000007", "removed", "grading", "REMOVED-MARKER-TEXT"),
        ]})

        result = subprocess.run([sys.executable, CLI, "rules", "--vault", self.vault], env=self.env,
                                stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                                encoding="utf-8", timeout=120)

        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        text = (result.stdout or "") + "\n" + (result.stderr or "")
        for marker in ("GRADING-MARKER-TEXT", "HINTS-MARKER-TEXT", "LESSONS-MARKER-TEXT", "EXAMS-MARKER-TEXT"):
            self.assertIn(marker, text)
        for marker in ("PROPOSED-MARKER-TEXT", "DISMISSED-MARKER-TEXT", "REMOVED-MARKER-TEXT"):
            self.assertNotIn(marker, text)
        lowered = text.lower()
        for group in ("grading", "hints", "lessons", "exams"):
            self.assertIn(group, lowered)


class HintRecordTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="edu4self-overseer-hint-")
        self.addCleanup(shutil.rmtree, self.tmp, ignore_errors=True)
        self.vault = make_vault(tempfile.mkdtemp(dir=self.tmp))

    def test_a_rejected_hint_records_the_text_it_rejected(self):
        class HintFake:
            def __call__(self, prompt, schema):
                properties = (schema or {}).get("properties") or {}
                if "hint" in properties:
                    return {"hint": GIVEAWAY_HINT}
                if "gives_away" in properties:
                    return {"gives_away": True, "reason": "it names the point"}
                return {}

        live_help.hint(self.vault, TOPIC, TASK_SRC, 1, {}, complete=HintFake(), now=NOW)

        line = read_jsonl(os.path.join(self.vault, "_system", "hints.jsonl"))[-1]
        self.assertTrue(str(line.get("rejected", "")).startswith("gives away"))
        self.assertEqual(line.get("rejected_text"), GIVEAWAY_HINT)


if __name__ == "__main__":
    unittest.main()
