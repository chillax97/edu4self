"""What v2 removed stays removed: the old routes, config keys and --overrule."""
import datetime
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
ENGINE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
APP = os.path.join(ENGINE, "app")
CLI = os.path.join(ENGINE, "edu4self")
VALIDATE_SCRIPT = os.path.join(APP, "validate_state.py")
sys.path.insert(0, APP)
sys.path.insert(0, HERE)

import config_helpers  # noqa: E402
import server  # noqa: E402
from test_vault_migration import Step7TestBase  # noqa: E402

REMOVED_CONFIG_KEYS = ("view", "theme", "theme_lessons", "room_sounds", "gifts", "reminders", "bar", "music")

V1_CONFIG = {
    "name": "Alex",
    "view": "bar",
    "theme": "bar",
    "theme_lessons": False,
    "room_sounds": True,
    "gifts": True,
    "reminders": {"mail": True},
    "goals": {"day_minutes": 125, "week_days": 5},
    "water": {"every": 30},
    "streak": {"rest_days": ["sat", "sun"]},
    "blocks": {
        "presets": [25, 45],
        "kinds": [{"id": "lessons", "label": "Deep Study", "color": "lesson"}],
    },
    "obsidian": {"enabled": True, "vault": "study"},
    "bar": {"names": [["Old Bar", "old line"]], "voices": {}, "gags": True, "lines": []},
    "music": {"source": "file", "files": [{"file": "missing.mp3", "title": "Missing"}]},
}

LEGACY_KEEPSAKES = {
    "version": 1,
    "items": [{
        "id": "day-2026-10-20", "kind": "day", "ts": "2026-10-20T18:00:00+00:00",
        "date": "2026-10-20", "minutes": 90, "theme": "bar", "name": "bottle cap",
        "art": "bar-day-12345678", "won": "2026-11-01T10:00:00+00:00", "backfill": True, "gift": None,
    }],
    "art": {"bar-day-12345678": "<svg viewBox='0 0 10 10'></svg>"},
}


def free_port():
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


def read_text(path):
    with open(path, encoding="utf-8") as fh:
        return fh.read()


def read_bytes(path):
    with open(path, "rb") as fh:
        return fh.read()


def read_json(path):
    with open(path, encoding="utf-8") as fh:
        return json.load(fh)


def write_json(path, data):
    with open(path, "w", encoding="utf-8") as fh:
        json.dump(data, fh)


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


def init_vault(tmp, name="Tester", port=None):
    env = clean_env(tmp)
    vault = os.path.join(tmp, "vault")
    port = free_port() if port is None else port
    r = run_cli(["init", vault, "--name", name, "--port", str(port)], env)
    if r.returncode != 0:
        raise RuntimeError("init failed: %s%s" % (r.stdout, r.stderr))
    return vault, env


class VaultServerMixin:
    @classmethod
    def start_server(cls):
        cls.port = free_port()
        cls.vault, cls.env = init_vault(cls.tmp, port=cls.port)
        cls.httpd = server.make_server(cls.vault, cls.port)
        cls.addClassCleanup(cls.httpd.server_close)
        cls.addClassCleanup(cls.httpd.shutdown)
        threading.Thread(target=cls.httpd.serve_forever, daemon=True).start()

    def request(self, method, path, body=None, headers=None, raw=None):
        conn = http.client.HTTPConnection("127.0.0.1", self.port, timeout=10)
        hdrs = {"Host": "127.0.0.1:%d" % self.port}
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


class DeletedRoutesTest(VaultServerMixin, unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.mkdtemp(prefix="edu4self-v2-routes-")
        cls.addClassCleanup(shutil.rmtree, cls.tmp, ignore_errors=True)
        cls.start_server()

    def test_get_api_themes_is_404(self):
        code, _, _ = self.request("GET", "/api/themes")
        self.assertEqual(code, 404)

    def test_get_api_theme_is_404(self):
        code, _, _ = self.request("GET", "/api/theme?id=bar")
        self.assertEqual(code, 404)

    def test_get_theme_lesson_css_is_404(self):
        code, _, _ = self.request("GET", "/theme/lesson.css")
        self.assertEqual(code, 404)

    def test_get_music_is_404(self):
        code, _, _ = self.request("GET", "/music")
        self.assertEqual(code, 404)

    def test_post_api_music_is_404(self):
        code, _, _ = self.request(
            "POST", "/api/music", raw=b"ID3" + b"\0" * 64,
            headers={"Content-Type": "audio/mpeg", "X-Filename": "song.mp3"},
        )
        self.assertEqual(code, 404)

    def test_get_card_is_404(self):
        code, _, _ = self.request("GET", "/card?id=day-2026-11-01")
        self.assertEqual(code, 404)

    def test_post_api_presence_is_404(self):
        code, _, _ = self.request("POST", "/api/presence", {"block_until": None})
        self.assertEqual(code, 404)


class KeptRoutesTest(VaultServerMixin, unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.mkdtemp(prefix="edu4self-v2-kept-")
        cls.addClassCleanup(shutil.rmtree, cls.tmp, ignore_errors=True)
        cls.start_server()

    def test_root_page_is_html(self):
        code, data, resp = self.request("GET", "/")
        self.assertEqual(code, 200)
        self.assertTrue(resp.getheader("Content-Type", "").startswith("text/html"))
        self.assertTrue(data)

    def test_health_is_ok(self):
        code, data, _ = self.request("GET", "/api/health")
        self.assertEqual(code, 200)
        self.assertIs(self.json_body(data)["ok"], True)

    def test_state_has_core_keys_and_no_reminders(self):
        code, data, _ = self.request("GET", "/api/state")
        self.assertEqual(code, 200)
        payload = self.json_body(data)
        for key in ("state", "inbox", "blocks", "config", "keepsakes", "derived"):
            self.assertIn(key, payload)
        self.assertNotIn("reminders", payload)

    def test_config_has_defaults_without_removed_keys(self):
        code, data, _ = self.request("GET", "/api/config")
        self.assertEqual(code, 200)
        payload = self.json_body(data)
        self.assertIn("config", payload)
        self.assertIn("defaults", payload)
        self.assertIsNone(payload["error"])
        defaults = payload["defaults"]
        for key in ("name", "goals", "blocks", "streak", "water", "obsidian"):
            self.assertIn(key, defaults)
        for key in ("view", "theme", "theme_lessons", "room_sounds", "gifts", "reminders", "bar", "music"):
            self.assertNotIn(key, defaults)

    def test_post_block_creates_block(self):
        code, _, _ = self.request(
            "POST", "/api/blocks",
            {"block": "lessons", "minutes": 25, "started": "2026-11-28T10:00:00Z"},
        )
        self.assertEqual(code, 201)

    def test_post_inbox_note_creates_entry(self):
        code, _, _ = self.request(
            "POST", "/api/inbox",
            {"topic": "how-learning-works", "task": "note", "kind": "note", "note": "hello"},
        )
        self.assertEqual(code, 201)


class ConfigCompatTest(VaultServerMixin, unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.mkdtemp(prefix="edu4self-v2-config-")
        cls.addClassCleanup(shutil.rmtree, cls.tmp, ignore_errors=True)
        cls.start_server()

    def setUp(self):
        write_json(os.path.join(self.vault, "_system", "config.json"), V1_CONFIG)

    def test_v1_config_loads_without_error_and_preserves_settings(self):
        code, data, _ = self.request("GET", "/api/config")
        self.assertEqual(code, 200)
        payload = self.json_body(data)
        self.assertIsNone(payload["error"])
        cfg = payload["config"]
        self.assertEqual(cfg["name"], "Alex")
        self.assertEqual(cfg["goals"], config_helpers.section("goals", day_minutes=125, week_days=5))
        self.assertEqual(cfg["water"], config_helpers.section("water", every=30))
        self.assertEqual(cfg["streak"], config_helpers.section("streak", rest_days=["sat", "sun"]))
        self.assertEqual(cfg["blocks"]["presets"], [25, 45])
        self.assertEqual(cfg["blocks"]["kinds"][0]["label"], "Deep Study")
        self.assertEqual(cfg["obsidian"], config_helpers.section("obsidian", enabled=True, vault="study"))
        for key in REMOVED_CONFIG_KEYS:
            self.assertNotIn(key, cfg)

    def test_v1_config_save_persists_without_removed_keys(self):
        code, data, _ = self.request("GET", "/api/config")
        self.assertEqual(code, 200)
        cfg = self.json_body(data)["config"]
        code, _, _ = self.request("POST", "/api/config", {"config": cfg})
        self.assertEqual(code, 200)
        on_disk = read_json(os.path.join(self.vault, "_system", "config.json"))
        for key in REMOVED_CONFIG_KEYS:
            self.assertNotIn(key, on_disk)
        self.assertEqual(on_disk["name"], "Alex")
        self.assertEqual(on_disk["goals"], config_helpers.section("goals", day_minutes=125, week_days=5))
        self.assertEqual(on_disk["blocks"]["presets"], [25, 45])

    def test_v1_config_passes_check(self):
        r = run_cli(["check", "--vault", self.vault], self.env)
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)


class KeepsakesCompatTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="edu4self-v2-keepsakes-")
        self.addCleanup(shutil.rmtree, self.tmp, ignore_errors=True)
        self.system = os.path.join(self.tmp, "_system")
        os.makedirs(self.system)
        self.path = os.path.join(self.system, "keepsakes.json")
        write_json(self.path, LEGACY_KEEPSAKES)

    def blocks(self):
        def block(year, month, day, minutes):
            started = datetime.datetime(year, month, day, 12, 0).astimezone()
            ts = started.isoformat(timespec="seconds")
            return {"ts": ts, "started": ts, "block": "lessons", "minutes": minutes}
        return [block(2026, 10, 20, 90), block(2026, 11, 28, 60)]

    def sync(self):
        import keepsakes
        now = datetime.datetime(2026, 11, 28, 20, 0).astimezone()
        return keepsakes.sync(self.path, self.blocks(), day_minutes=60, week_days=4, now=now)

    def test_sync_returns_only_the_new_day(self):
        new = self.sync()
        self.assertEqual([item["id"] for item in new], ["day-2026-11-28"])

    def test_sync_preserves_legacy_and_shapes_new_item(self):
        import keepsakes
        new = self.sync()
        loaded = keepsakes.load(self.path)
        ids = [item["id"] for item in loaded["items"]]
        self.assertIn("day-2026-10-20", ids)
        self.assertIn("day-2026-11-28", ids)
        self.assertEqual(len(ids), len(set(ids)))
        item = [i for i in loaded["items"] if i["id"] == "day-2026-11-28"][0]
        self.assertEqual(item["kind"], "day")
        self.assertEqual(item["date"], "2026-11-28")
        self.assertEqual(item["minutes"], 60)
        self.assertNotEqual(item.get("gift"), "pending")
        self.assertEqual(new[0]["id"], "day-2026-11-28")


class ActivityTest(unittest.TestCase):
    def test_activity_module_provides_helpers(self):
        import activity
        for name in ("local_dt", "monday", "block_days", "last_activity", "away_step"):
            self.assertTrue(callable(getattr(activity, name, None)), name)

    def test_pick_recall_is_comeback_after_days_away(self):
        import progress
        now = datetime.datetime.now().astimezone()
        old = (now - datetime.timedelta(days=4)).isoformat(timespec="seconds")
        blocks = [{"ts": old, "started": old, "block": "lessons", "minutes": 25}]
        result = progress.pick_recall({"topics": []}, [], blocks, [], now)
        self.assertIs(result["comeback"], True)

    def test_pick_recall_is_not_comeback_when_recent(self):
        import progress
        now = datetime.datetime.now().astimezone()
        recent = now.isoformat(timespec="seconds")
        blocks = [{"ts": recent, "started": recent, "block": "lessons", "minutes": 25}]
        result = progress.pick_recall({"topics": []}, [], blocks, [], now)
        self.assertIs(result["comeback"], False)


class CliAfterPhase1Test(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="edu4self-v2-cli-")
        self.addCleanup(shutil.rmtree, self.tmp, ignore_errors=True)
        self.env = clean_env(self.tmp)

    def test_mail_setup_is_unknown(self):
        r = run_cli(["mail", "setup"], self.env, timeout=90)
        self.assertNotEqual(r.returncode, 0)

    def test_init_check_and_doctor(self):
        vault = os.path.join(self.tmp, "vault")
        r = run_cli(["init", vault, "--name", "Dev", "--port", "4899"], self.env)
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        r = run_cli(["check", "--vault", vault], self.env)
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        check_out = (r.stdout + r.stderr).lower()
        self.assertNotIn("themes/", check_out)
        self.assertNotIn("music", check_out)
        env = dict(self.env, EDU4SELF_CLAUDE=os.path.join(self.tmp, "no-claude"))
        r = run_cli(["doctor", "--vault", vault], env)
        self.assertIn(r.returncode, (0, 1))
        doctor_out = (r.stdout + r.stderr).lower()
        self.assertNotIn("traceback", doctor_out)
        for word in ("theme", "room", "mail", "reminder"):
            self.assertNotIn(word, doctor_out)

    def test_check_accepts_state_with_and_without_coach_voices(self):
        vault = os.path.join(self.tmp, "vault")
        r = run_cli(["init", vault, "--name", "Dev", "--port", "4899"], self.env)
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        path = os.path.join(vault, "_system", "state.json")
        state = read_json(path)
        state.setdefault("coach", {})
        state["coach"]["voices"] = [{"voice": "logic", "text": "One beat."}]
        write_json(path, state)
        r = run_cli(["check", "--vault", vault], self.env)
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        state = read_json(path)
        state["coach"].pop("voices", None)
        write_json(path, state)
        r = run_cli(["check", "--vault", vault], self.env)
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)


class OverruleRemovedTest(Step7TestBase):
    def test_cli_check_overrule_exits_2_as_unrecognized(self):
        vault = self.fresh_init_vault(name="overrule-cli")
        state_path = os.path.join(vault, "_system", "state.json")
        before = read_bytes(state_path)

        res = self.run_cli("check", "--overrule", "--vault", vault)
        self.assertEqual(res.returncode, 2, res.stdout + res.stderr)
        self.assertIn("--overrule", res.stdout + res.stderr)
        self.assertEqual(read_bytes(state_path), before)

    def test_validate_state_overrule_exits_nonzero_and_never_modifies_state(self):
        for label, builder in (("schema2", self.build_schema2_vault), ("schema1", self.build_schema1_fixture)):
            with self.subTest(vault=label):
                vault = builder(name=f"overrule-script-{label}")
                state_path = os.path.join(vault, "_system", "state.json")
                before = read_bytes(state_path)

                res = subprocess.run(
                    [sys.executable, VALIDATE_SCRIPT, vault, "--overrule"],
                    env=self.env,
                    stdin=subprocess.DEVNULL,
                    timeout=60,
                    stdout=subprocess.PIPE,
                    stderr=subprocess.PIPE,
                    encoding="utf-8",
                )
                self.assertNotEqual(res.returncode, 0, res.stdout + res.stderr)
                self.assertEqual(read_bytes(state_path), before)


class StaticStructuralChecksTest(unittest.TestCase):
    def test_no_runtime_python_file_or_cli_references_overrule(self):
        migrate_path = os.path.abspath(os.path.join(APP, "migrate.py"))
        targets = [CLI]
        for dirpath, _, filenames in os.walk(APP):
            for fn in sorted(filenames):
                if fn.endswith(".py"):
                    full = os.path.abspath(os.path.join(dirpath, fn))
                    if full != migrate_path:
                        targets.append(full)

        offenders = [path for path in targets if "--overrule" in read_text(path)]
        self.assertEqual(offenders, [], f"unexpected --overrule reference in: {offenders}")


if __name__ == "__main__":
    unittest.main()
