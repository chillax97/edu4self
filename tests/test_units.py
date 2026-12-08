"""Structured units: the schema, /api/unit, derived graphs and the sandboxed vault embed."""
import http.client
import json
import os
import shutil
import socket
import subprocess
import sys
import tempfile
import threading
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
ENGINE = os.path.dirname(HERE)
APP = os.path.join(ENGINE, "app")
CLI = os.path.join(ENGINE, "edu4self")
TEMPLATE = os.path.join(ENGINE, "template")
STATIC = os.path.join(APP, "static")
VALIDATE = os.path.join(APP, "validate_state.py")
sys.path.insert(0, APP)

import content
import server


def write_text(path, text):
    parent = os.path.dirname(path)
    if parent:
        os.makedirs(parent, exist_ok=True)
    with open(path, "w", encoding="utf-8") as fh:
        fh.write(text)


def write_bytes(path, data):
    parent = os.path.dirname(path)
    if parent:
        os.makedirs(parent, exist_ok=True)
    with open(path, "wb") as fh:
        fh.write(data)


def write_json(path, data):
    write_text(path, json.dumps(data, indent=1))


def read_json(path):
    with open(path, encoding="utf-8") as fh:
        return json.load(fh)


def read_bytes(path):
    with open(path, "rb") as fh:
        return fh.read()


def free_port():
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        return sock.getsockname()[1]


def clean_env(tmp):
    env = dict(os.environ)
    env["EDU4SELF_CONFIG_HOME"] = os.path.join(tmp, "cfg")
    env["HOME"] = tmp
    env["CLAUDE_CONFIG_DIR"] = os.path.join(tmp, "claude")
    env["EDU4SELF_NO_UPDATE_CHECK"] = "1"
    env.pop("EDU4SELF_VAULT", None)
    env.pop("EDU4SELF_PORT", None)
    return env


def run_cli(args, env, timeout=120):
    return subprocess.run(
        [sys.executable, CLI] + list(args), env=env, stdin=subprocess.DEVNULL,
        stdout=subprocess.PIPE, stderr=subprocess.PIPE, encoding="utf-8", timeout=timeout,
    )


def init_vault(tmp, port):
    env = clean_env(tmp)
    vault = os.path.join(tmp, "vault")
    result = run_cli(["init", vault, "--name", "Tester", "--port", str(port)], env)
    if result.returncode != 0:
        raise RuntimeError("init failed: " + result.stdout + result.stderr)
    return vault, env


def find_step(unit, kind, visual=None, check=None):
    for step in unit["steps"]:
        if step.get("kind") != kind:
            continue
        if visual is not None and (step.get("visual") or {}).get("kind") != visual:
            continue
        if check is not None and (step.get("check") or {}).get("type") != check:
            continue
        return step
    raise AssertionError("no %s step" % kind)


def valid_unit():
    return {
        "schema": 1,
        "id": "lesson-01",
        "topic": "how-learning-works",
        "title": "Retrieval beats rereading",
        "skills": ["storage-vs-retrieval-strength"],
        "minutes": 12,
        "sources": ["Bjork & Bjork (1992)", "Roediger & Karpicke (2006)"],
        "steps": [
            {"kind": "predict", "prompt": "What happens if you reread?", "reveal": "It feels easy."},
            {
                "kind": "explain",
                "heading": "Two strengths",
                "body": "Storage strength grows with $practice$.",
                "visual": {
                    "kind": "formula-explorer",
                    "formula": "g = p * e",
                    "params": [
                        {"name": "p", "label": "Practice", "min": 0, "max": 10, "step": 1, "value": 5},
                        {"name": "e", "label": "Effort", "min": 0.5, "max": 4, "step": 0.5, "value": 2},
                    ],
                    "unit": "units",
                    "caption": "Explore the trade-off.",
                },
            },
            {
                "kind": "explain",
                "heading": "A diagram",
                "body": "Recall is not the same as storage.",
                "visual": {
                    "kind": "diagram-svg",
                    "svg": '<svg xmlns="http://www.w3.org/2000/svg"></svg>',
                    "caption": "Strengths over time.",
                },
            },
            {
                "kind": "explain",
                "heading": "Trace the code",
                "body": "Watch the counter grow.",
                "visual": {
                    "kind": "code-trace",
                    "code": "x = 1\nx = x + 1",
                    "language": "python",
                    "steps": [
                        {"line": 1, "note": "assign one", "state": {"x": 1}},
                        {"line": 2, "note": "assign two", "state": {"x": 2}},
                    ],
                },
            },
            {"kind": "worked", "prompt": "Work it out", "steps": ["Recall first.", "Then check."]},
            {
                "kind": "faded",
                "prompt": "Pick one",
                "ask": "Which is retrieval?",
                "given": ["Rereading"],
                "check": {"type": "mcq", "options": ["Rereading", "Testing yourself"], "answer": 1},
                "explain": "Testing yourself is retrieval.",
            },
            {
                "kind": "faded",
                "prompt": "Type the number",
                "ask": "How many strengths?",
                "check": {"type": "number", "value": 2, "tolerance": 0},
                "explain": "There are two strengths.",
            },
            {
                "kind": "faded",
                "prompt": "Name it",
                "ask": "What beats rereading?",
                "check": {"type": "short-text", "accept": ["retrieval practice", "testing"]},
                "explain": "Retrieval practice does.",
            },
            {
                "kind": "produce",
                "closed_book": True,
                "calculator": False,
                "intro": "From memory.",
                "questions": [{"n": 1, "prompt": "Explain the difference."},
                              {"n": 2, "prompt": "Give an example."}],
            },
        ],
    }


def lesson_unit():
    unit = valid_unit()
    produce = find_step(unit, "produce")
    produce["questions"] = [{"n": n, "prompt": "Question %d" % n} for n in (1, 2, 3)]
    unit["skills"] = [
        "storage-vs-retrieval-strength",
        "rereading-familiarity",
        "plan-retrieval-practice",
    ]
    return unit


def graph_raw(retired=False):
    skills = [
        {"id": "storage-vs-retrieval-strength", "name": "Storage and retrieval", "region": "A",
         "can": "Explain the difference.", "requires": []},
        {"id": "rereading-familiarity", "name": "Why rereading feels like learning", "region": "A",
         "can": "Explain the illusion.", "requires": ["storage-vs-retrieval-strength"]},
        {"id": "plan-retrieval-practice", "name": "Plan retrieval practice", "region": "A",
         "can": "Name a way to practise recall.", "requires": ["storage-vs-retrieval-strength"]},
    ]
    if retired:
        skills.append({"id": "retired-skill", "name": "Old skill", "region": "A",
                       "can": "Old.", "requires": [], "retired": True})
    return {
        "schema": 1,
        "topic": "how-learning-works",
        "version": 1,
        "regions": [{"code": "A", "name": "Retrieval practice"}],
        "skills": skills,
    }


def key_sections(numbers=(1, 2, 3)):
    text = ""
    for n in numbers:
        text += "## %d. Question\n\nSkill: storage-vs-retrieval-strength\n\nRequired:\n- %da. A point.\n\n" % (n, n)
    return content.parse_key(text)


def has_back_bar(body):
    data = body if isinstance(body, bytes) else body.encode("utf-8")
    return (b"data-edu-back" in data or b"edu-back-bar" in data
            or "← Dashboard".encode("utf-8") in data)


class UnitParseTest(unittest.TestCase):
    def assert_invalid(self, raw):
        with self.assertRaises(content.ContentError) as caught:
            content.parse_unit(raw)
        self.assertTrue(caught.exception.problems)

    def assert_valid(self, raw):
        parsed = content.parse_unit(raw)
        self.assertIsInstance(parsed, dict)
        return parsed

    def test_valid_unit_with_all_step_kinds(self):
        unit = valid_unit()
        parsed = self.assert_valid(unit)
        self.assertEqual(parsed["schema"], 1)
        self.assertEqual(parsed["id"], "lesson-01")
        self.assertEqual(parsed["topic"], "how-learning-works")
        self.assertEqual(parsed["title"], "Retrieval beats rereading")
        self.assertEqual(parsed["minutes"], 12)
        kinds = [step["kind"] for step in parsed["steps"]]
        self.assertEqual(set(kinds), {"predict", "explain", "worked", "faded", "produce"})
        self.assertIs(find_step(parsed, "produce")["closed_book"], True)
        self.assertEqual(len(parsed["steps"]), len(unit["steps"]))

    def test_rejects_wrong_schema(self):
        for value in (2, 0, True, False, "1", 1.0, None):
            unit = valid_unit()
            unit["schema"] = value
            with self.subTest(schema=value):
                self.assert_invalid(unit)
        unit = valid_unit()
        del unit["schema"]
        self.assert_invalid(unit)

    def test_rejects_missing_or_empty_steps(self):
        for value in ([], "nope", {}, [None], [{"kind": "predict"}]):
            unit = valid_unit()
            unit["steps"] = value
            with self.subTest(steps=value):
                self.assert_invalid(unit)
        unit = valid_unit()
        del unit["steps"]
        self.assert_invalid(unit)

    def test_rejects_unknown_step_kind(self):
        unit = valid_unit()
        unit["steps"][0] = {"kind": "quiz", "prompt": "Why?", "reveal": "Because."}
        self.assert_invalid(unit)

    def test_rejects_missing_required_step_fields(self):
        mutations = [
            ("predict", "reveal"),
            ("predict", "prompt"),
            ("explain", "heading"),
            ("explain", "body"),
            ("worked", "prompt"),
            ("worked", "steps"),
            ("faded", "prompt"),
            ("faded", "ask"),
            ("faded", "check"),
            ("faded", "explain"),
            ("produce", "closed_book"),
        ]
        for kind, field in mutations:
            unit = valid_unit()
            del find_step(unit, kind)[field]
            with self.subTest(kind=kind, field=field):
                self.assert_invalid(unit)
        unit = valid_unit()
        del find_step(unit, "explain", visual="formula-explorer")["body"]
        self.assert_invalid(unit)
        unit = valid_unit()
        del find_step(unit, "explain", visual="diagram-svg")["heading"]
        self.assert_invalid(unit)
        unit = valid_unit()
        del find_step(unit, "explain", visual="code-trace")["body"]
        self.assert_invalid(unit)

    def test_rejects_invalid_formula_explorer(self):
        unit = valid_unit()
        params = find_step(unit, "explain", visual="formula-explorer")["visual"]["params"]
        params[0]["min"] = params[0]["max"]
        self.assert_invalid(unit)
        unit = valid_unit()
        params = find_step(unit, "explain", visual="formula-explorer")["visual"]["params"]
        params[1]["step"] = 0
        self.assert_invalid(unit)
        unit = valid_unit()
        params = find_step(unit, "explain", visual="formula-explorer")["visual"]["params"]
        params[0]["min"] = 5
        params[0]["max"] = 1
        self.assert_invalid(unit)

    def test_rejects_invalid_diagram_svg(self):
        for svg in ("<div>not an svg</div>", "", "  <svg></svg>"):
            unit = valid_unit()
            find_step(unit, "explain", visual="diagram-svg")["visual"]["svg"] = svg
            with self.subTest(svg=svg):
                self.assert_invalid(unit)

    def test_rejects_invalid_mcq_check(self):
        unit = valid_unit()
        check = find_step(unit, "faded", check="mcq")["check"]
        check["options"] = ["Only one"]
        check["answer"] = 0
        self.assert_invalid(unit)
        unit = valid_unit()
        check = find_step(unit, "faded", check="mcq")["check"]
        check["answer"] = 5
        self.assert_invalid(unit)
        unit = valid_unit()
        find_step(unit, "faded", check="mcq")["check"] = {"type": "mcq", "options": ["a", "b"]}
        self.assert_invalid(unit)

    def test_rejects_invalid_number_check(self):
        unit = valid_unit()
        find_step(unit, "faded", check="number")["check"]["value"] = True
        self.assert_invalid(unit)
        unit = valid_unit()
        find_step(unit, "faded", check="number")["check"]["tolerance"] = -1
        self.assert_invalid(unit)
        unit = valid_unit()
        find_step(unit, "faded", check="number")["check"]["value"] = "two"
        self.assert_invalid(unit)

    def test_rejects_invalid_short_text_check(self):
        for accept in ([], [""], "retrieval"):
            unit = valid_unit()
            find_step(unit, "faded", check="short-text")["check"]["accept"] = accept
            with self.subTest(accept=accept):
                self.assert_invalid(unit)

    def test_rejects_produce_that_is_not_closed_book(self):
        unit = valid_unit()
        find_step(unit, "produce")["closed_book"] = False
        self.assert_invalid(unit)
        unit = valid_unit()
        find_step(unit, "produce")["closed_book"] = "yes"
        self.assert_invalid(unit)

    def test_rejects_produce_without_questions_or_exercise(self):
        unit = valid_unit()
        produce = find_step(unit, "produce")
        produce.pop("questions", None)
        self.assert_invalid(unit)
        unit = valid_unit()
        produce = find_step(unit, "produce")
        produce["questions"] = []
        self.assert_invalid(unit)

    def test_rejects_bad_question_numbers(self):
        for numbers in ((1, 1), (2, 1), (1, 2, 2), (0, 1)):
            unit = valid_unit()
            find_step(unit, "produce")["questions"] = [
                {"n": n, "prompt": "Question %d" % n} for n in numbers
            ]
            with self.subTest(numbers=numbers):
                self.assert_invalid(unit)

    def test_accepts_produce_with_exercise_only(self):
        unit = valid_unit()
        produce = find_step(unit, "produce")
        produce.pop("questions", None)
        produce["exercise"] = "exercises/lesson-01"
        produce["closed_book"] = False
        parsed = self.assert_valid(unit)
        step = find_step(parsed, "produce")
        self.assertEqual(step["exercise"], "exercises/lesson-01")
        self.assertIs(step["closed_book"], False)

    def test_rejects_invalid_top_level_fields(self):
        for field, value in (("id", ""), ("id", "Bad_Id"), ("title", ""),
                             ("title", "x" * 201), ("minutes", 0), ("topic", "")):
            unit = valid_unit()
            unit[field] = value
            with self.subTest(field=field, value=value):
                self.assert_invalid(unit)


class UnitProblemsTest(unittest.TestCase):
    def setUp(self):
        self.unit = content.parse_unit(lesson_unit())
        self.graph = content.parse_graph(graph_raw())

    def test_matching_unit_has_no_problems(self):
        problems = content.unit_problems(self.unit, "how-learning-works", "lesson-01",
                                         self.graph, key_sections((1, 2, 3)))
        self.assertEqual(problems, [])

    def test_rejects_task_and_topic_mismatch(self):
        problems = content.unit_problems(self.unit, "how-learning-works", "other-task",
                                         None, None)
        self.assertTrue(problems)
        problems = content.unit_problems(self.unit, "other-topic", "lesson-01", None, None)
        self.assertTrue(problems)

    def test_rejects_unknown_skill(self):
        self.unit["skills"] = ["ghost-skill"]
        problems = content.unit_problems(self.unit, "how-learning-works", "lesson-01",
                                         self.graph, None)
        self.assertTrue(problems)

    def test_rejects_retired_skill(self):
        self.unit["skills"] = ["retired-skill"]
        graph = content.parse_graph(graph_raw(retired=True))
        problems = content.unit_problems(self.unit, "how-learning-works", "lesson-01",
                                         graph, None)
        self.assertTrue(problems)

    def test_rejects_produce_numbers_not_matching_key(self):
        problems = content.unit_problems(self.unit, "how-learning-works", "lesson-01",
                                         self.graph, key_sections((1, 2)))
        self.assertTrue(problems)
        problems = content.unit_problems(self.unit, "how-learning-works", "lesson-01",
                                         self.graph, key_sections((1, 2, 3, 4)))
        self.assertTrue(problems)

    def test_problems_are_strings(self):
        problems = content.unit_problems(content.parse_unit(valid_unit()), "wrong", "wrong",
                                         None, None)
        self.assertTrue(problems)
        for problem in problems:
            self.assertIsInstance(problem, str)
            self.assertTrue(problem)


class LoadUnitTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="edu4self-v2p3-unit-")
        self.addCleanup(shutil.rmtree, self.tmp, ignore_errors=True)
        self.root = os.path.join(self.tmp, "vault")
        os.makedirs(self.root)

    def test_loads_valid_file(self):
        rel = "how-learning-works/units/lesson-01.json"
        write_json(os.path.join(self.root, rel), lesson_unit())
        unit = content.load_unit(self.root, rel)
        self.assertEqual(unit["id"], "lesson-01")
        self.assertEqual(unit["topic"], "how-learning-works")
        self.assertTrue(unit["steps"])

    def test_rejects_traversal_absolute_and_system_paths(self):
        write_json(os.path.join(self.tmp, "outside.json"), lesson_unit())
        write_json(os.path.join(self.root, "_system", "unit.json"), lesson_unit())
        for rel in ("../outside.json", "/etc/passwd", "_system/unit.json",
                    "how-learning-works/../../outside.json"):
            with self.subTest(rel=rel):
                with self.assertRaises(content.ContentError):
                    content.load_unit(self.root, rel)

    def test_rejects_invalid_unit_content(self):
        rel = "how-learning-works/units/bad.json"
        unit = lesson_unit()
        unit["schema"] = 2
        write_json(os.path.join(self.root, rel), unit)
        with self.assertRaises(content.ContentError):
            content.load_unit(self.root, rel)
        write_text(os.path.join(self.root, rel), "{not json")
        with self.assertRaises(content.ContentError):
            content.load_unit(self.root, rel)


class TemplateUnitTest(unittest.TestCase):
    def unit_path(self):
        return os.path.join(TEMPLATE, "how-learning-works", "units", "hlw-lesson-01.json")

    def test_template_unit_parses_with_all_step_kinds(self):
        unit = content.parse_unit(read_json(self.unit_path()))
        self.assertEqual(unit["schema"], 1)
        self.assertEqual(unit["id"], "hlw-lesson-01")
        self.assertEqual(unit["topic"], "how-learning-works")
        kinds = [step["kind"] for step in unit["steps"]]
        self.assertEqual(set(kinds), {"predict", "explain", "worked", "faded", "produce"})
        produce = find_step(unit, "produce")
        self.assertIs(produce["closed_book"], True)
        self.assertEqual([q["n"] for q in produce["questions"]], [1, 2, 3])
        self.assertEqual(set(unit["skills"]), {
            "storage-vs-retrieval-strength",
            "rereading-familiarity",
            "plan-retrieval-practice",
        })

    def test_template_state_wires_unit_to_lesson(self):
        state = read_json(os.path.join(TEMPLATE, "_system", "state.json"))
        topic = next(item for item in state["topics"] if item.get("id") == "how-learning-works")
        task = next(item for item in topic["queue"] if item.get("id") == "hlw-lesson-01")
        self.assertEqual(task.get("unit"), "how-learning-works/units/hlw-lesson-01.json")
        self.assertTrue(task.get("href"))
        graph = content.parse_graph(read_json(os.path.join(TEMPLATE, "how-learning-works", "graph.json")))
        unit = content.parse_unit(read_json(self.unit_path()))
        keys = content.parse_key(read_text(os.path.join(
            TEMPLATE, "_system", "keys", "how-learning-works", "hlw-lesson-01.md")))
        self.assertEqual(content.unit_problems(unit, "how-learning-works", "hlw-lesson-01",
                                               graph, keys), [])

    def test_validate_state_rejects_broken_unit(self):
        tmp = tempfile.mkdtemp(prefix="edu4self-v2p3-validate-")
        self.addCleanup(shutil.rmtree, tmp, ignore_errors=True)
        root = os.path.join(tmp, "template")
        shutil.copytree(TEMPLATE, root)
        path = os.path.join(root, "how-learning-works", "units", "hlw-lesson-01.json")
        unit = read_json(path)
        unit["id"] = "some-other-task"
        write_json(path, unit)
        result = subprocess.run(
            [sys.executable, VALIDATE, root], stdin=subprocess.DEVNULL,
            stdout=subprocess.PIPE, stderr=subprocess.PIPE, encoding="utf-8", timeout=120,
        )
        self.assertNotEqual(result.returncode, 0, result.stdout + result.stderr)

    def test_validate_state_exits_zero_on_template(self):
        result = subprocess.run(
            [sys.executable, VALIDATE, TEMPLATE], stdin=subprocess.DEVNULL,
            stdout=subprocess.PIPE, stderr=subprocess.PIPE, encoding="utf-8", timeout=120,
        )
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)


def read_text(path):
    with open(path, encoding="utf-8") as fh:
        return fh.read()


class HttpCase(unittest.TestCase):
    @classmethod
    def boot(cls, prefix):
        cls.tmp = tempfile.mkdtemp(prefix=prefix)
        cls.addClassCleanup(shutil.rmtree, cls.tmp, ignore_errors=True)
        cls.port = free_port()
        cls.vault, cls.env = init_vault(cls.tmp, cls.port)
        cls.httpd = server.make_server(cls.vault, cls.port)
        cls.thread = threading.Thread(target=cls.httpd.serve_forever, daemon=True)
        cls.thread.start()
        cls.addClassCleanup(cls.thread.join, 5)
        cls.addClassCleanup(cls.httpd.server_close)
        cls.addClassCleanup(cls.httpd.shutdown)

    def request(self, method, path, body=None, headers=None):
        conn = http.client.HTTPConnection("127.0.0.1", self.port, timeout=30)
        hdrs = {"Host": "127.0.0.1:%d" % self.port}
        raw = None
        if body is not None:
            raw = json.dumps(body).encode("utf-8")
            hdrs["Content-Type"] = "application/json"
        if headers:
            hdrs.update(headers)
        conn.request(method, path, body=raw, headers=hdrs)
        resp = conn.getresponse()
        data = resp.read()
        status = resp.status
        conn.close()
        return status, data, resp

    def json_body(self, data):
        return json.loads(data.decode("utf-8"))

    def state_file(self):
        return os.path.join(self.vault, "_system", "state.json")

    def state(self):
        return read_json(self.state_file())

    def mutate_state(self, mutate):
        path = self.state_file()
        original = read_bytes(path)
        self.addCleanup(write_bytes, path, original)
        state = json.loads(original.decode("utf-8"))
        mutate(state)
        write_json(path, state)

    def replace_file(self, path, data):
        original = read_bytes(path)
        self.addCleanup(write_bytes, path, original)
        write_bytes(path, data)

    def topic(self, state, topic_id="how-learning-works"):
        return next(item for item in state["topics"] if item.get("id") == topic_id)

    def task(self, task_id):
        for topic in self.state()["topics"]:
            for task in topic["queue"]:
                if task.get("id") == task_id:
                    return task
        raise AssertionError("no task %s" % task_id)

    def enable_obsidian(self):
        code, data, _ = self.request("GET", "/api/config")
        self.assertEqual(code, 200, data)
        config = self.json_body(data)["config"]
        config["obsidian"]["enabled"] = True
        code, data, _ = self.request("POST", "/api/config", {"config": config})
        self.assertEqual(code, 200, data)
        self.addCleanup(self.request, "POST", "/api/config", {"reset": True})


class UnitRouteTest(HttpCase):
    @classmethod
    def setUpClass(cls):
        cls.boot("edu4self-v2p3-unit-route-")

    def test_missing_and_empty_task_are_400(self):
        for path in ("/api/unit", "/api/unit?task="):
            code, data, _ = self.request("GET", path)
            self.assertEqual(code, 400, (path, data))
            self.assertEqual(self.json_body(data).get("error"), "missing task")

    def test_unknown_task_is_404(self):
        code, data, _ = self.request("GET", "/api/unit?task=not-a-task")
        self.assertEqual(code, 404, data)
        self.assertEqual(self.json_body(data).get("error"), "task not found")

    def test_unit_task_returns_unit_mode(self):
        code, data, _ = self.request("GET", "/api/unit?task=hlw-lesson-01")
        self.assertEqual(code, 200, data)
        payload = self.json_body(data)
        self.assertEqual(payload.get("mode"), "unit")
        self.assertEqual(payload.get("topic"), "how-learning-works")
        self.assertEqual(payload.get("task"), "hlw-lesson-01")
        self.assertEqual(payload.get("kind"), "lesson")
        self.assertIs(payload.get("calculator"), False)
        self.assertIsNone(payload.get("exercise"))
        self.assertEqual(payload.get("submit"), self.task("hlw-lesson-01").get("submit"))
        unit = payload.get("unit")
        self.assertIsInstance(unit, dict)
        self.assertEqual(unit.get("schema"), 1)
        self.assertEqual(unit.get("id"), "hlw-lesson-01")
        self.assertEqual(unit.get("topic"), "how-learning-works")
        self.assertTrue(unit.get("steps"))

    def test_legacy_html_task_returns_embed_href(self):
        def add(state):
            self.topic(state)["queue"].append({
                "id": "legacy-html-01",
                "kind": "reading",
                "status": "todo",
                "label": "Reading 01",
                "title": "A legacy page",
                "why": "Because it is a page.",
                "effort": "5 min",
                "rules": "Rules live here.",
                "href": "/vault/how-learning-works/lessons/0001-retrieval-beats-rereading.html",
            })

        self.mutate_state(add)
        code, data, _ = self.request("GET", "/api/unit?task=legacy-html-01")
        self.assertEqual(code, 200, data)
        payload = self.json_body(data)
        self.assertEqual(payload.get("mode"), "legacy")
        self.assertEqual(payload.get("content_type"), "html")
        self.assertEqual(payload.get("topic"), "how-learning-works")
        self.assertEqual(payload.get("task"), "legacy-html-01")
        self.assertEqual(payload.get("kind"), "reading")
        self.assertEqual(payload.get("title"), "A legacy page")
        self.assertEqual(payload.get("label"), "Reading 01")
        self.assertEqual(payload.get("why"), "Because it is a page.")
        self.assertEqual(payload.get("effort"), "5 min")
        self.assertEqual(payload.get("rules"), "Rules live here.")
        href = "/vault/how-learning-works/lessons/0001-retrieval-beats-rereading.html"
        self.assertEqual(payload.get("href"), href)
        self.assertEqual(payload.get("embed_href"), href + "?embed=1")
        self.assertIsNone(payload.get("submit"))
        self.assertIsNone(payload.get("exercise"))
        self.assertIs(payload.get("calculator"), False)

    def test_legacy_markdown_task_returns_embed_href(self):
        code, data, _ = self.request("GET", "/api/unit?task=hlw-probe-01")
        self.assertEqual(code, 200, data)
        payload = self.json_body(data)
        self.assertEqual(payload.get("mode"), "legacy")
        self.assertEqual(payload.get("content_type"), "markdown")
        self.assertEqual(payload.get("topic"), "how-learning-works")
        self.assertEqual(payload.get("task"), "hlw-probe-01")
        self.assertEqual(payload.get("kind"), "probe")
        self.assertTrue(payload.get("href").endswith(".md"))
        self.assertTrue(payload.get("embed_href").endswith("embed=1"))
        self.assertEqual(payload.get("embed_href").split("embed=1")[0][-1], "?")
        self.assertIsInstance(payload.get("submit"), dict)

    def test_no_href_task_has_no_embed(self):
        code, data, _ = self.request("GET", "/api/unit?task=hlw-recall-01")
        self.assertEqual(code, 200, data)
        payload = self.json_body(data)
        self.assertEqual(payload.get("mode"), "legacy")
        self.assertEqual(payload.get("content_type"), "none")
        self.assertIsNone(payload.get("href"))
        self.assertIsNone(payload.get("embed_href"))
        self.assertEqual(payload.get("topic"), "how-learning-works")
        self.assertEqual(payload.get("kind"), "checkpoint")
        self.assertEqual(payload.get("title"), "Storage vs retrieval strength, cold")

    def test_malformed_unit_returns_422(self):
        rel = self.task("hlw-lesson-01")["unit"]
        path = os.path.join(self.vault, rel)
        self.replace_file(path, b"{not json")
        code, data, _ = self.request("GET", "/api/unit?task=hlw-lesson-01")
        self.assertEqual(code, 422, data)
        payload = self.json_body(data)
        self.assertEqual(payload.get("error"), "invalid unit")
        self.assertIsInstance(payload.get("reasons"), list)
        self.assertTrue(payload["reasons"])
        bad = lesson_unit()
        bad["schema"] = 2
        write_json(path, bad)
        code, data, _ = self.request("GET", "/api/unit?task=hlw-lesson-01")
        self.assertEqual(code, 422, data)
        payload = self.json_body(data)
        self.assertEqual(payload.get("error"), "invalid unit")
        self.assertTrue(payload.get("reasons"))


class DerivedGraphsTest(HttpCase):
    @classmethod
    def setUpClass(cls):
        cls.boot("edu4self-v2p3-graphs-")

    def test_linked_topic_lists_regions_and_skills(self):
        code, data, _ = self.request("GET", "/api/state")
        self.assertEqual(code, 200, data)
        derived = self.json_body(data)["derived"]
        graphs = derived.get("graphs")
        self.assertIsInstance(graphs, dict)
        self.assertIn("how-learning-works", graphs)
        graph = graphs["how-learning-works"]
        self.assertIsInstance(graph.get("regions"), list)
        codes = {region.get("code") for region in graph["regions"]}
        self.assertEqual(codes, {"A", "B"})
        for region in graph["regions"]:
            self.assertIsInstance(region.get("code"), str)
            self.assertIsInstance(region.get("name"), str)
        skills = graph.get("skills")
        self.assertIsInstance(skills, dict)
        self.assertTrue({
            "storage-vs-retrieval-strength",
            "rereading-familiarity",
            "plan-retrieval-practice",
        } <= set(skills))
        skill = skills["storage-vs-retrieval-strength"]
        self.assertEqual(skill.get("id"), "storage-vs-retrieval-strength")
        self.assertIsInstance(skill.get("name"), str)
        self.assertIsInstance(skill.get("can"), str)
        self.assertEqual(skill.get("region"), "A")
        self.assertIsInstance(skill.get("requires"), list)
        self.assertIs(skill.get("retired"), False)

    def test_skill_tasks_link_template_lesson(self):
        code, data, _ = self.request("GET", "/api/state")
        self.assertEqual(code, 200, data)
        graph = self.json_body(data)["derived"]["graphs"]["how-learning-works"]
        self.assertEqual(graph.get("skill_tasks"), {
            "storage-vs-retrieval-strength": ["hlw-lesson-01"],
            "rereading-familiarity": ["hlw-lesson-01"],
            "plan-retrieval-practice": ["hlw-lesson-01"],
        })
        self.assertGreaterEqual(graph.get("linked_task_count"), 1)

    def test_graph_without_links_is_zero_and_noted(self):
        topic_dir = os.path.join(self.vault, "orphan-topic")
        write_text(os.path.join(topic_dir, "reading.md"), "# Reading\n")
        write_json(os.path.join(topic_dir, "graph.json"), {
            "schema": 1,
            "topic": "orphan-topic",
            "version": 1,
            "regions": [{"code": "A", "name": "Orphan region"}],
            "skills": [{"id": "orphan-skill", "name": "Orphan skill", "region": "A",
                        "can": "Nothing yet.", "requires": []}],
        })

        def add(state):
            state["topics"].append({
                "id": "orphan-topic",
                "title": "Orphan",
                "tagline": "Graph without links.",
                "path": "orphan-topic",
                "color": "#334455",
                "phase": "Example",
                "block": "lessons",
                "milestones": [],
                "queue": [{
                    "id": "orphan-reading-01",
                    "kind": "reading",
                    "status": "todo",
                    "label": "Reading",
                    "title": "An orphan reading",
                    "href": "/vault/orphan-topic/reading.md",
                }],
            })

        self.mutate_state(add)
        code, data, _ = self.request("GET", "/api/state")
        self.assertEqual(code, 200, data)
        graph = self.json_body(data)["derived"]["graphs"]["orphan-topic"]
        self.assertEqual(graph.get("linked_task_count"), 0)
        self.assertEqual(graph.get("skill_tasks"), {})
        result = subprocess.run(
            [sys.executable, VALIDATE, self.vault], stdin=subprocess.DEVNULL,
            stdout=subprocess.PIPE, stderr=subprocess.PIPE, encoding="utf-8", timeout=120,
        )
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertIn("graph.json exists but 0 of 1 tasks link to its skills", result.stdout)

    def test_unlinked_topic_is_absent_and_reported(self):
        os.makedirs(os.path.join(self.vault, "isolated-topic"), exist_ok=True)

        def add(state):
            state["topics"].append({
                "id": "isolated-topic",
                "title": "Isolated",
                "tagline": "No graph here.",
                "path": "isolated-topic",
                "color": "#224466",
                "phase": "Example",
                "block": "lessons",
                "milestones": [],
                "queue": [],
            })

        self.mutate_state(add)
        code, data, _ = self.request("GET", "/api/state")
        self.assertEqual(code, 200, data)
        derived = self.json_body(data)["derived"]
        self.assertNotIn("isolated-topic", derived.get("graphs", {}))
        self.assertIn("how-learning-works", derived.get("graphs", {}))
        unlinked = derived["progress"]["unlinked"]
        self.assertTrue(unlinked)
        self.assertTrue(any("isolated-topic" in str(entry) for entry in unlinked))
        self.assertFalse(any("how-learning-works" in str(entry) for entry in unlinked))


class VaultEmbedTest(HttpCase):
    @classmethod
    def setUpClass(cls):
        cls.boot("edu4self-v2p3-embed-")

    def test_html_embed_omits_back_bar_but_keeps_sandbox(self):
        path = "/vault/how-learning-works/lessons/0001-retrieval-beats-rereading.html?embed=1"
        code, data, resp = self.request("GET", path)
        self.assertEqual(code, 200, data)
        self.assertIn("sandbox", resp.getheader("Content-Security-Policy") or "")
        self.assertFalse(has_back_bar(data))
        self.assertNotIn(b"data-edu-back", data)

    def test_html_without_embed_has_back_bar(self):
        path = "/vault/how-learning-works/lessons/0001-retrieval-beats-rereading.html"
        code, data, resp = self.request("GET", path)
        self.assertEqual(code, 200, data)
        self.assertIn("sandbox", resp.getheader("Content-Security-Policy") or "")
        self.assertTrue(has_back_bar(data))

    def test_markdown_embed_renders_without_obsidian_redirect(self):
        self.enable_obsidian()
        path = "/vault/how-learning-works/probes/0001-how-you-study-now.md?embed=1"
        code, data, resp = self.request("GET", path)
        self.assertEqual(code, 200, data)
        self.assertIn("sandbox", resp.getheader("Content-Security-Policy") or "")
        self.assertTrue((resp.getheader("Content-Type") or "").startswith("text/html"))
        lowered = data.lower()
        self.assertIn(b"<html", lowered)
        self.assertNotIn(b"obsidian://", lowered)
        self.assertFalse(has_back_bar(data))


class StaticServingTest(HttpCase):
    @classmethod
    def setUpClass(cls):
        cls.boot("edu4self-v2p3-static-")

    def test_root_serves_index_html(self):
        code, data, _ = self.request("GET", "/")
        self.assertEqual(code, 200, data)
        self.assertEqual(data, read_bytes(os.path.join(STATIC, "index.html")))

    def test_static_asset_served_with_type(self):
        code, data, resp = self.request("GET", "/favicon.svg")
        self.assertEqual(code, 200, data)
        self.assertEqual(data, read_bytes(os.path.join(STATIC, "favicon.svg")))
        self.assertIn("svg", resp.getheader("Content-Type") or "")

    def test_path_traversal_returns_404(self):
        for path in ("/../app/server.py", "/assets/../../etc/passwd"):
            with self.subTest(path=path):
                code, data, _ = self.request("GET", path)
                self.assertEqual(code, 404, (path, data[:200]))

    def test_unknown_api_route_returns_json_404(self):
        code, data, resp = self.request("GET", "/api/does-not-exist")
        self.assertEqual(code, 404, data)
        self.assertIn("application/json", resp.getheader("Content-Type") or "")
        payload = self.json_body(data)
        self.assertIsInstance(payload, dict)
        self.assertIn("error", payload)

    def test_editing_unit_changes_stamp(self):
        rel = self.task("hlw-lesson-01")["unit"]
        path = os.path.join(self.vault, rel)
        self.assertTrue(os.path.isfile(path), path)
        code, data, _ = self.request("GET", "/api/stamp")
        self.assertEqual(code, 200, data)
        before = self.json_body(data)["stamp"]
        code, data, _ = self.request("GET", "/api/stamp")
        self.assertEqual(self.json_body(data)["stamp"], before)
        unit = read_json(path)
        unit["title"] = unit["title"] + " (revised for the stamp test)"
        self.replace_file(path, json.dumps(unit, indent=1).encode("utf-8"))
        code, data, _ = self.request("GET", "/api/stamp")
        self.assertEqual(code, 200, data)
        self.assertNotEqual(self.json_body(data)["stamp"], before)


if __name__ == "__main__":
    unittest.main()
