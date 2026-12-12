"""Spec tests for step-by-step traces (notes/agent-chain-2026-12/next-ideas/SPEC-trace.md, v2).

The feature is not in this checkout yet: these tests describe what the spec asks for and fail
until app/step_trace.py, vault_pages.with_traces, the gate and grader hooks, docs/TRACES.md and
the renderer exist. Nothing here inspects the authoring prototypes.

Fixtures live in tests/fixtures/step_trace: four valid ops traces and one invalid trace per rule.
"""
import glob
import html.parser
import json
import os
import re
import shutil
import socket
import subprocess
import sys
import tempfile
import threading
import time
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
ENGINE = os.path.dirname(HERE)
APP = os.path.join(ENGINE, "app")
CLI = os.path.join(ENGINE, "edu4self")
FIXTURES = os.path.join(HERE, "fixtures", "step_trace")
DOCS_TRACES = os.path.join(ENGINE, "docs", "TRACES.md")
PLUGIN_TRACES = os.path.join(ENGINE, "plugin", "skills", "write-lesson", "TRACES.md")
sys.path.insert(0, APP)
sys.path.insert(0, HERE)

import server  # noqa: E402
import vault_pages  # noqa: E402
from test_server import make_vault  # noqa: E402

try:  # the module arrives with the feature; its absence is a spec failure, not a collection error
    import step_trace  # noqa: E402
except Exception:  # pragma: no cover - this is the pre-implementation state
    step_trace = None

VALID_FIXTURES = [
    "valid_kv_cache.json",
    "valid_bfs_chain.json",
    "valid_causal_mask.json",
    "valid_call_stack.json",
]


# ---------------------------------------------------------------- helpers

def load_fixture(name):
    with open(os.path.join(FIXTURES, name), encoding="utf-8") as fh:
        return json.load(fh)


def fixture_names(pattern):
    return sorted(os.path.basename(p) for p in glob.glob(os.path.join(FIXTURES, pattern)))


def compiled_steps(result):
    """compile_ops may return the snapshot dict or its step list; the spec leaves that open."""
    if isinstance(result, dict):
        steps = result.get("steps")
    else:
        steps = result
    assert isinstance(steps, list), "compile_ops must return snapshots with a steps list, got %r" % (type(result),)
    return steps


def json_script(trace, escape_lt=False):
    text = json.dumps(trace, ensure_ascii=False, allow_nan=True)
    return text.replace("<", "\\u003c") if escape_lt else text


def figure_scripts(*texts):
    return "".join(
        '<figure class="step-trace"><script type="application/json">%s</script></figure>' % text
        for text in texts
    )


def html_page(body, title="Trace demo"):
    return (
        '<!doctype html><html><head><meta charset="utf-8"><title>%s</title></head>'
        "<body><h1>%s</h1>%s</body></html>" % (title, title, body)
    ).encode("utf-8")


class ScriptCollector(html.parser.HTMLParser):
    def __init__(self):
        super().__init__(convert_charrefs=False)
        self.scripts = []
        self._open = False
        self._attrs = {}
        self._buf = []

    def handle_starttag(self, tag, attrs):
        if tag == "script":
            self._open = True
            self._attrs = dict(attrs)
            self._buf = []

    def handle_endtag(self, tag):
        if tag == "script" and self._open:
            self.scripts.append((self._attrs, "".join(self._buf)))
            self._open = False
            self._buf = []
            self._attrs = {}

    def handle_data(self, data):
        if self._open:
            self._buf.append(data)


def application_json_scripts(page_text):
    parser = ScriptCollector()
    parser.feed(page_text)
    return [text for attrs, text in parser.scripts
            if (attrs.get("type") or "").lower() == "application/json"]


def free_port():
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        return sock.getsockname()[1]


def get(port, path):
    import http.client
    conn = http.client.HTTPConnection("127.0.0.1", port, timeout=5)
    conn.request("GET", path, headers={"Host": "127.0.0.1:%d" % port})
    response = conn.getresponse()
    body = response.read()
    headers = dict(response.getheaders())
    status = response.status
    conn.close()
    return status, body, headers


def run_cli(args, env):
    return subprocess.run([sys.executable, CLI] + list(args), env=env, stdin=subprocess.DEVNULL,
                          stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, timeout=120)


def write_bytes(path, data):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "wb") as fh:
        fh.write(data)


def write_text(path, text):
    write_bytes(path, text.encode("utf-8"))


def add_task(vault, task):
    state_path = os.path.join(vault, "_system", "state.json")
    with open(state_path, encoding="utf-8") as fh:
        state = json.load(fh)
    state["topics"][0]["queue"].append(task)
    with open(state_path, "w", encoding="utf-8") as fh:
        json.dump(state, fh, indent=1)


def find_task(vault, task_id):
    with open(os.path.join(vault, "_system", "state.json"), encoding="utf-8") as fh:
        state = json.load(fh)
    for topic in state["topics"]:
        for task in topic.get("queue") or []:
            if task.get("id") == task_id:
                return task
    raise AssertionError("no task %s" % task_id)


def read_config(vault):
    with open(os.path.join(vault, "_system", "config.json"), encoding="utf-8") as fh:
        return json.load(fh)


def require_step_trace(testcase):
    testcase.assertIsNotNone(step_trace, "app/step_trace.py is missing")
    for name in ("validate", "compile_ops", "page_traces"):
        testcase.assertTrue(callable(getattr(step_trace, name, None)),
                            "app/step_trace.py needs a callable %s" % name)


def require_with_traces(testcase):
    fn = getattr(vault_pages, "with_traces", None)
    testcase.assertTrue(callable(fn), "vault_pages.with_traces is missing")
    return fn


# ---------------------------------------------------------------- validate and compile

class FixtureValidationTest(unittest.TestCase):
    def test_the_four_valid_ops_fixtures_validate_clean(self):
        require_step_trace(self)
        present = fixture_names("valid_*.json")
        self.assertEqual(sorted(present), sorted(VALID_FIXTURES), "expected exactly the four ops fixtures")
        for name in VALID_FIXTURES:
            with self.subTest(fixture=name):
                problems = step_trace.validate(load_fixture(name))
                self.assertEqual(problems, [], "%s should be valid, got %r" % (name, problems))

    def test_each_invalid_fixture_reports_at_least_one_problem(self):
        require_step_trace(self)
        names = fixture_names("invalid_*.json")
        self.assertGreaterEqual(len(names), 15, "the spec asks for at least 15 bad fixtures")
        for name in names:
            with self.subTest(fixture=name):
                problems = step_trace.validate(load_fixture(name))
                self.assertTrue(problems, "%s must be rejected" % name)
                self.assertTrue(all(isinstance(p, str) and p.strip() for p in problems),
                                "%s produced non-string or empty problems: %r" % (name, problems))

    def test_compile_ops_makes_snapshots_with_state_and_mapped_moves(self):
        require_step_trace(self)
        for name in VALID_FIXTURES:
            with self.subTest(fixture=name):
                trace = load_fixture(name)
                steps = compiled_steps(step_trace.compile_ops(trace))
                self.assertEqual(len(steps), len(trace["steps"]))
                self.assertEqual(steps[0]["state"], trace["start"], "step 0's state is start")
                self.assertEqual(steps[0]["moves"], [])
                for index, (snapshot, source) in enumerate(zip(steps, trace["steps"])):
                    self.assertIn("state", snapshot, "step %d has no state" % index)
                    self.assertIn("note", snapshot)
                    self.assertEqual(snapshot["note"], source["note"])
                    self.assertEqual(len(snapshot.get("moves") or []), len(source.get("ops") or []))
                    for move, op in zip(snapshot.get("moves") or [], source.get("ops") or []):
                        self.assertEqual(move["kind"], op["op"])
                        self.assertIn("from", move, "compiled moves carry from, null when absent")
                        self.assertEqual(move["from"], op.get("from"))
                        self.assertEqual(move.get("to"), op.get("to"))
                        self.assertNotIn("value", move, "compiled moves drop the new value")

    def test_compiled_states_compute_the_kv_cache(self):
        require_step_trace(self)
        trace = load_fixture("valid_kv_cache.json")
        steps = compiled_steps(step_trace.compile_ops(trace))
        self.assertEqual(steps[1]["state"]["out"], "attention")
        after_join = steps[2]["state"]
        self.assertEqual(after_join["cacheK"], ["k1", "k2", "k3", "k4"])
        self.assertEqual(after_join["cacheV"], ["v1", "v2", "v3", "v4"])
        self.assertEqual(after_join["new"], [None, None, None])

    def test_compiled_bfs_step_copies_after_the_move_into_cur(self):
        require_step_trace(self)
        trace = load_fixture("valid_bfs_chain.json")
        steps = compiled_steps(step_trace.compile_ops(trace))
        chained = steps[2]["state"]
        self.assertEqual(chained["cur"], "B", "the move into cur lands")
        self.assertEqual(chained["out"], ["B", None, None, None], "the copy out of cur lands too")
        self.assertEqual(chained["queue"], [None, None, "C", None])

    def test_a_row_ref_new_touches_only_its_row(self):
        require_step_trace(self)
        trace = load_fixture("valid_causal_mask.json")
        steps = compiled_steps(step_trace.compile_ops(trace))
        self.assertEqual(steps[1]["state"]["mask"], [[1, 0, 0], [0, 0, 0], [0, 0, 0]])
        self.assertEqual(steps[3]["state"]["mask"], [[1, 0, 0], [1, 1, 0], [1, 1, 1]])

    def test_compiled_call_stack_returns_to_main(self):
        require_step_trace(self)
        trace = load_fixture("valid_call_stack.json")
        steps = compiled_steps(step_trace.compile_ops(trace))
        self.assertEqual(steps[1]["state"]["stack"], ["main", "read", None, None])
        self.assertEqual(steps[2]["state"]["stack"], ["main", "read", "parse", None])
        self.assertEqual(steps[3]["state"]["stack"], ["main", None, None, None])


# ---------------------------------------------------------------- page_traces

class PageTracesTest(unittest.TestCase):
    def setUp(self):
        require_step_trace(self)
        self.trace = load_fixture("valid_kv_cache.json")
        self.other = load_fixture("valid_call_stack.json")

    def test_finds_figures_in_order_and_reports_script_offsets(self):
        page = html_page(figure_scripts(json_script(self.trace), json_script(self.other)))
        found = step_trace.page_traces(page.decode("utf-8"))
        self.assertEqual(len(found), 2)
        self.assertEqual([entry[0] for entry in found], [0, 1])
        for index, start, end, trace, problems in found:
            self.assertEqual(problems, [])
            self.assertIsNotNone(trace)
            parsed = json.loads(page.decode("utf-8")[start:end])
            self.assertEqual(parsed["title"], trace["title"],
                             "offsets %d must slice the raw script text" % index)

    def test_a_figure_needs_step_trace_in_its_class_list(self):
        decorated = load_fixture("valid_kv_cache.json")
        page = (
            '<html><body><ol class="trace"><li>Numbered steps</li></ol>'
            '<figure class="wide lesson step-trace"><script type="application/json">%s</script></figure>'
            '<figure class="trace-figure"><script type="application/json">%s</script></figure>'
            "</body></html>" % (json_script(decorated), json_script(self.other))
        )
        found = step_trace.page_traces(page)
        self.assertEqual(len(found), 1, "only class lists holding step-trace count")
        self.assertEqual(found[0][3]["title"], decorated["title"])

    def test_a_nested_trace_figure_is_ignored(self):
        page = (
            '<figure class="step-trace"><script type="application/json">%s</script>'
            '<figure class="step-trace"><script type="application/json">%s</script></figure>'
            "</figure>" % (json_script(self.trace), json_script(self.other))
        )
        found = step_trace.page_traces(page)
        self.assertEqual(len(found), 1, "a figure nested in another trace figure is ignored")
        self.assertEqual(found[0][3]["title"], self.trace["title"])

    def test_a_json_parse_error_is_a_problem(self):
        page = html_page(figure_scripts('{"schema": "trace/1", '))
        found = step_trace.page_traces(page.decode("utf-8"))
        self.assertEqual(len(found), 1)
        _index, _start, _end, trace, problems = found[0]
        self.assertIsNone(trace)
        self.assertTrue(problems, "broken JSON must be reported")

    def test_nan_is_a_problem(self):
        broken = (
            '{"schema":"trace/1","title":"NaN","structures":[{"id":"a","label":"A","kind":"value"}],'
            '"start":{"a":NaN},"steps":[{"note":"one","ops":[]},{"note":"two","ops":[]}]}'
        )
        page = html_page(figure_scripts(broken))
        found = step_trace.page_traces(page.decode("utf-8"))
        self.assertTrue(found[0][4], "NaN is accepted by json.loads and must still be a problem")

    def test_script_text_keeps_entities_raw(self):
        trace = load_fixture("valid_call_stack.json")
        trace["steps"][1]["note"] = "a &amp; b"
        page = html_page(figure_scripts(json_script(trace)))
        found = step_trace.page_traces(page.decode("utf-8"))
        self.assertEqual(found[0][3]["steps"][1]["note"], "a &amp; b",
                         "page_traces takes the script text without unescaping entities")


# ---------------------------------------------------------------- with_traces

class WithTracesTest(unittest.TestCase):
    def setUp(self):
        require_step_trace(self)
        self.with_traces = require_with_traces(self)
        self.trace = load_fixture("valid_kv_cache.json")
        self.broken = load_fixture("invalid_move_from_empty.json")

    def test_a_page_without_a_trace_figure_is_byte_identical(self):
        raw = (
            b'<!doctype html><html><head><title>Steps</title></head><body>'
            b'<ol class="trace"><li>One</li><li>Two</li></ol></body></html>'
        )
        self.assertEqual(self.with_traces(raw), raw,
                         "with_traces must change nothing when no step-trace figure exists")

    def test_injects_the_renderer_once_and_compiles_each_figure(self):
        raw = html_page(figure_scripts(json_script(self.trace), json_script(self.broken)))
        out = self.with_traces(raw)
        text = out.decode("utf-8")
        self.assertEqual(out.count(b"<script data-edu-step-trace"), 1)
        self.assertEqual(out.count(b"<style data-edu-step-trace"), 1)
        self.assertLess(text.index("data-edu-step-trace"), text.lower().index("</head>"),
                        "the renderer is injected before </head>")

        parsed = [json.loads(script) for script in application_json_scripts(text)]
        self.assertEqual(len(parsed), 2)
        snapshots = [item for item in parsed if isinstance(item, dict) and "steps" in item]
        errors = [item for item in parsed if isinstance(item, dict) and "error" in item]
        self.assertEqual(len(snapshots), 1, "the valid figure holds compiled snapshots")
        self.assertEqual(len(errors), 1, "the broken figure holds an error object")
        self.assertTrue(snapshots[0]["steps"], "compiled snapshots keep the steps")
        for step in snapshots[0]["steps"]:
            self.assertIn("state", step, "compiled steps carry state")
            self.assertNotIn("ops", step)
        self.assertTrue(errors[0]["error"], "the error holds the problems")

    def test_escaping_keeps_the_script_open_until_its_tag(self):
        note = "A note with </script><!-- inside."
        trace = {
            "schema": "trace/1",
            "title": "Escaping",
            "structures": [{"id": "a", "label": "Slots", "kind": "slots", "size": 2}],
            "start": {"a": [None, None]},
            "steps": [
                {"note": "First.", "ops": []},
                {"note": note, "ops": [{"op": "new", "to": "a[0]", "value": "x"}]},
            ],
        }
        raw = html_page(figure_scripts(json_script(trace, escape_lt=True)))
        out = self.with_traces(raw)
        self.assertNotIn(b"</script><!--", out, "the note must not end the script")
        self.assertEqual(out.count(b"</script>"), 2, "one trace script and one renderer script")
        scripts = [json.loads(script) for script in application_json_scripts(out.decode("utf-8"))]
        snapshots = next(item for item in scripts if isinstance(item, dict) and "steps" in item)
        self.assertEqual(snapshots["steps"][1]["note"], note,
                         "the note parses back as the characters it holds")


# ---------------------------------------------------------------- serving through the real server

class ServingTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.mkdtemp(prefix="edu4self-step-trace-")
        cls.vault, cls.env = make_vault(cls.tmp)
        cls.lesson_dir = os.path.join(cls.vault, "how-learning-works", "lessons")

        valid = load_fixture("valid_bfs_chain.json")
        broken = load_fixture("invalid_move_from_empty.json")
        cls.two_figures = html_page(figure_scripts(json_script(valid), json_script(broken)))
        write_bytes(os.path.join(cls.lesson_dir, "two-figures.html"), cls.two_figures)

        cls.plain = (
            b'<!doctype html><html><head><title>Numbered</title></head><body>'
            b'<ol class="trace"><li>First</li><li>Second</li></ol></body></html>'
        )
        write_bytes(os.path.join(cls.lesson_dir, "plain-steps.html"), cls.plain)

        note = "A note with </script><!-- inside."
        escape = {
            "schema": "trace/1",
            "title": "Escaping",
            "structures": [{"id": "a", "label": "Slots", "kind": "slots", "size": 2}],
            "start": {"a": [None, None]},
            "steps": [
                {"note": "First.", "ops": []},
                {"note": note, "ops": [{"op": "new", "to": "a[0]", "value": "x"}]},
            ],
        }
        cls.escape_note = note
        cls.escape_page = html_page(figure_scripts(json_script(escape, escape_lt=True)))
        write_bytes(os.path.join(cls.lesson_dir, "escaping.html"), cls.escape_page)

        cls.port = free_port()
        cls.httpd = server.make_server(cls.vault, cls.port)
        threading.Thread(target=cls.httpd.serve_forever, daemon=True).start()

    @classmethod
    def tearDownClass(cls):
        cls.httpd.shutdown()
        cls.httpd.server_close()
        shutil.rmtree(cls.tmp, ignore_errors=True)

    def test_the_page_with_a_valid_and_a_broken_figure_serves_both(self):
        status, body, headers = get(self.port, "/vault/how-learning-works/lessons/two-figures.html")
        self.assertEqual(status, 200)
        self.assertIn("sandbox", headers.get("Content-Security-Policy", ""))
        self.assertEqual(body.count(b"<script data-edu-step-trace"), 1, "the renderer is injected once")
        self.assertEqual(body.count(b"<style data-edu-step-trace"), 1)
        parsed = [json.loads(script) for script in application_json_scripts(body.decode("utf-8"))]
        self.assertEqual(len(parsed), 2)
        snapshots = [item for item in parsed if isinstance(item, dict) and "steps" in item]
        errors = [item for item in parsed if isinstance(item, dict) and "error" in item]
        self.assertEqual(len(snapshots), 1)
        self.assertEqual(len(errors), 1)
        self.assertTrue(snapshots[0]["steps"])
        for step in snapshots[0]["steps"]:
            self.assertIn("state", step)
        self.assertTrue(errors[0]["error"])

    def test_a_page_without_traces_is_unchanged_apart_from_the_quiz_shuffle(self):
        status, body, _headers = get(self.port, "/vault/how-learning-works/lessons/plain-steps.html")
        self.assertEqual(status, 200)
        self.assertEqual(body, vault_pages.with_quiz_shuffle(self.plain),
                         "a page with only <ol class=\"trace\"> must be served as before")

    def test_a_note_holding_a_script_end_is_escaped_on_the_served_page(self):
        status, body, _headers = get(self.port, "/vault/how-learning-works/lessons/escaping.html")
        self.assertEqual(status, 200)
        self.assertNotIn(b"</script><!--", body)
        self.assertEqual(body.count(b"</script>"), 3,
                         "the trace script, the renderer and the quiz shuffle each close once")
        parsed = [json.loads(script) for script in application_json_scripts(body.decode("utf-8"))]
        snapshots = next(item for item in parsed if isinstance(item, dict) and "steps" in item)
        self.assertEqual(snapshots["steps"][1]["note"], self.escape_note)


# ---------------------------------------------------------------- edu4self check

class CheckCliTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="edu4self-step-trace-check-")
        self.vault, self.env = make_vault(self.tmp)
        self.href = "/vault/how-learning-works/lessons/trace-demo.html"
        self.page = os.path.join(self.vault, "how-learning-works", "lessons", "trace-demo.html")
        add_task(self.vault, {
            "id": "trace-demo", "kind": "lesson", "status": "todo",
            "label": "Trace demo", "title": "Trace demo", "href": self.href,
        })

    def tearDown(self):
        shutil.rmtree(self.tmp, ignore_errors=True)

    def check(self):
        result = run_cli(["check", "--vault", self.vault], self.env)
        return result.returncode, (result.stdout or "") + (result.stderr or "")

    def test_check_names_the_task_and_trace_number_then_passes_when_fixed(self):
        broken = load_fixture("invalid_move_from_empty.json")
        write_bytes(self.page, html_page(figure_scripts(json_script(broken))))
        code, output = self.check()
        self.assertEqual(code, 1, "a broken trace must fail the check:\n" + output)
        self.assertIn("trace-demo", output, "the error names the task")
        self.assertRegex(output, r"trace\s+1\b", "the error names the trace number")

        valid = load_fixture("valid_bfs_chain.json")
        write_bytes(self.page, html_page(figure_scripts(json_script(valid))))
        code, output = self.check()
        self.assertEqual(code, 0, "a fixed trace passes the check:\n" + output)


# ---------------------------------------------------------------- the gate and its text

class GateTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="edu4self-step-trace-gate-")
        self.vault, self.env = make_vault(self.tmp)
        self.href = "/vault/how-learning-works/lessons/trace-gate.html"
        self.page = os.path.join(self.vault, "how-learning-works", "lessons", "trace-gate.html")
        add_task(self.vault, {
            "id": "trace-gate", "kind": "lesson", "status": "todo",
            "label": "Trace gate", "title": "Trace gate", "href": self.href,
        })
        self.task = find_task(self.vault, "trace-gate")
        self.cfg = read_config(self.vault)

    def tearDown(self):
        shutil.rmtree(self.tmp, ignore_errors=True)

    def test_step_trace_check_reports_a_broken_page_and_clears_a_fixed_one(self):
        import gate
        self.assertTrue(callable(getattr(gate, "step_trace_check", None)),
                        "gate.step_trace_check is missing")
        write_bytes(self.page, html_page(figure_scripts(
            json_script(load_fixture("invalid_move_from_empty.json")))))
        result = gate.step_trace_check(self.vault, self.task)
        self.assertIsInstance(result, dict)
        self.assertTrue(result.get("problems"), "a broken trace is a gate problem")

        write_bytes(self.page, html_page(figure_scripts(
            json_script(load_fixture("valid_bfs_chain.json")))))
        self.assertEqual(gate.step_trace_check(self.vault, self.task).get("problems"), [])

    def test_gate_task_fails_with_the_trace_problem(self):
        import gate
        self.assertTrue(callable(getattr(gate, "step_trace_check", None)),
                        "gate.step_trace_check is missing")
        write_bytes(self.page, html_page(figure_scripts(
            json_script(load_fixture("invalid_move_from_empty.json")))))
        trace_problems = gate.step_trace_check(self.vault, self.task)["problems"]
        calls = []

        def complete(prompt, schema):
            calls.append((prompt, schema))
            return {"sections": []}, {"agent": "fake", "model": "fake-fast", "session": "fake"}

        record = gate.gate_task(self.vault, "trace-gate", self.cfg, complete=complete)
        self.assertEqual(record["status"], "fail", record)
        for problem in trace_problems:
            self.assertIn(problem, record["problems"])

    def test_html_text_carries_the_title_each_note_and_the_predict_question(self):
        import gate
        trace = load_fixture("valid_call_stack.json")
        page = html_page(figure_scripts(json_script(trace))).decode("utf-8")
        text = gate._html_text(page)
        self.assertIn(trace["title"], text)
        for step in trace["steps"]:
            self.assertIn(step["note"], text)
        for step in trace["steps"]:
            predict = step.get("predict")
            if predict:
                self.assertIn(predict["ask"], text)
        self.assertNotIn('"schema"', text, "the raw trace JSON must not survive")


# ---------------------------------------------------------------- what the grader reads

class GraderLessonTextTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="edu4self-step-trace-grader-")
        self.vault, self.env = make_vault(self.tmp)
        self.trace = load_fixture("valid_bfs_chain.json")
        self.page = os.path.join(self.vault, "how-learning-works", "lessons", "trace-text.html")
        write_bytes(self.page, html_page(figure_scripts(json_script(self.trace))))
        self.unit_rel = "how-learning-works/units/trace-unit.json"
        write_text(os.path.join(self.vault, *self.unit_rel.split("/")), json.dumps({
            "schema": 1,
            "id": "trace-unit",
            "topic": "how-learning-works",
            "title": "Tracing a queue",
            "steps": [{"kind": "explain", "heading": "Queues",
                       "body": "A queue serves its front first."}],
        }))

    def tearDown(self):
        shutil.rmtree(self.tmp, ignore_errors=True)

    def test_a_unit_task_gets_its_unit_text_and_the_trace_text(self):
        import grader
        task = {"id": "trace-unit", "kind": "lesson", "status": "todo",
                "unit": self.unit_rel, "href": "/vault/how-learning-works/lessons/trace-text.html"}
        text = grader._lesson_text(self.vault, task)
        self.assertIn("A queue serves its front first.", text)
        for step in self.trace["steps"]:
            self.assertIn(step["note"], text)
        predict = next(step["predict"] for step in self.trace["steps"] if step.get("predict"))
        self.assertIn(predict["ask"], text)

    def test_an_href_only_task_also_gets_the_trace_text(self):
        import grader
        task = {"id": "trace-text", "kind": "lesson", "status": "todo",
                "href": "/vault/how-learning-works/lessons/trace-text.html"}
        text = grader._lesson_text(self.vault, task)
        for step in self.trace["steps"]:
            self.assertIn(step["note"], text)


# ---------------------------------------------------------------- gate reruns

class TouchedTasksTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="edu4self-step-trace-touched-")
        self.vault, self.env = make_vault(self.tmp)
        self.lesson_dir = os.path.join(self.vault, "how-learning-works", "lessons")
        add_task(self.vault, {
            "id": "touch-me", "kind": "lesson", "status": "todo",
            "label": "Touch me", "title": "Touch me",
            "href": "/vault/how-learning-works/lessons/touch-me.html",
        })
        add_task(self.vault, {
            "id": "leave-me", "kind": "lesson", "status": "todo",
            "label": "Leave me", "title": "Leave me",
            "href": "/vault/how-learning-works/lessons/leave-me.html",
        })
        write_bytes(os.path.join(self.lesson_dir, "touch-me.html"), html_page(b"<p>one</p>"))
        write_bytes(os.path.join(self.lesson_dir, "leave-me.html"), html_page(b"<p>two</p>"))

    def tearDown(self):
        shutil.rmtree(self.tmp, ignore_errors=True)

    def test_editing_the_href_page_counts_as_touching_the_task(self):
        import gate
        since = time.time()
        time.sleep(0.05)
        write_bytes(os.path.join(self.lesson_dir, "touch-me.html"),
                    html_page(figure_scripts(json_script(load_fixture("valid_bfs_chain.json")))))
        old = since - 100
        os.utime(os.path.join(self.lesson_dir, "leave-me.html"), (old, old))
        touched = gate.touched_tasks(self.vault, since, ["touch-me", "leave-me"])
        self.assertIn("touch-me", touched, "an edited lesson page reruns the gate")
        self.assertNotIn("leave-me", touched)


# ---------------------------------------------------------------- the plugin copy

class PluginCopyTest(unittest.TestCase):
    def test_docs_and_plugin_copies_of_the_authoring_reference_are_identical(self):
        self.assertTrue(os.path.isfile(DOCS_TRACES), "docs/TRACES.md is missing")
        self.assertTrue(os.path.isfile(PLUGIN_TRACES),
                        "plugin/skills/write-lesson/TRACES.md is missing")
        with open(DOCS_TRACES, "rb") as fh:
            docs = fh.read()
        with open(PLUGIN_TRACES, "rb") as fh:
            plugin = fh.read()
        self.assertTrue(docs.strip(), "docs/TRACES.md is empty")
        self.assertEqual(docs, plugin, "the plugin copy must be exact")


if __name__ == "__main__":
    unittest.main()
