import json
import os
import re
import time
import uuid
from datetime import datetime

import content
import evidence
import grader
import learner
import live_help
import llm

OVERSEER_DIR = "overseer"
RULES_FILE = "rules.json"
REVIEWS_FILE = "reviews.jsonl"
REVIEW_LOCK = ".review.lock"
LOCK_STALE = 30 * 60
TRIGGER = 3
TEXT_CAP = 300
OVERLAP = 6
HELD_EACH = 4
HELD_NEEDED = 2
RIGHT_IDEA_CAP = 20
RUNS = 3
RETIRE_AFTER_SEEN = 3
RETIRE_LINE = "Your tutor suggests removing a rule that didn't help. Review it"
NOTE_DIR = "engine-notes"
NOTE_GAP_DAYS = 30
NOTE_EXAMPLES = 3
TRIED_STATUSES = ("active", "dismissed", "removed")
GRADE_KINDS = ("answers", "done")
UNREADABLE_RULES = ("Your tutor rules can't be read, so none are in use. "
                    "Remove _system/overseer/rules.json to start over.")

GUIDE_WORDS = {
    "grading": "how it grades",
    "hints": "how it gives hints",
    "lessons": "how it writes lessons",
    "exams": "how it writes exams",
}

PATTERNS = [
    ("grading:dispute_won", "grading",
     "A dispute the tutor lost: the regrade met more points or turned a question from missed to met."),
    ("grading:right_idea_other_words", "grading",
     "An answer was marked wrong although it says a required point in other words."),
    ("hints:giveaway_caught", "hints",
     "A hint was caught giving the answer away."),
]
PATTERN_ORDER = [name for name, _, _ in PATTERNS]
APPLIES = {name: applies for name, applies, _ in PATTERNS}
DESCRIPTIONS = {name: text for name, _, text in PATTERNS}

RIGHT_IDEA_SCHEMA = {
    "type": "object",
    "properties": {
        "items": {
            "type": "array",
            "items": {
                "type": "object",
                "properties": {
                    "grade": {"type": "string"},
                    "q": {"type": "string"},
                    "point": {"type": "string"},
                    "quote": {"type": "string"},
                },
                "required": ["grade", "q", "point", "quote"],
                "additionalProperties": False,
            },
        },
    },
    "required": ["items"],
    "additionalProperties": False,
}

RULE_SCHEMA = {
    "type": "object",
    "properties": {"text": {"type": "string"}},
    "required": ["text"],
    "additionalProperties": False,
}

NOTE_SCHEMA = {
    "type": "object",
    "properties": {
        "examples": {"type": "array", "items": {"type": "string"}},
        "change": {"type": "string"},
    },
    "required": ["examples", "change"],
    "additionalProperties": False,
}


class OverseerError(Exception):
    def __init__(self, code, message):
        super().__init__(message)
        self.code = code


def _path(vault, name):
    return os.path.join(vault, "_system", OVERSEER_DIR, name)


def _ts(value):
    try:
        return datetime.fromisoformat(str(value)).timestamp()
    except (TypeError, ValueError):
        return None


def _split(result):
    if isinstance(result, tuple) and len(result) == 2 and isinstance(result[0], dict):
        return result[0]
    return result if isinstance(result, dict) else {}


def _words(text):
    words = []
    current = []
    for char in (text or "").lower():
        if char.isalnum():
            current.append(char)
        elif current:
            words.append("".join(current))
            current = []
    if current:
        words.append("".join(current))
    return words


def _rules_unreadable(vault):
    try:
        with open(_path(vault, RULES_FILE), encoding="utf-8") as fh:
            data = json.load(fh)
    except FileNotFoundError:
        return False
    except (OSError, ValueError):
        return True
    return not isinstance(data, dict) or not isinstance(data.get("rules"), list)


def read_rules(vault):
    try:
        with open(_path(vault, RULES_FILE), encoding="utf-8") as fh:
            data = json.load(fh)
    except (OSError, ValueError):
        return []
    rules = data.get("rules") if isinstance(data, dict) else None
    if not isinstance(rules, list):
        return []
    return [rule for rule in rules if isinstance(rule, dict)]


def read_reviews(vault):
    return grader._read_jsonl(_path(vault, REVIEWS_FILE))


def active_rules(vault, applies_to=None):
    return [rule for rule in read_rules(vault)
            if rule.get("status") == "active"
            and (applies_to is None or rule.get("applies_to") == applies_to)]


def active_texts(vault, applies_to):
    return [rule["text"] for rule in active_rules(vault, applies_to)
            if isinstance(rule.get("text"), str) and rule["text"].strip()]


def _dump_rules(vault, rules):
    os.makedirs(os.path.dirname(_path(vault, RULES_FILE)), exist_ok=True)
    tmp = _path(vault, RULES_FILE) + ".tmp"
    with open(tmp, "w", encoding="utf-8") as fh:
        json.dump({"rules": rules}, fh, ensure_ascii=False, indent=1)
    os.replace(tmp, _path(vault, RULES_FILE))


def _append_review(vault, entry):
    os.makedirs(os.path.dirname(_path(vault, REVIEWS_FILE)), exist_ok=True)
    fd = os.open(_path(vault, REVIEWS_FILE), os.O_WRONLY | os.O_CREAT | os.O_APPEND, 0o644)
    try:
        os.write(fd, (json.dumps(entry, ensure_ascii=False) + "\n").encode("utf-8"))
    finally:
        os.close(fd)


def _record(vault, now, status, error, proposed, judged=None):
    entry = {"id": "r-" + uuid.uuid4().hex[:12], "ts": now.isoformat(timespec="seconds"),
             "status": status, "error": error, "proposed": proposed}
    if judged:
        entry["judged"] = judged
    with learner.LearnerLock(vault):
        _append_review(vault, entry)
    return entry


def _save_rule(vault, rule):
    with learner.LearnerLock(vault):
        rules = read_rules(vault)
        rules.append(rule)
        _dump_rules(vault, rules)
    return rule


def _is_lesson(grade):
    if not isinstance(grade, dict) or grade.get("type") != "grade":
        return False
    if grade.get("kind") != "answers" or isinstance(grade.get("regrade_of"), str):
        return False
    reused = grade.get("reused_questions")
    return len(reused if isinstance(reused, dict) else {}) < len(grade.get("questions") or [])


def _lessons(grades, since=None):
    found = []
    for grade in grades:
        if not _is_lesson(grade):
            continue
        stamp = _ts(grade.get("ts"))
        if since is not None and (stamp is None or stamp <= since):
            continue
        found.append(grade)
    return found


def _read_vault(vault):
    grades = grader._read_jsonl(os.path.join(vault, "_system", "grades.jsonl"))
    inbox = grader._read_jsonl(os.path.join(vault, "_system", "inbox.jsonl"))
    hints = grader._read_jsonl(os.path.join(vault, "_system", "hints.jsonl"))
    return grades, inbox, hints, read_reviews(vault)


def _last_review(reviews):
    return reviews[-1] if reviews and isinstance(reviews[-1], dict) else None


def _last_done(reviews):
    for review in reversed(reviews):
        if isinstance(review, dict) and review.get("status") == "done":
            return review
    return None


def _due_since(reviews):
    last = _last_review(reviews)
    if last is not None and last.get("status") == "failed":
        return _ts(last.get("ts")), 1
    done = _last_done(reviews)
    return (_ts(done.get("ts")) if done is not None else None), TRIGGER


def _review_since(reviews):
    done = _last_done(reviews)
    return _ts(done.get("ts")) if done is not None else None


def status_line(vault, rules=None):
    if _rules_unreadable(vault):
        return UNREADABLE_RULES
    rules = read_rules(vault) if rules is None else rules
    proposed = next((rule for rule in rules if rule.get("status") == "proposed"), None)
    if proposed is not None:
        words = GUIDE_WORDS.get(proposed.get("applies_to"), "how it works")
        return "Your tutor suggests a change to %s. Review it" % words
    if any(rule.get("status") == "active" and isinstance(rule.get("retire"), dict)
           for rule in rules):
        return RETIRE_LINE
    grades, _inbox, _hints, reviews = _read_vault(vault)
    last = _last_review(reviews)
    if last is not None and last.get("status") == "failed":
        return "The last tutor review didn't finish. It will try again after the next graded lesson."
    if last is not None and last.get("status") == "done" and not last.get("proposed"):
        left = max(1, TRIGGER - len(_lessons(grades, _ts(last.get("ts")))))
        return "Tutor review found nothing to change. Next after %d more graded lesson%s." % (
            left, "" if left == 1 else "s")
    since = _ts(last.get("ts")) if last is not None else None
    left = max(1, TRIGGER - len(_lessons(grades, since)))
    return "Tutor review after %d more graded lesson%s." % (left, "" if left == 1 else "s")


def _grade_stamps(grades):
    return {grade.get("id"): _ts(grade.get("ts")) for grade in grades
            if isinstance(grade, dict) and isinstance(grade.get("id"), str)}


def _hint_stamps(hints):
    return {entry.get("id"): _ts(entry.get("ts")) for entry in hints
            if isinstance(entry, dict) and isinstance(entry.get("id"), str)}


def _case_items(vault, pattern):
    grades, _inbox, hints, _reviews = _read_vault(vault)
    if pattern == "grading:dispute_won":
        cases = _dispute_cases(grades)
    elif pattern == "grading:right_idea_other_words":
        cases = _judged_before(vault)
    elif pattern == "hints:giveaway_caught":
        cases = _hint_cases(hints)
    else:
        return {}
    grading = pattern.startswith("grading:")
    stamps = _grade_stamps(grades) if grading else _hint_stamps(hints)
    found = {}
    for case in cases:
        key = case.get("key")
        record = case.get("grade") if grading else case.get("hint")
        if not isinstance(key, str) or not isinstance(record, str):
            continue
        stamp = stamps.get(record)
        if stamp is not None and (key not in found or stamp > found[key][1]):
            found[key] = (case, stamp)
    return found


def _seen_since(vault, rule):
    since = _ts(rule.get("decided_at"))
    if since is None:
        return 0
    return sum(1 for _case, stamp in _case_items(vault, rule.get("pattern")).values()
               if stamp > since)


def tutor_payload(vault):
    rules = read_rules(vault)
    suggested = next((rule for rule in rules if rule.get("status") == "proposed"), None)
    active = [dict(rule, seen_since=_seen_since(vault, rule)) for rule in rules
              if rule.get("status") == "active"]
    retire = next((rule for rule in active if isinstance(rule.get("retire"), dict)), None)
    return {"status_line": status_line(vault, rules),
            "suggested": suggested,
            "retire": retire,
            "active": active,
            "notes": note_files(vault)}


def decide(vault, rule_id, decision, now=None):
    if decision not in ("use", "dismiss"):
        raise OverseerError(400, 'decision must be "use" or "dismiss"')
    now = now or datetime.now().astimezone()
    try:
        with learner.LearnerLock(vault):
            rules = read_rules(vault)
            rule = next((item for item in rules if item.get("id") == rule_id), None)
            if rule is None or rule.get("status") != "proposed":
                raise OverseerError(409, "rule is not proposed")
            rule["status"] = "active" if decision == "use" else "dismissed"
            rule["decided_at"] = now.isoformat(timespec="seconds")
            _dump_rules(vault, rules)
    except (OSError, TimeoutError) as exc:
        raise OverseerError(500, "could not save the rule: %s" % exc)
    return rule


def remove(vault, rule_id, now=None):
    now = now or datetime.now().astimezone()
    try:
        with learner.LearnerLock(vault):
            rules = read_rules(vault)
            rule = next((item for item in rules if item.get("id") == rule_id), None)
            if rule is None or rule.get("status") != "active":
                raise OverseerError(409, "rule is not active")
            rule["status"] = "removed"
            rule["decided_at"] = now.isoformat(timespec="seconds")
            _dump_rules(vault, rules)
    except (OSError, TimeoutError) as exc:
        raise OverseerError(500, "could not save the rule: %s" % exc)
    return rule


def retire(vault, rule_id, decision, now=None):
    if decision not in ("remove", "keep"):
        raise OverseerError(400, 'decision must be "remove" or "keep"')
    now = now or datetime.now().astimezone()
    try:
        with learner.LearnerLock(vault):
            rules = read_rules(vault)
            rule = next((item for item in rules if item.get("id") == rule_id), None)
            if rule is None or rule.get("status") != "active" or not isinstance(rule.get("retire"), dict):
                raise OverseerError(409, "rule has no retirement proposal")
            if decision == "remove":
                rule["status"] = "removed"
                rule["decided_at"] = now.isoformat(timespec="seconds")
            else:
                rule["retire_after_seen"] = _seen_since(vault, rule) + RETIRE_AFTER_SEEN
            rule.pop("retire", None)
            _dump_rules(vault, rules)
    except (OSError, TimeoutError) as exc:
        raise OverseerError(500, "could not save the rule: %s" % exc)
    return rule


def _propose_retire(vault, now):
    rules = read_rules(vault)
    qualified = []
    for rule in rules:
        if rule.get("status") != "active":
            continue
        limit = rule.get("retire_after_seen")
        if type(limit) is not int:
            limit = RETIRE_AFTER_SEEN
        seen = _seen_since(vault, rule)
        if seen >= limit:
            qualified.append((seen, rule))
    if not qualified:
        return
    seen, chosen = max(qualified, key=lambda pair: pair[0])
    changed = False
    for rule in rules:
        if rule is not chosen and "retire" in rule:
            rule.pop("retire", None)
            changed = True
    current = chosen.get("retire")
    if not isinstance(current, dict) or current.get("seen") != seen:
        chosen["retire"] = {"proposed_at": now.isoformat(timespec="seconds"), "seen": seen}
        changed = True
    if changed:
        with learner.LearnerLock(vault):
            _dump_rules(vault, rules)


def _note_dir(vault):
    return os.path.join(vault, "_system", OVERSEER_DIR, NOTE_DIR)


def _note_date(name):
    match = re.search(r"(\d{4}-\d{2}-\d{2})\.md$", name)
    if match is None:
        return None
    try:
        return datetime.strptime(match.group(1), "%Y-%m-%d").date()
    except ValueError:
        return None


def note_files(vault):
    try:
        names = [name for name in os.listdir(_note_dir(vault)) if name.endswith(".md")]
    except OSError:
        return []
    return sorted(names, key=lambda name: (_note_date(name) or datetime.min.date(), name), reverse=True)


def _note_recent(vault, pattern, now):
    prefix = pattern.replace(":", "-") + "-"
    newest = None
    for name in note_files(vault):
        if not name.startswith(prefix):
            continue
        day = _note_date(name)
        if day is not None and (newest is None or day > newest):
            newest = day
    return newest is not None and (now.date() - newest).days < NOTE_GAP_DAYS


def _record_text(pattern, case, grades, inbox, hints):
    if pattern == "hints:giveaway_caught":
        entry = next((item for item in hints if isinstance(item, dict)
                      and item.get("id") == case.get("hint")), None)
        text = entry.get("rejected_text") if isinstance(entry, dict) else None
        return text if isinstance(text, str) else ""
    by_id = {grade.get("id"): grade for grade in grades if isinstance(grade, dict)}
    entries = {entry.get("id"): entry for entry in inbox if isinstance(entry, dict)}
    grade = by_id.get(case.get("grade"))
    if not isinstance(grade, dict):
        return ""
    if pattern == "grading:dispute_won":
        return _dispute_note(inbox, grade)
    task, n = grader._split_key(case.get("q"))
    entry = entries.get(grade.get("attempt"))
    if task is None or not isinstance(entry, dict):
        return ""
    text = grader._answer_text(entry, n)
    return text if isinstance(text, str) else ""


def _note_reasons(data, texts):
    examples = data.get("examples")
    change = data.get("change")
    reasons = []
    if not isinstance(examples, list) or len(examples) != NOTE_EXAMPLES:
        reasons.append("examples must list exactly %d quotes" % NOTE_EXAMPLES)
    else:
        if not all(isinstance(example, str) and example.strip() for example in examples):
            reasons.append("each example must be a non-empty quote")
        elif not all(any(example in text for text in texts) for example in examples):
            reasons.append("each example must be an exact part of one of the records")
        elif len({next(i for i, text in enumerate(texts) if example in text) for example in examples}) < NOTE_EXAMPLES:
            reasons.append("the examples must quote three different records")
    if not isinstance(change, str) or not change.strip():
        reasons.append("change must be a non-empty sentence")
    return reasons


def _note_prompt(pattern, seen, texts, tried, retry_reasons=None):
    parts = [
        "You are the edu4self tutor writing a note to the people who maintain edu4self.",
        "Pattern: %s" % pattern,
        "What it means: %s" % DESCRIPTIONS[pattern],
        "%d cases came back since the rules below were tried." % seen,
        "Three records:",
    ]
    for text in texts:
        parts.append("- %s" % text)
    parts.append("Rules tried:")
    for rule in tried:
        parts.append("- [%s] %s" % (rule.get("status"), rule.get("text")))
    parts.append("Write a proposed engine change in plain words, at most 300 characters.")
    parts.append("examples is exactly three quotes, each copied word for word from one of the records above.")
    parts.append('Return ONLY a JSON object with "examples" and "change".')
    if retry_reasons:
        parts.append("Your previous note was rejected for these reasons. Fix them and return ONLY valid JSON:\n- "
                     + "\n- ".join(str(reason) for reason in retry_reasons))
    return "\n".join(parts)


def _save_note(vault, pattern, seen, examples, change, tried, now):
    lines = ["# Engine note: %s" % pattern, "",
             "Cases since the rules were tried: %d" % seen, "", "## Examples", ""]
    for index, example in enumerate(examples, start=1):
        lines.append('%d. "%s"' % (index, example))
    lines.extend(["", "## Rules tried", ""])
    for rule in tried:
        lines.append("- %s: %s" % (rule.get("status"), rule.get("text")))
    lines.extend(["", "## Proposed engine change", "", change.strip(), ""])
    os.makedirs(_note_dir(vault), exist_ok=True)
    path = os.path.join(_note_dir(vault), pattern.replace(":", "-") + "-" + now.date().isoformat() + ".md")
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8") as fh:
        fh.write("\n".join(lines))
    os.replace(tmp, path)


def _write_note(vault, pattern, seen, tried, complete_fn, now):
    items = _case_items(vault, pattern)
    newest = sorted(items.values(), key=lambda pair: pair[1], reverse=True)[:NOTE_EXAMPLES]
    grades, inbox, hints, _reviews = _read_vault(vault)
    texts = [_record_text(pattern, case, grades, inbox, hints) for case, _stamp in newest]
    texts = [text for text in texts if text]
    if len(texts) < NOTE_EXAMPLES:
        return
    reasons = []
    for attempt in range(2):
        try:
            data = _split(complete_fn(_note_prompt(pattern, seen, texts, tried, reasons if attempt else None),
                                      NOTE_SCHEMA))
        except Exception as exc:
            reasons = [str(exc)]
            continue
        reasons = _note_reasons(data, texts)
        if not reasons:
            _save_note(vault, pattern, seen, data["examples"], data["change"], tried, now)
            return


def _write_notes(vault, complete_fn, now):
    try:
        rules = read_rules(vault)
        for pattern in PATTERN_ORDER:
            tried = [rule for rule in rules if rule.get("pattern") == pattern
                     and rule.get("status") in TRIED_STATUSES]
            stamps = [_ts(rule.get("decided_at")) for rule in tried]
            stamps = [stamp for stamp in stamps if stamp is not None]
            if not stamps:
                continue
            since = max(stamps)
            seen = sum(1 for _case, stamp in _case_items(vault, pattern).values() if stamp > since)
            if seen < TRIGGER or _note_recent(vault, pattern, now):
                continue
            _write_note(vault, pattern, seen, tried, complete_fn, now)
    except Exception:
        return


def _take_lock(vault):
    path = _path(vault, REVIEW_LOCK)
    os.makedirs(os.path.dirname(path), exist_ok=True)
    for _ in range(2):
        try:
            os.close(os.open(path, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o644))
            return path
        except FileExistsError:
            try:
                if time.time() - os.path.getmtime(path) <= LOCK_STALE:
                    return None
                os.remove(path)
            except OSError:
                return None
        except OSError:
            return None
    return None


def _drop_lock(path):
    try:
        os.remove(path)
    except OSError:
        pass


def review_if_due(vault, cfg, complete=None, env=None, now=None):
    now = now or datetime.now().astimezone()
    cfg = cfg if isinstance(cfg, dict) else {}
    if _rules_unreadable(vault):
        return None
    grades, _inbox, _hints, reviews = _read_vault(vault)
    since, needed = _due_since(reviews)
    if len(_lessons(grades, since)) < needed:
        return None
    lock = _take_lock(vault)
    if lock is None:
        return None
    try:
        return _review(vault, cfg, complete=complete, env=env, now=now)
    finally:
        _drop_lock(lock)


def _review(vault, cfg, complete=None, env=None, now=None):
    now = now or datetime.now().astimezone()
    if _rules_unreadable(vault):
        return None
    grades, inbox, hints, reviews = _read_vault(vault)
    since, needed = _due_since(reviews)
    if len(_lessons(grades, since)) < needed:
        return None
    lessons = _lessons(grades, _review_since(reviews))
    complete_fn = complete
    if complete_fn is None:
        provider = llm.resolve_provider(cfg, env=env)
        if provider is None:
            return None
        model = learner._fast_model(cfg, provider)
        complete_fn = lambda prompt, schema: llm.complete_json(provider, prompt, schema, model=model, env=env)
    try:
        return _run(vault, grades, lessons, inbox, hints, complete_fn, now)
    except Exception as exc:
        _record(vault, now, "failed", str(exc), None)
        return None


def _run(vault, grades, lessons, inbox, hints, complete_fn, now):
    result = _run_once(vault, grades, lessons, inbox, hints, complete_fn, now)
    _propose_retire(vault, now)
    _write_notes(vault, complete_fn, now)
    return result


def _run_once(vault, grades, lessons, inbox, hints, complete_fn, now):
    rules = read_rules(vault)
    found = _find_cases(vault, grades, lessons, inbox, hints, complete_fn)
    judged = [dict(_public(case), point=case.get("_point"))
              for case in found.get("grading:right_idea_other_words") or [] if case.get("_fresh")]
    handled = {case.get("key") for rule in rules for case in rule.get("cases") or []
               if isinstance(case, dict)}
    if any(rule.get("status") == "proposed" for rule in rules):
        _record(vault, now, "done", None, None, judged)
        return None
    candidate = None
    for name in PATTERN_ORDER:
        cases = [case for case in _unique(found.get(name) or []) if case["key"] not in handled]
        if len(cases) < TRIGGER:
            continue
        if any(rule.get("pattern") == name and rule.get("status") in ("proposed", "active")
               for rule in rules):
            continue
        if candidate is None or len(cases) > len(candidate[1]):
            candidate = (name, cases)
    if candidate is None:
        _record(vault, now, "done", None, None, judged)
        return None
    name, cases = candidate
    text, error = _write_rule_text(vault, name, cases, grades, inbox, complete_fn)
    if text is None:
        _record(vault, now, "failed", error, None, judged)
        return None
    replay = None
    if APPLIES[name] == "grading":
        outcome = _replay(vault, cases, grades, inbox, complete_fn, text)
        if isinstance(outcome, str):
            _record(vault, now, "failed", outcome, None, judged)
            return None
        replay, passed = outcome
        if not passed:
            rule = _rule(name, text, "dismissed", cases, replay, now, now)
            _save_rule(vault, rule)
            _record(vault, now, "done", None, None, judged)
            return rule
    rule = _rule(name, text, "proposed", cases, replay, now, None)
    _save_rule(vault, rule)
    _record(vault, now, "done", None, rule["id"], judged)
    return rule


def _unique(cases):
    seen = set()
    found = []
    for case in cases:
        if case.get("key") in seen:
            continue
        seen.add(case.get("key"))
        found.append(case)
    return found


def _case(pattern, grade, hint, q, quote, point=None, reason=None):
    case = {"key": "%s|%s|%s" % (pattern, grade or hint, q), "grade": grade, "hint": hint,
            "q": q, "quote": quote}
    if point is not None:
        case["_point"] = point
    if reason is not None:
        case["_reason"] = reason
    return case


def _public(case):
    return {key: value for key, value in case.items() if not key.startswith("_")}


def _rule(name, text, status, cases, replay, proposed_at, decided_at):
    return {"id": "t-" + uuid.uuid4().hex[:12], "pattern": name, "applies_to": APPLIES[name],
            "text": text, "status": status, "cases": [_public(case) for case in cases],
            "replay": replay,
            "proposed_at": proposed_at.isoformat(timespec="seconds"),
            "decided_at": decided_at.isoformat(timespec="seconds") if decided_at else None}


def _questions_by_q(grade):
    found = {}
    questions = grade.get("questions") if isinstance(grade, dict) else None
    for item in questions or []:
        if isinstance(item, dict) and isinstance(item.get("q"), str):
            found.setdefault(item["q"], item)
    return found


def _find_cases(vault, grades, lessons, inbox, hints, complete_fn):
    return {
        "grading:dispute_won": _dispute_cases(grades),
        "grading:right_idea_other_words": _judged_before(vault) + _right_idea_cases(vault, lessons, inbox, complete_fn),
        "hints:giveaway_caught": _hint_cases(hints),
    }


def _judged_before(vault):
    cases = {}
    for review in read_reviews(vault):
        judged = review.get("judged") if isinstance(review, dict) else None
        for item in judged if isinstance(judged, list) else []:
            if isinstance(item, dict) and isinstance(item.get("key"), str):
                case = _case("grading:right_idea_other_words", item.get("grade"), None, item.get("q"),
                             item.get("quote"), point=item.get("point"))
                cases.setdefault(case["key"], case)
    return list(cases.values())


def _improved(before, after):
    return evidence.improved(before, after)


def _dispute_cases(grades):
    by_id = {grade.get("id"): grade for grade in grades
             if isinstance(grade, dict) and isinstance(grade.get("id"), str)}
    cases = []
    for grade in grades:
        if not isinstance(grade, dict) or grade.get("type") != "grade":
            continue
        regrade_of = grade.get("regrade_of")
        before = by_id.get(regrade_of) if isinstance(regrade_of, str) else None
        if not isinstance(before, dict):
            continue
        old = _questions_by_q(before)
        for item in _questions_by_q(grade).values():
            previous = old.get(item.get("q"))
            if previous is not None and _improved(previous, item):
                cases.append(_case("grading:dispute_won", grade.get("id"), None, item.get("q"), None))
    return cases


def _hint_cases(hints):
    cases = []
    for entry in hints:
        if not isinstance(entry, dict):
            continue
        rejected = entry.get("rejected")
        if not isinstance(rejected, str):
            continue
        if not (rejected.startswith("gives away") or rejected.startswith("copies the key")):
            continue
        task, n = entry.get("task"), entry.get("question")
        if not isinstance(task, str) or type(n) is not int:
            continue
        quote = entry.get("rejected_text")
        cases.append(_case("hints:giveaway_caught", None, entry.get("id"), "%s#%d" % (task, n),
                           quote if isinstance(quote, str) and quote else None, reason=rejected))
    return cases


def _key_section(vault, state, topic, task, n):
    key_text = grader._read_key_text(vault, grader._topic_path(state, topic), task)
    if not key_text:
        return ""
    if grader._section(content.parse_key(key_text), n) is None:
        return ""
    return content.key_section_text(key_text, n) or ""


def _right_idea_cases(vault, lessons, inbox, complete_fn):
    entries = {entry.get("id"): entry for entry in inbox
               if isinstance(entry, dict) and isinstance(entry.get("id"), str)}
    state = grader._read_state(vault)
    targets = []
    for grade in lessons:
        entry = entries.get(grade.get("attempt"))
        if not isinstance(entry, dict):
            continue
        for item in grade.get("questions") or []:
            if not isinstance(item, dict) or item.get("outcome") != "missed":
                continue
            points = item.get("points") if isinstance(item.get("points"), dict) else {}
            if not any(value is False for value in points.values()):
                continue
            task, n = grader._split_key(item.get("q"))
            if task is None:
                continue
            answer = grader._answer_text(entry, n)
            section = _key_section(vault, state, grade.get("topic"), task, n)
            if not answer or not section:
                continue
            targets.append({"grade": grade.get("id"), "q": item.get("q"), "answer": answer,
                            "section": section, "ts": _ts(grade.get("ts")),
                            "label": live_help._question_label(vault, grader._find_task(state, task), n),
                            "points": points, "errors": item.get("errors") or []})
    if not targets:
        return []
    targets.sort(key=lambda target: target.get("ts") or 0.0)
    targets = targets[-RIGHT_IDEA_CAP:]
    try:
        data = _split(complete_fn(_right_idea_prompt(targets), RIGHT_IDEA_SCHEMA))
    except Exception:
        raise OverseerError(502, "the grade check did not come back")
    items = data.get("items")
    if not isinstance(items, list):
        return []
    by_key = {(target["grade"], target["q"]): target for target in targets}
    cases = []
    for item in items:
        if not isinstance(item, dict):
            continue
        target = by_key.get((item.get("grade"), item.get("q")))
        if target is None:
            continue
        point = item.get("point")
        quote = item.get("quote")
        if target["points"].get(point) is not False:
            continue
        if not isinstance(quote, str) or not quote or quote not in target["answer"]:
            continue
        case = _case("grading:right_idea_other_words", target["grade"], None, target["q"],
                     quote, point=point)
        case["_fresh"] = True
        cases.append(case)
    return cases


def _right_idea_prompt(targets):
    parts = [
        "You are the edu4self tutor reviewing grades. For each question marked wrong below, say whether the learner met a missing point in other words.",
        "Questions and answers:",
    ]
    for target in targets:
        parts.append("- Grade %s, question %s" % (target["grade"], target["q"]))
        parts.append("  Question: %s" % target["label"])
        parts.append("  Answer key section:")
        parts.append(target["section"])
        parts.append("  The learner's answer:")
        parts.append(target["answer"])
        parts.append("  The recorded grade: %s" % json.dumps(
            {"points": target["points"], "errors": target["errors"]}, ensure_ascii=False))
    parts.append("Rules:")
    parts.append("- Report a point only when the answer states it in different words. Wording that changes the meaning does not count.")
    parts.append("- quote is an exact, word for word part of that answer. Never quote the answer key.")
    parts.append("- point is an id the recorded grade marks false. grade and q are copied from the case above.")
    parts.append('- Return ONLY a JSON object with "items", each {"grade", "q", "point", "quote"}. Use [] when no point qualifies.')
    return "\n".join(parts)


def _dispute_note(inbox, grade):
    ref = grade.get("regrade_of")
    if not isinstance(ref, str):
        return ""
    for entry in inbox:
        if isinstance(entry, dict) and entry.get("kind") == "dispute" and entry.get("ref") == ref:
            note = entry.get("note")
            return note if isinstance(note, str) else ""
    return ""


def _writer_context(vault, cases, grades, inbox):
    entries = {entry.get("id"): entry for entry in inbox if isinstance(entry, dict)}
    by_id = {grade.get("id"): grade for grade in grades if isinstance(grade, dict)}
    state = grader._read_state(vault)
    lines, sources = [], []
    for index, case in enumerate(cases, start=1):
        parts = ["- Case %d, question %s" % (index, case.get("q"))]
        if case.get("hint") is not None:
            quote = case.get("quote") if isinstance(case.get("quote"), str) else ""
            parts.append("  The rejected hint: %s" % (quote or "(empty)"))
            parts.append("  Why it was rejected: %s" % (case.get("_reason") or ""))
            if quote:
                sources.append(quote)
        else:
            grade = by_id.get(case.get("grade"))
            task, n = grader._split_key(case.get("q"))
            if not isinstance(grade, dict) or task is None:
                continue
            item = _questions_by_q(grade).get(case.get("q")) or {}
            entry = entries.get(grade.get("attempt"))
            answer = grader._answer_text(entry, n) if isinstance(entry, dict) else ""
            section = _key_section(vault, state, grade.get("topic"), task, n)
            parts.append("  Question: %s" % live_help._question_label(
                vault, grader._find_task(state, task), n))
            if section:
                parts.append("  Answer key section:")
                parts.append(section)
            if answer:
                parts.append("  The learner's answer:")
                parts.append(answer)
            points = {"points": item.get("points") or {}, "errors": item.get("errors") or []}
            disputed = by_id.get(grade.get("regrade_of")) if isinstance(grade.get("regrade_of"), str) else None
            if isinstance(disputed, dict):
                old_item = _questions_by_q(disputed).get(case.get("q")) or {}
                parts.append("  The grade the learner disputed: %s" % json.dumps(
                    {"points": old_item.get("points") or {}, "errors": old_item.get("errors") or []},
                    ensure_ascii=False))
                parts.append("  The regrade: %s" % json.dumps(points, ensure_ascii=False))
            else:
                parts.append("  The recorded grade: %s" % json.dumps(points, ensure_ascii=False))
            note = _dispute_note(inbox, grade)
            if note:
                parts.append('  The learner\'s dispute: "%s"' % note)
            sources.extend([answer, section])
        lines.extend(parts)
    return lines, [source for source in sources if source]


def _writer_prompt(name, lines, retry_reasons=None):
    parts = [
        "You are the edu4self tutor writing one rule for how you work, from mistakes the learner caught.",
        "Pattern: %s" % name,
        "What it means: %s" % DESCRIPTIONS[name],
        "The cases:",
    ]
    parts.extend(lines)
    parts.append("Write the rule you follow from now on: one or two sentences, at most 300 characters. Say what to do when the same thing comes up again.")
    parts.append("Do not repeat any run of six or more words from an answer, a rejected hint or an answer key section. Name no learner.")
    parts.extend(grader.WRITING_RULES)
    parts.append('Return ONLY a JSON object with "text".')
    if retry_reasons:
        parts.append("Your previous rule was rejected for these reasons. Fix them and return ONLY valid JSON:\n- "
                     + "\n- ".join(str(reason) for reason in retry_reasons))
    return "\n".join(parts)


def _text_reasons(text, sources):
    if not isinstance(text, str) or not text.strip():
        return ["the rule must be a non-empty string"]
    value = text.strip()
    reasons = []
    if len(value) > TEXT_CAP:
        reasons.append("the rule is %d characters; keep it to %d or fewer" % (len(value), TEXT_CAP))
    sentences = [part for part in re.split(r"(?<=[.!?])\s+", value) if part.strip()]
    if not 1 <= len(sentences) <= 2:
        reasons.append("the rule must be one or two sentences")
    known = set()
    for source in sources:
        words = _words(source)
        for index in range(len(words) - OVERLAP + 1):
            known.add(tuple(words[index:index + OVERLAP]))
    words = _words(value)
    for index in range(len(words) - OVERLAP + 1):
        if tuple(words[index:index + OVERLAP]) in known:
            reasons.append("the rule repeats six or more words from an answer or the key")
            break
    return reasons


def _write_rule_text(vault, name, cases, grades, inbox, complete_fn):
    lines, sources = _writer_context(vault, cases, grades, inbox)
    reasons = []
    for attempt in range(2):
        prompt = _writer_prompt(name, lines, reasons if attempt else None)
        try:
            data = _split(complete_fn(prompt, RULE_SCHEMA))
        except Exception as exc:
            reasons = [str(exc)]
            continue
        text = data.get("text")
        reasons = _text_reasons(text, sources)
        if not reasons:
            return text.strip(), None
    return None, "; ".join(reasons)


def _outcome(points, errors, unsure=False):
    if unsure:
        return "unsure"
    if all(value is True for value in points.values()) and not errors:
        return "met"
    return "missed"


def _call(vault, state, entry, topic, task, n):
    if not isinstance(entry, dict):
        return None
    key_text = grader._read_key_text(vault, grader._topic_path(state, topic), task)
    section = grader._section(content.parse_key(key_text or ""), n)
    if section is None:
        return None
    found = grader._find_task(state, task)
    kind = entry.get("kind") if entry.get("kind") in GRADE_KINDS else "answers"
    return {"entry": entry, "section": section, "key_text": key_text or "",
            "trace_text": grader._read_trace_summary(vault, found) if found is not None else "",
            "lesson_text": grader._lesson_text(vault, found) if found is not None else "",
            "kind": kind}


def _grade_one(call, complete_fn, rules):
    schema = grader._grade_schema(call["kind"], [call["section"]])
    prompt = grader._build_grade_prompt(call["entry"], call["key_text"], call["trace_text"],
                                        numbers=[call["section"].n],
                                        lesson_text=call["lesson_text"],
                                        rules=rules or None)
    try:
        data = grader._split_completion(complete_fn(prompt, schema), None, "")[0]
    except Exception:
        return None
    questions = data.get("questions") if isinstance(data, dict) else None
    if not isinstance(questions, list) or not questions or not isinstance(questions[0], dict):
        return None
    item = questions[0]
    points = item.get("points") if isinstance(item.get("points"), dict) else {}
    errors = item.get("errors") if isinstance(item.get("errors"), list) else []
    return {"points": points, "outcome": _outcome(points, errors, item.get("unsure") is True)}


def _matches(got, points, outcome):
    return got is not None and got["points"] == points and got["outcome"] == outcome


def _reaches(got, points, outcome, point):
    if point is None:
        return _matches(got, points, outcome)
    return got is not None and got["points"].get(point) is True


def _held_out(vault, state, entries, grades, topics, case_qs):
    latest = {}
    for grade in grades:
        if not isinstance(grade, dict) or grade.get("type") != "grade":
            continue
        if grade.get("topic") not in topics or grade.get("kind") not in GRADE_KINDS:
            continue
        attempt = grade.get("attempt")
        if isinstance(attempt, str):
            latest[attempt] = grade
    found = {"met": [], "missed": []}
    for grade in latest.values():
        for item in grade.get("questions") or []:
            if not isinstance(item, dict):
                continue
            q = item.get("q")
            if q in case_qs:
                continue
            bucket = item.get("outcome")
            if bucket not in ("met", "missed"):
                continue
            task, n = grader._split_key(q)
            if task is None:
                continue
            call = _call(vault, state, entries.get(grade.get("attempt")), grade.get("topic"), task, n)
            if call is not None:
                found[bucket].append((_ts(grade.get("ts")) or 0.0, call))
    for bucket in found.values():
        bucket.sort(key=lambda pair: pair[0], reverse=True)
    return [call for _stamp, call in found["met"]], [call for _stamp, call in found["missed"]]


def _result(value):
    if value is None:
        return None
    return json.dumps([sorted(value["points"].items()), value["outcome"]], sort_keys=True)


def _majority(values):
    counts = {}
    for value in values:
        if value is not None:
            counts[value] = counts.get(value, 0) + 1
    for value, count in counts.items():
        if count >= 2:
            return value
    return None


def _replay(vault, cases, grades, inbox, complete_fn, text):
    entries = {entry.get("id"): entry for entry in inbox if isinstance(entry, dict)}
    by_id = {grade.get("id"): grade for grade in grades if isinstance(grade, dict)}
    state = grader._read_state(vault)
    sources = []
    topics = set()
    case_qs = set()
    for case in cases:
        grade = by_id.get(case.get("grade"))
        task, n = grader._split_key(case.get("q"))
        case_qs.add(case.get("q"))
        if not isinstance(grade, dict) or task is None:
            continue
        if isinstance(grade.get("topic"), str):
            topics.add(grade["topic"])
        item = _questions_by_q(grade).get(case.get("q"))
        if item is None:
            continue
        points = dict(item.get("points") or {})
        point = case.get("_point")
        if not (isinstance(point, str) and point in points):
            point = None
        call = _call(vault, state, entries.get(grade.get("attempt")), grade.get("topic"), task, n)
        if call is not None:
            sources.append((call, points, item.get("outcome"), point))
    met, missed = _held_out(vault, state, entries, grades, topics, case_qs)
    if len(met) < HELD_NEEDED or len(missed) < HELD_NEEDED:
        return "not enough past answers to test on"
    held = met[:HELD_EACH] + missed[:HELD_EACH]
    before = active_texts(vault, "grading")
    after = before + [text]
    fixed = 0
    reached = True
    for call, points, outcome, point in sources:
        plain_miss = 0
        rule_reach = 0
        for _ in range(RUNS):
            if not _reaches(_grade_one(call, complete_fn, before), points, outcome, point):
                plain_miss += 1
        for _ in range(RUNS):
            if _reaches(_grade_one(call, complete_fn, after), points, outcome, point):
                rule_reach += 1
        if plain_miss >= 2 and rule_reach >= 2:
            fixed += 1
        if rule_reach < 2:
            reached = False
    kept = 0
    for call in held:
        plain = _majority([_result(_grade_one(call, complete_fn, before)) for _ in range(RUNS)])
        ruled = _majority([_result(_grade_one(call, complete_fn, after)) for _ in range(RUNS)])
        if plain is not None and plain == ruled:
            kept += 1
    replay = {"fixed": fixed, "of": len(sources), "held_kept": kept, "held": len(held),
              "runs": RUNS}
    return replay, bool(fixed and reached and kept == len(held))
