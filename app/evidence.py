import hashlib
import json
import os
import threading
import time
import uuid

import content
import files
import mastery
import progress

INGEST_LOCK = threading.Lock()
LOCK_WAIT = 5.0
FORBIDDEN = ("outcome", "passed", "skill", "level")
GRADABLE = ("answers", "done", "recall", "follow-up")
NEVER_GRADED = ("dispute", "skip", "withdraw", "profile-note", "profile-dispute")
HONOR_TASK_KINDS = ("probe", "checkpoint")


class LockTimeout(Exception):
    pass


class GradesLock:
    def __init__(self, vault, wait=LOCK_WAIT):
        self.path = os.path.join(vault, "_system", ".grades.lock")
        self.wait = wait
        self.fd = None

    def _lock(self):
        if os.name == "nt":
            import msvcrt
            msvcrt.locking(self.fd, msvcrt.LK_NBLCK, 1)
        else:
            import fcntl
            fcntl.flock(self.fd, fcntl.LOCK_EX | fcntl.LOCK_NB)

    def _unlock(self):
        if os.name == "nt":
            import msvcrt
            os.lseek(self.fd, 0, os.SEEK_SET)
            msvcrt.locking(self.fd, msvcrt.LK_UNLCK, 1)
        else:
            import fcntl
            fcntl.flock(self.fd, fcntl.LOCK_UN)

    def __enter__(self):
        self.fd = os.open(self.path, os.O_RDWR | os.O_CREAT, 0o644)
        deadline = time.monotonic() + self.wait
        while True:
            try:
                self._lock()
                return self
            except OSError:
                if time.monotonic() >= deadline:
                    os.close(self.fd)
                    self.fd = None
                    raise LockTimeout()
                time.sleep(0.05)

    def __exit__(self, *exc):
        if self.fd is not None:
            try:
                self._unlock()
            finally:
                os.close(self.fd)
                self.fd = None
        return False


def grades_lock(vault, wait=LOCK_WAIT):
    return GradesLock(vault, wait)


def _already_handled(grades, attempt):
    for grade in grades or []:
        if not isinstance(grade, dict):
            continue
        if grade.get("type") == "ack" and grade.get("attempt") == attempt:
            return True
        if grade.get("type") == "legacy":
            entry = grade.get("entry")
            if isinstance(entry, dict) and entry.get("inbox") == attempt:
                return True
    return False


def question_change(before, after):
    if before.get("outcome") != "met" and after.get("outcome") == "met":
        return 1
    if before.get("outcome") == "met" and after.get("outcome") != "met":
        return -1
    old_points = before.get("points") if isinstance(before.get("points"), dict) else {}
    new_points = after.get("points") if isinstance(after.get("points"), dict) else {}
    met_before = sum(1 for value in old_points.values() if value is True)
    met_after = sum(1 for value in new_points.values() if value is True)
    if met_after > met_before:
        return 1
    if met_after < met_before:
        return -1
    old_errors = before.get("errors") if isinstance(before.get("errors"), list) else []
    new_errors = after.get("errors") if isinstance(after.get("errors"), list) else []
    if len(new_errors) < len(old_errors):
        return 1
    if len(new_errors) > len(old_errors):
        return -1
    return 0


def improved(before, after):
    return question_change(before, after) > 0


def _forbidden(value, reasons):
    if isinstance(value, dict):
        for key, item in value.items():
            if key in FORBIDDEN:
                reasons.append("%s is not allowed in a grade request" % key)
            _forbidden(item, reasons)
    elif isinstance(value, list):
        for item in value:
            _forbidden(item, reasons)


def _is_text(value, length=None):
    if not isinstance(value, str):
        return False
    if length is not None and not 1 <= len(value) <= length:
        return False
    return True


def _grader(value):
    if not isinstance(value, dict):
        return ["missing or invalid grader"]
    reasons = []
    for key in ("agent", "model", "session"):
        if not isinstance(value.get(key), str) or not value.get(key):
            reasons.append("grader.%s must be a non-empty string" % key)
    return reasons


def _when(grade):
    for field in ("answered", "ts"):
        try:
            return mastery.parse_iso(grade.get(field)).timestamp()
        except (TypeError, ValueError):
            continue
    return 0.0


def _latest_grade(lines):
    if not lines:
        return None
    return max(enumerate(lines), key=lambda pair: (_when(pair[1]), pair[0]))[1]


def _attempt_grades(grades, attempt):
    return [g for g in grades or []
            if isinstance(g, dict) and g.get("type") == "grade" and g.get("attempt") == attempt]


def _recall_entries(state, topic):
    found = []
    for entry in state.get("recall") or []:
        if isinstance(entry, dict):
            found.append(entry)
    for item in state.get("topics") or []:
        if isinstance(item, dict) and item.get("id") == topic:
            for entry in item.get("recall") or []:
                if isinstance(entry, dict):
                    found.append(entry)
    return found


def _split_key(key):
    if not isinstance(key, str) or "#" not in key:
        return None, None
    task, _, number = key.rpartition("#")
    try:
        return task, int(number)
    except ValueError:
        return None, None


def _section(sections, n):
    for section in sections or []:
        if section.n == n:
            return section
    return None


def _check_points(points, section, label, reasons):
    if not isinstance(points, dict):
        reasons.append("%s: points must be an object" % label)
        return
    required = list(section.points) if section is not None else None
    if required is not None and sorted(points) != sorted(required):
        reasons.append("%s: point ids must be %s" % (label, ", ".join(required) or "(none)"))
    for point, value in points.items():
        if type(value) is not bool:
            reasons.append("%s: point %s must be true or false" % (label, point))


def _check_errors(errors, label, reasons):
    if not isinstance(errors, list) or not all(isinstance(e, str) for e in errors):
        reasons.append("%s: errors must be a list of strings" % label)
        return False
    return True


def _section_question(item, section, qid, label, reasons):
    points = item.get("points")
    errors = item.get("errors")
    unsure = item.get("unsure", False)
    _check_points(points, section, label, reasons)
    if not _check_errors(errors, label, reasons):
        errors = []
    if not isinstance(unsure, bool):
        reasons.append("%s: unsure must be true or false" % label)
        unsure = False
    if not isinstance(points, dict):
        points = {}
    if unsure:
        outcome = "unsure"
    elif all(points.values()) and not errors:
        outcome = "met"
    else:
        outcome = "missed"
    stored = {"q": qid, "skill": section.skill if section is not None else None,
              "points": points, "errors": errors, "outcome": outcome}
    missing = item.get("missing")
    if isinstance(missing, dict):
        stored["missing"] = {pid: text[:140] for pid, text in missing.items()
                             if isinstance(pid, str) and isinstance(text, str)
                             and points.get(pid) is False}
    answer_hash = item.get("answer_hash")
    if isinstance(answer_hash, str) and answer_hash:
        stored["answer_hash"] = answer_hash
    return stored


def _answer_questions(questions, task, sections, reasons):
    keyed = {section.n: section for section in sections}
    if not isinstance(questions, list) or not questions:
        reasons.append("questions must be a non-empty list")
        return [], {}
    seen = set()
    stored = []
    raw = {}
    for index, item in enumerate(questions):
        if not isinstance(item, dict):
            reasons.append("question %d must be an object" % (index + 1))
            continue
        extra = set(item) - {"n", "points", "errors", "unsure", "missing", "answer_hash"}
        if extra:
            reasons.append("question %d has unexpected fields: %s" % (index + 1, ", ".join(sorted(extra))))
        n = item.get("n")
        if type(n) is not int:
            reasons.append("question %d: n must be a section number" % (index + 1))
            continue
        label = "question %d" % n
        section = keyed.get(n)
        if section is None:
            reasons.append("%s is not a section of %s.md" % (label, task))
        elif n in seen:
            reasons.append("%s appears more than once" % label)
        seen.add(n)
        raw[n] = item
        stored.append(_section_question(item, section, "%s#%d" % (task, n), label, reasons))
    if seen != set(keyed):
        missing = sorted(set(keyed) - seen)
        if missing:
            reasons.append("%s.md is missing sections: %s" % (task, ", ".join(str(n) for n in missing)))
    return stored, raw


def _recall_questions(questions, entry, tc, state, reasons):
    wanted = entry.get("recall")
    if not isinstance(wanted, list) or not all(isinstance(x, str) for x in wanted):
        reasons.append("the recall attempt has no recall list")
        return []
    if not isinstance(questions, list) or not questions:
        reasons.append("questions must be a non-empty list")
        return []
    known = {q.get("id"): q for q in _recall_entries(state, entry.get("topic"))}
    seen = set()
    stored = []
    for index, item in enumerate(questions):
        if not isinstance(item, dict):
            reasons.append("question %d must be an object" % (index + 1))
            continue
        extra = set(item) - {"recall", "points", "errors", "unsure", "missing"}
        if extra:
            reasons.append("question %d has unexpected fields: %s" % (index + 1, ", ".join(sorted(extra))))
        rid = item.get("recall")
        if not isinstance(rid, str):
            reasons.append("question %d: recall must be a question id" % (index + 1))
            continue
        if rid in seen:
            reasons.append("recall question %s appears more than once" % rid)
        seen.add(rid)
        if rid not in wanted:
            reasons.append("recall question %s is not in this attempt" % rid)
            continue
        auto_task, auto_n = progress.parse_auto_recall_id(rid)
        if auto_task is not None:
            section = _section(tc.keys.get(auto_task), auto_n)
            if section is None:
                reasons.append("recall question %s points to a missing key section %s#%d" % (rid, auto_task, auto_n))
                continue
            if section.skill is None:
                reasons.append("recall question %s names a section with no skill" % rid)
                continue
            if not section.points:
                reasons.append("recall question %s names a section with no required points" % rid)
                continue
            stored.append(_section_question(item, section, "%s#%d" % (auto_task, auto_n),
                                            "recall question %s" % rid, reasons))
            stored[-1]["recall"] = rid
            continue
        source = known.get(rid)
        if source is None:
            reasons.append("recall question %s is not in state.json" % rid)
            continue
        task, n = _split_key(source.get("key"))
        if task is None:
            reasons.append("recall question %s has no key <task>#<n>" % rid)
            continue
        section = _section(tc.keys.get(task), n)
        if section is None:
            reasons.append("recall question %s points to a missing key section %s#%d" % (rid, task, n))
        stored.append(_section_question(item, section, source["key"], "recall question %s" % rid, reasons))
        stored[-1]["recall"] = rid
    if seen != set(wanted):
        missing = sorted(set(wanted) - seen)
        if missing:
            reasons.append("recall questions not answered: %s" % ", ".join(missing))
    return stored


def _follow_up_questions(questions, entry, tc, grades, reasons):
    if not isinstance(questions, list) or len(questions) != 1:
        reasons.append("a follow-up reply has exactly one question")
        return [], None, False
    item = questions[0]
    if not isinstance(item, dict):
        reasons.append("question 1 must be an object")
        return [], None, False
    extra = set(item) - {"n", "points", "errors", "unsure", "missing"}
    if extra:
        reasons.append("question 1 has unexpected fields: %s" % ", ".join(sorted(extra)))
    ref = entry.get("ref")
    if not isinstance(ref, str):
        reasons.append("the follow-up reply has no original attempt")
        return [], None, False
    original = _latest_grade(_attempt_grades(grades, ref))
    if original is None:
        reasons.append("the original attempt %s has no grade" % ref)
        return [], None, False
    asked = original.get("follow_up")
    if not isinstance(asked, dict) or not isinstance(asked.get("q"), str):
        reasons.append("the original grade %s asked no follow-up" % original.get("id"))
        return [], None, False
    task, n = _split_key(asked["q"])
    if task is None:
        reasons.append("the original grade's follow_up has no key")
        return [], None, False
    if item.get("n") != n:
        reasons.append("question 1 must be section %d" % n)
    section = _section(tc.keys.get(task), n)
    if section is None:
        reasons.append("%s.md has no section %d" % (task, n))
    question = _section_question(item, section, asked["q"], "question 1", reasons)
    others = [q for q in original.get("questions") or []
              if isinstance(q, dict) and q.get("q") != asked.get("q")]
    passed = question.get("outcome") == "met" and all(q.get("outcome") == "met" for q in others)
    return [question], original.get("id"), passed


def _task_kind(state, topic, task):
    for item in (state or {}).get("topics") or []:
        if isinstance(item, dict) and item.get("id") == topic:
            for queued in item.get("queue") or []:
                if isinstance(queued, dict) and queued.get("id") == task:
                    return queued.get("kind")
    return None


def _effective_honor(entry, state, topic, task, kind, grades):
    if kind == "recall":
        return True
    if kind == "follow-up":
        ref = entry.get("ref")
        original = _latest_grade(_attempt_grades(grades, ref)) if isinstance(ref, str) else None
        if original is not None and "honor" in original:
            return original.get("honor") is not False
        return True
    if _task_kind(state, topic, task) in HONOR_TASK_KINDS:
        return entry.get("honor") is True
    return True


def _ack_event(request, filename, request_sha, attempt, now):
    return {"type": "ack", "id": "a-" + uuid.uuid4().hex[:10], "ts": now.isoformat(timespec="seconds"),
            "request": filename, "request_sha": request_sha, "attempt": attempt,
            "grader": request["grader"]}


def _is_ack(request):
    return request.get("ack") is True


def _request_reasons(request, filename):
    reasons = []
    attempt = request.get("attempt")
    if not _is_text(attempt) or not attempt:
        reasons.append("missing or invalid attempt")
    reasons.extend(_grader(request.get("grader")))
    _forbidden(request, reasons)
    if _is_ack(request):
        _ack_extra_reasons(request, reasons)
    else:
        if "ack" in request:
            reasons.append("ack must be true")
        _body_reasons(request, reasons)
    _filename_reasons(attempt, request, filename, reasons)
    return reasons


def _ack_extra_reasons(request, reasons):
    if set(request) - {"attempt", "grader", "ack"}:
        reasons.append("an ack carries only attempt, grader and ack")


def _body_reasons(request, reasons):
    if not _is_text(request.get("title"), 200):
        reasons.append("title must be a string of 1-200 characters")
    if not isinstance(request.get("detail"), str):
        reasons.append("detail must be a string")
    teach = request.get("teach")
    if teach is not None and not (_is_text(teach, 1500) and teach.strip()):
        reasons.append("teach must be a string of 1-1500 characters, or null")
    if "questions" not in request:
        reasons.append("missing required field questions")
    if request.get("record") is not None and not isinstance(request.get("record"), str):
        reasons.append("record must be a string")
    if request.get("regrade_of") is not None and not isinstance(request.get("regrade_of"), str):
        reasons.append("regrade_of must be a grade id")
    if request.get("follow_up") is not None and not isinstance(request.get("follow_up"), dict):
        reasons.append("follow_up must be an object")
    reused = request.get("reused_questions")
    if reused is not None and (
            not isinstance(reused, dict)
            or not all(isinstance(key, str) and isinstance(value, str) and value
                       for key, value in reused.items())):
        reasons.append("reused_questions must map question ids to grade ids")


def _filename_reasons(attempt, request, filename, reasons):
    if not isinstance(attempt, str):
        return
    regrade = request.get("regrade_of")
    expected = attempt + (".regrade.json" if isinstance(regrade, str) else ".json")
    if filename != expected:
        reasons.append("the file name must be %s" % expected)


def _inbox_entry(inbox, attempt):
    return next((e for e in inbox or []
                 if isinstance(e, dict) and e.get("id") == attempt), None)


def _entry_stage(request, entry, filename, request_sha, attempt, now, inbox, grades):
    if any(e.get("kind") == "withdraw" and e.get("ref") == attempt for e in inbox or []):
        return ["attempt %s was withdrawn" % attempt], None
    if _already_handled(grades, attempt):
        label = "already acknowledged" if _is_ack(request) else "already graded"
        return ["attempt %s was %s" % (attempt, label)], None
    kind = entry.get("kind")
    if kind in NEVER_GRADED:
        return ["a %s entry is never graded" % kind], None
    special = kind == "note" or entry.get("task") == "first-try"
    if special and not _is_ack(request):
        return ["a note or first-try attempt is only acknowledged with ack"], None
    if _is_ack(request):
        if not special:
            return ["ack is only for a note or first-try attempt"], None
        return [], _ack_event(request, filename, request_sha, attempt, now)
    if kind not in GRADABLE:
        return ["a %s attempt is never graded" % kind], None
    return [], None


def _grade_progress_reasons(request, lines, inbox, grades):
    if isinstance(request.get("regrade_of"), str):
        return _regrade_reasons(request, lines, inbox, grades)
    if lines:
        return ["attempt %s already has a grade" % request["attempt"]]
    return []


def _regrade_reasons(request, lines, inbox, grades):
    regrade_of = request["regrade_of"]
    latest = _latest_grade(lines)
    if latest is None or latest.get("id") != regrade_of:
        return ["regrade_of must be the latest grade of this attempt"]
    dispute = any(e.get("kind") == "dispute" and e.get("ref") == regrade_of for e in inbox or [])
    if not dispute:
        return ["no open dispute for grade %s" % regrade_of]
    answered = any(g.get("type") == "grade" and g.get("regrade_of") == regrade_of for g in grades or [])
    if answered:
        return ["the dispute for grade %s is already answered" % regrade_of]
    if request["grader"].get("session") == (latest.get("grader") or {}).get("session"):
        return ["a regrade needs a different grader session"]
    return []


def _attempt_content(entry, content_map, kind):
    topic = entry.get("topic")
    tc = content_map.get(topic) if isinstance(topic, str) else None
    if tc is None or tc.graph is None:
        return topic, tc, None, ["the attempt's topic has no graph.json"]
    task = entry.get("task")
    if not isinstance(task, str):
        return topic, tc, task, ["the attempt has no task"]
    if kind in ("answers", "done") and task not in tc.keys:
        return topic, tc, task, ["the task has no answer key"]
    return topic, tc, task, []


def _all_met(stored):
    return bool(stored) and all(q["outcome"] == "met" for q in stored)


def _met_before(grades, topic, task, basis):
    met = set()
    for grade in grades or []:
        if not isinstance(grade, dict) or grade.get("type") != "grade":
            continue
        if grade.get("topic") != topic or grade.get("task") != task:
            continue
        if grade.get("basis") not in (None, basis):
            continue
        for question in grade.get("questions") or []:
            if isinstance(question, dict) and question.get("outcome") == "met":
                met.add(question.get("q"))
    return met


def _missed_before(grades, topic, task, basis, attempt):
    missed = set()
    for grade in mastery.kept_grades(grades, topic, task):
        if grade.get("attempt") == attempt:
            continue
        if grade.get("basis") not in (None, basis):
            continue
        for question in grade.get("questions") or []:
            if not isinstance(question, dict):
                continue
            for point, value in (question.get("points") or {}).items():
                if value is False:
                    missed.add((question.get("q"), point))
            for point in question.get("missing") or {}:
                missed.add((question.get("q"), point))
    return missed


def _teach_reasons(request, kind, topic, task, stored, grades, basis):
    teach = request.get("teach")
    if isinstance(teach, str) and teach.strip():
        return []
    missed = _missed_before(grades, topic, task, basis, request.get("attempt"))
    reasons = []
    for question in stored:
        q = question.get("q")
        _, number = _split_key(q)
        label = "question %d" % number if number is not None else "question"
        for point, value in (question.get("points") or {}).items():
            if value is not False:
                continue
            if kind == "follow-up":
                reasons.append("teach is required for %s point %s: the learner already got a question on it" % (label, point))
            elif (q, point) in missed:
                reasons.append("teach is required for %s point %s: the learner missed it before against the same basis" % (label, point))
    return reasons


def _task_passed(stored, tc, task, topic, grades, basis):
    sections = ["%s#%d" % (task, section.n) for section in tc.keys.get(task) or []]
    met = _met_before(grades, topic, task, basis)
    met.update(q.get("q") for q in stored if q.get("outcome") == "met")
    return bool(sections) and all(section in met for section in sections)


def _read_questions(kind, questions, entry, tc, task, state, grades, reasons, basis=None):
    if kind == "answers":
        stored, raw = _answer_questions(questions, task, tc.keys[task], reasons)
        return stored, raw, _task_passed(stored, tc, task, entry.get("topic"), grades, basis), None
    if kind == "done":
        stored, raw = _answer_questions(questions, task, tc.keys[task], reasons)
        return stored, raw, _all_met(stored), None
    if kind == "recall":
        stored = _recall_questions(questions, entry, tc, state, reasons)
        return stored, {}, _all_met(stored), None
    stored, follows, passed = _follow_up_questions(questions, entry, tc, grades, reasons)
    if stored and not passed:
        task_id, _ = _split_key(stored[0].get("q"))
        if task_id in tc.keys:
            passed = _task_passed(stored, tc, task_id, entry.get("topic"), grades, basis)
    return stored, {}, passed, follows


def _requested_follow_up(request, kind, raw, task, regrade_of, reasons):
    asked = request.get("follow_up")
    if asked is None:
        return None
    if kind != "answers":
        reasons.append("a follow_up is only asked on an answers attempt")
        return None
    if isinstance(regrade_of, str):
        reasons.append("a regrade cannot ask a follow_up")
        return None
    return _follow_up_checks(asked, raw, task, reasons)


def _follow_up_checks(asked, raw, task, reasons):
    if set(asked) != {"n", "point", "q"}:
        reasons.append("follow_up must be {n, point, q}")
    n = asked.get("n")
    point = asked.get("point")
    text = asked.get("q")
    if type(n) is not int:
        reasons.append("follow_up.n must be a section number")
    elif n not in raw:
        reasons.append("follow_up.n must be a question in the request")
    elif raw[n].get("unsure") is not True:
        reasons.append("follow_up.n must be a question marked unsure")
    if not isinstance(point, str):
        reasons.append("follow_up.point must be a point id")
    elif type(n) is int and n in raw and point not in (raw[n].get("points") or {}):
        reasons.append("follow_up.point must be one of the question's point ids")
    if not _is_text(text, 200):
        reasons.append("follow_up.q must be a string of 1-200 characters")
    if type(n) is int and isinstance(point, str) and _is_text(text, 200):
        return {"q": "%s#%d" % (task, n), "point": point, "text": text}
    return None


def _grade_event(request, filename, request_sha, entry, topic, task, kind,
                 state, grades, now, stored, passed, follows, follow_up):
    event = {"type": "grade", "id": "g-" + uuid.uuid4().hex[:10],
             "ts": now.isoformat(timespec="seconds"), "request": filename,
             "request_sha": request_sha, "attempt": request["attempt"],
             "answered": entry.get("ts"), "topic": topic, "task": task,
             "kind": kind,
             "honor": _effective_honor(entry, state, topic, task, kind, grades),
             "grader": request["grader"], "title": request["title"],
             "detail": request["detail"]}
    _add_optional_fields(event, request, follow_up, follows)
    event["questions"] = stored
    event["passed"] = passed
    return event


def _add_optional_fields(event, request, follow_up, follows):
    if request.get("record") is not None:
        event["record"] = request["record"]
    if follow_up is not None:
        event["follow_up"] = follow_up
    if follows is not None:
        event["follows"] = follows
    if isinstance(request.get("teach"), str):
        event["teach"] = request["teach"]
    if isinstance(request.get("regrade_of"), str):
        event["regrade_of"] = request["regrade_of"]
    if isinstance(request.get("basis"), str):
        event["basis"] = request["basis"]
    if isinstance(request.get("work"), str) and request["work"]:
        event["work"] = request["work"]
    if isinstance(request.get("reused"), str):
        event["reused"] = request["reused"]
    if isinstance(request.get("reused_questions"), dict):
        event["reused_questions"] = request["reused_questions"]


def judge(request, filename, request_sha, inbox, state, content_map, grades, now):
    if not isinstance(request, dict):
        return None, ["the request must be an object"]
    reasons = _request_reasons(request, filename)
    if reasons:
        return None, reasons
    attempt = request["attempt"]
    entry = _inbox_entry(inbox, attempt)
    if entry is None:
        return None, ["attempt %s is not in the inbox" % attempt]
    reasons, event = _entry_stage(
        request, entry, filename, request_sha, attempt, now, inbox, grades)
    if reasons:
        return None, reasons
    if event is not None:
        return event, []
    lines = _attempt_grades(grades, attempt)
    reasons = _grade_progress_reasons(request, lines, inbox, grades)
    if reasons:
        return None, reasons
    kind = entry.get("kind")
    topic, tc, task, reasons = _attempt_content(entry, content_map, kind)
    if reasons:
        return None, reasons
    reasons = []
    basis = request.get("basis") if isinstance(request.get("basis"), str) else None
    stored, raw, passed, follows = _read_questions(
        kind, request.get("questions"), entry, tc, task, state, grades, reasons, basis=basis)
    reasons.extend(_teach_reasons(request, kind, topic, task, stored, grades, basis))
    follow_up = _requested_follow_up(
        request, kind, raw, task, request.get("regrade_of"), reasons)
    if reasons:
        return None, reasons
    event = _grade_event(request, filename, request_sha, entry, topic, task, kind,
                         state, grades, now, stored, passed, follows, follow_up)
    return event, []


def _read_jsonl(path):
    entries = []
    try:
        with open(path, encoding="utf-8") as fh:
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


def _load(vault):
    try:
        with open(os.path.join(vault, "_system", "state.json"), encoding="utf-8") as fh:
            state = json.load(fh)
    except (OSError, ValueError):
        state = {}
    if not isinstance(state, dict):
        state = {}
    try:
        content_map = content.load_content(vault, state)
    except content.ContentError:
        content_map = {}
    return (state, content_map,
            _read_jsonl(os.path.join(vault, "_system", "inbox.jsonl")),
            _read_jsonl(os.path.join(vault, "_system", "grades.jsonl")))


def _grading_files(vault):
    folder = os.path.join(vault, "_system", "grading")
    try:
        names = sorted(os.listdir(folder))
    except OSError:
        return []
    return [name for name in names
            if name.endswith(".json") and os.path.isfile(os.path.join(folder, name))]


def _duplicate(grades, name, sha):
    return any(g.get("request") == name and g.get("request_sha") == sha for g in grades or [])


def _append(path, record):
    files.append_jsonl(path, record)


def _ingest(vault, now, dry):
    accepted = []
    rejected = {}
    waiting = []
    folder = os.path.join(vault, "_system", "grading")
    state, content_map, inbox, grades = _load(vault)
    grades_path = os.path.join(vault, "_system", "grades.jsonl")
    for name in _grading_files(vault):
        path = os.path.join(folder, name)
        try:
            with open(path, "rb") as fh:
                raw = fh.read()
        except OSError:
            continue
        sha = hashlib.sha1(raw).hexdigest()
        if _duplicate(grades, name, sha):
            if not dry:
                _remove(path)
            continue
        try:
            request = json.loads(raw.decode("utf-8"))
        except (ValueError, UnicodeDecodeError):
            try:
                age = now.timestamp() - os.path.getmtime(path)
            except OSError:
                age = 0
            if age < 5:
                waiting.append(name)
            else:
                rejected[name] = ["not valid JSON"]
            continue
        event, reasons = judge(request, name, sha, inbox, state, content_map, grades, now)
        if reasons:
            rejected[name] = reasons
            continue
        grades.append(event)
        accepted.append(name)
        if not dry:
            _append(grades_path, event)
            _remove(path)
    return {"accepted": accepted, "rejected": rejected, "waiting": waiting}


def ingest(vault, now, dry=False):
    with INGEST_LOCK:
        if dry:
            return _ingest(vault, now, True)
        try:
            with grades_lock(vault):
                return _ingest(vault, now, False)
        except LockTimeout:
            return {"accepted": [], "rejected": {}, "waiting": _grading_files(vault)}


def record_grade(vault, request, now, filename=None):
    if filename is None:
        if isinstance(request, dict) and isinstance(request.get("attempt"), str):
            filename = request["attempt"] + (".regrade.json" if isinstance(request.get("regrade_of"), str) else ".json")
        else:
            filename = ""
    try:
        sha = hashlib.sha1(json.dumps(request, sort_keys=True, ensure_ascii=False).encode("utf-8")).hexdigest()
    except (TypeError, ValueError):
        sha = ""
    with INGEST_LOCK:
        try:
            with grades_lock(vault):
                state, content_map, inbox, grades = _load(vault)
                event, reasons = judge(request, filename, sha, inbox, state, content_map, grades, now)
                if reasons:
                    return None, reasons
                _append(os.path.join(vault, "_system", "grades.jsonl"), event)
                return event, []
        except LockTimeout:
            return None, ["another process is writing grades; try again"]


def _handled_ids(grades):
    handled = set()
    for grade in grades or []:
        if not isinstance(grade, dict):
            continue
        kind = grade.get("type")
        if kind in ("grade", "ack") and isinstance(grade.get("attempt"), str):
            handled.add(grade["attempt"])
        elif kind == "legacy":
            entry = grade.get("entry")
            if isinstance(entry, dict) and isinstance(entry.get("inbox"), str):
                handled.add(entry["inbox"])
    return handled


def pending(inbox, grades):
    entries = inbox or []
    handled = _handled_ids(grades)
    withdrawn = {e.get("ref") for e in entries if isinstance(e, dict) and e.get("kind") == "withdraw"}
    return [e for e in entries
            if isinstance(e, dict)
            and e.get("kind") not in NEVER_GRADED
            and e.get("id") not in handled
            and e.get("id") not in withdrawn]


def follow_up_target(ref, topic, task, grades, inbox):
    entries = inbox or []
    asked = any(g.get("attempt") == ref and isinstance(g.get("follow_up"), dict)
                for g in mastery.kept_grades(grades, topic, task))
    if not asked:
        asked = any(isinstance(g, dict) and g.get("type") == "legacy"
                    and g.get("topic") in (None, topic)
                    and isinstance(g.get("entry"), dict)
                    and g["entry"].get("inbox") == ref
                    and isinstance(g["entry"].get("follow_up"), dict)
                    for g in grades or [])
    original = next((e for e in entries if isinstance(e, dict) and e.get("id") == ref), None) if isinstance(ref, str) else None
    if not asked or not original or original.get("kind") != "answers" or \
            (original.get("topic"), original.get("task")) != (topic, task):
        raise ValueError("no follow-up question was asked about that answer")
    withdrawn = {e.get("ref") for e in entries if isinstance(e, dict) and e.get("kind") == "withdraw"}
    if any(isinstance(e, dict) and e.get("kind") == "follow-up" and e.get("ref") == ref
           and e.get("id") not in withdrawn for e in entries):
        raise ValueError("that question was answered already")
    return ref


def _remove(path):
    try:
        os.remove(path)
    except OSError:
        pass
