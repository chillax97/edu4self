import http.client
import json
import os
import shutil
import socket
import sys
import tempfile
import threading
import unittest
from datetime import datetime, timedelta, timezone

HERE = os.path.dirname(os.path.abspath(__file__))
ENGINE = os.path.dirname(HERE)
APP = os.path.join(ENGINE, "app")
sys.path.insert(0, APP)

import overseer
import server
import state_view
from vault import Vault

NOW = datetime(2026, 6, 1, 12, 0, 0, tzinfo=timezone.utc)
LOCAL_NOW = datetime(2026, 12, 5, 12, 0).astimezone()
TOPIC = "spanish"
TASK_SRC = "sp-src"
TASK_HELD = "sp-held"
PATTERN_DISPUTE = "grading:dispute_won"
PATTERN_IDEA = "grading:right_idea_other_words"
PATTERN_HINTS = "hints:giveaway_caught"
RULE_TEXT = "When a step is written in different words but means the same thing, count the point as met."
IDEA_QUOTE = "the same idea in my own words."
DEFAULT_TS = "2026-06-01T09:00:00+00:00"
BEFORE_TS = "2026-06-01T08:00:00+00:00"
HELD_MESSAGE = "This lesson didn't pass its checks. Ask your tutor to fix it."
RETIRE_LINE = "Your tutor suggests removing a rule that didn't help. Review it"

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
- 1b. It also beats rereading the same page.
"""

FIELD_LABELS = {TASK_SRC: ["1. Source question"], TASK_HELD: ["1. Held-out question"]}

UNIVERSAL_NOTE = "\n".join([
    "The pattern came back 3 times.",
    "grading:dispute_won",
    "grading:right_idea_other_words",
    "hints:giveaway_caught",
    "DISPUTE-NOTE-A1",
    "DISPUTE-NOTE-A2",
    "DISPUTE-NOTE-A3",
    "RIGHT-IDEA-B1 it is the same idea in my own words.",
    "RIGHT-IDEA-B2 it is the same idea in my own words.",
    "RIGHT-IDEA-B3 it is the same idea in my own words.",
    "HINT-TEXT-ONE",
    "HINT-TEXT-TWO",
    "HINT-TEXT-THREE",
    "HINT-TEXT-FOUR",
    "HINT-TEXT-FIVE",
    "HINT-TEXT-SIX",
    "Rules tried: active.",
    "Proposed engine change: fix the engine so the mistake stops.",
])


def dispute_note(cases=("A1", "A2", "A3")):
    return "\n".join(
        ["# grading:dispute_won", "3 cases since the rule started.", "", "Examples:"]
        + ["- DISPUTE-NOTE-" + name for name in cases]
        + ["", "Rules tried:", "- t-000000000001 active", "",
           "Proposed engine change: grade the point when the idea is the same."])


def idea_note():
    return "\n".join(
        ["# grading:right_idea_other_words", "3 cases since the rule started.", "", "Examples:"]
        + ["- RIGHT-IDEA-B%d it is %s" % (index, IDEA_QUOTE) for index in (1, 2, 3)]
        + ["", "Rules tried:", "- t-000000000001 active", "",
           "Proposed engine change: count a point stated in other words."])


def hint_note():
    return "\n".join(
        ["# hints:giveaway_caught", "3 cases since the rule started.", "", "Examples:"]
        + ["- HINT-TEXT-" + name for name in ("ONE", "TWO", "THREE")]
        + ["", "Rules tried:", "- t-000000000001 active", "",
           "Proposed engine change: reject a hint that names the required point."])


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


def note_reply(schema, text, prompt=""):
    properties = (schema or {}).get("properties") or {}
    records = [line[2:] for line in prompt.splitlines() if line.startswith("- ")]
    quotes = []
    for line in text.splitlines():
        line = line.strip().lstrip("-#* ").strip()
        if line and line not in quotes and any(line in record for record in records):
            quotes.append(line)
    out = {}
    for name, value in properties.items():
        if not isinstance(value, dict):
            continue
        if value.get("type") == "string":
            out[name] = text
        elif value.get("type") == "array" and (value.get("items") or {}).get("type") == "string":
            out[name] = quotes
    return out or {"text": text}


class Model:
    def __init__(self, judge=None, writer=None, grade=None, notes=None):
        self.judge = judge
        self.writer = writer if writer is not None else [RULE_TEXT]
        self.grade = grade
        self.notes = notes
        self.calls = []
        self.writer_index = 0
        self.note_index = 0

    @staticmethod
    def kind(prompt, schema):
        properties = (schema or {}).get("properties") or {}
        if isinstance(properties.get("questions"), dict):
            return "grade"
        if "writing one rule" in prompt:
            return "writer"
        if set(properties) == {"items"}:
            return "judge"
        if (schema or {}).get("type") == "array":
            return "judge"
        return "note"

    def grade_calls(self):
        return [call for call in self.calls if call["kind"] == "grade"]

    def judge_calls(self):
        return [call for call in self.calls if call["kind"] == "judge"]

    def writer_calls(self):
        return [call for call in self.calls if call["kind"] == "writer"]

    def note_calls(self):
        return [call for call in self.calls if call["kind"] == "note"]

    def __call__(self, prompt, schema):
        kind = self.kind(prompt, schema)
        self.calls.append({"kind": kind, "prompt": prompt, "schema": schema})
        if kind == "grade":
            number, point_ids = question_spec(schema)
            points = self.grade(prompt, number, point_ids) if self.grade else {}
            points = {pid: bool(points.get(pid)) for pid in point_ids}
            item = {"n": number if isinstance(number, int) else 1, "points": points,
                    "errors": [], "unsure": False}
            return {"title": "Graded", "detail": "Checked.", "teach": None,
                    "questions": [item], "follow_up": None}
        if kind == "judge":
            cases = self.judge(prompt) if self.judge else []
            return wrap_cases(schema, cases)
        if kind == "writer":
            index = self.writer_index
            self.writer_index += 1
            return {"text": self.writer[min(index, len(self.writer) - 1)]}
        text = "Engine note."
        if self.notes:
            text = self.notes[min(self.note_index, len(self.notes) - 1)]
        self.note_index += 1
        return note_reply(schema, text, prompt)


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


def review_line(review_id="r-abc123def456", status="done", ts=DEFAULT_TS, proposed=None, error=None, judged=None):
    line = {"id": review_id, "ts": ts, "status": status, "error": error, "proposed": proposed}
    if judged is not None:
        line["judged"] = judged
    return line


def hint_record(hint_id, rejected, text="A rejected hint line.", ts=DEFAULT_TS, question=1, task=TASK_SRC):
    return {"id": hint_id, "ts": ts, "topic": TOPIC, "task": task, "question": question,
            "key_hash": None, "text": "", "source": "static",
            "check": None, "rejected": rejected,
            "rejected_text": text if rejected else None}


def rule_row(rule_id, status, applies_to, text, pattern=PATTERN_DISPUTE,
             decided_at=BEFORE_TS, proposed_at=BEFORE_TS, retire=None, retire_after_seen=None):
    rule = {"id": rule_id, "pattern": pattern, "applies_to": applies_to, "text": text,
            "status": status, "cases": [], "replay": None,
            "proposed_at": proposed_at,
            "decided_at": decided_at if status in ("active", "dismissed", "removed") else None}
    if retire is not None:
        rule["retire"] = retire
    if retire_after_seen is not None:
        rule["retire_after_seen"] = retire_after_seen
    return rule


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


def judged_entry(pattern, grade_id, task=TASK_SRC, quote=IDEA_QUOTE):
    return {"key": "%s|%s|%s#1" % (pattern, grade_id, task), "grade": grade_id, "hint": None,
            "q": "%s#1" % task, "quote": quote, "point": "1a"}


def fix_sources_keep_held(prompt, number, point_ids):
    if "SOURCE-" in prompt or "RIGHT-IDEA-" in prompt:
        return {"1a": RULE_TEXT in prompt}
    return {"1a": any(marker in prompt for marker in ("HELD-H1", "HELD-H2", "HELD-K1", "HELD-K2"))}


def key_text(task_id, skill):
    return "\n".join([
        "# Answer key: %s" % task_id,
        "",
        "## 1. Question one",
        "",
        "Skill: %s" % skill,
        "",
        "Required:",
        "- 1a. Core point.",
        "",
    ])


def lesson_task(task_id, status="todo", kind="lesson", with_unit=True):
    task = {"id": task_id, "kind": kind, "status": status, "label": task_id, "title": task_id,
            "submit": {"type": "answers", "intro": "From memory.", "fields": ["1. Question one"]}}
    if with_unit:
        task["unit"] = "%s/%s-unit.json" % (TOPIC, task_id)
    return task


def unit_json(task_id):
    return {"schema": 1, "id": "%s-unit" % task_id, "topic": TOPIC, "title": task_id,
            "steps": [{"kind": "explain", "heading": "Heading", "body": "Body"}]}


def skill_graph(skills):
    return {"schema": 1, "topic": TOPIC, "version": 1,
            "regions": [{"code": "A", "name": "Core"}],
            "skills": [{"id": skill["id"], "name": skill.get("name", skill["id"]), "region": "A",
                        "can": "Can do it.", "requires": list(skill.get("requires") or [])}
                       for skill in skills],
            "changes": [{"version": 1, "date": "2026-06-01", "why": "Initial."}]}


def proven_grade(topic, task, skill):
    answered = (LOCAL_NOW - timedelta(days=1)).isoformat()
    return {"type": "grade", "id": "g-proven", "ts": answered, "answered": answered, "topic": topic,
            "task": task, "attempt": "a-proven", "kind": "answers", "passed": True,
            "questions": [{"q": "%s#1" % task, "skill": skill, "outcome": "met"}]}


class SpecCase(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="edu4self-scope-")
        self.addCleanup(shutil.rmtree, self.tmp, True)

    def vault(self):
        return make_vault(tempfile.mkdtemp(dir=self.tmp))

    def review(self, vault, model):
        return overseer.review_if_due(vault, {}, complete=model, now=NOW)

    def rules(self, vault):
        path = self.rules_path(vault)
        if not os.path.isfile(path):
            return []
        return read_json(path).get("rules") or []

    def reviews(self, vault):
        return read_jsonl(os.path.join(self.overseer_dir(vault), "reviews.jsonl"))

    def overseer_dir(self, vault):
        return os.path.join(vault, "_system", "overseer")

    def rules_path(self, vault):
        return os.path.join(self.overseer_dir(vault), "rules.json")

    def notes_dir(self, vault):
        return os.path.join(self.overseer_dir(vault), "engine-notes")

    def note_files(self, vault):
        try:
            return sorted(os.listdir(self.notes_dir(vault)))
        except OSError:
            return []

    def seed_inbox(self, vault, entries):
        write_jsonl(os.path.join(vault, "_system", "inbox.jsonl"), entries)

    def seed_grades(self, vault, lines):
        write_jsonl(os.path.join(vault, "_system", "grades.jsonl"), lines)

    def seed_hints(self, vault, records):
        write_jsonl(os.path.join(vault, "_system", "hints.jsonl"), records)

    def seed_reviews(self, vault, lines):
        write_jsonl(os.path.join(self.overseer_dir(vault), "reviews.jsonl"), lines)

    def seed_rules(self, vault, rules):
        write_json(self.rules_path(vault), {"rules": rules})

    def seed_note(self, vault, name, text="A note."):
        write_text(os.path.join(self.notes_dir(vault), name), text)


class ReplayTest(SpecCase):
    MARKERS = ("SOURCE-A1", "SOURCE-A2", "SOURCE-A3", "HELD-H1", "HELD-H2", "HELD-H3", "HELD-H4")

    def prepare(self):
        vault = self.vault()
        inbox, grades = dispute_world()
        self.seed_inbox(vault, inbox)
        self.seed_grades(vault, grades)
        return vault

    def grade_counts(self, model):
        counts = {}
        for call in model.grade_calls():
            prompt = call["prompt"]
            marker = next((name for name in self.MARKERS if name in prompt), None)
            if marker is None:
                continue
            key = (marker, RULE_TEXT in prompt)
            counts[key] = counts.get(key, 0) + 1
        return counts

    def test_each_case_is_graded_three_times_plain_and_three_times_with_the_rule(self):
        vault = self.prepare()

        def grade(prompt, number, point_ids):
            if "SOURCE-" in prompt:
                return {"1a": RULE_TEXT in prompt}
            return {"1a": True, "1b": True}

        model = Model(judge=lambda prompt: [], grade=grade, notes=[UNIVERSAL_NOTE])
        self.review(vault, model)

        rules = self.rules(vault)
        self.assertEqual(len(rules), 1)
        self.assertEqual(rules[0].get("status"), "proposed")
        replay = rules[0].get("replay") or {}
        self.assertEqual(replay.get("fixed"), 3)
        self.assertEqual(replay.get("of"), 3)
        self.assertEqual(replay.get("held_kept"), 4)
        self.assertEqual(replay.get("held"), 4)
        self.assertEqual(replay.get("runs"), 3)
        counts = self.grade_counts(model)
        self.assertEqual(len(counts), 14)
        self.assertEqual(set(counts.values()), {3})

    def test_a_noisy_flip_kept_by_the_majority_does_not_reject_the_rule(self):
        vault = self.prepare()
        seen = {"count": 0}

        def grade(prompt, number, point_ids):
            if "SOURCE-" in prompt:
                return {"1a": RULE_TEXT in prompt}
            if "HELD-H1" in prompt and RULE_TEXT in prompt:
                seen["count"] += 1
                return {"1a": True, "1b": seen["count"] != 3}
            return {"1a": True, "1b": True}

        model = Model(judge=lambda prompt: [], grade=grade, notes=[UNIVERSAL_NOTE])
        self.review(vault, model)

        rules = self.rules(vault)
        self.assertEqual([rule.get("status") for rule in rules], ["proposed"])
        self.assertEqual(rules[0].get("replay", {}).get("held_kept"), 4)
        self.assertEqual(rules[0].get("replay", {}).get("runs"), 3)
        counts = self.grade_counts(model)
        self.assertEqual(counts.get(("HELD-H1", False)), 3)
        self.assertEqual(counts.get(("HELD-H1", True)), 3)

    def test_a_held_out_question_with_no_majority_counts_as_changed(self):
        vault = self.prepare()
        seen = {"count": 0}
        combos = [{"1a": True, "1b": True}, {"1a": True, "1b": False}, {"1a": False, "1b": True}]

        def grade(prompt, number, point_ids):
            if "SOURCE-" in prompt:
                return {"1a": RULE_TEXT in prompt}
            if "HELD-H1" in prompt and RULE_TEXT in prompt:
                index = seen["count"]
                seen["count"] += 1
                return combos[index]
            return {"1a": True, "1b": True}

        model = Model(judge=lambda prompt: [], grade=grade, notes=[UNIVERSAL_NOTE])
        self.review(vault, model)

        rules = self.rules(vault)
        self.assertEqual([rule.get("status") for rule in rules], ["dismissed"])
        replay = rules[0].get("replay") or {}
        self.assertEqual(replay.get("fixed"), 3)
        self.assertEqual(replay.get("held_kept"), 3)
        self.assertEqual(replay.get("runs"), 3)

    def test_a_failed_call_is_none_and_never_counts_toward_a_majority(self):
        vault = self.prepare()
        seen = {}

        def bump(key):
            seen[key] = seen.get(key, 0) + 1
            return seen[key]

        def grade(prompt, number, point_ids):
            if "SOURCE-" in prompt:
                ruled = RULE_TEXT in prompt
                if "SOURCE-A1" in prompt and bump(("A1", ruled)) == 1:
                    raise RuntimeError("the model call failed")
                return {"1a": ruled}
            if "HELD-H1" in prompt:
                ruled = RULE_TEXT in prompt
                call = bump(("H1", ruled))
                if call == 2:
                    raise RuntimeError("the model call failed")
                return {"1a": not (ruled and call == 3), "1b": True}
            return {"1a": True, "1b": True}

        model = Model(judge=lambda prompt: [], grade=grade, notes=[UNIVERSAL_NOTE])
        self.review(vault, model)

        rules = self.rules(vault)
        self.assertEqual([rule.get("status") for rule in rules], ["dismissed"])
        replay = rules[0].get("replay") or {}
        self.assertEqual(replay.get("fixed"), 3)
        self.assertEqual(replay.get("held_kept"), 3)

    def test_replay_runs_only_when_there_is_a_candidate(self):
        vault = self.vault()
        self.seed_grades(vault, plain_lessons(3))
        model = Model(judge=lambda prompt: [], notes=[UNIVERSAL_NOTE])

        self.review(vault, model)

        self.assertEqual(model.grade_calls(), [])
        self.assertEqual(self.rules(vault), [])


class RetireReviewTest(SpecCase):
    def test_a_rule_seen_three_times_is_offered_for_retirement(self):
        vault = self.vault()
        inbox, grades = dispute_world()
        self.seed_inbox(vault, inbox)
        self.seed_grades(vault, grades)
        self.seed_rules(vault, [rule_row("t-000000000001", "active", "grading", "A rule.")])

        self.review(vault, Model(judge=lambda prompt: [], notes=[UNIVERSAL_NOTE]))

        rules = self.rules(vault)
        self.assertEqual(len(rules), 1)
        retire = rules[0].get("retire")
        self.assertIsInstance(retire, dict)
        self.assertEqual(retire.get("seen"), 3)
        self.assertTrue(retire.get("proposed_at"))

    def test_retire_after_seen_defaults_to_three_and_can_be_raised(self):
        vault = self.vault()
        inbox, grades = dispute_world()
        self.seed_inbox(vault, inbox)
        self.seed_grades(vault, grades)
        self.seed_rules(vault, [rule_row("t-000000000001", "active", "grading", "A rule.")])
        self.review(vault, Model(judge=lambda prompt: [], notes=[UNIVERSAL_NOTE]))
        self.assertIsNotNone(self.rules(vault)[0].get("retire"))

        other = self.vault()
        inbox, grades = dispute_world()
        self.seed_inbox(other, inbox)
        self.seed_grades(other, grades)
        self.seed_rules(other, [rule_row("t-000000000002", "active", "grading", "A rule.",
                                         retire_after_seen=4)])
        self.review(other, Model(judge=lambda prompt: [], notes=[UNIVERSAL_NOTE]))
        self.assertIsNone(self.rules(other)[0].get("retire"))

    def test_only_the_rule_seen_most_often_carries_retire(self):
        vault = self.vault()
        inbox, grades = dispute_world()
        self.seed_inbox(vault, inbox)
        self.seed_grades(vault, grades)
        self.seed_hints(vault, [
            hint_record("h-1", "gives away: one", text="HINT-TEXT-ONE", ts=stamp(DEFAULT_TS, 5), question=1),
            hint_record("h-2", "gives away: two", text="HINT-TEXT-TWO", ts=stamp(DEFAULT_TS, 5), question=2),
            hint_record("h-3", "gives away: three", text="HINT-TEXT-THREE", ts=stamp(DEFAULT_TS, 5), question=3),
            hint_record("h-4", "gives away: four", text="HINT-TEXT-FOUR", ts=stamp(DEFAULT_TS, 5), question=4),
        ])
        self.seed_rules(vault, [
            rule_row("t-000000000001", "active", "grading", "A grading rule.", retire_after_seen=3),
            rule_row("t-000000000002", "active", "hints", "A hints rule.", pattern=PATTERN_HINTS,
                     retire_after_seen=3),
        ])

        self.review(vault, Model(judge=lambda prompt: [], notes=[UNIVERSAL_NOTE]))

        rules = {rule["id"]: rule for rule in self.rules(vault)}
        self.assertIsNone(rules["t-000000000001"].get("retire"))
        self.assertEqual(rules["t-000000000002"].get("retire", {}).get("seen"), 4)
        carrying = [rule for rule in rules.values() if rule.get("retire")]
        self.assertEqual(len(carrying), 1)

    def test_retire_does_not_block_a_new_rule_being_proposed(self):
        vault = self.vault()
        inbox, grades = dispute_world()
        self.seed_inbox(vault, inbox)
        self.seed_grades(vault, grades)
        self.seed_hints(vault, [
            hint_record("h-1", "gives away: one", text="HINT-TEXT-ONE", ts=stamp(DEFAULT_TS, 5), question=1),
            hint_record("h-2", "gives away: two", text="HINT-TEXT-TWO", ts=stamp(DEFAULT_TS, 5), question=2),
            hint_record("h-3", "gives away: three", text="HINT-TEXT-THREE", ts=stamp(DEFAULT_TS, 5), question=3),
        ])
        self.seed_rules(vault, [
            rule_row("t-000000000002", "active", "hints", "A hints rule.", pattern=PATTERN_HINTS),
        ])

        self.review(vault, Model(judge=lambda prompt: [], grade=fix_sources_keep_held,
                                 notes=[UNIVERSAL_NOTE]))

        rules = self.rules(vault)
        hints = [rule for rule in rules if rule.get("pattern") == PATTERN_HINTS]
        proposed = [rule for rule in rules if rule.get("status") == "proposed"]
        self.assertIsNotNone(hints[0].get("retire"))
        self.assertEqual(len(proposed), 1)
        self.assertEqual(proposed[0].get("pattern"), PATTERN_DISPUTE)

    def test_a_proposed_rule_does_not_block_retirement(self):
        vault = self.vault()
        inbox, grades = dispute_world()
        self.seed_inbox(vault, inbox)
        self.seed_grades(vault, grades)
        self.seed_rules(vault, [
            rule_row("t-000000000001", "proposed", "hints", "A hints rule.", pattern=PATTERN_HINTS,
                     decided_at=None),
            rule_row("t-000000000002", "active", "grading", "A grading rule."),
        ])

        self.review(vault, Model(judge=lambda prompt: [], notes=[UNIVERSAL_NOTE]))

        rules = {rule["id"]: rule for rule in self.rules(vault)}
        self.assertEqual(rules["t-000000000001"].get("status"), "proposed")
        self.assertEqual(rules["t-000000000002"].get("retire", {}).get("seen"), 3)

    def test_judged_cases_from_this_review_count_toward_retirement(self):
        vault = self.vault()
        inbox, grades = idea_world()
        self.seed_inbox(vault, inbox)
        self.seed_grades(vault, grades)
        self.seed_reviews(vault, [
            dict(review_line("r-000000000001", ts="2026-06-01T08:00:00+00:00"),
                 judged=[judged_entry(PATTERN_IDEA, "g-b1"), judged_entry(PATTERN_IDEA, "g-b2")]),
        ])
        rule = rule_row("t-000000000003", "active", "grading", "A rule.", pattern=PATTERN_IDEA,
                        decided_at="2026-06-01T08:30:00+00:00")
        self.seed_rules(vault, [rule])

        def judge(prompt):
            if "Grade g-b3" in prompt:
                return [{"grade": "g-b3", "q": "%s#1" % TASK_SRC, "point": "1a", "quote": IDEA_QUOTE}]
            return []

        self.review(vault, Model(judge=judge, notes=[UNIVERSAL_NOTE]))

        stored = self.rules(vault)[0]
        self.assertEqual(stored.get("retire", {}).get("seen"), 3)

    def test_a_second_retirement_moves_to_the_rule_seen_most_often(self):
        vault = self.vault()
        inbox, grades = dispute_world()
        self.seed_inbox(vault, inbox)
        self.seed_grades(vault, grades)
        self.seed_reviews(vault, [])
        self.seed_hints(vault, [
            hint_record("h-1", "gives away: one", text="HINT-TEXT-ONE", ts=stamp(DEFAULT_TS, 5), question=1),
            hint_record("h-2", "gives away: two", text="HINT-TEXT-TWO", ts=stamp(DEFAULT_TS, 5), question=2),
            hint_record("h-3", "gives away: three", text="HINT-TEXT-THREE", ts=stamp(DEFAULT_TS, 5), question=3),
            hint_record("h-4", "gives away: four", text="HINT-TEXT-FOUR", ts=stamp(DEFAULT_TS, 5), question=4),
        ])
        self.seed_rules(vault, [
            rule_row("t-000000000001", "active", "grading", "A grading rule.",
                     retire={"proposed_at": "2026-06-01T07:00:00+00:00", "seen": 2}),
            rule_row("t-000000000002", "active", "hints", "A hints rule.", pattern=PATTERN_HINTS),
        ])

        self.review(vault, Model(judge=lambda prompt: [], notes=[UNIVERSAL_NOTE]))

        rules = {rule["id"]: rule for rule in self.rules(vault)}
        self.assertIsNone(rules["t-000000000001"].get("retire"))
        self.assertEqual(rules["t-000000000002"].get("retire", {}).get("seen"), 4)

    def test_the_status_line_offers_retirement_after_a_suggestion(self):
        vault = self.vault()
        self.seed_rules(vault, [
            rule_row("t-000000000001", "active", "hints", "A rule.", pattern=PATTERN_HINTS,
                     retire={"proposed_at": "2026-06-01T07:00:00+00:00", "seen": 3}),
        ])
        self.assertEqual(overseer.status_line(vault), RETIRE_LINE)

        self.seed_rules(vault, [
            rule_row("t-000000000001", "active", "hints", "A rule.", pattern=PATTERN_HINTS,
                     retire={"proposed_at": "2026-06-01T07:00:00+00:00", "seen": 3}),
            rule_row("t-000000000002", "proposed", "grading", "Another rule.", decided_at=None),
        ])
        self.assertEqual(overseer.status_line(vault),
                         "Your tutor suggests a change to how it grades. Review it")


class EngineNotesTest(SpecCase):
    def note_text(self, vault, name):
        with open(os.path.join(self.notes_dir(vault), name), encoding="utf-8") as fh:
            return fh.read()

    def dispute_setup(self):
        vault = self.vault()
        inbox, grades = dispute_world()
        self.seed_inbox(vault, inbox)
        self.seed_grades(vault, grades)
        self.seed_rules(vault, [rule_row("t-000000000001", "active", "grading", "A rule.")])
        return vault

    def test_a_note_for_disputes_quotes_the_dispute_notes(self):
        vault = self.dispute_setup()
        model = Model(judge=lambda prompt: [], notes=[dispute_note()])

        self.review(vault, model)

        self.assertEqual(self.note_files(vault), ["grading-dispute_won-2026-06-01.md"])
        text = self.note_text(vault, "grading-dispute_won-2026-06-01.md")
        for name in ("A1", "A2", "A3"):
            self.assertIn("DISPUTE-NOTE-" + name, text)
        self.assertEqual(len(model.note_calls()), 1)

    def test_a_note_for_marked_wrong_answers_quotes_the_learner_answers(self):
        vault = self.vault()
        inbox, grades = idea_world()
        self.seed_inbox(vault, inbox)
        self.seed_grades(vault, grades)
        self.seed_rules(vault, [rule_row("t-000000000001", "active", "grading", "A rule.",
                                         pattern=PATTERN_IDEA, decided_at="2026-06-01T08:30:00+00:00")])

        def judge(prompt):
            return [{"grade": "g-b%d" % index, "q": "%s#1" % TASK_SRC, "point": "1a", "quote": IDEA_QUOTE}
                    for index in (1, 2, 3) if "Grade g-b%d" % index in prompt]

        model = Model(judge=judge, notes=[idea_note()])
        self.review(vault, model)

        self.assertEqual(self.note_files(vault), ["grading-right_idea_other_words-2026-06-01.md"])
        text = self.note_text(vault, "grading-right_idea_other_words-2026-06-01.md")
        for index in (1, 2, 3):
            self.assertIn("RIGHT-IDEA-B%d it is " % index + IDEA_QUOTE, text)

    def test_a_note_for_giveaway_hints_quotes_the_rejected_hint_text(self):
        vault = self.vault()
        self.seed_grades(vault, plain_lessons(3))
        self.seed_hints(vault, [
            hint_record("h-1", "gives away: one", text="HINT-TEXT-ONE", ts=stamp(DEFAULT_TS, 5), question=1),
            hint_record("h-2", "gives away: two", text="HINT-TEXT-TWO", ts=stamp(DEFAULT_TS, 5), question=2),
            hint_record("h-3", "gives away: three", text="HINT-TEXT-THREE", ts=stamp(DEFAULT_TS, 5), question=3),
        ])
        self.seed_rules(vault, [rule_row("t-000000000001", "active", "hints", "A rule.",
                                         pattern=PATTERN_HINTS)])
        model = Model(judge=lambda prompt: [], notes=[hint_note()])

        self.review(vault, model)

        self.assertEqual(self.note_files(vault), ["hints-giveaway_caught-2026-06-01.md"])
        text = self.note_text(vault, "hints-giveaway_caught-2026-06-01.md")
        for index in ("ONE", "TWO", "THREE"):
            self.assertIn("HINT-TEXT-" + index, text)

    def test_a_failed_quote_check_gets_one_retry(self):
        vault = self.dispute_setup()
        bad = dispute_note(cases=("A1", "A2"))
        model = Model(judge=lambda prompt: [], notes=[bad, dispute_note()])

        self.review(vault, model)

        self.assertEqual(len(model.note_calls()), 2)
        self.assertEqual(self.note_files(vault), ["grading-dispute_won-2026-06-01.md"])
        self.assertIn("DISPUTE-NOTE-A3", self.note_text(vault, "grading-dispute_won-2026-06-01.md"))

    def test_a_second_failed_quote_check_writes_no_file(self):
        vault = self.dispute_setup()
        bad = dispute_note(cases=("A1", "A2"))
        model = Model(judge=lambda prompt: [], notes=[bad, bad])

        self.review(vault, model)

        self.assertEqual(len(model.note_calls()), 2)
        self.assertEqual(self.note_files(vault), [])

    def test_a_note_waits_thirty_days_from_the_newest_existing_note(self):
        vault = self.dispute_setup()
        self.seed_note(vault, "grading-dispute_won-2026-03-01.md")
        self.seed_note(vault, "grading-dispute_won-2026-05-20.md")
        model = Model(judge=lambda prompt: [], notes=[UNIVERSAL_NOTE])

        self.review(vault, model)

        self.assertEqual(model.note_calls(), [])
        self.assertEqual(self.note_files(vault),
                         ["grading-dispute_won-2026-03-01.md", "grading-dispute_won-2026-05-20.md"])

        os.remove(os.path.join(self.notes_dir(vault), "grading-dispute_won-2026-05-20.md"))
        append_jsonl(os.path.join(vault, "_system", "grades.jsonl"),
                     plain_lessons(3, start=10, ts="2026-06-01T13:00:00+00:00"))
        self.review(vault, model)

        self.assertEqual(len(model.note_calls()), 1)
        self.assertEqual(self.note_files(vault),
                         ["grading-dispute_won-2026-03-01.md", "grading-dispute_won-2026-06-01.md"])

    def test_an_old_note_lets_a_new_one_be_written(self):
        vault = self.dispute_setup()
        self.seed_note(vault, "grading-dispute_won-2026-04-01.md")
        model = Model(judge=lambda prompt: [], notes=[UNIVERSAL_NOTE])

        self.review(vault, model)

        self.assertEqual(len(model.note_calls()), 1)
        self.assertEqual(self.note_files(vault),
                         ["grading-dispute_won-2026-04-01.md", "grading-dispute_won-2026-06-01.md"])


class UnlockTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="edu4self-scope-unlock-")
        self.addCleanup(shutil.rmtree, self.tmp, True)
        self.path = os.path.join(self.tmp, "vault")
        os.makedirs(os.path.join(self.path, "_system"))

    def build(self, tasks, skills, keys, grades=()):
        system = os.path.join(self.path, "_system")
        state = {"schema": 2, "topics": [{"id": TOPIC, "title": "Spanish", "path": TOPIC, "queue": tasks}]}
        write_json(os.path.join(system, "state.json"), state)
        write_json(os.path.join(self.path, TOPIC, "graph.json"), skill_graph(skills))
        for task in tasks:
            if task.get("unit"):
                write_json(os.path.join(self.path, task["unit"]), unit_json(task["id"]))
        for task_id, skill in keys.items():
            write_text(os.path.join(system, "keys", TOPIC, task_id + ".md"), key_text(task_id, skill))
        write_jsonl(os.path.join(system, "inbox.jsonl"), [])
        write_jsonl(os.path.join(system, "grades.jsonl"), list(grades))
        self.state = state
        return state

    def view_task(self, task_id):
        view, _projection = state_view.project_state(Vault(self.path), self.state, LOCAL_NOW)
        for topic in view.get("topics") or []:
            for task in topic.get("queue") or []:
                if task.get("id") == task_id:
                    return task
        raise AssertionError("task %s is not in the view" % task_id)

    def skills(self):
        return [
            {"id": "sk-base", "name": "Basics", "requires": []},
            {"id": "sk-next", "name": "Next step", "requires": ["sk-base"]},
            {"id": "sk-free", "name": "Free", "requires": []},
        ]

    def proven(self):
        return [proven_grade(TOPIC, "t-done", "sk-base")]

    def test_a_locked_lesson_with_proven_requires_is_shown_todo_and_names_them(self):
        self.build([lesson_task("t-next", status="locked")], self.skills(),
                   {"t-next": "sk-next"}, grades=self.proven())

        task = self.view_task("t-next")

        self.assertEqual(task.get("status"), "todo")
        self.assertEqual(task.get("unlocked"), ["Basics"])

    def test_a_probe_with_proven_requires_stays_locked(self):
        self.build([lesson_task("t-probe", status="locked")], self.skills(),
                   {"t-probe": "sk-next"}, grades=self.proven())
        self.assertEqual(self.view_task("t-probe").get("status"), "todo")

        self.build([lesson_task("t-probe", status="locked", kind="probe")], self.skills(),
                   {"t-probe": "sk-next"}, grades=self.proven())
        self.assertEqual(self.view_task("t-probe").get("status"), "locked")

    def test_a_locked_lesson_whose_skills_have_no_requires_stays_locked(self):
        self.build([lesson_task("t-free", status="locked")], self.skills(),
                   {"t-free": "sk-next"}, grades=self.proven())
        self.assertEqual(self.view_task("t-free").get("status"), "todo")

        self.build([lesson_task("t-free", status="locked")], self.skills(),
                   {"t-free": "sk-free"}, grades=self.proven())
        self.assertEqual(self.view_task("t-free").get("status"), "locked")

    def test_a_locked_lesson_missing_its_key_stays_locked(self):
        self.build([lesson_task("t-nokey", status="locked")], self.skills(),
                   {"t-nokey": "sk-next"}, grades=self.proven())
        self.assertEqual(self.view_task("t-nokey").get("status"), "todo")

        os.remove(os.path.join(self.path, "_system", "keys", TOPIC, "t-nokey.md"))
        self.assertEqual(self.view_task("t-nokey").get("status"), "locked")

    def test_a_locked_lesson_missing_its_unit_stays_locked(self):
        self.build([lesson_task("t-nounit", status="locked")], self.skills(),
                   {"t-nounit": "sk-next"}, grades=self.proven())
        self.assertEqual(self.view_task("t-nounit").get("status"), "todo")

        os.remove(os.path.join(self.path, TOPIC, "t-nounit-unit.json"))
        self.assertEqual(self.view_task("t-nounit").get("status"), "locked")

    def test_a_held_lesson_with_proven_requires_is_not_unlocked(self):
        self.build([lesson_task("t-held", status="locked")], self.skills(),
                   {"t-held": "sk-next"}, grades=self.proven())
        self.assertEqual(self.view_task("t-held").get("status"), "todo")

        write_json(os.path.join(self.path, "_system", "gate", "t-held.json"),
                   {"task": "t-held", "status": "fail", "problems": ["It did not pass."]})
        self.assertEqual(self.view_task("t-held").get("status"), "locked")

    def test_a_tutor_written_todo_shows_the_same_unlocked_line(self):
        self.build([lesson_task("t-todo", status="todo")], self.skills(),
                   {"t-todo": "sk-next"}, grades=self.proven())

        task = self.view_task("t-todo")

        self.assertEqual(task.get("status"), "todo")
        self.assertEqual(task.get("unlocked"), ["Basics"])


class BlockedHeldTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="edu4self-scope-blocked-")
        self.addCleanup(shutil.rmtree, self.tmp, True)
        self.path = os.path.join(self.tmp, "vault")
        os.makedirs(os.path.join(self.path, "_system"))

    def build(self, gates=()):
        system = os.path.join(self.path, "_system")
        tasks = [lesson_task("t-block", status="todo")]
        state = {"schema": 2, "topics": [{"id": TOPIC, "title": "Spanish", "path": TOPIC, "queue": tasks}]}
        write_json(os.path.join(system, "state.json"), state)
        write_json(os.path.join(self.path, TOPIC, "graph.json"), skill_graph([
            {"id": "sk-base", "name": "Basics", "requires": []},
            {"id": "sk-next", "name": "Next step", "requires": ["sk-base"]},
        ]))
        write_json(os.path.join(self.path, tasks[0]["unit"]), unit_json("t-block"))
        write_text(os.path.join(system, "keys", TOPIC, "t-block.md"), key_text("t-block", "sk-next"))
        write_jsonl(os.path.join(system, "inbox.jsonl"), [])
        for task_id in gates:
            write_json(os.path.join(system, "gate", task_id + ".json"),
                       {"task": task_id, "status": "fail", "problems": ["It did not pass."]})
        self.state = state

    def projection(self):
        _view, projection = state_view.project_state(Vault(self.path), self.state, LOCAL_NOW)
        return (projection.get("topics") or {}).get(TOPIC) or {}

    def test_a_task_needing_an_unproven_skill_is_blocked(self):
        self.build()
        self.assertEqual(self.projection().get("blocked"), {"skills": ["sk-base"]})

    def test_a_held_back_task_does_not_block_the_pickers(self):
        self.build(gates=["t-block"])
        self.assertNotIn("blocked", self.projection())


class GateStampTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="edu4self-scope-stamp-")
        self.addCleanup(shutil.rmtree, self.tmp, True)
        self.path = os.path.join(self.tmp, "vault")
        os.makedirs(os.path.join(self.path, "_system"))
        write_json(os.path.join(self.path, "_system", "state.json"), {"schema": 2, "topics": []})
        write_jsonl(os.path.join(self.path, "_system", "inbox.jsonl"), [])

    def test_writing_a_gate_record_moves_the_change_stamp(self):
        vault = Vault(self.path)
        before = state_view.change_stamp(vault)

        write_json(os.path.join(self.path, "_system", "gate", "t-block.json"),
                   {"task": "t-block", "status": "ok", "problems": []})

        after = state_view.change_stamp(vault)
        self.assertNotEqual(before, after)
        paths = state_view.change_stamp_paths(vault)
        gate_dir = os.path.join(self.path, "_system", "gate")
        self.assertTrue(any(path == gate_dir or path.startswith(gate_dir + os.sep) for path in paths),
                        paths)


class ApiCase(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="edu4self-scope-api-")
        self.addCleanup(shutil.rmtree, self.tmp, True)
        self.path = os.path.join(self.tmp, "vault")
        os.makedirs(os.path.join(self.path, "_system"))
        self.seed()
        self.port = free_port()
        self.httpd = server.make_server(self.path, self.port)
        self.thread = threading.Thread(target=self.httpd.serve_forever, daemon=True)
        self.thread.start()
        self.addCleanup(self.thread.join, 5)
        self.addCleanup(self.httpd.server_close)
        self.addCleanup(self.httpd.shutdown)

    def seed(self):
        write_json(os.path.join(self.path, "_system", "state.json"), {"schema": 2, "topics": []})
        write_jsonl(os.path.join(self.path, "_system", "inbox.jsonl"), [])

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

    def rules(self):
        path = os.path.join(self.path, "_system", "overseer", "rules.json")
        if not os.path.isfile(path):
            return []
        return read_json(path).get("rules") or []

    def seed_rules(self, rules):
        write_json(os.path.join(self.path, "_system", "overseer", "rules.json"), {"rules": rules})

    def seed_notes(self, names):
        for name in names:
            write_text(os.path.join(self.path, "_system", "overseer", "engine-notes", name), "A note.")

    def seed_disputes(self):
        inbox, grades = dispute_world()
        write_jsonl(os.path.join(self.path, "_system", "inbox.jsonl"), inbox)
        write_jsonl(os.path.join(self.path, "_system", "grades.jsonl"), grades)


class TutorRetireApiTest(ApiCase):
    def test_the_payload_names_the_rule_marked_for_retirement(self):
        self.seed_rules([
            rule_row("t-000000000001", "active", "grading", "A rule."),
            rule_row("t-000000000002", "active", "hints", "Another rule.", pattern=PATTERN_HINTS,
                     retire={"proposed_at": "2026-06-01T07:00:00+00:00", "seen": 3}),
        ])

        status, payload = self.request("GET", "/api/tutor")

        self.assertEqual(status, 200, payload)
        self.assertIsInstance(payload.get("retire"), dict)
        self.assertEqual(payload["retire"].get("id"), "t-000000000002")

    def test_the_payload_has_no_retire_when_no_rule_carries_it(self):
        self.seed_rules([rule_row("t-000000000001", "active", "grading", "A rule.")])

        status, payload = self.request("GET", "/api/tutor")

        self.assertEqual(status, 200, payload)
        self.assertIn("retire", payload)
        self.assertIsNone(payload.get("retire"))

    def test_removing_the_retired_rule_marks_it_removed(self):
        self.seed_rules([rule_row("t-000000000001", "active", "grading", "A rule.",
                                  retire={"proposed_at": "2026-06-01T07:00:00+00:00", "seen": 3})])

        status, payload = self.request("POST", "/api/tutor/retire",
                                       {"id": "t-000000000001", "decision": "remove"})

        self.assertEqual(status, 200, payload)
        rule = self.rules()[0]
        self.assertEqual(rule.get("status"), "removed")
        self.assertTrue(rule.get("decided_at"))

    def test_keeping_the_rule_clears_retire_and_raises_the_threshold(self):
        self.seed_disputes()
        self.seed_rules([rule_row("t-000000000001", "active", "grading", "A rule.",
                                  retire={"proposed_at": "2026-06-01T07:00:00+00:00", "seen": 3})])

        status, payload = self.request("POST", "/api/tutor/retire",
                                       {"id": "t-000000000001", "decision": "keep"})

        self.assertEqual(status, 200, payload)
        rule = self.rules()[0]
        self.assertEqual(rule.get("status"), "active")
        self.assertIsNone(rule.get("retire"))
        self.assertEqual(rule.get("retire_after_seen"), 6)

    def test_a_rule_without_retire_is_a_conflict(self):
        self.seed_rules([rule_row("t-000000000001", "active", "grading", "A rule.")])

        status, _payload = self.request("POST", "/api/tutor/retire",
                                        {"id": "t-000000000001", "decision": "remove"})

        self.assertEqual(status, 409)
        self.assertEqual(self.rules()[0].get("status"), "active")

    def test_an_unknown_rule_is_a_conflict(self):
        self.seed_rules([rule_row("t-000000000001", "active", "grading", "A rule.")])

        status, _payload = self.request("POST", "/api/tutor/retire",
                                        {"id": "t-999999999999", "decision": "keep"})

        self.assertEqual(status, 409)


class TutorNotesApiTest(ApiCase):
    def test_the_tutor_payload_lists_note_files_newest_first(self):
        self.seed_notes([
            "grading-dispute_won-2026-05-01.md",
            "hints-giveaway_caught-2026-05-20.md",
        ])

        status, payload = self.request("GET", "/api/tutor")

        self.assertEqual(status, 200, payload)
        self.assertEqual(payload.get("notes"),
                         ["hints-giveaway_caught-2026-05-20.md",
                          "grading-dispute_won-2026-05-01.md"])


class HeldUnitApiTest(ApiCase):
    def seed(self):
        system = os.path.join(self.path, "_system")
        tasks = [lesson_task("t-held", status="todo")]
        write_json(os.path.join(system, "state.json"),
                   {"schema": 2, "topics": [{"id": TOPIC, "title": "Spanish", "path": TOPIC, "queue": tasks}]})
        write_json(os.path.join(self.path, TOPIC, "graph.json"),
                   skill_graph([{"id": "skill-alpha", "name": "Alpha", "requires": []}]))
        write_json(os.path.join(self.path, tasks[0]["unit"]), unit_json("t-held"))
        write_text(os.path.join(system, "keys", TOPIC, "t-held.md"), key_text("t-held", "skill-alpha"))
        write_jsonl(os.path.join(system, "inbox.jsonl"), [])

    def gate(self, status, problems=(), at="2026-06-01T12:00:00+00:00"):
        write_json(os.path.join(self.path, "_system", "gate", "t-held.json"),
                   {"task": "t-held", "status": status, "at": at, "problems": list(problems)})

    def task(self, payload):
        for topic in payload.get("state", {}).get("topics") or []:
            for task in topic.get("queue") or []:
                if task.get("id") == "t-held":
                    return task
        raise AssertionError("t-held is not in the state payload")

    def test_a_failed_gate_makes_the_unit_endpoint_answer_409(self):
        self.gate("fail", ["It did not pass."])

        status, payload = self.request("GET", "/api/unit?task=t-held")

        self.assertEqual(status, 409)
        self.assertEqual(payload.get("error"), HELD_MESSAGE)

    def test_a_failed_gate_marks_the_task_held_in_the_state_payload(self):
        self.gate("fail", ["The starter passes the checker.", "No reference solution."])

        status, payload = self.request("GET", "/api/state")

        self.assertEqual(status, 200, payload)
        task = self.task(payload)
        self.assertEqual(task.get("status"), "todo")
        self.assertEqual(task.get("held"), {"problems": ["The starter passes the checker.",
                                                         "No reference solution."]})

    def test_a_newer_record_with_another_status_clears_the_hold(self):
        self.gate("fail", ["It did not pass."])
        status, payload = self.request("GET", "/api/unit?task=t-held")
        self.assertEqual(status, 409)
        self.assertIn("held", self.task(self.request("GET", "/api/state")[1]))

        self.gate("ok", [], at="2026-06-01T13:00:00+00:00")

        status, payload = self.request("GET", "/api/unit?task=t-held")

        self.assertEqual(status, 200)
        self.assertNotIn("held", self.task(self.request("GET", "/api/state")[1]))

    def test_an_error_status_is_not_held(self):
        self.gate("fail", ["It did not pass."])
        status, _payload = self.request("GET", "/api/unit?task=t-held")
        self.assertEqual(status, 409)

        self.gate("error", ["No model was available."], at="2026-06-01T13:00:00+00:00")

        status, payload = self.request("GET", "/api/unit?task=t-held")

        self.assertEqual(status, 200)
        self.assertNotIn("held", self.task(self.request("GET", "/api/state")[1]))


if __name__ == "__main__":
    unittest.main()
