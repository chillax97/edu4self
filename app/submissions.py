import json
import re
import uuid
from datetime import datetime

import config
import content
import evidence
import learner
import mastery
import progress
from vault import now_iso

KINDS = {"answers", "done", "note", "recall", "follow-up", "profile-note", "profile-dispute"}
CONFIDENCE = ("guessed", "shaky", "solid")
FIELD_LABEL_MAX = 1000
CALC_MAX, CALC_EXPR_MAX, CALC_RESULT_MAX = 50, 200, 100


def clean_calc(calc):
    """[{expr, result}] from the answer form's calculator, or ValueError."""
    if not isinstance(calc, list) or len(calc) > CALC_MAX:
        raise ValueError("bad calculator history")
    out = []
    for c in calc:
        if not isinstance(c, dict) or set(c) != {"expr", "result"} or \
                not isinstance(c["expr"], str) or not 0 < len(c["expr"]) <= CALC_EXPR_MAX or \
                not isinstance(c["result"], str) or not 0 < len(c["result"]) <= CALC_RESULT_MAX:
            raise ValueError("bad calculator history")
        out.append({"expr": c["expr"], "result": c["result"]})
    return out


def clean_answer_fields(body):
    fields = body.get("fields") or {}
    if not isinstance(fields, dict) or len(fields) > 40:
        raise ValueError("bad fields")
    clean = {}
    for key, value in fields.items():
        if not isinstance(key, str) or not isinstance(value, str) or len(key) > FIELD_LABEL_MAX or len(value) > 20000:
            raise ValueError("bad field")
        clean[key] = value
    return clean


def clean_title(body):
    note = body.get("note") or ""
    title = body.get("title") or ""
    if not isinstance(note, str) or len(note) > 8000 or not isinstance(title, str) or len(title) > 200:
        raise ValueError("bad note or title")
    return note, title


def _entry(kind, body, topic, task, require_answers=False, require_note=False):
    fields = clean_answer_fields(body)
    note, title = clean_title(body)
    if require_answers and not any(v.strip() for v in fields.values()):
        raise ValueError("no answers")
    if require_note and not note.strip():
        raise ValueError("empty note")
    entry = {"id": uuid.uuid4().hex[:10], "ts": now_iso(), "topic": topic, "task": task, "kind": kind,
             "title": title, "fields": fields, "note": note, "honor": bool(body.get("honor"))}
    if body.get("calc"):
        entry["calc"] = clean_calc(body["calc"])
    return entry


def _confidence(entry, body):
    if body.get("confidence") not in CONFIDENCE:
        raise ValueError("say how sure you are: guessed, shaky or solid")
    entry["confidence"] = body["confidence"]


def _answers(vault, body, topic, task, state):
    entry = _entry("answers", body, topic, task, require_answers=True)
    opened = body.get("hints_opened")
    if opened is not None:
        if not isinstance(opened, list) or not all(
                isinstance(n, int) and not isinstance(n, bool) for n in opened) or \
                not all(1 <= n <= len(entry["fields"]) for n in opened):
            raise ValueError("bad hints_opened")
        if opened:
            entry["hints_opened"] = sorted(set(opened))
    _confidence(entry, body)
    return entry


def _done(vault, body, topic, task, state):
    entry = _entry("done", body, topic, task)
    _confidence(entry, body)
    return entry


def _note(vault, body, topic, task, state):
    return _entry("note", body, topic, task, require_note=True)


def _recall(vault, body, topic, task, state):
    entry = _entry("recall", body, topic, task, require_answers=True)
    known = {q["id"] for q in progress.recall_questions(state)}
    ids = body.get("recall")
    if not isinstance(ids, list) or not 1 <= len(ids) <= progress.RECALL_PICK or len(set(ids)) != len(ids) or \
            not all(isinstance(i, str) for i in ids):
        raise ValueError("unknown recall questions")
    auto_ids = [rid for rid in ids if rid not in known]
    if auto_ids:
        topic_item = next((t for t in state.get("topics") or []
                           if isinstance(t, dict) and t.get("id") == topic), None)
        queue_ids = {t.get("id") for t in (topic_item or {}).get("queue") or []
                     if isinstance(t, dict) and isinstance(t.get("id"), str)}
        try:
            loaded = content.load_content(vault.root, state)
        except content.ContentError as exc:
            raise ValueError("the topic's content is invalid: %s" % exc)
        tc = loaded.get(topic)
        for rid in auto_ids:
            task_id, n = progress.parse_auto_recall_id(rid)
            if task_id is None or task_id not in queue_ids:
                raise ValueError("unknown recall questions")
            sections = tc.keys.get(task_id) if tc is not None else None
            section = next((s for s in (sections or []) if s.n == n), None)
            if section is None or section.skill is None or not section.points:
                raise ValueError("unknown recall questions")
    entry["recall"] = ids
    if progress.pick_recall(state, vault.inbox_entries(), vault.read_jsonl(vault.blocks),
                            vault.read_jsonl(vault.grades), datetime.now().astimezone())["comeback"]:
        entry["comeback"] = True
    return entry


def _follow_up(vault, body, topic, task, state):
    entry = _entry("follow-up", body, topic, task, require_answers=True)
    entry["ref"] = evidence.follow_up_target(body.get("ref"), topic, task,
                                             vault.read_jsonl(vault.grades), vault.inbox_entries())
    if len(entry["fields"]) != 1:
        raise ValueError("a follow-up reply is one answer")
    return entry


def clean_episode(body, topic, task, kind):
    note = body.get("note") or ""
    if not isinstance(note, str) or len(note) > 8000:
        raise ValueError("bad note")
    return {"id": uuid.uuid4().hex[:10], "ts": now_iso(), "topic": topic, "task": task,
            "kind": kind, "note": note, "fields": {}, "title": "", "honor": False}


def _dispute(vault, body, topic, task, state):
    entry = clean_episode(body, topic, task, "dispute")
    entries = vault.inbox_entries()
    if topic == "general":
        raise ValueError("unknown topic")
    ref = body.get("ref")
    if not isinstance(ref, str):
        raise ValueError("bad grade id")
    lines = mastery.kept_grades(vault.read_jsonl(vault.grades), topic, task)
    if not any(line.get("id") == ref for line in lines):
        raise ValueError("ref must be the latest grade of its attempt in this topic and task")
    if any(e.get("kind") == "dispute" and e.get("ref") == ref for e in entries):
        raise ValueError("that grade is already disputed")
    entry["ref"] = ref
    return entry


def _profile_note(vault, body, topic, task, state):
    note = body.get("note")
    if not isinstance(note, str):
        raise ValueError("write a note for your tutor")
    note = note.strip()
    if not note:
        raise ValueError("write a note for your tutor")
    if len(note) > 500:
        raise ValueError("keep the note under 500 characters")
    return clean_episode(dict(body, note=note), topic, task, "profile-note")


def _profile_dispute(vault, body, topic, task, state):
    entry = clean_episode(body, topic, task, "profile-dispute")
    if not entry["note"].strip():
        raise ValueError("say what is wrong with the profile line")
    ref = body.get("ref")
    if not isinstance(ref, str) or not ref:
        raise ValueError("bad profile line id")
    profile = learner.read_profile(vault.root)
    ids = set()
    for section in learner.SECTIONS:
        for line in (profile or {}).get(section) or []:
            if isinstance(line, dict) and isinstance(line.get("id"), str):
                ids.add(line["id"])
    if ref not in ids:
        raise ValueError("ref must be a line of the profile")
    entry["ref"] = ref
    return entry


def _skip(vault, body, topic, task, state):
    entry = clean_episode(body, topic, task, "skip")
    entries = vault.inbox_entries()
    if topic == "general":
        raise ValueError("unknown topic")
    skill = body.get("skill")
    if not isinstance(skill, str):
        raise ValueError("bad skill id")
    try:
        loaded = content.load_content(vault.root, state)
    except content.ContentError as exc:
        raise ValueError("the topic's content is invalid: %s" % exc)
    tc = loaded.get(topic)
    graph = tc.graph if tc is not None else None
    if graph is None:
        raise ValueError("the topic has no graph.json")
    found = next((s for s in graph.skills if s.id == skill), None)
    if found is None:
        raise ValueError("%s is not a skill in the topic's graph.json" % skill)
    if found.retired:
        raise ValueError("%s is retired" % skill)
    if any(e.get("kind") == "skip" and e.get("topic") == topic and e.get("skill") == skill for e in entries):
        raise ValueError("that skill is already skipped")
    projection = progress.project(state, loaded, entries, vault.read_jsonl(vault.grades),
                                  datetime.now().astimezone(), topic)
    row = (projection.get("topics") or {}).get(topic) or {}
    if not any(skill in (t.get("needs") or []) for t in (row.get("tasks") or {}).values()):
        raise ValueError("no task of this topic needs %s" % skill)
    entry["skill"] = skill
    return entry


KIND_HANDLERS = {
    "answers": _answers,
    "done": _done,
    "note": _note,
    "recall": _recall,
    "follow-up": _follow_up,
    "dispute": _dispute,
    "skip": _skip,
    "profile-note": _profile_note,
    "profile-dispute": _profile_dispute,
}


def clean_submission(vault, body, state):
    topics = {t["id"] for t in state.get("topics", [])} | {"general"}
    kind = body.get("kind")
    if kind in ("profile-note", "profile-dispute"):
        body = dict(body)
        if not body.get("topic"):
            body["topic"] = "general"
        if not body.get("task"):
            body["task"] = "profile"
    topic = body.get("topic")
    task = body.get("task")
    if topic not in topics:
        raise ValueError("unknown topic")
    if not isinstance(task, str) or not re.match(r"^[A-Za-z0-9._-]{1,80}$", task):
        raise ValueError("bad task id")
    handler = KIND_HANDLERS.get(kind)
    if handler is None:
        raise ValueError("bad kind")
    return handler(vault, body, topic, task, state)


def clean_block(vault, body):
    block = body.get("block")
    minutes = body.get("minutes")
    started = body.get("started")
    if block not in config.block_kinds(vault):
        raise ValueError("unknown block kind (see Settings)")
    if not isinstance(minutes, int) or isinstance(minutes, bool) or not 1 <= minutes <= 240:
        raise ValueError("minutes must be 1-240")
    if not isinstance(started, str) or not re.match(r"^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}(\.\d+)?Z$", started):
        raise ValueError("bad start time")
    task = body.get("task")
    if task is not None and (not isinstance(task, str) or not re.match(r"^[A-Za-z0-9._-]{1,80}$", task)):
        raise ValueError("bad task id")
    entry = {"id": uuid.uuid4().hex[:10], "ts": now_iso(), "started": started, "block": block, "minutes": minutes}
    if task:
        entry["task"] = task
    served, drunk = body.get("water_served"), body.get("water_drunk")
    if served is not None or drunk is not None:
        for v in (served, drunk):
            if not isinstance(v, int) or isinstance(v, bool) or not 0 <= v <= 50:
                raise ValueError("water counts must be 0-50")
        if drunk > served:
            raise ValueError("more glasses drunk than served")
        entry["water_served"], entry["water_drunk"] = served, drunk
    return entry


def append_block(vault, entry):
    """Append a finished block unless one with the same start is already there (two tabs, retries)."""
    with vault.blocks_lock:
        if any(e.get("started") == entry["started"] for e in vault.read_jsonl(vault.blocks)):
            return False
        with open(vault.blocks, "a", encoding="utf-8") as fh:
            fh.write(json.dumps(entry, ensure_ascii=False) + "\n")
        return True


def append_inbox(vault, entry):
    with vault.inbox_lock:
        with open(vault.inbox, "a", encoding="utf-8") as fh:
            fh.write(json.dumps(entry, ensure_ascii=False) + "\n")
