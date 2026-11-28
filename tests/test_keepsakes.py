import http.client
import json
import os
import shutil
import sys
import tempfile
import threading
import unittest
from datetime import datetime, timedelta, timezone

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
from test_server import APP, free_port, make_vault, write_json  # noqa: E402

sys.path.insert(0, APP)
import keepsakes  # noqa: E402
import server  # noqa: E402


def block(end, minutes):
    end = end.astimezone()
    start = end - timedelta(minutes=minutes)
    return {"ts": end.isoformat(timespec="seconds"), "started": start.isoformat(timespec="seconds"),
            "block": "lessons", "minutes": minutes}


def at(days_ago, hour):
    d = datetime.now().astimezone() - timedelta(days=days_ago)
    return d.replace(hour=hour, minute=0, second=0, microsecond=0)


class EarnedTest(unittest.TestCase):
    def test_day_week_and_die_are_counted_like_the_dashboard(self):
        mon = at(0, 12) - timedelta(days=at(0, 12).weekday() + 14)
        blocks = [block(mon.replace(hour=9), 30), block(mon.replace(hour=11), 40),
                  block(mon + timedelta(days=2), 20),
                  block(mon + timedelta(days=3), 600)]
        won = keepsakes.earned(blocks, day_minutes=60, week_days=2)
        ids = [w["id"] for w in won]
        self.assertEqual(ids[0], "day-%s" % mon.date().isoformat())
        self.assertEqual(won[0]["ts"], blocks[1]["ts"], "won by the block that crossed the line")
        self.assertIn("week-%d-W%02d" % mon.isocalendar()[:2], ids)
        self.assertEqual(sum(1 for i in ids if i.startswith("day-")), 2, "the 20-minute day missed the goal")
        self.assertEqual([i for i in ids if i.startswith("die-")], ["die-1"])

    def test_a_long_block_can_finish_two_dice(self):
        won = keepsakes.earned([block(at(3, 20), 1250)], day_minutes=960, week_days=7)
        self.assertEqual([w["id"] for w in won if w["kind"] == "die"], ["die-1", "die-2"])


class SyncTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="edu4self-keep-")
        self.path = os.path.join(self.tmp, "keepsakes.json")

    def tearDown(self):
        shutil.rmtree(self.tmp, ignore_errors=True)

    def test_history_is_awarded_once_and_quietly(self):
        old = [block(at(20 + i, 20), 60) for i in range(12)]
        first = keepsakes.sync(self.path, old, 30, 2)
        self.assertTrue(first)
        self.assertTrue(all(i["backfill"] for i in first), "no gifts for the past")
        self.assertEqual(keepsakes.sync(self.path, old, 30, 2), [], "nothing twice")

    def test_a_new_trophy_has_no_theme_or_gift(self):
        keepsakes.sync(self.path, [], 30, 1)
        new = keepsakes.sync(self.path, [block(datetime.now().astimezone() - timedelta(minutes=1), 40)], 30, 1)
        by = {i["kind"]: i for i in new}
        self.assertFalse(by["week"]["backfill"])
        self.assertNotIn("theme", by["week"])
        self.assertNotIn("gift", by["week"])

    def test_legacy_items_and_art_survive(self):
        legacy = {"version": 1, "items": [{"id": "day-2026-01-01", "kind": "day",
                                            "ts": "2026-01-01T10:00:00+00:00", "date": "2026-01-01",
                                            "minutes": 90, "theme": "bar", "name": "bottle cap",
                                            "art": "bar-day-12345678", "won": "2026-01-02T10:00:00+00:00",
                                            "backfill": True, "gift": None}],
                  "art": {"bar-day-12345678": "<svg viewBox='0 0 10 10'></svg>"}}
        write_json(self.path, legacy)
        new = keepsakes.sync(self.path, [block(at(1, 20), 60)], 30, 7)
        self.assertTrue(new)
        data = keepsakes.load(self.path)
        self.assertIn(legacy["items"][0], data["items"])
        self.assertEqual(data["art"], legacy["art"])
        self.assertEqual(data["version"], 1)

    def test_load_accepts_a_file_without_art(self):
        write_json(self.path, {"version": 1, "items": []})
        self.assertEqual(keepsakes.load(self.path), {"version": 1, "items": []})


class ServerTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.mkdtemp(prefix="edu4self-keepsrv-")
        cls.vault, _ = make_vault(cls.tmp)
        write_json(os.path.join(cls.vault, "_system", "config.json"),
                   {"goals": {"day_minutes": 30, "week_days": 7}})
        with open(os.path.join(cls.vault, "_system", "blocks.jsonl"), "w", encoding="utf-8") as fh:
            for i in range(3):
                fh.write(json.dumps(block(at(30 + i, 20), 45)) + "\n")
        cls.port = free_port()
        cls.httpd = server.make_server(cls.vault, cls.port)
        threading.Thread(target=cls.httpd.serve_forever, daemon=True).start()

    @classmethod
    def tearDownClass(cls):
        cls.httpd.shutdown()
        cls.httpd.server_close()
        shutil.rmtree(cls.tmp, ignore_errors=True)

    def req(self, method, path, body=None):
        c = http.client.HTTPConnection("127.0.0.1", self.port, timeout=10)
        headers = {"Host": "127.0.0.1:%d" % self.port}
        if body is not None:
            headers.update({"Content-Type": "application/json", "Origin": "http://127.0.0.1:%d" % self.port})
        c.request(method, path, json.dumps(body) if body is not None else None, headers)
        r = c.getresponse()
        data = r.read()
        c.close()
        return r.status, dict(r.getheaders()), data

    def test_1_history_shows_up_quietly_then_a_block_earns_a_new_trophy(self):
        code, _, data = self.req("GET", "/api/state")
        self.assertEqual(code, 200)
        items = json.loads(data)["keepsakes"]["items"]
        days = [i for i in items if i["kind"] == "day"]
        self.assertEqual(len(days), 3)
        self.assertTrue(all(i["backfill"] for i in days))
        self.assertTrue(all("theme" not in i and "gift" not in i for i in items))
        now = datetime.now().astimezone() - timedelta(minutes=1)
        b = block(now, 40)
        utc = datetime.fromisoformat(b["started"]).astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
        code, _, data = self.req("POST", "/api/blocks", {"block": "lessons", "minutes": 40, "started": utc})
        self.assertEqual(code, 201, data)
        won = json.loads(data)["keepsakes"]
        self.assertTrue(won, won)
        shelf = keepsakes.load(os.path.join(self.vault, "_system", "keepsakes.json"))["items"]
        fresh = [i for i in shelf if i["id"] in won]
        self.assertTrue(fresh)
        self.assertTrue(all(not i["backfill"] for i in fresh))

    def test_2_claude_runs_cant_edit_the_shelf(self):
        args = server.claude_args("x", None, "chat")
        self.assertIn("Write(./_system/keepsakes.json)", args[args.index("--disallowedTools") + 1])


if __name__ == "__main__":
    unittest.main()
