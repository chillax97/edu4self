import json
import os
import re
from dataclasses import dataclass
from typing import Dict, List, Optional, Tuple


@dataclass(frozen=True)
class Region:
    code: str
    name: str


@dataclass(frozen=True)
class Skill:
    id: str
    name: str
    region: str
    can: str
    requires: Tuple[str, ...] = ()
    retired: bool = False


@dataclass(frozen=True)
class Graph:
    schema: int
    topic: str
    version: int
    regions: Tuple[Region, ...]
    skills: Tuple[Skill, ...]
    changes: Tuple[dict, ...] = ()


@dataclass(frozen=True)
class KeySection:
    n: int
    skill: Optional[str]
    skill_count: int
    points: Tuple[str, ...] = ()
    open: bool = False


@dataclass(frozen=True)
class TopicContent:
    graph: Optional[Graph]
    keys: Dict[str, List[KeySection]]


class ContentError(Exception):
    def __init__(self, problems):
        self.problems = list(problems)
        super().__init__("; ".join(self.problems) or "invalid content")


SKILL_ID = re.compile(r"^[a-z0-9][a-z0-9-]{0,47}$")
SECTION = re.compile(r"^##\s+(\d+)\.\s*")
SKILL_LINE = re.compile(r"^Skill:\s*(.*?)\s*$")
REQUIRED_LINE = re.compile(r"^Required\b")
CRITERIA_LINE = re.compile(r"^Criteria\b")
POINT_LINE = re.compile(r"^[-*]\s+(\d+[a-z]*)\.\s")


def parse_graph(raw: dict) -> Graph:
    problems = []
    if not isinstance(raw, dict):
        raise ContentError(["graph.json: the top level must be an object"])
    if "schema" not in raw:
        problems.append("graph.json: missing required field schema")
    elif type(raw["schema"]) is not int or raw["schema"] != 1:
        problems.append("graph.json: schema must be 1")
    if "topic" not in raw:
        problems.append("graph.json: missing required field topic")
    elif not isinstance(raw["topic"], str) or not raw["topic"].strip():
        problems.append("graph.json: topic must be a non-empty string")
    if "version" not in raw:
        problems.append("graph.json: missing required field version")
    elif type(raw["version"]) is not int or raw["version"] < 1:
        problems.append("graph.json: version must be an integer of at least 1")
    regions = []
    if "regions" not in raw:
        problems.append("graph.json: missing required field regions")
    elif not isinstance(raw["regions"], list):
        problems.append("graph.json: regions must be a list")
    else:
        for i, r in enumerate(raw["regions"]):
            if not isinstance(r, dict):
                problems.append("graph.json: regions[%d] must be an object" % i)
                continue
            if "code" not in r:
                problems.append("graph.json: regions[%d] missing code" % i)
            elif not isinstance(r["code"], str) or not r["code"].strip():
                problems.append("graph.json: regions[%d] code must be a non-empty string" % i)
            if "name" not in r:
                problems.append("graph.json: regions[%d] missing name" % i)
            elif not isinstance(r["name"], str):
                problems.append("graph.json: regions[%d] name must be a string" % i)
            regions.append(Region(r.get("code") if isinstance(r.get("code"), str) else "",
                                  r.get("name") if isinstance(r.get("name"), str) else ""))
    skills = []
    if "skills" not in raw:
        problems.append("graph.json: missing required field skills")
    elif not isinstance(raw["skills"], list):
        problems.append("graph.json: skills must be a list")
    else:
        for i, s in enumerate(raw["skills"]):
            if not isinstance(s, dict):
                problems.append("graph.json: skills[%d] must be an object" % i)
                continue
            label = s.get("id") if isinstance(s.get("id"), str) else "skills[%d]" % i
            for key in ("id", "name", "region", "can", "requires"):
                if key not in s:
                    problems.append("graph.json: skill %s missing %s" % (label, key))
            if "id" in s and (not isinstance(s["id"], str) or not s["id"].strip()):
                problems.append("graph.json: skill %s id must be a non-empty string" % label)
            if "name" in s and not isinstance(s["name"], str):
                problems.append("graph.json: skill %s name must be a string" % label)
            if "region" in s and not isinstance(s["region"], str):
                problems.append("graph.json: skill %s region must be a string" % label)
            if "can" in s and not isinstance(s["can"], str):
                problems.append("graph.json: skill %s can must be a string" % label)
            if "requires" in s:
                if not isinstance(s["requires"], list) or not all(isinstance(x, str) for x in s["requires"]):
                    problems.append("graph.json: skill %s requires must be a list of skill ids" % label)
            if "retired" in s and not isinstance(s["retired"], bool):
                problems.append("graph.json: skill %s retired must be true or false" % label)
            skills.append(Skill(s.get("id") if isinstance(s.get("id"), str) else "",
                                s.get("name") if isinstance(s.get("name"), str) else "",
                                s.get("region") if isinstance(s.get("region"), str) else "",
                                s.get("can") if isinstance(s.get("can"), str) else "",
                                tuple(s.get("requires") or ()),
                                s.get("retired") is True))
    changes = ()
    if "changes" in raw:
        if not isinstance(raw["changes"], list):
            problems.append("graph.json: changes must be a list")
        else:
            for i, c in enumerate(raw["changes"]):
                if not isinstance(c, dict):
                    problems.append("graph.json: changes[%d] must be an object" % i)
                    continue
                if type(c.get("version")) is not int:
                    problems.append("graph.json: changes[%d] version must be an integer" % i)
                if not isinstance(c.get("date"), str):
                    problems.append("graph.json: changes[%d] date must be a string" % i)
                if not isinstance(c.get("why"), str):
                    problems.append("graph.json: changes[%d] why must be a string" % i)
            changes = tuple(raw["changes"])
    if problems:
        raise ContentError(problems)
    return Graph(raw["schema"], raw["topic"], raw["version"], tuple(regions), tuple(skills), changes)


def _cycle(skills: Tuple[Skill, ...]) -> Optional[List[str]]:
    ids = {s.id for s in skills}
    adj = {s.id: [r for r in s.requires if r in ids] for s in skills}
    colour = {}
    path = []

    def visit(node):
        colour[node] = 1
        path.append(node)
        for nxt in adj[node]:
            if colour.get(nxt) == 1:
                return path[path.index(nxt):] + [nxt]
            if not colour.get(nxt):
                found = visit(nxt)
                if found:
                    return found
        path.pop()
        colour[node] = 2
        return None

    for node in adj:
        if not colour.get(node):
            found = visit(node)
            if found:
                return found
    return None


def graph_problems(graph: Graph) -> List[str]:
    problems = []
    codes = [r.code for r in graph.regions]
    for code in sorted({c for c in codes if codes.count(c) > 1}):
        problems.append("graph.json: region code %r appears more than once" % code)
    regions = set(codes)
    seen = set()
    for s in graph.skills:
        if not SKILL_ID.match(s.id):
            problems.append("graph.json: skill id %r must match %s" % (s.id, SKILL_ID.pattern))
        if s.id in seen:
            problems.append("graph.json: skill id %r appears more than once" % s.id)
        seen.add(s.id)
    ids = {s.id for s in graph.skills}
    for s in graph.skills:
        if s.region not in regions:
            problems.append("graph.json: skill %s region %r is not a region code in the file" % (s.id, s.region))
        for req in s.requires:
            if req not in ids:
                problems.append("graph.json: skill %s requires unknown skill %r" % (s.id, req))
    cycle = _cycle(graph.skills)
    if cycle:
        problems.append("graph.json: requires cycle: %s" % " -> ".join(cycle))
    return problems


UNIT_ID = re.compile(r"^[a-z0-9][a-z0-9-]*$")
UNIT_STEP_KINDS = ("predict", "explain", "worked", "faded", "produce")
UNIT_VISUAL_KINDS = ("formula-explorer", "diagram-svg", "code-trace")


def _text(value) -> bool:
    return isinstance(value, str) and bool(value.strip())


def _number(value) -> bool:
    return isinstance(value, (int, float)) and not isinstance(value, bool)


def _unit_path_problem(rel_path) -> Optional[str]:
    if not isinstance(rel_path, str) or not rel_path:
        return "unit.json: path must be a non-empty string"
    if rel_path.startswith("/") or not rel_path.endswith(".json"):
        return "unit.json: path %r must be relative and end in .json" % rel_path
    parts = rel_path.split("/")
    if "" in parts or ".." in parts or parts[0] == "_system":
        return "unit.json: path %r must stay inside the vault and out of _system/" % rel_path
    return None


def _unit_visual_problems(visual, where: str) -> List[str]:
    if not isinstance(visual, dict):
        return ["unit.json: %s must be an object" % where]
    kind = visual.get("kind")
    if kind not in UNIT_VISUAL_KINDS:
        return ["unit.json: %s.kind must be one of %s" % (where, ", ".join(UNIT_VISUAL_KINDS))]
    problems = []
    if kind == "formula-explorer":
        if not _text(visual.get("formula")):
            problems.append("unit.json: %s.formula must be a non-empty string" % where)
        params = visual.get("params")
        if not isinstance(params, list) or not params:
            problems.append("unit.json: %s.params must be a non-empty list" % where)
        else:
            for i, param in enumerate(params):
                label = "%s.params[%d]" % (where, i)
                if not isinstance(param, dict):
                    problems.append("unit.json: %s must be an object" % label)
                    continue
                for key in ("name", "label"):
                    if not isinstance(param.get(key), str):
                        problems.append("unit.json: %s.%s must be a string" % (label, key))
                for key in ("min", "max", "step", "value"):
                    if not _number(param.get(key)):
                        problems.append("unit.json: %s.%s must be a number" % (label, key))
                if _number(param.get("min")) and _number(param.get("max")) and not param["min"] < param["max"]:
                    problems.append("unit.json: %s min must be less than max" % label)
                if _number(param.get("step")) and param["step"] <= 0:
                    problems.append("unit.json: %s step must be greater than 0" % label)
        if "unit" in visual and not isinstance(visual["unit"], str):
            problems.append("unit.json: %s.unit must be a string" % where)
        if "caption" in visual and not isinstance(visual["caption"], str):
            problems.append("unit.json: %s.caption must be a string" % where)
    elif kind == "diagram-svg":
        if not _text(visual.get("svg")):
            problems.append("unit.json: %s.svg must be a non-empty string" % where)
        elif not visual["svg"].startswith("<svg"):
            problems.append("unit.json: %s.svg must start with <svg" % where)
        if "caption" in visual and not isinstance(visual["caption"], str):
            problems.append("unit.json: %s.caption must be a string" % where)
    else:
        if not _text(visual.get("code")):
            problems.append("unit.json: %s.code must be a non-empty string" % where)
        steps = visual.get("steps")
        if not isinstance(steps, list) or not steps:
            problems.append("unit.json: %s.steps must be a non-empty list" % where)
        else:
            for i, step in enumerate(steps):
                label = "%s.steps[%d]" % (where, i)
                if not isinstance(step, dict):
                    problems.append("unit.json: %s must be an object" % label)
                    continue
                line = step.get("line")
                if not isinstance(line, int) or isinstance(line, bool) or line < 1:
                    problems.append("unit.json: %s.line must be an integer of at least 1" % label)
                if not isinstance(step.get("note"), str):
                    problems.append("unit.json: %s.note must be a string" % label)
                if "state" in step and not isinstance(step["state"], dict):
                    problems.append("unit.json: %s.state must be an object" % label)
        if "language" in visual and not isinstance(visual["language"], str):
            problems.append("unit.json: %s.language must be a string" % where)
    return problems


def _unit_check_problems(check, where: str) -> List[str]:
    if not isinstance(check, dict):
        return ["unit.json: %s must be an object" % where]
    kind = check.get("type")
    problems = []
    if kind == "mcq":
        options = check.get("options")
        if not isinstance(options, list) or len(options) < 2 or not all(_text(o) for o in options):
            problems.append("unit.json: %s.options must be a list of at least 2 non-empty strings" % where)
        answer = check.get("answer")
        if not isinstance(answer, int) or isinstance(answer, bool):
            problems.append("unit.json: %s.answer must be an integer" % where)
        elif isinstance(options, list) and not 0 <= answer < len(options):
            problems.append("unit.json: %s.answer must index one of the options" % where)
    elif kind == "number":
        if not _number(check.get("value")):
            problems.append("unit.json: %s.value must be a number" % where)
        if "tolerance" in check and (not _number(check["tolerance"]) or check["tolerance"] < 0):
            problems.append("unit.json: %s.tolerance must be a number of at least 0" % where)
    elif kind == "short-text":
        accept = check.get("accept")
        if not isinstance(accept, list) or not accept or not all(_text(a) for a in accept):
            problems.append("unit.json: %s.accept must be a non-empty list of non-empty strings" % where)
    else:
        problems.append("unit.json: %s.type must be mcq, number or short-text" % where)
    return problems


def _unit_step_problems(step, index: int) -> List[str]:
    where = "steps[%d]" % index
    if not isinstance(step, dict):
        return ["unit.json: %s must be an object" % where]
    kind = step.get("kind")
    if kind not in UNIT_STEP_KINDS:
        return ["unit.json: %s.kind must be one of %s" % (where, ", ".join(UNIT_STEP_KINDS))]
    problems = []
    if "title" in step and not isinstance(step["title"], str):
        problems.append("unit.json: %s.title must be a string" % where)
    if kind == "predict":
        for key in ("prompt", "reveal"):
            if not _text(step.get(key)):
                problems.append("unit.json: %s.%s must be a non-empty string" % (where, key))
    elif kind == "explain":
        for key in ("heading", "body"):
            if not _text(step.get(key)):
                problems.append("unit.json: %s.%s must be a non-empty string" % (where, key))
        if "visual" in step:
            problems.extend(_unit_visual_problems(step["visual"], where + ".visual"))
    elif kind == "worked":
        if not _text(step.get("prompt")):
            problems.append("unit.json: %s.prompt must be a non-empty string" % where)
        steps = step.get("steps")
        if not isinstance(steps, list) or not steps or not all(_text(s) for s in steps):
            problems.append("unit.json: %s.steps must be a non-empty list of non-empty strings" % where)
    elif kind == "faded":
        for key in ("prompt", "ask", "explain"):
            if not _text(step.get(key)):
                problems.append("unit.json: %s.%s must be a non-empty string" % (where, key))
        if "given" in step and (not isinstance(step["given"], list) or not all(isinstance(g, str) for g in step["given"])):
            problems.append("unit.json: %s.given must be a list of strings" % where)
        problems.extend(_unit_check_problems(step.get("check"), where + ".check"))
    else:
        closed_book = step.get("closed_book")
        if not isinstance(closed_book, bool):
            problems.append("unit.json: %s.closed_book must be true or false" % where)
        for key in ("calculator",):
            if key in step and not isinstance(step[key], bool):
                problems.append("unit.json: %s.%s must be true or false" % (where, key))
        if "intro" in step and not isinstance(step["intro"], str):
            problems.append("unit.json: %s.intro must be a string" % where)
        questions = step.get("questions")
        if questions is not None and not isinstance(questions, list):
            problems.append("unit.json: %s.questions must be a list" % where)
            questions = []
        questions = questions or []
        last = 0
        for i, question in enumerate(questions):
            label = "%s.questions[%d]" % (where, i)
            if not isinstance(question, dict):
                problems.append("unit.json: %s must be an object" % label)
                continue
            n = question.get("n")
            if not isinstance(n, int) or isinstance(n, bool) or n < 1:
                problems.append("unit.json: %s.n must be an integer of at least 1" % label)
            elif n <= last:
                problems.append("unit.json: %s.n must be unique and ascending" % label)
            else:
                last = n
            if not _text(question.get("prompt")):
                problems.append("unit.json: %s.prompt must be a non-empty string" % label)
            if "hint" in question:
                hint = question.get("hint")
                if not isinstance(hint, str) or not 1 <= len(hint) <= 600 or not hint.strip():
                    problems.append("unit.json: %s.hint must be a string of 1 to 600 characters" % label)
        exercise = step.get("exercise")
        if "exercise" in step and not _text(exercise):
            problems.append("unit.json: %s.exercise must be a non-empty string" % where)
        if not questions and not _text(exercise):
            problems.append("unit.json: %s needs questions or an exercise" % where)
        if questions and closed_book is not True:
            problems.append("unit.json: %s.closed_book must be true when there are questions" % where)
    return problems


def parse_unit(raw: dict) -> dict:
    if not isinstance(raw, dict):
        raise ContentError(["unit.json: the top level must be an object"])
    problems = []
    if "schema" not in raw:
        problems.append("unit.json: missing required field schema")
    elif type(raw["schema"]) is not int or raw["schema"] != 1:
        problems.append("unit.json: schema must be 1")
    unit_id = raw.get("id")
    if not _text(unit_id):
        problems.append("unit.json: id must be a non-empty string")
    elif not UNIT_ID.match(unit_id):
        problems.append("unit.json: id %r must match %s" % (unit_id, UNIT_ID.pattern))
    if not _text(raw.get("topic")):
        problems.append("unit.json: topic must be a non-empty string")
    title = raw.get("title")
    if not _text(title) or len(title) > 200:
        problems.append("unit.json: title must be a non-empty string of at most 200 characters")
    if "skill" in raw and not _text(raw["skill"]):
        problems.append("unit.json: skill must be a non-empty string")
    if "skills" in raw:
        skills = raw["skills"]
        if not isinstance(skills, list) or not all(_text(s) for s in skills):
            problems.append("unit.json: skills must be a list of non-empty strings")
    if "minutes" in raw:
        minutes = raw["minutes"]
        if not isinstance(minutes, int) or isinstance(minutes, bool) or not 1 <= minutes <= 240:
            problems.append("unit.json: minutes must be an integer from 1 to 240")
    if "sources" in raw:
        sources = raw["sources"]
        if not isinstance(sources, list) or not all(_text(s) for s in sources):
            problems.append("unit.json: sources must be a list of non-empty strings")
    steps = raw.get("steps")
    if "steps" not in raw:
        problems.append("unit.json: missing required field steps")
    elif not isinstance(steps, list) or not steps:
        problems.append("unit.json: steps must be a non-empty list")
    else:
        for i, step in enumerate(steps):
            problems.extend(_unit_step_problems(step, i))
    if problems:
        raise ContentError(problems)
    return raw


def _unit_skill_ids(unit: dict) -> List[str]:
    ids = []
    skill = unit.get("skill")
    if isinstance(skill, str):
        ids.append(skill)
    for skill_id in unit.get("skills") or []:
        if isinstance(skill_id, str) and skill_id not in ids:
            ids.append(skill_id)
    return ids


def exam_problems(unit: dict, key_sections: Optional[List[KeySection]],
                  graph: Optional[Graph]) -> List[str]:
    problems = []
    if graph is None:
        return problems
    skills = {s.id: s for s in graph.skills}
    taught = [s for s in _unit_skill_ids(unit) if s in skills and not skills[s].retired]
    if not taught:
        return problems
    measured = []
    for section in key_sections or []:
        if section.skill is None:
            continue
        skill = skills.get(section.skill)
        if skill is None or skill.retired:
            continue
        if section.skill not in taught:
            problems.append("question %d tests %s, which this lesson does not teach"
                            % (section.n, section.skill))
        measured.append(section.skill)
    for skill_id in taught:
        if skill_id not in measured:
            problems.append("%s is taught but no question measures it" % skill_id)
    return problems


def unit_problems(unit: dict, topic_id: str, task_id: str, graph: Optional[Graph],
                  key_sections: Optional[List[KeySection]]) -> List[str]:
    problems = []
    if unit.get("id") != task_id:
        problems.append("unit.json: id %r must match the task id %r" % (unit.get("id"), task_id))
    if unit.get("topic") != topic_id:
        problems.append("unit.json: topic %r must match the topic id %r" % (unit.get("topic"), topic_id))
    if graph is not None:
        skills = {s.id: s for s in graph.skills}
        for skill_id in _unit_skill_ids(unit):
            skill = skills.get(skill_id)
            if skill is None:
                problems.append("unit.json: skill %r is not a skill in graph.json" % skill_id)
            elif skill.retired:
                problems.append("unit.json: skill %r is retired" % skill_id)
    if key_sections is not None:
        numbers = []
        for step in unit.get("steps") or []:
            if isinstance(step, dict) and step.get("kind") == "produce":
                for question in step.get("questions") or []:
                    n = question.get("n") if isinstance(question, dict) else None
                    if isinstance(n, int) and not isinstance(n, bool):
                        numbers.append(n)
        expected = sorted(s.n for s in key_sections)
        if numbers and sorted(numbers) != expected:
            problems.append("unit.json: produce questions %s must match the answer key's sections %s"
                            % (sorted(numbers), expected))
    return problems


def load_unit(root: str, rel_path: str) -> dict:
    reason = _unit_path_problem(rel_path)
    if reason:
        raise ContentError([reason])
    target = os.path.realpath(os.path.join(root, rel_path))
    root_real = os.path.realpath(root)
    if not (target == root_real or target.startswith(root_real + os.sep)):
        raise ContentError(["unit.json: path %r is outside the vault" % rel_path])
    if not os.path.isfile(target):
        raise ContentError(["unit.json: file not found: %s" % rel_path])
    try:
        with open(target, encoding="utf-8") as fh:
            raw = json.load(fh)
    except (OSError, ValueError) as exc:
        raise ContentError(["unit.json: %s is not valid JSON: %s" % (rel_path, exc)])
    return parse_unit(raw)


def parse_key(text: str) -> List[KeySection]:
    sections = []
    current = None
    found = []
    points = []
    required = False
    is_open = False

    def flush():
        if current is not None:
            skill = None
            if len(found) == 1:
                value = found[0]
                skill = None if value.lower() == "none" else value
            sections.append(KeySection(current, skill, len(found), tuple(points), is_open))

    for line in text.splitlines():
        heading = SECTION.match(line)
        if heading:
            flush()
            current = int(heading.group(1))
            found = []
            points = []
            required = False
            is_open = False
            continue
        if current is None:
            continue
        stripped = line.strip()
        skill_line = SKILL_LINE.match(stripped)
        if skill_line:
            found.append(skill_line.group(1))
            continue
        if REQUIRED_LINE.match(stripped):
            required = True
            continue
        if CRITERIA_LINE.match(stripped):
            required = True
            is_open = True
            continue
        if required:
            point = POINT_LINE.match(stripped)
            if point:
                if point.group(1) not in points:
                    points.append(point.group(1))
            elif stripped and not line[:1].isspace():
                required = False
    flush()
    return sections


def key_section_text(key_text: str, n: int) -> Optional[str]:
    if not isinstance(key_text, str) or not isinstance(n, int) or isinstance(n, bool):
        return None
    lines = key_text.splitlines()
    start = None
    end = len(lines)
    for i, line in enumerate(lines):
        heading = SECTION.match(line)
        if heading is None:
            continue
        if start is not None:
            end = i
            break
        if int(heading.group(1)) == n:
            start = i
    if start is None:
        return None
    section = "\n".join(lines[start:end]).strip()
    return section or None


def key_points_text(key_text: str, n: int) -> Optional[str]:
    section = key_section_text(key_text, n)
    if section is None:
        return None
    points = [line.strip() for line in section.splitlines() if POINT_LINE.match(line.strip())]
    return "\n".join(points) if points else None


def task_skills(topic: TopicContent, task_id: str) -> List[str]:
    skills = []
    for section in topic.keys.get(task_id, []):
        if section.skill and section.skill not in skills:
            skills.append(section.skill)
    return skills


def load_content(root: str, state: dict) -> Dict[str, TopicContent]:
    content = {}
    for topic in state.get("topics", []) or []:
        if not isinstance(topic, dict):
            continue
        tid = topic.get("id") if isinstance(topic.get("id"), str) else topic.get("path")
        if not isinstance(tid, str):
            continue
        path = topic.get("path") if isinstance(topic.get("path"), str) else ""
        graph = None
        graph_path = os.path.join(root, path, "graph.json")
        if os.path.isfile(graph_path):
            try:
                with open(graph_path, encoding="utf-8") as fh:
                    raw = json.load(fh)
            except (OSError, ValueError) as exc:
                raise ContentError(["topic %s: graph.json is not valid JSON: %s" % (tid, exc)])
            try:
                graph = parse_graph(raw)
            except ContentError as exc:
                raise ContentError(["topic %s: %s" % (tid, p) for p in exc.problems])
        keys = {}
        key_dir = os.path.join(root, "_system", "keys", path)
        if os.path.isdir(key_dir):
            for name in sorted(os.listdir(key_dir)):
                full = os.path.join(key_dir, name)
                if name.endswith(".md") and os.path.isfile(full):
                    with open(full, encoding="utf-8") as fh:
                        keys[name[:-3]] = parse_key(fh.read())
        content[tid] = TopicContent(graph, keys)
    return content


def _owner(entry: dict, task_topic: Dict[str, dict]) -> Optional[str]:
    for field_name in ("from", "key"):
        value = entry.get(field_name)
        if isinstance(value, str):
            task = value.split("#", 1)[0]
            if task in task_topic:
                return task_topic[task].get("id")
    return None


def link_problems(state: dict, content: Dict[str, TopicContent]) -> List[str]:
    problems = []
    topics = [t for t in state.get("topics", []) or [] if isinstance(t, dict)]
    task_topic = {}
    for topic in topics:
        for task in topic.get("queue", []) or []:
            if isinstance(task, dict) and isinstance(task.get("id"), str):
                task_topic.setdefault(task["id"], topic)
    for topic in topics:
        tid = topic.get("id")
        tc = content.get(tid)
        if tc is None and isinstance(topic.get("path"), str):
            tc = content.get(topic["path"])
        if tc is None or tc.graph is None:
            continue
        if tc.graph.topic != tid:
            problems.append("topic %s: graph.json topic is %r" % (tid, tc.graph.topic))
        skills = {s.id: s for s in tc.graph.skills}
        for task_id, sections in tc.keys.items():
            for section in sections:
                label = "%s.md section %d" % (task_id, section.n)
                if section.skill_count == 0:
                    problems.append("key %s: no Skill: line" % label)
                elif section.skill_count > 1:
                    problems.append("key %s: more than one Skill: line" % label)
                elif section.skill is not None:
                    skill = skills.get(section.skill)
                    if skill is None:
                        problems.append("key %s: Skill: %s is not a skill in graph.json" % (label, section.skill))
                    elif skill.retired:
                        problems.append("key %s: Skill: %s is retired" % (label, section.skill))
        recalls = [r for r in topic.get("recall", []) or [] if isinstance(r, dict)]
        for entry in state.get("recall", []) or []:
            if isinstance(entry, dict) and _owner(entry, task_topic) == tid:
                recalls.append(entry)
        for entry in recalls:
            key = entry.get("key")
            if not isinstance(key, str):
                continue
            if "#" not in key:
                problems.append("recall %s: key %r must be <task-id>#<section>" % (entry.get("id"), key))
                continue
            task, _, number = key.rpartition("#")
            try:
                n = int(number)
            except ValueError:
                problems.append("recall %s: key %r must be <task-id>#<section>" % (entry.get("id"), key))
                continue
            sections = tc.keys.get(task)
            if sections is None:
                problems.append("recall %s: key %r points to a missing key file %s.md" % (entry.get("id"), key, task))
            elif not any(section.n == n for section in sections):
                problems.append("recall %s: key %r points to a missing section %d in %s.md"
                                % (entry.get("id"), key, n, task))
    return problems


def unit_link_problems(root: str, state: dict, loaded: Dict[str, TopicContent]) -> List[str]:
    problems = []
    for topic in state.get("topics", []) or []:
        if not isinstance(topic, dict):
            continue
        tid = topic.get("id") if isinstance(topic.get("id"), str) else topic.get("path")
        tid = tid if isinstance(tid, str) else ""
        tc = loaded.get(tid)
        graph = tc.graph if tc is not None else None
        keys = tc.keys if tc is not None else {}
        for task in topic.get("queue", []) or []:
            if not isinstance(task, dict) or "unit" not in task or task["unit"] is None:
                continue
            task_id = task.get("id") if isinstance(task.get("id"), str) else "?"
            label = "task %s unit" % task_id
            reason = _unit_path_problem(task["unit"])
            if reason:
                problems.append("%s: %s" % (label, reason))
                continue
            try:
                unit = load_unit(root, task["unit"])
            except ContentError as exc:
                problems.extend("%s: %s" % (label, p) for p in exc.problems)
                continue
            for problem in unit_problems(unit, tid, task_id, graph, keys.get(task_id)):
                problems.append("%s: %s" % (label, problem))
            if task.get("kind") == "lesson":
                for problem in exam_problems(unit, keys.get(task_id), graph):
                    problems.append("%s: %s" % (label, problem))
            exercise = task.get("exercise")
            if isinstance(exercise, str):
                for step in unit.get("steps") or []:
                    if isinstance(step, dict) and step.get("kind") == "produce" \
                            and isinstance(step.get("exercise"), str) and step["exercise"] != exercise:
                        problems.append("%s: exercise %r must match the task's exercise %r"
                                        % (label, step["exercise"], exercise))
    return problems


RESOURCES_URL_END = re.compile(r"https?://\S+[)>.,;]*$")
RESOURCES_HEADING = re.compile(r"^#{1,6}\s+(.*)$")
RESOURCES_ITEM = re.compile(r"^(?:[-*+]|\d+[.)])\s+(.*)$")


def _resource_note_has_source(text: str) -> bool:
    note = text.strip()
    core = note.rstrip(".,;:!?")
    if core.endswith("[model knowledge]") or core.endswith("]]"):
        return True
    return RESOURCES_URL_END.search(note) is not None


def resources_problems(text: str) -> List[Tuple[int, str]]:
    """[(line, problem)] for every note in RESOURCES.md that names no source."""
    notes = []
    heading = ""
    for number, raw in enumerate(str(text).splitlines(), start=1):
        line = raw.strip()
        found = RESOURCES_HEADING.match(line)
        if found:
            heading = found.group(1).strip()
            continue
        if not line:
            continue
        item = RESOURCES_ITEM.match(line) if not raw[:1].isspace() else None
        if item:
            notes.append({"line": number, "heading": heading, "text": item.group(1).strip()})
        elif raw[:1].isspace() and notes:
            notes[-1]["text"] += " " + line
    problems = []
    for note in notes:
        if note["heading"].lower().startswith("gaps"):
            continue
        if not _resource_note_has_source(note["text"]):
            problems.append((note["line"], "a note names no source; end it with a URL, "
                                           "[model knowledge] or a [[vault link]]"))
    return problems


def problems(root: str, state: dict) -> Tuple[Dict[str, TopicContent], List[str]]:
    try:
        loaded = load_content(root, state)
    except ContentError as exc:
        return {}, exc.problems
    found = []
    for tid, tc in loaded.items():
        if tc.graph is not None:
            found.extend("topic %s: %s" % (tid, p) for p in graph_problems(tc.graph))
    found.extend(link_problems(state, loaded))
    found.extend(unit_link_problems(root, state, loaded))
    return loaded, found
