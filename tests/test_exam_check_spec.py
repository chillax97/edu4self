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
        skill_lines = skill_map.get(num, [])
        if isinstance(skill_lines, str):
            skill_lines = [skill_lines]
        if skill_lines:
            inserted = "\n" + "\n".join("Skill: " + s for s in skill_lines) + "\n\n"
        else:
            inserted = "\n"
        rebuilt.append(header + inserted + rest)
    return "".join(rebuilt)


class ExamCheckSpecTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="edu4self-exam-spec-")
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

    def check_vault(self, vault):
        res = self.run_cli("check", "--vault", vault)
        return res.returncode, res.stdout + res.stderr

    def open_vault(self):
        vault = os.path.join(self.tmp, "vault")
        res = self.run_cli("init", vault, "--name", "Kim", "--port", "4800")
        self.assertEqual(res.returncode, 0, res.stdout + res.stderr)
        state_path = os.path.join(vault, "_system", "state.json")
        state = read_json(state_path)
        topic = state["topics"][0]
        lesson = next(t for t in topic["queue"] if t.get("kind") == "lesson")
        key_path = os.path.join(vault, "_system", "keys", topic["path"], lesson["id"] + ".md")
        graph_path = os.path.join(vault, topic["path"], "graph.json")
        unit_path = os.path.join(vault, lesson["unit"])
        self.assertTrue(os.path.isfile(key_path), key_path)
        self.assertTrue(os.path.isfile(graph_path), graph_path)
        self.assertTrue(os.path.isfile(unit_path), unit_path)
        return vault, state_path, state, topic, lesson, key_path, graph_path, unit_path

    def key_skills(self, key_path):
        _, sections = split_sections(read_text(key_path))
        skills = []
        for _, body in sections:
            value = SKILL_LINE_RE.search(body).group(0)[len("Skill:"):].strip()
            if value.lower() != "none":
                skills.append(value)
        return skills

    def set_unit_skills(self, unit_path, skills):
        unit = read_json(unit_path)
        unit["skills"] = skills
        write_json(unit_path, unit)

    def set_key_skills(self, key_path, skill_map):
        write_text(key_path, set_section_skills(read_text(key_path), skill_map))

    def add_graph_skill(self, graph_path, skill_id):
        graph = read_json(graph_path)
        graph["skills"].append(
            {
                "id": skill_id,
                "name": "Spaced review",
                "region": graph["regions"][0]["code"],
                "can": "Review material on a schedule.",
                "requires": [],
            }
        )
        write_json(graph_path, graph)

    def add_question(self, key_path, unit_path, n, skill):
        text = read_text(key_path).rstrip("\n")
        text += (
            "\n\n## %d. Extra question\n\nSkill: %s\n\nRequired:\n- %da. A spaced review point.\n"
            % (n, skill, n)
        )
        write_text(key_path, text)
        unit = read_json(unit_path)
        for step in unit["steps"]:
            if step.get("kind") == "produce":
                step["questions"].append({"n": n, "prompt": "Name a spaced review move."})
                break
        else:
            self.fail("unit has no produce step")
        write_json(unit_path, unit)

    def test_unit_skills_matching_key_pass(self):
        vault, _, _, _, _, key_path, _, unit_path = self.open_vault()
        skills = self.key_skills(key_path)
        self.assertTrue(skills)
        self.assertEqual(read_json(unit_path)["skills"], skills)
        rc, out = self.check_vault(vault)
        self.assertEqual(rc, 0, out)

    def test_extra_question_on_skill_not_in_unit_fails(self):
        vault, _, _, _, _, key_path, graph_path, unit_path = self.open_vault()
        self.add_graph_skill(graph_path, "spaced-review")
        self.add_question(key_path, unit_path, 4, "spaced-review")
        rc, out = self.check_vault(vault)
        self.assertEqual(rc, 1, out)
        self.assertIn("does not teach", out)
        self.assertIn("spaced-review", out)

    def test_unit_skill_without_question_fails(self):
        vault, _, _, _, _, _, graph_path, unit_path = self.open_vault()
        self.add_graph_skill(graph_path, "spaced-review")
        unit = read_json(unit_path)
        self.set_unit_skills(unit_path, unit["skills"] + ["spaced-review"])
        rc, out = self.check_vault(vault)
        self.assertEqual(rc, 1, out)
        self.assertIn("no question measures it", out)
        self.assertIn("spaced-review", out)

    def test_unknown_skill_in_unit_fails(self):
        vault, _, _, _, _, _, _, unit_path = self.open_vault()
        unit = read_json(unit_path)
        self.set_unit_skills(unit_path, unit["skills"] + ["ghost-skill"])
        rc, out = self.check_vault(vault)
        self.assertEqual(rc, 1, out)
        self.assertIn("ghost-skill", out)

    def test_skill_none_is_allowed(self):
        vault, _, _, _, _, key_path, _, unit_path = self.open_vault()
        skills = self.key_skills(key_path)
        skill_map = {2: "none", 3: "none"}
        skill_map[1] = skills[0]
        self.set_key_skills(key_path, skill_map)
        self.set_unit_skills(unit_path, [skills[0]])
        rc, out = self.check_vault(vault)
        self.assertEqual(rc, 0, out)

    def test_lesson_without_unit_is_unaffected(self):
        vault, state_path, state, topic, lesson, _, _, unit_path = self.open_vault()
        self.set_unit_skills(unit_path, ["storage-vs-retrieval-strength"])
        lesson.pop("unit", None)
        write_json(state_path, state)
        rc, out = self.check_vault(vault)
        self.assertEqual(rc, 0, out)

    def test_unit_without_skills_is_unaffected(self):
        vault, _, _, _, _, key_path, _, unit_path = self.open_vault()
        unit = read_json(unit_path)
        unit.pop("skills", None)
        unit.pop("skill", None)
        write_json(unit_path, unit)
        self.set_key_skills(key_path, {1: "rereading-familiarity", 2: "rereading-familiarity",
                                       3: "plan-retrieval-practice"})
        rc, out = self.check_vault(vault)
        self.assertEqual(rc, 0, out)


if __name__ == "__main__":
    unittest.main()
