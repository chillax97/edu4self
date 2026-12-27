import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
ENGINE = os.path.dirname(HERE)
CLI = os.path.join(ENGINE, "edu4self")
SECTION_RE = re.compile(r"^##\s+(\d+)\.\s+", re.MULTILINE)
SKILL_LINE_RE = re.compile(r"^Skill:\s*.*$", re.MULTILINE)
SKILLS = ["storage-vs-retrieval-strength", "rereading-familiarity", "plan-retrieval-practice"]
TASK = "hlw-lesson-01"


def read_text(path):
    with open(path, encoding="utf-8") as fh:
        return fh.read()


def write_text(path, text):
    with open(path, "w", encoding="utf-8") as fh:
        fh.write(text)


def read_json(path):
    with open(path, encoding="utf-8") as fh:
        return json.load(fh)


def write_json(path, data):
    with open(path, "w", encoding="utf-8") as fh:
        json.dump(data, fh, indent=1)


def split_sections(text):
    matches = list(SECTION_RE.finditer(text))
    if not matches:
        return text, []
    preamble = text[:matches[0].start()]
    sections = []
    for idx, match in enumerate(matches):
        end = matches[idx + 1].start() if idx + 1 < len(matches) else len(text)
        sections.append((int(match.group(1)), text[match.start():end]))
    return preamble, sections


def set_section_skills(text, skill_map):
    preamble, sections = split_sections(text)
    rebuilt = [preamble]
    for num, body in sections:
        cleaned = SKILL_LINE_RE.sub("", body)
        lines = cleaned.splitlines(True)
        header = lines[0]
        rest = "".join(lines[1:]).lstrip("\n")
        skill = skill_map.get(num)
        inserted = "\nSkill: %s\n\n" % skill if skill else "\n"
        rebuilt.append(header + inserted + rest)
    return "".join(rebuilt)


class ExamCheckTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="edu4self-exam-")
        self.env = dict(
            os.environ,
            EDU4SELF_CONFIG_HOME=os.path.join(self.tmp, "cfg"),
            HOME=self.tmp,
            CLAUDE_CONFIG_DIR=os.path.join(self.tmp, "claude"),
            EDU4SELF_NO_UPDATE_CHECK="1",
        )
        self.env.pop("EDU4SELF_PORT", None)
        self.env.pop("EDU4SELF_VAULT", None)

    def tearDown(self):
        shutil.rmtree(self.tmp, ignore_errors=True)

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
        vault = os.path.join(self.tmp, "vault")
        res = self.run_cli("init", vault, "--name", "Kim", "--port", "4800")
        self.assertEqual(res.returncode, 0, res.stdout + res.stderr)
        return vault

    def check_vault(self, vault):
        res = self.run_cli("check", "--vault", vault)
        return res.returncode, res.stdout + res.stderr

    def lesson_key(self, vault):
        return os.path.join(vault, "_system", "keys", "how-learning-works", TASK + ".md")

    def set_task_skills(self, vault, skills):
        state_path = os.path.join(vault, "_system", "state.json")
        state = read_json(state_path)
        task = next(t for t in state["topics"][0]["queue"] if t["id"] == TASK)
        if skills is None:
            task.pop("skills", None)
        else:
            task["skills"] = skills
        write_json(state_path, state)

    def set_graph_retired(self, vault, skill_id):
        path = os.path.join(vault, "how-learning-works", "graph.json")
        graph = read_json(path)
        for skill in graph["skills"]:
            if skill["id"] == skill_id:
                skill["retired"] = True
        write_json(path, graph)

    def set_key_skills(self, vault, skill_map):
        path = self.lesson_key(vault)
        text = read_text(path)
        write_text(path, set_section_skills(text, skill_map))

    def test_key_covering_exactly_the_taught_skills_passes(self):
        vault = self.init_vault()
        self.set_task_skills(vault, SKILLS)
        rc, out = self.check_vault(vault)
        self.assertEqual(rc, 0, out)

    def test_question_on_an_untaught_skill_fails(self):
        vault = self.init_vault()
        self.set_task_skills(vault, SKILLS[:2])
        rc, out = self.check_vault(vault)
        self.assertEqual(rc, 1, out)
        self.assertIn("question 3 tests plan-retrieval-practice, which this lesson does not teach", out)

    def test_taught_skill_without_a_question_fails(self):
        vault = self.init_vault()
        self.set_task_skills(vault, SKILLS)
        self.set_key_skills(vault, {1: SKILLS[0], 2: "none", 3: SKILLS[2]})
        rc, out = self.check_vault(vault)
        self.assertEqual(rc, 1, out)
        self.assertIn("rereading-familiarity is taught but no question measures it", out)

    def test_unknown_skill_id_in_the_unit_fails(self):
        vault = self.init_vault()
        self.set_task_skills(vault, SKILLS + ["ghost-skill"])
        rc, out = self.check_vault(vault)
        self.assertEqual(rc, 1, out)
        self.assertIn("ghost-skill", out)
        self.assertIn("not a skill in graph.json", out)

    def test_lesson_without_skills_is_unaffected(self):
        vault = self.init_vault()
        self.set_task_skills(vault, None)
        rc, out = self.check_vault(vault)
        self.assertEqual(rc, 0, out)

    def test_retired_skill_id_in_the_task_fails(self):
        vault = self.init_vault()
        self.set_task_skills(vault, SKILLS)
        self.set_graph_retired(vault, SKILLS[1])
        rc, out = self.check_vault(vault)
        self.assertEqual(rc, 1, out)
        self.assertIn(SKILLS[1], out)
        self.assertIn("is retired", out)


if __name__ == "__main__":
    unittest.main()
