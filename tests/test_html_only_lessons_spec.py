import html
import http.client
import json
import os
import re
import shutil
import socket
import subprocess
import sys
import tempfile
import threading
import unittest
from datetime import datetime, timedelta

HERE = os.path.dirname(os.path.abspath(__file__))
ENGINE = os.path.dirname(HERE)
APP = os.path.join(ENGINE, "app")
CLI = os.path.join(ENGINE, "edu4self")
sys.path.insert(0, APP)
sys.path.insert(0, HERE)

import server  # noqa: E402

TOPIC = "how-learning-works"
LESSON_ID = "hlw-lesson-01"
LESSON_REL = "how-learning-works/lessons/0001-retrieval-beats-rereading.html"
LESSON_HREF = "/vault/" + LESSON_REL
KEY_REL = "how-learning-works/" + LESSON_ID + ".md"
SKILLS = [
    "storage-vs-retrieval-strength",
    "rereading-familiarity",
    "plan-retrieval-practice",
]
OL_RE = re.compile(
    r"<ol\b[^>]*\bclass\s*=\s*([\"'])[^\"']*\bexercises\b[^\"']*\1[^>]*>(.*?)</ol>",
    re.S | re.I,
)
LI_RE = re.compile(r"<li\b[^>]*>(.*?)</li>", re.S | re.I)
TAG_RE = re.compile(r"<[^>]+>")
REMOVED_REF_RE = re.compile(
    r"\b(?:UnitRunner|FormulaExplorer|parse_unit|load_unit|unit_problems|checkFaded)\b"
)


def read_text(path):
    with open(path, encoding="utf-8") as fh:
        return fh.read()


def write_text(path, text):
    parent = os.path.dirname(path)
    if parent:
        os.makedirs(parent, exist_ok=True)
    with open(path, "w", encoding="utf-8") as fh:
        fh.write(text)


def read_json(path):
    with open(path, encoding="utf-8") as fh:
        return json.load(fh)


def write_json(path, data):
    write_text(path, json.dumps(data, indent=1))


def free_port():
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        return sock.getsockname()[1]


def clean_env(tmp):
    env = dict(os.environ)
    env.update(
        {
            "EDU4SELF_CONFIG_HOME": os.path.join(tmp, "cfg"),
            "HOME": tmp,
            "CLAUDE_CONFIG_DIR": os.path.join(tmp, "claude"),
            "EDU4SELF_NO_UPDATE_CHECK": "1",
            "EDU4SELF_CLAUDE": os.path.join(tmp, "no-claude"),
            "EDU4SELF_CODEX": os.path.join(tmp, "no-codex"),
            "EDU4SELF_GEMINI": os.path.join(tmp, "no-gemini"),
            "EDU4SELF_LLM_CONFIG": os.path.join(tmp, "no-llm.json"),
        }
    )
    env.pop("EDU4SELF_VAULT", None)
    env.pop("EDU4SELF_PORT", None)
    return env


def topic_of(state):
    return next(t for t in state["topics"] if t.get("id") == TOPIC)


def task_of(state, task_id):
    return next(t for t in topic_of(state)["queue"] if t.get("id") == task_id)


def plain_html(fragment):
    return " ".join(html.unescape(TAG_RE.sub("", fragment)).split())


def page_exercises(page):
    match = OL_RE.search(page)
    if match is None:
        return None
    return [plain_html(item) for item in LI_RE.findall(match.group(2))]


class VaultCase(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="edu4self-html-only-")
        self.addCleanup(shutil.rmtree, self.tmp, ignore_errors=True)
        self.env = clean_env(self.tmp)
        self.touched = (
            "EDU4SELF_CONFIG_HOME",
            "HOME",
            "CLAUDE_CONFIG_DIR",
            "EDU4SELF_NO_UPDATE_CHECK",
            "EDU4SELF_CLAUDE",
            "EDU4SELF_CODEX",
            "EDU4SELF_GEMINI",
            "EDU4SELF_LLM_CONFIG",
            "EDU4SELF_VAULT",
            "EDU4SELF_PORT",
        )
        self.saved = {key: os.environ.get(key) for key in self.touched}
        for key in self.touched:
            os.environ.pop(key, None)
        for key in self.touched:
            if key in self.env:
                os.environ[key] = self.env[key]
        self.addCleanup(self.restore_env)

    def restore_env(self):
        for key, value in self.saved.items():
            if value is None:
                os.environ.pop(key, None)
            else:
                os.environ[key] = value

    def run_cli(self, *args, timeout=60):
        return subprocess.run(
            [sys.executable, CLI, *args],
            env=self.env,
            stdin=subprocess.DEVNULL,
            timeout=timeout,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            encoding="utf-8",
        )

    def init_vault(self, port=4800):
        vault = os.path.join(self.tmp, "vault")
        res = self.run_cli("init", vault, "--name", "Kim", "--port", str(port))
        self.assertEqual(res.returncode, 0, res.stdout + res.stderr)
        return vault

    def check_vault(self, vault):
        res = self.run_cli("check", "--vault", vault)
        return res.returncode, res.stdout + res.stderr

    def remove_typed_unit(self, vault):
        state_path = os.path.join(vault, "_system", "state.json")
        state = read_json(state_path)
        task_of(state, LESSON_ID).pop("unit", None)
        write_json(state_path, state)
        shutil.rmtree(os.path.join(vault, "how-learning-works", "units"), ignore_errors=True)

    def start_server(self, vault, port):
        httpd = server.make_server(vault, port)
        thread = threading.Thread(target=httpd.serve_forever, daemon=True)
        thread.start()
        self.addCleanup(thread.join, 5)
        self.addCleanup(httpd.server_close)
        self.addCleanup(httpd.shutdown)

    def get_json(self, port, path):
        conn = http.client.HTTPConnection("127.0.0.1", port, timeout=30)
        try:
            conn.request("GET", path, headers={"Host": "127.0.0.1:%d" % port})
            response = conn.getresponse()
            data = response.read()
            status = response.status
        finally:
            conn.close()
        try:
            payload = json.loads(data)
        except ValueError:
            payload = data
        return status, payload


class HtmlOnlyLessonSpecTest(VaultCase):
    def test_fresh_vault_has_no_units_and_fields_match_exercises(self):
        vault = self.init_vault()
        self.assertFalse(
            os.path.exists(os.path.join(vault, "how-learning-works", "units")),
            "a fresh vault must not contain a units folder",
        )
        for dirpath, dirnames, _filenames in os.walk(vault):
            self.assertNotIn("units", dirnames, "unexpected units folder under %s" % dirpath)
        rc, out = self.check_vault(vault)
        self.assertEqual(rc, 0, out)
        state = read_json(os.path.join(vault, "_system", "state.json"))
        fields = task_of(state, LESSON_ID)["submit"]["fields"]
        page = read_text(os.path.join(vault, LESSON_REL))
        questions = page_exercises(page)
        self.assertIsNotNone(questions, "the lesson must mark its question list as <ol class=\"exercises\">")
        self.assertEqual(len(questions), 3, questions)
        self.assertEqual([" ".join(str(field).split()) for field in fields], questions)

    def test_question_numbering_must_match_submit_fields(self):
        vault = self.init_vault()
        self.remove_typed_unit(vault)
        rc, out = self.check_vault(vault)
        self.assertEqual(rc, 0, out)
        key_path = os.path.join(vault, "_system", "keys", *KEY_REL.split("/"))
        key = read_text(key_path)
        missing = key[: key.index("## 3.")].rstrip() + "\n"
        write_text(key_path, missing)
        rc, out = self.check_vault(vault)
        self.assertNotEqual(rc, 0, "an answer key missing section 3 must fail validation")
        self.assertTrue(
            LESSON_ID in out or "key" in out.lower() or "section" in out.lower(),
            out,
        )
        write_text(key_path, key)
        rc, out = self.check_vault(vault)
        self.assertEqual(rc, 0, out)
        extra = key.rstrip() + (
            "\n\n## 4. Extra question\n\nSkill: none\n\nRequired:\n- 4a. Extra point.\n"
        )
        write_text(key_path, extra)
        rc, out = self.check_vault(vault)
        self.assertNotEqual(rc, 0, "an answer key with an extra section 4 must fail validation")
        self.assertTrue(
            LESSON_ID in out or "key" in out.lower() or "section" in out.lower(),
            out,
        )


class QueueTaskSkillsSpecTest(VaultCase):
    def prepare(self):
        vault = self.init_vault()
        self.remove_typed_unit(vault)
        rc, out = self.check_vault(vault)
        self.assertEqual(rc, 0, out)
        return vault, os.path.join(vault, "_system", "state.json")

    def set_task_skills(self, state_path, skills):
        state = read_json(state_path)
        task_of(state, LESSON_ID)["skills"] = skills
        write_json(state_path, state)

    def add_graph_skill(self, vault, skill):
        graph_path = os.path.join(vault, "how-learning-works", "graph.json")
        graph = read_json(graph_path)
        graph["skills"].append(skill)
        write_json(graph_path, graph)

    def test_declared_skills_matching_key_pass(self):
        vault, state_path = self.prepare()
        self.set_task_skills(state_path, list(SKILLS))
        rc, out = self.check_vault(vault)
        self.assertEqual(rc, 0, out)

    def test_declared_skill_missing_key_coverage_fails(self):
        vault, state_path = self.prepare()
        self.add_graph_skill(
            vault,
            {
                "id": "spaced-review",
                "name": "Spaced review",
                "region": "A",
                "can": "Review material on a schedule.",
                "requires": [],
            },
        )
        self.set_task_skills(state_path, list(SKILLS) + ["spaced-review"])
        rc, out = self.check_vault(vault)
        self.assertNotEqual(rc, 0, "a declared skill with no key question must fail validation")
        self.assertIn("spaced-review", out)

    def test_declared_unknown_skill_fails(self):
        vault, state_path = self.prepare()
        self.set_task_skills(state_path, list(SKILLS) + ["ghost-skill"])
        rc, out = self.check_vault(vault)
        self.assertNotEqual(rc, 0, "a declared skill not in graph.json must fail validation")
        self.assertIn("ghost-skill", out)

    def test_declared_retired_skill_fails(self):
        vault, state_path = self.prepare()
        self.add_graph_skill(
            vault,
            {
                "id": "old-skill",
                "name": "Old skill",
                "region": "A",
                "can": "Something retired.",
                "requires": [],
                "retired": True,
            },
        )
        self.set_task_skills(state_path, list(SKILLS) + ["old-skill"])
        rc, out = self.check_vault(vault)
        self.assertNotEqual(rc, 0, "a declared retired skill must fail validation")
        self.assertIn("old-skill", out)
        self.assertIn("retir", out.lower())

    def test_task_skills_link_graph_and_unlock_names(self):
        vault, state_path = self.prepare()
        state = read_json(state_path)
        topic_of(state)["queue"].append(
            {
                "id": "skills-unlock-01",
                "kind": "lesson",
                "status": "locked",
                "label": "Skills only",
                "title": "Skills only lesson",
                "unlock": "Finish the earlier lesson.",
                "href": LESSON_HREF,
                "skills": ["rereading-familiarity"],
                "submit": {
                    "type": "answers",
                    "intro": "Answer from memory.",
                    "fields": ["1. Why does rereading feel easy?"],
                },
            }
        )
        write_json(state_path, state)
        write_text(
            os.path.join(vault, "_system", "keys", TOPIC, "skills-unlock-01.md"),
            "# Answer key: skills-unlock-01\n\n"
            "## 1. Why does rereading feel easy?\n\n"
            "Skill: none\n\n"
            "Required:\n"
            "- 1a. It raises retrieval strength.\n",
        )
        answered = (datetime.now().astimezone() - timedelta(days=1)).isoformat()
        grade = {
            "type": "grade",
            "id": "g-html-only-unlock",
            "ts": answered,
            "answered": answered,
            "topic": TOPIC,
            "task": LESSON_ID,
            "attempt": "a-html-only-unlock",
            "kind": "answers",
            "passed": True,
            "questions": [
                {
                    "q": LESSON_ID + "#1",
                    "skill": "storage-vs-retrieval-strength",
                    "outcome": "met",
                }
            ],
        }
        grades_path = os.path.join(vault, "_system", "grades.jsonl")
        existing = read_text(grades_path) if os.path.isfile(grades_path) else ""
        if existing and not existing.endswith("\n"):
            existing += "\n"
        write_text(grades_path, existing + json.dumps(grade) + "\n")
        port = free_port()
        self.start_server(vault, port)
        status, data = self.get_json(port, "/api/state")
        self.assertEqual(status, 200, data)
        graph = data["derived"]["graphs"][TOPIC]
        self.assertIn(
            "skills-unlock-01",
            graph.get("skill_tasks", {}).get("rereading-familiarity", []),
        )
        view_task = None
        for topic in data["state"]["topics"]:
            if topic.get("id") != TOPIC:
                continue
            for task in topic.get("queue", []):
                if task.get("id") == "skills-unlock-01":
                    view_task = task
        self.assertIsNotNone(view_task, data["state"]["topics"])
        self.assertEqual(view_task.get("status"), "todo", view_task)
        self.assertEqual(view_task.get("unlocked"), ["Storage and retrieval strength"], view_task)


class UnitPayloadAndGateSpecTest(VaultCase):
    def test_unit_payload_is_flat_without_mode(self):
        port = free_port()
        vault = self.init_vault(port)
        self.start_server(vault, port)
        status, payload = self.get_json(port, "/api/unit?task=" + LESSON_ID)
        self.assertEqual(status, 200, payload)
        self.assertIsInstance(payload, dict)
        self.assertNotIn("mode", payload)
        self.assertNotIn("unit", payload)
        self.assertEqual(payload.get("task"), LESSON_ID)
        self.assertEqual(payload.get("content_type"), "html")
        self.assertEqual(payload.get("href"), LESSON_HREF)
        self.assertEqual(payload.get("embed_href"), LESSON_HREF + "?embed=1")
        self.assertIn("submit", payload)

    def test_stale_unit_key_is_ignored_without_422(self):
        port = free_port()
        vault = self.init_vault(port)
        state_path = os.path.join(vault, "_system", "state.json")
        state = read_json(state_path)
        task_of(state, LESSON_ID)["unit"] = "how-learning-works/units/gone.json"
        write_json(state_path, state)
        self.start_server(vault, port)
        status, payload = self.get_json(port, "/api/unit?task=" + LESSON_ID)
        self.assertEqual(status, 200, payload)
        self.assertNotIn("mode", payload)
        self.assertEqual(payload.get("task"), LESSON_ID)
        self.assertEqual(payload.get("href"), LESSON_HREF)

    def test_gate_without_task_selects_html_lesson_with_answer_key(self):
        vault = self.init_vault()
        self.remove_typed_unit(vault)
        state_path = os.path.join(vault, "_system", "state.json")
        state = read_json(state_path)
        topic_of(state)["queue"].append(
            {
                "id": "html-key-only-01",
                "kind": "lesson",
                "status": "todo",
                "label": "Key only",
                "title": "Key only lesson",
                "href": LESSON_HREF,
            }
        )
        write_json(state_path, state)
        write_text(
            os.path.join(vault, "_system", "keys", TOPIC, "html-key-only-01.md"),
            "# Answer key: html-key-only-01\n\n"
            "## 1. A question\n\n"
            "Skill: storage-vs-retrieval-strength\n\n"
            "Required:\n"
            "- 1a. A first required point.\n",
        )
        res = self.run_cli("gate", "--vault", vault)
        out = res.stdout + res.stderr
        self.assertIn(
            "html-key-only-01",
            out,
            "gate without --task must select HTML lessons that have an answer key",
        )
        record_path = os.path.join(vault, "_system", "gate", "html-key-only-01.json")
        self.assertTrue(os.path.isfile(record_path), "gate must write a record for html-key-only-01")
        self.assertEqual(read_json(record_path).get("task"), "html-key-only-01")


class RemovedUnitIdentifiersSpecTest(unittest.TestCase):
    def test_no_removed_unit_identifiers_in_app_or_web_src(self):
        extensions = {
            ".py",
            ".js",
            ".mjs",
            ".cjs",
            ".ts",
            ".tsx",
            ".jsx",
            ".css",
            ".html",
            ".json",
        }
        hits = []
        for root in (os.path.join(ENGINE, "app"), os.path.join(ENGINE, "web", "src")):
            for dirpath, dirnames, filenames in os.walk(root):
                dirnames[:] = [
                    name for name in dirnames if name not in ("node_modules", "__pycache__")
                ]
                for name in sorted(filenames):
                    if os.path.splitext(name)[1].lower() not in extensions:
                        continue
                    path = os.path.join(dirpath, name)
                    try:
                        text = read_text(path)
                    except (OSError, UnicodeDecodeError):
                        continue
                    for match in REMOVED_REF_RE.finditer(text):
                        hits.append(
                            "%s: %s" % (os.path.relpath(path, ENGINE), match.group(0))
                        )
        self.assertEqual(
            hits,
            [],
            "removed unit identifiers still referenced:\n" + "\n".join(hits[:100]),
        )


if __name__ == "__main__":
    unittest.main()
