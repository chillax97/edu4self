import hashlib
import json
import os
import uuid
from datetime import datetime

import content
import grader
import learner
import llm

HINT_LOG = "hints.jsonl"
EXPLAIN_LOG = "explains.jsonl"
HINT_LIMIT = 300
EXPLAIN_LIMIT = 1200
OVERLAP_WORDS = 6
PROFILE_CAP = 2000

HINT_SCHEMA = {
    "type": "object",
    "properties": {"hint": {"type": "string"}},
    "required": ["hint"],
    "additionalProperties": False,
}

CHECK_SCHEMA = {
    "type": "object",
    "properties": {"gives_away": {"type": "boolean"}, "reason": {"type": "string"}},
    "required": ["gives_away", "reason"],
    "additionalProperties": False,
}

EXPLAIN_SCHEMA = {
    "type": "object",
    "properties": {"explanation": {"type": "string"}},
    "required": ["explanation"],
    "additionalProperties": False,
}

NO_PROVIDER = "Explain needs an AI provider. Set one in ⚙ Settings."


class LiveHelpError(Exception):
    def __init__(self, code, message):
        super().__init__(message)
        self.code = code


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


def _append(vault, name, entry):
    path = os.path.join(vault, "_system", name)
    try:
        with learner.LearnerLock(vault):
            fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_APPEND, 0o644)
            try:
                os.write(fd, (json.dumps(entry, ensure_ascii=False) + "\n").encode("utf-8"))
            finally:
                os.close(fd)
    except (OSError, TimeoutError) as exc:
        learner._log("could not write %s: %s" % (name, exc))
        return False
    return True


def _entry_id(prefix):
    return prefix + "-" + uuid.uuid4().hex[:12]


def _split_result(result):
    if isinstance(result, tuple) and len(result) == 2 and isinstance(result[0], dict):
        return result[0]
    return result if isinstance(result, dict) else {}


def _profile_text(vault):
    profile = learner.read_profile(vault) or {}
    lines = []
    for name in ("knows", "misconceptions", "habits", "said"):
        for item in profile.get(name) or []:
            if isinstance(item, dict) and isinstance(item.get("text"), str) and item["text"].strip():
                lines.append("- " + item["text"].strip())
    return "\n".join(lines)[:PROFILE_CAP]


def _task_and_state(vault, task_id):
    state = grader._read_state(vault)
    return state, grader._find_task(state, task_id)


def _unit_question(vault, task, n):
    if not isinstance(task, dict) or not isinstance(task.get("unit"), str):
        return None
    try:
        unit = content.load_unit(vault, task["unit"])
    except (content.ContentError, OSError):
        return None
    for step in unit.get("steps") or []:
        if not isinstance(step, dict) or step.get("kind") != "produce":
            continue
        for question in step.get("questions") or []:
            if isinstance(question, dict) and question.get("n") == n:
                return question
    return None


def _submit_list(task, name):
    submit = task.get("submit") if isinstance(task, dict) else None
    values = submit.get(name) if isinstance(submit, dict) else None
    return values if isinstance(values, list) else []


def _question_label(vault, task, n):
    question = _unit_question(vault, task, n)
    if question is not None and isinstance(question.get("prompt"), str) and question["prompt"].strip():
        return question["prompt"].strip()
    fields = _submit_list(task, "fields")
    if 0 < n <= len(fields) and isinstance(fields[n - 1], str) and fields[n - 1].strip():
        return fields[n - 1].strip()
    return "Question %d" % n


def question_numbers(vault, task):
    if not isinstance(task, dict):
        return set()
    if isinstance(task.get("unit"), str):
        try:
            unit = content.load_unit(vault, task["unit"])
        except (content.ContentError, OSError):
            return set()
        numbers = set()
        for step in unit.get("steps") or []:
            if not isinstance(step, dict) or step.get("kind") != "produce":
                continue
            for question in step.get("questions") or []:
                if isinstance(question, dict) and type(question.get("n")) is int:
                    numbers.add(question["n"])
        return numbers
    return set(range(1, len(_submit_list(task, "fields")) + 1))


def _static_hint(vault, task, n):
    question = _unit_question(vault, task, n)
    if question is not None and isinstance(question.get("hint"), str) and question["hint"].strip():
        return question["hint"].strip()
    hints = _submit_list(task, "hints")
    if 0 < n <= len(hints) and isinstance(hints[n - 1], str) and hints[n - 1].strip():
        return hints[n - 1].strip()
    return None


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


def _copies_the_key(hint, key_text, n):
    hint_words = _words(hint)
    key_words = _words(content.key_points_text(key_text, n) or "")
    if len(hint_words) < OVERLAP_WORDS or len(key_words) < OVERLAP_WORDS:
        return False
    known = set(tuple(key_words[i:i + OVERLAP_WORDS]) for i in range(len(key_words) - OVERLAP_WORDS + 1))
    for i in range(len(hint_words) - OVERLAP_WORDS + 1):
        if tuple(hint_words[i:i + OVERLAP_WORDS]) in known:
            return True
    return False


def _cached_hint(vault, topic, task_id, n, key_hash, rule_ids):
    for entry in reversed(_read_jsonl(os.path.join(vault, "_system", HINT_LOG))):
        if entry.get("source") != "personal" or entry.get("key_hash") != key_hash:
            continue
        if (entry.get("topic"), entry.get("task"), entry.get("question")) != (topic, task_id, n):
            continue
        stored = entry.get("rule_ids")
        stored = sorted(item for item in stored if isinstance(item, str)) if isinstance(stored, list) else []
        if stored != rule_ids:
            continue
        text = entry.get("text")
        if isinstance(text, str) and text.strip():
            return text.strip()
    return None


def _active_hint_rules(vault):
    try:
        import overseer
        return overseer.active_rules(vault, "hints")
    except Exception:
        return []


def _rule_texts(rules):
    return [rule["text"] for rule in rules
            if isinstance(rule.get("text"), str) and rule["text"].strip()]


def _hint_prompt(topic, task_id, n, label, lesson_text, profile_text, rules=None):
    parts = [
        "You are the edu4self tutor. The learner is answering a question and asked for a hint.",
        "Task: %s (topic %s)" % (task_id, topic),
        "Question %d: %s" % (n, label),
    ]
    if lesson_text:
        parts.append("The lesson the learner studied:")
        parts.append(lesson_text)
    parts.append("What the learner's profile says about them:")
    parts.append(profile_text or "(nothing yet)")
    parts.append("Write one or two sentences, at most 280 characters, that help this learner make a start.")
    parts.append("Point at what to look for, or which part of the lesson to bring to mind. Never state or paraphrase the answer, and never copy the lesson's sentences. The learner still does the thinking.")
    parts.extend(grader.WRITING_RULES)
    if rules:
        parts.append(grader.RULES_LINE)
        parts.extend("- " + str(rule) for rule in rules)
    parts.append('Return ONLY a JSON object with "hint".')
    return "\n".join(parts)


def _check_prompt(n, label, section, hint):
    return "\n".join([
        "You are the edu4self tutor checking a hint before the learner sees it.",
        "Question %d: %s" % (n, label),
        "The answer key for this question (private):",
        section,
        "The hint:",
        hint,
        'Set "gives_away" true when the hint states or paraphrases any required point, or would let the learner write the answer without thinking it through.',
        'Set "reason" to one short sentence naming what gives it away, or "" when it does not.',
        'Return ONLY a JSON object with "gives_away" and "reason".',
    ])


def hint(vault, topic, task_id, n, cfg, complete=None, now=None):
    now = now or datetime.now().astimezone()
    cfg = cfg if isinstance(cfg, dict) else {}
    state, task = _task_and_state(vault, task_id)
    topic_path = grader._topic_path(state, topic)
    key_text = grader._read_key_text(vault, topic_path, task_id) or ""
    section = content.key_section_text(key_text, n) if key_text else None
    static = _static_hint(vault, task, n)
    provider = None if complete is not None else llm.resolve_provider(cfg)
    ready = complete is not None or provider is not None
    hint_rules = _active_hint_rules(vault)
    rule_ids = sorted(rule["id"] for rule in hint_rules if isinstance(rule.get("id"), str))
    key_hash = hashlib.sha256(section.encode("utf-8")).hexdigest() if section else None
    fallback = "static" if static else "none"
    record = {
        "id": _entry_id("h"),
        "ts": now.isoformat(timespec="seconds"),
        "topic": topic,
        "task": task_id,
        "question": n,
        "key_hash": key_hash,
        "text": static or "",
        "source": fallback,
        "check": None,
        "rejected": None,
        "rejected_text": None,
        "rule_ids": rule_ids,
    }
    if not ready or section is None:
        _append(vault, HINT_LOG, record)
        return {"text": static or "", "source": fallback}
    cached = _cached_hint(vault, topic, task_id, n, key_hash, rule_ids)
    if cached is not None:
        record.update(text=cached, source="personal")
        _append(vault, HINT_LOG, record)
        return {"text": cached, "source": "personal"}

    model = grader._fast_model(cfg, provider)
    complete_fn = complete or (lambda prompt, schema: llm.complete_json(provider, prompt, schema, model=model))
    label = _question_label(vault, task, n)
    lesson_text = grader._lesson_text(vault, task) if task is not None else ""
    prompt = _hint_prompt(topic, task_id, n, label, lesson_text, _profile_text(vault),
                          rules=_rule_texts(hint_rules))
    text = ""
    rejected = None
    try:
        data = _split_result(complete_fn(prompt, HINT_SCHEMA))
        value = data.get("hint")
        if isinstance(value, str) and value.strip():
            text = value.strip()
        else:
            rejected = "error: the hint came back empty"
    except Exception as exc:
        rejected = "error: %s" % exc
    if rejected is None and len(text) > HINT_LIMIT:
        rejected = "too long"
    if rejected is None and _copies_the_key(text, key_text, n):
        rejected = "copies the key"
    check = None
    if rejected is None:
        try:
            verdict = _split_result(complete_fn(_check_prompt(n, label, section, text), CHECK_SCHEMA))
            gives_away = verdict.get("gives_away")
            reason = verdict.get("reason") if isinstance(verdict.get("reason"), str) else ""
            if not isinstance(gives_away, bool):
                rejected = "error: the check gave no verdict"
            else:
                check = {"gives_away": gives_away, "reason": reason}
                if gives_away:
                    rejected = "gives away: %s" % (reason.strip() or "it states what the answer needs")
        except Exception as exc:
            rejected = "error: %s" % exc
    if rejected is None:
        record.update(text=text, source="personal", check=check)
        _append(vault, HINT_LOG, record)
        return {"text": text, "source": "personal"}
    record.update(check=check, rejected=rejected, rejected_text=text or None)
    _append(vault, HINT_LOG, record)
    return {"text": static or "", "source": fallback}


def _explain_prompt(topic, task_id, lesson_text, selection, profile_text, retry_reasons=None):
    parts = [
        "You are the edu4self tutor. The learner is reading a lesson and selected a passage to have it explained.",
        "Task: %s (topic %s)" % (task_id, topic),
    ]
    if lesson_text:
        parts.append("The lesson:")
        parts.append(lesson_text)
    parts.append("What the learner's profile says about them:")
    parts.append(profile_text or "(nothing yet)")
    parts.append("The passage they selected:")
    parts.append(selection)
    parts.append("Explain the passage in plain words, at most 150 words, with one short example. Do not answer the lesson's own questions: the learner still needs to answer those.")
    parts.extend(grader.WRITING_RULES)
    parts.append('Return ONLY a JSON object with "explanation".')
    if retry_reasons:
        parts.append("Your previous reply was rejected for these reasons: " + "; ".join(str(r) for r in retry_reasons)
                     + ". Fix them and return ONLY valid JSON.")
    return "\n".join(parts)


def explain(vault, topic, task_id, selection, cfg, complete=None, now=None):
    now = now or datetime.now().astimezone()
    cfg = cfg if isinstance(cfg, dict) else {}
    if not isinstance(selection, str) or not 2 <= len(selection.strip()) <= 1000:
        raise LiveHelpError(400, "select between 2 and 1000 characters")
    provider = None if complete is not None else llm.resolve_provider(cfg)
    if complete is None and provider is None:
        raise LiveHelpError(503, NO_PROVIDER)
    model = grader._fast_model(cfg, provider)
    complete_fn = complete or (lambda prompt, schema: llm.complete_json(provider, prompt, schema, model=model))
    state, task = _task_and_state(vault, task_id)
    lesson_text = grader._lesson_text(vault, task) if task is not None else ""
    text = selection.strip()
    profile_text = _profile_text(vault)
    answer = None
    reasons = []
    for attempt in range(2):
        prompt = _explain_prompt(topic, task_id, lesson_text, text, profile_text, reasons if attempt else None)
        try:
            data = _split_result(complete_fn(prompt, EXPLAIN_SCHEMA))
        except Exception as exc:
            reasons = ["the model call failed: %s" % exc]
            continue
        value = data.get("explanation")
        if isinstance(value, str) and value.strip() and len(value.strip()) <= EXPLAIN_LIMIT:
            answer = value.strip()
            break
        reasons = ["the explanation must be a string of 1 to %d characters" % EXPLAIN_LIMIT]
    if answer is None:
        raise LiveHelpError(502, "Explain did not come back. Try again.")
    _append(vault, EXPLAIN_LOG, {
        "id": _entry_id("x"),
        "ts": now.isoformat(timespec="seconds"),
        "topic": topic,
        "task": task_id,
        "selection": text,
        "text": answer,
    })
    return {"text": answer}
