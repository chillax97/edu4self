import json
import os
import shutil
import sys
import tempfile
import unittest
from datetime import datetime, timedelta, timezone

HERE = os.path.dirname(os.path.abspath(__file__))
ENGINE = os.path.dirname(HERE)
APP = os.path.join(ENGINE, "app")
sys.path.insert(0, APP)
sys.path.insert(0, HERE)

import learner
import state_view
from test_answer_reuse_spec import make_vault, write_json, write_text
from vault import Vault

NOW = datetime(2026, 6, 1, 12, 0, 0, tzinfo=timezone.utc)
LATER = NOW + timedelta(hours=1)
EMPTY = {"knows": [], "misconceptions": [], "habits": [], "said": [], "resolved": []}


def status_file(vault):
    return os.path.join(vault, "_system", "learner-status.json")


class StatusCase(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="edu4self-status-")
        self.addCleanup(shutil.rmtree, self.tmp, ignore_errors=True)

    def vault(self):
        return make_vault(tempfile.mkdtemp(dir=self.tmp), entries=[])

    def status(self, vault):
        return learner.read_status(vault)


class PayloadTest(StatusCase):
    def test_the_you_page_payload_carries_the_status(self):
        vault = self.vault()
        written = {"ts": NOW.isoformat(timespec="seconds"), "running": False, "ok": True,
                   "error": None, "retry": []}
        write_json(status_file(vault), written)

        payload = learner.profile_payload(vault)

        self.assertEqual(payload["status"], written)
        self.assertIsNone(payload["profile"])

    def test_no_status_file_reads_as_nothing(self):
        self.assertIsNone(learner.profile_payload(self.vault())["status"])

    def test_an_unreadable_status_file_reads_as_nothing(self):
        vault = self.vault()
        write_text(status_file(vault), "{not json")
        self.assertIsNone(self.status(vault))

    def test_the_change_stamp_watches_the_status_file(self):
        vault = self.vault()
        paths = state_view.change_stamp_paths(Vault(vault, 4747))
        self.assertIn(status_file(vault), paths)


class DisputeStatusTest(StatusCase):
    def test_a_profile_dispute_says_running_and_then_done(self):
        vault = self.vault()
        seen = []

        def complete(prompt, schema):
            seen.append(self.status(vault))
            return json.loads(json.dumps(EMPTY))

        learner.profile_after_learner_input(vault, {}, complete=complete, now=NOW)

        self.assertEqual(len(seen), 1)
        self.assertIs(seen[0]["running"], True)
        status = self.status(vault)
        self.assertIs(status["running"], False)
        self.assertIs(status["ok"], True)
        self.assertIsNone(status["error"])
        self.assertEqual(status["ts"], NOW.isoformat(timespec="seconds"))

    def test_a_dispute_the_model_never_answers_reads_as_one_plain_sentence(self):
        vault = self.vault()

        def complete(prompt, schema):
            raise RuntimeError("socket closed by peer")

        learner.profile_after_learner_input(vault, {}, complete=complete, now=LATER)

        status = self.status(vault)
        self.assertIs(status["running"], False)
        self.assertIs(status["ok"], False)
        self.assertEqual(status["error"], "the model didn't answer")
        self.assertNotIn("socket", json.dumps(status))

    def test_the_retry_list_survives_a_dispute_update(self):
        vault = self.vault()
        write_json(status_file(vault), {"ts": NOW.isoformat(timespec="seconds"), "running": False,
                                        "ok": False, "error": "the model didn't answer",
                                        "retry": [{"attempt": "a1", "tries": 2}]})

        learner.profile_after_learner_input(vault, {}, complete=lambda prompt, schema: dict(EMPTY), now=LATER)

        self.assertEqual(self.status(vault)["retry"], [{"attempt": "a1", "tries": 2}])


class LockTest(StatusCase):
    def test_a_status_it_cannot_write_is_never_fatal(self):
        vault = self.vault()
        self.assertIs(learner.write_status(vault, {"running": True}), True)
        self.assertIs(learner.write_status(vault, {"running": False}), True)
        self.assertIs(self.status(vault)["running"], False)


if __name__ == "__main__":
    unittest.main()
