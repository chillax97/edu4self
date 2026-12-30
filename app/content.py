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


def exam_problems(task: dict, key_sections: Optional[List[KeySection]],
                  graph: Optional[Graph]) -> List[str]:
    problems = []
    if graph is None:
        return problems
    declared = task.get("skills") if isinstance(task, dict) else None
    if declared is None:
        return problems
    if not isinstance(declared, list) or not all(isinstance(s, str) and s.strip() for s in declared):
        return ["skills must be a list of non-empty strings"]
    skills = {s.id: s for s in graph.skills}
    taught = []
    for skill_id in declared:
        skill = skills.get(skill_id)
        if skill is None:
            problems.append("%s is not a skill in graph.json" % skill_id)
        elif skill.retired:
            problems.append("%s is retired" % skill_id)
        elif skill_id not in taught:
            taught.append(skill_id)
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


def task_skills(topic: TopicContent, task_id: str, task: Optional[dict] = None) -> List[str]:
    skills = []
    if topic is not None:
        for section in topic.keys.get(task_id, []):
            if section.skill and section.skill not in skills:
                skills.append(section.skill)
    if isinstance(task, dict):
        declared = task.get("skills")
        if isinstance(declared, list):
            for skill_id in declared:
                if isinstance(skill_id, str) and skill_id not in skills:
                    skills.append(skill_id)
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
            if not isinstance(key, str) or not key.strip():
                problems.append("recall %s: missing key (<task-id>#<section>)" % (entry.get("id"),))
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


def question_number_problems(state: dict, loaded: Dict[str, TopicContent]) -> List[str]:
    problems = []
    for topic in state.get("topics", []) or []:
        if not isinstance(topic, dict):
            continue
        tid = topic.get("id") if isinstance(topic.get("id"), str) else topic.get("path")
        tc = loaded.get(tid)
        if tc is None and isinstance(topic.get("path"), str):
            tc = loaded.get(topic["path"])
        if tc is None:
            continue
        for task in topic.get("queue", []) or []:
            if not isinstance(task, dict) or not isinstance(task.get("id"), str):
                continue
            task_id = task["id"]
            sub = task.get("submit")
            if not isinstance(sub, dict) or sub.get("type") != "answers":
                continue
            if task_id not in tc.keys:
                continue
            fields = sub.get("fields") if isinstance(sub.get("fields"), list) else []
            actual = [section.n for section in tc.keys.get(task_id, [])]
            expected = list(range(1, len(fields) + 1))
            if sorted(actual) != expected:
                missing = sorted(n for n in expected if n not in actual)
                extra = sorted(n for n in actual if n not in expected)
                duplicates = sorted(n for n in set(actual) if actual.count(n) > 1)
                problems.append(
                    "task %s: answer key sections must be numbered 1..%d to match submit.fields "
                    "(%d items); missing %s, extra %s, duplicates %s"
                    % (task_id, len(fields), len(fields), missing, extra, duplicates))
    return problems


def skills_problems(state: dict, loaded: Dict[str, TopicContent]) -> List[str]:
    problems = []
    for topic in state.get("topics", []) or []:
        if not isinstance(topic, dict):
            continue
        tid = topic.get("id") if isinstance(topic.get("id"), str) else topic.get("path")
        tc = loaded.get(tid)
        if tc is None and isinstance(topic.get("path"), str):
            tc = loaded.get(topic["path"])
        graph = tc.graph if tc is not None else None
        keys = tc.keys if tc is not None else {}
        for task in topic.get("queue", []) or []:
            if not isinstance(task, dict) or not isinstance(task.get("id"), str):
                continue
            if "skills" not in task:
                continue
            for problem in exam_problems(task, keys.get(task["id"]), graph):
                problems.append("task %s: %s" % (task["id"], problem))
    return problems


RESOURCES_SOURCE = re.compile(r"https?://\S+|\[model knowledge\]|\[gap\]|\[\[[^\]]+\]\]")
RESOURCES_HEADING = re.compile(r"^#{1,6}\s+(.*)$")
RESOURCES_ITEM = re.compile(r"^(?:[-*+]|\d+[.)])\s+(.*)$")


def _resource_note_has_source(text: str) -> bool:
    return RESOURCES_SOURCE.search(text) is not None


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
        if not _resource_note_has_source(note["text"]):
            problems.append((note["line"], "a note names no source; give it a URL, [model knowledge], "
                                           "a [[vault link]], or [gap] for what no source covers"))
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
    found.extend(question_number_problems(state, loaded))
    found.extend(skills_problems(state, loaded))
    return loaded, found
