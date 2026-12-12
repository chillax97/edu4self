import http.client
import json
import os
import re
import shutil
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
sys.path.insert(0, APP)

import grader
import live_help
import overseer
import server

NOW = datetime(2026, 6, 1, 12, 0, 0, tzinfo=timezone.utc)
FIELDS = ["1. First question", "2. Second question"]

KEY_TEXT = """# Answer key: sp-01

## 1. First question

Skill: none

Required:
- 1a. Lower air pressure lowers the boiling point of water.
- 1b. Water turns to vapor when the pressure falls far enough.

## 2. Second question

Skill: none

Required:
- 2a. A cold window cools the air next to it.
"""

ANSWERS = {
    "a1": ("It makes sense because reading again feels easy to me.", "Source extra one."),
    "a2": ("Another source answer here.", "Source extra two."),
    "a3": ("A third source answer here.", "Source extra three."),
    "a4": ("Plain held answer one.", "Held met one."),
    "a5": ("Plain held answer two.", "Held met two."),
    "a6": ("Plain held answer three.", "Held missed one."),
    "a7": ("Plain held answer four.", "Held missed two."),
}

HELD = {"Held met one.": {"2a": True}, "Held met two.": {"2a": True},
        "Held missed one.": {"2a": False}, "Held missed two.": {"2a": False}}

GOOD_TEXT = "When a step is written in different words but means the same thing, count the point as met."
HINT_TEXT = "When a hint states an answer, point to the question instead."
BAD_TEXT = "Remember the answer is lower air pressure lowers the boiling point of water."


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


def entry(entry_id):
    return {"id": entry_id, "ts": stamp(0), "topic": "spanish", "task": "sp-01",
            "kind": "answers", "fields": dict(zip(FIELDS, ANSWERS[entry_id]))}


def lesson(gid, attempt, ts, q="sp-01#1", points=None, errors=None, outcome=None, **extra):
    points = {"1a": False, "1b": True} if points is None else points
    errors = errors or []
    if outcome is None:
        outcome = "met" if all(points.values()) and not errors else "missed"
    record = {"type": "grade", "id": gid, "ts": ts, "attempt": attempt, "topic": "spanish",
              "task": "sp-01", "kind": "answers", "title": "Checked", "detail": "Fine.",
              "questions": [{"q": q, "points": points, "errors": errors, "outcome": outcome}]}
    record.update(extra)
    return record


def hint(entry_id, rejected, text, n=1, task="sp-01", rejected_text=None):
    return {"id": entry_id, "ts": stamp(0), "topic": "spanish", "task": task, "question": n,
            "key_hash": "x", "text": "", "source": "none", "check": None, "rejected": rejected,
            "rejected_text": rejected_text}


def make_vault(root):
    vault = os.path.join(root, "vault")
    state = {"schema": 2, "topics": [{
        "id": "spanish", "title": "Spanish", "path": "spanish",
        "queue": [{"id": "sp-01", "kind": "lesson", "status": "todo", "label": "sp-01",
                   "title": "Title sp-01",
                   "submit": {"type": "answers", "intro": "From memory.", "fields": list(FIELDS)}}],
    }]}
    write_json(os.path.join(vault, "_system", "state.json"), state)
    write_json(os.path.join(vault, "spanish", "graph.json"),
               {"schema": 1, "topic": "spanish", "version": 1,
                "regions": [{"code": "A", "name": "Core"}], "skills": []})
    write_text(os.path.join(vault, "_system", "keys", "spanish", "sp-01.md"), KEY_TEXT)
    write_jsonl(os.path.join(vault, "_system", "inbox.jsonl"), [entry(name) for name in ANSWERS])
    return vault


def write_rules(vault, rules):
    write_json(os.path.join(vault, "_system", "overseer", "rules.json"), {"rules": rules})


def payload(n, points, errors=None):
    return {"title": "Checked", "detail": "Fine.", "teach": None,
            "questions": [{"n": n, "points": points, "errors": errors or [], "unsure": False}],
            "follow_up": None}


class Fake:
    def __init__(self, right_idea=None, texts=None, grade=None):
        self.right_idea = list(right_idea) if right_idea else [[]]
        self.texts = list(texts) if texts is not None else []
        self.grade = grade
        self.prompts = []
        self.right_idea_calls = 0
        self.rule_calls = 0

    def __call__(self, prompt, schema):
        self.prompts.append(prompt)
        props = set(schema.get("properties") or {})
        if props == {"text"}:
            self.rule_calls += 1
            if not self.texts:
                raise AssertionError("unexpected rule call")
            value = self.texts.pop(0)
            if isinstance(value, BaseException):
                raise value
            return {"text": value}
        if "items" in props:
            items = self.right_idea[self.right_idea_calls] \
                if self.right_idea_calls < len(self.right_idea) else []
            self.right_idea_calls += 1
            return {"items": items}
        if "questions" in props:
            if self.grade is None:
                raise AssertionError("unexpected grade call")
            return self.grade(prompt)
        raise AssertionError("unexpected schema: %r" % (schema,))


def replay_grade(plain_source, ruled_source, held=None):
    held = held or {}

    def call(prompt):
        match = re.search(r"in this order: (\d+)", prompt)
        if match is None:
            raise AssertionError("not a one-question prompt")
        n = int(match.group(1))
        ruled = grader.RULES_LINE in prompt
        if n == 1:
            return payload(1, ruled_source if ruled else plain_source)
        for answer, points in HELD.items():
            if answer in prompt:
                if ruled and answer in held:
                    return payload(n, held[answer])
                return payload(n, points)
        raise AssertionError("unknown held-out answer")
    return call


def review(vault, fake, when=NOW):
    return overseer.review_if_due(vault, {}, complete=fake, now=when)


def dispute_grades(held_ids=("a4", "a5", "a6", "a7")):
    grades = [
        lesson("g1", "a1", stamp(0)),
        lesson("g2", "a1", stamp(1), points={"1a": True, "1b": True}, regrade_of="g1"),
        lesson("g3", "a2", stamp(2)),
        lesson("g4", "a2", stamp(3), points={"1a": True, "1b": True}, regrade_of="g3"),
        lesson("g5", "a3", stamp(4)),
        lesson("g6", "a3", stamp(5), points={"1a": True, "1b": True}, regrade_of="g5"),
    ]
    for name, minute in zip(("h1", "h2", "h3", "h4"), range(6, 10)):
        attempt = "a%d" % (4 + int(name[1:]) - 1)
        if attempt in held_ids:
            points = HELD[ANSWERS[attempt][1]]
            grades.append(lesson(name, attempt, stamp(minute), q="sp-01#2", points=points))
    return grades


class CaseTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="edu4self-overseer-")
        self.addCleanup(shutil.rmtree, self.tmp, ignore_errors=True)
        self.vault = make_vault(tempfile.mkdtemp(dir=self.tmp))

    def test_dispute_won_is_found(self):
        grades = dispute_grades()
        cases = overseer._dispute_cases(grades)
        keys = {case["key"] for case in cases}
        self.assertIn("grading:dispute_won|g2|sp-01#1", keys)
        self.assertEqual(len(cases), 3)
        self.assertEqual(cases[0]["grade"], "g2")
        self.assertIsNone(cases[0]["hint"])
        self.assertIsNone(cases[0]["quote"])

    def test_dispute_without_change_is_not_a_case(self):
        grades = [lesson("g1", "a1", stamp(0)),
                  lesson("g2", "a1", stamp(1), points={"1a": True, "1b": False},
                         regrade_of="g1", outcome="missed")]
        self.assertEqual(overseer._dispute_cases(grades), [])

    def test_right_idea_needs_an_exact_quote(self):
        text = ANSWERS["a1"][0]
        grade = lesson("g1", "a1", stamp(0))
        bad = [{"grade": "g1", "q": "sp-01#1", "point": "1a", "quote": "not in the answer"}]
        self.assertEqual(overseer._right_idea_cases(self.vault, [grade], [entry("a1")], Fake([bad])), [])
        good = [{"grade": "g1", "q": "sp-01#1", "point": "1a", "quote": text}]
        cases = overseer._right_idea_cases(self.vault, [grade], [entry("a1")], Fake([good]))
        self.assertEqual(len(cases), 1)
        self.assertEqual(cases[0]["key"], "grading:right_idea_other_words|g1|sp-01#1")
        self.assertEqual(cases[0]["_point"], "1a")
        self.assertEqual(cases[0]["quote"], text)

    def test_right_idea_ignores_a_point_the_grade_met(self):
        good = [{"grade": "g1", "q": "sp-01#1", "point": "1b", "quote": ANSWERS["a1"][0]}]
        grade = lesson("g1", "a1", stamp(0))
        self.assertEqual(overseer._right_idea_cases(self.vault, [grade], [entry("a1")], Fake([good])), [])

    def test_hint_giveaway_is_found(self):
        cases = overseer._hint_cases([hint("h1", "gives away: it names the answer", "x", rejected_text="the answer")])
        self.assertEqual(len(cases), 1)
        self.assertEqual(cases[0]["key"], "hints:giveaway_caught|h1|sp-01#1")
        self.assertEqual(cases[0]["quote"], "the answer")

    def test_hint_copied_key_is_found_and_other_rejections_are_not(self):
        found = overseer._hint_cases([hint("h1", "copies the key", "x")])
        self.assertEqual(len(found), 1)
        self.assertEqual(overseer._hint_cases([hint("h1", "too long", "x")]), [])
        self.assertEqual(overseer._hint_cases([hint("h1", "error: the check failed", "x")]), [])


class TriggerTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="edu4self-overseer-")
        self.addCleanup(shutil.rmtree, self.tmp, ignore_errors=True)
        self.vault = make_vault(tempfile.mkdtemp(dir=self.tmp))

    def grades(self, items):
        write_jsonl(os.path.join(self.vault, "_system", "grades.jsonl"), items)

    def test_two_graded_lessons_do_not_start_a_review(self):
        self.grades([lesson("g1", "a1", stamp(0)), lesson("g2", "a2", stamp(1))])
        self.assertIsNone(review(self.vault, Fake()))
        self.assertEqual(overseer.read_reviews(self.vault), [])

    def test_three_graded_lessons_start_one_review(self):
        self.grades([lesson("g1", "a1", stamp(0)), lesson("g2", "a2", stamp(1)),
                     lesson("g3", "a3", stamp(2))])
        review(self.vault, Fake())
        reviews = overseer.read_reviews(self.vault)
        self.assertEqual(len(reviews), 1)
        self.assertEqual(reviews[0]["status"], "done")
        self.assertIsNone(reviews[0]["proposed"])
        self.assertTrue(str(reviews[0]["id"]).startswith("r-"))

    def test_a_reused_question_does_not_count_as_a_graded_lesson(self):
        full = lesson("g1", "a1", stamp(0))
        full["reused_questions"] = {"sp-01#1": "g0"}
        self.grades([full, lesson("g2", "a2", stamp(1)), lesson("g3", "a3", stamp(2))])
        self.assertIsNone(review(self.vault, Fake()))
        self.assertEqual(overseer.read_reviews(self.vault), [])

    def test_a_regrade_does_not_count_as_a_graded_lesson(self):
        self.grades([lesson("g1", "a1", stamp(0)),
                     lesson("g2", "a2", stamp(1)),
                     lesson("g3", "a3", stamp(2), points={"1a": True, "1b": True}, regrade_of="g1")])
        self.assertIsNone(review(self.vault, Fake()))

    def test_three_more_lessons_after_a_review_start_the_next(self):
        base = [lesson("g1", "a1", stamp(0)), lesson("g2", "a2", stamp(1)),
                lesson("g3", "a3", stamp(2))]
        self.grades(base)
        review(self.vault, Fake())
        later = NOW + timedelta(hours=1)
        self.grades(base + [lesson("g4", "a4", stamp(190)), lesson("g5", "a5", stamp(191))])
        self.assertIsNone(review(self.vault, Fake(), when=later))
        self.assertEqual(len(overseer.read_reviews(self.vault)), 1)
        self.grades(base + [lesson("g4", "a4", stamp(190)), lesson("g5", "a5", stamp(191)),
                            lesson("g6", "a6", stamp(192))])
        review(self.vault, Fake(), when=later)
        self.assertEqual(len(overseer.read_reviews(self.vault)), 2)

    def test_status_line_before_any_review(self):
        self.assertEqual(overseer.status_line(self.vault), "Tutor review after 3 more graded lessons.")
        self.grades([lesson("g1", "a1", stamp(0))])
        self.assertEqual(overseer.status_line(self.vault), "Tutor review after 2 more graded lessons.")
        self.grades([lesson("g1", "a1", stamp(0)), lesson("g2", "a2", stamp(1))])
        self.assertEqual(overseer.status_line(self.vault), "Tutor review after 1 more graded lesson.")

    def test_status_line_after_a_review_that_found_nothing(self):
        self.grades([lesson("g1", "a1", stamp(0)), lesson("g2", "a2", stamp(1)),
                     lesson("g3", "a3", stamp(2))])
        review(self.vault, Fake())
        self.assertEqual(overseer.status_line(self.vault),
                         "Tutor review found nothing to change. Next after 3 more graded lessons.")

    def test_status_line_after_a_failed_review(self):
        write_jsonl(os.path.join(self.vault, "_system", "overseer", "reviews.jsonl"), [
            {"id": "r-aaaaaaaaaaaa", "ts": stamp(2), "status": "failed", "error": "boom",
             "proposed": None}])
        self.assertEqual(overseer.status_line(self.vault),
                         "The last tutor review didn't finish. It will try again after the next graded lesson.")

    def test_status_line_for_a_suggested_rule(self):
        write_rules(self.vault, [{"id": "t-aaaaaaaaaaaa", "pattern": "grading:dispute_won",
                                  "applies_to": "grading", "text": "A rule.", "status": "proposed",
                                  "cases": [], "replay": None, "proposed_at": None, "decided_at": None}])
        self.assertEqual(overseer.status_line(self.vault),
                         "Your tutor suggests a change to how it grades. Review it")


class LifecycleTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="edu4self-overseer-")
        self.addCleanup(shutil.rmtree, self.tmp, ignore_errors=True)
        self.vault = make_vault(tempfile.mkdtemp(dir=self.tmp))
        write_jsonl(os.path.join(self.vault, "_system", "grades.jsonl"), [
            lesson("g1", "a1", stamp(0)), lesson("g2", "a2", stamp(1)),
            lesson("g3", "a3", stamp(2))])
        write_jsonl(os.path.join(self.vault, "_system", "hints.jsonl"), [
            hint("h1", "gives away: it names the answer", "x", rejected_text="the answer is the boiling point"),
            hint("h2", "gives away: it names the answer", "x", rejected_text="the vapor pressure falls"),
            hint("h3", "copies the key", "x", rejected_text="lower air pressure lowers the boiling point")])

    def test_two_unhandled_cases_propose_nothing(self):
        write_jsonl(os.path.join(self.vault, "_system", "hints.jsonl"),
                    [hint("h1", "gives away: x", "x", rejected_text="one text"),
                     hint("h2", "copies the key", "x", rejected_text="two text")])
        review(self.vault, Fake(texts=[HINT_TEXT]))
        self.assertEqual(overseer.read_rules(self.vault), [])
        self.assertEqual(overseer.read_reviews(self.vault)[0]["status"], "done")

    def test_handled_cases_propose_nothing(self):
        write_rules(self.vault, [{"id": "t-aaaaaaaaaaaa", "pattern": "hints:giveaway_caught",
                                  "applies_to": "hints", "text": "Old rule.", "status": "dismissed",
                                  "cases": [{"key": "hints:giveaway_caught|h1|sp-01#1"},
                                            {"key": "hints:giveaway_caught|h2|sp-01#1"},
                                            {"key": "hints:giveaway_caught|h3|sp-01#1"}],
                                  "replay": None, "proposed_at": stamp(0), "decided_at": stamp(0)}])
        fake = Fake()
        review(self.vault, fake)
        self.assertEqual(fake.rule_calls, 0)
        self.assertEqual(len(overseer.read_rules(self.vault)), 1)

    def test_the_rule_writer_gets_one_retry(self):
        fake = Fake(texts=[BAD_TEXT, HINT_TEXT])
        review(self.vault, fake)
        self.assertEqual(fake.rule_calls, 2)
        rules = overseer.read_rules(self.vault)
        self.assertEqual(len(rules), 1)
        self.assertEqual(rules[0]["status"], "proposed")
        self.assertEqual(rules[0]["text"], HINT_TEXT)
        self.assertEqual(rules[0]["applies_to"], "hints")
        self.assertIsNone(rules[0]["replay"])
        self.assertIn("rejected", fake.prompts[1])
        reviews = overseer.read_reviews(self.vault)
        self.assertEqual(reviews[0]["proposed"], rules[0]["id"])

    def test_a_second_writer_failure_fails_the_review(self):
        fake = Fake(texts=[BAD_TEXT, BAD_TEXT])
        review(self.vault, fake)
        self.assertEqual(overseer.read_rules(self.vault), [])
        reviews = overseer.read_reviews(self.vault)
        self.assertEqual(reviews[0]["status"], "failed")
        self.assertTrue(reviews[0]["error"])

    def test_a_hint_rule_enters_the_hint_prompt(self):
        write_rules(self.vault, [{"id": "t-bbbbbbbbbbbb", "pattern": "hints:giveaway_caught",
                                  "applies_to": "hints", "text": "Never name the answer.",
                                  "status": "active", "cases": [], "replay": None,
                                  "proposed_at": None, "decided_at": None},
                                 {"id": "t-cccccccccccc", "pattern": "grading:dispute_won",
                                  "applies_to": "grading", "text": "Count meaning over wording.",
                                  "status": "active", "cases": [], "replay": None,
                                  "proposed_at": None, "decided_at": None}])
        prompts = []

        def complete(prompt, schema):
            prompts.append(prompt)
            if set(schema["properties"]) == {"hint"}:
                return {"hint": "Ask yourself what still comes back a day later."}
            return {"gives_away": False, "reason": ""}

        live_help.hint(self.vault, "spanish", "sp-01", 1, {}, complete=complete)
        self.assertIn(grader.RULES_LINE, prompts[0])
        self.assertIn("Never name the answer.", prompts[0])
        self.assertNotIn("Count meaning over wording.", prompts[0])

    def test_a_rejected_hint_records_its_text(self):
        def complete(prompt, schema):
            if set(schema["properties"]) == {"hint"}:
                return {"hint": "Lower air pressure lowers the boiling point of water."}
            return {"gives_away": False, "reason": ""}

        live_help.hint(self.vault, "spanish", "sp-01", 1, {}, complete=complete)
        records = grader._read_jsonl(os.path.join(self.vault, "_system", "hints.jsonl"))
        self.assertEqual(records[-1]["rejected"], "copies the key")
        self.assertEqual(records[-1]["rejected_text"],
                         "Lower air pressure lowers the boiling point of water.")


class ReplayTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="edu4self-overseer-")
        self.addCleanup(shutil.rmtree, self.tmp, ignore_errors=True)
        self.vault = make_vault(tempfile.mkdtemp(dir=self.tmp))

    def grades(self, items):
        write_jsonl(os.path.join(self.vault, "_system", "grades.jsonl"), items)

    def test_a_rule_that_fixes_every_source_is_proposed(self):
        self.grades(dispute_grades())
        fake = Fake(texts=[GOOD_TEXT], grade=replay_grade({"1a": False, "1b": True},
                                                          {"1a": True, "1b": True}))
        review(self.vault, fake)
        rules = overseer.read_rules(self.vault)
        self.assertEqual(len(rules), 1)
        self.assertEqual(rules[0]["status"], "proposed")
        self.assertEqual(rules[0]["pattern"], "grading:dispute_won")
        self.assertEqual(rules[0]["applies_to"], "grading")
        self.assertEqual(rules[0]["replay"], {"fixed": 3, "of": 3, "held_kept": 4, "held": 4, "runs": 3})
        self.assertEqual(len(rules[0]["cases"]), 3)
        self.assertEqual(overseer.read_reviews(self.vault)[0]["proposed"], rules[0]["id"])

    def test_a_redundant_rule_is_dismissed(self):
        self.grades(dispute_grades())
        fake = Fake(texts=[GOOD_TEXT], grade=replay_grade({"1a": True, "1b": True},
                                                          {"1a": True, "1b": True}))
        review(self.vault, fake)
        rules = overseer.read_rules(self.vault)
        self.assertEqual(len(rules), 1)
        self.assertEqual(rules[0]["status"], "dismissed")
        self.assertEqual(rules[0]["decided_at"], NOW.isoformat(timespec="seconds"))
        self.assertEqual(rules[0]["replay"], {"fixed": 0, "of": 3, "held_kept": 4, "held": 4, "runs": 3})
        self.assertIsNone(overseer.read_reviews(self.vault)[0]["proposed"])

    def test_a_held_out_question_that_changes_dismisses_the_rule(self):
        self.grades(dispute_grades())
        fake = Fake(texts=[GOOD_TEXT], grade=replay_grade(
            {"1a": False, "1b": True}, {"1a": True, "1b": True},
            held={"Held missed one.": {"2a": True}}))
        review(self.vault, fake)
        rules = overseer.read_rules(self.vault)
        self.assertEqual(rules[0]["status"], "dismissed")
        self.assertEqual(rules[0]["replay"], {"fixed": 3, "of": 3, "held_kept": 3, "held": 4, "runs": 3})

    def test_too_few_held_out_answers_fail_the_review(self):
        self.grades(dispute_grades(held_ids=("a4", "a6")))
        fake = Fake(texts=[GOOD_TEXT], grade=replay_grade({"1a": False, "1b": True},
                                                          {"1a": True, "1b": True}))
        review(self.vault, fake)
        self.assertEqual(overseer.read_rules(self.vault), [])
        reviews = overseer.read_reviews(self.vault)
        self.assertEqual(reviews[0]["status"], "failed")
        self.assertEqual(reviews[0]["error"], "not enough past answers to test on")

    def test_concurrent_reviews_start_once(self):
        write_jsonl(os.path.join(self.vault, "_system", "hints.jsonl"), [
            hint("h1", "gives away: x", "x", rejected_text="one text here"),
            hint("h2", "gives away: x", "x", rejected_text="two text here"),
            hint("h3", "copies the key", "x", rejected_text="three text here")])
        self.grades([lesson("g1", "a1", stamp(0)), lesson("g2", "a2", stamp(1)),
                     lesson("g3", "a3", stamp(2))])
        started, release = threading.Event(), threading.Event()

        class Blocking(Fake):
            def __call__(self, prompt, schema):
                if set(schema.get("properties") or {}) == {"text"}:
                    self.prompts.append(prompt)
                    self.rule_calls += 1
                    started.set()
                    release.wait(5)
                    return {"text": HINT_TEXT}
                return super().__call__(prompt, schema)

        fake = Blocking()
        thread = threading.Thread(target=lambda: review(self.vault, fake))
        thread.start()
        self.assertTrue(started.wait(5))
        self.assertIsNone(review(self.vault, Fake()))
        release.set()
        thread.join(5)
        self.assertEqual(len(overseer.read_reviews(self.vault)), 1)
        self.assertFalse(os.path.exists(os.path.join(self.vault, "_system", "overseer",
                                                     ".review.lock")))

    def test_a_stale_review_lock_is_ignored(self):
        self.grades([lesson("g1", "a1", stamp(0)), lesson("g2", "a2", stamp(1)),
                     lesson("g3", "a3", stamp(2))])
        lock = os.path.join(self.vault, "_system", "overseer", ".review.lock")
        write_text(lock, "")
        old = time.time() - 31 * 60
        os.utime(lock, (old, old))
        review(self.vault, Fake())
        self.assertEqual(len(overseer.read_reviews(self.vault)), 1)

    def test_only_grading_rules_enter_the_grade_prompt_and_never_the_basis(self):
        write_rules(self.vault, [{"id": "t-bbbbbbbbbbbb", "pattern": "grading:dispute_won",
                                  "applies_to": "grading", "text": "Count meaning over wording.",
                                  "status": "active", "cases": [], "replay": None,
                                  "proposed_at": None, "decided_at": None},
                                 {"id": "t-cccccccccccc", "pattern": "hints:giveaway_caught",
                                  "applies_to": "hints", "text": "Never name the answer.",
                                  "status": "active", "cases": [], "replay": None,
                                  "proposed_at": None, "decided_at": None}])
        prompts = []

        def complete(prompt, schema):
            prompts.append(prompt)
            return payload(0, {}) if "questions" not in schema.get("properties", {}) else {
                "title": "Checked", "detail": "Fine.", "teach": None,
                "questions": [{"n": 1, "points": {"1a": True, "1b": True}, "errors": [], "unsure": False},
                              {"n": 2, "points": {"2a": True}, "errors": [], "unsure": False}],
                "follow_up": None}

        result = grader.grade_attempt(self.vault, "a1", {}, now=NOW, complete=complete)
        self.assertIn(grader.RULES_LINE, prompts[0])
        self.assertIn("Count meaning over wording.", prompts[0])
        self.assertNotIn("Never name the answer.", prompts[0])
        self.assertTrue(prompts[0].endswith("- Count meaning over wording."))
        self.assertEqual(result["grade"]["basis"], grader._basis(KEY_TEXT, ""))


class ApiTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="edu4self-overseer-api-")
        self.addCleanup(shutil.rmtree, self.tmp, ignore_errors=True)
        self.vault = make_vault(tempfile.mkdtemp(dir=self.tmp))
        write_rules(self.vault, [
            {"id": "t-111111111111", "pattern": "grading:dispute_won", "applies_to": "grading",
             "text": "Suggested rule.", "status": "proposed", "cases": [], "replay": None,
             "proposed_at": stamp(0), "decided_at": None},
            {"id": "t-222222222222", "pattern": "hints:giveaway_caught", "applies_to": "hints",
             "text": "Active rule.", "status": "active", "cases": [], "replay": None,
             "proposed_at": stamp(0), "decided_at": stamp(1)},
            {"id": "t-333333333333", "pattern": "grading:dispute_won", "applies_to": "grading",
             "text": "Dismissed rule.", "status": "dismissed", "cases": [], "replay": None,
             "proposed_at": stamp(0), "decided_at": stamp(1)}])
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

    def test_get_tutor_shape(self):
        status, data = self.request("GET", "/api/tutor")
        self.assertEqual(status, 200)
        self.assertEqual(data["status_line"], "Your tutor suggests a change to how it grades. Review it")
        self.assertEqual(data["suggested"]["id"], "t-111111111111")
        self.assertEqual([rule["id"] for rule in data["active"]], ["t-222222222222"])

    def test_decide_use_activates_and_a_second_decide_is_409(self):
        status, data = self.request("POST", "/api/tutor/decide",
                                    {"id": "t-111111111111", "decision": "use"})
        self.assertEqual(status, 200)
        self.assertEqual(data["rule"]["status"], "active")
        self.assertTrue(data["rule"]["decided_at"])
        status, _ = self.request("POST", "/api/tutor/decide",
                                 {"id": "t-111111111111", "decision": "use"})
        self.assertEqual(status, 409)

    def test_decide_dismiss_and_bad_decision(self):
        status, data = self.request("POST", "/api/tutor/decide",
                                    {"id": "t-111111111111", "decision": "dismiss"})
        self.assertEqual(status, 200)
        self.assertEqual(data["rule"]["status"], "dismissed")
        status, _ = self.request("POST", "/api/tutor/decide",
                                 {"id": "t-111111111111", "decision": "maybe"})
        self.assertEqual(status, 400)

    def test_remove_needs_an_active_rule(self):
        status, data = self.request("POST", "/api/tutor/remove", {"id": "t-222222222222"})
        self.assertEqual(status, 200)
        self.assertEqual(data["rule"]["status"], "removed")
        status, _ = self.request("POST", "/api/tutor/remove", {"id": "t-222222222222"})
        self.assertEqual(status, 409)
        status, _ = self.request("POST", "/api/tutor/remove", {"id": "t-333333333333"})
        self.assertEqual(status, 409)


class RulesCommandTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="edu4self-overseer-cli-")
        self.addCleanup(shutil.rmtree, self.tmp, ignore_errors=True)
        self.vault = make_vault(tempfile.mkdtemp(dir=self.tmp))
        write_rules(self.vault, [
            {"id": "t-111111111111", "pattern": "grading:dispute_won", "applies_to": "grading",
             "text": "Count a right idea in the learner's own words.", "status": "active",
             "cases": [], "replay": None, "proposed_at": stamp(0), "decided_at": stamp(1)},
            {"id": "t-222222222222", "pattern": "hints:giveaway_caught", "applies_to": "lessons",
             "text": "Teach the term before the question asks for it.", "status": "active",
             "cases": [], "replay": None, "proposed_at": stamp(0), "decided_at": stamp(1)},
            {"id": "t-333333333333", "pattern": "grading:dispute_won", "applies_to": "grading",
             "text": "A removed rule.", "status": "removed", "cases": [], "replay": None,
             "proposed_at": stamp(0), "decided_at": stamp(1)}])

    def test_rules_prints_active_rules_by_applies_to(self):
        env = dict(os.environ, EDU4SELF_CONFIG_HOME=os.path.join(self.tmp, "config"))
        out = subprocess.run([sys.executable, os.path.join(ENGINE, "edu4self"), "rules",
                              "--vault", self.vault],
                             capture_output=True, text=True, env=env)
        self.assertEqual(out.returncode, 0, out.stderr)
        self.assertEqual(out.stdout,
                         "grading:\n- Count a right idea in the learner's own words.\n"
                         "lessons:\n- Teach the term before the question asks for it.\n")

    def test_rules_says_when_nothing_is_active(self):
        write_rules(self.vault, [])
        env = dict(os.environ, EDU4SELF_CONFIG_HOME=os.path.join(self.tmp, "config"))
        out = subprocess.run([sys.executable, os.path.join(ENGINE, "edu4self"), "rules",
                              "--vault", self.vault],
                             capture_output=True, text=True, env=env)
        self.assertEqual(out.returncode, 0, out.stderr)
        self.assertEqual(out.stdout, "No tutor rules are active.\n")


if __name__ == "__main__":
    unittest.main()


class CarryOverTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="edu4self-overseer-")
        self.addCleanup(shutil.rmtree, self.tmp, ignore_errors=True)
        self.vault = make_vault(tempfile.mkdtemp(dir=self.tmp))

    def test_judged_cases_from_earlier_reviews_count_again(self):
        earlier = [{"key": "grading:right_idea_other_words|g%d|sp-01#1" % n, "grade": "g%d" % n, "hint": None,
                    "q": "sp-01#1", "quote": "q", "point": "1a"} for n in (7, 8)]
        write_jsonl(os.path.join(self.vault, "_system", "overseer", "reviews.jsonl"),
                    [{"id": "r-000000000001", "ts": stamp(0), "status": "done", "error": None,
                      "proposed": None, "judged": earlier}])
        text = ANSWERS["a1"][0]
        grade = lesson("g1", "a1", stamp(0))
        fake = Fake([[{"grade": "g1", "q": "sp-01#1", "point": "1a", "quote": text}]])
        found = overseer._find_cases(self.vault, [grade], [grade], [entry("a1")], [], fake)
        cases = found["grading:right_idea_other_words"]
        self.assertEqual({case["key"] for case in cases},
                         {"grading:right_idea_other_words|g%s|sp-01#1" % n for n in ("7", "8", "1")})
        self.assertEqual({case["_point"] for case in cases}, {"1a"})

    def test_a_review_records_what_it_judged(self):
        text = ANSWERS["a1"][0]
        grades = [lesson("g1", "a1", stamp(0)), lesson("g2", "a2", stamp(1)), lesson("g3", "a3", stamp(2))]
        write_jsonl(os.path.join(self.vault, "_system", "grades.jsonl"), grades)
        fake = Fake([[{"grade": "g1", "q": "sp-01#1", "point": "1a", "quote": text}]])
        review(self.vault, fake)
        judged = overseer.read_reviews(self.vault)[-1].get("judged")
        self.assertEqual(judged, [{"key": "grading:right_idea_other_words|g1|sp-01#1", "grade": "g1",
                                   "hint": None, "q": "sp-01#1", "quote": text, "point": "1a"}])

    def test_a_review_records_only_the_cases_it_judged_this_time(self):
        earlier = [{"key": "grading:right_idea_other_words|g7|sp-01#1", "grade": "g7", "hint": None,
                    "q": "sp-01#1", "quote": "q", "point": "1a"}]
        write_jsonl(os.path.join(self.vault, "_system", "overseer", "reviews.jsonl"),
                    [{"id": "r-000000000001", "ts": stamp(0), "status": "done", "error": None,
                      "proposed": None, "judged": earlier}])
        write_jsonl(os.path.join(self.vault, "_system", "grades.jsonl"),
                    [lesson("g1", "a1", stamp(10)), lesson("g2", "a2", stamp(11)),
                     lesson("g3", "a3", stamp(12))])
        fake = Fake([[{"grade": "g1", "q": "sp-01#1", "point": "1a", "quote": ANSWERS["a1"][0]}]])

        review(self.vault, fake)

        judged = overseer.read_reviews(self.vault)[-1].get("judged")
        self.assertEqual([item["key"] for item in judged],
                         ["grading:right_idea_other_words|g1|sp-01#1"])

    def test_carried_judged_cases_are_deduplicated_by_key(self):
        item = {"key": "grading:right_idea_other_words|g7|sp-01#1", "grade": "g7", "hint": None,
                "q": "sp-01#1", "quote": "q", "point": "1a"}
        write_jsonl(os.path.join(self.vault, "_system", "overseer", "reviews.jsonl"),
                    [{"id": "r-000000000001", "ts": stamp(0), "status": "done", "error": None,
                      "proposed": None, "judged": [item]},
                     {"id": "r-000000000002", "ts": stamp(1), "status": "done", "error": None,
                      "proposed": None, "judged": [item]}])

        self.assertEqual(len(overseer._judged_before(self.vault)), 1)

    def test_replay_keeps_accepted_rules_in_both_runs(self):
        write_rules(self.vault, [{"id": "t-aaaaaaaaaaaa", "pattern": "grading:right_idea_other_words",
                                  "applies_to": "grading", "text": "KEEP-THIS-ACCEPTED-RULE", "status": "active",
                                  "cases": [], "replay": None, "proposed_at": stamp(0), "decided_at": stamp(0)}])
        write_jsonl(os.path.join(self.vault, "_system", "grades.jsonl"), dispute_grades())
        plain, ruled = {"1a": False, "1b": True}, {"1a": True, "1b": True}

        def grade(prompt):
            fixed = GOOD_TEXT in prompt
            return replay_grade(plain, ruled)(prompt if fixed else prompt.replace(grader.RULES_LINE, ""))

        fake = Fake(texts=[GOOD_TEXT], grade=grade)
        review(self.vault, fake)
        grade_prompts = [p for p in fake.prompts if "in this order:" in p]
        self.assertTrue(grade_prompts)
        for prompt in grade_prompts:
            self.assertIn("KEEP-THIS-ACCEPTED-RULE", prompt)
        self.assertEqual([r["status"] for r in overseer.read_rules(self.vault) if r["id"] != "t-aaaaaaaaaaaa"],
                         ["proposed"])

    def test_a_right_idea_source_is_fixed_by_its_judged_point_alone(self):
        grades = [lesson("g1", "a1", stamp(0))] + [g for g in dispute_grades() if g["id"].startswith("h")]
        case = overseer._case("grading:right_idea_other_words", "g1", None, "sp-01#1", "q", point="1a")
        fake = Fake(grade=replay_grade({"1a": False, "1b": True}, {"1a": True, "1b": False}))
        replay, passed = overseer._replay(self.vault, [case], grades, [entry(n) for n in ANSWERS], fake, GOOD_TEXT)
        self.assertTrue(passed)
        self.assertEqual(replay["fixed"], 1)
