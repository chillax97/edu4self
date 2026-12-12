import io
import json
import os
import shutil
import subprocess
import sys
import tempfile
import time
import unittest
from datetime import datetime, timedelta, timezone
from unittest import mock

HERE = os.path.dirname(os.path.abspath(__file__))
ENGINE = os.path.dirname(HERE)
APP = os.path.join(ENGINE, "app")
CLI = os.path.join(ENGINE, "edu4self")
sys.path.insert(0, APP)

import live_help
import llm
import overseer

NOW = datetime(2026, 6, 1, 12, 0, 0, tzinfo=timezone.utc)
TOPIC = "spanish"
TASK_SRC = "sp-src"
TASK_HELD = "sp-held"
PATTERN_DISPUTE = "grading:dispute_won"
PATTERN_IDEA = "grading:right_idea_other_words"
PATTERN_HINTS = "hints:giveaway_caught"
RULE_TEXT = "When a step is written in different words but means the same thing, count the point as met."
IDEA_QUOTE = "the same idea in my own words."
GOOD_HINT = "Ask yourself what still comes back a day later, without the page."
SECOND_HINT = "Think of a moment this week when recall did more than review did."
DEFAULT_TS = "2026-06-01T09:00:00+00:00"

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


def review_line(review_id="r-abc123def456", status="done", ts=DEFAULT_TS, proposed=None,
                error=None, judged=None):
    line = {"id": review_id, "ts": ts, "status": status, "error": error, "proposed": proposed}
    if judged is not None:
        line["judged"] = judged
    return line


def hint_record(hint_id, rejected, text="A rejected hint line.", ts=DEFAULT_TS, task=TASK_SRC,
                question=1):
    return {"id": hint_id, "ts": ts, "topic": TOPIC, "task": task, "question": question,
            "key_hash": None, "text": "", "source": "static",
            "check": None, "rejected": rejected,
            "rejected_text": text if rejected else None}


def rule_row(rule_id, status, applies_to, text, pattern=PATTERN_DISPUTE):
    return {"id": rule_id, "pattern": pattern, "applies_to": applies_to, "text": text,
            "status": status, "cases": [], "replay": None,
            "proposed_at": "2026-06-01T10:00:00+00:00",
            "decided_at": "2026-06-01T11:00:00+00:00"
            if status in ("active", "dismissed", "removed") else None}


def overseer_dir(vault):
    return os.path.join(vault, "_system", "overseer")


def rules_path(vault):
    return os.path.join(overseer_dir(vault), "rules.json")


def reviews_path(vault):
    return os.path.join(overseer_dir(vault), "reviews.jsonl")


def dispute_world(sources=("a1", "a2", "a3"),
                  held=(("h1", True), ("h2", True), ("h3", False), ("h4", False)),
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


def idea_world(base=DEFAULT_TS):
    inbox = []
    grades = []
    for name in ("b1", "b2", "b3"):
        inbox.append(attempt(name, answers=("RIGHT-IDEA-" + name.upper() + " it is " + IDEA_QUOTE,), ts=base))
        grades.append(grade_line("g-" + name, name, points=({"1a": False},), ts=stamp(base, 10)))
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
    return {"1a": any(marker in prompt for marker in ("HELD-H1", "HELD-H2"))}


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


class HintFake:
    def __init__(self, hint=GOOD_HINT):
        self.hint = hint
        self.calls = []

    def __call__(self, prompt, schema):
        properties = (schema or {}).get("properties") or {}
        if "hint" in properties:
            kind = "hint"
        elif "gives_away" in properties:
            kind = "check"
        else:
            kind = "other"
        self.calls.append({"kind": kind, "prompt": prompt})
        if kind == "hint":
            return {"hint": self.hint}
        if kind == "check":
            return {"gives_away": False, "reason": ""}
        return {}


class SpecCase(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="edu4self-w16-")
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

    def seed_reviews(self, vault, lines):
        write_jsonl(reviews_path(vault), lines)

    def seed_rules(self, vault, rules):
        write_json(rules_path(vault), {"rules": rules})


class FailedReviewRetryTest(SpecCase):
    def test_one_lesson_after_a_failed_review_starts_the_next_one_from_the_last_done_window(self):
        vault = self.vault()
        self.seed_reviews(vault, [
            review_line("r-done0000000000", "done", ts="2026-06-01T08:00:00+00:00"),
            review_line("r-failed00000000", "failed", ts="2026-06-01T09:00:00+00:00", error="boom"),
        ])
        self.seed_inbox(vault, [
            attempt("a-before", answers=("ANSWER-BEFORE-FAILURE",), ts="2026-06-01T08:30:00+00:00"),
            attempt("a-after", answers=("ANSWER-AFTER-FAILURE",), ts="2026-06-01T09:30:00+00:00"),
        ])
        self.seed_grades(vault, [
            grade_line("g-before", "a-before", points=({"1a": False},), ts="2026-06-01T08:30:00+00:00"),
            grade_line("g-after", "a-after", points=({"1a": False},), ts="2026-06-01T09:30:00+00:00"),
        ])
        fake = Fake(judge=lambda prompt: [])

        self.review(vault, fake)

        reviews = self.reviews(vault)
        self.assertEqual(len(reviews), 3, reviews)
        self.assertEqual(reviews[-1].get("status"), "done")
        judge_calls = fake.judge_calls()
        self.assertTrue(judge_calls, "the review never judged the missed answers")
        prompt = judge_calls[0]["prompt"]
        self.assertIn("ANSWER-BEFORE-FAILURE", prompt)
        self.assertIn("ANSWER-AFTER-FAILURE", prompt)


class CleanReviewCountdownTest(SpecCase):
    def test_two_lessons_since_a_clean_review_count_down_to_one(self):
        vault = self.vault()
        self.seed_reviews(vault, [review_line(ts="2026-06-01T10:00:00+00:00")])
        self.seed_grades(vault, plain_lessons(2, ts="2026-06-01T11:00:00+00:00"))

        line = overseer.status_line(vault)

        self.assertEqual(line, "Tutor review found nothing to change. Next after 1 more graded lesson.")

    def test_no_lessons_since_a_clean_review_count_down_from_three(self):
        vault = self.vault()
        self.seed_reviews(vault, [review_line(ts="2026-06-01T10:00:00+00:00")])

        line = overseer.status_line(vault)

        self.assertEqual(line, "Tutor review found nothing to change. Next after 3 more graded lessons.")

    def test_the_count_never_goes_below_one(self):
        vault = self.vault()
        self.seed_reviews(vault, [review_line(ts="2026-06-01T10:00:00+00:00")])
        self.seed_grades(vault, plain_lessons(4, ts="2026-06-01T11:00:00+00:00"))

        line = overseer.status_line(vault)

        self.assertEqual(line, "Tutor review found nothing to change. Next after 1 more graded lesson.")


class SuggestedRuleWordsTest(SpecCase):
    def test_the_status_line_names_what_the_suggested_rule_changes(self):
        cases = [
            ("grading", "grading:example", "Your tutor suggests a change to how it grades. Review it"),
            ("hints", "hints:example", "Your tutor suggests a change to how it gives hints. Review it"),
            ("lessons", "lessons:example",
             "Your tutor suggests a change to how it writes lessons. Review it"),
            ("exams", "exams:example", "Your tutor suggests a change to how it writes exams. Review it"),
        ]
        for applies_to, pattern, expected in cases:
            with self.subTest(applies_to=applies_to):
                vault = self.vault()
                self.seed_rules(vault, [
                    rule_row("t-000000000001", "proposed", applies_to, "A RULE", pattern=pattern),
                ])
                self.assertEqual(overseer.status_line(vault), expected)

    def test_the_tutor_tab_uses_the_same_words(self):
        path = os.path.join(ENGINE, "web", "src", "tutor.ts")
        with open(path, encoding="utf-8") as fh:
            text = fh.read()
        for phrase in ("how it grades", "how it gives hints", "how it writes lessons",
                       "how it writes exams"):
            self.assertIn(phrase, text)


class JudgeFailureTest(SpecCase):
    def test_a_failed_judgment_call_is_a_failed_review_with_a_plain_error(self):
        vault = self.vault()
        inbox, grades = idea_world()
        self.seed_inbox(vault, inbox)
        self.seed_grades(vault, grades)

        def boom(prompt):
            raise RuntimeError("the model dropped the connection")

        fake = Fake(judge=boom)

        self.review(vault, fake)

        review = self.reviews(vault)[-1]
        self.assertEqual(review.get("status"), "failed")
        self.assertEqual(review.get("error"), "the grade check did not come back")


class JudgeWindowCapTest(SpecCase):
    def test_the_judge_sees_at_most_the_twenty_most_recent_missed_questions(self):
        vault = self.vault()
        inbox = []
        grades = []
        for index in range(25):
            ts = stamp(DEFAULT_TS, index)
            inbox.append(attempt("pa-%02d" % index, answers=("ANSWER-%02d for this one." % index,), ts=ts))
            grades.append(grade_line("pg-%02d" % index, "pa-%02d" % index,
                                     points=({"1a": False},), ts=ts))
        self.seed_inbox(vault, inbox)
        self.seed_grades(vault, grades)
        fake = Fake(judge=lambda prompt: [])

        self.review(vault, fake)

        judge_calls = fake.judge_calls()
        self.assertTrue(judge_calls)
        prompt = judge_calls[0]["prompt"]
        self.assertEqual(prompt.count("The learner's answer:"), 20)
        self.assertIn("ANSWER-24", prompt)
        self.assertNotIn("ANSWER-00", prompt)


class OneProposedRuleTest(SpecCase):
    def test_a_proposed_rule_stops_another_review_from_proposing_one(self):
        vault = self.vault()
        self.seed_rules(vault, [
            rule_row("t-111111111111", "proposed", "grading", "A PROPOSED RULE",
                     pattern=PATTERN_DISPUTE),
        ])
        self.seed_reviews(vault, [review_line(ts="2026-06-01T08:00:00+00:00")])
        self.seed_grades(vault, plain_lessons(3, ts="2026-06-01T09:00:00+00:00"))
        self.seed_hints(vault, [
            hint_record("h-1", "gives away: one", text="HINT-TEXT-ONE",
                        ts="2026-06-01T09:00:00+00:00"),
            hint_record("h-2", "gives away: two", text="HINT-TEXT-TWO",
                        ts="2026-06-01T09:01:00+00:00"),
            hint_record("h-3", "gives away: three", text="HINT-TEXT-THREE",
                        ts="2026-06-01T09:02:00+00:00"),
        ])
        fake = Fake(judge=lambda prompt: [])

        self.review(vault, fake)

        reviews = self.reviews(vault)
        self.assertEqual(len(reviews), 2, reviews)
        self.assertEqual(reviews[-1].get("status"), "done")
        self.assertIsNone(reviews[-1].get("proposed"))
        rules = self.rules(vault)
        self.assertEqual(len(rules), 1, rules)
        hint_keys = {"%s|h-%d|%s#1" % (PATTERN_HINTS, index, TASK_SRC) for index in (1, 2, 3)}
        stored = {case.get("key") for rule in rules for case in rule.get("cases") or []}
        self.assertFalse(hint_keys & stored)


class DisputeWriterContextTest(SpecCase):
    def test_the_writer_sees_the_disputed_points_and_the_regrade_points(self):
        vault = self.vault()
        inbox = []
        grades = []
        for name in ("a1", "a2", "a3"):
            inbox.append(attempt(name, answers=("SOURCE-" + name.upper() + " the idea is the same.",),
                                 ts=DEFAULT_TS))
            inbox.append(dispute("d-" + name, "g-" + name, "DISPUTE-NOTE-" + name.upper(),
                                 ts=stamp(DEFAULT_TS, 5)))
            grades.append(grade_line("g-" + name, name, points=({"1a": False, "was_false": False},),
                                     ts=stamp(DEFAULT_TS, 10)))
            grades.append(grade_line("r-" + name, name, points=({"1a": True},),
                                     ts=stamp(DEFAULT_TS, 20), regrade_of="g-" + name))
        for name, met in (("h1", True), ("h2", True), ("h3", False), ("h4", False)):
            inbox.append(attempt(name, task=TASK_HELD, answers=("HELD-" + name.upper() + " done.",),
                                 ts=stamp(DEFAULT_TS, 25)))
            grades.append(grade_line("g-" + name, name, task=TASK_HELD, points=({"1a": met},),
                                     ts=stamp(DEFAULT_TS, 30)))
        self.seed_inbox(vault, inbox)
        self.seed_grades(vault, grades)
        fake = Fake(judge=lambda prompt: [], grade=fix_sources_keep_held)

        self.review(vault, fake)

        writer_calls = fake.writer_calls()
        self.assertTrue(writer_calls)
        prompt = writer_calls[0]["prompt"]
        self.assertIn("was_false", prompt)
        self.assertIn('"1a": true', prompt)


class UnreadableRulesTest(SpecCase):
    def test_an_unreadable_rules_file_stops_every_review_and_names_the_file(self):
        vault = self.vault()
        write_text(rules_path(vault), "{ this is not json")
        with open(rules_path(vault), "rb") as fh:
            before = fh.read()
        self.seed_grades(vault, plain_lessons(3))
        self.seed_hints(vault, [
            hint_record("h-1", "gives away: one", text="HINT-TEXT-ONE"),
            hint_record("h-2", "gives away: two", text="HINT-TEXT-TWO"),
            hint_record("h-3", "gives away: three", text="HINT-TEXT-THREE"),
        ])
        fake = Fake(judge=lambda prompt: [])

        self.review(vault, fake)

        self.assertEqual(
            overseer.status_line(vault),
            "Your tutor rules can't be read, so none are in use. "
            "Remove _system/overseer/rules.json to start over.")
        self.assertEqual(read_jsonl(reviews_path(vault)), [])
        with open(rules_path(vault), "rb") as fh:
            self.assertEqual(fh.read(), before)


class JudgedOnlyNewTest(SpecCase):
    def test_a_review_records_only_the_cases_it_judged_itself(self):
        vault = self.vault()
        carried_key = "%s|g-b1|%s#1" % (PATTERN_IDEA, TASK_SRC)
        carried = {"key": carried_key, "grade": "g-b1", "hint": None,
                   "q": "%s#1" % TASK_SRC, "quote": IDEA_QUOTE, "point": "1a"}
        self.seed_reviews(vault, [
            review_line(ts="2026-06-01T08:00:00+00:00", judged=[carried, dict(carried)]),
        ])
        inbox = []
        grades = []
        for name in ("b4", "b5", "b6"):
            inbox.append(attempt(name, answers=("RIGHT-IDEA-" + name.upper() + " it is " + IDEA_QUOTE,),
                                 ts="2026-06-01T09:00:00+00:00"))
            grades.append(grade_line("g-" + name, name, points=({"1a": False},),
                                     ts="2026-06-01T09:00:00+00:00"))
        self.seed_inbox(vault, inbox)
        self.seed_grades(vault, grades)

        def judge(prompt):
            if "RIGHT-IDEA-B4" in prompt:
                return [{"grade": "g-b4", "q": "%s#1" % TASK_SRC, "point": "1a", "quote": IDEA_QUOTE}]
            return []

        fake = Fake(judge=judge)

        self.review(vault, fake)

        reviews = self.reviews(vault)
        self.assertEqual(len(reviews), 2, reviews)
        judged = reviews[-1].get("judged") or []
        keys = [item.get("key") for item in judged]
        self.assertEqual(keys, ["%s|g-b4|%s#1" % (PATTERN_IDEA, TASK_SRC)])


class SeenSinceTest(SpecCase):
    def test_a_grading_rule_counts_the_grades_newer_than_its_decision(self):
        vault = self.vault()
        rule = rule_row("t-aaaaaaaaaaaa", "active", "grading", "GRADING RULE", pattern=PATTERN_DISPUTE)
        rule["decided_at"] = "2026-06-01T12:00:00+00:00"
        self.seed_rules(vault, [rule])
        self.seed_grades(vault, [
            grade_line("g-before", "a-before", points=({"1a": False},), ts="2026-06-01T10:00:00+00:00"),
            grade_line("r-before", "a-before", points=({"1a": True},), ts="2026-06-01T11:00:00+00:00",
                       regrade_of="g-before"),
            grade_line("g-after", "a-after", points=({"1a": False},), ts="2026-06-01T10:30:00+00:00"),
            grade_line("r-after", "a-after", points=({"1a": True},), ts="2026-06-01T13:00:00+00:00",
                       regrade_of="g-after"),
            grade_line("r-after", "a-after", points=({"1a": True},), ts="2026-06-01T13:00:00+00:00",
                       regrade_of="g-after"),
        ])

        payload = overseer.tutor_payload(vault)

        active = [item for item in payload.get("active") or []
                  if item.get("pattern") == PATTERN_DISPUTE]
        self.assertEqual(len(active), 1, payload)
        self.assertEqual(active[0].get("seen_since"), 1)
        self.assertEqual(self.rules(vault)[0].get("status"), "active")

    def test_a_hints_rule_counts_the_hints_newer_than_its_decision(self):
        vault = self.vault()
        rule = rule_row("t-bbbbbbbbbbbb", "active", "hints", "HINTS RULE", pattern=PATTERN_HINTS)
        rule["decided_at"] = "2026-06-01T12:00:00+00:00"
        self.seed_rules(vault, [rule])
        self.seed_hints(vault, [
            hint_record("h-before", "gives away: before", text="HINT-TEXT-BEFORE",
                        ts="2026-06-01T11:00:00+00:00"),
            hint_record("h-after", "gives away: after", text="HINT-TEXT-AFTER",
                        ts="2026-06-01T13:00:00+00:00"),
            hint_record("h-after", "gives away: after", text="HINT-TEXT-AFTER",
                        ts="2026-06-01T13:00:00+00:00"),
        ])

        payload = overseer.tutor_payload(vault)

        active = [item for item in payload.get("active") or []
                  if item.get("pattern") == PATTERN_HINTS]
        self.assertEqual(len(active), 1, payload)
        self.assertEqual(active[0].get("seen_since"), 1)


class HintCacheRulesTest(SpecCase):
    def make_rule(self, rule_id, text):
        rule = rule_row(rule_id, "active", "hints", text, pattern=PATTERN_HINTS)
        rule["decided_at"] = "2026-06-01T11:00:00+00:00"
        return rule

    def test_a_cached_hint_is_reused_only_when_the_active_hint_rule_ids_match(self):
        vault = self.vault()
        self.seed_rules(vault, [self.make_rule("t-bbbbbbbbbbbb", "RULE B"),
                                self.make_rule("t-aaaaaaaaaaaa", "RULE A")])
        first = HintFake()
        start = live_help.hint(vault, TOPIC, TASK_SRC, 1, {}, complete=first, now=NOW)

        self.assertEqual(start["text"], GOOD_HINT)
        self.assertEqual(len(first.calls), 2)
        record = read_jsonl(os.path.join(vault, "_system", "hints.jsonl"))[-1]
        self.assertEqual(record.get("rule_ids"), ["t-aaaaaaaaaaaa", "t-bbbbbbbbbbbb"])

        second = HintFake(hint=SECOND_HINT)
        again = live_help.hint(vault, TOPIC, TASK_SRC, 1, {}, complete=second, now=NOW)
        self.assertEqual(second.calls, [])
        self.assertEqual(again["text"], GOOD_HINT)

        self.seed_rules(vault, [self.make_rule("t-aaaaaaaaaaaa", "RULE A"),
                                self.make_rule("t-cccccccccccc", "RULE C")])
        third = HintFake(hint=SECOND_HINT)
        changed = live_help.hint(vault, TOPIC, TASK_SRC, 1, {}, complete=third, now=NOW)

        self.assertEqual(len(third.calls), 2)
        self.assertEqual(changed["text"], SECOND_HINT)
        record = read_jsonl(os.path.join(vault, "_system", "hints.jsonl"))[-1]
        self.assertEqual(record.get("rule_ids"), ["t-aaaaaaaaaaaa", "t-cccccccccccc"])


class HintProfileTest(SpecCase):
    def test_the_hint_writer_gets_said_and_habits_lines_too(self):
        vault = self.vault()
        write_json(os.path.join(vault, "_system", "profile.json"), {
            "updated": None,
            "knows": [{"id": "p-000000000001", "skill_id": None, "text": "KNOWS-MARKER: can read signs.",
                       "evidence_ids": []}],
            "misconceptions": [{"id": "p-000000000002", "skill_id": None,
                                "text": "MISCONCEPTION-MARKER: accents are optional.",
                                "evidence_ids": []}],
            "habits": [{"id": "p-000000000003", "skill_id": None,
                        "text": "HABITS-MARKER: works in short bursts.", "evidence_ids": []}],
            "said": [{"id": "p-000000000004", "skill_id": None,
                      "text": "SAID-MARKER: wants to talk with family.", "evidence_ids": []}],
            "resolved": [],
        })
        fake = HintFake()

        live_help.hint(vault, TOPIC, TASK_SRC, 1, {}, complete=fake, now=NOW)

        prompts = [call["prompt"] for call in fake.calls if call["kind"] == "hint"]
        self.assertTrue(prompts)
        self.assertIn("SAID-MARKER", prompts[0])
        self.assertIn("HABITS-MARKER", prompts[0])


def clean_env(tmp):
    env = dict(os.environ)
    env["EDU4SELF_CONFIG_HOME"] = os.path.join(tmp, "cfg")
    env["HOME"] = tmp
    env["CLAUDE_CONFIG_DIR"] = os.path.join(tmp, "claude")
    env["EDU4SELF_NO_UPDATE_CHECK"] = "1"
    env.pop("EDU4SELF_VAULT", None)
    env.pop("EDU4SELF_PORT", None)
    for key, name in (("EDU4SELF_CLAUDE", "no-claude"), ("EDU4SELF_CODEX", "no-codex"),
                      ("EDU4SELF_GEMINI", "no-gemini"), ("EDU4SELF_LLM_CONFIG", "no-llm.json")):
        env[key] = os.path.join(tmp, name)
    return env


def run_cli(args, env, timeout=120):
    return subprocess.run([sys.executable, CLI] + list(args), env=env, stdin=subprocess.DEVNULL,
                          stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, timeout=timeout)


def init_vault(tmp, env):
    vault = os.path.join(tmp, "vault")
    result = run_cli(["init", vault, "--name", "Dev", "--port", "4800"], env)
    if result.returncode != 0:
        raise RuntimeError("init failed: " + result.stdout + result.stderr)
    return vault


def init_topic(vault):
    state = read_json(os.path.join(vault, "_system", "state.json"))
    topic = state["topics"][0]
    return state, topic, topic.get("path") or topic["id"]


def add_unit(vault, topic_id, topic_path, task_id, prompts):
    rel = "%s/units/%s.json" % (topic_path, task_id)
    unit = {
        "schema": 1,
        "id": task_id,
        "topic": topic_id,
        "title": "Gate test unit",
        "skills": [],
        "minutes": 10,
        "steps": [{
            "kind": "produce",
            "closed_book": True,
            "questions": [{"n": index, "prompt": text}
                          for index, text in enumerate(prompts, 1)],
        }],
    }
    write_json(os.path.join(vault, *rel.split("/")), unit)
    return rel


def add_key(vault, topic_path, task_id, points=("1a",)):
    lines = ["# Answer key: %s" % task_id, ""]
    for n, _point in enumerate(points, 1):
        lines += ["## %d. Question %d" % (n, n), "", "Required:"]
        for point_id in points:
            lines.append("- %s. A claim you can check in an answer." % point_id)
        lines.append("")
    write_text(os.path.join(vault, "_system", "keys", *topic_path.split("/"), task_id + ".md"),
               "\n".join(lines))


def add_task(state, task_id, unit=None):
    task = {"id": task_id, "kind": "lesson", "status": "todo", "label": task_id, "title": task_id}
    if unit:
        task["unit"] = unit
    state["topics"][0]["queue"].append(task)
    return task


class GateErrorExitTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="edu4self-w16-gate-")
        self.addCleanup(shutil.rmtree, self.tmp, ignore_errors=True)
        self.env = clean_env(self.tmp)
        self.vault = init_vault(self.tmp, self.env)
        state, topic, topic_path = init_topic(self.vault)
        rel = add_unit(self.vault, topic["id"], topic_path, "gate-audit-1", ["What is the total?"])
        add_task(state, "gate-audit-1", unit=rel)
        write_json(os.path.join(self.vault, "_system", "state.json"), state)
        add_key(self.vault, topic_path, "gate-audit-1")

    def test_gate_exits_non_zero_when_an_audit_could_not_run(self):
        result = run_cli(["gate", "--vault", self.vault, "--task", "gate-audit-1"], self.env)

        self.assertNotEqual(result.returncode, 0, result.stdout + result.stderr)
        text = ((result.stdout or "") + "\n" + (result.stderr or "")).lower()
        self.assertIn("gate-audit-1", text)
        self.assertTrue(any(phrase in text for phrase in (
            "could not run", "couldn't run", "did not run", "didn't run",
            "cannot run", "can't run")), text)


class FakeProc:
    def __init__(self):
        line = json.dumps({"type": "result", "subtype": "success", "is_error": False,
                           "result": "done", "total_cost_usd": 0.0, "session_id": "fake-session"})
        self.stdout = [line + "\n"]
        self.stderr = io.StringIO("")

    def wait(self):
        return 0


class GradeRunGateTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="edu4self-w16-panel-")
        self.addCleanup(shutil.rmtree, self.tmp, ignore_errors=True)
        self.env = clean_env(self.tmp)
        patch = mock.patch.dict(os.environ, self.env, clear=False)
        patch.start()
        self.addCleanup(patch.stop)
        self.vault = init_vault(self.tmp, self.env)
        self.old_root = llm.ROOT
        old_run = dict(llm.RUN)
        self.old_run = old_run
        llm.configure(self.vault, lambda: NOW.isoformat(), lambda: [])
        with llm.RUN_LOCK:
            llm.RUN.update(proc=None, busy=False, kind=None, session=None, events=[], started=None)
        self.addCleanup(self.restore_llm)

    def restore_llm(self):
        llm.ROOT = self.old_root
        with llm.RUN_LOCK:
            llm.RUN.update(self.old_run)

    def events(self):
        with llm.RUN_LOCK:
            return list(llm.RUN["events"])

    def test_author_watch_runs_the_gate_after_a_grade_run_for_changed_units(self):
        state, topic, topic_path = init_topic(self.vault)
        changed = "grade-unit-changed"
        untouched = "grade-unit-old"
        changed_rel = add_unit(self.vault, topic["id"], topic_path, changed, ["What is the total?"])
        old_rel = add_unit(self.vault, topic["id"], topic_path, untouched, ["What is the total?"])
        add_task(state, changed, unit=changed_rel)
        add_task(state, untouched, unit=old_rel)
        write_json(os.path.join(self.vault, "_system", "state.json"), state)
        since = time.time() - 5
        old_path = os.path.join(self.vault, *old_rel.split("/"))
        os.utime(old_path, (since - 60, since - 60))

        llm.author_watch(FakeProc(), "grade", allow_repair=False, since=since,
                         before_ids={changed, untouched})

        gates = [event for event in self.events() if event.get("kind") == "gate"]
        self.assertTrue(gates, self.events())
        self.assertTrue(any(changed in event.get("text", "") for event in gates), gates)
        self.assertFalse(any(untouched in event.get("text", "") for event in gates), gates)


if __name__ == "__main__":
    unittest.main()
