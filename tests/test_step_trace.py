import http.client
import json
import os
import shutil
import subprocess
import sys
import tempfile
import threading
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
ENGINE = os.path.dirname(HERE)
APP = os.path.join(ENGINE, "app")
CLI = os.path.join(ENGINE, "edu4self")
sys.path.insert(0, HERE)
sys.path.insert(0, APP)
from test_server import make_vault, free_port  # noqa: E402

import gate  # noqa: E402
import server  # noqa: E402
import step_trace  # noqa: E402
import vault_pages  # noqa: E402


def kv_trace():
    return {
        "schema": "trace/1",
        "title": "One decode step with a KV cache",
        "structures": [
            {"id": "cacheK", "label": "Cached keys", "kind": "slots", "size": 4},
            {"id": "cacheV", "label": "Cached values", "kind": "slots", "size": 4},
            {"id": "new", "label": "New word", "kind": "vector", "size": 3},
            {"id": "scores", "label": "Scores", "kind": "vector", "size": 4},
            {"id": "out", "label": "Output", "kind": "value"},
        ],
        "start": {"cacheK": ["k1", "k2", "k3", None], "cacheV": ["v1", "v2", "v3", None],
                  "new": ["q4", "k4", "v4"], "scores": [None, None, None, None], "out": None},
        "steps": [
            {"note": "Word 4 arrives. Its query, key and value are computed.",
             "ops": [], "highlight": ["new"]},
            {"note": "k4 and v4 are appended to the cache.",
             "ops": [{"op": "move", "from": "new[1]", "to": "cacheK[3]"},
                     {"op": "move", "from": "new[2]", "to": "cacheV[3]"}],
             "highlight": ["cacheK[3]", "cacheV[3]"],
             "predict": {"ask": "Where does k4 go?", "answer": "cacheK[3]"}},
            {"note": "q4 is scored against every cached key.",
             "ops": [{"op": "new", "to": "scores", "value": [0.1, 0.2, 0.6, 0.1],
                      "from": ["new[0]", "cacheK"]}],
             "highlight": ["scores"]},
            {"note": "The output is the values weighted by the scores.",
             "ops": [{"op": "new", "to": "out", "value": "o4", "from": ["scores", "cacheV"]}],
             "highlight": ["out"]},
        ],
    }


def bfs_trace():
    return {
        "schema": "trace/1",
        "title": "Breadth-first search from A",
        "structures": [
            {"id": "queue", "label": "Queue", "kind": "queue", "size": 5},
            {"id": "visited", "label": "Visited, in order", "kind": "vector", "size": 5},
            {"id": "cur", "label": "Current", "kind": "value"},
        ],
        "start": {"queue": ["A", None, None, None, None],
                  "visited": [None, None, None, None, None], "cur": None},
        "steps": [
            {"note": "Start: A goes in the queue.", "ops": [], "highlight": ["queue[0]"]},
            {"note": "Take A from the front and visit it.",
             "ops": [{"op": "move", "from": "queue[0]", "to": "cur"},
                     {"op": "copy", "from": "cur", "to": "visited[0]"}],
             "highlight": ["cur"]},
            {"note": "A's neighbours B and C join the back of the queue.",
             "ops": [{"op": "new", "to": "queue[0]", "value": "B", "from": ["cur"]},
                     {"op": "new", "to": "queue[1]", "value": "C", "from": ["cur"]}],
             "highlight": ["queue"],
             "predict": {"ask": "Where does C go?", "answer": "queue[1]"}},
            {"note": "Take B from the front. D joins the back, behind C.",
             "ops": [{"op": "move", "from": "queue[0]", "to": "cur"},
                     {"op": "move", "from": "queue[1]", "to": "queue[0]"},
                     {"op": "copy", "from": "cur", "to": "visited[1]"},
                     {"op": "new", "to": "queue[1]", "value": "D", "from": ["cur"]}],
             "highlight": ["queue[1]"]},
        ],
    }


def mask_trace():
    return {
        "schema": "trace/1",
        "title": "Causal mask on a 3-word score matrix",
        "structures": [
            {"id": "S", "label": "Scores", "kind": "matrix", "rows": 3, "cols": 3,
             "row_labels": ["word 1", "word 2", "word 3"],
             "col_labels": ["key 1", "key 2", "key 3"]},
            {"id": "W", "label": "Weights after softmax", "kind": "matrix", "rows": 3, "cols": 3},
        ],
        "start": {"S": [[2, 1, 0], [1, 3, 1], [0, 2, 2]],
                  "W": [[None, None, None], [None, None, None], [None, None, None]]},
        "steps": [
            {"note": "Every word is scored against every word.", "ops": [], "highlight": ["S"]},
            {"note": "The mask hides future words.",
             "ops": [{"op": "new", "to": "S[0][1]", "value": "-inf"},
                     {"op": "new", "to": "S[0][2]", "value": "-inf"},
                     {"op": "new", "to": "S[1][2]", "value": "-inf"}],
             "highlight": ["S[0][1]", "S[0][2]", "S[1][2]"]},
            {"note": "Softmax per row turns scores into weights.",
             "ops": [{"op": "new", "to": "W[0]", "value": [1, 0, 0], "from": ["S[0]"]},
                     {"op": "new", "to": "W[1]", "value": [0.12, 0.88, 0], "from": ["S[1]"]},
                     {"op": "new", "to": "W[2]", "value": [0.06, 0.47, 0.47], "from": ["S[2]"]}],
             "highlight": ["W"]},
        ],
    }


def stack_trace():
    return {
        "schema": "trace/1",
        "title": "Undo a step with a stack",
        "structures": [
            {"id": "history", "label": "History", "kind": "stack", "size": 3},
            {"id": "doc", "label": "Document", "kind": "vector", "size": 2},
            {"id": "undo", "label": "Undone", "kind": "value"},
        ],
        "start": {"history": ["open", None, None], "doc": ["typed", None], "undo": None},
        "steps": [
            {"note": "The history has one step and the document has one word.", "ops": []},
            {"note": "A word is typed and pushed.",
             "ops": [{"op": "new", "to": "doc[1]", "value": "more", "from": ["doc"]},
                     {"op": "new", "to": "history[1]", "value": "typed more", "from": ["history"]}],
             "highlight": ["history[1]"]},
            {"note": "Undo pops the top of the stack and clears the second word.",
             "ops": [{"op": "copy", "from": "history[1]", "to": "undo"},
                     {"op": "drop", "from": "history[1]"},
                     {"op": "drop", "from": "doc[1]"}],
             "highlight": ["undo"],
             "predict": {"ask": "What does undo show?", "answer": "undo"}},
        ],
    }


VALID = (kv_trace, bfs_trace, mask_trace, stack_trace)


def base_ops():
    return {
        "schema": "trace/1",
        "title": "Ops base",
        "structures": [
            {"id": "a", "label": "A", "kind": "vector", "size": 3},
            {"id": "v", "label": "V", "kind": "value"},
            {"id": "m", "label": "M", "kind": "matrix", "rows": 2, "cols": 2},
        ],
        "start": {"a": ["x", None, None], "v": None, "m": [[None, None], [None, None]]},
        "steps": [
            {"note": "Start.", "ops": []},
            {"note": "Move x.", "ops": [{"op": "move", "from": "a[0]", "to": "v"}],
             "predict": {"ask": "Where?", "answer": "v"}},
            {"note": "Fill the matrix.", "ops": [{"op": "new", "to": "m",
                                                  "value": [[1, 2], [3, 4]], "from": ["v"]}]},
            {"note": "Replace the first row.", "ops": [{"op": "new", "to": "m[0]",
                                                         "value": [5, 6], "from": ["m"]}]},
        ],
    }


def bad(mutate):
    trace = base_ops()
    mutate(trace)
    return trace


def set_schema(t):
    t["schema"] = "trace/2"


def long_title(t):
    t["title"] = "T" * 81


def many_structures(t):
    t["structures"] += [{"id": "p%d" % i, "label": "P", "kind": "value"} for i in range(4)]


def duplicate_id(t):
    t["structures"][2]["id"] = "a"


def bad_id(t):
    t["structures"][0]["id"] = "1a"


def missing_label(t):
    del t["structures"][0]["label"]


def long_label(t):
    t["structures"][0]["label"] = "L" * 41


def unknown_kind(t):
    t["structures"][0]["kind"] = "grid"


def bad_size(t):
    t["structures"][0]["size"] = 0


def bad_rows(t):
    t["structures"][2]["rows"] = 9


def bad_row_labels(t):
    t["structures"][2]["row_labels"] = ["only"]


def long_row_label(t):
    t["structures"][2]["row_labels"] = ["r"] * 1 + ["R" * 17]


def no_start(t):
    del t["start"]


def unknown_start(t):
    t["start"]["zz"] = None


def step_count(t):
    t["steps"] = t["steps"][:1]


def empty_note(t):
    t["steps"][1]["note"] = ""


def long_note(t):
    t["steps"][1]["note"] = "N" * 201


def bad_highlight(t):
    t["steps"][1]["highlight"] = ["zz[0]"]


def long_ask(t):
    t["steps"][1]["predict"]["ask"] = "A" * 101


def predict_row(t):
    t["steps"][2]["ops"] = [{"op": "new", "to": "m", "value": [[1, 2], [3, 4]]}]
    t["steps"][2]["predict"] = {"ask": "Which?", "answer": "m[0]"}


def predict_not_to(t):
    t["steps"][1]["predict"]["answer"] = "a[1]"


def predict_step_zero(t):
    t["steps"][0]["predict"] = {"ask": "Which?", "answer": "v"}


def three_predicts(t):
    t["steps"].append({"note": "Another.", "ops": [],
                       "predict": {"ask": "Which?", "answer": "a[0]"}})
    t["steps"][0]["predict"] = {"ask": "Which?", "answer": "v"}


def step_zero_ops(t):
    t["steps"][0]["ops"] = [{"op": "drop", "from": "a[0]"}]


def ops_not_list(t):
    t["steps"][1]["ops"] = {}


def unknown_op(t):
    t["steps"][1]["ops"] = [{"op": "swap", "from": "a[0]", "to": "v"}]


def move_null(t):
    t["steps"][1]["ops"] = [{"op": "move", "from": "a[1]", "to": "v"}]


def move_same(t):
    t["steps"][1]["ops"] = [{"op": "copy", "from": "a[0]", "to": "a[0]"}]


def drop_null(t):
    t["steps"][1]["ops"] = [{"op": "drop", "from": "a[1]"}]


def new_shape(t):
    t["steps"][2]["ops"] = [{"op": "new", "to": "m", "value": [1, 2]}]


def new_bool(t):
    t["steps"][2]["ops"] = [{"op": "new", "to": "v", "value": True}]


def new_boolean_in_list(t):
    t["steps"][2]["ops"] = [{"op": "new", "to": "a", "value": ["ok", True, None]}]


def new_from_empty(t):
    t["steps"][2]["ops"] = [{"op": "new", "to": "m", "value": [[1, 2], [3, 4]], "from": ["a"]}]


def new_from_unknown(t):
    t["steps"][2]["ops"] = [{"op": "new", "to": "m", "value": [[1, 2], [3, 4]], "from": ["zz"]}]


def new_bad_to(t):
    t["steps"][2]["ops"] = [{"op": "new", "to": "q", "value": 1}]


def op_from_row(t):
    t["steps"][1]["ops"] = [{"op": "move", "from": "m[0]", "to": "v"}]


BAD = (set_schema, long_title, many_structures, duplicate_id, bad_id, missing_label,
       long_label, unknown_kind, bad_size, bad_rows, bad_row_labels, long_row_label,
       no_start, unknown_start, step_count, empty_note, long_note, bad_highlight,
       long_ask, predict_row, predict_not_to, predict_step_zero, three_predicts,
       step_zero_ops, ops_not_list, unknown_op, move_null, move_same, drop_null,
       new_shape, new_bool, new_boolean_in_list, new_from_empty, new_from_unknown,
       new_bad_to, op_from_row)


def figure(trace_text):
    return ('<figure class="step-trace">\n<script type="application/json">\n' + trace_text +
            '\n</script>\n</figure>')


def page(*traces):
    body = "".join(figure(t if isinstance(t, str) else json.dumps(t)) for t in traces)
    return ('<!doctype html><html><head><title>Trace lesson</title></head><body>'
            '<p>Before the figure.</p>' + body + '<p>After the figure.</p></body></html>')


class ValidationTest(unittest.TestCase):
    def test_the_four_ops_fixtures_are_valid(self):
        for build in VALID:
            with self.subTest(trace=build.__name__):
                self.assertEqual(step_trace.validate(build()), [])

    def test_each_bad_fixture_produces_at_least_one_problem(self):
        for mutate in BAD:
            with self.subTest(rule=mutate.__name__):
                self.assertTrue(step_trace.validate(bad(mutate)),
                                "%s produced no problem" % mutate.__name__)

    def test_compiled_output_passes_the_snapshots_check(self):
        for build in VALID:
            with self.subTest(trace=build.__name__):
                compiled = step_trace.compile_ops(build())
                self.assertEqual(step_trace._validate_snapshots(compiled), [])
                self.assertTrue(compiled["steps"][0]["state"])

    def test_a_matrix_row_covers_only_its_row(self):
        structs = {"m": {"id": "m", "kind": "matrix", "rows": 2, "cols": 2}}
        self.assertEqual(step_trace._cover_cells(("row", "m", 0), structs),
                         {("m", 0, 0), ("m", 0, 1)})

    def test_a_chained_step_compiles_to_both_moves(self):
        compiled = step_trace.compile_ops(bfs_trace())
        step = compiled["steps"][1]
        self.assertEqual([move["kind"] for move in step["moves"]], ["move", "copy"])
        self.assertEqual(step["state"]["cur"], "A")
        self.assertEqual(step["state"]["visited"][0], "A")


class PageTest(unittest.TestCase):
    def test_page_traces_finds_offsets_and_raw_script_text(self):
        text = page({"schema": "trace/1", "title": "T", "structures": [
            {"id": "a", "label": "A &amp; B", "kind": "value"}],
            "start": {"a": None},
            "steps": [{"note": "One &amp; two.", "ops": []},
                      {"note": "Fill.", "ops": [{"op": "new", "to": "a", "value": "z"}]}]})
        items = step_trace.page_traces(text)
        self.assertEqual(len(items), 1)
        index, start, end, trace, problems = items[0]
        self.assertEqual(index, 0)
        self.assertEqual(problems, [])
        self.assertIn("&amp;", text[start:end])
        self.assertEqual(trace["structures"][0]["label"], "A &amp; B")

    def test_a_json_error_is_a_problem(self):
        items = step_trace.page_traces(page("{not json"))
        self.assertEqual(items[0][3], None)
        self.assertTrue(items[0][4])

    def test_a_non_finite_number_is_a_problem(self):
        raw = ('{"schema":"trace/1","title":"T","structures":[{"id":"a","label":"A","kind":"value"}],'
               '"start":{"a":NaN},"steps":[]}')
        items = step_trace.page_traces(page(raw))
        self.assertEqual(items[0][3], None)
        self.assertTrue(any("finite" in problem for problem in items[0][4]))

    def test_a_nested_trace_figure_is_ignored(self):
        inner = figure(json.dumps(stack_trace()))
        outer = figure(json.dumps(kv_trace())).replace("</figure>", inner + "</figure>")
        items = step_trace.page_traces(outer)
        self.assertEqual(len(items), 1)

    def test_a_figure_without_a_script_reports_a_problem(self):
        items = step_trace.page_traces('<figure class="step-trace"><p>none</p></figure>')
        self.assertEqual(len(items), 1)
        self.assertTrue(items[0][4])

    def test_a_page_without_traces_is_unchanged(self):
        raw = b'<html><head></head><body><ol class="trace"><li>One</li></ol></body></html>'
        self.assertIs(vault_pages.with_traces(raw), raw)
        self.assertEqual(vault_pages.with_traces(raw), raw)

    def test_the_renderer_is_injected_once_and_the_trace_is_compiled(self):
        raw = page(kv_trace(), {"schema": "trace/1"}).encode("utf-8")
        out = vault_pages.with_traces(raw)
        self.assertEqual(out.count(b"<style data-edu-step-trace>"), 1)
        self.assertEqual(out.count(b"<script data-edu-step-trace>"), 1)
        scripts = step_trace._parse_page(out.decode("utf-8"))
        self.assertEqual(len(scripts), 2)
        self.assertIn(b'"state"', out)
        self.assertIn(b'"error"', out)

    def test_a_note_holding_a_script_end_is_escaped(self):
        trace = kv_trace()
        trace["steps"][1]["note"] = "k4 </script><!-- lands"
        source = json.dumps(trace).replace("<", "\\u003c")
        out = vault_pages.with_traces(page(source).encode("utf-8")).decode("utf-8")
        self.assertNotIn("</script><!--", out)
        self.assertIn("\\u003c/script>", out)
        self.assertIn("\\u003c!--", out)
        start = out.index('<script type="application/json">') + len('<script type="application/json">')
        end = out.index("</script>", start)
        compiled = json.loads(out[start:end])
        self.assertEqual(compiled["steps"][1]["note"], "k4 </script><!-- lands")


class VaultCase(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="edu4self-step-trace-")
        self.vault, self.env = make_vault(self.tmp)
        state_path = os.path.join(self.vault, "_system", "state.json")
        with open(state_path, encoding="utf-8") as fh:
            self.state = json.load(fh)
        self.topic = self.state["topics"][0]
        self.topic_path = self.topic.get("path") or self.topic["id"]
        self.page_rel = self.topic_path + "/lessons/0002-traces.html"

    def tearDown(self):
        shutil.rmtree(self.tmp, ignore_errors=True)

    def write_page(self, *traces):
        path = os.path.join(self.vault, *self.page_rel.split("/"))
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path, "w", encoding="utf-8") as fh:
            fh.write(page(*traces) if traces else
                     '<!doctype html><html><head><title>Plain</title></head><body>'
                     '<ol class="trace"><li>One</li></ol></body></html>')
        return path

    def write_task(self, page_rel=None):
        task = {"id": "trace-task-01", "kind": "lesson", "status": "todo",
                "label": "Traces", "title": "Traces",
                "href": "/vault/" + (page_rel or self.page_rel)}
        self.state["topics"][0]["queue"].append(task)
        with open(os.path.join(self.vault, "_system", "state.json"), "w", encoding="utf-8") as fh:
            json.dump(self.state, fh, indent=1)
        return task

    def run_check(self):
        return subprocess.run([sys.executable, CLI, "check", "--vault", self.vault],
                              env=self.env, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                              encoding="utf-8", timeout=120)


class CheckTest(VaultCase):
    def test_check_fails_on_a_broken_trace_and_names_it(self):
        self.write_page(kv_trace(), {"schema": "trace/1"})
        self.write_task()
        result = self.run_check()
        self.assertEqual(result.returncode, 1, result.stdout)
        self.assertIn("trace-task-01", result.stdout)
        self.assertIn("trace 2", result.stdout)

    def test_check_passes_when_the_trace_is_fixed(self):
        self.write_page(kv_trace(), stack_trace())
        self.write_task()
        result = self.run_check()
        self.assertEqual(result.returncode, 0, result.stdout)

    def test_a_trace_figure_does_not_collide_with_ol_trace(self):
        self.write_page()
        self.write_task()
        result = self.run_check()
        self.assertEqual(result.returncode, 0, result.stdout)


class ServingTest(VaultCase):
    def setUp(self):
        VaultCase.setUp(self)
        self.port = free_port()
        self.httpd = server.make_server(self.vault, self.port)
        threading.Thread(target=self.httpd.serve_forever, daemon=True).start()

    def tearDown(self):
        self.httpd.shutdown()
        self.httpd.server_close()
        VaultCase.tearDown(self)

    def get(self, path):
        c = http.client.HTTPConnection("127.0.0.1", self.port, timeout=5)
        c.request("GET", path, headers={"Host": "127.0.0.1:%d" % self.port})
        r = c.getresponse()
        body = r.read()
        c.close()
        return r.status, body

    def test_a_served_page_compiles_the_valid_trace_and_reports_the_broken_one(self):
        self.write_page(kv_trace(), {"schema": "trace/1", "title": "Broken"})
        code, body = self.get("/vault/" + self.page_rel)
        self.assertEqual(code, 200)
        text = body.decode("utf-8")
        self.assertEqual(text.count("<style data-edu-step-trace>"), 1)
        self.assertEqual(text.count("<script data-edu-step-trace>"), 1)
        start = text.index('<script type="application/json">') + len('<script type="application/json">')
        first = json.loads(text[start:text.index("</script>", start)])
        self.assertTrue(first["steps"][0]["state"])
        starts = [m for m in range(len(text)) if text.startswith('<script type="application/json">', m)]
        second_start = starts[1] + len('<script type="application/json">')
        second = json.loads(text[second_start:text.index("</script>", second_start)])
        self.assertIn("error", second)

    def test_a_page_without_traces_is_served_as_before(self):
        self.write_page()
        code, body = self.get("/vault/" + self.page_rel)
        self.assertEqual(code, 200)
        with open(os.path.join(self.vault, *self.page_rel.split("/")), "rb") as fh:
            raw = fh.read()
        self.assertEqual(body, raw.replace(b"</head>", vault_pages.QUIZ_SHUFFLE + b"</head>", 1))


class GateTest(VaultCase):
    def test_the_gate_fails_and_the_text_carries_the_notes(self):
        path = self.write_page(kv_trace(), {"schema": "trace/1"})
        task = self.write_task()
        record = gate.gate_task(self.vault, task["id"], {}, complete=lambda prompt, schema: ({}, {}))
        self.assertEqual(record["status"], "fail")
        self.assertTrue(any(problem.startswith("trace 2:")
                            for problem in record["problems"]), record["problems"])
        with open(path, encoding="utf-8") as fh:
            text = gate._html_text(fh.read())
        self.assertIn("Word 4 arrives.", text)
        self.assertIn("Where does k4 go?", text)

    def test_a_valid_trace_passes_the_gate_check(self):
        self.write_page(kv_trace())
        task = self.write_task()
        record = gate.gate_task(self.vault, task["id"], {}, complete=lambda prompt, schema: ({}, {}))
        self.assertEqual(record["status"], "ok", record["problems"])

    def test_editing_the_lesson_page_touches_its_task(self):
        onto = self.write_page(kv_trace())
        task = self.write_task()
        since = os.path.getmtime(onto) + 1
        self.assertNotIn(task["id"], gate.touched_tasks(self.vault, since, [task["id"]]))
        os.utime(onto, (since + 1, since + 1))
        self.assertIn(task["id"], gate.touched_tasks(self.vault, since, [task["id"]]))


class GraderTextTest(VaultCase):
    def test_a_unit_task_also_reads_its_page_traces(self):
        import grader
        self.write_page(kv_trace())
        task = self.write_task()
        unit = os.path.join(self.vault, self.page_rel.replace("lessons/0002-traces.html",
                                                              "units/trace-task-01.json"))
        os.makedirs(os.path.dirname(unit), exist_ok=True)
        with open(unit, "w", encoding="utf-8") as fh:
            json.dump({"schema": 1, "id": task["id"], "topic": self.topic["id"],
                       "title": "Traces", "skills": ["trace-skill"],
                       "steps": [{"kind": "explain", "heading": "H", "body": "Unit words."}]}, fh)
        task["unit"] = os.path.relpath(unit, self.vault)
        text = grader._lesson_text(self.vault, task)
        self.assertIn("Unit words.", text)
        self.assertIn("Word 4 arrives.", text)


if __name__ == "__main__":
    unittest.main()
