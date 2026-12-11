import os
import sys
import unittest
from datetime import datetime

HERE = os.path.dirname(os.path.abspath(__file__))
ENGINE = os.path.dirname(HERE)
APP = os.path.join(ENGINE, "app")
sys.path.insert(0, APP)
sys.path.insert(0, HERE)

import evidence
from test_grading import VaultTestBase, make_inbox_entry, make_request, read_jsonl, write_jsonl

BASIS = "a" * 40


class TeachFieldTest(VaultTestBase):
    def now(self):
        return datetime(2026, 6, 1, 12, 0).astimezone()

    def questions(self, overrides=None):
        points = {"1a": True, "1b": True, "2a": True}
        points.update(overrides or {})
        return [
            {"n": 1, "points": {"1a": points["1a"], "1b": points["1b"]}, "errors": []},
            {"n": 2, "points": {"2a": points["2a"]}, "errors": []},
        ]

    def request(self, attempt, questions, **extra):
        request = make_request(attempt, questions=questions)
        request.update(extra)
        return request

    def test_a_teach_string_is_stored_on_the_grade(self):
        vault = self.build_vault(inbox=[make_inbox_entry("a1", task="sp-01")])
        event, reasons = evidence.record_grade(
            vault,
            self.request("a1", self.questions(), teach="The idea in plain words."),
            self.now(),
        )
        self.assertEqual(reasons, [])
        self.assertIsNotNone(event)
        self.assertEqual(event["teach"], "The idea in plain words.")

    def test_absent_or_null_teach_is_fine_when_nothing_is_missed(self):
        for label, extra in (("absent", {}), ("null", {"teach": None})):
            with self.subTest(case=label):
                vault = self.build_vault(name="v-" + label,
                                         inbox=[make_inbox_entry("a1", task="sp-01")])
                event, reasons = evidence.record_grade(
                    vault, self.request("a1", self.questions(), **extra), self.now())
                self.assertEqual(reasons, [], label)
                self.assertIsNotNone(event, label)

    def test_an_empty_number_or_over_long_teach_is_rejected(self):
        for label, value in (("empty", ""), ("number", 5), ("long", "x" * 1501)):
            with self.subTest(case=label):
                vault = self.build_vault(name="v-" + label,
                                         inbox=[make_inbox_entry("a1", task="sp-01")])
                event, reasons = evidence.record_grade(
                    vault, self.request("a1", self.questions(), teach=value), self.now())
                self.assertIsNone(event, label)
                self.assertTrue(any("teach" in reason for reason in reasons), reasons)

    def test_a_first_miss_needs_no_teach(self):
        vault = self.build_vault(inbox=[make_inbox_entry("a1", task="sp-01")])
        event, reasons = evidence.record_grade(
            vault, self.request("a1", self.questions({"1b": False})), self.now())
        self.assertEqual(reasons, [])
        self.assertIsNotNone(event)
        self.assertIsNone(event.get("teach"))

    def test_a_point_missed_before_with_the_same_basis_needs_teach(self):
        inbox = [make_inbox_entry("a1", task="sp-01"),
                 make_inbox_entry("a2", task="sp-01")]
        vault = self.build_vault(inbox=inbox)

        first, reasons = evidence.record_grade(
            vault,
            self.request("a1", self.questions({"1b": False}), basis=BASIS),
            self.now(),
        )
        self.assertEqual(reasons, [])
        self.assertIsNotNone(first)

        event, reasons = evidence.record_grade(
            vault,
            self.request("a2", self.questions({"1b": False}), basis=BASIS),
            self.now(),
        )
        self.assertIsNone(event)
        joined = " ".join(reasons)
        self.assertIn("teach", joined)
        self.assertIn("1b", joined)

        event2, reasons2 = evidence.record_grade(
            vault,
            self.request("a2", self.questions({"1b": False}), basis=BASIS,
                         teach="Here is the idea again."),
            self.now(),
        )
        self.assertEqual(reasons2, [])
        self.assertEqual(event2["teach"], "Here is the idea again.")

    def add_dispute(self, vault, grade_id):
        path = os.path.join(vault, "_system", "inbox.jsonl")
        entries = read_jsonl(path)
        entries.append({
            "id": "d-" + grade_id,
            "ts": "2026-06-01T10:30:00+00:00",
            "topic": "spanish",
            "task": "sp-01",
            "kind": "dispute",
            "ref": grade_id,
            "note": "That point was there.",
            "fields": {},
            "title": "",
            "honor": False,
        })
        write_jsonl(path, entries)

    def test_a_regrade_of_the_attempt_that_missed_needs_no_teach(self):
        vault = self.build_vault(inbox=[make_inbox_entry("a1", task="sp-01")])
        first, reasons = evidence.record_grade(
            vault,
            make_request("a1", questions=self.questions({"1b": False}), session="run-1"),
            self.now(),
        )
        self.assertEqual(reasons, [])
        self.add_dispute(vault, first["id"])

        event, reasons = evidence.record_grade(
            vault,
            make_request("a1", questions=self.questions({"1b": False}),
                         session="run-2", regrade_of=first["id"]),
            self.now(),
        )
        self.assertEqual(reasons, [])
        self.assertIsNotNone(event)

    def test_a_miss_overturned_by_a_regrade_does_not_count(self):
        vault = self.build_vault(inbox=[make_inbox_entry("a1", task="sp-01"),
                                        make_inbox_entry("a2", task="sp-01")])
        first, reasons = evidence.record_grade(
            vault,
            make_request("a1", questions=self.questions({"1b": False}), session="run-1"),
            self.now(),
        )
        self.assertEqual(reasons, [])
        self.add_dispute(vault, first["id"])

        overturned, reasons = evidence.record_grade(
            vault,
            make_request("a1", questions=self.questions(), session="run-2",
                         regrade_of=first["id"]),
            self.now(),
        )
        self.assertEqual(reasons, [])
        self.assertIs(overturned["passed"], True)

        event, reasons = evidence.record_grade(
            vault,
            make_request("a2", questions=self.questions({"1b": False})),
            self.now(),
        )
        self.assertEqual(reasons, [])
        self.assertIsNotNone(event)

    def test_an_earlier_grade_with_no_basis_counts_as_missed_before(self):
        vault = self.build_vault(inbox=[make_inbox_entry("a1", task="sp-01"),
                                        make_inbox_entry("a2", task="sp-01")])
        first, reasons = evidence.record_grade(
            vault,
            make_request("a1", questions=self.questions({"1b": False})),
            self.now(),
        )
        self.assertEqual(reasons, [])
        self.assertIsNone(first.get("basis"))

        request = make_request("a2", questions=self.questions({"1b": False}))
        request["basis"] = BASIS
        event, reasons = evidence.record_grade(vault, request, self.now())
        self.assertIsNone(event)
        joined = " ".join(reasons)
        self.assertIn("teach", joined)
        self.assertIn("1b", joined)

    def test_a_whitespace_only_teach_is_rejected(self):
        vault = self.build_vault(inbox=[make_inbox_entry("a1", task="sp-01")])
        event, reasons = evidence.record_grade(
            vault, self.request("a1", self.questions(), teach="   "), self.now())
        self.assertIsNone(event)
        self.assertTrue(any("teach" in reason for reason in reasons), reasons)

    def test_a_follow_up_with_a_false_point_needs_teach(self):
        inbox = [
            make_inbox_entry("a1", task="sp-01", ts="2026-06-01T10:00:00+00:00"),
            make_inbox_entry("f1", task="sp-01", kind="follow-up", ref="a1",
                             ts="2026-06-01T10:30:00+00:00",
                             fields={"Explain 2a": "An answer"}),
        ]
        vault = self.build_vault(inbox=inbox)

        original, reasons = evidence.record_grade(
            vault,
            self.request(
                "a1",
                [{"n": 1, "points": {"1a": True, "1b": True}, "errors": []},
                 {"n": 2, "points": {"2a": True}, "errors": [], "unsure": True}],
                follow_up={"n": 2, "point": "2a", "q": "Explain 2a"},
            ),
            self.now(),
        )
        self.assertEqual(reasons, [])
        self.assertIsNotNone(original)

        false_reply = [{"n": 2, "points": {"2a": False}, "errors": []}]
        event, reasons = evidence.record_grade(
            vault, self.request("f1", false_reply), self.now())
        self.assertIsNone(event)
        joined = " ".join(reasons)
        self.assertIn("teach", joined)
        self.assertIn("2a", joined)

        event2, reasons2 = evidence.record_grade(
            vault, self.request("f1", false_reply, teach="Let us go over it."), self.now())
        self.assertEqual(reasons2, [])
        self.assertEqual(event2["teach"], "Let us go over it.")


if __name__ == "__main__":
    unittest.main()
