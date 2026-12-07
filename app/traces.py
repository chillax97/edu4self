import json
import os
from datetime import datetime

import activity
import edu_trace
from vault import read_text

TRACE_MARK = "edu4self_trace"
STUCK_RUNS = edu_trace.STUCK_RUNS
fails_in_a_row = edu_trace.fails_in_a_row
parse_hints = edu_trace.parse_hints
hints_opened = edu_trace.hints_opened


def exercise_dir(vault, task):
    """The task's exercise folder inside the vault, or None. Never outside it, never into _system."""
    rel = task.get("exercise") if task else None
    if not isinstance(rel, str) or not rel or rel.startswith("/"):
        return None
    parts = [p for p in rel.split("/") if p]
    if not parts or parts[0] == "_system" or any(p.startswith(".") for p in parts):
        return None
    target = os.path.realpath(os.path.join(vault.root, *parts))
    root = os.path.realpath(vault.root)
    return target if target.startswith(root + os.sep) and os.path.isdir(target) else None


def hints_for(vault, task):
    folder = exercise_dir(vault, task)
    path = os.path.join(folder, "HINTS.md") if folder else None
    if not path or not os.path.isfile(path):
        return None
    opened = hints_opened(folder)
    hints = parse_hints(read_text(path))
    for h in hints:
        h["opened"] = opened.get(h["n"])
        if not h["opened"]:
            del h["body"]                 # a hint is only sent once it's opened, and opening it is noted
    return hints


def open_hint(vault, task, n):
    folder = exercise_dir(vault, task)
    hints = parse_hints(read_text(os.path.join(folder, "HINTS.md")))
    hint = next((h for h in hints if h["n"] == n), None)
    if not hint:
        raise ValueError("no hint %r for this task" % n)
    if n not in hints_opened(folder):
        tdir = os.path.join(folder, "trace")
        os.makedirs(tdir, exist_ok=True)
        now = datetime.now().astimezone()
        with open(edu_trace.free_name(tdir, edu_trace.stamp(now), "hint-%d" % n), "w", encoding="utf-8") as fh:
            json.dump({TRACE_MARK: 1, "kind": "hint", "ts": now.isoformat(timespec="seconds"), "task": task.get("id"),
                       "hint": n, "title": hint["title"]}, fh, ensure_ascii=False, indent=1)
    hint["opened"] = hints_opened(folder).get(n)
    return hint


def attempts(vault, task):
    """The exercise's work record as a timeline for the learner: each run (passed or not, and the time since
    the run before) and each hint opened, in time order. Plus the stuck nudge: after STUCK_RUNS failing runs
    in a row, the next hint not opened yet. Reads only; nothing here writes."""
    folder = exercise_dir(vault, task)
    if not folder:
        return None
    tdir, events, exits, prev = os.path.join(folder, "trace"), [], [], None
    for name in sorted(os.listdir(tdir)) if os.path.isdir(tdir) else []:
        if not name.endswith(".json"):
            continue
        try:
            rec = json.loads(read_text(os.path.join(tdir, name)))
        except ValueError:
            continue
        if not isinstance(rec, dict) or not rec.get(TRACE_MARK):
            continue
        if rec.get("kind") == "run":
            code = rec.get("exit") if isinstance(rec.get("exit"), int) else 1
            t = activity.local_dt(rec.get("ts") or "")
            events.append({"kind": "run", "ts": rec.get("ts"), "passed": code == 0,
                           "since": round((t - prev).total_seconds()) if t and prev else None})
            exits.append(code)
            prev = t or prev
        elif rec.get("kind") == "hint":
            events.append({"kind": "hint", "ts": rec.get("ts"), "n": rec.get("hint"), "title": str(rec.get("title") or "")[:120]})
    fails = fails_in_a_row(exits)
    hints = hints_for(vault, task) or []
    nxt = next(({"n": h["n"], "title": h["title"]} for h in hints if not h["opened"]), None)
    return {"task": task.get("id"), "events": events, "fails_in_a_row": fails, "stuck": fails >= STUCK_RUNS,
            "next_hint": nxt, "has_hints": bool(hints)}


def stuck_tasks(vault, state):
    """{task id: {fails, next_hint}} for open tasks whose last STUCK_RUNS+ runs all failed."""
    out = {}
    for t in state.get("topics", []):
        for q in t.get("queue", []):
            if q.get("status") == "todo" and q.get("exercise"):
                a = attempts(vault, q)
                if a and a["stuck"]:
                    out[q["id"]] = {"fails": a["fails_in_a_row"], "next_hint": a["next_hint"]}
    return out


def trace_files(vault):
    """Every file the work record wrote: (path, kind), in vault folders named trace/."""
    out = []
    for base, dirs, files in os.walk(vault.root):
        dirs[:] = [d for d in dirs if not d.startswith(".") and not (base == vault.root and d == "_system")]
        if os.path.basename(base) != "trace":
            continue
        for name in sorted(files):
            if not name.endswith(".json"):
                continue
            path = os.path.join(base, name)
            try:
                rec = json.loads(read_text(path))
            except (OSError, ValueError):
                continue
            if isinstance(rec, dict) and rec.get(TRACE_MARK):
                out.append((path, rec.get("kind")))
    return out


def trace_summary(vault):
    files = trace_files(vault)
    return {"runs": len([f for f in files if f[1] == "run"]), "hints": len([f for f in files if f[1] == "hint"]),
            "exercises": len({os.path.dirname(os.path.dirname(f[0])) for f in files}),
            "bytes": sum(os.path.getsize(f[0]) for f in files)}


def delete_traces(vault):
    """Delete only files the work record wrote; an emptied trace/ folder goes too."""
    files = trace_files(vault)
    for path, _ in files:
        os.remove(path)
    for d in {os.path.dirname(p) for p, _ in files}:
        try:
            os.rmdir(d)
        except OSError:
            pass
    return len(files)
