import hashlib
import sys
import json
import os
import threading
import time
import uuid
from datetime import datetime

import content
import disputes
import evidence
import learner
import llm
import mastery
import postgrade
import progress
import step_trace

SOCRATIC_SCHEMA = {
    "type": "object",
    "properties": {"probe": {"type": "string"}, "done": {"type": "boolean"}},
    "required": ["probe", "done"],
    "additionalProperties": False,
}

TEACH_SCHEMA = {
    "type": "object",
    "properties": {"teach": {"type": "string"}},
    "required": ["teach"],
    "additionalProperties": False,
}

NO_KEY_MESSAGE = ("This task has no answer key yet, so it can't be graded here. "
                  "Ask your tutor in the terminal to grade it.")
LESSON_TEXT_CAP = 12000


class GraderError(Exception):
    def __init__(self, code, message, reasons=None):
        super().__init__(message)
        self.code = code
        self.reasons = list(reasons or [])


_IN_FLIGHT_LOCK = threading.Lock()
_IN_FLIGHT = {}
_TRACE_TIMELINE_CAP = 8
_OUTPUT_TAIL_CAP = 2500
_CODE_FILE_CAP = 3000
_CODE_BLOCK_CAP = 6000
_TRACE_SUMMARY_CAP = 9000
_LOCK_TIMEOUT_TEXT = "another process is writing grades"


def _provider_message(exc):
    text = str(exc or "").lower()
    if any(hint in text for hint in (
            "signed out", "signed in", "sign in", "sign-in", "sign-out", "signout", "signed_out",
            "not logged in", "log in", "login", "unauthorized", "unauthenticated", "authentication",
            "invalid api key", "auth login", "401", "403")):
        return "Your tutor agent isn't signed in. Sign in and try again."
    if any(hint in text for hint in ("took too long", "timed out", "timeout")):
        return "The model took too long to answer. Try again in a minute."
    if any(hint in text for hint in (
            "not found", "not installed", "not configured", "no llm provider", "isn't installed",
            "no provider")):
        return "Your tutor agent isn't installed or configured."
    if any(hint in text for hint in (
            "rate limit", "rate-limit", "429", "529", "overloaded", "too many requests", "busy")):
        return "The model is busy right now. Try again in a minute."
    return "Couldn't reach the grading model. Try again in a minute."


def _record_grade(vault, request, now):
    event, reasons = evidence.record_grade(vault, request, now)
    waits = 0
    while waits < 2 and reasons and all(_LOCK_TIMEOUT_TEXT in str(r) for r in reasons):
        time.sleep(0.2)
        waits += 1
        event, reasons = evidence.record_grade(vault, request, now)
    return event, reasons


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
        return []
    return entries


def _read_state(vault):
    try:
        with open(os.path.join(vault, "_system", "state.json"), encoding="utf-8") as fh:
            state = json.load(fh)
    except (OSError, ValueError):
        state = {}
    return state if isinstance(state, dict) else {}


def _find_entry(inbox, attempt_id):
    if not isinstance(attempt_id, str):
        return None
    for entry in inbox or []:
        if isinstance(entry, dict) and entry.get("id") == attempt_id:
            return entry
    return None


def _find_task(state, task_id):
    for item in state.get("topics") or []:
        if not isinstance(item, dict):
            continue
        for task in item.get("queue") or []:
            if isinstance(task, dict) and task.get("id") == task_id:
                return task
    return None


def _topic_path(state, topic):
    for item in state.get("topics") or []:
        if isinstance(item, dict) and item.get("id") == topic:
            path = item.get("path")
            if isinstance(path, str):
                return path
            break
    return topic if isinstance(topic, str) else ""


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


def _read_key_text(vault, topic_path, task_id):
    if not isinstance(task_id, str) or not task_id:
        return None
    if not isinstance(topic_path, str):
        topic_path = ""
    path = os.path.join(vault, "_system", "keys", topic_path, task_id + ".md")
    try:
        with open(path, encoding="utf-8") as fh:
            return fh.read()
    except (OSError, UnicodeDecodeError):
        return None


def _has_key_text(vault, topic_path, task_id):
    return bool((_read_key_text(vault, topic_path, task_id) or "").strip())


UNIT_LESSON_FIELDS = {"explain": ("body",), "worked": ("steps",), "predict": ("reveal",), "faded": ("explain",)}


def _unit_lesson_text(vault, rel):
    try:
        unit = content.load_unit(vault, rel)
    except (content.ContentError, OSError):
        return ""
    parts = []
    for step in unit.get("steps") or []:
        if not isinstance(step, dict):
            continue
        for field in UNIT_LESSON_FIELDS.get(step.get("kind"), ()):
            value = step.get(field)
            if isinstance(value, str) and value.strip():
                parts.append(value.strip())
            elif isinstance(value, list):
                lines = [item.strip() for item in value if isinstance(item, str) and item.strip()]
                if lines:
                    parts.append("\n".join(lines))
    return "\n\n".join(parts)[:LESSON_TEXT_CAP]


def _trace_text(vault, task):
    import gate
    href = task.get("href") if isinstance(task, dict) else None
    path = gate._lesson_page_path(vault, href)
    if path is None or not path.lower().endswith((".html", ".htm")):
        return ""
    raw = gate._read_text_file(path)
    if not raw:
        return ""
    return " ".join(text for _start, _end, text in step_trace.figure_texts(raw)).strip()


def _lesson_text(vault, task):
    import gate
    if isinstance(task, dict) and isinstance(task.get("unit"), str):
        text = _unit_lesson_text(vault, task["unit"])
        extra = _trace_text(vault, task)
        if extra:
            text = text + "\n\n" + extra if text else extra
        return text[:LESSON_TEXT_CAP]
    href = task.get("href") if isinstance(task, dict) else None
    path = gate._lesson_page_path(vault, href)
    if path is None:
        return ""
    raw = gate._read_text_file(path)
    if not raw:
        return ""
    return gate._source_text(path, raw)[:LESSON_TEXT_CAP]


def _no_key(vault, state, entry, topic_path, kind, inbox, grades):
    if kind in ("answers", "done"):
        return not _has_key_text(vault, topic_path, entry.get("task"))
    if kind == "recall":
        known = {q.get("id"): q for q in progress.recall_questions(state)}
        ids = entry.get("recall") if isinstance(entry.get("recall"), list) else []
        if not ids:
            return True
        for rid in ids:
            if not isinstance(rid, str):
                return True
            task, _ = progress.parse_auto_recall_id(rid)
            if task is None:
                source = known.get(rid)
                task, _ = _split_key(source.get("key") if isinstance(source, dict) else None)
            if task is None or not _has_key_text(vault, topic_path, task):
                return True
        return False
    if kind == "follow-up":
        original_grade = _latest_attempt_grade(grades, entry.get("ref"))
        question = original_grade.get("follow_up") if isinstance(original_grade, dict) else None
        if not isinstance(question, dict):
            return False
        task, _ = _split_key(question.get("q"))
        return task is not None and not _has_key_text(vault, topic_path, task)
    return False


def _exercise_trace_dir(vault, task):
    rel = task.get("exercise") if isinstance(task, dict) else None
    if not isinstance(rel, str) or not rel:
        return None
    root = os.path.realpath(vault)
    folder = os.path.realpath(os.path.join(root, rel))
    if not folder.startswith(root + os.sep):
        return None
    tdir = os.path.join(folder, "trace")
    if not os.path.isdir(tdir):
        return None
    return tdir


def _trace_records(tdir):
    records = []
    try:
        names = [name for name in sorted(os.listdir(tdir)) if name.endswith(".json")]
    except OSError:
        return records
    for name in names:
        try:
            with open(os.path.join(tdir, name), encoding="utf-8") as fh:
                rec = json.load(fh)
        except (OSError, ValueError):
            continue
        if isinstance(rec, dict):
            records.append(rec)
    return records


def _code_block(code):
    if not isinstance(code, dict):
        return ""
    chunks = []
    for rel in sorted(key for key in code if isinstance(key, str)):
        text = code.get(rel)
        content = text if isinstance(text, str) else ""
        chunks.append("--- %s ---\n%s" % (rel, content[:_CODE_FILE_CAP]))
    return "\n".join(chunks)[:_CODE_BLOCK_CAP]


def _latest_run(records):
    latest = None
    for rec in records:
        if rec.get("kind") == "run":
            latest = rec
    return latest


def _read_trace_summary(vault, task):
    tdir = _exercise_trace_dir(vault, task)
    if tdir is None:
        return ""
    records = _trace_records(tdir)
    timeline = []
    for rec in records:
        kind = rec.get("kind")
        if kind == "run":
            code = rec.get("exit")
            timeline.append("Run %s." % ("passed" if isinstance(code, int) and code == 0 else "failed"))
        elif kind == "hint":
            title = rec.get("title")
            if isinstance(title, str) and title:
                timeline.append("Hint %s opened: %s." % (rec.get("hint"), title[:120]))
            else:
                timeline.append("Hint %s opened." % rec.get("hint"))
    parts = []
    if timeline:
        parts.append("\n".join(timeline[-_TRACE_TIMELINE_CAP:]))
    latest = _latest_run(records)
    if latest is not None:
        output = latest.get("output")
        if isinstance(output, str) and output:
            parts.append("Latest checker output:\n" + output.rstrip()[-_OUTPUT_TAIL_CAP:])
        block = _code_block(latest.get("code"))
        if block:
            parts.append("Latest code:\n" + block)
    return "\n".join(parts)[:_TRACE_SUMMARY_CAP]


def _work_hash(vault, task):
    tdir = _exercise_trace_dir(vault, task)
    if tdir is None:
        return ""
    latest = _latest_run(_trace_records(tdir))
    if latest is None:
        return ""
    code = latest.get("code")
    pairs = []
    if isinstance(code, dict):
        pairs = sorted((str(key), value) for key, value in code.items())
    digest = hashlib.sha1()
    digest.update(json.dumps(pairs, ensure_ascii=False, sort_keys=True).encode("utf-8"))
    digest.update(b"\n")
    digest.update(json.dumps(latest.get("exit"), ensure_ascii=False).encode("utf-8"))
    return digest.hexdigest()


def _fast_model(cfg, provider):
    llm_cfg = cfg.get("llm") if isinstance(cfg, dict) else None
    fast = llm_cfg.get("fast_model") if isinstance(llm_cfg, dict) else ""
    fast = fast if isinstance(fast, str) else ""
    if provider == "claude" and not fast:
        fast = "sonnet"
    return fast


def _when(grade):
    for field in ("answered", "ts"):
        try:
            return mastery.parse_iso(grade.get(field)).timestamp()
        except (TypeError, ValueError):
            continue
    return 0.0


def _latest_attempt_grade(grades, attempt):
    found = [g for g in grades or []
             if isinstance(g, dict) and g.get("type") == "grade" and g.get("attempt") == attempt]
    if not found:
        return None
    return max(enumerate(found), key=lambda pair: (_when(pair[1]), pair[0]))[1]


def _split_completion(result, provider, model):
    if isinstance(result, tuple) and len(result) == 2:
        data, supplied = result
    else:
        data, supplied = result, None
    if not isinstance(supplied, dict):
        supplied = {}
    agent = supplied.get("agent") if isinstance(supplied.get("agent"), str) and supplied.get("agent") else (provider or "edu4self")
    used = supplied.get("model") if isinstance(supplied.get("model"), str) and supplied.get("model") else (model or agent)
    session = supplied.get("session") if isinstance(supplied.get("session"), str) and supplied.get("session") else "grade-" + uuid.uuid4().hex[:8]
    return data, {"agent": agent, "model": used, "session": session}


def _question_item_schema(qid_key, qid_value, point_ids, unsure=True):
    qid_type = "string" if qid_key == "recall" else "integer"
    qid_schema = {"type": qid_type}
    if qid_value is not None:
        qid_schema["enum"] = [qid_value]
    properties = {
        qid_key: qid_schema,
        "points": {
            "type": "object",
            "properties": {pid: {"type": "boolean"} for pid in point_ids},
            "required": list(point_ids),
            "additionalProperties": False,
        },
        "errors": {"type": "array", "items": {"type": "string"}},
        "missing": {
            "type": "object",
            "properties": {pid: {"type": "string"} for pid in point_ids},
            "additionalProperties": False,
        },
    }
    required = [qid_key, "points", "errors"]
    if unsure:
        properties["unsure"] = {"type": "boolean"}
        required.append("unsure")
    return {"type": "object", "properties": properties, "required": required,
            "additionalProperties": False}


def _grade_schema(kind, sections, recall_items=None, regrade=False):
    if kind == "recall":
        items_list = [
            _question_item_schema("recall", item.get("recall"), item.get("points") or [], not regrade)
            for item in (recall_items or [])
            if isinstance(item, dict) and isinstance(item.get("recall"), str)
        ]
        fallback = _question_item_schema("recall", None, [], not regrade)
    else:
        items_list = [
            _question_item_schema("n", section.n, getattr(section, "points", ()) or (), not regrade)
            for section in (sections or [])
        ]
        fallback = _question_item_schema("n", None, [], not regrade)
    if not items_list:
        item_schema = fallback
    elif len(items_list) == 1:
        item_schema = items_list[0]
    else:
        item_schema = {"anyOf": items_list}
    if kind == "answers" and not regrade:
        follow_up = {"anyOf": [
            {"type": "null"},
            {"type": "object",
             "properties": {"n": {"type": "integer"}, "point": {"type": "string"}, "q": {"type": "string"}},
             "required": ["n", "point", "q"],
             "additionalProperties": False},
        ]}
    else:
        follow_up = {"type": "null"}
    schema = {
        "type": "object",
        "properties": {
            "title": {"type": "string"},
            "detail": {"type": "string"},
            "teach": {"anyOf": [{"type": "null"}, {"type": "string"}]},
            "questions": {"type": "array", "items": item_schema},
            "follow_up": follow_up,
        },
        "required": ["title", "detail", "teach", "questions", "follow_up"],
        "additionalProperties": False,
    }
    if regrade:
        del schema["properties"]["follow_up"]
        schema["required"].remove("follow_up")
    return schema


def _open_sections_line(key_text, wanted=None):
    numbers = sorted(section.n for section in content.parse_key(key_text or "")
                     if section.open and (wanted is None or section.n in wanted))
    return "Open sections: " + ", ".join(str(n) for n in numbers) if numbers else None


WRITING_RULES = [
    "How to write every sentence the learner reads (title, detail, teach, missing notes, errors, follow-up and replies):",
    "- Plain, everyday English. Short sentences, one idea each. Common words over jargon; when a term is needed, explain it in a few words.",
    "- Speak to the learner as \"you\", in active voice. Keep the friendly tone of the lesson.",
    "- Name the concrete thing: which part of the answer, which fact, which number.",
    "- No dashes or arrows: use a period or a comma. No filler, no praise openers, no hedging, no metaphors.",
    "- Never show point ids such as 4a or 2c, and never say \"section\". Say \"question 4\" and name the point in words.",
]

RULES_LINE = "Rules the learner accepted for their tutor:"

OPEN_RULES = [
    "- An open section has no single right answer. Its Criteria are qualities a good answer has, and its Reference lists facts the answer may draw on; the learner may know more than the Reference.",
    "- In an open section, judge each criterion with judgment: any sound route, reason or example meets it, including ones the Reference does not mention. Never set a criterion false because the answer took a different route than the Reference.",
    "- In an open section, a claim is an error only when it clearly contradicts a Reference line or is plainly false. Write such an error as the claim, then the Reference fact it contradicts.",
    "- In an open section, when the answer arguably meets a criterion, set it true. Set it false only when you can name what is missing.",
]


def _build_grade_prompt(entry, key_text, trace_text, original_ctx=None, retry_reasons=None,
                        recall_map=None, numbers=None, lesson_text=None, rules=None, regrade=None):
    kind = entry.get("kind")
    fields = entry.get("fields") if isinstance(entry.get("fields"), dict) else {}
    if numbers is not None:
        wanted = set(numbers)
        fields = {key: value for index, (key, value) in enumerate(fields.items(), start=1)
                  if index in wanted}
    label = "Learner's reply" if kind == "follow-up" else "Learner's answers"
    open_line = _open_sections_line(key_text, set(numbers) if numbers is not None else None)
    parts = [
        "You are the edu4self tutor grading one attempt. Grade closed sections strictly against their Required points and open sections with judgment against their Criteria.",
        "Kind: %s" % kind,
        "Task: %s (topic %s)" % (entry.get("task"), entry.get("topic")),
    ]
    if fields:
        parts.append(label + ":")
        parts.extend("- %s: %s" % (key, value) for key, value in fields.items())
    else:
        parts.append(label + ": (none)")
    hints_opened = entry.get("hints_opened")
    if isinstance(hints_opened, list) and hints_opened:
        shown = hints_opened if numbers is None else [n for n in hints_opened if n in set(numbers)]
        if shown:
            parts.append("Hints opened: questions %s." % ", ".join(str(n) for n in shown))
            parts.append("A hint explains its question, so opening one never lowers a grade.")
    if isinstance(regrade, str) and regrade.strip():
        parts.append("The learner disputes this grade: %s" % regrade.strip())
    if trace_text:
        parts.append("Work record:")
        parts.append(trace_text)
    if lesson_text:
        parts.append("The lesson the learner studied:")
        parts.append(lesson_text)
    if isinstance(original_ctx, dict):
        original = original_ctx.get("attempt") if isinstance(original_ctx.get("attempt"), dict) else {}
        grade = original_ctx.get("grade") if isinstance(original_ctx.get("grade"), dict) else {}
        question = original_ctx.get("question") if isinstance(original_ctx.get("question"), dict) else {}
        parts.append("This is a follow-up reply. Grade it together with the original answer.")
        parts.append("Original answer:")
        original_fields = original.get("fields") if isinstance(original.get("fields"), dict) else {}
        if original_fields:
            parts.extend("- %s: %s" % (key, value) for key, value in original_fields.items())
        else:
            parts.append("(none)")
        parts.append("Original checklist:")
        for item in grade.get("questions") or []:
            if isinstance(item, dict):
                parts.append("- %s: points %s, errors %s" % (
                    item.get("q"), json.dumps(item.get("points") or {}, ensure_ascii=False),
                    json.dumps(item.get("errors") or [], ensure_ascii=False)))
        section = original_ctx.get("section")
        number = section.n if section is not None else question.get("q")
        parts.append('Follow-up question (section %s, point %s): "%s"' % (
            number, question.get("point"), question.get("text")))
    parts.append("Answer key (private: grade against its Required points and Criteria, never quote it):")
    parts.append(key_text or "(no answer key text available)")
    if open_line:
        parts.append(open_line)
    parts.append("Rules:")
    parts.append("- Judge every closed section by its Required points and every open section by its Criteria; same meaning in the learner's own words counts.")
    if lesson_text:
        parts.append("- A correct idea in the learner's own words passes, even when it is worded differently from the key or the lesson. Decide every point against the answer key.")
    if open_line:
        parts.extend(OPEN_RULES)
    parts.append('- Put every required point id in "points" as true when met and false when not; never add or drop ids.')
    parts.append('- Put every factual error, wrong claim or missing correction in "errors" as a short string; use [] when none.')
    parts.append('- For every point set to false, write "missing": {"<id>": "<one sentence, at most 140 characters, naming what the answer left out or got wrong, phrased so it does not state the answer key\'s content>"}. Example: "You named the two strengths but not which one rereading raises." Never quote the key.')
    if regrade is None:
        parts.append('- Set "unsure": true ONLY when no required point is missing and no error exists, but one required point is bare, sloppy or unclear. Only an answers attempt may do this.')
        parts.append('- When "unsure" is true, add "follow_up": {"n": <section number>, "point": "<point id>", "q": "<one targeted question, at most 200 characters>"}. Otherwise set "follow_up": null.')
    else:
        parts.append('- Never set "unsure" and never add a follow_up. Judge every point on the answer as it is.')
    parts.append('- Write "teach" when the learner says they do not understand the question or leaves it blank. It holds the idea in plain words, each term defined, and a worked example on a different case than the question, so the next try is still the learner\'s own. A follow-up reply that leaves any point false always needs "teach". Otherwise set "teach": null.')
    parts.append("- A missing required point, a skipped part or any error is a plain not-yet: unsure false.")
    parts.append("- A follow-up reply, a recall attempt and a done attempt never ask a follow-up.")
    parts.append('- Never include "passed", "outcome", "skill" or "level" anywhere.')
    parts.append('- Write "detail", every "missing" note and every error to the learner as "you". Never write "he", "she", "they" or "the learner" about them.')
    if kind == "recall":
        parts.append('Return one question item per recall id, using "recall": <id> instead of "n".')
        for rid, task, number in (recall_map or []):
            parts.append("%s -> %s.md section %d" % (rid, task, number))
    elif kind == "follow-up":
        parts.append("Return exactly one question item for the follow-up section.")
    elif numbers is not None:
        parts.append("Return exactly one question item for each of these questions, in this order: %s. Grade no other question."
                     % ", ".join(str(n) for n in numbers))
    else:
        parts.append("Return one question item per section of the answer key, in section order.")
    parts.extend(WRITING_RULES)
    if regrade is None:
        parts.append('Return ONLY a JSON object with "title" (short), "detail" (short feedback), "teach" (string or null), "questions" and "follow_up".')
    else:
        parts.append('Return ONLY a JSON object with "title" (short), "detail" (short feedback), "teach" (string or null) and "questions".')
    if retry_reasons:
        parts.append("Your previous JSON was rejected for these reasons — fix them and return ONLY valid JSON:\n- "
                     + "\n- ".join(str(reason) for reason in retry_reasons))
    if rules:
        parts.append(RULES_LINE)
        parts.extend("- " + str(rule) for rule in rules)
    return "\n".join(parts)


def _profile_text(vault):
    try:
        import live_help
        return live_help._profile_text(vault)
    except Exception:
        return ""


def _build_teach_prompt(entry, key_text, reasons, profile_text=None):
    fields = entry.get("fields") if isinstance(entry.get("fields"), dict) else {}
    parts = [
        "You are the edu4self tutor. The learner missed these points before, so teach them before the next try.",
        "Task: %s (topic %s)" % (entry.get("task"), entry.get("topic")),
    ]
    if fields:
        parts.append("Learner's answers:")
        parts.extend("- %s: %s" % (key, value) for key, value in fields.items())
    else:
        parts.append("Learner's answers: (none)")
    if profile_text:
        parts.append("The learner's profile:")
        parts.append(profile_text)
    parts.append("Answer key (private: use it to teach, never quote it):")
    parts.append(key_text or "(no answer key text available)")
    parts.append("Missed points:")
    parts.extend("- %s" % reason.replace("teach is required for ", "") for reason in reasons)
    parts.append('Write "teach": the idea in plain words, each term defined, and a worked example on a different case than the question, so the next try is still the learner\'s own. Do not give the answer to this question.')
    parts.append('Return ONLY a JSON object with "teach" (a non-empty string).')
    return "\n".join(parts)


def _teach_only(complete_fn, entry, key_text, reasons, provider, model, profile_text=None):
    prompt = _build_teach_prompt(entry, key_text, reasons, profile_text=profile_text)
    try:
        result = complete_fn(prompt, TEACH_SCHEMA)
    except llm.LlmError as exc:
        if getattr(exc, "kind", "provider") != "format":
            raise GraderError(503, _provider_message(exc), [str(exc)])
        raise GraderError(422, "grade rejected", [str(exc)])
    data, _ = _split_completion(result, provider, model)
    teach = data.get("teach") if isinstance(data, dict) else None
    if not isinstance(teach, str) or not teach.strip() or len(teach) > 1500:
        raise GraderError(422, "grade rejected", ["teach must be a string of 1-1500 characters, or null"])
    return teach


def _build_socratic_prompt(entry, message, history, grade, key_text, profile_text=None):
    parts = [
        "You are the edu4self Socratic tutor, talking with the learner after a grade that was not a pass.",
        "Respond to the learner's message first.",
        "If they ask a question, answer it plainly. If they disagree with the grade, weigh their point honestly: when they are right, say so and name what in their answer already counts; when they are not, explain why in one or two sentences.",
        "Then, if a missed point is still open, ask ONE short guiding question that helps them find it themselves. Never quote the answer key and never give the missing answer outright.",
        "Ground everything in their answers, the grade and the key. Never invent facts about their work.",
        "Task: %s (topic %s)" % (entry.get("task"), entry.get("topic")),
    ]
    fields = entry.get("fields") if isinstance(entry.get("fields"), dict) else {}
    if fields:
        parts.append("Learner's answer:")
        parts.extend("- %s: %s" % (key, value) for key, value in fields.items())
    if profile_text:
        parts.append("The learner's profile:")
        parts.append(profile_text)
    missed = []
    if isinstance(grade, dict):
        for item in grade.get("questions") or []:
            if not isinstance(item, dict):
                continue
            if item.get("outcome") != "met":
                missed.append("%s was %s" % (item.get("q"), item.get("outcome")))
            for error in item.get("errors") or []:
                missed.append("error on %s: %s" % (item.get("q"), error))
    if missed:
        parts.append("Missed or unclear points:")
        parts.extend("- " + line for line in missed)
    if key_text:
        parts.append("Answer key (private, for your judgment only):")
        parts.append(key_text)
        open_line = _open_sections_line(key_text)
        if open_line:
            parts.append(open_line)
            parts.append("Open sections have no single right answer: a sound reason of the learner's own counts, so never steer them toward the Reference's wording.")
    if history:
        parts.append("Earlier turns:")
        for turn in history:
            parts.append("%s: %s" % (turn.get("role"), turn.get("text")))
    parts.append("Learner's message: %s" % message)
    parts.extend(WRITING_RULES)
    parts.append('Reply with ONLY JSON: {"probe": "<your reply: at most three short sentences, ending in at most one question>", "done": false}. Set "done" true only when nothing is left to discuss; the engine also ends after the second turn.')
    return "\n".join(parts)


def _recall_context(vault, state, tc, entry, topic_path):
    known = {q.get("id"): q for q in progress.recall_questions(state)}
    keys = tc.keys if tc is not None else {}
    items = []
    texts = []
    seen = set()
    mapping = []
    for rid in entry.get("recall") or []:
        if not isinstance(rid, str):
            continue
        auto_task, auto_n = progress.parse_auto_recall_id(rid)
        if auto_task is not None:
            task, number = auto_task, auto_n
        else:
            source = known.get(rid)
            if not isinstance(source, dict):
                continue
            task, number = _split_key(source.get("key"))
        if task is None:
            continue
        section = _section(keys.get(task), number)
        items.append({"recall": rid, "points": list(section.points) if section is not None else []})
        mapping.append((rid, task, number))
        if task not in seen:
            seen.add(task)
            text = _read_key_text(vault, topic_path, task)
            if text:
                texts.append(text)
    return items, "\n\n".join(texts), mapping


def _basis(key_text, trace_text=""):
    return hashlib.sha1((key_text or "").encode("utf-8")).hexdigest()


def _hash_answer(text):
    return hashlib.sha256((text or "").strip().encode("utf-8")).hexdigest()


def _answer_text(entry, number):
    fields = entry.get("fields") if isinstance(entry, dict) and isinstance(entry.get("fields"), dict) else {}
    values = list(fields.values())
    if not 0 < number <= len(values):
        return ""
    value = values[number - 1]
    return value if isinstance(value, str) else ""


def _answer_hashes(entry, numbers):
    return {number: _hash_answer(_answer_text(entry, number)) for number in numbers}


def _reusable_questions(grades, inbox, entry, basis, hashes, work=""):
    by_id = {e.get("id"): e for e in inbox if isinstance(e, dict)}
    found = {}
    lead = None
    for grade in reversed(grades):
        if not isinstance(grade, dict) or grade.get("type") != "grade" or grade.get("basis") != basis:
            continue
        if (grade.get("work") or "") != (work or ""):
            continue
        if (grade.get("topic"), grade.get("task"), grade.get("kind")) != (entry.get("topic"), entry.get("task"), entry.get("kind")):
            continue
        earlier = by_id.get(grade.get("attempt"))
        matched = False
        for item in grade.get("questions") or []:
            if not isinstance(item, dict):
                continue
            _, number = _split_key(item.get("q"))
            if number is None or number in found or number not in hashes:
                continue
            earlier_hash = item.get("answer_hash")
            if not isinstance(earlier_hash, str):
                if not isinstance(earlier, dict):
                    continue
                earlier_hash = _hash_answer(_answer_text(earlier, number))
            if earlier_hash == hashes[number]:
                found[number] = {"id": grade.get("id"), "item": item}
                matched = True
        if matched and lead is None:
            lead = grade
    return found, lead


def _reused_item(item, number, hashes):
    question = {"n": number, "points": item.get("points") or {}, "errors": item.get("errors") or [],
                "unsure": item.get("outcome") == "unsure"}
    if item.get("missing"):
        question["missing"] = item["missing"]
    if number in hashes:
        question["answer_hash"] = hashes[number]
    return question


def _reused_marks(task, reused):
    return {"%s#%d" % (task, number): source["id"] for number, source in reused.items()}


def _merge_questions(questions, reused, hashes):
    items = []
    for item in questions or []:
        number = item.get("n") if isinstance(item, dict) else None
        if isinstance(number, int) and not isinstance(number, bool):
            if number in reused:
                continue
            if number in hashes:
                item = dict(item)
                item["answer_hash"] = hashes[number]
        items.append(item)
    for number in sorted(reused):
        items.append(_reused_item(reused[number]["item"], number, hashes))
    items.sort(key=_question_order)
    return items


def _question_order(item):
    number = item.get("n") if isinstance(item, dict) else None
    return number if isinstance(number, int) and not isinstance(number, bool) else 0


def _reuse_request(grade, reused, task, attempt_id, basis, hashes, work=""):
    questions = [_reused_item(reused[number]["item"], number, hashes) for number in sorted(reused)]
    request = {"attempt": attempt_id, "title": grade.get("title"), "detail": grade.get("detail") or "",
               "questions": questions, "basis": basis,
               "reused_questions": _reused_marks(task, reused),
               "grader": dict(grade.get("grader") or {}, session="reuse-" + str(grade.get("id")))}
    if work:
        request["work"] = work
    if isinstance(grade.get("teach"), str):
        request["teach"] = grade.get("teach")
    follow = grade.get("follow_up")
    if isinstance(follow, dict):
        _, number = _split_key(follow.get("q"))
        request["follow_up"] = {"n": number, "point": follow.get("point"), "q": follow.get("text")}
    else:
        request["follow_up"] = None
    ids = {source["id"] for source in reused.values()}
    if len(ids) == 1:
        request["reused"] = ids.pop()
    return request


def _now(task):
    task()


def _active_rules(vault):
    try:
        import overseer
        return overseer.active_texts(vault, "grading")
    except Exception:
        return []


def _learn(vault, event, cfg, complete_fn, env, now):
    postgrade.after_grade(vault, event.get("id"), cfg, complete=complete_fn, env=env, now=now)


def _existing_grade_event(grades, attempt_id):
    existing = _latest_attempt_grade(grades, attempt_id)
    if existing is not None:
        return existing
    for line in reversed(grades):
        if isinstance(line, dict) and line.get("attempt") == attempt_id:
            return line
    for line in reversed(grades):
        if isinstance(line, dict) and line.get("type") == "legacy":
            entry = line.get("entry")
            if isinstance(entry, dict) and entry.get("inbox") == attempt_id:
                return line
    return None


def grade_attempt(vault, attempt_id, cfg, now=None, complete=None, env=None, later=None):
    if not isinstance(attempt_id, str) or not attempt_id.strip():
        raise GraderError(400, "missing or invalid attempt")
    key = (os.path.realpath(vault), attempt_id)
    with _IN_FLIGHT_LOCK:
        slot = _IN_FLIGHT.get(key)
        if slot is None:
            slot = {"event": threading.Event(), "result": None, "error": None}
            _IN_FLIGHT[key] = slot
            owner = True
        else:
            owner = False
    if not owner:
        slot["event"].wait()
        if slot["error"] is not None:
            raise slot["error"]
        return slot["result"]
    try:
        slot["result"] = _grade_attempt_locked(vault, attempt_id, cfg, now, complete, env, later)
        return slot["result"]
    except BaseException as exc:
        slot["error"] = exc
        raise
    finally:
        with _IN_FLIGHT_LOCK:
            if _IN_FLIGHT.get(key) is slot:
                del _IN_FLIGHT[key]
        slot["event"].set()


def _grade_attempt_locked(vault, attempt_id, cfg, now=None, complete=None, env=None, later=None):
    now = now or datetime.now().astimezone()
    cfg = cfg if isinstance(cfg, dict) else {}
    state = _read_state(vault)
    inbox = _read_jsonl(os.path.join(vault, "_system", "inbox.jsonl"))
    grades = _read_jsonl(os.path.join(vault, "_system", "grades.jsonl"))
    try:
        content_map = content.load_content(vault, state)
    except content.ContentError:
        content_map = {}
    entry = _find_entry(inbox, attempt_id)
    if entry is None:
        raise GraderError(404, "attempt not found")
    if any(isinstance(e, dict) and e.get("kind") == "withdraw" and e.get("ref") == attempt_id for e in inbox):
        raise GraderError(409, "attempt was withdrawn")
    kind = entry.get("kind")
    if kind in evidence.NEVER_GRADED:
        raise GraderError(409, "entry is not gradable")
    existing = _existing_grade_event(grades, attempt_id)
    if existing is not None:
        projection = progress.project(state, content_map, inbox, grades, now)
        return {"grade": existing, "progress": projection}
    topic = entry.get("topic")
    topic_path = _topic_path(state, topic)
    if kind != "note" and entry.get("task") != "first-try" and \
            _no_key(vault, state, entry, topic_path, kind, inbox, grades):
        return {"ok": False, "reason": "no_key", "message": NO_KEY_MESSAGE}
    provider = llm.resolve_provider(cfg, env=env)
    if complete is None and provider is None:
        raise GraderError(503, "no LLM provider is ready")
    model = _fast_model(cfg, provider)
    if kind == "note" or entry.get("task") == "first-try":
        grader = {"agent": provider or "edu4self", "model": model or provider or "rule",
                  "session": "grade-" + uuid.uuid4().hex[:8]}
        event, reasons = _record_grade(
            vault, {"attempt": attempt_id, "grader": grader, "ack": True}, now)
        if reasons:
            raise GraderError(422, "grade rejected", reasons)
        projection = progress.project(state, content_map, inbox, grades + [event], now)
        return {"grade": event, "progress": projection}

    tc = content_map.get(topic)
    if tc is None:
        tc = content_map.get(topic_path)
    task = entry.get("task") if isinstance(entry.get("task"), str) else ""
    task_obj = _find_task(state, task)
    trace_text = _read_trace_summary(vault, task_obj)
    work = _work_hash(vault, task_obj)
    original_ctx = None
    recall_map = None
    if kind == "follow-up":
        original = _find_entry(inbox, entry.get("ref"))
        original_grade = _latest_attempt_grade(grades, entry.get("ref"))
        question = original_grade.get("follow_up") if isinstance(original_grade, dict) else None
        if not isinstance(original, dict) or not isinstance(question, dict):
            raise GraderError(409, "entry is not gradable")
        key_task, number = _split_key(question.get("q"))
        keys = tc.keys if tc is not None else {}
        section = _section(keys.get(key_task), number)
        original_ctx = {"attempt": original, "grade": original_grade, "question": question, "section": section}
        sections = [section] if section is not None else []
        key_text = _read_key_text(vault, topic_path, key_task) if key_task else None
    elif kind == "recall":
        recall_items, key_text, recall_map = _recall_context(vault, state, tc, entry, topic_path)
        sections = []
    else:
        keys = tc.keys if tc is not None else {}
        sections = list(keys.get(task, []))
        key_text = _read_key_text(vault, topic_path, task)
    basis = _basis(key_text, trace_text)
    complete_fn = complete or (lambda prompt, body: llm.complete_json(provider, prompt, body, model=model, env=env))
    hashes = {}
    reused = {}
    if kind in ("answers", "done"):
        hashes = _answer_hashes(entry, [section.n for section in sections])
        reused, lead = _reusable_questions(grades, inbox, entry, basis, hashes, work)
        if reused and len(reused) == len(sections):
            request = _reuse_request(lead, reused, task, attempt_id, basis, hashes, work)
            event, reasons = _record_grade(vault, request, now)
            if not reasons:
                (later or _now)(lambda: _learn(vault, event, cfg, complete_fn, env, now))
                updated = _read_jsonl(os.path.join(vault, "_system", "grades.jsonl"))
                return {"grade": event, "progress": progress.project(state, content_map, inbox, updated, now)}
            if all(reason.startswith("teach is required") for reason in reasons):
                request["teach"] = _teach_only(complete_fn, entry, key_text, reasons, provider, model,
                                           _profile_text(vault))
                event, reasons = _record_grade(vault, request, now)
                if reasons:
                    raise GraderError(422, "grade rejected", reasons)
                (later or _now)(lambda: _learn(vault, event, cfg, complete_fn, env, now))
                updated = _read_jsonl(os.path.join(vault, "_system", "grades.jsonl"))
                return {"grade": event, "progress": progress.project(state, content_map, inbox, updated, now)}
            reused = {}
    needed = [section for section in sections if section.n not in reused]
    needed_numbers = [section.n for section in needed]
    lesson_text = _lesson_text(vault, task_obj) if kind in ("answers", "done") else ""
    schema = _grade_schema(kind, needed, recall_items if kind == "recall" else None)
    last_reasons = []
    rule_texts = _active_rules(vault)
    for attempt in range(2):
        prompt = _build_grade_prompt(entry, key_text, trace_text, original_ctx=original_ctx,
                                     retry_reasons=last_reasons if attempt else None, recall_map=recall_map,
                                     numbers=needed_numbers if reused else None,
                                     lesson_text=lesson_text, rules=rule_texts)
        try:
            result = complete_fn(prompt, schema)
        except llm.LlmError as exc:
            if getattr(exc, "kind", "provider") != "format":
                raise GraderError(503, _provider_message(exc), [str(exc)])
            last_reasons = [str(exc)]
            continue
        data, grader = _split_completion(result, provider, model)
        request = dict(data) if isinstance(data, dict) else {}
        if kind in ("answers", "done"):
            request["questions"] = _merge_questions(request.get("questions"), reused, hashes)
        if reused:
            request["reused_questions"] = _reused_marks(task, reused)
        request["attempt"] = attempt_id
        request["grader"] = grader
        request["basis"] = basis
        if work:
            request["work"] = work
        if request.get("follow_up") is None and kind != "answers":
            request.pop("follow_up", None)
        event, reasons = _record_grade(vault, request, now)
        if not reasons:
            (later or _now)(lambda: _learn(vault, event, cfg, complete_fn, env, now))
            updated = _read_jsonl(os.path.join(vault, "_system", "grades.jsonl"))
            projection = progress.project(state, content_map, inbox, updated, now)
            return {"grade": event, "progress": projection}
        if kind in ("answers", "done") and all(
                reason.startswith("teach is required") for reason in reasons):
            request["teach"] = _teach_only(complete_fn, entry, key_text, reasons, provider, model,
                                           _profile_text(vault))
            event, reasons = _record_grade(vault, request, now)
            if not reasons:
                (later or _now)(lambda: _learn(vault, event, cfg, complete_fn, env, now))
                updated = _read_jsonl(os.path.join(vault, "_system", "grades.jsonl"))
                projection = progress.project(state, content_map, inbox, updated, now)
                return {"grade": event, "progress": projection}
        last_reasons = reasons
    raise GraderError(422, "grade rejected", last_reasons)


def _dispute_note(inbox, grade_id):
    for entry in inbox:
        if isinstance(entry, dict) and entry.get("kind") == "dispute" and entry.get("ref") == grade_id:
            note = entry.get("note")
            return note if isinstance(note, str) else ""
    return ""


def _dispute_answered(grades, grade_id):
    return any(isinstance(line, dict) and line.get("regrade_of") == grade_id for line in grades)


def _dispute_won(before, after):
    old = {item.get("q"): item for item in before.get("questions") or [] if isinstance(item, dict)}
    for item in after.get("questions") or []:
        if not isinstance(item, dict):
            continue
        previous = old.get(item.get("q"))
        if previous is not None and evidence.improved(previous, item):
            return True
    return False


def _settle_dispute(vault, grade, grade_id, event, cfg, complete, env, now):
    outcome = "won" if _dispute_won(grade, event) else "stands"
    disputes.put(vault, grade_id, outcome, event.get("id"), now)
    import postgrade
    postgrade.after_grade(vault, event.get("id"), cfg, complete=complete, env=env, now=now)
    return {"state": outcome, "regrade": event}


def regrade_dispute(vault, grade_id, cfg, complete=None, now=None, env=None):
    now = now or datetime.now().astimezone()
    try:
        return _regrade_dispute(vault, grade_id, cfg, complete=complete, now=now, env=env)
    except Exception as exc:
        disputes.put(vault, grade_id, "failed", None, now)
        if sys.stderr is not None:
            sys.stderr.write("regrade failed: %s\n" % exc)
        return {"state": "failed", "regrade": None}


def _regrade_dispute(vault, grade_id, cfg, complete=None, now=None, env=None):
    if not isinstance(grade_id, str) or not grade_id.strip():
        raise GraderError(400, "missing or invalid grade")
    now = now or datetime.now().astimezone()
    cfg = cfg if isinstance(cfg, dict) else {}
    state = _read_state(vault)
    inbox = _read_jsonl(os.path.join(vault, "_system", "inbox.jsonl"))
    grades = _read_jsonl(os.path.join(vault, "_system", "grades.jsonl"))
    grade = next((line for line in grades if isinstance(line, dict)
                  and line.get("type") == "grade" and line.get("id") == grade_id), None)
    if grade is None:
        raise GraderError(404, "grade not found")
    entry = _find_entry(inbox, grade.get("attempt"))
    if entry is None:
        raise GraderError(404, "attempt not found")
    kind = entry.get("kind")
    if kind not in evidence.GRADABLE:
        raise GraderError(409, "entry is not gradable")
    provider = llm.resolve_provider(cfg, env=env)
    if complete is None and provider is None:
        raise GraderError(503, "no LLM provider is ready")
    model = _fast_model(cfg, provider)
    disputes.put(vault, grade_id, "running", None, now)
    try:
        content_map = content.load_content(vault, state)
    except content.ContentError:
        content_map = {}
    topic = entry.get("topic")
    topic_path = _topic_path(state, topic)
    tc = content_map.get(topic)
    if tc is None:
        tc = content_map.get(topic_path)
    task = entry.get("task") if isinstance(entry.get("task"), str) else ""
    task_obj = _find_task(state, task)
    trace_text = _read_trace_summary(vault, task_obj)
    original_ctx = None
    recall_map = None
    recall_items = None
    if kind == "follow-up":
        original = _find_entry(inbox, entry.get("ref"))
        original_grade = _latest_attempt_grade(grades, entry.get("ref"))
        question = original_grade.get("follow_up") if isinstance(original_grade, dict) else None
        if not isinstance(original, dict) or not isinstance(question, dict):
            raise GraderError(409, "entry is not gradable")
        key_task, number = _split_key(question.get("q"))
        keys = tc.keys if tc is not None else {}
        section = _section(keys.get(key_task), number)
        original_ctx = {"attempt": original, "grade": original_grade, "question": question, "section": section}
        sections = [section] if section is not None else []
        key_text = _read_key_text(vault, topic_path, key_task) if key_task else None
    elif kind == "recall":
        recall_items, key_text, recall_map = _recall_context(vault, state, tc, entry, topic_path)
        sections = []
    else:
        keys = tc.keys if tc is not None else {}
        sections = list(keys.get(task, []))
        key_text = _read_key_text(vault, topic_path, task)
    basis = _basis(key_text, trace_text)
    work = _work_hash(vault, task_obj)
    complete_fn = complete or (lambda prompt, body: llm.complete_json(provider, prompt, body, model=model, env=env))
    lesson_text = _lesson_text(vault, task_obj) if kind in ("answers", "done") else ""
    schema = _grade_schema(kind, sections, recall_items, regrade=True)
    rule_texts = _active_rules(vault)
    note = _dispute_note(inbox, grade_id)
    session = "regrade-" + uuid.uuid4().hex[:8]
    last_reasons = []
    for attempt in range(2):
        prompt = _build_grade_prompt(entry, key_text, trace_text, original_ctx=original_ctx,
                                     retry_reasons=last_reasons if attempt else None,
                                     recall_map=recall_map, lesson_text=lesson_text,
                                     rules=rule_texts, regrade=note)
        try:
            result = complete_fn(prompt, schema)
        except llm.LlmError as exc:
            if getattr(exc, "kind", "provider") != "format":
                raise GraderError(503, _provider_message(exc), [str(exc)])
            last_reasons = [str(exc)]
            continue
        data, grader = _split_completion(result, provider, model)
        request = dict(data) if isinstance(data, dict) else {}
        request.pop("follow_up", None)
        request["attempt"] = entry.get("id")
        request["grader"] = dict(grader, session=session)
        request["basis"] = basis
        if work:
            request["work"] = work
        request["regrade_of"] = grade_id
        event, reasons = _record_grade(vault, request, now)
        if not reasons:
            return _settle_dispute(vault, grade, grade_id, event, cfg, complete, env, now)
        if _dispute_answered(_read_jsonl(os.path.join(vault, "_system", "grades.jsonl")), grade_id) or \
                "the dispute for grade %s is already answered" % grade_id in reasons:
            disputes.put(vault, grade_id, "answered", None, now)
            return {"state": "answered", "regrade": None}
        if kind in ("answers", "done") and all(
                reason.startswith("teach is required") for reason in reasons):
            request["teach"] = _teach_only(complete_fn, entry, key_text, reasons, provider, model)
            event, reasons = _record_grade(vault, request, now)
            if not reasons:
                return _settle_dispute(vault, grade, grade_id, event, cfg, complete, env, now)
        last_reasons = reasons
    raise GraderError(422, "regrade rejected", last_reasons)


def socratic_turn(vault, attempt_id, message, history, cfg, complete=None, env=None):
    if not isinstance(attempt_id, str) or not attempt_id.strip():
        raise GraderError(400, "missing or invalid attempt")
    state = _read_state(vault)
    inbox = _read_jsonl(os.path.join(vault, "_system", "inbox.jsonl"))
    entry = _find_entry(inbox, attempt_id)
    if entry is None:
        raise GraderError(404, "attempt not found")
    if not isinstance(message, str) or not message.strip() or len(message) > 4000:
        raise GraderError(400, "message must be 1-4000 characters")
    if not isinstance(history, list) or not all(
            isinstance(turn, dict) and isinstance(turn.get("role"), str) and isinstance(turn.get("text"), str)
            for turn in history):
        raise GraderError(400, "history must be a list of turns with role and text")
    prior = sum(1 for turn in history if turn.get("role") in ("learner", "user"))
    if prior >= 2:
        raise GraderError(400, "maximum 2 Socratic turns per attempt")
    turn = prior + 1
    cfg = cfg if isinstance(cfg, dict) else {}
    provider = llm.resolve_provider(cfg, env=env)
    if complete is None and provider is None:
        raise GraderError(503, "no LLM provider is ready")
    model = _fast_model(cfg, provider)
    grades = _read_jsonl(os.path.join(vault, "_system", "grades.jsonl"))
    grade = _latest_attempt_grade(grades, attempt_id)
    topic = entry.get("topic")
    topic_path = _topic_path(state, topic)
    task = entry.get("task") if isinstance(entry.get("task"), str) else ""
    key_text = _read_key_text(vault, topic_path, task) or ""
    prompt = _build_socratic_prompt(entry, message, history, grade, key_text, _profile_text(vault))
    complete_fn = complete or (lambda body, schema: llm.complete_json(provider, body, schema, model=model, env=env))
    data = None
    last_reasons = []
    for attempt in range(2):
        try:
            result = complete_fn(prompt, SOCRATIC_SCHEMA)
        except llm.LlmError as exc:
            if getattr(exc, "kind", "provider") != "format":
                raise GraderError(503, _provider_message(exc), [str(exc)])
            last_reasons = [str(exc)]
            continue
        value, _ = _split_completion(result, provider, model)
        probe = value.get("probe") if isinstance(value, dict) else None
        if isinstance(probe, str) and probe.strip():
            data = value
            break
        last_reasons = ["probe must be a non-empty string"]
    if data is None:
        raise GraderError(422, "socratic question rejected", last_reasons)
    probe = data["probe"].strip()
    done = bool(data.get("done")) or turn >= 2
    return {"probe": probe, "turn": turn, "done": done}
