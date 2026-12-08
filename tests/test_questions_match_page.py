"""The dashboard's question labels must match the task's lesson page.

Spec: notes/open-questions/SPEC-4-questions-match-page.md

Each test builds a throwaway vault, writes a lesson page into it, puts one
task in the topic queue with an ``answers`` submit form, and runs
``edu4self check --vault <vault>``.  The queue is replaced rather than
extended so the example topic's own tasks can never mask the result.

The check only applies when the page's ordered list carries the
``exercises`` class; every comparison test below uses that class, so a
passing "does it apply?" test can never hide a broken comparison.
"""

import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest

ENGINE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
CLI = os.path.join(ENGINE, "edu4self")
TOPIC = "how-learning-works"
LESSONS = TOPIC + "/lessons"
PAGE_REL = LESSONS + "/0002-questions.html"
PAGE_HREF = "/vault/" + PAGE_REL


def exercises(*items):
    """Build an ``<ol class="exercises">`` page body from item markup."""
    return '<ol class="exercises">' + "".join("<li>%s</li>" % i for i in items) + "</ol>"


class QuestionsMatchPageTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="edu4self-questions-")
        self.env = dict(
            os.environ,
            EDU4SELF_CONFIG_HOME=os.path.join(self.tmp, "cfg"),
            HOME=self.tmp,
            CLAUDE_CONFIG_DIR=os.path.join(self.tmp, "claude"),
            EDU4SELF_NO_UPDATE_CHECK="1",
        )
        self.env.pop("EDU4SELF_PORT", None)
        self.env.pop("EDU4SELF_VAULT", None)
        self.vault = os.path.join(self.tmp, "vault")

    def tearDown(self):
        shutil.rmtree(self.tmp, ignore_errors=True)

    # -- harness ---------------------------------------------------------

    def run_cli(self, *args):
        return subprocess.run(
            [sys.executable, CLI, *args],
            env=self.env,
            stdin=subprocess.DEVNULL,
            timeout=60,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            encoding="utf-8",
        )

    def init_vault(self):
        res = self.run_cli("init", self.vault, "--name", "Dev", "--port", "4800")
        self.assertEqual(res.returncode, 0, res.stdout + res.stderr)
        return self.vault

    def write_page(self, relpath, body):
        """Write an HTML page under the vault; relpath has no leading slash."""
        path = os.path.join(self.vault, *relpath.split("/"))
        os.makedirs(os.path.dirname(path), exist_ok=True)
        html = (
            "<!doctype html>\n<html><head><title>Lesson</title></head>\n"
            "<body>\n" + body + "\n</body></html>\n"
        )
        with open(path, "w", encoding="utf-8") as fh:
            fh.write(html)
        return path

    def write_raw(self, relpath, text):
        path = os.path.join(self.vault, *relpath.split("/"))
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path, "w", encoding="utf-8") as fh:
            fh.write(text)
        return path

    def set_queue(self, tasks):
        state_path = os.path.join(self.vault, "_system", "state.json")
        with open(state_path, encoding="utf-8") as fh:
            state = json.load(fh)
        self.assertTrue(state.get("topics"), "fresh vault should have a topic")
        state["topics"][0]["queue"] = tasks
        with open(state_path, "w", encoding="utf-8") as fh:
            json.dump(state, fh, indent=1)

    def lesson_task(self, task_id, fields, href=PAGE_HREF, submit_type="answers"):
        task = {
            "id": task_id,
            "kind": "lesson",
            "status": "todo",
            "label": "Lesson 02",
            "title": "Queues in practice",
            "submit": {
                "type": submit_type,
                "intro": "Close the lesson first and answer from memory.",
                "fields": fields,
            },
        }
        if href is not None:
            task["href"] = href
        return task

    def checked_vault(self, task, page_body=None, extra_files=None):
        """Init a vault holding one task and, optionally, one lesson page."""
        self.init_vault()
        if page_body is not None:
            self.write_page(PAGE_REL, page_body)
        for relpath, body in (extra_files or {}).items():
            self.write_raw(relpath, body)
        self.set_queue([task])
        return self.vault

    def check(self):
        res = self.run_cli("check", "--vault", self.vault)
        return res.returncode, res.stdout + res.stderr

    def assert_check_passes(self):
        rc, out = self.check()
        self.assertEqual(rc, 0, "expected the check to pass:\n" + out)
        return out

    def assert_check_fails_for_label(self, task_id, label):
        rc, out = self.check()
        self.assertNotEqual(
            rc, 0, "expected a non-zero exit for a label missing from the page:\n" + out
        )
        self.assertIn(task_id, out, "the error must name the task id:\n" + out)
        self.assertIn(label, out, "the error must name the label:\n" + out)
        return out

    # -- spec examples ---------------------------------------------------

    def test_example_line_break_in_page_is_whitespace(self):
        task = self.lesson_task(
            "q-example-ws",
            ["1. Why does a queue need idempotency? Give an example."],
        )
        self.checked_vault(
            task,
            page_body=exercises(
                "Why does a queue need\n  idempotency? Give an example.",
                "Use <code>x &amp; y</code> here.",
            ),
        )
        self.assert_check_passes()

    def test_example_numbered_second_item_tags_and_entity(self):
        task = self.lesson_task("q-example-entity", ["2. Use x & y here."])
        self.checked_vault(
            task,
            page_body=exercises(
                "Why does a queue need\n  idempotency? Give an example.",
                "Use <code>x &amp; y</code> here.",
            ),
        )
        self.assert_check_passes()

    def test_example_paraphrased_label_fails(self):
        task = self.lesson_task("q-example-paraphrase", ["1. Why a queue needs idempotency"])
        self.checked_vault(
            task,
            page_body=exercises(
                "Why does a queue need\n  idempotency? Give an example.",
                "Use <code>x &amp; y</code> here.",
            ),
        )
        self.assert_check_fails_for_label(
            "q-example-paraphrase", "Why a queue needs idempotency"
        )

    def test_example_partial_item_label_fails(self):
        # Same start as the item, but missing its "Give an example." tail.
        task = self.lesson_task(
            "q-example-partial", ["1. Why does a queue need idempotency?"]
        )
        self.checked_vault(
            task,
            page_body=exercises(
                "Why does a queue need\n  idempotency? Give an example.",
                "Use <code>x &amp; y</code> here.",
            ),
        )
        self.assert_check_fails_for_label(
            "q-example-partial", "Why does a queue need idempotency?"
        )

    def test_example_unnumbered_label_is_never_checked(self):
        task = self.lesson_task("q-example-unnumbered", ["Last line printed by check.py"])
        self.checked_vault(
            task,
            page_body=exercises(
                "Why does a queue need\n  idempotency? Give an example.",
                "Use <code>x &amp; y</code> here.",
            ),
        )
        self.assert_check_passes()

    def test_example_curly_quotes_in_page_match_straight_label(self):
        task = self.lesson_task(
            "q-example-curly", ['1. "Design a price-alert service." Ask questions.']
        )
        self.checked_vault(
            task,
            page_body=exercises(
                "&ldquo;Design a price-alert service.&rdquo; Ask questions."
            ),
        )
        self.assert_check_passes()

    def test_example_ol_without_exercises_class_does_not_apply(self):
        task = self.lesson_task("q-example-plain", ["1. Anything at all"])
        self.checked_vault(task, page_body="<ol><li>Some text</li></ol>")
        self.assert_check_passes()

    # -- number forms ----------------------------------------------------

    def test_number_form_letter_paren_passes(self):
        task = self.lesson_task("q-number-letter", ["2a) Use the same service."])
        self.checked_vault(task, page_body=exercises("Use the same service."))
        self.assert_check_passes()

    def test_number_form_digit_period_passes(self):
        task = self.lesson_task("q-number-period", ["3. Use the same service."])
        self.checked_vault(task, page_body=exercises("Use the same service."))
        self.assert_check_passes()

    def test_number_form_bracketed_letter_passes(self):
        task = self.lesson_task("q-number-bracket", ["(b) Use the same service."])
        self.checked_vault(task, page_body=exercises("Use the same service."))
        self.assert_check_passes()

    # -- normalisation ---------------------------------------------------

    def test_entities_are_decoded_before_comparison(self):
        # Numbered, so it really is compared; the item is only equal after
        # entities are decoded and tags removed.
        task = self.lesson_task("q-entities", ["1. Use <div> & \"quotes\"."])
        self.checked_vault(
            task,
            page_body=exercises(
                "Use &lt;div&gt; &amp; &quot;quotes&quot;."
            ),
        )
        self.assert_check_passes()

    def test_curly_quotes_become_straight_in_both_texts(self):
        task = self.lesson_task(
            "q-curly-label", ["1. He said “yes” and ‘go’."]
        )
        self.checked_vault(
            task,
            page_body=exercises("He said \"yes\" and 'go'."),
        )
        self.assert_check_passes()

    def test_multiline_whitespace_collapses_in_both_texts(self):
        task = self.lesson_task(
            "q-multiline", ["1. Map the request\tsteps,\n  then explain the retry."]
        )
        self.checked_vault(
            task,
            page_body=exercises(
                "Map the\n   request   steps,\n\tthen explain the retry."
            ),
        )
        self.assert_check_passes()

    def test_class_attribute_holding_several_classes(self):
        task = self.lesson_task("q-multi-class", ["1. Use the same service."])
        self.checked_vault(
            task,
            page_body='<ol class="numbered exercises extra"><li>Use the same service.</li></ol>',
        )
        self.assert_check_passes()

    # -- does not apply --------------------------------------------------

    def test_ol_with_a_different_class_does_not_apply(self):
        task = self.lesson_task("q-other-class", ["1. Anything at all"])
        self.checked_vault(
            task, page_body='<ol class="questions"><li>Some text</li></ol>'
        )
        self.assert_check_passes()

    def test_page_without_any_list_does_not_apply(self):
        task = self.lesson_task("q-no-list", ["1. Anything at all"])
        self.checked_vault(task, page_body="<p>No exercises are listed here.</p>")
        self.assert_check_passes()

    def test_href_missing_does_not_apply(self):
        task = self.lesson_task(
            "q-no-href", ["1. This label appears nowhere at all."], href=None
        )
        self.checked_vault(task)
        self.assert_check_passes()

    def test_http_href_does_not_apply(self):
        task = self.lesson_task(
            "q-http-href",
            ["1. This label appears nowhere at all."],
            href="https://example.com/lesson.html",
        )
        self.checked_vault(task)
        self.assert_check_passes()

    def test_non_html_href_does_not_apply(self):
        task = self.lesson_task(
            "q-md-href",
            ["1. This label appears nowhere at all."],
            href="/vault/" + LESSONS + "/notes.md",
        )
        self.checked_vault(
            task,
            extra_files={LESSONS + "/notes.md": "Some notes, not a question page.\n"},
        )
        self.assert_check_passes()

    def test_done_submit_type_does_not_apply(self):
        task = self.lesson_task(
            "q-done-type",
            ["1. Something else entirely."],
            submit_type="done",
        )
        self.checked_vault(task, page_body=exercises("Real item"))
        self.assert_check_passes()

    def test_missing_page_reports_only_the_missing_file_error(self):
        # The page file is missing. That is a different, existing error, so
        # the command still exits non-zero -- but the question check must not
        # add a label error of its own.
        label = "1. This label appears nowhere on any page."
        task = self.lesson_task(
            "q-missing-page",
            [label],
            href="/vault/" + LESSONS + "/does-not-exist.html",
        )
        self.checked_vault(task)
        rc, out = self.check()
        self.assertNotEqual(rc, 0, out)
        self.assertIn("missing", out.lower(), out)
        self.assertNotIn(
            label,
            out,
            "the question check must not fire when the page is missing:\n" + out,
        )

    # -- isolation -------------------------------------------------------

    def test_fresh_vault_with_no_such_task_passes(self):
        self.init_vault()
        self.assert_check_passes()


if __name__ == "__main__":
    unittest.main()
