import hashlib
import json
import os
import re
import threading
import time
import uuid
from datetime import datetime

import files
import llm
import mastery

LOCK_WAIT = 5.0
GRADE_KINDS = ("misconception", "strength", "habit")
OBSERVED_KINDS = ("answers", "done", "recall", "follow-up")
SECTIONS = ("knows", "misconceptions", "habits", "said")
DISPUTE_KIND = "profile-dispute"
NOTE_KIND = "profile-note"
INTAKE_SOURCE = "intake"
NOTE_SOURCE = "note"
STATUS_FILE = "learner-status.json"
OBSERVER_FAILED = "the model didn't answer"
OBSERVER_REJECTED = "the answer quotes didn't check out"
OBSERVER_UNSAVED = "the profile couldn't be saved"
LINE_ID = re.compile(r"^p-[0-9a-f]{12}$")
MAX_PROFILE_OBS = 100

HELD = threading.local()


class ObserverError(Exception):
    pass

OBSERVER_SCHEMA = {
    "type": "object",
    "properties": {
        "observations": {
            "type": "array",
            "items": {
                "type": "object",
                "properties": {
                    "kind": {"type": "string", "enum": list(GRADE_KINDS)},
                    "skill_id": {"anyOf": [{"type": "string"}, {"type": "null"}]},
                    "statement": {"type": "string"},
                    "evidence": {
                        "type": "object",
                        "properties": {
                            "attempt": {"type": "string"},
                            "question": {"type": "integer"},
                            "quote": {"type": "string"},
                        },
                        "required": ["attempt", "question", "quote"],
                        "additionalProperties": False,
                    },
                },
                "required": ["kind", "skill_id", "statement", "evidence"],
                "additionalProperties": False,
            },
        },
    },
    "required": ["observations"],
    "additionalProperties": False,
}

LINE_SCHEMA = {
    "type": "object",
    "properties": {
        "id": {"type": "string"},
        "skill_id": {"anyOf": [{"type": "string"}, {"type": "null"}]},
        "text": {"type": "string"},
        "evidence_ids": {"type": "array", "items": {"type": "string"}},
    },
    "required": ["skill_id", "text", "evidence_ids"],
    "additionalProperties": False,
}

PROFILE_SCHEMA = {
    "type": "object",
    "properties": {
        "knows": {"type": "array", "items": LINE_SCHEMA},
        "misconceptions": {"type": "array", "items": LINE_SCHEMA},
        "habits": {"type": "array", "items": LINE_SCHEMA},
        "said": {"type": "array", "items": LINE_SCHEMA},
        "resolved": {
            "type": "array",
            "items": {
                "type": "object",
                "properties": {
                    "misconception_id": {"type": "string"},
                    "reason": {"type": "string", "enum": ["passed", "disputed"]},
                    "evidence_id": {"type": "string"},
                },
                "required": ["misconception_id", "reason", "evidence_id"],
                "additionalProperties": False,
            },
        },
    },
    "required": ["knows", "misconceptions", "habits", "said", "resolved"],
    "additionalProperties": False,
}


class LearnerLock:
    def __init__(self, vault, wait=LOCK_WAIT):
        self.path = os.path.join(vault, "_system", ".learner.lock")
        self.wait = wait
        self.fd = None
        self.outer = True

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
        held = getattr(HELD, "paths", None)
        if held is None:
            held = {}
            HELD.paths = held
        mine = held.get(self.path)
        if mine is not None:
            mine[0] += 1
            self.fd = mine[1]
            self.outer = False
            return self
        self.fd = os.open(self.path, os.O_RDWR | os.O_CREAT, 0o644)
        deadline = time.monotonic() + self.wait
        while True:
            try:
                self._lock()
                held[self.path] = [1, self.fd]
                return self
            except OSError:
                if time.monotonic() >= deadline:
                    os.close(self.fd)
                    self.fd = None
                    raise TimeoutError()
                time.sleep(0.05)

    def __exit__(self, *exc):
        if self.fd is None:
            return False
        held = getattr(HELD, "paths", None) or {}
        if not self.outer:
            mine = held.get(self.path)
            if mine is not None:
                mine[0] -= 1
            self.fd = None
            return False
        held.pop(self.path, None)
        try:
            self._unlock()
        finally:
            os.close(self.fd)
            self.fd = None
        return False


def _log(message):
    import sys
    try:
        if sys.stderr is not None:
            sys.stderr.write("%s\n" % message)
    except Exception:
        pass


def _system_path(vault, name):
    return os.path.join(vault, "_system", name)


def _read_jsonl(path):
    entries = []
    try:
        with open(path, encoding="utf-8") as fh:
            for line in fh:
                line = line.strip()
                if not line:
                    continue
                try:
                    item = json.loads(line)
                except ValueError:
                    continue
                if isinstance(item, dict):
                    entries.append(item)
    except OSError:
        return []
    return entries


def _note_observations(vault):
    observations = []
    for entry in _read_jsonl(_system_path(vault, "inbox.jsonl")):
        note = entry.get("note")
        if entry.get("kind") != NOTE_KIND or not isinstance(entry.get("id"), str) or not isinstance(note, str):
            continue
        digest = hashlib.sha1(("note:" + entry["id"]).encode("utf-8")).hexdigest()[:12]
        observations.append({
            "id": "obs-" + digest,
            "ts": entry.get("ts"),
            "kind": "stated",
            "skill_id": None,
            "statement": note,
            "evidence": {"source": NOTE_SOURCE, "attempt": entry["id"], "quote": note},
        })
    return observations


def read_observations(vault):
    return _read_jsonl(_system_path(vault, "observations.jsonl")) + _note_observations(vault)


def observed_grade_ids(vault):
    return {obs.get("grade_id") for obs in read_observations(vault)
            if isinstance(obs.get("grade_id"), str)}


def replaced_grade_ids(grades):
    replaced = set()
    entries = [grade for grade in grades or []
               if isinstance(grade, dict) and grade.get("type") == "grade"]
    for grade in entries:
        regrade_of = grade.get("regrade_of")
        if isinstance(regrade_of, str) and regrade_of:
            replaced.add(regrade_of)
    kept = {id(grade) for grade in mastery.kept_grades(grades)}
    for grade in entries:
        grade_id = grade.get("id")
        if isinstance(grade_id, str) and grade_id and id(grade) not in kept:
            replaced.add(grade_id)
    return replaced


def active_observations(observations, grades):
    replaced = replaced_grade_ids(grades)
    active = []
    for item in observations or []:
        if isinstance(item, dict):
            grade_id = item.get("grade_id")
            if isinstance(grade_id, str) and grade_id and grade_id in replaced:
                continue
        active.append(item)
    return active


def read_profile(vault):
    try:
        with open(_system_path(vault, "profile.json"), encoding="utf-8") as fh:
            profile = json.load(fh)
    except (OSError, ValueError):
        return None
    return profile if isinstance(profile, dict) else None


def _disputes(vault):
    return [entry for entry in _read_jsonl(_system_path(vault, "inbox.jsonl"))
            if entry.get("kind") == DISPUTE_KIND]


def _status_path(vault):
    return _system_path(vault, STATUS_FILE)


def _status_file(path):
    try:
        with open(path, encoding="utf-8") as fh:
            status = json.load(fh)
    except (OSError, ValueError):
        return None
    return status if isinstance(status, dict) else None


def read_status(vault):
    try:
        with LearnerLock(vault, wait=0.05):
            return _status_file(_status_path(vault))
    except (TimeoutError, OSError):
        return _status_file(_status_path(vault))


def write_status(vault, status):
    path = _status_path(vault)
    try:
        with LearnerLock(vault):
            files.atomic_write_json(path, status, indent=1)
    except (OSError, TimeoutError) as exc:
        _log("could not write the learner status: %s" % exc)
        return False
    return True


def _append_observations(vault, observations):
    path = _system_path(vault, "observations.jsonl")
    try:
        with LearnerLock(vault):
            files.append_jsonl_many(path, observations)
    except (OSError, TimeoutError) as exc:
        _log("could not write observations: %s" % exc)
        return False
    return True


def _write_profile(vault, profile):
    path = _system_path(vault, "profile.json")
    try:
        with LearnerLock(vault):
            files.atomic_write_json(path, profile, indent=1)
    except (OSError, TimeoutError) as exc:
        _log("could not write the profile: %s" % exc)
        return False
    return True


def _field_values(entry):
    fields = entry.get("fields") if isinstance(entry, dict) else None
    return list(fields.values()) if isinstance(fields, dict) else []


def _answer_text(entry, number):
    values = _field_values(entry)
    if type(number) is not int or not 0 < number <= len(values):
        return ""
    value = values[number - 1]
    return value if isinstance(value, str) else ""


def _answer_label(entry, number):
    fields = entry.get("fields") if isinstance(entry, dict) else None
    labels = list(fields.keys()) if isinstance(fields, dict) else []
    if type(number) is not int or not 0 < number <= len(labels):
        return "Question %s" % number
    return labels[number - 1]


def _split_key(key):
    if not isinstance(key, str) or "#" not in key:
        return None, None
    task, _, number = key.rpartition("#")
    try:
        return task, int(number)
    except ValueError:
        return None, None


def _question_rows(entry, grade):
    kind = entry.get("kind")
    ids = entry.get("recall") if isinstance(entry.get("recall"), list) else []
    rows = []
    numbers = set()
    for item in grade.get("questions") if isinstance(grade, dict) else []:
        if not isinstance(item, dict):
            continue
        if kind == "recall":
            if item.get("recall") not in ids:
                continue
            number = ids.index(item["recall"]) + 1
        elif kind == "follow-up":
            number = 1
        else:
            _, number = _split_key(item.get("q"))
            if number is None:
                continue
        if number in numbers:
            continue
        text = _answer_text(entry, number)
        if not text.strip():
            continue
        numbers.add(number)
        rows.append({"number": number, "label": _answer_label(entry, number), "text": text, "item": item})
    return rows


def _split_result(result):
    if isinstance(result, tuple) and len(result) == 2 and isinstance(result[0], dict):
        return result[0]
    return result if isinstance(result, dict) else {}


def _complete_fn(complete, provider, model, env):
    return complete or (lambda prompt, schema: llm.complete_json(provider, prompt, schema, model=model, env=env))


def _fast_model(cfg, provider):
    llm_cfg = cfg.get("llm") if isinstance(cfg, dict) else None
    fast = llm_cfg.get("fast_model") if isinstance(llm_cfg, dict) else ""
    fast = fast if isinstance(fast, str) else ""
    if provider == "claude" and not fast:
        fast = "sonnet"
    return fast


def _writing_rules():
    import grader
    return list(grader.WRITING_RULES)


def _observer_prompt(entry, rows, lesson_text, retry_reasons=None):
    parts = [
        "You are the edu4self observer. Read one graded lesson attempt and record what it shows about the learner.",
        "Attempt: %s (topic %s, task %s)" % (entry.get("id"), entry.get("topic"), entry.get("task")),
    ]
    if lesson_text:
        parts.append("The lesson the learner studied:")
        parts.append(lesson_text)
    parts.append("Questions and the learner's answers:")
    for row in rows:
        item = row["item"]
        parts.append("- Question %d: %s" % (row["number"], row["label"]))
        parts.append("  Answer: %s" % row["text"])
        parts.append("  Result: %s" % (item.get("outcome") or "not graded"))
        parts.append("  Skill: %s" % (item.get("skill") or "none"))
        errors = item.get("errors") or []
        if errors:
            parts.append("  Errors: %s" % "; ".join(str(error) for error in errors))
    parts.append("Rules:")
    parts.append("- Return at least one observation for every graded question, and at most three for each.")
    parts.append("- kind is \"strength\" for something the answer shows they know, \"misconception\" for a wrong idea they still hold, and \"habit\" for a way they work or answer.")
    parts.append("- statement is one plain sentence about the learner. skill_id is a skill id listed above, or null.")
    parts.append('- evidence.question is the question number. evidence.quote is an exact, word for word part of that answer. Never quote the answer key.')
    parts.append('- evidence.attempt is the attempt id "%s".' % entry.get("id"))
    parts.append("- Never write an id, a time or passed. The engine fills those in.")
    parts.extend(_writing_rules())
    parts.append('Return ONLY a JSON object with "observations".')
    if retry_reasons:
        parts.append("Your previous JSON was rejected for these reasons. Fix them and return ONLY valid JSON:\n- "
                     + "\n- ".join(str(reason) for reason in retry_reasons))
    return "\n".join(parts)


def _observation_reasons(observations, entry, rows):
    reasons = []
    if not isinstance(observations, list) or not observations:
        return ["observations must be a non-empty list"]
    texts = {row["number"]: row["text"] for row in rows}
    covered = set()
    for index, item in enumerate(observations, start=1):
        label = "observation %d" % index
        if not isinstance(item, dict):
            reasons.append("%s must be an object" % label)
            continue
        if item.get("kind") not in GRADE_KINDS:
            reasons.append("%s: kind must be misconception, strength or habit" % label)
        if item.get("skill_id") is not None and not isinstance(item.get("skill_id"), str):
            reasons.append("%s: skill_id must be a string or null" % label)
        statement = item.get("statement")
        if not isinstance(statement, str) or not statement.strip():
            reasons.append("%s: statement must be a non-empty string" % label)
        evidence = item.get("evidence")
        if not isinstance(evidence, dict):
            reasons.append("%s: evidence must be an object" % label)
            continue
        if evidence.get("attempt") != entry.get("id"):
            reasons.append("%s: evidence.attempt must be %s" % (label, entry.get("id")))
        number = evidence.get("question")
        if type(number) is not int or number not in texts:
            reasons.append("%s: evidence.question must be a graded question number" % label)
            continue
        quote = evidence.get("quote")
        if not isinstance(quote, str) or not quote:
            reasons.append("%s: evidence.quote must be a non-empty string" % label)
        elif quote not in texts[number]:
            reasons.append("%s: the quote is not part of the answer to question %d" % (label, number))
        else:
            covered.add(number)
    missing = [row["number"] for row in rows if row["number"] not in covered]
    if missing:
        reasons.append("no observation covers question %s" % ", ".join(str(number) for number in missing))
    return reasons


def _fill_observations(observations, entry, rows, now, grade_id=""):
    outcomes = {row["number"]: row["item"].get("outcome") for row in rows}
    filled = []
    for item in observations:
        number = item["evidence"]["question"]
        outcome = outcomes.get(number)
        if outcome == "met":
            passed = True
        elif outcome == "missed":
            passed = False
        else:
            passed = None
        observation = {
            "id": "obs-" + uuid.uuid4().hex[:12],
            "ts": now.isoformat(timespec="seconds"),
            "kind": item["kind"],
            "skill_id": item["skill_id"] if isinstance(item.get("skill_id"), str) else None,
            "statement": item["statement"].strip(),
            "evidence": {
                "attempt": entry.get("id"),
                "question": number,
                "quote": item["evidence"]["quote"],
            },
            "passed": passed,
        }
        if isinstance(grade_id, str) and grade_id:
            observation["grade_id"] = grade_id
        filled.append(observation)
    return filled


def observe_attempt(vault, entry, grade, lesson_text="", complete=None, provider=None, model="",
                    env=None, now=None):
    if not isinstance(entry, dict) or not isinstance(grade, dict):
        return []
    if entry.get("kind") not in OBSERVED_KINDS:
        return []
    rows = _question_rows(entry, grade)
    if not rows:
        return []
    now = now or datetime.now().astimezone()
    complete_fn = _complete_fn(complete, provider, model, env)
    reasons = []
    rejected = False
    for attempt in range(2):
        prompt = _observer_prompt(entry, rows, lesson_text, reasons if attempt else None)
        try:
            data = _split_result(complete_fn(prompt, OBSERVER_SCHEMA))
        except Exception as exc:
            rejected = False
            reasons = [str(exc)]
            continue
        observations = data.get("observations")
        reasons = _observation_reasons(observations, entry, rows)
        if not reasons:
            filled = _fill_observations(observations, entry, rows, now, grade.get("id"))
            if not _append_observations(vault, filled):
                raise ObserverError(OBSERVER_UNSAVED)
            return filled
        rejected = True
    _log("observer gave up on %s: %s" % (entry.get("id"), "; ".join(reasons)))
    raise ObserverError(OBSERVER_REJECTED if rejected else OBSERVER_FAILED)


def intake_replies(text):
    """{question: reply} from intake.md, each question a `## ` heading and the reply under it verbatim."""
    replies = {}
    question = None
    lines = []

    def keep():
        if question is not None and question not in replies:
            replies[question] = "\n".join(lines).strip()

    for line in text.splitlines():
        if line.startswith("## "):
            keep()
            question = line[3:].strip()
            lines = []
        elif question is not None:
            lines.append(line)
    keep()
    return replies


def _stated_reasons(item, replies, skill_ids):
    if not isinstance(item, dict):
        return ["must be an object"]
    reasons = []
    if item.get("kind") != "stated":
        reasons.append("kind must be stated")
    skill_id = item.get("skill_id")
    if skill_id is not None and (not isinstance(skill_id, str) or skill_id not in skill_ids):
        reasons.append("%r is not a skill in the topic's graph.json" % (skill_id,))
    statement = item.get("statement")
    if not isinstance(statement, str) or not statement.strip():
        reasons.append("statement must be a non-empty sentence about the learner")
    evidence = _stated_evidence(item)
    question = evidence.get("question")
    if not isinstance(question, str) or question.strip() not in replies:
        return reasons + ["the question must be a heading in intake.md"]
    quote = evidence.get("quote")
    if not isinstance(quote, str) or not quote.strip():
        reasons.append("the quote must be the learner's exact words")
    elif quote not in replies[question.strip()]:
        reasons.append("the quote is not part of the reply to that question in intake.md")
    return reasons


def _stated_evidence(item):
    evidence = item.get("evidence")
    return evidence if isinstance(evidence, dict) else item


def _stated_observation(item, intake_rel, now):
    evidence = _stated_evidence(item)
    return {
        "id": "obs-" + uuid.uuid4().hex[:12],
        "ts": now.isoformat(timespec="seconds"),
        "kind": "stated",
        "skill_id": item.get("skill_id") if isinstance(item.get("skill_id"), str) else None,
        "statement": item["statement"].strip(),
        "evidence": {
            "source": INTAKE_SOURCE,
            "file": intake_rel,
            "question": evidence["question"].strip(),
            "quote": evidence["quote"],
        },
    }


def _observation_key(item):
    evidence = item.get("evidence") if isinstance(item.get("evidence"), dict) else {}
    statement = item.get("statement")
    question = evidence.get("question")
    return (item.get("kind"), item.get("skill_id"),
            statement.strip() if isinstance(statement, str) else statement,
            question.strip() if isinstance(question, str) else question,
            evidence.get("quote"))


def observe_intake(vault, topic, items, skill_ids, now=None):
    """Check the tutor's intake observations against intake.md and append the valid ones.
    Returns (the observations written, [(number, reasons)] for the rejected ones, the numbers
    skipped because the same observation is already recorded)."""
    now = now or datetime.now().astimezone()
    intake_rel = "%s/learning-records/intake.md" % topic
    try:
        with open(os.path.join(vault, intake_rel), encoding="utf-8") as fh:
            replies = intake_replies(fh.read())
    except OSError:
        replies = {}
    recorded = {_observation_key(item) for item in read_observations(vault)}
    filled, rejected, skipped = [], [], []
    for number, item in enumerate(items, start=1):
        reasons = _stated_reasons(item, replies, skill_ids)
        if reasons:
            rejected.append((number, reasons))
            continue
        observation = _stated_observation(item, intake_rel, now)
        key = _observation_key(observation)
        if key in recorded:
            skipped.append(number)
            continue
        recorded.add(key)
        filled.append(observation)
    if filled and not _append_observations(vault, filled):
        return [], rejected, []
    return filled, rejected, skipped


def _ts(value):
    try:
        return datetime.fromisoformat(str(value)).timestamp()
    except (TypeError, ValueError):
        return None


def _observation_index(observations):
    return {item.get("id"): item for item in observations
            if isinstance(item, dict) and isinstance(item.get("id"), str)}


def _line_id(value, old_ids):
    if isinstance(value, str) and (LINE_ID.match(value) or value in old_ids):
        return value
    return "p-" + uuid.uuid4().hex[:12]


def _normalize_line(line, old_ids=()):
    evidence = line.get("evidence_ids")
    return {
        "id": _line_id(line.get("id"), old_ids),
        "skill_id": line.get("skill_id") if isinstance(line.get("skill_id"), str) else None,
        "text": line.get("text").strip() if isinstance(line.get("text"), str) else "",
        "evidence_ids": [item for item in evidence if isinstance(item, str)] if isinstance(evidence, list) else [],
    }


def _profile_line_ids(profile):
    ids = set()
    for section in SECTIONS:
        for line in (profile or {}).get(section) or []:
            if isinstance(line, dict) and isinstance(line.get("id"), str):
                ids.add(line["id"])
    return ids


def _prune_profile_evidence(old, dropped_ids):
    if not dropped_ids or not isinstance(old, dict):
        return old
    profile = dict(old)
    for section in SECTIONS:
        lines = old.get(section)
        if not isinstance(lines, list):
            continue
        kept = []
        for line in lines:
            if not isinstance(line, dict):
                kept.append(line)
                continue
            evidence = line.get("evidence_ids")
            evidence = evidence if isinstance(evidence, list) else []
            remaining = [obs_id for obs_id in evidence if obs_id not in dropped_ids]
            if not remaining:
                continue
            pruned = dict(line)
            pruned["evidence_ids"] = remaining
            kept.append(pruned)
        profile[section] = kept
    resolved = old.get("resolved")
    if isinstance(resolved, list):
        profile["resolved"] = [item for item in resolved
                               if not (isinstance(item, dict)
                                       and item.get("evidence_id") in dropped_ids)]
    return profile


def _normalize_profile(data, old_ids=()):
    profile = {"updated": None, "knows": [], "misconceptions": [], "habits": [], "said": [], "resolved": []}
    for section in SECTIONS:
        lines = data.get(section)
        if not isinstance(lines, list):
            continue
        for line in lines:
            if isinstance(line, dict):
                profile[section].append(_normalize_line(line, old_ids))
    resolved = data.get("resolved")
    if isinstance(resolved, list):
        for item in resolved:
            if not isinstance(item, dict):
                continue
            profile["resolved"].append({
                "misconception_id": item.get("misconception_id") if isinstance(item.get("misconception_id"), str) else "",
                "reason": item.get("reason") if item.get("reason") in ("passed", "disputed") else "",
                "evidence_id": item.get("evidence_id") if isinstance(item.get("evidence_id"), str) else "",
            })
    return profile


def _newest_evidence(old_line, obs_by_id):
    stamps = []
    for obs_id in old_line.get("evidence_ids") or []:
        item = obs_by_id.get(obs_id)
        stamp = _ts(item.get("ts")) if item else None
        if stamp is not None:
            stamps.append(stamp)
    return max(stamps) if stamps else None


def _profile_reasons(profile, observations, disputes, old):
    reasons = []
    obs_by_id = _observation_index(observations)
    disputes_by_id = {entry.get("id"): entry for entry in disputes if isinstance(entry.get("id"), str)}
    old_ids = _profile_line_ids(old)
    seen_ids = set()
    for section in SECTIONS:
        lines = profile.get(section)
        if not isinstance(lines, list):
            reasons.append("%s must be a list" % section)
            continue
        for line in lines:
            line_id = line.get("id")
            if not isinstance(line_id, str) or not (LINE_ID.match(line_id) or line_id in old_ids):
                reasons.append("%s is not a p- id: p- and 12 hex characters" % (line_id,))
            if line_id in seen_ids:
                reasons.append("profile line id %s appears more than once" % line_id)
            seen_ids.add(line_id)
            if not line.get("text"):
                reasons.append("%s: every line needs a sentence" % line_id)
            ids = line.get("evidence_ids") or []
            if not ids:
                reasons.append("%s: every line needs at least one observation" % line_id)
            for obs_id in ids:
                if obs_id not in obs_by_id:
                    reasons.append("%s: %s is not an observation" % (line_id, obs_id))
    old_lines = {}
    old_labels = {}
    for section, label in (("misconceptions", "misconception"), ("said", "said line")):
        for line in (old or {}).get(section) or []:
            if isinstance(line, dict) and isinstance(line.get("id"), str):
                old_lines[line["id"]] = line
                old_labels[line["id"]] = label
    new_ids = set()
    for section in ("misconceptions", "said"):
        new_ids |= {line.get("id") for line in profile.get(section) or []}
    resolved_by_id = {}
    for item in profile.get("resolved") or []:
        misconception_id = item.get("misconception_id")
        if item.get("reason") not in ("passed", "disputed"):
            reasons.append("resolved %s must have reason passed or disputed" % misconception_id)
            continue
        old_line = old_lines.get(misconception_id)
        if old_line is None:
            reasons.append("resolved %s names no line in the current profile" % misconception_id)
            continue
        resolved_by_id[misconception_id] = item
        obs_id = item.get("evidence_id")
        if item.get("reason") == "passed":
            observation = obs_by_id.get(obs_id)
            if observation is None:
                reasons.append("resolved %s cites %s, which is not an observation" % (misconception_id, obs_id))
                continue
            if observation.get("passed") is not True:
                reasons.append("resolved %s cites %s, which did not pass" % (misconception_id, obs_id))
            if observation.get("skill_id") != old_line.get("skill_id"):
                reasons.append("resolved %s cites an observation of a different skill" % misconception_id)
            stamp = _ts(observation.get("ts"))
            newest = _newest_evidence(old_line, obs_by_id)
            if stamp is None:
                reasons.append("resolved %s cites an observation with no time" % misconception_id)
            elif newest is not None and stamp <= newest:
                reasons.append("resolved %s cites an observation that is not newer than its evidence"
                               % misconception_id)
        else:
            dispute = disputes_by_id.get(obs_id)
            if dispute is None or dispute.get("ref") != misconception_id:
                reasons.append("resolved %s cites no dispute about it" % misconception_id)
    for old_id in old_lines:
        if old_id not in new_ids and old_id not in resolved_by_id:
            reasons.append("%s %s is gone without a resolved entry" % (old_labels[old_id], old_id))
    return reasons


def _profiler_prompt(observations, disputes, profile, retry_reasons=None):
    parts = [
        "You are the edu4self profiler. Rebuild the learner's profile from the observation log about them.",
        "The observations, one JSON object per line:",
    ]
    if observations:
        for item in observations:
            parts.append(json.dumps(item, ensure_ascii=False))
    else:
        parts.append("(none)")
    parts.append("The learner's disputes about the current profile:")
    if disputes:
        for entry in disputes:
            parts.append(json.dumps({"id": entry.get("id"), "ref": entry.get("ref"), "note": entry.get("note")},
                                    ensure_ascii=False))
    else:
        parts.append("(none)")
    parts.append("The current profile:")
    parts.append(json.dumps(profile, ensure_ascii=False, indent=1) if profile else "(none)")
    parts.append("Rules:")
    parts.append("- knows is what the learner can do or has shown they know, misconceptions is wrong ideas they still hold, habits is how they work or answer.")
    parts.append("- said is what the learner told you about themselves, in the intake or in a note: what they know, think they know, find hard, want, or how they work or like to learn. Keep each line close to their words and cite its stated observations.")
    parts.append("- Keep every said line until the learner disputes it.")
    parts.append("- Every line is one plain sentence addressed to the learner as \"you\", and cites evidence_ids from the observations above.")
    parts.append("- An observation with passed null is still undecided (waiting on a follow-up), not a fail.")
    parts.append("- Keep the id of every line that stays. Leave the id out of a new line.")
    parts.append("- When a misconception is fixed, remove it from misconceptions and add to resolved: {\"misconception_id\": its old id, \"reason\": \"passed\", \"evidence_id\": the newer passing observation on the same skill}.")
    parts.append("- When the learner disputes a line, remove it and use reason \"disputed\" with the dispute's inbox id as evidence_id.")
    parts.append("- Keep a misconception that no evidence has fixed or disputed.")
    parts.append("- Never write \"updated\". The engine fills it in.")
    parts.extend(_writing_rules())
    parts.append('Return ONLY a JSON object with "knows", "misconceptions", "habits", "said" and "resolved".')
    if retry_reasons:
        parts.append("Your previous JSON was rejected for these reasons. Fix them and return ONLY valid JSON:\n- "
                     + "\n- ".join(str(reason) for reason in retry_reasons))
    return "\n".join(parts)


def _bounded_observations(observations, old):
    recent_ids = set()
    for item in observations[-MAX_PROFILE_OBS:]:
        if isinstance(item, dict) and isinstance(item.get("id"), str):
            recent_ids.add(item["id"])
    cited = set()
    for section in SECTIONS:
        for line in (old or {}).get(section) or []:
            if not isinstance(line, dict):
                continue
            for obs_id in line.get("evidence_ids") or []:
                if isinstance(obs_id, str):
                    cited.add(obs_id)
    for item in (old or {}).get("resolved") or []:
        if isinstance(item, dict) and isinstance(item.get("evidence_id"), str):
            cited.add(item["evidence_id"])
    selected = []
    seen = set()
    for item in observations:
        if not isinstance(item, dict):
            continue
        obs_id = item.get("id")
        keep = (isinstance(obs_id, str) and (obs_id in recent_ids or obs_id in cited)) \
            or item.get("kind") == "stated"
        if not keep:
            continue
        if isinstance(obs_id, str):
            if obs_id in seen:
                continue
            seen.add(obs_id)
        selected.append(item)
    return selected


def rebuild_profile(vault, complete=None, provider=None, model="", env=None, now=None, on_reject=None):
    now = now or datetime.now().astimezone()
    all_observations = read_observations(vault)
    grades = _read_jsonl(_system_path(vault, "grades.jsonl"))
    observations = active_observations(all_observations, grades)
    active_ids = {item.get("id") for item in observations
                  if isinstance(item, dict) and isinstance(item.get("id"), str)}
    dropped_ids = {item.get("id") for item in all_observations
                   if isinstance(item, dict) and isinstance(item.get("id"), str)
                   and item.get("id") not in active_ids}
    old = read_profile(vault)
    effective_old = _prune_profile_evidence(old, dropped_ids)
    known = _profile_line_ids(effective_old)
    disputes = [entry for entry in _disputes(vault) if entry.get("ref") in known]
    bounded = _bounded_observations(observations, effective_old)
    complete_fn = _complete_fn(complete, provider, model, env)
    reasons = []
    for attempt in range(2):
        prompt = _profiler_prompt(bounded, disputes, effective_old, reasons if attempt else None)
        try:
            data = _split_result(complete_fn(prompt, PROFILE_SCHEMA))
        except Exception as exc:
            reasons = [str(exc)]
            continue
        profile = _normalize_profile(data, _profile_line_ids(effective_old))
        reasons = _profile_reasons(profile, bounded, disputes, effective_old)
        if not reasons:
            profile["updated"] = now.isoformat(timespec="seconds")
            if _write_profile(vault, profile):
                return profile
            return None
    _log("profiler kept the old profile: %s" % "; ".join(reasons))
    if dropped_ids and isinstance(effective_old, dict):
        effective_old["updated"] = now.isoformat(timespec="seconds")
        _write_profile(vault, effective_old)
        if on_reject is not None:
            on_reject()
        return effective_old
    if on_reject is not None:
        on_reject()
    return old


def refresh_profile(vault, cfg, complete=None, env=None, now=None, label="profile"):
    provider = None
    if complete is None:
        provider = llm.resolve_provider(cfg, env=env)
        if provider is None:
            _log("%s recorded, but no LLM provider is ready" % label)
            return None
    model = _fast_model(cfg, provider)
    return rebuild_profile(vault, complete=complete, provider=provider, model=model, env=env, now=now)


def _stamp(now):
    return now.isoformat(timespec="seconds")


def _previous_retry(vault):
    retry = (read_status(vault) or {}).get("retry")
    return retry if isinstance(retry, list) else []


def profile_after_learner_input(vault, cfg, complete=None, env=None, now=None):
    start = now or datetime.now().astimezone()
    try:
        with LearnerLock(vault, wait=600):
            retry = _previous_retry(vault)
            write_status(vault, {"ts": _stamp(start), "running": True, "ok": None, "error": None, "retry": retry})
            error = None
            try:
                written = refresh_profile(vault, cfg, complete=complete, env=env, now=start, label="profile update")
            except Exception as exc:
                _log("profile update failed: %s" % exc)
                written = None
            if written is None:
                error = error or OBSERVER_FAILED
            write_status(vault, {"ts": _stamp(now or datetime.now().astimezone()), "running": False,
                                 "ok": error is None, "error": error, "retry": retry})
            return written or read_profile(vault)
    except TimeoutError:
        write_status(vault, {"ts": _stamp(now or datetime.now().astimezone()), "running": False, "ok": False,
                             "error": "Your profile will update after your next grade.",
                             "retry": _previous_retry(vault)})
        return read_profile(vault)


def profile_payload(vault):
    profile = read_profile(vault)
    entries = {entry.get("id"): entry for entry in _read_jsonl(_system_path(vault, "inbox.jsonl"))
               if isinstance(entry.get("id"), str)}
    evidence = {}
    for item in read_observations(vault):
        obs_id = item.get("id")
        if not isinstance(obs_id, str):
            continue
        value = item.get("evidence") if isinstance(item.get("evidence"), dict) else {}
        quote = value.get("quote") if isinstance(value.get("quote"), str) else ""
        if value.get("source") == INTAKE_SOURCE:
            question = value.get("question") if isinstance(value.get("question"), str) else ""
        elif value.get("source") == NOTE_SOURCE:
            question = "Your note"
        else:
            entry = entries.get(value.get("attempt"))
            number = value.get("question")
            question = _answer_label(entry, number) if entry is not None else "Question %s" % number
        evidence[obs_id] = {"question": question, "quote": quote}
    return {"profile": profile, "evidence": evidence, "status": read_status(vault)}
