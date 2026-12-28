import ast
import html
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
from datetime import datetime

import content
import files
import grader
import llm
import step_trace

TIMEOUT = 30
AUDIT_RUNS = 3
AUDIT_TIMEOUT = 90
TAUGHT_SOURCE_CAP = 80000

POINT_LINE = re.compile(r"^[-*]\s+(\d+[a-z]*)\.\s")
SECTION_LINE = re.compile(r"^##\s+(\d+)\.\s*")
OL_TAG = re.compile(r"<(/?)ol\b[^>]*>", re.I)
EXERCISES_CLASS = re.compile(r"\bclass\s*=\s*[\"'][^\"']*\bexercises\b", re.I)


def _read_state(vault):
    try:
        with open(os.path.join(vault, "_system", "state.json"), encoding="utf-8") as fh:
            state = json.load(fh)
    except (OSError, ValueError):
        return {}
    return state if isinstance(state, dict) else {}


def _find_task(state, task_id):
    for topic in state.get("topics") or []:
        if not isinstance(topic, dict):
            continue
        for task in topic.get("queue") or []:
            if isinstance(task, dict) and task.get("id") == task_id:
                return task
    return None


def _topic_path(state, task_id):
    for topic in state.get("topics") or []:
        if not isinstance(topic, dict):
            continue
        for task in topic.get("queue") or []:
            if isinstance(task, dict) and task.get("id") == task_id:
                return grader._topic_path(state, topic.get("id"))
    return ""


def _exercise_folder(vault, rel):
    if not isinstance(rel, str) or not rel or rel.startswith("/"):
        return None
    parts = [p for p in rel.split("/") if p]
    if not parts or parts[0] == "_system" or any(p.startswith(".") for p in parts):
        return None
    target = os.path.realpath(os.path.join(vault, *parts))
    root = os.path.realpath(vault)
    if not target.startswith(root + os.sep) or not os.path.isdir(target):
        return None
    return target


def _solutions_path(vault, task_id):
    state = _read_state(vault)
    return os.path.join(vault, "_system", "solutions", _topic_path(state, task_id), task_id)


def _wrong_path(vault, task_id):
    state = _read_state(vault)
    return os.path.join(vault, "_system", "wrong", _topic_path(state, task_id), task_id)


def _key_path(vault, task_id):
    state = _read_state(vault)
    return os.path.join(vault, "_system", "keys", _topic_path(state, task_id), task_id + ".md")


def _ignore_trace(dirname, names):
    return [name for name in names if name == "trace"]


def _as_text(value):
    if isinstance(value, bytes):
        return value.decode("utf-8", "replace")
    return value or ""


def _tail(value):
    text = _as_text(value)[-4096:]
    lines = [line.strip() for line in text.splitlines() if line.strip()]
    return "\n".join(lines[-3:])


def _copy_exercise(folder, dest):
    shutil.copytree(os.path.dirname(folder), dest, ignore=_ignore_trace)
    return os.path.join(dest, os.path.basename(folder))


def _check_env():
    out = {}
    for name, value in os.environ.items():
        upper = name.upper()
        if upper == "PYTHONPATH" or upper.startswith("EDU4SELF_"):
            continue
        if any(word in upper for word in ("KEY", "TOKEN", "SECRET", "PASSWORD")):
            continue
        out[name] = value
    return out


def _run_script(folder, script):
    kwargs = {"creationflags": getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0x00000200)} \
        if os.name == "nt" else {"start_new_session": True}
    proc = subprocess.Popen(
        [sys.executable, script],
        cwd=folder,
        stdin=subprocess.DEVNULL,
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
        text=True,
        env=_check_env(),
        **kwargs
    )
    try:
        out, _ = proc.communicate(timeout=TIMEOUT)
    except subprocess.TimeoutExpired as exc:
        llm._kill_process_group(proc)
        try:
            proc.communicate(timeout=5)
        except subprocess.TimeoutExpired:
            pass
        return "timeout", _tail(exc.output)
    return ("pass" if proc.returncode == 0 else "fail"), _tail(out)


def _run_check(folder):
    return _run_script(folder, "check.py")


def _candidate_files(cand_dir):
    found = []
    for root, dirs, names in os.walk(cand_dir):
        dirs[:] = sorted(name for name in dirs
                         if not name.startswith(".") and name != "__pycache__")
        for name in sorted(names):
            if name.startswith("."):
                continue
            path = os.path.join(root, name)
            if not os.path.isfile(path):
                continue
            found.append(os.path.relpath(path, cand_dir).replace(os.sep, "/"))
    return found


def _overlay_candidate(cand_dir, dest, include_witness=True):
    for rel in _candidate_files(cand_dir):
        if rel == "check.py":
            continue
        if rel == "witness.py" and not include_witness:
            continue
        source = os.path.join(cand_dir, *rel.split("/"))
        target = os.path.join(dest, *rel.split("/"))
        os.makedirs(os.path.dirname(target), exist_ok=True)
        shutil.copy2(source, target)


def _starter_dir(vault, task_id):
    if not isinstance(task_id, str) or not task_id:
        return None
    return os.path.join(vault, "_system", "gate", "starters", task_id)


def _has_run_file(folder):
    trace = os.path.join(folder, "trace")
    try:
        return os.path.isdir(trace) and any(
            name.endswith("-run.json") for name in os.listdir(trace))
    except OSError:
        return False


def _latest_run(folder):
    trace = os.path.join(folder, "trace")
    try:
        names = sorted(name for name in os.listdir(trace) if name.endswith(".json"))
    except OSError:
        return None
    latest = None
    for name in names:
        try:
            with open(os.path.join(trace, name), encoding="utf-8") as fh:
                record = json.load(fh)
        except (OSError, ValueError):
            continue
        if isinstance(record, dict) and record.get("kind") == "run":
            latest = record
    return latest


def _safe_relpath(rel):
    if not isinstance(rel, str) or not rel or rel.startswith(("/", "\\")):
        return None
    parts = [p for p in rel.replace("\\", "/").split("/") if p]
    if not parts or any(p in (".", "..") for p in parts):
        return None
    return parts


def _save_starter_snapshot(vault, task_id, folder):
    dest = _starter_dir(vault, task_id)
    if not folder or not dest or os.path.exists(dest) or _has_run_file(folder):
        return
    os.makedirs(os.path.dirname(dest), exist_ok=True)
    shutil.copytree(folder, dest, ignore=_ignore_trace)


def exercise_check(vault, task):
    task = task if isinstance(task, dict) else {}
    task_id = task.get("id") if isinstance(task.get("id"), str) else ""
    folder = _exercise_folder(vault, task.get("exercise"))
    problems = []
    starter = None
    reference = None
    wrong = []
    tmp = tempfile.mkdtemp(prefix="edu4self-gate-")
    try:
        if folder is None:
            starter = "skipped"
        else:
            started = _has_run_file(folder)
            if started:
                snapshot = _starter_dir(vault, task_id)
                latest = _latest_run(folder)
                code = latest.get("code") if isinstance(latest, dict) else None
                paths = []
                if isinstance(code, dict):
                    for rel in code:
                        parts = _safe_relpath(rel)
                        if parts is not None:
                            paths.append(parts)
                if snapshot and os.path.isdir(snapshot) and paths:
                    starter_copy = _copy_exercise(folder, os.path.join(tmp, "starter"))
                    for parts in paths:
                        source = os.path.join(snapshot, *parts)
                        if not os.path.isfile(source):
                            continue
                        target = os.path.join(starter_copy, *parts)
                        os.makedirs(os.path.dirname(target), exist_ok=True)
                        shutil.copy2(source, target)
                    outcome, output = _run_check(starter_copy)
                    if outcome == "pass":
                        starter = "passes"
                        problems.append("starter passes the checker")
                    elif outcome == "timeout":
                        starter = "timeout"
                        problems.append("checker timed out after %d s" % TIMEOUT)
                    else:
                        starter = "fails"
                else:
                    starter = "skipped"
            else:
                starter_copy = _copy_exercise(folder, os.path.join(tmp, "starter"))
                outcome, output = _run_check(starter_copy)
                if outcome == "pass":
                    starter = "passes"
                    problems.append("starter passes the checker")
                elif outcome == "timeout":
                    starter = "timeout"
                    problems.append("checker timed out after %d s" % TIMEOUT)
                else:
                    starter = "fails"
        if starter == "timeout":
            reference = "timeout"
        else:
            solutions = _solutions_path(vault, task_id)
            if not os.path.isdir(solutions) or not os.listdir(solutions):
                reference = "missing"
                problems.append("no reference solution at %s" % solutions)
            elif folder is None:
                reference = "missing"
                problems.append("no reference solution at %s" % solutions)
            else:
                reference_copy = _copy_exercise(folder, os.path.join(tmp, "reference"))
                shutil.copytree(solutions, reference_copy, dirs_exist_ok=True)
                outcome, output = _run_check(reference_copy)
                if outcome == "pass":
                    reference = "passes"
                elif outcome == "timeout":
                    reference = "timeout"
                    problems.append("checker timed out after %d s" % TIMEOUT)
                else:
                    reference = "fails"
                    problems.append("reference solution fails the checker: %s" % output)
        if folder is not None and reference == "passes":
            wrong_root = _wrong_path(vault, task_id)
            try:
                candidates = sorted(
                    name for name in os.listdir(wrong_root)
                    if not name.startswith(".")
                    and os.path.isdir(os.path.join(wrong_root, name)))
            except OSError:
                candidates = []
            for idx, name in enumerate(candidates):
                cand_dir = os.path.join(wrong_root, name)
                if os.path.exists(os.path.join(cand_dir, "check.py")):
                    wrong.append({"name": name, "status": "discarded",
                                  "reason": "candidate cannot include check.py"})
                    continue
                replacements = [rel for rel in _candidate_files(cand_dir)
                                if rel != "witness.py"]
                if not os.path.isfile(os.path.join(cand_dir, "witness.py")) or not replacements:
                    wrong.append({"name": name, "status": "discarded",
                                  "reason": "missing witness.py or replacement file"})
                    continue
                ref_copy = _copy_exercise(folder, os.path.join(tmp, "wrong-%d-ref" % idx))
                shutil.copytree(solutions, ref_copy, dirs_exist_ok=True)
                shutil.copy2(os.path.join(cand_dir, "witness.py"),
                             os.path.join(ref_copy, "witness.py"))
                outcome, output = _run_script(ref_copy, "witness.py")
                if outcome != "pass":
                    wrong.append({"name": name, "status": "discarded",
                                  "reason": "witness did not pass reference"})
                    continue
                cand_copy = _copy_exercise(folder, os.path.join(tmp, "wrong-%d-cand" % idx))
                shutil.copytree(solutions, cand_copy, dirs_exist_ok=True)
                _overlay_candidate(cand_dir, cand_copy, include_witness=True)
                outcome, output = _run_script(cand_copy, "witness.py")
                if outcome == "timeout":
                    wrong.append({"name": name, "status": "discarded",
                                  "reason": "witness timed out on wrong solution"})
                    continue
                if outcome == "pass":
                    wrong.append({"name": name, "status": "discarded",
                                  "reason": "witness passed on wrong solution"})
                    continue
                check_copy = _copy_exercise(folder, os.path.join(tmp, "wrong-%d-check" % idx))
                shutil.copytree(solutions, check_copy, dirs_exist_ok=True)
                _overlay_candidate(cand_dir, check_copy, include_witness=False)
                outcome, output = _run_check(check_copy)
                if outcome == "fail":
                    wrong.append({"name": name, "status": "caught"})
                elif outcome == "timeout":
                    wrong.append({"name": name, "status": "timeout"})
                    problems.append("checker timed out on wrong solution %s after %d s" % (
                        name, TIMEOUT))
                else:
                    wrong.append({"name": name, "status": "survived"})
                    problems.append("wrong solution %s passes the checker" % name)
    finally:
        shutil.rmtree(tmp, ignore_errors=True)
    return {"starter": starter, "reference": reference, "problems": problems, "wrong": wrong}


def _read_key_text(vault, task_id):
    try:
        with open(_key_path(vault, task_id), encoding="utf-8") as fh:
            return fh.read()
    except (OSError, UnicodeDecodeError):
        return None


def _key_blocks(text):
    blocks = {}
    current = None
    mode = None
    for line in text.splitlines():
        heading = SECTION_LINE.match(line)
        if heading:
            current = int(heading.group(1))
            blocks.setdefault(current, {"required": [], "not_required": []})
            mode = None
            continue
        if current is None:
            continue
        stripped = line.strip()
        if stripped.startswith(("Required", "Criteria")):
            mode = "required"
            continue
        if stripped.startswith("Not required"):
            mode = "not_required"
            continue
        if not stripped:
            continue
        if mode == "required":
            if POINT_LINE.match(stripped):
                blocks[current]["required"].append(stripped)
            elif not line[:1].isspace():
                mode = None
        elif mode == "not_required":
            if stripped.startswith(("-", "*")):
                blocks[current]["not_required"].append(stripped)
            elif not line[:1].isspace():
                mode = None
    return blocks


def _questions_by_section(vault, task):
    questions = {}
    submit = task.get("submit") if isinstance(task.get("submit"), dict) else {}
    for index, label in enumerate(submit.get("fields") or [], start=1):
        if isinstance(label, str) and label.strip():
            questions[index] = re.sub(r"^\s*\d+\.\s*", "", label)
    return questions


def _hints_by_section(vault, task):
    hints = {}
    submit = task.get("submit") if isinstance(task.get("submit"), dict) else {}
    fields = submit.get("hints")
    if isinstance(fields, list):
        for index, hint in enumerate(fields, start=1):
            if isinstance(hint, str) and hint.strip():
                hints[index] = hint.strip()
    return hints


def _audit_prompt(text, sections, questions):
    blocks = _key_blocks(text)
    lines = [
        "You audit an answer key. For each Required point, decide: would every full, correct answer to the question meet it? For a code question, a correct program meets a point about its behaviour on edge cases without saying it. 'Not required' lines are context.",
        "",
    ]
    for section in sections:
        if section.n not in questions:
            continue
        block = blocks.get(section.n) or {"required": [], "not_required": []}
        lines.append("Section %d question: %s" % (section.n, questions[section.n]))
        lines.append("Required:")
        lines.extend(block["required"] or ["- (none)"])
        if block["not_required"]:
            lines.append("Not required:")
            lines.extend(block["not_required"])
        lines.append("")
    lines.append("Return every point id exactly once with asked true/false and a one-sentence why.")
    return "\n".join(lines)


def _audit_schema(sections, questions):
    point = {
        "type": "object",
        "required": ["id", "asked", "why"],
        "properties": {
            "id": {"type": "string"},
            "asked": {"type": "boolean"},
            "why": {"type": "string"},
        },
    }
    numbers = [section.n for section in sections if section.n in questions]
    return {
        "type": "object",
        "required": ["sections"],
        "properties": {
            "sections": {
                "type": "array",
                "items": {
                    "type": "object",
                    "required": ["n", "points"],
                    "properties": {
                        "n": {"type": "integer", "enum": numbers},
                        "points": {"type": "array", "items": point},
                    },
                },
            },
        },
    }


def _clean_reply(data, sections):
    if not isinstance(data, dict):
        return None, ["the reply was not a JSON object"]
    items = data.get("sections")
    if not isinstance(items, list):
        return None, ["sections must be a list"]
    reasons = []
    parsed = {}
    for item in items:
        if not isinstance(item, dict):
            reasons.append("every section must be an object")
            continue
        n = item.get("n")
        if not isinstance(n, int) or isinstance(n, bool):
            reasons.append("every section needs an integer n")
            continue
        if n in parsed:
            reasons.append("section %d appears more than once" % n)
            continue
        points = item.get("points")
        if not isinstance(points, list):
            reasons.append("section %d points must be a list" % n)
            continue
        entry = {}
        for point in points:
            if not isinstance(point, dict):
                reasons.append("section %d has a point that is not an object" % n)
                continue
            pid = point.get("id")
            asked = point.get("asked")
            why = point.get("why")
            if not isinstance(pid, str) or not isinstance(asked, bool):
                reasons.append("section %d has a point without a string id and a boolean asked" % n)
                continue
            if pid in entry:
                reasons.append("section %d repeats point id %s" % (n, pid))
                continue
            entry[pid] = (asked, why if isinstance(why, str) else "")
        parsed[n] = entry
    for section in sections:
        if section.n not in parsed:
            reasons.append("missing section %d" % section.n)
            continue
        expected = sorted(section.points)
        actual = sorted(parsed[section.n])
        if actual != expected:
            reasons.append("section %d point ids are %s, expected %s" % (
                section.n, ", ".join(actual) or "none", ", ".join(expected) or "none"))
    if reasons:
        return None, reasons
    return parsed, []


def key_audit(vault, task, cfg, complete=None):
    task = task if isinstance(task, dict) else {}
    task_id = task.get("id") if isinstance(task.get("id"), str) else ""
    text = _read_key_text(vault, task_id) if task_id else None
    if not text:
        return {"status": "skipped", "flagged": [], "problems": [], "notes": [], "votes": [], "splits": []}
    sections = content.parse_key(text)
    if not sections:
        return {"status": "skipped", "flagged": [], "problems": [], "notes": [], "votes": [], "splits": []}
    questions = _questions_by_section(vault, task)
    notes = []
    audited = []
    for section in sections:
        if section.n in questions:
            audited.append(section)
        else:
            notes.append("key audit skipped for section %d: no question text" % section.n)
    if not audited:
        return {"status": "skipped", "flagged": [], "problems": [], "notes": notes, "votes": [], "splits": []}
    cfg = cfg if isinstance(cfg, dict) else {}
    provider = None
    model = ""
    if complete is None:
        provider = llm.resolve_provider(cfg)
        if provider is None:
            notes.append("key audit skipped: no model available")
            return {"status": "error", "flagged": [], "problems": [], "notes": notes, "votes": [], "splits": []}
        model = grader._fast_model(cfg, provider)
    else:
        model = grader._fast_model(cfg, provider)
    prompt = _audit_prompt(text, sections, questions)
    schema = _audit_schema(sections, questions)
    if complete is None:
        def complete_fn(body, body_schema):
            return llm.complete_json(provider, body, body_schema, model=model, timeout=AUDIT_TIMEOUT)
    else:
        complete_fn = complete
    valid = []
    failed = []
    for _ in range(AUDIT_RUNS):
        reasons = []
        parsed = None
        for _attempt in range(2):
            body = prompt
            if reasons:
                body += ("\n\nYour previous JSON was rejected for these reasons — fix them and return ONLY valid JSON:\n- "
                         + "\n- ".join(str(reason) for reason in reasons))
            try:
                result = complete_fn(body, schema)
                data, _supplied = grader._split_completion(result, provider, model)
            except Exception as exc:
                reasons = [str(exc)]
                continue
            parsed, reasons = _clean_reply(data, audited)
            if parsed is not None:
                break
        if parsed is not None:
            valid.append(parsed)
        else:
            failed.append("key audit failed: " + ("; ".join(reasons) or "invalid reply"))
    if len(valid) < 2:
        return {"status": "error", "flagged": [], "problems": [], "notes": notes + failed, "votes": [], "splits": []}
    flagged = []
    problems = []
    votes = []
    splits = []
    for section in audited:
        for pid in section.points:
            entries = [valid_run[section.n][pid] for valid_run in valid
                       if section.n in valid_run and pid in valid_run[section.n]]
            asked = [entry[0] for entry in entries]
            whys = [entry[1] for entry in entries]
            votes.append({"n": section.n, "id": pid, "asked": asked, "whys": whys})
            false_entries = [entry for entry in entries if entry[0] is False]
            if len(false_entries) >= 2:
                why = next((entry[1] for entry in false_entries if entry[1]), "")
                flagged.append({"n": section.n, "id": pid, "why": why})
                problems.append("section %d point %s is not asked by the question: %s" % (
                    section.n, pid, why))
            elif len(false_entries) == 1:
                why = next((entry[1] for entry in false_entries if entry[1]), "")
                splits.append({"n": section.n, "id": pid, "asked": asked, "why": why})
    return {"status": "fail" if flagged else "ok", "flagged": flagged, "problems": problems,
            "notes": notes, "votes": votes, "splits": splits}


def _read_text_file(path):
    try:
        with open(path, encoding="utf-8") as fh:
            return fh.read()
    except (OSError, UnicodeDecodeError):
        return None


def _lesson_page_path(vault, href):
    if not isinstance(href, str) or not href:
        return None
    clean = href.split("#")[0].split("?")[0]
    parts = [p for p in clean.split("/") if p]
    if parts and parts[0] == "vault":
        parts = parts[1:]
    if not parts or any(p.startswith(".") for p in parts):
        return None
    target = os.path.realpath(os.path.join(vault, *parts))
    root = os.path.realpath(vault)
    if not target.startswith(root + os.sep) or not os.path.isfile(target):
        return None
    return target


def step_trace_check(vault, task):
    task = task if isinstance(task, dict) else {}
    path = _lesson_page_path(vault, task.get("href"))
    if path is None or not path.lower().endswith((".html", ".htm")):
        return {"problems": []}
    raw = _read_text_file(path)
    if not raw:
        return {"problems": []}
    problems = []
    for index, _start, _end, _trace, found in step_trace.page_traces(raw):
        for problem in found:
            problems.append("trace %d: %s" % (index + 1, problem))
    return {"problems": problems}


def _strip_exercises(text):
    out = []
    pos = 0
    start = None
    depth = 0
    for match in OL_TAG.finditer(text):
        if start is None:
            if not match.group(1) and EXERCISES_CLASS.search(match.group(0)):
                start = match.start()
                depth = 1
            continue
        if match.group(1):
            depth -= 1
            if depth == 0:
                out.append(text[pos:start])
                pos = match.end()
                start = None
        else:
            depth += 1
    out.append(text[pos:])
    return " ".join(out)


def _html_text(text):
    for start, end, figure in reversed(step_trace.figure_texts(text)):
        text = text[:start] + html.escape(figure) + text[end:]
    text = re.sub(r"(?is)<(script|style)\b.*?</\1>", " ", text)
    text = _strip_exercises(text)
    text = re.sub(r"(?s)<[^>]+>", " ", text)
    return re.sub(r"\s+", " ", html.unescape(text)).strip()


def _source_text(path, raw):
    if path.lower().endswith((".html", ".htm")):
        return _html_text(raw)
    return raw.strip()


def _taught_sources(vault, task):
    return _taught_sources_with_dropped(vault, task)[0]


def _taught_sources_with_dropped(vault, task):
    task_id = task.get("id") if isinstance(task.get("id"), str) else ""
    topic_path = _topic_path(_read_state(vault), task_id)
    topic_dir = os.path.join(vault, *[p for p in topic_path.split("/") if p]) \
        if topic_path else None
    page = _lesson_page_path(vault, task.get("href"))
    current = None
    glossary = None
    earlier = []
    if page:
        raw = _read_text_file(page)
        if raw:
            current = (os.path.basename(page), _source_text(page, raw))
    if topic_dir:
        raw = _read_text_file(os.path.join(topic_dir, "GLOSSARY.md"))
        if raw:
            glossary = raw.strip()
        lessons_dir = os.path.join(topic_dir, "lessons")
        try:
            names = sorted(os.listdir(lessons_dir))
        except OSError:
            names = []
        this_name = os.path.basename(page) if page else ""
        in_lessons = bool(page and os.path.realpath(os.path.dirname(page)) == os.path.realpath(lessons_dir))
        numeric = this_name[:4].isdigit()
        for name in names:
            if not name.lower().endswith((".html", ".htm", ".md")):
                continue
            if not in_lessons and numeric and name[:4].isdigit():
                if name[:4] > this_name[:4]:
                    continue
            elif name >= this_name:
                continue
            path = os.path.join(lessons_dir, name)
            if not os.path.isfile(path):
                continue
            raw = _read_text_file(path)
            if raw:
                earlier.append((name, _source_text(path, raw)))
    entries = []
    if current:
        entries.append(("current", current[0], current[1]))
    if glossary:
        entries.append(("glossary", "GLOSSARY.md", glossary))
    for name, text in earlier:
        entries.append(("earlier", name, text))
    total = sum(len(text) for _kind, _name, text in entries)
    dropped = []
    while total > TAUGHT_SOURCE_CAP:
        drop = next((i for i, entry in enumerate(entries) if entry[0] == "earlier"), None)
        if drop is None:
            break
        total -= len(entries[drop][2])
        dropped.append(entries[drop][1])
        entries.pop(drop)
    return entries, dropped


def _sources_text(entries):
    lines = []
    for kind, name, text in entries:
        if kind == "current":
            lines.append("Current lesson page (%s):" % name)
        elif kind == "glossary":
            lines.append("Topic glossary (GLOSSARY.md):")
        else:
            lines.append("Earlier lesson (%s):" % name)
        lines.append(text)
        lines.append("")
    return "\n".join(lines)


def _taught_prompt(text, entries, sections, questions, hints):
    blocks = _key_blocks(text)
    lines = [
        "You audit a lesson's exercises. The learner has read only the teaching sources below. For each Required point of each question, decide whether the sources teach it: taught is true when a learner who read only the sources could know it or work it out. Another grammatical form of an explained term counts as explained: a lesson that says \"idempotent\" teaches \"idempotency\".",
        "Also list undefined_terms: words or phrases copied exactly from the question text (never from the Required points) that a newcomer to the topic would need explained and that no source explains. Leave it empty when there are none.",
        "When a section has a hint, also list hint_gives: the required point ids that the hint states or gives away. Leave it empty when the hint gives none away.",
        "",
        "Teaching sources:",
        _sources_text(entries),
    ]
    for section in sections:
        if section.n not in questions:
            continue
        block = blocks.get(section.n) or {"required": [], "not_required": []}
        lines.append("Section %d question: %s" % (section.n, questions[section.n]))
        lines.append("Required:")
        lines.extend(block["required"] or ["- (none)"])
        if section.n in hints:
            lines.append("Hint: %s" % hints[section.n])
        lines.append("")
    lines.append("Return every point id exactly once with taught true/false and a one-sentence why, plus undefined_terms and hint_gives for each section.")
    return "\n".join(lines)


def _taught_schema(sections, questions):
    point = {
        "type": "object",
        "required": ["id", "taught", "why"],
        "properties": {
            "id": {"type": "string"},
            "taught": {"type": "boolean"},
            "why": {"type": "string"},
        },
    }
    numbers = [section.n for section in sections if section.n in questions]
    return {
        "type": "object",
        "required": ["sections"],
        "properties": {
            "sections": {
                "type": "array",
                "items": {
                    "type": "object",
                    "required": ["n", "points"],
                    "properties": {
                        "n": {"type": "integer", "enum": numbers},
                        "points": {"type": "array", "items": point},
                        "undefined_terms": {"type": "array", "items": {"type": "string"}},
                        "hint_gives": {"type": "array", "items": {"type": "string"}},
                    },
                },
            },
        },
    }


def _clean_taught_reply(data, sections):
    if not isinstance(data, dict):
        return None, ["the reply was not a JSON object"]
    items = data.get("sections")
    if not isinstance(items, list):
        return None, ["sections must be a list"]
    reasons = []
    parsed = {}
    for item in items:
        if not isinstance(item, dict):
            reasons.append("every section must be an object")
            continue
        n = item.get("n")
        if not isinstance(n, int) or isinstance(n, bool):
            reasons.append("every section needs an integer n")
            continue
        if n in parsed:
            reasons.append("section %d appears more than once" % n)
            continue
        points = item.get("points")
        if not isinstance(points, list):
            reasons.append("section %d points must be a list" % n)
            continue
        entry = {}
        for point in points:
            if not isinstance(point, dict):
                reasons.append("section %d has a point that is not an object" % n)
                continue
            pid = point.get("id")
            taught = point.get("taught")
            why = point.get("why")
            if not isinstance(pid, str) or not isinstance(taught, bool):
                reasons.append("section %d has a point without a string id and a boolean taught" % n)
                continue
            if pid in entry:
                reasons.append("section %d repeats point id %s" % (n, pid))
                continue
            entry[pid] = (taught, why if isinstance(why, str) else "")
        terms = item.get("undefined_terms", [])
        if not isinstance(terms, list):
            reasons.append("section %d undefined_terms must be a list" % n)
            terms = []
        clean_terms = []
        for term in terms:
            if not isinstance(term, str):
                reasons.append("section %d has an undefined term that is not a string" % n)
                continue
            if term.strip():
                clean_terms.append(term.strip())
        gives = item.get("hint_gives", [])
        if not isinstance(gives, list):
            reasons.append("section %d hint_gives must be a list" % n)
            gives = []
        clean_gives = []
        for pid in gives:
            if not isinstance(pid, str):
                reasons.append("section %d has a hint_gives entry that is not a string" % n)
                continue
            if pid.strip():
                clean_gives.append(pid.strip())
        parsed[n] = {"points": entry, "terms": clean_terms, "gives": clean_gives}
    for section in sections:
        if section.n not in parsed:
            reasons.append("missing section %d" % section.n)
            continue
        expected = sorted(section.points)
        actual = sorted(parsed[section.n]["points"])
        if actual != expected:
            reasons.append("section %d point ids are %s, expected %s" % (
                section.n, ", ".join(actual) or "none", ", ".join(expected) or "none"))
    if reasons:
        return None, reasons
    return parsed, []


def taught_audit(vault, task, cfg, complete=None):
    task = task if isinstance(task, dict) else {}
    if task.get("kind") != "lesson":
        return {"status": "skipped", "flagged": [], "problems": [], "notes": [], "votes": [], "splits": []}
    task_id = task.get("id") if isinstance(task.get("id"), str) else ""
    text = _read_key_text(vault, task_id) if task_id else None
    if not text:
        return {"status": "skipped", "flagged": [], "problems": [], "notes": [], "votes": [], "splits": []}
    sections = content.parse_key(text)
    if not sections:
        return {"status": "skipped", "flagged": [], "problems": [], "notes": [], "votes": [], "splits": []}
    questions = _questions_by_section(vault, task)
    notes = []
    audited = []
    for section in sections:
        if section.n in questions:
            audited.append(section)
        else:
            notes.append("taught audit skipped for section %d: no question text" % section.n)
    if not audited:
        return {"status": "skipped", "flagged": [], "problems": [], "notes": notes, "votes": [], "splits": []}
    cfg = cfg if isinstance(cfg, dict) else {}
    provider = None
    model = ""
    if complete is None:
        provider = llm.resolve_provider(cfg)
        if provider is None:
            notes.append("taught audit skipped: no model available")
            return {"status": "error", "flagged": [], "problems": [], "notes": notes, "votes": [], "splits": []}
        model = grader._fast_model(cfg, provider)
    else:
        model = grader._fast_model(cfg, provider)
    entries, dropped = _taught_sources_with_dropped(vault, task)
    if dropped:
        notes.append("taught audit dropped earlier lesson(s) over cap: %s" % ", ".join(dropped))
    hints = _hints_by_section(vault, task)
    prompt = _taught_prompt(text, entries, sections, questions, hints)
    schema = _taught_schema(sections, questions)
    if complete is None:
        def complete_fn(body, body_schema):
            return llm.complete_json(provider, body, body_schema, model=model, timeout=AUDIT_TIMEOUT)
    else:
        complete_fn = complete
    valid = []
    failed = []
    for _ in range(AUDIT_RUNS):
        reasons = []
        parsed = None
        for _attempt in range(2):
            body = prompt
            if reasons:
                body += ("\n\nYour previous JSON was rejected for these reasons — fix them and return ONLY valid JSON:\n- "
                         + "\n- ".join(str(reason) for reason in reasons))
            try:
                result = complete_fn(body, schema)
                data, _supplied = grader._split_completion(result, provider, model)
            except Exception as exc:
                reasons = [str(exc)]
                continue
            parsed, reasons = _clean_taught_reply(data, audited)
            if parsed is not None:
                break
        if parsed is not None:
            valid.append(parsed)
        else:
            failed.append("taught audit failed: " + ("; ".join(reasons) or "invalid reply"))
    if len(valid) < 2:
        return {"status": "error", "flagged": [], "problems": [], "notes": notes + failed, "votes": [], "splits": []}
    flagged = []
    problems = []
    votes = []
    splits = []
    for section in audited:
        declared_none = section.skill_count == 1 and section.skill is None
        if not section.open and not declared_none:
            for pid in section.points:
                entries = [valid_run[section.n]["points"][pid] for valid_run in valid
                           if section.n in valid_run and pid in valid_run[section.n]["points"]]
                taught = [entry[0] for entry in entries]
                whys = [entry[1] for entry in entries]
                votes.append({"n": section.n, "id": pid, "taught": taught, "whys": whys})
                false_entries = [entry for entry in entries if entry[0] is False]
                if len(false_entries) >= 2:
                    why = next((entry[1] for entry in false_entries if entry[1]), "")
                    flagged.append({"n": section.n, "id": pid, "why": why})
                    problems.append("section %d point %s is tested but not taught: %s" % (
                        section.n, pid, why))
                elif len(false_entries) == 1:
                    why = next((entry[1] for entry in false_entries if entry[1]), "")
                    splits.append({"n": section.n, "id": pid, "taught": taught, "why": why})
        counts = {}
        for valid_run in valid:
            if section.n not in valid_run:
                continue
            seen = set()
            for term in valid_run[section.n]["terms"]:
                key = term.strip().casefold()
                if not key or key in seen:
                    continue
                seen.add(key)
                counts.setdefault(key, [0, term.strip()])[0] += 1
        asked = questions.get(section.n, "")
        for key, (count, term) in counts.items():
            if count >= 2 and re.search(r"(?<!\w)%s(?!\w)" % re.escape(key), asked, re.I):
                flagged.append({"n": section.n, "term": term})
                problems.append('section %d uses "%s", which no lesson or glossary explains' % (
                    section.n, term))
        if section.n in hints:
            named = {}
            for valid_run in valid:
                if section.n not in valid_run:
                    continue
                for pid in valid_run[section.n]["gives"]:
                    if pid in section.points:
                        named[pid] = named.get(pid, 0) + 1
            for pid, count in named.items():
                if count >= 2:
                    flagged.append({"n": section.n, "id": pid, "hint": True})
                    problems.append("section %d hint gives away point %s" % (section.n, pid))
    return {"status": "fail" if flagged else "ok", "flagged": flagged, "problems": problems,
            "notes": notes, "votes": votes, "splits": splits}


def _full_page_text(raw):
    text = _as_text(raw)
    if not re.search(r"</?[a-zA-Z!][^>]*>", text):
        return text.strip()
    text = re.sub(r"(?is)<(script|style)\b.*?</\1>", " ", text)
    text = re.sub(r"(?s)<[^>]+>", " ", text)
    return re.sub(r"\s+", " ", html.unescape(text)).strip()


def _lesson_full_text(vault, task):
    page = _lesson_page_path(vault, task.get("href"))
    if page is None:
        return ""
    raw = _read_text_file(page)
    if not raw:
        return ""
    if page.lower().endswith((".html", ".htm")):
        text = _full_page_text(raw)
    else:
        text = raw.strip()
    return text[:TAUGHT_SOURCE_CAP]


def _witness_spec_quote(path):
    text = _read_text_file(path)
    if text is None:
        return None
    try:
        tree = ast.parse(text)
    except (SyntaxError, ValueError):
        return None
    value = None
    for node in tree.body:
        target = None
        if isinstance(node, ast.Assign):
            for name in node.targets:
                if isinstance(name, ast.Name) and name.id == "SPEC":
                    target = node.value
        elif isinstance(node, ast.AnnAssign):
            if isinstance(node.target, ast.Name) and node.target.id == "SPEC" and node.value is not None:
                target = node.value
        if target is None:
            continue
        if isinstance(target, ast.Constant) and isinstance(target.value, str):
            value = target.value.strip()
        else:
            value = None
    return value


def _starter_files(vault, task):
    folder = _exercise_folder(vault, task.get("exercise"))
    out = []
    if folder is None:
        return out
    for root, dirs, names in os.walk(folder):
        dirs[:] = sorted(name for name in dirs
                         if not name.startswith(".") and name not in ("__pycache__", "trace"))
        for name in sorted(names):
            if name.startswith(".") or name in ("check.py", "HINTS.md"):
                continue
            path = os.path.join(root, name)
            if not os.path.isfile(path):
                continue
            text = _read_text_file(path)
            if text is None:
                continue
            rel = os.path.relpath(path, folder).replace(os.sep, "/")
            out.append((rel, text))
    return out


def _solution_files(vault, task_id):
    root = _solutions_path(vault, task_id)
    out = []
    if not os.path.isdir(root):
        return out
    for rel in _candidate_files(root):
        text = _read_text_file(os.path.join(root, *rel.split("/")))
        if text is not None:
            out.append((rel, text))
    return out


def _candidate_code_texts(cand_dir):
    out = []
    for rel in _candidate_files(cand_dir):
        if rel in ("witness.py", "check.py"):
            continue
        text = _read_text_file(os.path.join(cand_dir, *rel.split("/")))
        if text is not None:
            out.append((rel, text))
    return out


def _spec_quote_in_sources(quote, vault, task):
    if not isinstance(quote, str):
        return False
    needle = re.sub(r"\s+", "", quote)
    if len(needle) < 8:
        return False
    task = task if isinstance(task, dict) else {}
    page = _lesson_page_path(vault, task.get("href"))
    if page is not None:
        raw = _read_text_file(page)
        if raw:
            if page.lower().endswith((".html", ".htm")):
                page_text = _full_page_text(raw)
            else:
                page_text = raw.strip()
            if needle in re.sub(r"\s+", "", page_text):
                return True
    for _rel, text in _starter_files(vault, task):
        if needle in re.sub(r"\s+", "", text):
            return True
    return False


def _remove_wrong_problems(exercise, names):
    problems = exercise.get("problems")
    if not isinstance(problems, list):
        return
    kept = []
    for problem in problems:
        victim = False
        if isinstance(problem, str):
            for name in names:
                if problem == "wrong solution %s passes the checker" % name \
                        or problem.startswith("checker timed out on wrong solution %s after " % name):
                    victim = True
                    break
        if not victim:
            kept.append(problem)
    exercise["problems"] = kept


def _wrong_audit_prompt(page_text, starter, solutions, candidates):
    lines = [
        "You audit wrong solutions meant to hold a lesson's exercise author. A wrong solution holds the gate only when the witness tests a behavior the lesson genuinely requires and the wrong solution is an honest mistake.",
        "required_by_spec: true ONLY if the witness tests a behavior the lesson page or starter docstrings genuinely require, using only allowed inputs, and would never reject a valid alternative implementation.",
        "honest_mistake: true ONLY if the wrong solution is a plausible mistake an honest learner could make (never a lookup table, hardcoded checker inputs, or deliberate sabotage).",
        "Return every candidate name exactly once with required_by_spec (bool), honest_mistake (bool), and why (one-sentence string).",
        "",
        "Lesson page:",
        page_text,
        "",
        "Starter files:",
    ]
    for rel, text in starter:
        lines.append("--- %s ---" % rel)
        lines.append(text)
    lines.append("")
    lines.append("Reference solution files:")
    for rel, text in solutions:
        lines.append("--- %s ---" % rel)
        lines.append(text)
    lines.append("")
    for cand in candidates:
        lines.append("Candidate %s:" % cand["name"])
        for rel, text in cand["code"]:
            lines.append("--- %s ---" % rel)
            lines.append(text)
        lines.append("--- witness.py ---")
        lines.append(cand["witness"])
        lines.append("")
    return "\n".join(lines)


def _wrong_audit_schema(names):
    verdict = {
        "type": "object",
        "required": ["name", "required_by_spec", "honest_mistake", "why"],
        "properties": {
            "name": {"type": "string", "enum": list(names)},
            "required_by_spec": {"type": "boolean"},
            "honest_mistake": {"type": "boolean"},
            "why": {"type": "string"},
        },
    }
    return {
        "type": "object",
        "required": ["verdicts"],
        "properties": {
            "verdicts": {"type": "array", "items": verdict},
        },
    }


def _clean_wrong_reply(data, names):
    if not isinstance(data, dict):
        return None, ["the reply was not a JSON object"]
    items = data.get("verdicts")
    if not isinstance(items, list):
        return None, ["verdicts must be a list"]
    reasons = []
    parsed = {}
    for item in items:
        if not isinstance(item, dict):
            reasons.append("every verdict must be an object")
            continue
        name = item.get("name")
        required_by_spec = item.get("required_by_spec")
        honest_mistake = item.get("honest_mistake")
        why = item.get("why")
        if not isinstance(name, str) or not isinstance(required_by_spec, bool) \
                or not isinstance(honest_mistake, bool) or not isinstance(why, str):
            reasons.append("every verdict needs a string name, boolean required_by_spec, boolean honest_mistake and string why")
            continue
        if name in parsed:
            reasons.append("candidate %s appears more than once" % name)
            continue
        if name not in names:
            reasons.append("unknown candidate %s" % name)
            continue
        parsed[name] = (required_by_spec, honest_mistake, why)
    for name in names:
        if name not in parsed:
            reasons.append("missing candidate %s" % name)
    if reasons:
        return None, reasons
    return parsed, []


def wrong_solution_audit(vault, task, exercise, cfg, complete=None):
    task = task if isinstance(task, dict) else {}
    task_id = task.get("id") if isinstance(task.get("id"), str) else ""
    exercise = exercise if isinstance(exercise, dict) else {}
    wrong = exercise.get("wrong")
    if not isinstance(wrong, list):
        wrong = []
        exercise["wrong"] = wrong
    if not isinstance(exercise.get("problems"), list):
        exercise["problems"] = []
    wrong_root = _wrong_path(vault, task_id)
    remaining = []
    for index, entry in enumerate(wrong):
        if not isinstance(entry, dict):
            continue
        if entry.get("status") not in ("survived", "timeout"):
            continue
        name = entry.get("name")
        if not isinstance(name, str):
            name = ""
        quote = _witness_spec_quote(os.path.join(wrong_root, name, "witness.py"))
        if not _spec_quote_in_sources(quote, vault, task):
            wrong[index] = {"name": name, "status": "discarded",
                            "reason": "witness SPEC quote missing or not found in lesson or starter"}
            _remove_wrong_problems(exercise, [name])
        else:
            remaining.append(name)
    if not remaining:
        return {"status": "ok", "verdicts": [], "notes": []}
    cfg = cfg if isinstance(cfg, dict) else {}
    provider = None
    model = ""
    if complete is None:
        provider = llm.resolve_provider(cfg)
        if provider is None:
            _remove_wrong_problems(exercise, remaining)
            return {"status": "error", "verdicts": [],
                    "notes": ["wrong solution audit skipped: no model available"]}
        model = grader._fast_model(cfg, provider)

        def complete_fn(body, body_schema):
            return llm.complete_json(provider, body, body_schema, model=model, timeout=AUDIT_TIMEOUT)
    else:
        model = grader._fast_model(cfg, provider)
        complete_fn = complete
    candidates = []
    for name in remaining:
        cand_dir = os.path.join(wrong_root, name)
        candidates.append({
            "name": name,
            "code": _candidate_code_texts(cand_dir),
            "witness": _read_text_file(os.path.join(cand_dir, "witness.py")) or "",
        })
    prompt = _wrong_audit_prompt(_lesson_full_text(vault, task), _starter_files(vault, task),
                                 _solution_files(vault, task_id), candidates)
    schema = _wrong_audit_schema(remaining)
    reasons = []
    parsed = None
    for _attempt in range(2):
        body = prompt
        if reasons:
            body += ("\n\nYour previous JSON was rejected for these reasons — fix them and return ONLY valid JSON:\n- "
                     + "\n- ".join(str(reason) for reason in reasons))
        try:
            result = complete_fn(body, schema)
            data, _supplied = grader._split_completion(result, provider, model)
        except Exception as exc:
            reasons = [str(exc)]
            continue
        parsed, reasons = _clean_wrong_reply(data, remaining)
        if parsed is not None:
            break
    if parsed is None:
        _remove_wrong_problems(exercise, remaining)
        return {"status": "error", "verdicts": [],
                "notes": ["wrong solution audit failed: " + ("; ".join(reasons) or "invalid reply")]}
    verdicts = []
    held = []
    for index, entry in enumerate(wrong):
        if not isinstance(entry, dict):
            continue
        name = entry.get("name")
        if not isinstance(name, str) or name not in parsed:
            continue
        required_by_spec, honest_mistake, why = parsed[name]
        verdicts.append({"name": name, "required_by_spec": required_by_spec,
                         "honest_mistake": honest_mistake, "why": why})
        if required_by_spec and honest_mistake:
            entry["why"] = why
            held.append(name)
        else:
            wrong[index] = {"name": name, "status": "rejected", "reason": why,
                            "required_by_spec": required_by_spec,
                            "honest_mistake": honest_mistake}
            _remove_wrong_problems(exercise, [name])
    return {"status": "fail" if held else "ok", "verdicts": verdicts, "notes": []}


def gate_task(vault, task_id, cfg, complete=None):
    state = _read_state(vault)
    task = _find_task(state, task_id)
    if task is None:
        raise KeyError(task_id)
    exercise = None
    if isinstance(task.get("exercise"), str) and task.get("exercise"):
        exercise = exercise_check(vault, task)
        _save_starter_snapshot(vault, task_id, _exercise_folder(vault, task.get("exercise")))
    wrong_audit = None
    if isinstance(exercise, dict) and any(
            isinstance(item, dict) and item.get("status") in ("survived", "timeout")
            for item in exercise.get("wrong") or []):
        wrong_audit = wrong_solution_audit(vault, task, exercise, cfg, complete=complete)
    key_audit_result = None
    if task_id and os.path.isfile(_key_path(vault, task_id)):
        key_audit_result = key_audit(vault, task, cfg, complete=complete)
    taught_audit_result = taught_audit(vault, task, cfg, complete=complete)
    step_trace_result = step_trace_check(vault, task)
    problems = list((exercise or {}).get("problems") or [])
    problems += list((key_audit_result or {}).get("problems") or [])
    problems += list((taught_audit_result or {}).get("problems") or [])
    problems += list(step_trace_result["problems"])
    notes = list((key_audit_result or {}).get("notes") or [])
    notes += list((taught_audit_result or {}).get("notes") or [])
    notes += list((wrong_audit or {}).get("notes") or [])
    if problems:
        status = "fail"
    elif (key_audit_result and key_audit_result.get("status") == "error") \
            or (taught_audit_result and taught_audit_result.get("status") == "error") \
            or (wrong_audit and wrong_audit.get("status") == "error"):
        status = "error"
    else:
        status = "ok"
    record = {
        "task": task_id,
        "at": datetime.now().astimezone().isoformat(timespec="seconds"),
        "status": status,
        "exercise": exercise,
        "key_audit": key_audit_result,
        "taught_audit": taught_audit_result,
        "wrong_audit": wrong_audit,
        "step_trace": step_trace_result,
        "problems": problems,
        "notes": notes,
    }
    folder = os.path.join(vault, "_system", "gate")
    files.atomic_write_json(os.path.join(folder, task_id + ".json"), record, indent=1)
    return record


def _read_gate_record(path):
    try:
        with open(path, encoding="utf-8") as fh:
            record = json.load(fh)
    except (OSError, ValueError):
        return None
    return record if isinstance(record, dict) else None


def _problems_of(value):
    return list(value.get("problems") or []) if isinstance(value, dict) else []


def recheck_held_exercises(vault, now=None):
    state = _read_state(vault)
    folder = os.path.join(vault, "_system", "gate")
    try:
        names = sorted(name for name in os.listdir(folder) if name.endswith(".json"))
    except OSError:
        return []
    cleared = []
    for name in names:
        path = os.path.join(folder, name)
        record = _read_gate_record(path)
        if record is None or record.get("status") != "fail":
            continue
        task_id = record.get("task")
        if not isinstance(task_id, str) or not task_id:
            task_id = os.path.splitext(name)[0]
        task = _find_task(state, task_id)
        if task is None:
            continue
        exercise_ref = task.get("exercise")
        if not isinstance(exercise_ref, str) or not exercise_ref:
            continue
        exercise_block = record.get("exercise")
        if not isinstance(exercise_block, dict):
            continue
        block_problems = exercise_block.get("problems")
        if not isinstance(block_problems, list) or not block_problems:
            continue
        key_audit = record.get("key_audit")
        taught_audit = record.get("taught_audit")
        step_trace = record.get("step_trace")
        if _problems_of(key_audit) or _problems_of(taught_audit) or _problems_of(step_trace):
            continue
        if record.get("problems") != list(block_problems):
            continue
        new_exercise = exercise_check(vault, task)
        if any(isinstance(item, dict) and item.get("status") in ("survived", "timeout")
               for item in new_exercise.get("wrong") or []):
            continue
        if new_exercise.get("starter") == "skipped" and exercise_block.get("starter") != "skipped":
            continue
        new_problems = list(new_exercise.get("problems") or [])
        if new_problems:
            new_status = "fail"
        elif (isinstance(key_audit, dict) and key_audit.get("status") == "error") \
                or (isinstance(taught_audit, dict) and taught_audit.get("status") == "error"):
            new_status = "error"
        else:
            new_status = "ok"
        if new_status == "fail" and new_problems == list(record.get("problems") or []):
            continue
        current = _read_gate_record(path)
        if current is None or current != record:
            continue
        updated = dict(record)
        updated["exercise"] = new_exercise
        updated["problems"] = new_problems
        updated["status"] = new_status
        updated["at"] = (now or datetime.now().astimezone()).isoformat(timespec="seconds")
        files.atomic_write_json(path, updated, indent=1)
        if new_status != "fail":
            cleared.append(task_id)
    return cleared


def touched_tasks(vault, since, before_ids):
    state = _read_state(vault)
    before = set(before_ids or ())
    touched = []
    for topic in state.get("topics") or []:
        if not isinstance(topic, dict):
            continue
        path = topic.get("path") if isinstance(topic.get("path"), str) else ""
        for task in topic.get("queue") or []:
            if not isinstance(task, dict):
                continue
            task_id = task.get("id")
            if not isinstance(task_id, str) or not task_id:
                continue
            found = task_id not in before
            if not found:
                candidates = [os.path.join(vault, "_system", "keys", path, task_id + ".md")]
                page = _lesson_page_path(vault, task.get("href"))
                if page:
                    candidates.append(page)
                exercise = _exercise_folder(vault, task.get("exercise"))
                if exercise:
                    for root, dirs, files in os.walk(exercise):
                        dirs[:] = [name for name in dirs if name != "trace"]
                        candidates.extend(os.path.join(root, name) for name in files)
                wrong = _wrong_path(vault, task_id)
                for root, dirs, files in os.walk(wrong):
                    dirs[:] = [name for name in dirs
                               if not name.startswith(".") and name != "__pycache__"]
                    for name in files:
                        if name.startswith("."):
                            continue
                        candidates.append(os.path.join(root, name))
                for candidate in candidates:
                    try:
                        if os.path.getmtime(candidate) >= since:
                            found = True
                            break
                    except OSError:
                        continue
            if found:
                touched.append(task_id)
    return touched
