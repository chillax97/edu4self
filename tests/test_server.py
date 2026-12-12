"""Server, validators and CLI. Standard library only: python3 -m unittest discover tests"""
import http.client
import importlib.machinery
import importlib.util
import json
import plistlib
import re
import os
import shutil
import socket
import subprocess
import sys
import tempfile
import threading
import time
import unittest

ENGINE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
HERE = os.path.dirname(os.path.abspath(__file__))
APP = os.path.join(ENGINE, "app")
CLI = os.path.join(ENGINE, "edu4self")
sys.path.insert(0, APP)
sys.path.insert(0, HERE)
import config  # noqa: E402
import config_helpers  # noqa: E402
import server  # noqa: E402


def load_cli():
    loader = importlib.machinery.SourceFileLoader("edu4self_cli", CLI)
    spec = importlib.util.spec_from_loader("edu4self_cli", loader)
    mod = importlib.util.module_from_spec(spec)
    loader.exec_module(mod)
    return mod


def read_json(path):
    with open(path, encoding="utf-8") as fh:
        return json.load(fh)


def write_json(path, data):
    with open(path, "w", encoding="utf-8") as fh:
        json.dump(data, fh)


def free_port():
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


def make_vault(tmp, *extra):
    env = dict(os.environ, EDU4SELF_CONFIG_HOME=os.path.join(tmp, "cfg"))
    vault = os.path.join(tmp, "vault")
    subprocess.run([sys.executable, CLI, "init", vault, "--name", "Tester", *extra], env=env, check=True,
                   stdout=subprocess.PIPE, stderr=subprocess.PIPE)
    return vault, env


class ServerTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.mkdtemp(prefix="edu4self-test-")
        cls.vault, cls.env = make_vault(cls.tmp)
        cls.port = free_port()
        cls.httpd = server.make_server(cls.vault, cls.port)
        threading.Thread(target=cls.httpd.serve_forever, daemon=True).start()

    @classmethod
    def tearDownClass(cls):
        cls.httpd.shutdown()
        cls.httpd.server_close()
        shutil.rmtree(cls.tmp, ignore_errors=True)

    def req(self, method, path, body=None, headers=None, raw=None):
        c = http.client.HTTPConnection("127.0.0.1", self.port, timeout=5)
        h = {"Host": "127.0.0.1:%d" % self.port}
        if body is not None:
            raw = json.dumps(body).encode()
            h["Content-Type"] = "application/json"
        h.update(headers or {})
        c.request(method, path, body=raw, headers=h)
        r = c.getresponse()
        data = r.read()
        c.close()
        try:
            return r.status, json.loads(data), r
        except ValueError:
            return r.status, data, r

    def sys_path(self, *p):
        return os.path.join(self.vault, "_system", *p)

    # ------------------------------------------------------------ reading
    def test_state_has_everything_the_page_needs(self):
        code, d, _ = self.req("GET", "/api/state")
        self.assertEqual(code, 200)
        self.assertEqual(set(d), {"state", "derived", "inbox", "blocks", "config", "keepsakes", "server", "grading"})
        self.assertEqual(d["state"]["learner"], "Tester")   # config.json's name may have been reset by another test
        self.assertEqual(d["server"]["port"], self.port)
        self.assertEqual(d["derived"]["topics"]["how-learning-works"]["stats"]["lessons"], 1)

    def test_wrong_host_header_is_refused(self):
        code, _, _ = self.req("GET", "/api/state", headers={"Host": "evil.example:%d" % self.port})
        self.assertEqual(code, 403)

    def test_private_and_traversal_paths_are_404(self):
        for p in ("/vault/_system/state.json", "/vault/_system/config.json", "/vault/../etc/passwd",
                  "/vault/_system/keys/how-learning-works/hlw-lesson-01.md",       # answer keys stay off the page
                  "/vault/.obsidian/app.json", "/fonts/../server.py", "/../app/server.py"):
            self.assertEqual(self.req("GET", p)[0], 404, p)

    def test_markdown_is_a_page_until_obsidian_is_on(self):
        code, _, r = self.req("GET", "/vault/how-learning-works/MISSION.md")
        self.assertEqual(code, 200)
        self.assertTrue(r.getheader("Content-Type").startswith("text/html"))
        cfg = config.load_config(self.httpd.vault)[0]
        cfg["obsidian"] = {"enabled": True, "vault": "My Vault"}
        config.save_config(self.httpd.vault, cfg)
        try:
            code, _, r = self.req("GET", "/vault/how-learning-works/MISSION.md")
            self.assertEqual(code, 302)
            self.assertEqual(r.getheader("Location"), "obsidian://open?vault=My%20Vault&file=how-learning-works%2FMISSION")
            code, _, r = self.req("GET", "/vault/how-learning-works/probes/0001-how-you-study-now.md")
            self.assertEqual(code, 200)
            self.assertTrue(r.getheader("Content-Type").startswith("text/html"))
        finally:
            cfg["obsidian"] = {"enabled": False, "vault": ""}
            config.save_config(self.httpd.vault, cfg)

    def test_fonts_are_served(self):
        assets_dir = os.path.join(server.DASH, "assets")
        fonts = sorted(name for name in os.listdir(assets_dir) if name.endswith(".woff2"))
        self.assertTrue(fonts)
        code, _, r = self.req("GET", "/assets/" + fonts[0])
        self.assertEqual(code, 200)
        self.assertEqual(r.getheader("Content-Type"), "font/woff2")

    # ------------------------------------------------------------ writing
    def test_submission_and_withdraw(self):
        body = {"topic": "how-learning-works", "task": "hlw-lesson-01", "kind": "answers", "fields": {"Q": "A"}, "confidence": "shaky"}
        code, d, _ = self.req("POST", "/api/inbox", body)
        self.assertEqual(code, 201)
        saved = [json.loads(l) for l in open(self.sys_path("inbox.jsonl"), encoding="utf-8") if l.strip()]
        self.assertEqual([e for e in saved if e["id"] == d["id"]][0]["confidence"], "shaky")
        code, _, _ = self.req("POST", "/api/withdraw", {"id": d["id"]})
        self.assertEqual(code, 200)
        code, _, _ = self.req("POST", "/api/withdraw", {"id": d["id"]})
        self.assertEqual(code, 404)

    def test_bad_submissions(self):
        good = {"topic": "how-learning-works", "task": "t", "kind": "answers", "fields": {"Q": "A"}, "confidence": "solid"}
        sure = "say how sure you are: guessed, shaky or solid"
        for change, msg in (({"topic": "nope"}, "unknown topic"), ({"kind": "grade"}, "bad kind"),
                            ({"task": "../x"}, "bad task id"), ({"fields": {"Q": " "}}, "no answers"),
                            ({"fields": {"x" * 1001: "A"}}, "bad field"),
                            ({"confidence": None}, sure), ({"confidence": "certain"}, sure),
                            ({"kind": "done", "confidence": ""}, sure)):
            code, d, _ = self.req("POST", "/api/inbox", dict(good, **change))
            self.assertEqual((code, d["error"]), (400, msg))
        self.assertEqual(self.req("POST", "/api/inbox", dict(good, fields={"x" * 1000: "A"}))[0], 201)
        note = {"topic": "general", "task": "note", "kind": "note", "note": "a question"}
        self.assertEqual(self.req("POST", "/api/inbox", note)[0], 201, "a note isn't asked how sure")

    def test_calculator_history_rides_with_the_answer(self):
        good = {"topic": "how-learning-works", "task": "hlw-lesson-01", "kind": "answers", "fields": {"Q": "A"}, "confidence": "solid"}
        calc = [{"expr": "2*32*128*2", "result": "16384"}, {"expr": "(1+2)*3^2", "result": "27"}]
        code, d, _ = self.req("POST", "/api/inbox", dict(good, calc=calc))
        self.assertEqual(code, 201)
        saved = [json.loads(l) for l in open(self.sys_path("inbox.jsonl"), encoding="utf-8") if l.strip()]
        self.assertEqual([e for e in saved if e["id"] == d["id"]][0]["calc"], calc)
        code, d, _ = self.req("POST", "/api/inbox", dict(good, calc=[]))
        saved = [json.loads(l) for l in open(self.sys_path("inbox.jsonl"), encoding="utf-8") if l.strip()]
        self.assertNotIn("calc", [e for e in saved if e["id"] == d["id"]][0], "an empty history sends nothing")
        self.assertEqual(self.req("POST", "/api/inbox", dict(good, calc=[{"expr": "1", "result": "1"}] * 50))[0], 201)
        for bad in ([{"expr": "1", "result": "1"}] * 51, [{"expr": "x" * 201, "result": "1"}], [{"expr": "1", "result": "9" * 101}],
                    "2*3", [["2*3", "6"]], [{"expr": "1"}], [{"expr": "1", "result": 1}], [{"expr": "1", "result": "1", "more": "x"}]):
            code, d, _ = self.req("POST", "/api/inbox", dict(good, calc=bad))
            self.assertEqual((code, d["error"]), (400, "bad calculator history"), bad)

    def test_a_follow_up_reply_goes_to_the_inbox_and_is_pending_like_any_answer(self):
        answer = {"topic": "how-learning-works", "task": "hlw-lesson-01", "kind": "answers", "fields": {"Q": "A"},
                  "confidence": "solid"}
        code, d, _ = self.req("POST", "/api/inbox", answer)
        self.assertEqual(code, 201)
        ref = d["id"]
        q = "What does the controller use the statistics for?"
        reply = {"topic": "how-learning-works", "task": "hlw-lesson-01", "kind": "follow-up", "ref": ref,
                 "fields": {q: "To pick routes."}}
        code, d, _ = self.req("POST", "/api/inbox", reply)
        self.assertEqual((code, d.get("error")), (400, "no follow-up question was asked about that answer"))
        path = self.sys_path("state.json")
        grades_path = self.sys_path("grades.jsonl")
        with open(path, encoding="utf-8") as fh:
            before = fh.read()
        grades_before = open(grades_path, encoding="utf-8").read() if os.path.exists(grades_path) else None
        with open(grades_path, "a", encoding="utf-8") as fh:
            fh.write(json.dumps({"type": "grade", "id": "g-followup001", "ts": "2026-01-02T10:00:00",
                                 "attempt": ref, "topic": "how-learning-works", "task": "hlw-lesson-01",
                                 "kind": "answers", "title": "Almost: one question first", "detail": "d",
                                 "passed": False, "follow_up": {"q": "hlw-lesson-01#1", "point": "1a", "text": q}}) + "\n")
        try:
            for change, msg in (({"ref": "nope"}, "no follow-up question was asked about that answer"),
                                ({"ref": None}, "no follow-up question was asked about that answer"),
                                ({"task": "hlw-probe-01"}, "no follow-up question was asked about that answer"),
                                ({"fields": {q: "  "}}, "no answers"),
                                ({"fields": {q: "a", "Q2": "b"}}, "a follow-up reply is one answer")):
                code, d, _ = self.req("POST", "/api/inbox", dict(reply, **change))
                self.assertEqual((code, d.get("error")), (400, msg), change)
            code, d, _ = self.req("POST", "/api/inbox", reply)          # no "how sure": it answers one question
            self.assertEqual(code, 201, d)
            fid = d["id"]
            saved = [json.loads(l) for l in open(self.sys_path("inbox.jsonl"), encoding="utf-8") if l.strip()]
            e = [x for x in saved if x["id"] == fid][0]
            self.assertEqual((e["kind"], e["ref"], e["fields"]), ("follow-up", ref, {q: "To pick routes."}))
            self.assertNotIn("confidence", e)
            code, d, _ = self.req("POST", "/api/inbox", reply)
            self.assertEqual((code, d.get("error")), (400, "that question was answered already"))
            code, d, _ = self.req("GET", "/api/state")
            self.assertIn(fid, [x["id"] for x in d["inbox"]["pending"]])     # pending, graded like any other entry
            self.assertNotIn(ref, [x["id"] for x in d["inbox"]["pending"]])
            # the page needs the ref after grading too, to tell an answered question from an open one
            subs = {x["id"]: x for x in d["inbox"]["all_submissions"]}
            self.assertEqual(subs[fid].get("ref"), ref)
            self.assertNotIn("ref", subs[ref])
            self.assertEqual(self.req("POST", "/api/withdraw", {"id": fid})[0], 200)
            code, d, _ = self.req("GET", "/api/state")
            self.assertNotIn(fid, [x["id"] for x in d["inbox"]["pending"]])
            self.assertEqual(self.req("POST", "/api/inbox", reply)[0], 201, "a withdrawn reply can be sent again")
        finally:
            with open(path, "w", encoding="utf-8") as fh:
                fh.write(before)
            if grades_before is None:
                if os.path.exists(grades_path):
                    os.remove(grades_path)
            else:
                with open(grades_path, "w", encoding="utf-8") as fh:
                    fh.write(grades_before)

    def test_a_follow_up_ref_never_withdraws_the_answer_it_replies_to(self):
        entries = [{"id": "a", "kind": "answers"}, {"id": "f", "kind": "follow-up", "ref": "a"}]
        self.assertEqual([e["id"] for e in server.evidence.pending(entries, [])], ["a", "f"])

    def test_calibration_counts_a_pass_on_follow_up_as_a_pass(self):
        fu = {"q": "t#1", "point": "1a", "text": "Why?"}
        entries = [{"id": "a", "confidence": "solid", "kind": "answers"}, {"id": "f", "kind": "follow-up", "ref": "a"},
                   {"id": "b", "confidence": "shaky", "kind": "answers"}, {"id": "g", "kind": "follow-up", "ref": "b"},
                   {"id": "c", "confidence": "guessed", "kind": "answers"}]
        grades = [
            {"type": "grade", "id": "g1", "ts": "2026-01-01T10:00:00+00:00", "topic": "t", "task": "x", "attempt": "a", "passed": False, "follow_up": fu},
            {"type": "grade", "id": "g2", "ts": "2026-01-02T10:00:00+00:00", "topic": "t", "task": "x", "attempt": "f", "passed": True},
            {"type": "grade", "id": "g3", "ts": "2026-01-01T10:00:00+00:00", "topic": "t", "task": "x", "attempt": "b", "passed": False, "follow_up": fu},
            {"type": "grade", "id": "g4", "ts": "2026-01-02T10:00:00+00:00", "topic": "t", "task": "x", "attempt": "g", "passed": False},
            {"type": "grade", "id": "g5", "ts": "2026-01-01T10:00:00+00:00", "topic": "t", "task": "x", "attempt": "c", "passed": False, "follow_up": fu},
        ]
        c = server.progress.calibration(entries, grades)
        self.assertEqual(c["solid"], {"n": 1, "passed": 1})
        self.assertEqual(c["shaky"], {"n": 1, "passed": 0})
        self.assertEqual(c["guessed"], {"n": 0, "passed": 0})
        self.assertEqual(c["rated"], 2)

    def test_calibration_counts_only_graded_answers(self):
        grades = [
            {"type": "grade", "id": "g1", "ts": "2026-01-01T10:00:00+00:00", "topic": "t", "task": "x", "attempt": "a", "passed": True},
            {"type": "grade", "id": "g2", "ts": "2026-01-01T10:00:00+00:00", "topic": "t", "task": "x", "attempt": "b", "passed": False},
            {"type": "grade", "id": "g3", "ts": "2026-01-01T10:00:00+00:00", "topic": "t", "task": "x", "attempt": "c", "passed": True},
            {"type": "grade", "id": "g4", "ts": "2026-01-01T10:00:00+00:00", "topic": "t", "task": "x", "attempt": "d", "passed": True},
            {"type": "legacy", "id": "l1", "topic": "t", "entry": {"title": "no link", "evidence": True}},
        ]
        entries = [{"id": "a", "confidence": "solid"}, {"id": "b", "confidence": "solid"}, {"id": "c", "confidence": "shaky"},
                   {"id": "d"}, {"id": "e", "confidence": "solid"}]
        c = server.progress.calibration(entries, grades)
        self.assertEqual(c["rated"], 3)
        self.assertEqual(c["solid"], {"n": 2, "passed": 1})
        self.assertEqual(c["shaky"], {"n": 1, "passed": 1})
        self.assertEqual(c["guessed"], {"n": 0, "passed": 0})

    def test_cross_origin_post_is_refused(self):
        code, d, _ = self.req("POST", "/api/blocks", {"block": "lessons"}, headers={"Origin": "http://evil.example"})
        self.assertEqual(code, 403)

    def test_blocks(self):
        b = {"block": "lessons", "minutes": 25, "started": "2026-01-02T10:00:00Z", "water_served": 1, "water_drunk": 1}
        self.assertEqual(self.req("POST", "/api/blocks", b)[0], 201)
        code, d, _ = self.req("POST", "/api/blocks", b)
        self.assertEqual((code, d["duplicate"]), (200, True))
        for change in ({"block": "dsa"}, {"minutes": 0}, {"minutes": 241}, {"started": "yesterday"},
                       {"water_served": 1, "water_drunk": 2}):
            self.assertEqual(self.req("POST", "/api/blocks", {**b, "started": "2026-01-02T11:00:00Z", **change})[0], 400, change)

    # ------------------------------------------------------------ settings
    def test_config_defaults_and_validation(self):
        code, d, _ = self.req("GET", "/api/config")
        self.assertEqual(code, 200)
        self.assertEqual(d["config"]["blocks"]["kinds"][0]["id"], "lessons")
        for bad, msg in (({"goals": {"day_minutes": 5}}, "daily goal"),
                         ({"blocks": {"presets": [], "kinds": [{"id": "a"}]}}, "presets"),
                         ({"blocks": {"presets": [25], "kinds": [{"id": "Bad Id"}]}}, "ids"),
                         ({"blocks": {"presets": [25], "kinds": [{"id": "a"}, {"id": "a"}]}}, "twice"),
                         ({"blocks": {"presets": [25], "kinds": [{"id": "a", "color": "red"}]}}, "color"),
                         ({"name": "x" * 61}, "name")):
            code, d, _ = self.req("POST", "/api/config", {"config": bad})
            self.assertEqual(code, 400, bad)
            self.assertIn(msg, d["error"])

    def test_rest_days_default_to_none_and_are_validated(self):
        self.assertEqual(config.clean_config({})["streak"], config_helpers.section("streak"),
                         "off unless chosen")
        self.assertEqual(config.clean_config({"streak": {"rest_days": ["sun", "SAT", " sat "]}})["streak"],
                         config_helpers.section("streak", rest_days=["sat", "sun"]),
                         "lowercased, deduplicated, in week order")
        self.assertEqual(len(config.clean_config({"streak": {"rest_days": list(config.WEEKDAYS[:6])}})["streak"]["rest_days"]), 6)
        for bad, msg in (("sat", "list"), (["saturday"], "mon, tue"), ([6], "mon, tue"), ([None], "mon, tue"),
                         (list(config.WEEKDAYS), "at least one")):
            with self.assertRaises(ValueError, msg=bad) as cm:
                config.clean_config({"streak": {"rest_days": bad}})
            self.assertIn(msg, str(cm.exception))
        code, d, _ = self.req("POST", "/api/config", {"config": {"streak": {"rest_days": ["funday"]}}})
        self.assertEqual(code, 400)
        self.assertIn("rest days", d["error"])

    def test_an_update_keeps_every_setting_the_learner_saved(self):
        saved = {"name": "Ada", "view": "classic", "theme": "library", "theme_lessons": False,
                 "room_sounds": {"enabled": True}, "gifts": False,
                 "reminders": {"notify": True, "mail": False}, "goals": {"day_minutes": 45, "week_days": 6},
                 "blocks": {"presets": [15, 40], "kinds": [{"id": "maths", "label": "Maths", "color": "amber", "minutes": 30}]},
                 "water": {"every": 30}, "obsidian": {"enabled": True, "vault": "notes"},
                 "streak": {"rest_days": ["sat", "sun"]},
                 "bar": {"names": [["Ada's", "open late"], ["The Night Shift", ["line one", "line two"]]], "voices": {}, "gags": False, "lines": []},
                 "music": {"source": "file", "scape": "rain", "stream": {"url": "", "name": ""},
                           "files": [{"file": "missing.mp3", "title": "Missing"}], "file": "missing.mp3",
                           "title": "Missing", "subtitle": "", "autoplay": True}}
        now = config.clean_config(json.loads(json.dumps(saved)))
        self.assertEqual(now["name"], "Ada")
        self.assertEqual(now["goals"], config_helpers.section("goals", day_minutes=45, week_days=6))
        self.assertEqual(now["blocks"], config_helpers.section("blocks", **saved["blocks"]))
        self.assertEqual(now["water"], config_helpers.section("water", every=30))
        self.assertEqual(now["obsidian"], config_helpers.section("obsidian", enabled=True, vault="notes"))
        self.assertEqual(now["streak"], config_helpers.section("streak", rest_days=["sat", "sun"]))
        for k in ("music", "view", "theme", "theme_lessons", "room_sounds", "gifts", "bar", "reminders"):
            self.assertNotIn(k, now)
        self.assertEqual(now, config.clean_config(saved))

    def test_config_round_trip_and_new_block_kind(self):
        cfg = {"name": "Ada", "blocks": {"presets": [30], "kinds": [{"id": "deep", "label": "Deep", "color": "#123456", "minutes": 45}]}}
        try:
            code, d, _ = self.req("POST", "/api/config", {"config": cfg})
            self.assertEqual(code, 200)
            on_disk = read_json(self.sys_path("config.json"))
            self.assertEqual(on_disk["name"], "Ada")
            self.assertEqual(self.req("POST", "/api/blocks", {"block": "deep", "minutes": 45, "started": "2026-01-03T10:00:00Z"})[0], 201)
            self.assertEqual(self.req("POST", "/api/blocks", {"block": "lessons", "minutes": 45, "started": "2026-01-03T11:00:00Z"})[0], 400)
            # Claude's check still passes with the topic's block kind gone (it's only a note)
            r = subprocess.run([sys.executable, os.path.join(APP, "validate_state.py"), self.vault], stdout=subprocess.PIPE, encoding="utf-8")
            self.assertEqual(r.returncode, 0, r.stdout)
            self.assertIn("note:", r.stdout)
        finally:
            self.req("POST", "/api/config", {"reset": True})

    def test_broken_config_file_falls_back_to_defaults(self):
        with open(self.sys_path("config.json"), "w", encoding="utf-8") as fh:
            fh.write("{not json")
        try:
            code, d, _ = self.req("GET", "/api/state")
            self.assertEqual(code, 200)
            self.assertEqual(d["config"]["goals"]["day_minutes"], 60)
            self.assertIn("config.json ignored", d["server"]["config_error"])
        finally:
            self.req("POST", "/api/config", {"reset": True})

    # ------------------------------------------------------------ keep-alive (HTTP/1.1)
    def keepalive(self):
        return http.client.HTTPConnection("127.0.0.1", self.port, timeout=5)

    def on(self, c, method, path, raw=None, headers=None):
        """One request on an open connection; the body is read to its end, as a browser would."""
        h = {"Host": "127.0.0.1:%d" % self.port}
        h.update(headers or {})
        c.request(method, path, body=raw, headers=h)
        r = c.getresponse()
        return r, r.read()

    def test_one_connection_carries_many_requests(self):
        try:
            c = self.keepalive()
            r, _ = self.on(c, "GET", "/api/health")
            self.assertEqual((r.status, r.version), (200, 11))
            sock = c.sock
            self.assertIsNotNone(sock)
            steps = [
                ("GET", "/", None, None, 200),
                ("GET", "/favicon.svg", None, None, 200),
                ("GET", "/api/state", None, None, 200),
                ("GET", "/api/hints?task=nope", None, None, 404),        # an error, still on this connection
                ("POST", "/api/inbox", b"{}", {"Content-Type": "application/json"}, 400),
                ("GET", "/api/health", None, None, 200),
            ]
            for method, path, raw, headers, want in steps:
                r, _ = self.on(c, method, path, raw, headers)
                self.assertEqual(r.status, want, path)
                self.assertFalse(r.will_close, "%s %s closed the connection" % (method, path))
                self.assertIs(c.sock, sock, "%s %s: a new connection was opened" % (method, path))
            c.close()
        finally:
            self.req("POST", "/api/config", {"config": {}})

    def test_a_redirect_says_it_has_no_body(self):
        cfg = config.load_config(self.httpd.vault)[0]
        cfg["obsidian"] = {"enabled": True, "vault": "My Vault"}
        config.save_config(self.httpd.vault, cfg)
        try:
            c = self.keepalive()
            r, body = self.on(c, "GET", "/vault/how-learning-works/MISSION.md")
            self.assertEqual((r.status, r.getheader("Content-Length"), body), (302, "0", b""))
            self.assertFalse(r.will_close)
            self.assertEqual(self.on(c, "GET", "/api/health")[0].status, 200)
            c.close()
        finally:
            cfg["obsidian"] = {"enabled": False, "vault": ""}
            config.save_config(self.httpd.vault, cfg)

    def test_a_plain_404_closes_and_the_next_request_still_works(self):
        c = self.keepalive()
        r, _ = self.on(c, "GET", "/no-such-page")
        self.assertEqual(r.status, 404)
        self.assertIsNotNone(r.getheader("Content-Length"))
        self.assertTrue(r.will_close, "send_error says Connection: close")
        self.assertEqual(self.on(c, "GET", "/api/health")[0].status, 200, "http.client reconnects")
        c.close()

    def test_a_refusal_before_reading_the_body_closes_the_connection(self):
        # the unread body is still on the line; reading it as the next request would be wrong
        c = self.keepalive()
        r, _ = self.on(c, "POST", "/api/inbox", b'{"x": 1}', {"Content-Type": "text/plain"})
        self.assertEqual(r.status, 415)
        self.assertTrue(r.will_close)
        self.assertEqual(self.on(c, "GET", "/api/health")[0].status, 200)
        c.close()

    def test_an_idle_connection_is_closed_by_the_server(self):
        old = server.Handler.timeout
        server.Handler.timeout = 0.3
        try:
            c = self.keepalive()
            self.assertEqual(self.on(c, "GET", "/api/health")[0].status, 200)
            c.sock.settimeout(5)
            self.assertEqual(c.sock.recv(1), b"", "the server hung up on the idle connection")
            c.close()
        finally:
            server.Handler.timeout = old


class ValidatorTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="edu4self-val-")
        self.vault, _ = make_vault(self.tmp)
        self.state_path = os.path.join(self.vault, "_system", "state.json")
        self.state = read_json(self.state_path)

    def tearDown(self):
        shutil.rmtree(self.tmp, ignore_errors=True)

    def check(self, state=None):
        if state is not None:
            write_json(self.state_path, state)
        return subprocess.run([sys.executable, os.path.join(APP, "validate_state.py"), self.vault], stdout=subprocess.PIPE, encoding="utf-8")

    def test_template_is_valid_and_gate_is_optional(self):
        self.assertEqual(self.check().returncode, 0)
        self.state["topics"][0]["gate"] = {"level": "PURPLE"}
        r = self.check(self.state)
        self.assertEqual(r.returncode, 1)
        self.assertIn("gate.level", r.stdout)

    def test_catches_common_mistakes(self):
        t = self.state["topics"][0]
        t["queue"].append(dict(t["queue"][0]))
        t["queue"][1]["href"] = "/vault/how-learning-works/nope.md"
        t["queue"][2].pop("unlock")
        out = self.check(self.state).stdout
        for msg in ("duplicate task id", "missing file", "says nothing about how it unlocks"):
            self.assertIn(msg, out)

    def test_a_long_coach_note_warns_but_passes(self):
        self.state["coach"]["body"] = "word " * 61
        r = self.check(self.state)
        self.assertEqual(r.returncode, 0, r.stdout)
        self.assertIn("coach.body is 61 words", r.stdout)
        self.state["coach"]["body"] = "One change per run. Up next: recall check 06."
        self.assertNotIn("note:", self.check(self.state).stdout)

    def test_coach_voices_may_be_present_or_absent(self):
        self.state["coach"]["voices"] = [{"voice": "narrator", "text": "x"}]
        r = self.check(self.state)
        self.assertEqual(r.returncode, 0, r.stdout)
        self.assertNotIn("coach.voices", r.stdout)
        self.state["coach"].pop("voices")
        self.assertEqual(self.check(self.state).returncode, 0)

    def test_answer_keys_ship_with_the_example_and_a_stray_key_is_a_note(self):
        keys = os.path.join(self.vault, "_system", "keys", "how-learning-works")
        for task in ("hlw-lesson-01", "hlw-probe-01"):
            with open(os.path.join(keys, task + ".md"), encoding="utf-8") as fh:
                text = fh.read()
            self.assertIn("Required", text)
            self.assertIn("Not required", text)
        r = self.check()
        self.assertEqual(r.returncode, 0, r.stdout)
        self.assertNotIn("answer key", r.stdout)
        with open(os.path.join(keys, "no-such-task.md"), "w", encoding="utf-8") as fh:
            fh.write("# Answer key: no-such-task\n")
        r = self.check()
        self.assertEqual(r.returncode, 0, r.stdout)             # a note, never an error
        self.assertIn("answer key for a task that isn't in the queue", r.stdout)
        links = subprocess.run([sys.executable, os.path.join(APP, "check_links.py"), self.vault], stdout=subprocess.PIPE,
                               encoding="utf-8")
        self.assertEqual(links.returncode, 0, links.stdout)

    def test_a_task_may_allow_the_calculator(self):
        t = self.state["topics"][0]["queue"][0]
        t["calculator"] = True
        self.assertEqual(self.check(self.state).returncode, 0)
        t["calculator"] = "yes"
        r = self.check(self.state)
        self.assertEqual(r.returncode, 1)
        self.assertIn("calculator must be true or false", r.stdout)

    def test_link_checker_finds_a_broken_link(self):
        with open(os.path.join(self.vault, "Home.md"), "a", encoding="utf-8") as fh:
            fh.write("\n[[how-learning-works/NOPE]]\n")
        r = subprocess.run([sys.executable, os.path.join(APP, "check_links.py"), self.vault], stdout=subprocess.PIPE, encoding="utf-8")
        self.assertEqual(r.returncode, 1)
        self.assertIn("BROKEN", r.stdout)


class ClaudeTest(unittest.TestCase):
    """The page runs Claude Code in the vault. A fake claude stands in, so nothing is spent."""
    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.mkdtemp(prefix="edu4self-claude-")
        cls.vault, cls.env = make_vault(cls.tmp)
        cls.log = os.path.join(cls.tmp, "claude-calls.jsonl")
        os.environ["EDU4SELF_CLAUDE"] = os.path.join(ENGINE, "tests", "fake_claude.py")
        os.environ["FAKE_CLAUDE_LOG"] = cls.log
        cls.port = free_port()
        cls.httpd = server.make_server(cls.vault, cls.port)
        threading.Thread(target=cls.httpd.serve_forever, daemon=True).start()

    @classmethod
    def tearDownClass(cls):
        cls.httpd.shutdown()
        cls.httpd.server_close()
        for k in ("EDU4SELF_CLAUDE", "FAKE_CLAUDE_LOG", "FAKE_CLAUDE_SLEEP", "FAKE_CLAUDE_FAIL"):
            os.environ.pop(k, None)
        shutil.rmtree(cls.tmp, ignore_errors=True)

    req = ServerTest.req

    def wait_idle(self, timeout=10):
        end = time.time() + timeout
        while time.time() < end:
            code, d, _ = self.req("GET", "/api/author")
            if not d["busy"]:
                return d
            time.sleep(0.05)
        self.fail("claude run never finished")

    def calls(self):
        with open(self.log, encoding="utf-8") as fh:
            return [json.loads(l) for l in fh if l.strip()]

    def call_with(self, marker):
        found = [call for call in self.calls()
                 if marker in call["args"][call["args"].index("-p") + 1]]
        self.assertTrue(found, "no claude call carrying %r" % marker)
        return found[-1]

    def test_grade_runs_claude_in_the_vault_and_checks_after(self):
        sub = {"topic": "how-learning-works", "task": "hlw-lesson-01", "kind": "answers", "fields": {"1": "x"}, "confidence": "solid"}
        self.assertEqual(self.req("POST", "/api/inbox", sub)[0], 201)
        code, d, _ = self.req("GET", "/api/author")
        self.assertTrue(d["available"])
        code, d, _ = self.req("POST", "/api/author", {"kind": "grade"})
        self.assertEqual(code, 202, d)
        d = self.wait_idle()
        kinds = [e["kind"] for e in d["events"]]
        self.assertIn("tool", kinds)
        self.assertIn("text", kinds)
        self.assertEqual(kinds[-1], "check", kinds)
        self.assertIn("OK", d["events"][-1]["text"])
        self.assertTrue(any(e["kind"] == "done" for e in d["events"]))
        # what Claude wrote is what the dashboard shows
        code, st, _ = self.req("GET", "/api/state")
        self.assertEqual(st["inbox"]["pending"], [])
        call = self.call_with("check my inbox")
        self.assertEqual(os.path.realpath(call["cwd"]), os.path.realpath(self.vault))
        # locked down, because a lesson Claude grades may come from a stranger (see claude_args)
        args = call["args"]
        flag = lambda f: args[args.index(f) + 1].split(",")
        self.assertEqual(args[args.index("--permission-mode") + 1], "acceptEdits")
        self.assertNotIn("--dangerously-skip-permissions", args)
        allowed, denied = flag("--allowedTools"), flag("--disallowedTools")
        # no bare file tools: a bare "Write" or "Read" rule means any path on the computer
        for bare in ("Read", "Edit", "Write", "MultiEdit", "Glob", "Grep", "Bash"):
            self.assertNotIn(bare, allowed)
        self.assertFalse(any(a.startswith("Bash") for a in allowed), allowed)
        self.assertIn("Bash", denied)
        for f in ("CLAUDE.md", ".claude/**", ".mcp.json", "_system/edu_trace.py", "**/trace/**"):   # the record and its helper too
            self.assertIn("Write(./%s)" % f, denied)
            self.assertIn("Edit(./%s)" % f, denied)
        self.assertNotIn("WebFetch", allowed)      # grading: nothing it reads can leave
        self.assertIn("WebFetch", denied)
        self.assertIn("--strict-mcp-config", args)

    def test_a_grade_run_lets_the_engine_decide_the_pass(self):
        os.environ.update(FAKE_CLAUDE_PASS_IF="all-points-here")
        try:
            sub = {"topic": "how-learning-works", "task": "hlw-lesson-01", "kind": "answers", "fields": {"1": "half of it"},
                   "confidence": "solid"}
            code, d, _ = self.req("POST", "/api/inbox", sub)
            self.assertEqual(code, 201, d)
            self.assertEqual(self.req("POST", "/api/author", {"kind": "grade"})[0], 202)
            d = self.wait_idle()
        finally:
            os.environ.pop("FAKE_CLAUDE_PASS_IF", None)
        texts = [e["text"] for e in d["events"] if e["kind"] == "check"]
        self.assertFalse(any(t.startswith("Not passed:") for t in texts), texts)
        self.assertEqual(texts[-1], "Check OK", texts)
        _, st, _ = self.req("GET", "/api/state")
        h = [x for t in st["state"]["topics"] for x in t["history"]
             if x.get("detail") == "Graded by the fake tutor."][-1]
        self.assertIs(h["evidence"], False)

    def test_first_try_grade_is_grade_only_and_fenced(self):
        # nothing to grade yet: refused, nothing runs
        before = len(self.calls()) if os.path.exists(self.log) else 0
        code, d, _ = self.req("POST", "/api/author", {"kind": "first"})
        self.assertEqual(code, 409, d)
        self.assertEqual(len(self.calls()) if os.path.exists(self.log) else 0, before)
        other = {"topic": "how-learning-works", "task": "hlw-lesson-01", "kind": "answers", "fields": {"1": "x"}, "confidence": "solid"}
        first = {"topic": "how-learning-works", "task": "first-try", "kind": "answers", "fields": {"Why?": "recall sticks"}, "confidence": "shaky"}
        _, o, _ = self.req("POST", "/api/inbox", other)
        _, f, _ = self.req("POST", "/api/inbox", first)
        code, d, _ = self.req("POST", "/api/author", {"kind": "first"})
        self.assertEqual(code, 202, d)
        d = self.wait_idle()
        self.assertEqual(d["events"][-1]["kind"], "check")
        self.assertIn("OK", d["events"][-1]["text"])
        args = self.call_with("first-try")["args"]
        prompt = args[args.index("-p") + 1]
        self.assertIn("first-try", prompt)
        self.assertIn("don't change PLAN.md", prompt)
        self.assertNotIn("check my inbox\"", prompt.split("Leave")[0])   # it isn't the full grading run
        self.assertIn("WebFetch", args[args.index("--disallowedTools") + 1].split(","))   # fenced like grading
        self.assertNotIn("WebFetch", args[args.index("--allowedTools") + 1].split(","))
        self.assertNotIn("--resume", args)   # never joins the chat's conversation
        # only the first try was acknowledged; the other answer still waits for check my inbox
        _, st, _ = self.req("GET", "/api/state")
        self.assertEqual([e["id"] for e in st["inbox"]["pending"]], [o["id"]])
        self.assertNotIn(f["id"], [e["id"] for e in st["inbox"]["pending"]])
        self.req("POST", "/api/author", {"kind": "grade"}); self.wait_idle()   # leave the inbox empty for the other tests

    def test_chat_keeps_one_conversation_until_reset(self):
        self.assertEqual(self.req("POST", "/api/author/reset", {})[0], 200)
        self.assertEqual(self.req("POST", "/api/author", {"kind": "chat", "text": "hello"})[0], 202)
        first = self.wait_idle()
        self.assertTrue(any(e["kind"] == "you" and e["text"] == "hello" for e in first["events"]))
        self.assertEqual(self.req("POST", "/api/author", {"kind": "chat", "text": "and again"})[0], 202)
        self.wait_idle()
        a, b = self.calls()[-2:]
        self.assertNotIn("--resume", a["args"])
        self.assertIn("WebFetch", a["args"][a["args"].index("--allowedTools") + 1].split(","))   # chat may look things up
        self.assertIn("--resume", b["args"])
        self.assertEqual(self.req("POST", "/api/author/reset", {})[0], 200)
        self.assertEqual(self.req("POST", "/api/author", {"kind": "chat", "text": "fresh"})[0], 202)
        self.wait_idle()
        self.assertNotIn("--resume", self.calls()[-1]["args"])

    def test_a_new_topic_starts_a_fresh_conversation_with_the_new_topic_skill(self):
        self.assertEqual(self.req("POST", "/api/author", {"kind": "chat", "text": "warm up"})[0], 202)
        self.wait_idle()
        self.assertEqual(self.req("POST", "/api/author", {"kind": "topic", "text": "Spanish for a move to Madrid"})[0], 202)
        self.wait_idle()
        call = self.calls()[-1]
        prompt = call["args"][call["args"].index("-p") + 1]
        self.assertIn("new-topic skill", prompt)   # edu4self's own skill, which Claude can start by itself
        self.assertNotIn("teach", prompt)          # no outside skill to fall back on
        self.assertIn("Spanish for a move to Madrid", prompt)
        self.assertNotIn("--resume", call["args"])

    def test_one_run_at_a_time_and_bad_requests(self):
        os.environ["FAKE_CLAUDE_SLEEP"] = "0.6"
        try:
            self.assertEqual(self.req("POST", "/api/author", {"kind": "chat", "text": "slow"})[0], 202)
            code, d, _ = self.req("POST", "/api/author", {"kind": "grade"})
            self.assertEqual(code, 409)
            self.assertIn("busy", d["error"])
            self.wait_idle()
        finally:
            os.environ.pop("FAKE_CLAUDE_SLEEP")
        self.assertEqual(self.req("POST", "/api/author", {"kind": "dance"})[0], 400)
        self.assertEqual(self.req("POST", "/api/author", {"kind": "chat", "text": ""})[0], 400)
        self.assertEqual(self.req("POST", "/api/author", {"kind": "chat", "text": "x" * 5001})[0], 400)
        # another site, or a sandboxed page, can't start the agent
        code, _, _ = self.req("POST", "/api/author", {"kind": "grade"}, headers={"Origin": "null"})
        self.assertEqual(code, 403)
        code, _, _ = self.req("GET", "/api/author", headers={"Origin": "null"})
        self.assertEqual(code, 403)

    def test_a_failed_run_says_so(self):
        self.login_env()
        os.environ["FAKE_CLAUDE_FAIL"] = "1"
        try:
            self.assertEqual(self.req("POST", "/api/author", {"kind": "chat", "text": "break"})[0], 202)
            d = self.wait_idle()
        finally:
            os.environ.pop("FAKE_CLAUDE_FAIL")
        self.assertTrue(any(e["kind"] == "error" for e in d["events"]), d["events"])
        self.assertEqual(self.check_calls().count(["auth", "status"]), 2, "a failed run asks about the login again (it may have run out)")

    def test_no_claude_installed(self):
        old = os.environ["EDU4SELF_CLAUDE"]
        os.environ["EDU4SELF_CLAUDE"] = os.path.join(self.tmp, "nope")
        try:
            self.assertFalse(self.req("GET", "/api/author")[1]["available"])
            self.assertEqual(self.req("POST", "/api/author", {"kind": "grade"})[0], 503)
        finally:
            os.environ["EDU4SELF_CLAUDE"] = old

    def check_calls(self):
        if not os.path.exists(self.check_log):
            return []
        with open(self.check_log, encoding="utf-8") as fh:
            return [json.loads(l) for l in fh if l.strip()]

    def login_env(self, **env):
        """Run the login check against the fake with these settings, from a clean cache."""
        self.check_log = os.path.join(self.tmp, "check-calls-%s.jsonl" % self.id().rsplit(".", 1)[-1])
        env["FAKE_CLAUDE_CHECK_LOG"] = self.check_log
        for k, v in env.items():
            os.environ[k] = v
        self.addCleanup(lambda: [os.environ.pop(k, None) for k in env])
        server.LOGIN.update(cmd=None, at=0.0, logged_in=None)
        self.addCleanup(server.LOGIN.update, cmd=None, at=0.0, logged_in=None)

    def test_signed_in_claude_is_ready_and_polls_share_one_check(self):
        self.login_env()
        d = self.req("GET", "/api/author")[1]
        self.assertEqual((d["available"], d["logged_in"], d["problem"]), (True, True, None))
        for _ in range(5):
            self.req("GET", "/api/author")
        self.assertEqual(self.check_calls(), [["--help"], ["auth", "status"]], "one check for six polls")
        # a forced re-check (the page got focus) runs again, but not more than once every few seconds
        server.LOGIN["at"] -= server.LOGIN_RECHECK + 1
        self.req("GET", "/api/author?recheck=1")
        self.req("GET", "/api/author?recheck=1")
        self.assertEqual(len(self.check_calls()), 4)

    def test_signed_out_claude_says_so_and_wont_start(self):
        self.login_env(FAKE_CLAUDE_SIGNED_OUT="1")
        d = self.req("GET", "/api/author")[1]
        self.assertEqual((d["available"], d["logged_in"], d["problem"]), (True, False, "signed_out"))
        code, d, _ = self.req("POST", "/api/author", {"kind": "chat", "text": "hi"})
        self.assertEqual(code, 503)
        self.assertIn("claude auth login", d["error"])
        self.assertFalse(os.path.exists(self.log) and any("hi" in c["args"] for c in self.calls()), "no run was started")
        # signing in is picked up by the next start, without waiting for the cache
        os.environ.pop("FAKE_CLAUDE_SIGNED_OUT")
        server.LOGIN["at"] -= server.LOGIN_RECHECK + 1
        self.assertEqual(self.req("POST", "/api/author", {"kind": "chat", "text": "signed in now"})[0], 202)
        self.wait_idle()
        self.assertIsNone(self.req("GET", "/api/author")[1]["problem"])

    def test_a_claude_without_auth_status_is_never_handed_it_as_a_prompt(self):
        self.login_env(FAKE_CLAUDE_OLD="1")
        before = len(self.calls()) if os.path.exists(self.log) else 0
        d = self.req("GET", "/api/author")[1]
        self.assertEqual((d["available"], d["logged_in"], d["problem"]), (True, None, None), "unknown counts as usable")
        self.assertEqual(self.check_calls(), [["--help"]])
        self.assertEqual(len(self.calls()) if os.path.exists(self.log) else 0, before, "no run was started")

    def test_missing_claude_is_reported_without_starting_anything(self):
        self.login_env()
        old = os.environ["EDU4SELF_CLAUDE"]
        os.environ["EDU4SELF_CLAUDE"] = os.path.join(self.tmp, "nope")
        try:
            d = self.req("GET", "/api/author")[1]
        finally:
            os.environ["EDU4SELF_CLAUDE"] = old
        self.assertEqual((d["available"], d["problem"]), (False, "missing"))
        self.assertIn("not found", d["detail"])          # claude_cli's own words, for the page's note
        self.assertEqual(self.check_calls(), [])

    def test_vault_pages_are_sandboxed(self):
        # a lesson (maybe one someone shared) can't act as the dashboard: no API calls, no agent
        code, _, r = self.req("GET", "/vault/how-learning-works/lessons/0001-retrieval-beats-rereading.html")
        self.assertEqual(code, 200)
        self.assertIn("sandbox", r.getheader("Content-Security-Policy") or "")

    def test_sandboxed_pages_can_load_their_own_fonts_and_nothing_else_cross_origin(self):
        # a sandboxed lesson's origin is "null"; browsers fetch fonts with CORS, so without this the
        # maths in a lesson falls back to plain fonts
        assets = os.path.join(self.vault, "how-learning-works", "assets")
        with open(os.path.join(assets, "Math.woff2"), "wb") as fh:
            fh.write(b"wOF2 not really a font")
        acao = lambda path, origin: self.req("GET", path, headers={"Origin": origin})[2].getheader("Access-Control-Allow-Origin")
        self.assertEqual(acao("/vault/how-learning-works/assets/Math.woff2", "null"), "null")
        self.assertIsNone(acao("/vault/how-learning-works/assets/Math.woff2", "https://example.com"), "other sites: no")
        self.assertIsNone(acao("/vault/how-learning-works/assets/quiz.js", "null"), "fonts only")


class CliTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="edu4self-cli-")

    def tearDown(self):
        shutil.rmtree(self.tmp, ignore_errors=True)

    def test_doctor_finds_the_plugins_own_skills(self):
        cli, home = load_cli(), os.path.join(self.tmp, "claude")
        old = os.environ.get("CLAUDE_CONFIG_DIR")
        os.environ["CLAUDE_CONFIG_DIR"] = home
        try:
            self.assertFalse(cli.lesson_skill_found())
            for skill in ("skills/write-lesson", "skills/check-inbox"):   # a lone skill is not the plugin
                os.makedirs(os.path.join(home, "plugins/cache/edu4self/edu4self/1.3.0", skill))
                open(os.path.join(home, "plugins/cache/edu4self/edu4self/1.3.0", skill, "SKILL.md"), "w", encoding="utf-8").close()
                self.assertEqual(cli.lesson_skill_found(), skill.endswith("check-inbox"))
        finally:
            if old is None:
                os.environ.pop("CLAUDE_CONFIG_DIR", None)
            else:
                os.environ["CLAUDE_CONFIG_DIR"] = old

    def test_init_writes_a_working_vault_and_remembers_it(self):
        vault, env = make_vault(self.tmp)
        self.assertEqual(read_json(os.path.join(self.tmp, "cfg", "settings.json"))["vault"], vault)
        with open(os.path.join(vault, "CLAUDE.md"), encoding="utf-8") as fh:
            claude = fh.read()
        with open(os.path.join(vault, "AGENTS.md"), encoding="utf-8") as fh:
            agents = fh.read()
        self.assertNotIn("{{", claude)
        self.assertIn("docs/PROTOCOL.md", claude)
        self.assertEqual(claude, agents)
        r = subprocess.run([sys.executable, CLI, "check"], env=env, stdout=subprocess.PIPE, encoding="utf-8")
        self.assertEqual(r.returncode, 0, r.stdout)

    def test_home_note_links_the_port_the_vault_was_made_for(self):
        vault, env = make_vault(self.tmp, "--port", "4801")
        with open(os.path.join(vault, "Home.md"), encoding="utf-8") as fh:
            home = fh.read()
        self.assertIn("http://127.0.0.1:4801", home)
        self.assertNotIn("{{", home)

    def test_check_catches_a_bad_config(self):
        # an agent that hand-edits config.json must hear about a mistake; the dashboard would
        # otherwise fall back to defaults without a word
        vault, env = make_vault(self.tmp)
        cfg_path = os.path.join(vault, "_system", "config.json")
        check = lambda: subprocess.run([sys.executable, CLI, "check"], env=env, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, encoding="utf-8")
        with open(cfg_path, "w", encoding="utf-8") as fh:
            json.dump({"name": "Kim", "goals": {"day_minutes": 5}}, fh)
        r = check()
        self.assertNotEqual(r.returncode, 0, r.stdout)
        self.assertIn("daily goal", r.stdout)
        with open(cfg_path, "w", encoding="utf-8") as fh:
            fh.write("{not json")
        self.assertNotEqual(check().returncode, 0)
        with open(cfg_path, "w", encoding="utf-8") as fh:
            json.dump({"name": "Kim", "goals": {"day_minutes": 90}, "bar": {"names": [["The Night Shift", ""]]}}, fh)
        r = check()
        self.assertEqual(r.returncode, 0, r.stdout)

    def test_a_new_vault_starts_with_a_running_plan(self):
        vault, _ = make_vault(self.tmp)
        with open(os.path.join(vault, "PLAN.md"), encoding="utf-8") as fh:
            plan = fh.read()
        self.assertNotIn("{{", plan)
        self.assertIn("Retrieval beats rereading", plan, "the plan lists the example topic's units")
        with open(os.path.join(vault, "CLAUDE.md"), encoding="utf-8") as fh:
            claude = fh.read()
        self.assertIn("PLAN.md", claude, "the tutor is told to keep it")
        self.assertIn("two units fully written", claude, "and to stay two units ahead")
        empty, _ = make_vault(os.path.join(self.tmp, "b"), "--no-example")
        with open(os.path.join(empty, "PLAN.md"), encoding="utf-8") as fh:
            plan = fh.read()
        self.assertNotIn("How learning works", plan, "no units from a topic that isn't there")
        self.assertNotIn("{{", plan)
        self.assertIn("## Changes", plan)

    def test_init_refuses_a_folder_with_files_in_it(self):
        vault, env = make_vault(self.tmp)
        r = subprocess.run([sys.executable, CLI, "init", vault], env=env, stdout=subprocess.PIPE, stderr=subprocess.PIPE, encoding="utf-8")
        self.assertNotEqual(r.returncode, 0)
        self.assertIn("isn't empty", r.stderr)

    def test_no_example(self):
        vault, env = make_vault(self.tmp, "--no-example")
        self.assertFalse(os.path.exists(os.path.join(vault, "how-learning-works")))
        self.assertFalse(os.path.exists(os.path.join(vault, "_system", "keys", "how-learning-works")), "nor its answer keys")
        self.assertEqual(read_json(os.path.join(vault, "_system", "state.json"))["topics"], [])
        self.assertEqual(subprocess.run([sys.executable, CLI, "check"], env=env, stdout=subprocess.PIPE).returncode, 0)

    def test_service_files_point_at_this_engine_and_vault(self):
        cli = load_cli()
        plist = cli.launchd_plist("/tmp/my vault & co", 4800)
        self.assertIn("<string>/tmp/my vault &amp; co</string>", plist)
        self.assertIn(os.path.join(APP, "server.py"), plist)
        self.assertIn("<string>4800</string>", plist)
        unit = cli.systemd_unit("/tmp/my vault", 4800)
        self.assertIn('--vault "/tmp/my vault" --port 4800', unit)

    def test_service_can_find_claude(self):
        # a service starts with a bare PATH; the files must carry the folder claude lives in
        bin_dir = os.path.join(self.tmp, "my bin")
        os.makedirs(bin_dir)
        fake = os.path.join(bin_dir, "claude")
        with open(fake, "w", encoding="utf-8") as fh:
            fh.write("#!/bin/sh\n")
        os.chmod(fake, 0o755)
        old = os.environ["PATH"]
        os.environ["PATH"] = bin_dir + os.pathsep + old
        try:
            cli = load_cli()
            plist = cli.launchd_plist("/tmp/v", 4800)
            unit = cli.systemd_unit("/tmp/v", 4800)
        finally:
            os.environ["PATH"] = old
        m = re.search(r"<key>PATH</key>\s*<string>([^<]*)</string>", plist)
        self.assertTrue(m, plist)
        self.assertEqual(m.group(1).split(os.pathsep)[0], bin_dir)
        self.assertIn('Environment="PATH=%s' % bin_dir.replace("\\", "\\\\"), unit)    # systemd wants backslashes doubled
        plistlib.loads(plist.encode())   # still a valid plist


class SetupPluginTest(unittest.TestCase):
    """setup installs the tutor plugin itself, and doctor asks claude whether it's there. A fake claude stands in."""
    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="edu4self-plugin-")
        self.log = os.path.join(self.tmp, "calls.jsonl")
        self.state = os.path.join(self.tmp, "plugins.json")
        self.env = dict(os.environ, EDU4SELF_CONFIG_HOME=os.path.join(self.tmp, "cfg"), HOME=self.tmp,
                        CLAUDE_CONFIG_DIR=os.path.join(self.tmp, "claude"), FAKE_CLAUDE_LOG=self.log, FAKE_PLUGIN_STATE=self.state,
                        EDU4SELF_CLAUDE=os.path.join(ENGINE, "tests", "fake_claude_plugin.py"),
                        EDU4SELF_NO_UPDATE_CHECK="1")
        self.env.pop("FAKE_PLUGIN_FAIL", None)
        self.runs = 0

    def tearDown(self):
        shutil.rmtree(self.tmp, ignore_errors=True)

    def setup(self, *extra):
        self.runs += 1
        vault = os.path.join(self.tmp, "vault%d" % self.runs)
        r = subprocess.run([sys.executable, CLI, "setup", "--vault", vault, "--name", "T", "--no-service", "--no-open",
                            *extra], env=self.env, stdin=subprocess.DEVNULL,
                           stdout=subprocess.PIPE, stderr=subprocess.PIPE, encoding="utf-8")
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        return r.stdout

    def doctor(self):
        r = subprocess.run([sys.executable, CLI, "doctor", "--port", str(free_port())], env=self.env, stdin=subprocess.DEVNULL,
                           stdout=subprocess.PIPE, stderr=subprocess.PIPE, encoding="utf-8")
        return [l for l in r.stdout.splitlines() if "tutor skills" in l or "edu4self plugin" in l]

    def calls(self):
        if not os.path.exists(self.log):
            return []
        with open(self.log, encoding="utf-8") as fh:
            return [json.loads(l)["args"] for l in fh if l.strip()]

    def changes(self):
        return [a for a in self.calls() if "--json" not in a]

    def test_fresh_install_runs_both_commands_in_order_then_checks(self):
        out = self.setup()
        self.assertEqual(self.changes(), [["plugin", "marketplace", "add", "chillax97/edu4self"], ["plugin", "install", "edu4self@edu4self"]])
        self.assertEqual(self.calls()[-1], ["plugin", "list", "--json"], "checked after installing")
        self.assertIn("Successfully installed plugin", out, "claude's own output is shown")
        self.assertIn("the tutor plugin is installed and enabled", out)
        self.assertNotIn("Give Claude the tutor skills", out, "no step left to do by hand")
        self.assertIn("1. Start the dashboard", out, "the first step left is starting it (--no-service), not the plugin")
        self.assertEqual(len(self.doctor()), 1)
        self.assertIn("✓", self.doctor()[0])

    def test_setup_twice_says_it_is_already_there(self):
        self.setup()
        n = len(self.changes())
        out = self.setup()
        self.assertEqual(len(self.changes()), n, "nothing installed twice")
        self.assertIn("already installed", out)

    def test_marketplace_already_added_only_installs(self):
        write_json(self.state, {"marketplaces": ["edu4self"], "plugins": []})
        out = self.setup()
        self.assertEqual(self.changes(), [["plugin", "install", "edu4self@edu4self"]])
        self.assertIn("marketplace is already added", out)

    def test_disabled_plugin_is_enabled_and_doctor_tells_the_truth(self):
        write_json(self.state, {"marketplaces": ["edu4self"], "plugins": [{"id": "edu4self@edu4self", "enabled": False}]})
        self.assertIn("✗", self.doctor()[0])
        self.assertIn("disabled", self.doctor()[0])
        self.setup()
        self.assertEqual(self.changes(), [["plugin", "enable", "edu4self@edu4self"]])
        self.assertIn("✓", self.doctor()[0])

    def test_failed_install_prints_the_commands_and_setup_still_succeeds(self):
        self.env["FAKE_PLUGIN_FAIL"] = "install"
        out = self.setup()
        self.assertIn("network error", out)
        self.assertIn("didn't install", out)
        self.assertIn("claude plugin marketplace add chillax97/edu4self", out)
        self.assertIn("claude plugin install edu4self@edu4self", out)
        self.assertIn("1. Give Claude the tutor skills", out)
        line = self.doctor()[0]
        self.assertIn("✗", line)
        self.assertIn("claude plugin install edu4self@edu4self", line)

    def test_no_agent_prints_the_steps_and_names_the_agents(self):
        for key in ("EDU4SELF_CLAUDE", "EDU4SELF_CODEX", "EDU4SELF_GEMINI"):
            self.env[key] = os.path.join(self.tmp, "no-such-agent")
        out = self.setup()
        self.assertEqual(self.calls(), [])
        self.assertIn("No coding agent found", out)
        self.assertIn("claude plugin install edu4self@edu4self", out)
        self.assertNotIn("Install the tutor plugin now", out)

    def test_a_question_with_no_input_takes_the_default(self):
        # Windows calls the NUL device a terminal, so isatty() says yes and input() then meets end of file
        import builtins, io
        from unittest import mock
        cli = load_cli()
        tty = mock.Mock(isatty=lambda: True)
        with mock.patch.object(sys, "stdin", tty), mock.patch.object(builtins, "input", side_effect=EOFError), \
                mock.patch.object(sys, "stdout", io.StringIO()):
            self.assertEqual(cli.ask("Install the tutor plugin now? (y/n)", "y"), "y")

    def test_no_plugin_flag_runs_nothing(self):
        out = self.setup("--no-plugin")
        self.assertEqual(self.calls(), [])
        self.assertIn("1. Give Claude the tutor skills", out)
        self.assertIn("✗", self.doctor()[0])


class DoctorLoginTest(unittest.TestCase):
    """doctor reports the Claude Code login with the dashboard's own check (server.claude_ready). The fake plays
    a Claude Code that's signed in, signed out, too old to say, or missing; no account or network is used."""
    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="edu4self-doctor-")
        self.env = dict(os.environ, EDU4SELF_CONFIG_HOME=os.path.join(self.tmp, "cfg"), HOME=self.tmp,
                        CLAUDE_CONFIG_DIR=os.path.join(self.tmp, "claude"), FAKE_CLAUDE_LOG=os.path.join(self.tmp, "runs.jsonl"),
                        EDU4SELF_CLAUDE=os.path.join(ENGINE, "tests", "fake_claude.py"),
                        EDU4SELF_NO_UPDATE_CHECK="1")
        for k in ("FAKE_CLAUDE_SIGNED_OUT", "FAKE_CLAUDE_OLD"):
            self.env.pop(k, None)

    def tearDown(self):
        shutil.rmtree(self.tmp, ignore_errors=True)

    def doctor(self, **env):
        r = subprocess.run([sys.executable, CLI, "doctor", "--port", str(free_port())], env=dict(self.env, **env),
                           stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.PIPE, encoding="utf-8")
        login = [l.strip() for l in r.stdout.splitlines() if "signed in" in l or "login" in l.lower() and "service" not in l]
        return login, r.stdout

    def test_signed_in(self):
        login, _ = self.doctor()
        self.assertEqual(login, ["✓ Claude Code is signed in"])

    def test_signed_out_names_the_fix_and_counts_as_a_problem(self):
        login, out = self.doctor(FAKE_CLAUDE_SIGNED_OUT="1")
        self.assertEqual(len(login), 1)
        self.assertTrue(login[0].startswith("✗"), login)
        self.assertIn("claude auth login", login[0])
        problems = int(re.search(r"(\d+) things? to fix", out).group(1))
        self.assertGreater(problems, int(re.search(r"(\d+) things? to fix", self.doctor()[1]).group(1)), "one more thing to fix than signed in")

    def test_too_old_to_say_is_unknown_and_never_asked_auth_status(self):
        login, _ = self.doctor(FAKE_CLAUDE_OLD="1")
        self.assertEqual(len(login), 1)
        self.assertTrue(login[0].startswith("–"), login)
        self.assertIn("unknown", login[0])
        runs = []
        if os.path.exists(self.env["FAKE_CLAUDE_LOG"]):
            with open(self.env["FAKE_CLAUDE_LOG"], encoding="utf-8") as fh:
                runs = [json.loads(l)["args"] for l in fh if l.strip()]
        self.assertNotIn(["auth", "status"], runs, "an old Claude Code would read it as a prompt")

    def test_missing_claude_has_no_login_line(self):
        login, out = self.doctor(EDU4SELF_CLAUDE=os.path.join(self.tmp, "no-such-claude"))
        self.assertEqual(login, [])
        self.assertIn("Claude Code not found", out)

    def test_doctor_uses_the_servers_check(self):
        cli = load_cli()
        import server
        from unittest import mock
        for logged_in, mark in ((True, "✓"), (False, "✗"), (None, "–")):
            with mock.patch.object(server, "claude_ready", return_value={"installed": True, "logged_in": logged_in}) as ready:
                self.assertEqual(cli.login_line()[0], mark)
                ready.assert_called_once()


class RepoTest(unittest.TestCase):
    """Copies and version numbers that must agree across the repo."""

    def test_plugin_protocol_matches_docs(self):
        with open(os.path.join(ENGINE, "docs", "PROTOCOL.md"), encoding="utf-8") as a, open(os.path.join(ENGINE, "plugin", "skills", "check-inbox", "PROTOCOL.md"), encoding="utf-8") as b:
            self.assertEqual(a.read(), b.read(), "run: cp docs/PROTOCOL.md plugin/skills/check-inbox/PROTOCOL.md")

    def test_versions_agree(self):
        plugin = read_json(os.path.join(ENGINE, "plugin", ".claude-plugin", "plugin.json"))
        self.assertEqual(plugin["version"], server.VERSION)
        with open(os.path.join(ENGINE, "CHANGELOG.md"), encoding="utf-8") as fh:
            self.assertIn("## %s" % server.VERSION, fh.read())

    def test_marketplace_points_at_the_plugin(self):
        m = read_json(os.path.join(ENGINE, ".claude-plugin", "marketplace.json"))
        entry = m["plugins"][0]
        self.assertEqual(entry["name"], read_json(os.path.join(ENGINE, entry["source"], ".claude-plugin", "plugin.json"))["name"])


if __name__ == "__main__":
    unittest.main()
