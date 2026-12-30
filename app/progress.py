import json
import os
import re
from collections import namedtuple
from datetime import date, datetime, timedelta
from typing import Optional

import activity
import content
import mastery

CONFIDENCE = ("guessed", "shaky", "solid")
RECALL_PICK = 3
RECALL_MIN_AGE_DAYS = 3


def _round(value: float) -> float:
    return round(value, 3)


def _date(day: float, tz) -> str:
    return datetime.fromtimestamp(day * mastery.DAY_SECONDS, tz=tz).date().isoformat()


def _when(grade: dict) -> float:
    for field in ("answered", "ts"):
        try:
            return mastery.parse_iso(grade.get(field)).timestamp()
        except (TypeError, ValueError):
            continue
    return 0.0


def _latest_grade(grades, topic: str, task: str) -> Optional[dict]:
    lines = mastery.kept_grades(grades, topic, task)
    if not lines:
        return None
    return max(enumerate(lines), key=lambda pair: (_when(pair[1]), pair[0]))[1]


def _counts_as_miss(grade, queue):
    if grade.get("kind") == "recall":
        return True
    task = queue.get(grade.get("task"))
    return isinstance(task, dict) and task.get("kind") != "probe"


def _topic_id(item):
    tid = item.get("id") if isinstance(item.get("id"), str) else item.get("path")
    return tid if isinstance(tid, str) else None


def _vault_inbox(vault_root):
    entries = []
    try:
        with open(os.path.join(vault_root, "_system", "inbox.jsonl"), encoding="utf-8") as fh:
            for line in fh:
                line = line.strip()
                if not line:
                    continue
                try:
                    entries.append(json.loads(line))
                except ValueError:
                    continue
    except OSError:
        pass
    return entries


def _skip_pairs(state, entries, projection):
    pairs = set()
    sources = []
    if entries is not None:
        sources.append(entries)
    if isinstance(state, dict) and isinstance(state.get("inbox"), list):
        sources.append(state["inbox"])
    for source in sources:
        for entry in source or []:
            if not isinstance(entry, dict) or entry.get("kind") != "skip":
                continue
            topic, skill = entry.get("topic"), entry.get("skill")
            if isinstance(topic, str) and isinstance(skill, str):
                pairs.add((topic, skill))
    if isinstance(projection, dict):
        for tid, topic in (projection.get("topics") or {}).items():
            if not isinstance(tid, str) or not isinstance(topic, dict):
                continue
            for sid, entry in (topic.get("skills") or {}).items():
                if isinstance(sid, str) and isinstance(entry, dict) and entry.get("skipped") is True:
                    pairs.add((tid, sid))
    if isinstance(state, dict):
        skips = state.get("skips")
        if isinstance(skips, list):
            for item in skips:
                if isinstance(item, dict):
                    tid, sid = item.get("topic"), item.get("skill")
                elif isinstance(item, (list, tuple)) and len(item) == 2:
                    tid, sid = item
                else:
                    continue
                if isinstance(tid, str) and isinstance(sid, str):
                    pairs.add((tid, sid))
        for topic in state.get("topics") or []:
            if not isinstance(topic, dict):
                continue
            tid = _topic_id(topic)
            skipped = topic.get("skipped")
            if tid is not None and isinstance(skipped, list):
                for sid in skipped:
                    if isinstance(sid, str):
                        pairs.add((tid, sid))
    return pairs


def _add_graph_skills(active, names, known, tid, graph):
    if graph is None:
        return
    skills = getattr(graph, "skills", None)
    if skills is None and isinstance(graph, dict):
        skills = graph.get("skills")
    if skills is None:
        return
    known.add(tid)
    active.setdefault(tid, set())
    if isinstance(skills, dict):
        for sid, entry in skills.items():
            if not isinstance(sid, str):
                continue
            if isinstance(entry, dict):
                if entry.get("retired") is True:
                    continue
                name = entry.get("name")
            else:
                if getattr(entry, "retired", False) is True:
                    continue
                name = getattr(entry, "name", None)
            active[tid].add(sid)
            if isinstance(name, str) and name:
                names[(tid, sid)] = name
        return
    if isinstance(skills, (list, tuple)):
        for entry in skills:
            if isinstance(entry, dict):
                sid = entry.get("id")
                retired = entry.get("retired") is True
                name = entry.get("name")
            else:
                sid = getattr(entry, "id", None)
                retired = getattr(entry, "retired", False) is True
                name = getattr(entry, "name", None)
            if not isinstance(sid, str) or retired:
                continue
            active[tid].add(sid)
            if isinstance(name, str) and name:
                names[(tid, sid)] = name


def _graph_context(state, content_map=None, projection=None, graphs=None, vault_root=None):
    active, names, known = {}, {}, set()
    if isinstance(content_map, dict):
        for tid, tc in content_map.items():
            if not isinstance(tid, str):
                continue
            graph = tc.get("graph") if isinstance(tc, dict) else getattr(tc, "graph", None)
            _add_graph_skills(active, names, known, tid, graph)
    if isinstance(graphs, dict):
        for tid, graph in graphs.items():
            if isinstance(tid, str):
                _add_graph_skills(active, names, known, tid, graph)
    elif isinstance(graphs, (list, tuple)):
        for graph in graphs:
            tid = graph.get("topic") if isinstance(graph, dict) else getattr(graph, "topic", None)
            if isinstance(tid, str):
                _add_graph_skills(active, names, known, tid, graph)
    if vault_root is not None and not known:
        try:
            loaded = content.load_content(vault_root, state if isinstance(state, dict) else {})
        except Exception:
            loaded = {}
        for tid, tc in loaded.items():
            _add_graph_skills(active, names, known, tid, getattr(tc, "graph", None))
    if isinstance(projection, dict):
        for tid, topic in (projection.get("topics") or {}).items():
            if not isinstance(tid, str) or not isinstance(topic, dict):
                continue
            skills = topic.get("skills")
            if not isinstance(skills, dict):
                continue
            known.add(tid)
            active.setdefault(tid, set())
            for sid, entry in skills.items():
                if not isinstance(sid, str):
                    continue
                if isinstance(entry, dict) and entry.get("retired") is True:
                    continue
                active[tid].add(sid)
                if isinstance(entry, dict) and isinstance(entry.get("name"), str) and entry["name"]:
                    names[(tid, sid)] = entry["name"]
    if isinstance(state, dict):
        for topic in state.get("topics") or []:
            if not isinstance(topic, dict):
                continue
            tid = _topic_id(topic)
            if tid is None:
                continue
            graph = topic.get("graph")
            if graph is not None:
                _add_graph_skills(active, names, known, tid, graph)
                continue
            if isinstance(topic.get("skills"), (dict, list, tuple)):
                _add_graph_skills(active, names, known, tid, {"skills": topic["skills"]})
            if tid not in known:
                declared = set()
                for task in topic.get("queue") or []:
                    if isinstance(task, dict) and isinstance(task.get("skills"), list):
                        for sid in task["skills"]:
                            if isinstance(sid, str):
                                declared.add(sid)
                if declared:
                    known.add(tid)
                    active.setdefault(tid, set()).update(declared)
    return active, names, known


def _parse_local(value, tz):
    if not isinstance(value, str) or not value.strip():
        return None, None
    try:
        dt = mastery.parse_iso(value)
    except (TypeError, ValueError):
        return None, None
    if dt.tzinfo is None and tz is not None:
        dt = dt.replace(tzinfo=tz)
    local = dt.astimezone(tz)
    return local.date(), local.timestamp()


def fading_soon(state, projection, now, content_map=None, graphs=None, vault_root=None,
                inbox=None, entries=None):
    if entries is None and inbox is not None:
        entries = inbox
    if entries is None and vault_root is not None:
        entries = _vault_inbox(vault_root)
    active, names, known = _graph_context(state, content_map, projection, graphs, vault_root)
    skips = _skip_pairs(state, entries, projection)
    today = now.date()
    items = []
    topics = projection.get("topics") if isinstance(projection, dict) else None
    for tid, topic in (topics or {}).items():
        if not isinstance(tid, str) or not isinstance(topic, dict):
            continue
        skills = topic.get("skills")
        if not isinstance(skills, dict):
            continue
        for sid, entry in skills.items():
            if not isinstance(sid, str) or not isinstance(entry, dict):
                continue
            if entry.get("retired") is True or entry.get("skipped") is True or (tid, sid) in skips:
                continue
            if tid in known and sid not in active.get(tid, set()):
                continue
            due = entry.get("due")
            if not isinstance(due, str) or not due.strip():
                continue
            due_text = due.strip()[:10]
            try:
                due_date = date.fromisoformat(due_text)
            except ValueError:
                continue
            days = (due_date - today).days
            if days > 7:
                continue
            name = entry.get("name")
            if not isinstance(name, str) or not name:
                name = names.get((tid, sid)) or sid
            items.append({"topic": tid, "skill": sid, "name": name, "due": due_text,
                          "days_until_due": days})
    items.sort(key=lambda row: (row["days_until_due"], row["topic"], row["skill"]))
    return items[:3]


def weekly(state, grades, blocks, now, projection=None, content_map=None, inbox=None,
           entries=None, vault_root=None, graphs=None):
    if entries is None and inbox is not None:
        entries = inbox
    if entries is None and vault_root is not None:
        entries = _vault_inbox(vault_root)
    if content_map is None and vault_root is not None:
        try:
            content_map = content.load_content(vault_root, state if isinstance(state, dict) else {})
        except Exception:
            content_map = None
    active, _names, known = _graph_context(state, content_map, projection, graphs, vault_root)
    skips = _skip_pairs(state, entries, projection)
    today = now.date()
    start_date = activity.monday(today)
    tz = now.tzinfo
    focus_minutes = 0
    for block in blocks or []:
        if not isinstance(block, dict):
            continue
        minutes = block.get("minutes")
        if not (isinstance(minutes, int) and not isinstance(minutes, bool) and minutes > 0):
            continue
        day, _when_value = _parse_local(block.get("ts") or block.get("started"), tz)
        if day is not None and start_date <= day <= today:
            focus_minutes += minutes
    queue = {}
    if isinstance(state, dict):
        for item in state.get("topics") or []:
            if not isinstance(item, dict):
                continue
            for task in item.get("queue") or []:
                if isinstance(task, dict) and isinstance(task.get("id"), str):
                    queue.setdefault(task["id"], task)
    index_by_id = {}
    for index, grade in enumerate(grades or []):
        if isinstance(grade, dict):
            index_by_id[id(grade)] = index
    graded = 0
    latest = {}
    for grade in mastery.kept_grades(grades):
        if grade.get("honor") is False:
            continue
        if grade.get("task") == "first-try" or grade.get("kind") == "first-try":
            continue
        day, when = _parse_local(grade.get("answered"), tz)
        if day is None or not (start_date <= day <= today):
            continue
        graded += 1
        tid = grade.get("topic") if isinstance(grade.get("topic"), str) else None
        if tid is None:
            continue
        results = {}
        for question in grade.get("questions") or []:
            if not isinstance(question, dict):
                continue
            if question.get("unsure") is True or question.get("outcome") == "unsure":
                continue
            sid = question.get("skill")
            if not isinstance(sid, str):
                continue
            if tid in known and sid not in active.get(tid, set()):
                continue
            results.setdefault(sid, []).append(question.get("outcome") == "met")
        if not results:
            continue
        counts_miss = _counts_as_miss(grade, queue)
        index = index_by_id.get(id(grade), 0)
        for sid, met in results.items():
            result = "met" if all(met) else "missed"
            if result == "missed" and not counts_miss:
                continue
            key = (tid, sid)
            candidate = (when, index)
            previous = latest.get(key)
            if previous is None or candidate > previous[0]:
                latest[key] = (candidate, result)
    proved = 0
    needs_look = 0
    for (tid, sid), (_order, result) in latest.items():
        if result == "met":
            proved += 1
        elif (tid, sid) not in skips:
            needs_look += 1
    return {"proved": proved, "needs_look": needs_look, "graded": graded,
            "focus_minutes": focus_minutes}


def _counted_missed_skills(grades, tid, queue):
    missed = set()
    for grade in mastery.kept_grades(grades, tid):
        if not _counts_as_miss(grade, queue):
            continue
        results = {}
        for question in grade.get("questions") or []:
            if not isinstance(question, dict):
                continue
            skill_id = question.get("skill")
            if not isinstance(skill_id, str) or question.get("outcome") == "unsure":
                continue
            results.setdefault(skill_id, []).append(question.get("outcome") == "met")
        for skill_id, met in results.items():
            if not all(met):
                missed.add(skill_id)
    return missed


def gate_states(root):
    folder = os.path.join(root, "_system", "gate")
    try:
        names = sorted(os.listdir(folder))
    except OSError:
        return {}, {}
    holds = {}
    unchecked = {}
    for name in names:
        if not name.endswith(".json"):
            continue
        try:
            with open(os.path.join(folder, name), encoding="utf-8") as fh:
                record = json.load(fh)
        except OSError:
            continue
        except ValueError:
            holds[name[:-5]] = ["check again"]
            continue
        if not isinstance(record, dict):
            holds[name[:-5]] = ["check again"]
            continue
        task_id = record.get("task")
        if not isinstance(task_id, str) or not task_id:
            task_id = name[:-5]
        status = record.get("status")
        if status == "fail":
            problems = record.get("problems")
            holds[task_id] = [p for p in problems if isinstance(p, str)] \
                if isinstance(problems, list) else []
        elif status == "error":
            notes = record.get("notes")
            lines = [n for n in notes if isinstance(n, str)] if isinstance(notes, list) else []
            unchecked[task_id] = lines or ["audit could not run"]
    return holds, unchecked


def gate_holds(root):
    return gate_states(root)[0]


def _topic_projection(tid, item, tc, graph, grades, skips, now_day, tz, held=None,
                      unchecked=None):
    skills = [s for s in graph.skills if not s.retired]
    by_id = {s.id: s for s in skills}
    queue = {}
    for task in item.get("queue") or []:
        if isinstance(task, dict) and isinstance(task.get("id"), str):
            queue[task["id"]] = task
    entries = {}
    for skill in skills:
        observed = mastery.observations(grades, tid, skill.id)
        counted = [o for o in observed if o.day <= now_day]
        current = mastery.estimate(observed, now_day)
        current_level = mastery.level(observed, now_day)
        due_day = mastery.due(observed, current) if current_level >= 2 else None
        met = [o for o in counted if o.met]
        missed = [o for o in counted if not o.met]
        entries[skill.id] = {
            "name": skill.name,
            "region": skill.region,
            "level": current_level,
            "estimate": _round(current.value),
            "p_learned": _round(current.p_learned),
            "stability_days": _round(current.stability),
            "met": len(met),
            "missed": len(missed),
            "first_met": _date(met[0].day, tz) if met else None,
            "last_met": _date(met[-1].day, tz) if met else None,
            "last_tried": _date(counted[-1].day, tz) if counted else None,
            "due": _date(due_day, tz) if due_day is not None else None,
            "skipped": (tid, skill.id) in skips,
        }

    regions = {}
    lows = {}
    for region in graph.regions:
        regions[region.code] = {"name": region.name, "level": 0, "skills": 0, "started": 0}
        lows[region.code] = None
    for skill in skills:
        projection = regions.get(skill.region)
        if projection is None:
            continue
        projection["skills"] += 1
        entry = entries[skill.id]
        if entry["met"] + entry["missed"] > 0:
            projection["started"] += 1
            if lows[skill.region] is None or entry["level"] < lows[skill.region]:
                lows[skill.region] = entry["level"]
    for code, low in lows.items():
        regions[code]["level"] = low if low is not None else 0

    tasks = {}
    unchecked = unchecked or {}
    for task in item.get("queue") or []:
        if not isinstance(task, dict) or not isinstance(task.get("id"), str):
            continue
        task_id = task["id"]
        if task_id not in tc.keys:
            continue
        own = content.task_skills(tc, task_id, task)
        needs = set()
        for skill_id in own:
            skill = by_id.get(skill_id)
            if skill is None:
                continue
            for required in skill.requires:
                if required in own or required not in entries:
                    continue
                if entries[required]["level"] < 2 and not entries[required]["skipped"]:
                    needs.add(required)
        line = _latest_grade(grades, tid, task_id)
        tasks[task_id] = {
            "passed": bool(line and line.get("passed") is True),
            "grade": line.get("id") if line else None,
            "needs": sorted(needs),
            "ready": not needs,
        }
        if task_id in unchecked:
            tasks[task_id]["unchecked"] = unchecked[task_id]

    missed = _counted_missed_skills(grades, tid, queue)
    unproven = [skill.id for skill in skills
                if skill.id in missed and entries[skill.id]["level"] < 2
                and not entries[skill.id]["skipped"]]
    projection = {"skills": entries, "regions": regions, "tasks": tasks, "unproven": unproven}
    held = held or {}
    unpassed = [task_id for task_id, task in tasks.items()
                if not task["passed"] and task_id not in held]
    if unpassed and not any(tasks[task_id]["ready"] for task_id in unpassed):
        blocked = set()
        for task_id in unpassed:
            blocked.update(tasks[task_id]["needs"])
        projection["blocked"] = {"skills": sorted(blocked)}
    return projection


def project(state, content, inbox, grades, now, topic: Optional[str] = None, held=None,
            unchecked=None) -> dict:
    now_day = now.timestamp() / mastery.DAY_SECONDS
    tz = now.tzinfo
    skips = {(entry.get("topic"), entry.get("skill")) for entry in inbox or []
             if isinstance(entry, dict) and entry.get("kind") == "skip"}
    topics_out = {}
    unlinked = []
    for item in state.get("topics") or []:
        if not isinstance(item, dict):
            continue
        tid = item.get("id") if isinstance(item.get("id"), str) else item.get("path")
        if not isinstance(tid, str):
            continue
        if topic is not None and tid != topic:
            continue
        tc = content.get(tid)
        if tc is None and isinstance(item.get("path"), str):
            tc = content.get(item["path"])
        graph = tc.graph if tc is not None else None
        if graph is None:
            unlinked.append("topic %s has no graph.json" % tid)
            continue
        topics_out[tid] = _topic_projection(tid, item, tc, graph, grades, skips, now_day, tz,
                                            held, unchecked)

    today = _date(now_day, tz)
    recall_due = []
    for tid, projection in topics_out.items():
        for skill_id, entry in projection["skills"].items():
            if entry["due"] is not None and entry["due"] <= today:
                recall_due.append({"topic": tid, "skill": skill_id, "due": entry["due"]})
    recall_due.sort(key=lambda row: (row["due"], row["topic"], row["skill"]))
    return {"topics": topics_out, "recall_due": recall_due, "unlinked": unlinked}


def envelope(state, content_map, inbox, grades, now, topic: Optional[str] = None,
             held=None, unchecked=None) -> dict:
    out = {"schema": 1, "computed": now.isoformat(),
           "model": {"name": "memory-v1", "bar": mastery.BAR, "learned_bar": mastery.LEARNED_BAR}}
    out.update(project(state, content_map, inbox, grades, now, topic, held, unchecked))
    return out


def _dispute_state(item, grade, disputes):
    regrade_of = grade.get("regrade_of")
    if isinstance(regrade_of, str):
        item["regrade_of"] = regrade_of
    disputed = disputes.get(item.get("grade"))
    if disputed is None and isinstance(regrade_of, str):
        disputed = disputes.get(regrade_of)
    if isinstance(disputed, dict) and isinstance(disputed.get("state"), str):
        item["dispute"] = disputed.get("state")
        up = disputed.get("up")
        if isinstance(up, list) and up and all(isinstance(entry, str) for entry in up):
            item["dispute_up"] = list(up)
        down = disputed.get("down")
        if isinstance(down, list) and down and all(isinstance(entry, str) for entry in down):
            item["dispute_down"] = list(down)


def _grade_item(grade, tasks, disputes=None):
    task = tasks.get(grade.get("task"))
    kind = task.get("kind") if task is not None else "probe"
    if grade.get("kind") == "recall":
        kind = "probe"
    answered = grade.get("answered") or grade.get("ts") or ""
    item = {"date": str(answered)[:10], "kind": kind, "title": grade.get("title"),
            "detail": grade.get("detail"), "evidence": grade.get("passed") is True,
            "inbox": grade.get("attempt"), "task": grade.get("task")}
    if "record" in grade:
        item["record"] = grade.get("record")
    if isinstance(grade.get("teach"), str) and grade["teach"].strip():
        item["teach"] = grade["teach"]
    follow = grade.get("follow_up")
    if isinstance(follow, dict):
        item["follow_up"] = {"q": follow.get("text"), "point": follow.get("point")}
    item["grade"] = grade.get("id")
    _dispute_state(item, grade, disputes or {})
    return item


def _vault_file(root, rel):
    if not isinstance(rel, str) or not rel:
        return False
    clean = rel.split("#")[0].split("?")[0]
    parts = [part for part in clean.split("/") if part]
    if parts and parts[0] == "vault":
        parts = parts[1:]
    if not parts or any(part.startswith(".") for part in parts):
        return False
    target = os.path.realpath(os.path.join(root, *parts))
    if not target.startswith(os.path.realpath(root) + os.sep):
        return False
    return os.path.isfile(target)


def _task_skill_ids(tc, task):
    return content.task_skills(tc, task["id"], task)


def _unlock_names(task, tc, root, topic_path, active, levels):
    if task.get("kind") != "lesson" or not isinstance(task.get("id"), str) \
            or not isinstance(topic_path, str):
        return None
    own = []
    for skill_id in _task_skill_ids(tc, task):
        if skill_id in active and skill_id not in own:
            own.append(skill_id)
    requires = []
    for skill_id in own:
        for required in active[skill_id].requires:
            if required not in requires:
                requires.append(required)
    if not requires:
        return None
    for required in requires:
        entry = levels.get(required)
        if entry is not None and not (entry.get("level", 0) >= 2 or entry.get("skipped")):
            return None
    parts = [part for part in topic_path.split("/") if part]
    if not os.path.isfile(os.path.join(root, "_system", "keys", *parts, task["id"] + ".md")):
        return None
    href = task.get("href")
    if not (isinstance(href, str) and _vault_file(root, href)):
        return None
    names = []
    for required in requires:
        name = active[required].name if required in active else required
        if name not in names:
            names.append(name)
    return names


def view(state, grades, projection, disputes=None, content_map=None, vault_root=None,
         held=None, inbox=None, unchecked=None) -> dict:
    grades = grades or []
    held = held or {}
    unchecked = unchecked or {}
    submitted = {(entry.get("topic"), entry.get("task")) for entry in inbox or []
                 if isinstance(entry, dict) and entry.get("kind") != "withdraw"}
    legacy_topic = {}
    legacy_by_topic = {}
    grade_tasks = set()
    for grade in grades:
        if not isinstance(grade, dict):
            continue
        kind = grade.get("type")
        tid = grade.get("topic")
        if kind == "legacy":
            legacy_by_topic.setdefault(tid, []).append(grade)
        elif kind == "legacy_topic":
            legacy_topic[tid] = grade
        elif kind == "grade":
            grade_tasks.add((tid, grade.get("task")))

    topics_out = []
    for item in state.get("topics") or []:
        if not isinstance(item, dict):
            continue
        tid = item.get("id") if isinstance(item.get("id"), str) else item.get("path")
        tasks = {}
        for task in item.get("queue") or []:
            if isinstance(task, dict) and isinstance(task.get("id"), str):
                tasks[task["id"]] = task
        projection_topic = (projection.get("topics") or {}).get(tid) or {}
        passed = {task_id for task_id, task in (projection_topic.get("tasks") or {}).items()
                  if task.get("passed")}
        tc = content_map.get(tid) if isinstance(content_map, dict) else None
        if tc is None and isinstance(content_map, dict) and isinstance(item.get("path"), str):
            tc = content_map.get(item["path"])
        active = {s.id: s for s in tc.graph.skills if not s.retired} \
            if tc is not None and tc.graph is not None else {}
        levels = projection_topic.get("skills") or {}
        topic_path = item.get("path")
        old = legacy_topic.get(tid)
        old_done = set(old.get("done") or []) if isinstance(old, dict) else set()
        old_regions = old.get("regions") if isinstance(old, dict) else None

        entries = [_grade_item(grade, tasks, disputes) for grade in mastery.kept_grades(grades, tid)]
        for grade in reversed(legacy_by_topic.get(tid, [])):
            entry = grade.get("entry")
            if isinstance(entry, dict):
                entries.append(dict(entry, legacy=True))
        entries.sort(key=lambda entry: str(entry.get("date") or ""), reverse=True)

        queue = []
        for task in item.get("queue") or []:
            if not isinstance(task, dict):
                queue.append(task)
                continue
            out_task = dict(task)
            task_id = task.get("id")
            if task_id in passed or (task_id in old_done and (tid, task_id) not in grade_tasks):
                out_task["status"] = "done"
            if out_task.get("status") != "done" and task.get("status") in ("locked", "todo") \
                    and task_id not in held and vault_root is not None and tc is not None:
                unlocked = _unlock_names(task, tc, vault_root, topic_path, active, levels)
                if unlocked is not None:
                    out_task["status"] = "todo"
                    if (tid, task_id) not in submitted:
                        out_task["unlocked"] = unlocked
            if task_id in held:
                out_task["held"] = {"problems": held[task_id]}
            elif task_id in unchecked:
                out_task["unchecked"] = {"notes": unchecked[task_id]}
            queue.append(out_task)

        if projection_topic:
            old_by_code = {}
            for region in old_regions or []:
                if isinstance(region, dict):
                    old_by_code[region.get("code")] = region
            regions = []
            for code, region in (projection_topic.get("regions") or {}).items():
                row = {"code": code, "name": region.get("name"), "level": region.get("level"),
                       "skills": region.get("skills"), "started": region.get("started")}
                previous = old_by_code.get(code)
                if previous is not None and not region.get("started"):
                    row["level"] = previous.get("level")
                    row["legacy_level"] = previous.get("level")
                regions.append(row)
        elif old_regions is not None:
            regions = [dict(region, legacy_level=region.get("level"))
                       for region in old_regions if isinstance(region, dict)]
        else:
            regions = []

        topics_out.append(dict(item, history=entries, regions=regions, queue=queue))

    out = dict(state)
    out.pop("processed_inbox", None)
    out["topics"] = topics_out
    return out


def recall_questions(state):
    out = state.get("recall") if isinstance(state.get("recall"), list) else []
    return [q for q in out if isinstance(q, dict) and isinstance(q.get("id"), str) and isinstance(q.get("q"), str)]


def _record_best(out, task, *times):
    when = max((t for t in times if t is not None), default=None)
    if when is not None and (task not in out or when > out[task]):
        out[task] = when


def _recall_passed_at(grades, entries):
    by_id = {e["id"]: e for e in entries or [] if isinstance(e, dict) and isinstance(e.get("id"), str)}
    out = {}
    for grade in mastery.kept_grades(grades):
        if grade.get("passed") is not True or not isinstance(grade.get("task"), str):
            continue
        attempt = by_id.get(grade.get("attempt")) if isinstance(grade.get("attempt"), str) else None
        _record_best(
            out,
            grade["task"],
            activity.local_dt(grade.get("answered") or ""),
            activity.local_dt(grade.get("ts") or ""),
            activity.local_dt((attempt or {}).get("ts") or ""),
        )
    for grade in grades or []:
        if not isinstance(grade, dict):
            continue
        kind = grade.get("type")
        if kind == "legacy":
            entry = grade.get("entry")
            if isinstance(entry, dict) and entry.get("evidence"):
                attempt = by_id.get(entry.get("inbox")) if isinstance(entry.get("inbox"), str) else None
                task = (attempt or {}).get("task") or entry.get("task")
                if isinstance(task, str):
                    _record_best(
                        out,
                        task,
                        activity.local_dt((attempt or {}).get("ts") or ""),
                        activity.local_dt(entry.get("date") or ""),
                    )
        elif kind == "ack" and grade.get("legacy") is True:
            attempt = by_id.get(grade.get("attempt")) if isinstance(grade.get("attempt"), str) else None
            if attempt and isinstance(attempt.get("task"), str):
                _record_best(out, attempt["task"], activity.local_dt(attempt.get("ts") or ""))
    return out


def _done_tasks(state, grades):
    done = {x.get("id") for t in state.get("topics") or [] if isinstance(t, dict)
            for x in t.get("queue") or []
            if isinstance(x, dict) and x.get("status") == "done" and isinstance(x.get("id"), str)}
    latest = {}
    grade_tasks = set()
    for grade in mastery.kept_grades(grades):
        tid, task = grade.get("topic"), grade.get("task")
        if isinstance(task, str):
            grade_tasks.add((tid, task))
            prev = latest.get((tid, task))
            if prev is None or _when(grade) >= _when(prev):
                latest[(tid, task)] = grade
    for (_, task), grade in latest.items():
        if grade.get("passed") is True:
            done.add(task)
    for grade in grades or []:
        if isinstance(grade, dict) and grade.get("type") == "legacy_topic":
            tid = grade.get("topic")
            for task in grade.get("done") or []:
                if isinstance(task, str) and (tid, task) not in grade_tasks:
                    done.add(task)
    return done


def _recall_due(q, done, passed, now, due_skill=False, key_task=None):
    source = q.get("from") if isinstance(q.get("from"), str) else key_task
    if source not in done:
        return False
    if due_skill:
        return True
    when = passed.get(q.get("from")) or activity.local_dt(q.get("added") or "")
    return when is None or now - when >= timedelta(days=RECALL_MIN_AGE_DAYS)


def _recall_skill(q, state, content_map):
    key = q.get("key")
    if not isinstance(key, str):
        return None, None
    task, _, number = key.rpartition("#")
    if not task or not number.isdigit():
        return None, None
    n = int(number)
    for item in state.get("topics") or []:
        if not isinstance(item, dict):
            continue
        tasks = {t.get("id") for t in item.get("queue") or [] if isinstance(t, dict)}
        if task not in tasks:
            continue
        for tid in (item.get("id"), item.get("path")):
            if not isinstance(tid, str):
                continue
            tc = content_map.get(tid)
            if tc is None:
                continue
            for section in tc.keys.get(task) or []:
                if section.n == n:
                    return tid, section.skill
        return None, None
    return None, None


def parse_auto_recall_id(rid):
    if not isinstance(rid, str) or not rid.startswith("auto:"):
        return None, None
    rest = rid[len("auto:"):]
    task, sep, number = rest.rpartition("#")
    if not sep or not task or "#" in task or not number.isdigit():
        return None, None
    n = int(number)
    if n < 1:
        return None, None
    return task, n


def _auto_section(task_id, n, state, content_map):
    for item in state.get("topics") or []:
        if not isinstance(item, dict):
            continue
        tasks = {t.get("id") for t in item.get("queue") or [] if isinstance(t, dict)}
        if task_id not in tasks:
            continue
        for tid in (item.get("id"), item.get("path")):
            if not isinstance(tid, str):
                continue
            tc = content_map.get(tid)
            if tc is None:
                continue
            for section in tc.keys.get(task_id) or []:
                if section.n == n:
                    return tid, section
    return None, None


def _recall_id_skill(rid, state, content_map, manual_by_id):
    task_id, n = parse_auto_recall_id(rid)
    if task_id is not None:
        tid, section = _auto_section(task_id, n, state, content_map)
        if tid is not None and section is not None and section.skill is not None:
            return tid, section.skill
        return None, None
    q = manual_by_id.get(rid)
    if q is None:
        return None, None
    return _recall_skill(q, state, content_map)


def _recall_id_section(rid, state, content_map, manual_by_id):
    task_id, n = parse_auto_recall_id(rid)
    if task_id is not None:
        tid, _ = _auto_section(task_id, n, state, content_map)
        return (tid, task_id, n) if tid is not None else (None, None, None)
    q = manual_by_id.get(rid)
    if q is None:
        return None, None, None
    key = q.get("key") if isinstance(q.get("key"), str) else ""
    task, _, number = key.rpartition("#")
    if not task or not number.isdigit():
        return None, None, None
    tid, _ = _recall_skill(q, state, content_map)
    if tid is None:
        return None, None, None
    return tid, task, int(number)


def _section_last_seen(topic_id, task_id, n, grades, entries, withdrawn, resolver):
    best = 0.0
    key = "%s#%d" % (task_id, n)
    for grade in mastery.kept_grades(grades, topic_id):
        if any(isinstance(q, dict) and q.get("q") == key for q in grade.get("questions") or []):
            best = max(best, _when(grade))
    for e in entries:
        if not isinstance(e, dict) or e.get("kind") != "recall" or e.get("id") in withdrawn:
            continue
        for rid in e.get("recall") or []:
            rt, rtask, rn = resolver(rid)
            if rt == topic_id and rtask == task_id and rn == n:
                best = max(best, _when(e))
                break
    return best


def _manual_source_ready(q, topic_id, done, grades):
    key = q.get("key") if isinstance(q.get("key"), str) else ""
    key_task = key.rpartition("#")[0] if "#" in key else None
    source = q.get("from") if isinstance(q.get("from"), str) else None
    if source is not None and source in done:
        return True
    if key_task is not None and key_task in done:
        return True
    tasks = {t for t in (source, key_task) if t}
    for grade in mastery.kept_grades(grades, topic_id):
        if grade.get("task") in tasks:
            return True
    return False


def _auto_question_text(task, section_n):
    text = None
    calculator = False
    if isinstance(task, dict):
        submit = task.get("submit")
        fields = submit.get("fields") if isinstance(submit, dict) else None
        if isinstance(fields, list) and 1 <= section_n <= len(fields):
            value = fields[section_n - 1]
            if isinstance(value, str) and value.strip():
                text = re.sub(r"^\d+\.\s+", "", value.strip())
                calculator = task.get("calculator") is True
    if text is None:
        return None, None
    return text[:1000], bool(calculator)


def _has_kept_grade(grades, topic, task):
    return _latest_grade(grades, topic, task) is not None


_RecallContext = namedtuple(
    "_RecallContext",
    "state entries grades now sent withdrawn asked passed done manual manual_by_id "
    "asked_today_ids remaining last comeback projection content_map vault",
)


def _withdrawn_entries(entries):
    return {e.get("ref") for e in entries
            if isinstance(e, dict) and e.get("kind") == "withdraw"}


def _recall_sends(entries, withdrawn):
    return [e for e in entries
            if isinstance(e, dict) and e.get("kind") == "recall"
            and e.get("id") not in withdrawn]


def _asked_history(sent):
    asked = {}
    for e in sent:
        for qid in e.get("recall") or []:
            asked[qid] = max(asked.get(qid, ""), e.get("ts") or "")
    return asked


def _before_today(items, now, today):
    return [x for x in items
            if (activity.local_dt(x.get("ts") or x.get("started") or "") or now).date() < today]


def _asked_today_ids(sent, now, today):
    ids = set()
    for e in sent:
        if (activity.local_dt(e.get("ts") or "") or now).date() == today:
            ids.update(e.get("recall") or [])
    return ids


def _sent_today(sent, now, today):
    return any((activity.local_dt(e.get("ts") or "") or now).date() == today for e in sent)


def _manual_item(q):
    return dict({k: q.get(k) for k in ("id", "q", "from")},
                **({"calculator": True} if q.get("calculator") is True else {}))


def _recall_context(state, entries, blocks, grades, now):
    today = now.date()
    withdrawn = _withdrawn_entries(entries)
    sent = _recall_sends(entries, withdrawn)
    asked = _asked_history(sent)
    last = activity.last_activity(_before_today(blocks, now, today),
                                  _before_today(entries, now, today))
    comeback = activity.away_step(last, now) is not None
    done = _done_tasks(state, grades)
    passed = _recall_passed_at(grades, entries)
    manual = recall_questions(state)
    manual_by_id = {q["id"]: q for q in manual}
    asked_today = _asked_today_ids(sent, now, today)
    return _RecallContext(
        state=state, entries=entries, grades=grades, now=now, sent=sent,
        withdrawn=withdrawn, asked=asked, passed=passed, done=done,
        manual=manual, manual_by_id=manual_by_id, asked_today_ids=asked_today,
        remaining=max(0, RECALL_PICK - len(asked_today)), last=last,
        comeback=comeback, projection=None, content_map=None, vault=None,
    )


def _pick_manual_only(ctx, comeback):
    questions = [q for q in ctx.manual
                 if q["id"] not in ctx.asked_today_ids
                 and _recall_due(q, ctx.done, ctx.passed, ctx.now)]
    if comeback:
        questions.sort(key=lambda q: ctx.passed[q["from"]].timestamp()
                       if q.get("from") in ctx.passed else 0, reverse=True)
    else:
        questions.sort(key=lambda q: ctx.asked.get(q["id"], ""))
    return [_manual_item(q) for q in questions[:ctx.remaining]], []


def _due_map(projection):
    return {(row["topic"], row["skill"]): (row["due"], index)
            for index, row in enumerate(projection.get("recall_due") or [])
            if isinstance(row, dict)}


def _topics_by_id(state):
    return {t.get("id"): t for t in state.get("topics") or []
            if isinstance(t, dict) and isinstance(t.get("id"), str)}


def _queue_tasks(topics_by_id):
    tasks = {}
    for topic in topics_by_id.values():
        for task in topic.get("queue") or []:
            if isinstance(task, dict) and isinstance(task.get("id"), str):
                tasks.setdefault(task["id"], task)
    return tasks


def _manual_candidates_by_skill(manual, resolved):
    grouped = {}
    for q in manual:
        pair = resolved.get(q["id"])
        if pair is not None and pair[0] is not None and pair[1] is not None:
            grouped.setdefault(pair, []).append(q)
    return grouped


def _manual_skill_candidates(ctx, tid, sid, manual_candidates, resolver):
    candidates = []
    covered = set()
    for q in manual_candidates.get((tid, sid), []):
        if not _manual_source_ready(q, tid, ctx.done, ctx.grades):
            continue
        key = q.get("key") if isinstance(q.get("key"), str) else ""
        task_id = key.rpartition("#")[0] if "#" in key else None
        number = key.rpartition("#")[2] if "#" in key else ""
        n = int(number) if number.isdigit() else None
        last_seen = _section_last_seen(tid, task_id, n, ctx.grades, ctx.entries,
                                       ctx.withdrawn, resolver) \
            if task_id is not None and n is not None else 0.0
        candidates.append((last_seen, 0, q["id"], q))
        if "#" in key:
            covered.add(key)
    return candidates, covered


def _auto_skill_candidates(ctx, tid, sid, covered, topics_by_id, queue_tasks, resolver):
    candidates = []
    topic_item = topics_by_id.get(tid) or {}
    queue_ids = {t.get("id") for t in topic_item.get("queue") or []
                 if isinstance(t, dict) and isinstance(t.get("id"), str)}
    for task_id, sections in (ctx.content_map[tid].keys or {}).items():
        if task_id not in queue_ids:
            continue
        if task_id not in ctx.done and not _has_kept_grade(ctx.grades, tid, task_id):
            continue
        task = queue_tasks.get(task_id) or {}
        for section in sections:
            if section.skill != sid or len(section.points) < 1:
                continue
            auto_key = "%s#%d" % (task_id, section.n)
            if auto_key in covered:
                continue
            text, calc = _auto_question_text(task, section.n)
            if text is None:
                continue
            auto_id = "auto:%s" % auto_key
            last_seen = _section_last_seen(tid, task_id, section.n, ctx.grades,
                                           ctx.entries, ctx.withdrawn, resolver)
            candidates.append((last_seen, 1, auto_id,
                               {"id": auto_id, "q": text, "from": task_id,
                                "auto": True, "calculator": calc}))
    return candidates


def _missing_skill(tid, sid, due, tc):
    name = sid
    if tc is not None and tc.graph is not None:
        for skill in tc.graph.skills:
            if skill.id == sid:
                name = skill.name
                break
    return {"topic": tid, "skill": sid, "name": name, "due": due}


def _due_skill_pick(ctx, tid, sid, due, asked_today_skills, manual_candidates,
                    topics_by_id, queue_tasks, resolver):
    if (tid, sid) in asked_today_skills:
        return None, None
    candidates, covered = _manual_skill_candidates(ctx, tid, sid, manual_candidates, resolver)
    tc = ctx.content_map.get(tid)
    if tc is not None:
        candidates.extend(_auto_skill_candidates(ctx, tid, sid, covered, topics_by_id,
                                                 queue_tasks, resolver))
    if not candidates:
        return None, _missing_skill(tid, sid, due, tc)
    candidates.sort(key=lambda c: (c[0], c[1], c[2]))
    chosen = candidates[0]
    if chosen[1] == 0:
        item = _manual_item(chosen[3])
        item["skill"] = sid
        item["due"] = due
        return item, None
    auto = chosen[3]
    item = {"id": auto["id"], "q": auto["q"], "from": auto["from"], "topic": tid,
            "skill": sid, "due": due, "auto": True}
    if auto["calculator"] is True:
        item["calculator"] = True
    return item, None


def _manual_extras(ctx, resolved, due_skill_pairs, asked_today_skills):
    extra = []
    for q in ctx.manual:
        if q["id"] in ctx.asked_today_ids:
            continue
        pair = resolved.get(q["id"])
        if pair is None or pair[0] is None:
            continue
        if pair[1] is not None and pair in due_skill_pairs:
            continue
        if pair[1] is not None and pair in asked_today_skills:
            continue
        if not _recall_due(q, ctx.done, ctx.passed, ctx.now):
            continue
        item = _manual_item(q)
        if pair[1] is not None:
            item["skill"] = pair[1]
        extra.append(item)
    return extra


def _cap_and_order(ctx, comeback, due_picks, manual_extra):
    if comeback:
        combined = due_picks + manual_extra
        combined.sort(key=lambda item: (
            -(ctx.passed[item["from"]].timestamp() if item.get("from") in ctx.passed else 0),
            item["id"],
        ))
        return combined[:ctx.remaining]
    manual_extra.sort(key=lambda item: ctx.asked.get(item["id"], ""))
    return (due_picks + manual_extra)[:ctx.remaining]


def _unproven_pairs(projection):
    pairs = []
    for tid, topic in (projection.get("topics") or {}).items():
        if not isinstance(topic, dict):
            continue
        for sid in topic.get("unproven") or []:
            if isinstance(sid, str):
                pairs.append((tid, sid))
    return pairs


def _unproven_picks(ctx, skipped_pairs, asked_today_skills, manual_candidates,
                    topics_by_id, queue_tasks, resolver):
    picks = []
    missing = []
    due = ctx.now.date().isoformat()
    for tid, sid in _unproven_pairs(ctx.projection):
        if (tid, sid) in skipped_pairs:
            continue
        item, gap = _due_skill_pick(ctx, tid, sid, due, asked_today_skills,
                                    manual_candidates, topics_by_id, queue_tasks, resolver)
        if item is None and gap is None:
            continue
        if gap is not None:
            missing.append(gap)
        else:
            picks.append(item)
    return picks, missing


def _pick_with_skills(ctx, comeback):
    resolved = {}
    asked_today_skills = set()
    for q in ctx.manual:
        resolved[q["id"]] = _recall_skill(q, ctx.state, ctx.content_map)
    for rid in ctx.asked_today_ids:
        pair = _recall_id_skill(rid, ctx.state, ctx.content_map, ctx.manual_by_id)
        if pair[0] is not None and pair[1] is not None:
            asked_today_skills.add(pair)

    due_map = _due_map(ctx.projection)
    topics_by_id = _topics_by_id(ctx.state)
    queue_tasks = _queue_tasks(topics_by_id)
    manual_candidates = _manual_candidates_by_skill(ctx.manual, resolved)
    resolver = lambda rid: _recall_id_section(rid, ctx.state, ctx.content_map, ctx.manual_by_id)

    due_picks = []
    missing = []
    for (tid, sid), (due, index) in due_map.items():
        item, gap = _due_skill_pick(ctx, tid, sid, due, asked_today_skills,
                                    manual_candidates, topics_by_id, queue_tasks, resolver)
        if item is None and gap is None:
            continue
        if gap is not None:
            missing.append(gap)
        else:
            due_picks.append((due, index, item))
    due_picks.sort(key=lambda row: (row[0], row[1]))
    due_picks = [row[2] for row in due_picks]

    unproven_picks, unproven_missing = _unproven_picks(
        ctx, set(due_map.keys()), asked_today_skills, manual_candidates,
        topics_by_id, queue_tasks, resolver)
    missing.extend(unproven_missing)

    covered_pairs = set(due_map.keys()) | set(_unproven_pairs(ctx.projection))
    manual_extra = _manual_extras(ctx, resolved, covered_pairs, asked_today_skills)
    return _cap_and_order(ctx, comeback, due_picks + unproven_picks, manual_extra), missing


def pick_recall(state, entries, blocks, grades, now, projection=None, content_map=None, vault=None):
    entries = entries or []
    blocks = blocks or []
    ctx = _recall_context(state, entries, blocks, grades, now)
    ctx = ctx._replace(projection=projection, content_map=content_map, vault=vault)
    if not isinstance(projection, dict) or content_map is None:
        picked, missing = _pick_manual_only(ctx, ctx.comeback)
    else:
        picked, missing = _pick_with_skills(ctx, ctx.comeback)
    today = now.date()
    return {
        "questions": picked,
        "comeback": ctx.comeback,
        "days_away": (today - ctx.last.date()).days if ctx.last else None,
        "sent_today": _sent_today(ctx.sent, now, today),
        "missing": missing,
    }


def calibration(inbox, grades):
    entries = inbox or []
    graded, asked = {}, set()
    for grade in grades or []:
        if not isinstance(grade, dict) or grade.get("type") != "legacy":
            continue
        entry = grade.get("entry")
        if isinstance(entry, dict) and isinstance(entry.get("inbox"), str):
            aid = entry["inbox"]
            graded[aid] = bool(entry.get("evidence"))
            if isinstance(entry.get("follow_up"), dict) and not entry.get("evidence"):
                asked.add(aid)
    for grade in mastery.kept_grades(grades):
        aid = grade.get("attempt")
        if isinstance(aid, str):
            graded[aid] = grade.get("passed") is True
            if isinstance(grade.get("follow_up"), dict) and not graded[aid]:
                asked.add(aid)
            else:
                asked.discard(aid)
    withdrawn = {e.get("ref") for e in entries if isinstance(e, dict) and e.get("kind") == "withdraw"}
    for e in entries:
        if isinstance(e, dict) and e.get("kind") == "follow-up" and e.get("ref") in asked \
                and e.get("id") in graded and e.get("id") not in withdrawn:
            graded[e["ref"]] = graded[e["ref"]] or graded[e["id"]]
            asked.discard(e["ref"])
    for ref in asked:
        if not graded.get(ref):
            graded.pop(ref, None)
    out = {c: {"n": 0, "passed": 0} for c in CONFIDENCE}
    for e in entries:
        if not isinstance(e, dict):
            continue
        c = e.get("confidence")
        if c in out and e.get("id") in graded:
            out[c]["n"] += 1
            out[c]["passed"] += int(graded[e["id"]])
    out["rated"] = sum(out[c]["n"] for c in CONFIDENCE)
    return out
