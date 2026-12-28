import contextlib
import copy
import importlib.machinery
import importlib.util
import io
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import unittest
from datetime import datetime, timezone
from unittest import mock

HERE = os.path.dirname(os.path.abspath(__file__))
ENGINE = os.path.dirname(HERE)
APP = os.path.join(ENGINE, "app")
CLI = os.path.join(ENGINE, "edu4self")
sys.path.insert(0, APP)

import evidence
import grader
import learner
import llm
import overseer
import state_view
from vault import Vault

NOW = datetime(2026, 6, 1, 12, 0, 0, tzinfo=timezone.utc)
SECTIONS = [(1, "skill-alpha", ["1a"]), (2, "skill-alpha", ["2a"])]
PROFILE_TEXT = "You can name the two strengths of a source."
PROFILE_ID = "p-aaaaaaaaaaaa"
OBS_ID = "obs-seeded-1"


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


def read_json(path):
    with open(path, encoding="utf-8") as fh:
        return json.load(fh)


def read_jsonl(path):
    try:
        with open(path, encoding="utf-8") as fh:
            return [json.loads(line) for line in fh if line.strip()]
    except OSError:
        return []


def append_jsonl(path, item):
    with open(path, "a", encoding="utf-8") as fh:
        fh.write(json.dumps(item) + "\n")


def system_path(vault, name):
    return os.path.join(vault, "_system", name)


def postgrade_path(vault):
    return system_path(vault, "postgrade.json")


def status_path(vault):
    return system_path(vault, "learner-status.json")


def disputes_path(vault):
    return system_path(vault, "disputes.json")


def seed_postgrade(vault, through):
    write_json(postgrade_path(vault), {"through": through})


def grade_lines(vault):
    return [item for item in read_jsonl(system_path(vault, "grades.jsonl"))
            if isinstance(item, dict) and item.get("type") == "grade"]


def observations(vault):
    return learner.read_observations(vault)


def key_text(task_id, sections):
    parts = ["# Answer key: %s\n" % task_id]
    for number, skill, points in sections:
        parts.append("\n## %d. Question %d\n\nSkill: %s\n\nRequired:\n" % (number, number, skill))
        for point in points:
            parts.append("- %s. Required point %s.\n" % (point, point))
    return "".join(parts)


def make_graph():
    return {
        "schema": 1,
        "topic": "spanish",
        "version": 1,
        "regions": [{"code": "A", "name": "Core"}],
        "skills": [{"id": "skill-alpha", "name": "Alpha", "region": "A",
                    "can": "Show alpha.", "requires": []}],
        "changes": [{"version": 1, "date": "2026-06-01", "why": "Initial."}],
    }


def make_vault(root, task_sections=None):
    task_sections = task_sections or {"sp-01": SECTIONS}
    vault = os.path.join(root, "vault")
    queue = []
    for task_id, sections in task_sections.items():
        queue.append({
            "id": task_id,
            "kind": "lesson",
            "status": "todo",
            "label": task_id,
            "title": "Title %s" % task_id,
            "href": "/vault/spanish/%s.md" % task_id,
            "effort": "10 min",
            "submit": {"type": "answers", "intro": "From memory.",
                       "fields": ["%d. Prompt %d" % (number, number) for number, _, _ in sections]},
        })
        write_text(os.path.join(vault, "_system", "keys", "spanish", task_id + ".md"),
                   key_text(task_id, sections))
    state = {
        "schema": 2,
        "updated": "2026-06-01T09:00:00+00:00",
        "learner": "Kim",
        "topics": [{"id": "spanish", "title": "Spanish", "path": "spanish", "queue": queue}],
        "linked_topics": [],
    }
    write_json(system_path(vault, "state.json"), state)
    write_json(os.path.join(vault, "spanish", "graph.json"), make_graph())
    write_text(system_path(vault, "inbox.jsonl"), "")
    return vault


def add_inbox(vault, entry):
    append_jsonl(system_path(vault, "inbox.jsonl"), entry)


def answers_entry(entry_id="a1", task="sp-01", fields=None, kind="answers"):
    return {
        "id": entry_id,
        "ts": "2026-06-01T10:00:00+00:00",
        "topic": "spanish",
        "task": task,
        "kind": kind,
        "honor": True,
        "fields": fields if fields is not None else {"1. Prompt 1": "First answer text.",
                                                      "2. Prompt 2": "Second answer text."},
        "note": "",
        "title": "",
    }


def recall_entry(entry_id="r1", recall=None, fields=None):
    return {
        "id": entry_id,
        "ts": "2026-06-01T10:00:00+00:00",
        "topic": "spanish",
        "task": "recall",
        "kind": "recall",
        "honor": True,
        "fields": fields if fields is not None else {"1": "I remember the first idea.",
                                                      "2": "I remember the second idea."},
        "recall": recall if recall is not None else ["auto:sp-01#1", "auto:sp-02#1"],
        "note": "",
        "title": "",
    }


def follow_up_entry(entry_id="f1", ref="a1", reply="my follow-up reply"):
    return {
        "id": entry_id,
        "ts": "2026-06-01T10:30:00+00:00",
        "topic": "spanish",
        "task": "sp-01",
        "kind": "follow-up",
        "honor": True,
        "fields": {"1. Reply": reply},
        "ref": ref,
        "note": "",
        "title": "",
    }


def add_dispute(vault, grade_id, note="I said the same thing in other words."):
    entry = {
        "id": "d-" + grade_id[-6:],
        "ts": "2026-06-01T11:00:00+00:00",
        "topic": "spanish",
        "task": "sp-01",
        "kind": "dispute",
        "ref": grade_id,
        "note": note,
        "fields": {},
        "title": "",
        "honor": False,
    }
    add_inbox(vault, entry)
    return entry


def checklist(sections, points=None, errors=None, follow_up=None, teach=None, unsure=None):
    questions = []
    for number, _, default_points in sections:
        wanted = points.get(number, {}) if points else {}
        question = {
            "n": number,
            "points": {point: wanted.get(point, True) for point in default_points},
            "errors": list((errors or {}).get(number, [])),
        }
        if unsure and number in unsure:
            question["unsure"] = True
        questions.append(question)
    return {"title": "Graded", "detail": "Checked against the key.",
            "teach": teach, "questions": questions, "follow_up": follow_up}


def record(vault, attempt, questions, session="run-1", kind=None, follow_up=None,
           teach=None, regrade_of=None):
    request = {
        "attempt": attempt,
        "grader": {"agent": "claude-code", "model": "claude-test", "session": session},
        "title": "Graded",
        "detail": "Checked against the key.",
        "questions": questions,
    }
    if follow_up is not None:
        request["follow_up"] = follow_up
    if teach is not None:
        request["teach"] = teach
    if regrade_of is not None:
        request["regrade_of"] = regrade_of
    event, reasons = evidence.record_grade(vault, request, NOW)
    if reasons:
        raise AssertionError("grade rejected: %s" % "; ".join(reasons))
    return event


def answers_questions(sections, points=None, errors=None, unsure=()):
    questions = []
    for number, _, default_points in sections:
        wanted = points.get(number, {}) if points else {}
        question = {"n": number,
                    "points": {point: wanted.get(point, True) for point in default_points},
                    "errors": list((errors or {}).get(number, []))}
        if number in unsure:
            question["unsure"] = True
        questions.append(question)
    return questions


def run_pending(vault, complete, cfg=None, now=NOW):
    import postgrade
    return postgrade.run_pending(vault, cfg if cfg is not None else {}, complete=complete, now=now)


EMPTY_PROFILE = {"knows": [], "misconceptions": [], "habits": [], "said": [], "resolved": []}


def seeded_profile():
    return {
        "updated": "2026-05-01T00:00:00+00:00",
        "knows": [{"id": PROFILE_ID, "skill_id": "skill-alpha", "text": PROFILE_TEXT,
                   "evidence_ids": [OBS_ID]}],
        "misconceptions": [],
        "habits": [],
        "said": [],
        "resolved": [],
    }


def seeded_observation():
    return {
        "id": OBS_ID,
        "ts": "2026-05-01T00:00:00+00:00",
        "kind": "strength",
        "skill_id": "skill-alpha",
        "statement": "You can name the two strengths of a source.",
        "evidence": {"attempt": "a0", "question": 1, "quote": "First answer text."},
        "passed": True,
    }


PROFILE_KEYS = {"knows", "misconceptions", "habits", "said", "resolved"}


def call_kind(schema):
    props = (schema or {}).get("properties") or {}
    if "questions" in props:
        return "grade"
    if "observations" in props:
        return "observer"
    if "teach" in props:
        return "teach"
    if "probe" in props:
        return "socratic"
    if props and set(props) & PROFILE_KEYS:
        return "profiler"
    return "other"


def attempt_from_prompt(prompt):
    match = re.search(r"^Attempt: (\S+)", prompt, re.M)
    return match.group(1) if match else None


def auto_observations(prompt):
    attempt = attempt_from_prompt(prompt)
    items = []
    for match in re.finditer(r"^- Question (\d+): [^\n]*\n  Answer: ([^\n]*)$", prompt, re.M):
        number = int(match.group(1))
        answer = match.group(2).strip()
        if not answer or answer == "(blank)":
            continue
        items.append({
            "kind": "strength",
            "skill_id": None,
            "statement": "One sentence about question %d." % number,
            "evidence": {"attempt": attempt, "question": number, "quote": answer},
        })
    return items


def echo_profile(prompt):
    marker = "The current profile:\n"
    if marker not in prompt:
        return copy.deepcopy(EMPTY_PROFILE)
    start = prompt.index(marker) + len(marker)
    end = prompt.index("\nRules:", start)
    text = prompt[start:end].strip()
    if not text or text == "(none)":
        return copy.deepcopy(EMPTY_PROFILE)
    return json.loads(text)


class Fake:
    def __init__(self, grading=None, fail_observer_for=(), grading_error=None):
        self.grading = grading
        self.fail_observer_for = set(fail_observer_for)
        self.grading_error = grading_error
        self.calls = []
        self.grade_index = 0

    def __call__(self, prompt, schema):
        kind = call_kind(schema)
        self.calls.append({"kind": kind, "prompt": prompt, "schema": copy.deepcopy(schema)})
        if kind == "observer":
            if attempt_from_prompt(prompt) in self.fail_observer_for:
                raise llm.LlmError("the model didn't answer")
            return {"observations": auto_observations(prompt)}
        if kind == "profiler":
            return echo_profile(prompt)
        if kind == "grade":
            if self.grading_error is not None:
                raise self.grading_error
            value = self.grading
            if isinstance(value, list):
                value = value[min(self.grade_index, len(value) - 1)]
            self.grade_index += 1
            return copy.deepcopy(value)
        if kind == "teach":
            return {"teach": "Here is the idea in plain words, with one worked example."}
        if kind == "socratic":
            return {"probe": "What makes you say that?", "done": False}
        props = (schema or {}).get("properties") or {}
        if "items" in props:
            return {"items": []}
        if "text" in props:
            return {"text": "Check the answer against each point."}
        return {}

    def of_kind(self, kind):
        return [call for call in self.calls if call["kind"] == kind]


class SpecCase(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="edu4self-w23-")
        self.addCleanup(shutil.rmtree, self.tmp, ignore_errors=True)

    def vault(self, task_sections=None):
        return make_vault(tempfile.mkdtemp(dir=self.tmp), task_sections=task_sections)


class PostgradeOnceTest(SpecCase):
    def test_an_ingested_grade_is_processed_once_and_the_watermark_advances(self):
        vault = self.vault()
        add_inbox(vault, answers_entry("a1"))
        request = {
            "attempt": "a1",
            "grader": {"agent": "claude-code", "model": "claude-test", "session": "run-1"},
            "title": "Graded",
            "detail": "Checked.",
            "questions": answers_questions(SECTIONS),
        }
        write_json(os.path.join(vault, "_system", "grading", "a1.json"), request)
        seed_postgrade(vault, len(grade_lines(vault)))
        report = evidence.ingest(vault, NOW)
        self.assertEqual(report["accepted"], ["a1.json"])

        fake = Fake()
        run_pending(vault, fake)

        self.assertEqual(len(fake.of_kind("observer")), 1)
        self.assertEqual(len(fake.of_kind("profiler")), 1)
        written = observations(vault)
        self.assertEqual(sorted(item["evidence"]["question"] for item in written), [1, 2])
        self.assertEqual(read_json(postgrade_path(vault))["through"], len(grade_lines(vault)))

        before = len(fake.calls)
        run_pending(vault, fake)
        self.assertEqual(len(fake.calls), before)
        self.assertEqual(len(observations(vault)), len(written))
        self.assertEqual(read_json(postgrade_path(vault))["through"], len(grade_lines(vault)))

    def test_a_vault_with_no_watermark_does_not_reprocess_history(self):
        vault = self.vault()
        add_inbox(vault, answers_entry("a1", kind="done"))
        add_inbox(vault, answers_entry("a2", kind="done"))
        record(vault, "a1", answers_questions(SECTIONS))
        record(vault, "a2", answers_questions(SECTIONS))

        fake = Fake()
        run_pending(vault, fake)

        self.assertEqual(fake.of_kind("observer"), [])
        self.assertEqual(fake.of_kind("profiler"), [])
        self.assertEqual(observations(vault), [])
        self.assertEqual(read_json(postgrade_path(vault))["through"], 2)

        add_inbox(vault, answers_entry("a3", kind="done"))
        record(vault, "a3", answers_questions(SECTIONS))
        run_pending(vault, fake)

        self.assertEqual(len(fake.of_kind("observer")), 1)
        self.assertEqual(attempt_from_prompt(fake.of_kind("observer")[0]["prompt"]), "a3")
        self.assertEqual(read_json(postgrade_path(vault))["through"], 3)

    def test_the_cli_ingest_does_not_run_post_grade_work(self):
        vault = self.vault()
        add_inbox(vault, answers_entry("a1"))
        request = {
            "attempt": "a1",
            "grader": {"agent": "claude-code", "model": "claude-test", "session": "run-1"},
            "title": "Graded",
            "detail": "Checked.",
            "questions": answers_questions(SECTIONS),
        }
        write_json(os.path.join(vault, "_system", "grading", "a1.json"), request)
        loader = importlib.machinery.SourceFileLoader("edu4self_w23_cli", CLI)
        cli = importlib.util.module_from_spec(importlib.util.spec_from_loader("edu4self_w23_cli", loader))
        loader.exec_module(cli)
        env = {"EDU4SELF_CONFIG_HOME": os.path.join(self.tmp, "cfg"),
               "EDU4SELF_NO_UPDATE_CHECK": "1",
               "EDU4SELF_LLM_CONFIG": os.path.join(self.tmp, "missing-llm.json"),
               "HOME": self.tmp}
        out = io.StringIO()
        with mock.patch.dict(os.environ, env), \
                mock.patch.object(llm, "resolve_provider", return_value=None), \
                contextlib.redirect_stdout(out):
            code = cli.main(["ingest", "--vault", vault])
        self.assertEqual(code, 0, out.getvalue())
        self.assertEqual(len(grade_lines(vault)), 1)
        self.assertFalse(os.path.exists(postgrade_path(vault)))
        self.assertFalse(os.path.exists(status_path(vault)))
        self.assertEqual(observations(vault), [])


class LearnerStatusTest(SpecCase):
    def test_a_successful_update_leaves_a_success_status(self):
        vault = self.vault()
        add_inbox(vault, answers_entry("a1"))
        seed_postgrade(vault, 0)
        record(vault, "a1", answers_questions(SECTIONS))

        run_pending(vault, Fake())

        status = read_json(status_path(vault))
        self.assertIs(status["running"], False)
        self.assertIs(status["ok"], True)
        self.assertIsNone(status["error"])
        self.assertEqual(status["retry"], [])
        self.assertIsInstance(status["ts"], str)

    def test_a_failed_update_leaves_a_plain_error(self):
        vault = self.vault()
        add_inbox(vault, answers_entry("a1"))
        seed_postgrade(vault, 0)
        record(vault, "a1", answers_questions(SECTIONS))

        run_pending(vault, Fake(fail_observer_for={"a1"}))

        status = read_json(status_path(vault))
        self.assertIs(status["running"], False)
        self.assertIs(status["ok"], False)
        error = status["error"]
        self.assertIsInstance(error, str)
        self.assertGreaterEqual(len(error), 5)
        self.assertLessEqual(len(error), 120)
        for marker in ("Traceback", "Exception", "LlmError", "{", "}", "None"):
            self.assertNotIn(marker, error)
        self.assertEqual([item["attempt"] for item in status["retry"]], ["a1"])
        self.assertEqual(status["retry"][0]["tries"], 1)

    def test_a_failed_observation_is_retried_then_dropped_after_two_more_failures(self):
        vault = self.vault()
        add_inbox(vault, answers_entry("a1"))
        seed_postgrade(vault, 0)
        record(vault, "a1", answers_questions(SECTIONS))
        fake = Fake(fail_observer_for={"a1"})

        run_pending(vault, fake)
        status = read_json(status_path(vault))
        self.assertEqual(status["retry"], [{"attempt": "a1", "tries": 1}])

        add_inbox(vault, answers_entry("a2", kind="done"))
        record(vault, "a2", answers_questions(SECTIONS))
        before = len(fake.calls)
        run_pending(vault, fake)
        order = [attempt_from_prompt(call["prompt"]) for call in fake.calls[before:]
                 if call["kind"] == "observer"]
        self.assertEqual(order[0], "a1")
        self.assertIn("a2", order[1:])
        status = read_json(status_path(vault))
        self.assertEqual(status["retry"], [{"attempt": "a1", "tries": 2}])

        add_inbox(vault, answers_entry("a3", kind="done"))
        record(vault, "a3", answers_questions(SECTIONS))
        before = len(fake.calls)
        run_pending(vault, fake)
        order = [attempt_from_prompt(call["prompt"]) for call in fake.calls[before:]
                 if call["kind"] == "observer"]
        self.assertEqual(order[0], "a1")
        status = read_json(status_path(vault))
        self.assertEqual(status["retry"], [])
        self.assertIn("could not be added to", status["error"].lower())

    def test_the_status_and_disputes_files_change_the_page_stamp(self):
        vault = self.vault()
        paths = state_view.change_stamp_paths(Vault(vault))
        self.assertIn(status_path(vault), paths)
        self.assertIn(disputes_path(vault), paths)


class AnswerMappingTest(SpecCase):
    def test_recall_answers_are_mapped_by_field_position(self):
        vault = self.vault({"sp-01": SECTIONS[:1], "sp-02": SECTIONS[:1]})
        add_inbox(vault, recall_entry("r1"))
        seed_postgrade(vault, 0)
        record(vault, "r1", [
            {"recall": "auto:sp-01#1", "points": {"1a": True}, "errors": []},
            {"recall": "auto:sp-02#1", "points": {"1a": True}, "errors": []},
        ])

        fake = Fake()
        run_pending(vault, fake)

        observer = fake.of_kind("observer")
        self.assertEqual(len(observer), 1)
        self.assertEqual(len(re.findall(r"^- Question \d+:", observer[0]["prompt"], re.M)), 2)
        written = observations(vault)
        self.assertEqual(sorted(item["evidence"]["question"] for item in written), [1, 2])
        by_number = {item["evidence"]["question"]: item["evidence"]["quote"] for item in written}
        self.assertEqual(by_number[1], "I remember the first idea.")
        self.assertEqual(by_number[2], "I remember the second idea.")

    def test_a_follow_up_reply_is_mapped_to_its_only_field(self):
        vault = self.vault()
        add_inbox(vault, answers_entry("a1"))
        record(vault, "a1", answers_questions(
            SECTIONS, points={2: {"2a": True}}, unsure={2}),
            follow_up={"n": 2, "point": "2a", "q": "Can you say more about question two?"})
        add_inbox(vault, follow_up_entry("f1", ref="a1", reply="the second question reply"))
        record(vault, "f1", [{"n": 2, "points": {"2a": False}, "errors": ["missing"]}],
               teach="Here is the idea again.")
        seed_postgrade(vault, 1)

        fake = Fake()
        run_pending(vault, fake)

        observer = fake.of_kind("observer")
        self.assertEqual(len(observer), 1)
        self.assertEqual(attempt_from_prompt(observer[0]["prompt"]), "f1")
        written = observations(vault)
        self.assertEqual(len(written), 1)
        self.assertEqual(written[0]["evidence"]["question"], 1)
        self.assertEqual(written[0]["evidence"]["quote"], "the second question reply")

    def test_a_blank_answer_needs_no_observation(self):
        vault = self.vault()
        add_inbox(vault, answers_entry("a1", fields={"1. Prompt 1": "First answer text.",
                                                      "2. Prompt 2": ""}))
        seed_postgrade(vault, 0)
        record(vault, "a1", answers_questions(SECTIONS))

        fake = Fake()
        run_pending(vault, fake)

        self.assertEqual(len(fake.of_kind("observer")), 1)
        written = observations(vault)
        self.assertEqual(len(written), 1)
        self.assertEqual(written[0]["evidence"]["question"], 1)


class ProfilePromptTest(SpecCase):
    def test_the_profiler_sees_only_disputes_on_lines_in_the_current_profile(self):
        vault = self.vault()
        write_json(system_path(vault, "profile.json"), seeded_profile())
        write_jsonl(system_path(vault, "observations.jsonl"), [seeded_observation()])
        add_inbox(vault, {"id": "d-keep", "kind": "profile-dispute", "ref": PROFILE_ID,
                          "note": "That is not what I said."})
        add_inbox(vault, {"id": "d-gone", "kind": "profile-dispute", "ref": "p-bbbbbbbbbbbb",
                          "note": "About a line that is gone."})
        fake = Fake()

        learner.rebuild_profile(vault, complete=fake, now=NOW)

        prompt = fake.of_kind("profiler")[0]["prompt"]
        self.assertIn("d-keep", prompt)
        self.assertNotIn("d-gone", prompt)

    def test_the_teach_prompt_carries_the_profile_text(self):
        vault = self.vault()
        write_json(system_path(vault, "profile.json"), seeded_profile())
        write_jsonl(system_path(vault, "observations.jsonl"), [seeded_observation()])
        add_inbox(vault, answers_entry("a0"))
        record(vault, "a0", answers_questions(
            SECTIONS, points={1: {"1a": False}}))
        add_inbox(vault, answers_entry("a1"))
        fake = Fake(grading=checklist(
            SECTIONS, points={1: {"1a": False}}))

        result = grader.grade_attempt(vault, "a1", {}, now=NOW, complete=fake,
                                      later=lambda fn: None)

        self.assertTrue(result["grade"].get("id"))
        teach = fake.of_kind("teach")
        self.assertEqual(len(teach), 1)
        self.assertIn(PROFILE_TEXT, teach[0]["prompt"])

    def test_the_socratic_reply_carries_the_profile_text(self):
        vault = self.vault()
        write_json(system_path(vault, "profile.json"), seeded_profile())
        write_jsonl(system_path(vault, "observations.jsonl"), [seeded_observation()])
        add_inbox(vault, answers_entry("a1"))
        record(vault, "a1", answers_questions(
            SECTIONS, points={1: {"1a": False}}))
        fake = Fake()

        grader.socratic_turn(vault, "a1", "I think my answer was right.", [], {},
                             complete=fake)

        prompt = fake.of_kind("socratic")[0]["prompt"]
        self.assertIn(PROFILE_TEXT, prompt)

    def test_the_grade_prompt_carries_no_profile_text(self):
        vault = self.vault()
        write_json(system_path(vault, "profile.json"), seeded_profile())
        write_jsonl(system_path(vault, "observations.jsonl"), [seeded_observation()])
        add_inbox(vault, answers_entry("a1"))
        fake = Fake(grading=checklist(SECTIONS))

        grader.grade_attempt(vault, "a1", {}, now=NOW, complete=fake,
                             later=lambda fn: None)

        self.assertEqual(len(fake.of_kind("grade")), 1)
        self.assertNotIn(PROFILE_TEXT, fake.of_kind("grade")[0]["prompt"])


class RegradeCase(SpecCase):
    def setUp(self):
        super().setUp()
        for patcher in (mock.patch.object(llm, "detect_providers", return_value=[]),
                        mock.patch.object(llm, "complete_json",
                                          side_effect=llm.LlmError("no model in tests"))):
            patcher.start()
            self.addCleanup(patcher.stop)

    def stub_postgrade(self, calls):
        import postgrade
        def run(*args, **kwargs):
            calls.append(("run", args, kwargs))
            return None
        def kick(vault, cfg):
            calls.append(("kick", (vault, cfg), {}))
            return None
        for patcher in (mock.patch.object(postgrade, "run_pending", run),
                        mock.patch.object(postgrade, "after_grade", run),
                        mock.patch.object(postgrade, "kick", kick)):
            patcher.start()
            self.addCleanup(patcher.stop)

    def regrade(self, vault, grade_id, fake):
        return grader.regrade_dispute(vault, grade_id, {"llm": {"provider": "none"}},
                                      complete=fake)

    def initial_answers_grade(self, vault, entry="a1", points=None, errors=None):
        add_inbox(vault, answers_entry(entry))
        return record(vault, entry, answers_questions(SECTIONS, points=points, errors=errors))

    def test_a_regrade_uses_a_fresh_session_the_dispute_note_and_no_reuse(self):
        vault = self.vault()
        original = self.initial_answers_grade(vault)
        add_dispute(vault, original["id"], "I said the same thing in other words.")
        calls = []
        self.stub_postgrade(calls)
        fake = Fake(grading=checklist(SECTIONS))

        self.regrade(vault, original["id"], fake)

        events = grade_lines(vault)
        self.assertEqual(len(events), 2)
        regrade = events[-1]
        self.assertEqual(regrade["regrade_of"], original["id"])
        self.assertEqual(regrade["attempt"], "a1")
        self.assertNotEqual(regrade["grader"]["session"], original["grader"]["session"])
        self.assertFalse(str(regrade["grader"]["session"]).startswith("reuse-"))
        self.assertNotIn("reused_questions", regrade)
        self.assertNotIn("reused", regrade)
        self.assertEqual(len(fake.of_kind("grade")), 1)
        prompt = fake.of_kind("grade")[0]["prompt"]
        self.assertIn("The learner disputes this grade: I said the same thing in other words.", prompt)
        schema_text = json.dumps(fake.of_kind("grade")[0]["schema"])
        self.assertNotIn('"follow_up"', prompt)
        self.assertNotIn('Set "unsure": true', prompt)
        self.assertNotIn("follow_up", schema_text)
        self.assertNotIn("unsure", schema_text)
        self.assertTrue(calls, "the regrade did not run the post-grade work")

    def test_a_done_dispute_is_regraded(self):
        vault = self.vault()
        add_inbox(vault, answers_entry("d1", kind="done"))
        original = record(vault, "d1", answers_questions(SECTIONS))
        add_dispute(vault, original["id"])
        self.stub_postgrade([])
        fake = Fake(grading=checklist(SECTIONS))

        self.regrade(vault, original["id"], fake)

        regrade = grade_lines(vault)[-1]
        self.assertEqual(regrade["kind"], "done")
        self.assertEqual(regrade["regrade_of"], original["id"])
        self.assertEqual(regrade["attempt"], "d1")

    def test_a_recall_dispute_is_regraded(self):
        vault = self.vault({"sp-01": SECTIONS[:1]})
        add_inbox(vault, recall_entry("r1", recall=["auto:sp-01#1"],
                                      fields={"1": "Recall answer."}))
        original = record(vault, "r1", [
            {"recall": "auto:sp-01#1", "points": {"1a": True}, "errors": []}])
        add_dispute(vault, original["id"])
        self.stub_postgrade([])
        fake = Fake(grading={"title": "Graded", "detail": "Checked.", "teach": None,
                             "questions": [{"recall": "auto:sp-01#1", "points": {"1a": True},
                                            "errors": []}], "follow_up": None})

        self.regrade(vault, original["id"], fake)

        regrade = grade_lines(vault)[-1]
        self.assertEqual(regrade["kind"], "recall")
        self.assertEqual(regrade["regrade_of"], original["id"])
        self.assertEqual(regrade["attempt"], "r1")

    def test_a_follow_up_dispute_is_regraded(self):
        vault = self.vault()
        add_inbox(vault, answers_entry("a1"))
        record(vault, "a1", answers_questions(
            SECTIONS, points={1: {"1a": True}}, unsure={1}),
            follow_up={"n": 1, "point": "1a", "q": "Can you say more?"})
        add_inbox(vault, follow_up_entry("f1", ref="a1", reply="a fuller reply"))
        original = record(vault, "f1", [{"n": 1, "points": {"1a": False}, "errors": ["missing"]}],
                          teach="Here is the idea again.")
        add_dispute(vault, original["id"])
        self.stub_postgrade([])
        fake = Fake(grading={"title": "Graded", "detail": "Checked.", "teach": None,
                             "questions": [{"n": 1, "points": {"1a": True}, "errors": []}],
                             "follow_up": None})

        self.regrade(vault, original["id"], fake)

        regrade = grade_lines(vault)[-1]
        self.assertEqual(regrade["kind"], "follow-up")
        self.assertEqual(regrade["regrade_of"], original["id"])
        self.assertEqual(regrade["attempt"], "f1")

    def test_a_regrade_that_meets_more_points_is_won_in_both_places(self):
        vault = self.vault()
        original = self.initial_answers_grade(
            vault, points={1: {"1a": False}, 2: {"2a": True}})
        add_dispute(vault, original["id"])
        self.stub_postgrade([])
        fake = Fake(grading=checklist(SECTIONS))

        self.regrade(vault, original["id"], fake)

        regrade = grade_lines(vault)[-1]
        entry = read_json(disputes_path(vault))[original["id"]]
        self.assertEqual(set(entry), {"state", "regrade", "ts", "up"})
        self.assertEqual(entry["state"], "won")
        self.assertEqual(entry["up"], ["sp-01#1"])
        self.assertEqual(entry["regrade"], regrade["id"])
        self.assertIsInstance(entry["ts"], str)
        cases = overseer._dispute_cases(grade_lines(vault))
        self.assertEqual([case["grade"] for case in cases], [regrade["id"]])

    def test_a_regrade_with_fewer_errors_is_won_in_both_places(self):
        vault = self.vault()
        original = self.initial_answers_grade(
            vault, points={1: {"1a": True}, 2: {"2a": False}},
            errors={2: ["one wrong claim", "another wrong claim"]})
        add_dispute(vault, original["id"])
        self.stub_postgrade([])
        fake = Fake(grading=checklist(
            SECTIONS, points={1: {"1a": True}, 2: {"2a": False}},
            errors={2: ["one wrong claim"]}))

        self.regrade(vault, original["id"], fake)

        regrade = grade_lines(vault)[-1]
        entry = read_json(disputes_path(vault))[original["id"]]
        self.assertEqual(entry["state"], "won")
        self.assertEqual(entry["regrade"], regrade["id"])
        cases = overseer._dispute_cases(grade_lines(vault))
        self.assertEqual([case["grade"] for case in cases], [regrade["id"]])

    def test_an_equal_regrade_stands_and_makes_no_tutor_case(self):
        vault = self.vault()
        original = self.initial_answers_grade(vault)
        add_dispute(vault, original["id"])
        self.stub_postgrade([])
        fake = Fake(grading=checklist(SECTIONS))

        self.regrade(vault, original["id"], fake)

        regrade = grade_lines(vault)[-1]
        entry = read_json(disputes_path(vault))[original["id"]]
        self.assertEqual(entry["state"], "stands")
        self.assertEqual(entry["regrade"], regrade["id"])
        self.assertEqual(overseer._dispute_cases(grade_lines(vault)), [])

    def test_a_failed_regrade_is_recorded_failed(self):
        vault = self.vault()
        original = self.initial_answers_grade(vault)
        add_dispute(vault, original["id"])
        self.stub_postgrade([])
        fake = Fake(grading_error=llm.LlmError("the model didn't answer"))

        self.regrade(vault, original["id"], fake)

        self.assertEqual(len(grade_lines(vault)), 1)
        entry = read_json(disputes_path(vault))[original["id"]]
        self.assertEqual(entry["state"], "failed")
        self.assertIsNone(entry["regrade"])

    def test_a_tutor_answered_dispute_is_recorded_answered(self):
        vault = self.vault()
        original = self.initial_answers_grade(vault)
        add_dispute(vault, original["id"])
        record(vault, "a1", answers_questions(SECTIONS), session="tutor-2",
               regrade_of=original["id"])
        self.stub_postgrade([])
        fake = Fake(grading=checklist(SECTIONS))

        self.regrade(vault, original["id"], fake)

        entry = read_json(disputes_path(vault))[original["id"]]
        self.assertEqual(entry["state"], "answered")
        self.assertIn(entry["regrade"], (None, grade_lines(vault)[-1]["id"]))
        self.assertEqual(len(grade_lines(vault)), 2)


class TimeoutTest(unittest.TestCase):
    def test_a_model_timeout_is_an_llm_error(self):
        env = {"EDU4SELF_CLAUDE": sys.executable}
        with mock.patch("subprocess.run",
                        side_effect=subprocess.TimeoutExpired(cmd="claude", timeout=60)):
            with self.assertRaises(llm.LlmError):
                llm.complete_json("claude", "grade this", {}, env=env)


if __name__ == "__main__":
    unittest.main()
