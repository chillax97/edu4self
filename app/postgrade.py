import json
import os
import threading
from datetime import datetime

import files
import learner
import llm

PENDING_FILE = "postgrade.json"
RETRY_LIMIT = 3
PROFILE_REJECTED = "the profile didn't check out"
ANSWER_DROPPED = "one answer could not be added to your profile"

WORKER = threading.Lock()
RUNNING = False
AGAIN = False


def _path(vault):
    return os.path.join(vault, "_system", PENDING_FILE)


def _grades(vault):
    return learner._read_jsonl(os.path.join(vault, "_system", "grades.jsonl"))


def _inbox(vault):
    return learner._read_jsonl(os.path.join(vault, "_system", "inbox.jsonl"))


def _through(vault):
    try:
        with open(_path(vault), encoding="utf-8") as fh:
            data = json.load(fh)
    except (OSError, ValueError):
        return None
    if not isinstance(data, dict):
        return None
    value = data.get("through")
    return value if type(value) is int and value >= 0 else None


def _write_through(vault, through):
    path = _path(vault)
    try:
        files.atomic_write_json(path, {"through": through}, indent=None, trailing_newline=False)
    except OSError as exc:
        learner._log("could not write postgrade.json: %s" % exc)


def _inbox_entry(entries, attempt):
    return next((entry for entry in entries if entry.get("id") == attempt), None)


def _latest(lines, attempt):
    import grader
    return grader._latest_attempt_grade(lines, attempt)


def _lesson_text(vault, entry):
    try:
        import grader
        state = grader._read_state(vault)
        return grader._lesson_text(vault, grader._find_task(state, entry.get("task")))
    except Exception:
        return ""


def _complete(cfg, complete, env):
    if complete is not None:
        return complete
    provider = llm.resolve_provider(cfg, env=env)
    if provider is None:
        return None
    model = learner._fast_model(cfg, provider)
    return lambda prompt, schema: llm.complete_json(provider, prompt, schema, model=model, env=env)


def _status(now, running, ok, error, retry):
    return {"ts": now.isoformat(timespec="seconds"), "running": running, "ok": ok,
            "error": error, "retry": retry}


def _retries(status):
    found = []
    for item in (status.get("retry") if isinstance(status, dict) else None) or []:
        if isinstance(item, dict) and isinstance(item.get("attempt"), str):
            tries = item.get("tries")
            found.append({"attempt": item["attempt"], "tries": tries if type(tries) is int and tries > 0 else 1})
    return found


def _update(vault, attempt, event, entries, complete_fn, now):
    entry = _inbox_entry(entries, attempt)
    if event is None or entry is None or entry.get("kind") not in learner.OBSERVED_KINDS:
        return True, []
    try:
        return True, learner.observe_attempt(vault, entry, event, _lesson_text(vault, entry),
                                             complete=complete_fn, now=now)
    except learner.ObserverError as exc:
        return False, str(exc)
    except Exception as exc:
        learner._log("observer failed: %s" % exc)
        return False, learner.OBSERVER_FAILED


def _is_new(line):
    return isinstance(line, dict) and line.get("type") == "grade" and not line.get("reused")


def _run(vault, lines, through, cfg, complete, env, now):
    events = [line for line in lines[through:] if _is_new(line)]
    status = learner.read_status(vault) or {}
    new_attempts = {event.get("attempt") for event in events}
    retry = [item for item in _retries(status) if item["attempt"] not in new_attempts]
    if not events and not retry:
        if through != len(lines):
            _write_through(vault, len(lines))
        return 0
    learner.write_status(vault, _status(now, True, status.get("ok"), None, retry))
    complete_fn = _complete(cfg, complete, env)
    entries = _inbox(vault)
    todo = [(item["attempt"], _latest(lines, item["attempt"]), item["tries"], True) for item in retry]
    todo += [(event.get("attempt"), event, 1, False) for event in events]
    errors = []
    kept = []
    written = []
    needs_rebuild = False
    if any(event.get("regrade_of") for event in events):
        needs_rebuild = True
    for attempt, event, tries, is_retry in todo:
        entry = _inbox_entry(entries, attempt)
        if event is None or entry is None or entry.get("kind") not in learner.OBSERVED_KINDS:
            continue
        if event.get("id") in learner.observed_grade_ids(vault):
            needs_rebuild = True
            continue
        if complete_fn is None:
            ok, result = False, learner.OBSERVER_FAILED
        else:
            ok, result = _update(vault, attempt, event, entries, complete_fn, now)
        if ok:
            written.extend(result)
            continue
        if is_retry:
            tries += 1
            if tries < RETRY_LIMIT:
                kept.append({"attempt": attempt, "tries": tries})
                errors.append(result)
            else:
                errors.append(ANSWER_DROPPED)
        else:
            kept.append({"attempt": attempt, "tries": 1})
            errors.append(result)
    if written or needs_rebuild:
        rejected = []
        try:
            learner.rebuild_profile(vault, complete=complete_fn, now=now,
                                    on_reject=lambda: rejected.append(True))
        except Exception as exc:
            learner._log("profiler failed: %s" % exc)
            errors.append(learner.OBSERVER_FAILED)
        else:
            if rejected:
                errors.append(PROFILE_REJECTED)
    learner.write_status(vault, _status(now, False, not errors, errors[0] if errors else None, kept))
    _write_through(vault, len(lines))
    return len(events)


def _review(vault, cfg, env, now, count):
    if not count:
        return count
    try:
        import overseer
        overseer.review_if_due(vault, cfg, env=env, now=now)
    except Exception as exc:
        learner._log("tutor review failed: %s" % exc)
    return count


def run_pending(vault, cfg, complete=None, env=None, now=None):
    now = now or datetime.now().astimezone()
    try:
        with learner.LearnerLock(vault):
            lines = _grades(vault)
            through = _through(vault)
            if through is None:
                _write_through(vault, len(lines))
                return 0
            count = _run(vault, lines, min(through, len(lines)), cfg, complete, env, now)
    except TimeoutError:
        return 0
    return _review(vault, cfg, env, now, count)


def after_grade(vault, grade_id, cfg, complete=None, env=None, now=None):
    now = now or datetime.now().astimezone()
    try:
        with learner.LearnerLock(vault):
            lines = _grades(vault)
            through = _through(vault)
            if through is None:
                through = next((index for index, line in enumerate(lines) if line.get("id") == grade_id),
                               max(0, len(lines) - 1))
                _write_through(vault, through)
            count = _run(vault, lines, min(through, len(lines)), cfg, complete, env, now)
    except TimeoutError:
        return 0
    return _review(vault, cfg, env, now, count)


def start(vault):
    try:
        with learner.LearnerLock(vault):
            if _through(vault) is None:
                _write_through(vault, len(_grades(vault)))
    except TimeoutError:
        pass


def kick(vault, cfg):
    global RUNNING, AGAIN
    with WORKER:
        if RUNNING:
            AGAIN = True
            return
        RUNNING = True
    threading.Thread(target=_worker, args=(vault, cfg), daemon=True).start()


def _worker(vault, cfg):
    global RUNNING, AGAIN
    while True:
        try:
            run_pending(vault, cfg)
        except Exception as exc:
            learner._log("post-grade work failed: %s" % exc)
        with WORKER:
            if not AGAIN:
                RUNNING = False
                return
            AGAIN = False
