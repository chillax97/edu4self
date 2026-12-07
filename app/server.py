#!/usr/bin/env python3
"""edu4self dashboard server.

Serves the dashboard at http://127.0.0.1:4747, exposes the learning state as JSON,
and appends the learner's submissions to an inbox that Claude reads and grades.

Python 3.9+ standard library only. Binds to 127.0.0.1, never to the network.

The code (this folder) and the learner's data (the vault) live apart, so updating the
code never touches the data. The vault is picked with --vault or EDU4SELF_VAULT.

Files it reads:   _system/state.json (written by Claude), _system/config.json, topic folders.
Files it writes:  _system/inbox.jsonl and _system/blocks.jsonl (append-only),
                  _system/config.json (from the Settings panel),
                  _system/progress.json (a schema-2 vault's computed progress). Nothing else.
"""
import argparse
import copy
import hashlib
import html
import json
import mimetypes
import os
import posixpath
import re
import socketserver
import sys
import threading
import urllib.parse
import uuid
from datetime import datetime
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

APP = os.path.dirname(os.path.abspath(__file__))
DASH = os.path.join(APP, "static")
sys.path.insert(0, APP)
import activity  # noqa: E402
import content
import edu_trace  # noqa: E402  (app/edu_trace.py: what a checker run saves for the tutor)
import evidence
import grader
import keepsakes
import llm
import mastery
import migrate
import progress

# The dashboard page itself: scripts only from this server (so nothing in a theme can run), styles and
# images from here or inline/data:, audio from anywhere (a radio station the learner picks).
PAGE_CSP = ("default-src 'self'; script-src 'self'; style-src 'self' 'unsafe-inline'; img-src 'self' data: blob:; "
            "font-src 'self' data:; media-src 'self' blob:; connect-src 'self'; object-src 'none'; "
            "frame-src 'self'; base-uri 'none'; form-action 'self'")
VERSION = "2.0.0"

HOST = "127.0.0.1"
MAX_BODY = 64 * 1024
KINDS = {"answers", "done", "note", "recall", "follow-up"}   # follow-up: the reply to the one question a grade asked
CONFIDENCE = ("guessed", "shaky", "solid")   # "How sure are you?" on the submit form, asked for answers and done
INBOX_LOCK = threading.Lock()
BLOCKS_LOCK = threading.Lock()
CONFIG_LOCK = threading.Lock()

# Set by configure(); module-level so the handler and the tests share them.
ROOT = SYSTEM = STATE = INBOX = BLOCKS = CONFIG = GRADES = GRADING = PROGRESS = None
PORT = 4747
ALLOWED_HOSTS = set()
ALLOWED_ORIGINS = set()


def configure(vault, port):
    """Point the server at a vault folder and a port."""
    global ROOT, SYSTEM, STATE, INBOX, BLOCKS, CONFIG, GRADES, GRADING, PROGRESS, PORT, ALLOWED_HOSTS, ALLOWED_ORIGINS, KEEPSAKES
    ROOT = os.path.abspath(os.path.expanduser(vault))
    SYSTEM = os.path.join(ROOT, "_system")
    STATE = os.path.join(SYSTEM, "state.json")
    INBOX = os.path.join(SYSTEM, "inbox.jsonl")
    BLOCKS = os.path.join(SYSTEM, "blocks.jsonl")
    CONFIG = os.path.join(SYSTEM, "config.json")
    GRADES = os.path.join(SYSTEM, "grades.jsonl")
    GRADING = os.path.join(SYSTEM, "grading")
    PROGRESS = os.path.join(SYSTEM, "progress.json")
    KEEPSAKES = os.path.join(SYSTEM, "keepsakes.json")
    PORT = int(port)
    ALLOWED_HOSTS = {"127.0.0.1:%d" % PORT, "localhost:%d" % PORT}
    ALLOWED_ORIGINS = {"http://" + h for h in ALLOWED_HOSTS}
    install_trace_helper()
    llm.configure(ROOT, now_iso, lambda: evidence.pending(inbox_entries(), read_jsonl(GRADES)))


# ---------------------------------------------------------------- settings
# Everything a learner may want to change without code. The dashboard's Settings panel edits it;
# people can also edit _system/config.json by hand. Missing keys fall back to these defaults.
DEFAULT_CONFIG = {
    "name": "",                     # what the dashboard calls you; empty = state.json "learner"
    "goals": {"day_minutes": 60, "week_days": 4},
    "blocks": {
        "presets": [25, 50, 90],
        "kinds": [
            {"id": "lessons", "label": "Lessons", "color": "lesson"},
            {"id": "practice", "label": "Practice", "color": "mock", "minutes": 60},
            {"id": "reading", "label": "Reading", "color": "reading"},
            {"id": "free", "label": "Free", "color": "probe"},
            {"id": "play", "label": "Play", "color": "checkpoint"},
        ],
    },
    "streak": {"rest_days": []},    # weekdays ("mon".."sun") that neither break nor add to the streak; a block there still counts
    "water": {"every": 15},         # minutes between glasses during a block: 15, 30 or 0 (off)
    "obsidian": {"enabled": False, "vault": ""},
    "llm": {"provider": "auto", "fast_model": "", "deep_model": ""},
}
WEEKDAYS = ("mon", "tue", "wed", "thu", "fri", "sat", "sun")
COLOR_TOKENS = {"lesson", "probe", "checkpoint", "reading", "project", "mock", "coral", "amber", "green"}
HEX = re.compile(r"^#[0-9a-fA-F]{6}$")
ID = re.compile(r"^[a-z][a-z0-9_-]{0,23}$")


def _text(v, limit, what):
    if not isinstance(v, str) or len(v) > limit:
        raise ValueError("%s must be text of at most %d characters" % (what, limit))
    return v.strip()


def _int(v, lo, hi, what):
    if not isinstance(v, int) or isinstance(v, bool) or not lo <= v <= hi:
        raise ValueError("%s must be a whole number from %d to %d" % (what, lo, hi))
    return v


def _water_every(v):
    if not isinstance(v, int) or isinstance(v, bool) or v not in (0, 15, 30):
        raise ValueError("water reminder must be 0 (off), 15 or 30 minutes")
    return v


def _rest_days(v):
    if not isinstance(v, list):
        raise ValueError("rest days must be a list of weekdays: %s" % ", ".join(WEEKDAYS))
    days = set()
    for d in v:
        d = d.strip().lower() if isinstance(d, str) else d
        if d not in WEEKDAYS:
            raise ValueError("rest days are weekdays written %s" % ", ".join(WEEKDAYS))
        days.add(d)
    if len(days) == len(WEEKDAYS):
        raise ValueError("rest days: leave at least one day that counts")
    return [d for d in WEEKDAYS if d in days]


def clean_config(body):
    """Validate a full config object. Raises ValueError with a message a person can act on."""
    if not isinstance(body, dict):
        raise ValueError("settings must be an object")
    c = merged_config(body)
    for section in ("goals", "blocks", "streak", "water", "obsidian", "llm"):
        if not isinstance(c[section], dict):
            raise ValueError("settings section %s must be an object" % section)
    out = {
        "name": _text(c["name"], 60, "name"),
        "goals": {"day_minutes": _int(c["goals"].get("day_minutes"), 10, 960, "daily goal"),
                  "week_days": _int(c["goals"].get("week_days"), 1, 7, "weekly goal")},
        "water": {"every": _water_every(c["water"].get("every"))},
        "streak": {"rest_days": _rest_days(c["streak"].get("rest_days", []) if isinstance(c["streak"], dict) else None)},
    }
    b = c["blocks"]
    presets = b.get("presets")
    if not isinstance(presets, list) or not 1 <= len(presets) <= 4:
        raise ValueError("block presets: give 1 to 4 durations")
    kinds = b.get("kinds")
    if not isinstance(kinds, list) or not 1 <= len(kinds) <= 8:
        raise ValueError("block kinds: give 1 to 8")
    seen, ck = set(), []
    for k in kinds:
        if not isinstance(k, dict) or not isinstance(k.get("id"), str) or not ID.match(k["id"]):
            raise ValueError("block kind ids are lowercase letters, digits, - or _ (max 24)")
        if k["id"] in seen:
            raise ValueError("block kind %s appears twice" % k["id"])
        seen.add(k["id"])
        color = k.get("color", "lesson")
        if color not in COLOR_TOKENS and not (isinstance(color, str) and HEX.match(color)):
            raise ValueError("block kind %s: color must be #rrggbb or one of %s" % (k["id"], ", ".join(sorted(COLOR_TOKENS))))
        item = {"id": k["id"], "label": _text(k.get("label") or k["id"], 24, "block label") or k["id"], "color": color}
        if k.get("minutes") not in (None, "", 0):
            item["minutes"] = _int(k["minutes"], 1, 240, "block minutes")
        ck.append(item)
    out["blocks"] = {"presets": [_int(p, 1, 240, "preset") for p in presets], "kinds": ck}
    o = c["obsidian"]
    out["obsidian"] = {"enabled": bool(o.get("enabled")), "vault": _text(o.get("vault") or "", 120, "Obsidian vault name")}
    l = c["llm"] if isinstance(c["llm"], dict) else {}
    if l.get("provider") not in llm.CONFIG_PROVIDERS:
        raise ValueError("llm provider must be one of %s" % ", ".join(llm.CONFIG_PROVIDERS))
    out["llm"] = {"provider": l["provider"], "fast_model": _text(l.get("fast_model") or "", 80, "fast model"),
                  "deep_model": _text(l.get("deep_model") or "", 80, "deep model")}
    return out


def merged_config(user):
    """Defaults, overlaid one level deep with what the user set."""
    c = copy.deepcopy(DEFAULT_CONFIG)
    for k, v in (user or {}).items():
        if k in c and isinstance(c[k], dict) and isinstance(v, dict):
            c[k].update(v)
        elif k in c:
            c[k] = v
    return c


def load_config():
    """The effective config. A broken file never breaks the dashboard: it falls back to defaults."""
    raw = read_text(CONFIG)
    if not raw.strip():
        return merged_config({}), None
    try:
        return clean_config(json.loads(raw)), None
    except ValueError as exc:
        return merged_config({}), "config.json ignored: %s" % exc


def save_config(cfg):
    with CONFIG_LOCK:
        tmp = CONFIG + ".tmp"
        with open(tmp, "w", encoding="utf-8") as fh:
            json.dump(cfg, fh, indent=2, ensure_ascii=False)
            fh.write("\n")
        os.replace(tmp, CONFIG)


def block_kinds():
    return {k["id"] for k in load_config()[0]["blocks"]["kinds"]}


def now_iso():
    return datetime.now().astimezone().isoformat(timespec="seconds")


# ---------------------------------------------------------------- the work record (see edu_trace.py)
# A checker run saves its output and the learner's code into <exercise>/trace/; a hint opened in the
# dashboard is saved there too. The tutor reads the folder when the task is handed in.
TRACE_MARK = "edu4self_trace"
STUCK_RUNS = edu_trace.STUCK_RUNS
fails_in_a_row = edu_trace.fails_in_a_row
parse_hints = edu_trace.parse_hints
hints_opened = edu_trace.hints_opened


def install_trace_helper():
    """Copy edu_trace.py into <vault>/_system/, where every checker looks for it, and note the dashboard's address."""
    try:
        with open(os.path.join(APP, "edu_trace.py"), encoding="utf-8") as fh:
            src = fh.read()
        dest = os.path.join(SYSTEM, "edu_trace.py")
        if os.path.isdir(SYSTEM) and (not os.path.isfile(dest) or read_text(dest) != src):
            with open(dest, "w", encoding="utf-8") as fh:
                fh.write(src)
        if os.path.isdir(SYSTEM):                     # where a stuck checker sends the learner (edu_trace.dashboard_link)
            want = json.dumps({"url": "http://127.0.0.1:%d/" % PORT})
            addr = os.path.join(SYSTEM, "dashboard.json")
            try:
                with open(addr, encoding="utf-8") as fh:
                    have = fh.read()
            except OSError:
                have = None
            if have != want:
                with open(addr, "w", encoding="utf-8") as fh:
                    fh.write(want)
    except OSError:
        pass


def find_task_topic(state, task_id):
    for t in state.get("topics", []):
        for q in t.get("queue", []):
            if q.get("id") == task_id:
                return t, q
    return None, None


def find_task(state, task_id):
    return find_task_topic(state, task_id)[1]


def unit_payload(state, task_id):
    topic, task = find_task_topic(state, task_id)
    if task is None:
        return 404, {"error": "task not found"}
    rel = task.get("unit")
    if "unit" in task and rel is not None:
        try:
            unit = content.load_unit(ROOT, rel)
        except content.ContentError as exc:
            return 422, {"error": "invalid unit", "reasons": exc.problems}
        return 200, {"mode": "unit", "topic": topic.get("id"), "task": task_id, "unit": unit,
                     "submit": task.get("submit"), "exercise": task.get("exercise"),
                     "calculator": task.get("calculator") is True, "kind": task.get("kind")}
    href = task.get("href") if isinstance(task.get("href"), str) else None
    if href and href.endswith((".html", ".htm")):
        content_type = "html"
    elif href and href.endswith(".md"):
        content_type = "markdown"
    else:
        content_type = "none"
    embed_href = href + ("&" if "?" in href else "?") + "embed=1" \
        if content_type in ("html", "markdown") else None
    return 200, {"mode": "legacy", "topic": topic.get("id"), "task": task_id, "kind": task.get("kind"),
                 "title": task.get("title"), "label": task.get("label") or "", "why": task.get("why") or "",
                 "effort": task.get("effort") or "", "rules": task.get("rules") or "", "href": href,
                 "embed_href": embed_href, "content_type": content_type, "submit": task.get("submit"),
                 "exercise": task.get("exercise"), "calculator": task.get("calculator") is True}


def exercise_dir(task):
    """The task's exercise folder inside the vault, or None. Never outside it, never into _system."""
    rel = task.get("exercise") if task else None
    if not isinstance(rel, str) or not rel or rel.startswith("/"):
        return None
    parts = [p for p in rel.split("/") if p]
    if not parts or parts[0] == "_system" or any(p.startswith(".") for p in parts):
        return None
    target = os.path.realpath(os.path.join(ROOT, *parts))
    root = os.path.realpath(ROOT)
    return target if target.startswith(root + os.sep) and os.path.isdir(target) else None


def hints_for(task):
    folder = exercise_dir(task)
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


def open_hint(task, n):
    folder = exercise_dir(task)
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


def attempts(task):
    """The exercise's work record as a timeline for the learner: each run (passed or not, and the time since
    the run before) and each hint opened, in time order. Plus the stuck nudge: after STUCK_RUNS failing runs
    in a row, the next hint not opened yet. Reads only; nothing here writes."""
    folder = exercise_dir(task)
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
    hints = hints_for(task) or []
    nxt = next(({"n": h["n"], "title": h["title"]} for h in hints if not h["opened"]), None)
    return {"task": task.get("id"), "events": events, "fails_in_a_row": fails, "stuck": fails >= STUCK_RUNS,
            "next_hint": nxt, "has_hints": bool(hints)}


def stuck_tasks(state):
    """{task id: {fails, next_hint}} for open tasks whose last STUCK_RUNS+ runs all failed."""
    out = {}
    for t in state.get("topics", []):
        for q in t.get("queue", []):
            if q.get("status") == "todo" and q.get("exercise"):
                a = attempts(q)
                if a and a["stuck"]:
                    out[q["id"]] = {"fails": a["fails_in_a_row"], "next_hint": a["next_hint"]}
    return out


def trace_files():
    """Every file the work record wrote: (path, kind), in vault folders named trace/."""
    out = []
    for base, dirs, files in os.walk(ROOT):
        dirs[:] = [d for d in dirs if not d.startswith(".") and not (base == ROOT and d == "_system")]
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


def trace_summary():
    files = trace_files()
    return {"runs": len([f for f in files if f[1] == "run"]), "hints": len([f for f in files if f[1] == "hint"]),
            "exercises": len({os.path.dirname(os.path.dirname(f[0])) for f in files}),
            "bytes": sum(os.path.getsize(f[0]) for f in files)}


def delete_traces():
    """Delete only files the work record wrote; an emptied trace/ folder goes too."""
    files = trace_files()
    for path, _ in files:
        os.remove(path)
    for d in {os.path.dirname(p) for p, _ in files}:
        try:
            os.rmdir(d)
        except OSError:
            pass
    return len(files)


def read_text(path, limit=None):
    try:
        with open(path, encoding="utf-8") as fh:
            return fh.read(limit) if limit else fh.read()
    except (OSError, UnicodeDecodeError):
        return ""


def frontmatter(text):
    if not text.startswith("---"):
        return {}
    end = text.find("\n---", 3)
    meta = {}
    for line in text[3:end].splitlines():
        key, sep, value = line.partition(":")
        if sep and not line.startswith(" "):
            meta[key.strip()] = value.strip()
    return meta


def html_title(path):
    m = re.search(r"<title>(.*?)</title>", read_text(path, 4096), re.S | re.I)
    return html.unescape(re.sub(r"\s+", " ", m.group(1)).strip()) if m else os.path.basename(path)


def listing(folder, exts):
    try:
        names = sorted(n for n in os.listdir(folder) if not n.startswith(".") and n.endswith(exts))
    except OSError:
        return []
    return names


# ---------------------------------------------------------------- derived data

def local_topic(topic):
    """Facts computed from the topic folder, so counts can never drift from disk."""
    base = os.path.join(ROOT, topic["path"])
    rel = topic["path"]

    def item(sub, name):
        path = os.path.join(base, sub, name)
        return {"file": name, "title": html_title(path), "href": "/vault/%s/%s/%s" % (rel, sub, name)}

    probes = listing(os.path.join(base, "probes"), ".md")
    probes_done = 0
    for name in probes:
        status = frontmatter(read_text(os.path.join(base, "probes", name), 2048)).get("status", "open")
        if not status.startswith("open"):
            probes_done += 1
    glossary = read_text(os.path.join(base, "GLOSSARY.md"))
    return {
        "stats": {
            "lessons": len(listing(os.path.join(base, "lessons"), ".html")),
            "probes_done": probes_done,
            "probes_total": len(probes),
            "records": len(listing(os.path.join(base, "learning-records"), ".md")),
            "glossary": len(re.findall(r"^\*\*[^*\n]+\*\*:\s*$", glossary, re.M)),
        },
        "library": {
            "lessons": [item("lessons", n) for n in listing(os.path.join(base, "lessons"), ".html")],
            "reference": [item("reference", n) for n in listing(os.path.join(base, "reference"), ".html")],
        },
    }


def linked_topic(link):
    """Read-only facts about a topic that lives outside this vault (e.g. an older course folder)."""
    root = link["root"]
    mission = read_text(os.path.join(root, "MISSION.md"))
    title = link.get("title")
    if not title:
        m = re.search(r"^#\s+(.+)$", mission, re.M)
        title = re.sub(r"^Mission:\s*", "", m.group(1)).strip() if m else os.path.basename(root)
    blurb = ""
    why = re.search(r"^##\s+Why\s*\n+(.+?)(?:\n\s*\n|\n##)", mission, re.S | re.M)
    if why:
        blurb = re.sub(r"\s+", " ", why.group(1)).strip()
        blurb = re.sub(r"\[([^\]]+)\]\([^)]+\)", r"\1", blurb)
        if len(blurb) > 240:
            blurb = blurb[:237].rsplit(" ", 1)[0] + "…"
    lessons = listing(os.path.join(root, "lessons"), (".html", ".md"))
    read = 0
    if link.get("read_state"):
        try:
            state = json.loads(read_text(link["read_state"]) or "{}")
            prefix = os.path.basename(root) + "/lessons/"
            read = sum(1 for k in state if k.startswith(prefix))
        except ValueError:
            pass
    return {
        "id": link["id"], "title": title, "blurb": blurb, "url": link["url"],
        "color": link.get("color"), "exists": os.path.isdir(root),
        "lessons": len(lessons), "read": min(read, len(lessons)),
        "records": len(listing(os.path.join(root, "learning-records"), ".md")),
    }


def read_jsonl(path):
    entries = []
    for line in read_text(path).splitlines():
        line = line.strip()
        if not line:
            continue
        try:
            entries.append(json.loads(line))
        except ValueError:
            continue
    return entries


def inbox_entries():
    return read_jsonl(INBOX)


def read_state_safe():
    """state.json as a dict, or {} when it's missing or unreadable."""
    try:
        return json.loads(read_text(STATE) or "{}")
    except ValueError:
        return {}


def project_state(state, now):
    try:
        loaded = content.load_content(ROOT, state)
    except content.ContentError:
        loaded = {}
    grades = read_jsonl(GRADES)
    projection = progress.envelope(state, loaded, inbox_entries(), grades, now)
    return progress.view(state, grades, projection), projection


def load_view():
    state = json.loads(read_text(STATE) or "{}")
    if not isinstance(state, dict) or state.get("schema") != 2:
        raise ValueError("state.json is not schema 2")
    return project_state(state, datetime.now().astimezone())[0]


def load_view_safe():
    try:
        return load_view()
    except ValueError:
        return {}


STAMP_SKIP = {"node_modules", "venv", "__pycache__", "target"}


def keys_and_graphs():
    paths = []
    for base, dirs, files in os.walk(os.path.join(SYSTEM, "keys")):
        dirs.sort()
        paths += [os.path.join(base, name) for name in sorted(files)]
    for topic in read_state_safe().get("topics") or []:
        if isinstance(topic, dict) and isinstance(topic.get("path"), str):
            paths.append(os.path.join(ROOT, topic["path"], "graph.json"))
    return paths


def unit_paths():
    paths = []
    for topic in read_state_safe().get("topics") or []:
        if not isinstance(topic, dict):
            continue
        for task in topic.get("queue") or []:
            if isinstance(task, dict) and isinstance(task.get("unit"), str):
                paths.append(os.path.join(ROOT, task["unit"]))
    return paths


def change_stamp_paths():
    paths = [STATE, INBOX, BLOCKS, CONFIG, GRADES, GRADING]
    try:
        paths += [os.path.join(GRADING, name) for name in sorted(os.listdir(GRADING))]
    except OSError:
        pass
    return paths + keys_and_graphs() + unit_paths()


def progress_stamp():
    h = hashlib.sha1()
    paths = [STATE, INBOX, GRADES, GRADING]
    try:
        paths += [os.path.join(GRADING, name) for name in sorted(os.listdir(GRADING))]
    except OSError:
        pass
    for path in paths + keys_and_graphs():
        try:
            st = os.stat(path)
            h.update(("%s %d %d\n" % (path, st.st_mtime_ns, st.st_size)).encode())
        except OSError:
            h.update(("%s -\n" % path).encode())
    return h.hexdigest()[:16]


def change_stamp():
    """A short fingerprint of everything the page shows: state.json, the inbox, the blocks, the settings and the
    checker runs in trace/ folders (size and time of each), plus the hour, for what turns with the clock. The page
    asks for it every few seconds and fetches /api/state only when it moves."""
    h = hashlib.sha1(datetime.now().astimezone().strftime("%Y-%m-%d %H").encode())
    paths = change_stamp_paths()
    for base, dirs, files in os.walk(ROOT):
        dirs[:] = [d for d in dirs if not d.startswith(".") and d not in STAMP_SKIP
                   and not (base == ROOT and d == "_system")]
        if os.path.basename(base) == "trace":
            paths += [os.path.join(base, n) for n in sorted(files) if n.endswith(".json")]
    for path in paths:
        try:
            st = os.stat(path)
            h.update(("%s %d %d\n" % (path, st.st_mtime_ns, st.st_size)).encode())
        except OSError:
            h.update(("%s -\n" % path).encode())
    return h.hexdigest()[:16]


def write_progress(projection, report, entries, grades, now):
    stamp = progress_stamp()
    try:
        stored = json.loads(read_text(PROGRESS) or "{}")
    except ValueError:
        stored = {}
    if isinstance(stored, dict) and stored.get("inputs") == stamp \
            and str(stored.get("computed") or "")[:10] == now.date().isoformat():
        return
    payload = dict(projection)
    payload["inputs"] = stamp
    payload["pending"] = {"attempts": [e.get("id") for e in evidence.pending(entries, grades)]}
    payload["rejected"] = [{"file": name, "reasons": reasons}
                           for name, reasons in sorted(report["rejected"].items())]
    tmp = PROGRESS + ".tmp"
    with open(tmp, "w", encoding="utf-8") as fh:
        json.dump(payload, fh, indent=1, ensure_ascii=False)
        fh.write("\n")
    os.replace(tmp, PROGRESS)


def api_state():
    report = evidence.ingest(ROOT, datetime.now().astimezone())
    grading = {"rejected": report["rejected"], "waiting": report["waiting"]}
    raw = read_text(STATE)
    try:
        state = json.loads(raw)
    except ValueError as exc:
        return {"error": "state.json could not be parsed: %s" % exc, "config": load_config()[0],
                "grading": grading,
                "server": {"now": now_iso(), "version": VERSION, "port": PORT}}
    if not isinstance(state, dict) or state.get("schema") != 2:
        got = state.get("schema") if isinstance(state, dict) else type(state).__name__
        return {"error": "state.json is on schema %r; run edu4self migrate or restart the server" % (got,),
                "config": load_config()[0],
                "grading": grading,
                "server": {"now": now_iso(), "version": VERSION, "port": PORT}}
    now = datetime.now().astimezone()
    derived = {"topics": {}, "linked": [], "graphs": {}}
    state, projection = project_state(state, now)
    derived["progress"] = projection
    entries = inbox_entries()
    grades = read_jsonl(GRADES)
    write_progress(projection, report, entries, grades, now)
    for topic in state.get("topics", []):
        derived["topics"][topic["id"]] = local_topic(topic)
    for link in state.get("linked_topics", []):
        derived["linked"].append(linked_topic(link))
    try:
        mtime = datetime.fromtimestamp(os.path.getmtime(STATE)).astimezone().isoformat(timespec="seconds")
    except OSError:
        mtime = None
    sync_keepsakes()
    withdrawn = {e.get("ref") for e in entries if e.get("kind") == "withdraw"}
    derived["calibration"] = progress.calibration(entries, grades)
    derived["stuck"] = stuck_tasks(state)
    try:
        loaded = content.load_content(ROOT, state)
    except content.ContentError:
        loaded = {}
    queues = {}
    for topic in state.get("topics", []):
        tid = topic.get("id") if isinstance(topic.get("id"), str) else topic.get("path")
        if isinstance(tid, str):
            queues[tid] = topic.get("queue") or []
    for tid, tc in loaded.items():
        if tc.graph is None:
            continue
        active = {s.id for s in tc.graph.skills if not s.retired}
        skill_tasks = {}
        linked = set()
        for task in queues.get(tid, []):
            if not isinstance(task, dict) or not isinstance(task.get("id"), str):
                continue
            task_id = task["id"]
            task_skill_ids = []
            for skill_id in content.task_skills(tc, task_id):
                if skill_id in active and skill_id not in task_skill_ids:
                    task_skill_ids.append(skill_id)
            unit_rel = task.get("unit")
            if isinstance(unit_rel, str):
                try:
                    unit = content.load_unit(ROOT, unit_rel)
                except (content.ContentError, OSError):
                    unit = {}
                unit_skills = unit.get("skills")
                if isinstance(unit_skills, list):
                    for skill_id in unit_skills:
                        if isinstance(skill_id, str) and skill_id in active \
                                and skill_id not in task_skill_ids:
                            task_skill_ids.append(skill_id)
                single_skill = unit.get("skill")
                if isinstance(single_skill, str) and single_skill in active \
                        and single_skill not in task_skill_ids:
                    task_skill_ids.append(single_skill)
            for skill_id in task_skill_ids:
                ids = skill_tasks.setdefault(skill_id, [])
                if task_id not in ids:
                    ids.append(task_id)
            if task_skill_ids:
                linked.add(task_id)
        derived["graphs"][tid] = {
            "regions": [{"code": r.code, "name": r.name} for r in tc.graph.regions],
            "skills": {s.id: {"id": s.id, "name": s.name, "can": s.can, "region": s.region,
                              "requires": list(s.requires), "retired": s.retired}
                       for s in tc.graph.skills},
            "skill_tasks": skill_tasks,
            "linked_task_count": len(linked),
        }
    derived["recall"] = progress.pick_recall(state, entries, read_jsonl(BLOCKS), grades, now,
                                             projection=projection, content_map=loaded, vault=ROOT)
    cfg, cfg_err = load_config()
    return {
        "state": state,
        "derived": derived,
        "inbox": {"pending": evidence.pending(entries, grades), "all_submissions": [
            dict({"id": e.get("id"), "ts": e.get("ts"), "task": e.get("task"), "kind": e.get("kind")},
                 **({"ref": e.get("ref")} if e.get("kind") in ("follow-up", "dispute") else {}),
                 **({"skill": e.get("skill")} if e.get("kind") == "skip" else {}))
            for e in entries if e.get("kind") != "withdraw" and e.get("id") not in withdrawn]},
        "blocks": [{k: e.get(k) for k in ("ts", "started", "block", "minutes", "task", "water_served", "water_drunk") if k in e}
                   for e in read_jsonl(BLOCKS)],
        "config": cfg,
        "keepsakes": shelf_for_page(),
        "grading": grading,
        "server": {"now": now_iso(), "state_mtime": mtime, "version": VERSION, "port": PORT,
                   "vault": os.path.basename(ROOT), "config_error": cfg_err},
    }


# ---------------------------------------------------------------- validation

# Longest question label a submission may carry. validate_state.py checks state.json against the same limit.
FIELD_LABEL_MAX = 1000
# The calculator's working sent with an answer: at most this many lines, each this long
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


def clean_submission(body, state):
    topics = {t["id"] for t in state.get("topics", [])} | {"general"}
    topic = body.get("topic")
    task = body.get("task")
    kind = body.get("kind")
    if topic not in topics:
        raise ValueError("unknown topic")
    if not isinstance(task, str) or not re.match(r"^[A-Za-z0-9._-]{1,80}$", task):
        raise ValueError("bad task id")
    if kind in ("dispute", "skip"):
        return clean_episode(kind, body, topic, task, state)
    if kind not in KINDS:
        raise ValueError("bad kind")
    fields = body.get("fields") or {}
    if not isinstance(fields, dict) or len(fields) > 40:
        raise ValueError("bad fields")
    clean_fields = {}
    for key, value in fields.items():
        if not isinstance(key, str) or not isinstance(value, str) or len(key) > FIELD_LABEL_MAX or len(value) > 20000:
            raise ValueError("bad field")
        clean_fields[key] = value
    note = body.get("note") or ""
    title = body.get("title") or ""
    if not isinstance(note, str) or len(note) > 8000 or not isinstance(title, str) or len(title) > 200:
        raise ValueError("bad note or title")
    if kind in ("answers", "recall", "follow-up") and not any(v.strip() for v in clean_fields.values()):
        raise ValueError("no answers")
    if kind == "note" and not note.strip():
        raise ValueError("empty note")
    entry = {
        "id": uuid.uuid4().hex[:10], "ts": now_iso(), "topic": topic, "task": task, "kind": kind,
        "title": title, "fields": clean_fields, "note": note, "honor": bool(body.get("honor")),
    }
    if body.get("calc"):                      # an empty history sends nothing
        entry["calc"] = clean_calc(body["calc"])
    if kind in ("answers", "done"):
        if body.get("confidence") not in CONFIDENCE:
            raise ValueError("say how sure you are: guessed, shaky or solid")
        entry["confidence"] = body["confidence"]
    if kind == "follow-up":
        entry["ref"] = evidence.follow_up_target(body.get("ref"), topic, task, read_jsonl(GRADES), inbox_entries())
        if len(clean_fields) != 1:
            raise ValueError("a follow-up reply is one answer")
    if kind == "recall":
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
                loaded = content.load_content(ROOT, state)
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
        if progress.pick_recall(state, inbox_entries(), read_jsonl(BLOCKS), read_jsonl(GRADES), datetime.now().astimezone())["comeback"]:
            entry["comeback"] = True
    return entry


def clean_episode(kind, body, topic, task, state):
    note = body.get("note") or ""
    if not isinstance(note, str) or len(note) > 8000:
        raise ValueError("bad note")
    entry = {"id": uuid.uuid4().hex[:10], "ts": now_iso(), "topic": topic, "task": task,
             "kind": kind, "note": note, "fields": {}, "title": "", "honor": False}
    entries = inbox_entries()
    if topic == "general":
        raise ValueError("unknown topic")
    if kind == "dispute":
        ref = body.get("ref")
        if not isinstance(ref, str):
            raise ValueError("bad grade id")
        lines = mastery.kept_grades(read_jsonl(GRADES), topic, task)
        if not any(line.get("id") == ref for line in lines):
            raise ValueError("ref must be the latest grade of its attempt in this topic and task")
        if any(e.get("kind") == "dispute" and e.get("ref") == ref for e in entries):
            raise ValueError("that grade is already disputed")
        entry["ref"] = ref
        return entry
    skill = body.get("skill")
    if not isinstance(skill, str):
        raise ValueError("bad skill id")
    try:
        loaded = content.load_content(ROOT, state)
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
    projection = progress.project(state, loaded, entries, read_jsonl(GRADES), datetime.now().astimezone(), topic)
    row = (projection.get("topics") or {}).get(topic) or {}
    if not any(skill in (t.get("needs") or []) for t in (row.get("tasks") or {}).values()):
        raise ValueError("no task of this topic needs %s" % skill)
    entry["skill"] = skill
    return entry


def clean_block(body):
    block = body.get("block")
    minutes = body.get("minutes")
    started = body.get("started")
    if block not in block_kinds():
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
    # water rounds during the block: glasses served (one per interval) and glasses drunk
    served, drunk = body.get("water_served"), body.get("water_drunk")
    if served is not None or drunk is not None:
        for v in (served, drunk):
            if not isinstance(v, int) or isinstance(v, bool) or not 0 <= v <= 50:
                raise ValueError("water counts must be 0-50")
        if drunk > served:
            raise ValueError("more glasses drunk than served")
        entry["water_served"], entry["water_drunk"] = served, drunk
    return entry


def append_block(entry):
    """Append a finished block unless one with the same start is already there (two tabs, retries)."""
    with BLOCKS_LOCK:
        if any(e.get("started") == entry["started"] for e in read_jsonl(BLOCKS)):
            return False
        with open(BLOCKS, "a", encoding="utf-8") as fh:
            fh.write(json.dumps(entry, ensure_ascii=False) + "\n")
        return True


def append_inbox(entry):
    with INBOX_LOCK:
        with open(INBOX, "a", encoding="utf-8") as fh:
            fh.write(json.dumps(entry, ensure_ascii=False) + "\n")


# ---------------------------------------------------------------- http

ENGINE = os.path.dirname(APP)
FONT_TYPES = (".woff2", ".woff", ".ttf", ".otf")
VAULT_CSP = "sandbox allow-scripts allow-forms allow-popups allow-popups-to-escape-sandbox allow-modals"
FENCED = llm.FENCED
LOGIN = llm.LOGIN
LOGIN_RECHECK = llm.LOGIN_RECHECK
claude_cmd = llm.claude_cmd
claude_ready = llm.claude_ready
claude_args = llm.claude_args


def task_for_path(path):
    for topic in load_view_safe().get("topics", []):
        for task in topic.get("queue", []):
            if task.get("status") != "done" and urllib.parse.unquote(task.get("href") or "") == path:
                return task
    return None


def with_back_bar(page, task):
    if not task:
        return page
    links = '<a href="/" target="_top">← Dashboard</a>'
    if "submit" in task:
        links += ' <a href="/#submit=%s" target="_top">Submit answers →</a>' % urllib.parse.quote(task["id"], safe="")
    snippet = ('<style>body{padding-bottom:48px}nav[data-edu-back]{font-family:system-ui,sans-serif;'
               "position:fixed;bottom:0;left:0;right:0;background:#ffffff;color:#1a1a1a;"
               "border-top:1px solid #d0d0d0;padding:8px 16px;font-size:14px;z-index:2147483647}"
               "nav[data-edu-back] a{color:#1a1a1a;text-decoration:underline}</style>"
               '<nav data-edu-back>' + links + "</nav>").encode("utf-8")
    i = page.lower().rfind(b"</body>")
    return page[:i] + snippet + page[i:] if i >= 0 else page + snippet


MD_PAGE_CSS = (
    "body{margin:0;background:#f8f7f4;color:#1c1917;"
    'font-family:"Inter","Segoe UI",system-ui,-apple-system,sans-serif;'
    "font-size:1rem;line-height:1.6;-webkit-font-smoothing:antialiased}"
    ".wrap{max-width:72ch;margin:0 auto;padding:48px 24px 64px}"
    "h1,h2,h3{margin:1.6em 0 .6em;color:#1c1917;font-weight:600;line-height:1.2;letter-spacing:-.01em;"
    'font-family:"Iowan Old Style","Palatino Linotype",Palatino,Georgia,serif}'
    "h1{font-size:2rem}h2{font-size:1.5rem}h3{font-size:1.25rem}"
    "p{margin:0 0 1rem}"
    "a{color:#2563eb;text-decoration:none}a:hover{text-decoration:underline}"
    'code{font-family:ui-monospace,"SFMono-Regular","Cascadia Code",Menlo,monospace;'
    "font-size:.92em;background:#f2f0eb;padding:.1em .35em;border-radius:6px}"
    "pre{overflow-x:auto;margin:0 0 1rem;padding:1rem;border-radius:9px;background:#f2f0eb;"
    'font-family:ui-monospace,"SFMono-Regular","Cascadia Code",Menlo,monospace;'
    "font-size:.875rem;line-height:1.6}"
    "pre code{background:none;padding:0;font-size:inherit}"
    "ul,ol{margin:0 0 1rem;padding-left:1.4em}li{margin:.25em 0}"
)


HEIGHT_REPORT = (b"<script>(function(){var r=document.documentElement;function s(){parent.postMessage("
                 b"{edu4selfHeight:r.scrollHeight},'*')}new ResizeObserver(s).observe(r);addEventListener('load',s);s()})()</script>")


def with_height_report(page):
    i = page.rfind(b"</body>")
    return page[:i] + HEIGHT_REPORT + page[i:] if i >= 0 else page + HEIGHT_REPORT


def md_page(text, name=""):
    m = re.match(r"\A---\r?\n.*?\r?\n---\r?\n?", text, re.S)
    if m:
        text = text[m.end():]

    def inline(s):
        s = html.escape(s)
        s = re.sub(r"\*\*(.+?)\*\*", r"<strong>\1</strong>", s)
        return re.sub(r"`([^`]+)`", r"<code>\1</code>", s)

    out, para, items, kind = [], [], [], None
    title = ""
    in_fence = False
    fence = []

    def flush():
        nonlocal para, items, kind
        if para:
            out.append("<p>" + " ".join(para) + "</p>")
        if items:
            tag = "ol" if kind == "ol" else "ul"
            out.append("<%s>%s</%s>" % (tag, "".join(items), tag))
        para, items, kind = [], [], None

    for line in text.splitlines():
        if line.startswith("```"):
            if in_fence:
                out.append("<pre><code>" + "\n".join(fence) + "</code></pre>")
                fence = []
            else:
                flush()
            in_fence = not in_fence
            continue
        if in_fence:
            fence.append(html.escape(line))
            continue
        line = line.strip()
        if not line:
            flush()
            continue
        hm = re.match(r"^(#{1,3})\s+(.*)$", line)
        if hm:
            flush()
            level = len(hm.group(1))
            if level == 1 and not title:
                title = html.escape(hm.group(2))
            out.append("<h%d>%s</h%d>" % (level, inline(hm.group(2)), level))
            continue
        om = re.match(r"^\d+\.\s+(.*)$", line)
        if om:
            if kind != "ol":
                flush()
                kind = "ol"
            items.append("<li>" + inline(om.group(1)) + "</li>")
            continue
        um = re.match(r"^[-*]\s+(.*)$", line)
        if um:
            if kind != "ul":
                flush()
                kind = "ul"
            items.append("<li>" + inline(um.group(1)) + "</li>")
            continue
        if kind:
            flush()
        para.append(inline(line))
    if in_fence and fence:
        out.append("<pre><code>" + "\n".join(fence) + "</code></pre>")
    flush()
    page = ('<!doctype html><html><head><meta charset="utf-8"><title>' + (title or html.escape(name) or "Markdown") +
            "</title><style>" + MD_PAGE_CSS + '</style></head><body><div class="wrap">' +
            "".join(out) + "</div></body></html>")
    return page.encode("utf-8")


# Hand-written quizzes put the right answer in the same place most of the time (second, in one real vault:
# 19 of 27), and a learner learns the place instead of the answer. So every lesson page shuffles each
# quiz's options when it opens. A quiz with data-fixed keeps its order ("all of the above" and the like).
QUIZ_SHUFFLE = (b'<script data-edu-shuffle>document.addEventListener("DOMContentLoaded",function(){'
                b'[].forEach.call(document.querySelectorAll(".quiz:not([data-fixed])"),function(q){'
                b'var o=[].slice.call(q.querySelectorAll("button.opt"));if(o.length<2)return;'
                b'var s=o.map(function(b){var m=document.createComment("");b.parentNode.insertBefore(m,b);return m});'
                b'for(var i=o.length-1;i>0;i--){var j=Math.floor(Math.random()*(i+1)),t=o[i];o[i]=o[j];o[j]=t}'
                b's.forEach(function(m,k){m.parentNode.replaceChild(o[k],m)})})})</script>')


def with_quiz_shuffle(page):
    i = page.lower().find(b"</head>")
    return page[:i] + QUIZ_SHUFFLE + page[i:] if i >= 0 else QUIZ_SHUFFLE + page


# ---------------------------------------------------------------- trophies
# keepsakes.py decides what was won; the server only hands it the blocks.

def shelf_for_page():
    return {"items": (keepsakes.load(KEEPSAKES) or {"items": []})["items"]}


def sync_keepsakes():
    cfg = load_config()[0]
    return keepsakes.sync(KEEPSAKES, read_jsonl(BLOCKS), cfg["goals"]["day_minutes"], cfg["goals"]["week_days"])


class Handler(BaseHTTPRequestHandler):
    server_version = "edu4self/" + VERSION
    # HTTP/1.1 keeps a connection open for the next request, so a page load is a few connections, not one per
    # file (HTTP/1.0's churn made Chrome on Windows drop local requests with ERR_NO_BUFFER_SPACE). Every response
    # must then say where it ends: Content-Length, or "Connection: close".
    protocol_version = "HTTP/1.1"
    # an idle kept-open connection holds a thread; this closes it after a while (also a reader that stops reading)
    timeout = 30

    def handle(self):
        try:
            super().handle()
        except ConnectionError:   # the browser dropped a kept-open connection (reset, aborted): normal, not news
            pass

    def log_message(self, fmt, *args):
        if fmt.startswith("Request timed out"):   # an idle kept-open connection closing: normal, not news
            return
        sys.stderr.write("%s %s\n" % (now_iso(), fmt % args))

    # responses
    def send_json(self, code, payload):
        data = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        self.send_response(code)
        if self.command == "POST" and not getattr(self, "body_read", True):
            # refused before reading the body: its bytes are still on the line, so this connection can't carry on
            self.send_header("Connection", "close")
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Cache-Control", "no-store")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def send_text(self, ctype, data, headers=None):
        data = data.encode("utf-8") if isinstance(data, str) else data
        self.send_response(200)
        self.send_header("Content-Type", ctype)
        self.send_header("Cache-Control", "no-cache")
        for k, v in (headers or {}).items():
            self.send_header(k, v)
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def send_file(self, path, headers=None):
        """Send a file. Honors a single Range request (the audio player needs it to seek)."""
        ctype = mimetypes.guess_type(path)[0] or "application/octet-stream"
        if ctype.startswith("text/") or ctype in ("application/javascript", "application/json"):
            ctype += "; charset=utf-8"
        try:
            size = os.path.getsize(path)
            fh = open(path, "rb")
        except OSError:
            return self.send_error(404)
        with fh:
            start, end = 0, size - 1
            m = re.match(r"^bytes=(\d*)-(\d*)$", self.headers.get("Range", "").strip())
            if m and (m.group(1) or m.group(2)):
                if m.group(1):
                    start = int(m.group(1))
                    end = min(int(m.group(2)), size - 1) if m.group(2) else size - 1
                else:   # "bytes=-N": the last N bytes
                    start = max(0, size - int(m.group(2)))
                if start > end or start >= size:
                    self.send_response(416)
                    self.send_header("Content-Range", "bytes */%d" % size)
                    self.send_header("Content-Length", "0")
                    self.end_headers()
                    return
                self.send_response(206)
                self.send_header("Content-Range", "bytes %d-%d/%d" % (start, end, size))
            else:
                self.send_response(200)
            self.send_header("Content-Type", ctype)
            self.send_header("Cache-Control", "no-cache")
            self.send_header("Accept-Ranges", "bytes")
            for k, v in (headers or {}).items():
                self.send_header(k, v)
            self.send_header("Content-Length", str(end - start + 1))
            self.end_headers()
            fh.seek(start)
            left = end - start + 1
            try:
                while left > 0:
                    chunk = fh.read(min(left, 1 << 20))
                    if not chunk:
                        self.close_connection = True   # the file shrank: fewer bytes than promised, so end here
                        break
                    self.wfile.write(chunk)
                    left -= len(chunk)
            except OSError:   # the player moved on (seek, pause, tab closed) or stopped reading past the timeout
                self.close_connection = True

    def host_ok(self):
        if self.headers.get("Host", "") not in ALLOWED_HOSTS:
            self.send_error(403, "bad host")
            return False
        return True

    def within(self, base, rel):
        target = os.path.realpath(os.path.join(base, rel))
        base_real = os.path.realpath(base)
        return target if target == base_real or target.startswith(base_real + os.sep) else None

    # routes
    def do_GET(self):
        if not self.host_ok():
            return
        parsed = urllib.parse.urlsplit(self.path)
        raw_path = urllib.parse.unquote(parsed.path)
        route = posixpath.normpath(raw_path)
        origin = self.headers.get("Origin")
        if route.startswith("/api/") and origin is not None and origin not in ALLOWED_ORIGINS:
            return self.send_json(403, {"error": "cross-origin request refused"})
        if route == "/api/traces":
            return self.send_json(200, trace_summary())
        if route == "/api/hints":
            try:
                task = find_task(load_view(), urllib.parse.parse_qs(parsed.query).get("task", [""])[0])
            except ValueError:
                return self.send_json(500, {"error": "state.json is unreadable"})
            hints = hints_for(task)
            if hints is None:
                return self.send_json(404, {"error": "this task has no hints"})
            return self.send_json(200, {"task": task["id"], "hints": hints})
        if route == "/api/attempts":
            try:
                task = find_task(load_view(), urllib.parse.parse_qs(parsed.query).get("task", [""])[0])
            except ValueError:
                return self.send_json(500, {"error": "state.json is unreadable"})
            a = attempts(task)
            if a is None:
                return self.send_json(404, {"error": "this task has no exercise"})
            return self.send_json(200, a)
        if route == "/api/unit":
            task_id = urllib.parse.parse_qs(parsed.query).get("task", [""])[0]
            if not task_id:
                return self.send_json(400, {"error": "missing task"})
            try:
                state = load_view()
            except ValueError:
                return self.send_json(500, {"error": "state.json is unreadable"})
            code, payload = unit_payload(state, task_id)
            return self.send_json(code, payload)
        if route in ("/api/claude", "/api/author"):
            q = urllib.parse.parse_qs(parsed.query)
            return self.send_json(200, llm.author_status(q.get("since", ["0"])[0], q.get("recheck", [""])[0] == "1"))
        if route == "/api/providers":
            cfg = load_config()[0]
            return self.send_json(200, {"providers": llm.detect_providers(), "active": llm.resolve_provider(cfg),
                                        "configured": cfg["llm"]["provider"]})
        if route in ("/", "/index.html"):
            return self.send_file(os.path.join(DASH, "index.html"), {"Content-Security-Policy": PAGE_CSP})
        if route == "/api/state":
            return self.send_json(200, api_state())
        if route == "/api/stamp":
            return self.send_json(200, {"stamp": change_stamp()})
        if route == "/favicon.ico":
            return self.send_file(os.path.join(DASH, "favicon.svg"))
        if route == "/api/health":
            return self.send_json(200, {"ok": True, "now": now_iso(), "version": VERSION})
        if route == "/api/config":
            cfg, err = load_config()
            return self.send_json(200, {"config": cfg, "defaults": DEFAULT_CONFIG, "error": err})
        if route.startswith("/vault/"):
            return self.serve_vault(route[len("/vault/"):], parsed.query)
        if route.startswith("/api/"):
            return self.send_json(404, {"error": "no such endpoint"})
        if ".." not in raw_path.split("/"):
            target = self.within(DASH, route.lstrip("/"))
            if target and os.path.isfile(target):
                return self.send_file(target)
        self.send_error(404)

    def serve_vault(self, rel, query):
        parts = [p for p in rel.split("/") if p]
        if not parts or parts[0] in ("_system",) or any(p.startswith(".") for p in parts):
            return self.send_error(404)
        target = self.within(ROOT, "/".join(parts))
        if not target or not os.path.isfile(target):
            return self.send_error(404)
        obs = load_config()[0]["obsidian"]
        embed = urllib.parse.parse_qs(query).get("embed", [""])[0] == "1"
        if target.endswith(".md") and (embed or "raw=1" not in query):
            if not embed and obs["enabled"]:
                vault = obs["vault"] or os.path.basename(ROOT)
                file_param = urllib.parse.quote("/".join(parts)[:-3], safe="")
                self.send_response(302)
                self.send_header("Location", "obsidian://open?vault=%s&file=%s" % (urllib.parse.quote(vault), file_param))
                self.send_header("Content-Length", "0")
                self.end_headers()
                return
            with open(target, "rb") as fh:
                page = md_page(fh.read().decode("utf-8", errors="replace"), parts[-1])
            page = with_height_report(page) if embed else with_back_bar(page, task_for_path("/vault/" + "/".join(parts)))
            return self.send_text("text/html; charset=utf-8", page, {"Content-Security-Policy": VAULT_CSP})
        # Pages in the vault (lessons, maybe shared by someone) run in a sandbox: their own blank
        # origin, so they can't read the API, change settings or start Claude. Their scripts still run.
        if target.endswith((".html", ".htm")):
            with open(target, "rb") as fh:
                page = with_quiz_shuffle(fh.read())
            page = with_height_report(page) if embed else with_back_bar(page, task_for_path("/vault/" + "/".join(parts)))
            return self.send_text("text/html; charset=utf-8", page, {"Content-Security-Policy": VAULT_CSP})
        if target.endswith(".svg"):
            return self.send_file(target, {"Content-Security-Policy": VAULT_CSP})
        # Browsers fetch fonts with CORS, and a sandboxed page's origin is "null", so its own fonts
        # (KaTeX's, for the maths) were refused. Allow exactly that: font files, to sandboxed pages.
        if target.lower().endswith(FONT_TYPES) and self.headers.get("Origin") == "null":
            return self.send_file(target, {"Access-Control-Allow-Origin": "null", "Vary": "Origin"})
        return self.send_file(target)

    def do_POST(self):
        self.body_read = False   # set once the body is read; until then a refusal also closes the connection
        if not self.host_ok():
            return
        origin = self.headers.get("Origin")
        if origin is not None and origin not in ALLOWED_ORIGINS:
            return self.send_json(403, {"error": "cross-origin request refused"})
        route = urllib.parse.urlsplit(self.path).path
        if route not in ("/api/config", "/api/claude", "/api/claude/stop", "/api/claude/reset",
                         "/api/author", "/api/author/stop", "/api/author/reset",
                         "/api/traces/delete", "/api/hints", "/api/inbox", "/api/withdraw", "/api/blocks",
                         "/api/grade", "/api/socratic"):
            return self.send_json(404, {"error": "no such endpoint"})
        if not self.headers.get("Content-Type", "").startswith("application/json"):
            return self.send_json(415, {"error": "send application/json"})
        try:
            length = int(self.headers.get("Content-Length", "0"))
        except ValueError:
            length = -1
        if length < 0 or length > MAX_BODY:
            return self.send_json(413, {"error": "body too large"})
        try:
            raw = self.rfile.read(length)
            self.body_read = True
            body = json.loads(raw.decode("utf-8") or "{}")
            if not isinstance(body, dict):
                raise ValueError("expected an object")
        except (ValueError, UnicodeDecodeError):
            return self.send_json(400, {"error": "invalid json"})
        if route == "/api/config":
            return self.post_config(body)
        if route in ("/api/claude", "/api/author"):
            code, payload = llm.author_start(body)
            return self.send_json(code, payload)
        if route in ("/api/claude/stop", "/api/author/stop"):
            return self.send_json(200, llm.author_stop())
        if route in ("/api/claude/reset", "/api/author/reset"):
            return self.send_json(200, llm.author_reset())
        if route == "/api/grade":
            return self.post_grade(body)
        if route == "/api/socratic":
            return self.post_socratic(body)
        try:
            state = load_view()
        except ValueError:
            return self.send_json(500, {"error": "state.json is unreadable"})

        if route == "/api/traces/delete":
            if body.get("confirm") is not True:
                return self.send_json(400, {"error": "say confirm: true"})
            return self.send_json(200, {"ok": True, "deleted": delete_traces()})
        if route == "/api/hints":
            task = find_task(state, body.get("task"))
            n = body.get("n")
            if hints_for(task) is None or not isinstance(n, int):
                return self.send_json(404, {"error": "no such hint"})
            try:
                return self.send_json(200, {"ok": True, "hint": open_hint(task, n)})
            except ValueError as exc:
                return self.send_json(404, {"error": str(exc)})
        if route == "/api/inbox":
            try:
                entry = clean_submission(body, state)
            except ValueError as exc:
                return self.send_json(400, {"error": str(exc)})
            append_inbox(entry)
            return self.send_json(201, {"ok": True, "id": entry["id"], "ts": entry["ts"]})
        if route == "/api/withdraw":
            ref = body.get("id")
            if ref not in {e.get("id") for e in evidence.pending(inbox_entries(), read_jsonl(GRADES))}:
                return self.send_json(404, {"error": "no pending submission with that id"})
            append_inbox({"id": uuid.uuid4().hex[:10], "ts": now_iso(), "kind": "withdraw", "ref": ref})
            return self.send_json(200, {"ok": True})
        if route == "/api/blocks":
            try:
                entry = clean_block(body)
            except ValueError as exc:
                return self.send_json(400, {"error": str(exc)})
            added = append_block(entry)
            new = sync_keepsakes() if added else []
            return self.send_json(201 if added else 200, {"ok": True, "duplicate": not added,
                                                          "keepsakes": [i["id"] for i in new]})
        return self.send_json(404, {"error": "no such endpoint"})

    def post_config(self, body):
        """Save settings. {"reset": true} goes back to the defaults."""
        try:
            if body.get("reset"):
                cfg = merged_config({})
            else:
                cfg = clean_config(body.get("config"))
        except ValueError as exc:
            return self.send_json(400, {"error": str(exc)})
        save_config(cfg)
        return self.send_json(200, {"ok": True, "config": cfg})

    def post_grade(self, body):
        try:
            res = grader.grade_attempt(ROOT, body.get("attempt"), load_config()[0],
                                       datetime.now().astimezone())
        except grader.GraderError as exc:
            payload = {"error": str(exc)}
            if exc.reasons:
                payload["reasons"] = exc.reasons
            return self.send_json(exc.code, payload)
        if isinstance(res, dict) and res.get("ok") is False:
            append_inbox({"id": uuid.uuid4().hex[:10], "ts": now_iso(), "kind": "withdraw", "ref": body.get("attempt")})
            return self.send_json(200, res)
        try:
            api_state()
        except (OSError, ValueError):
            pass
        return self.send_json(200, {"ok": True, "grade": res["grade"], "progress": res["progress"]})

    def post_socratic(self, body):
        try:
            res = grader.socratic_turn(ROOT, body.get("attempt"), body.get("message"),
                                       body.get("history") if "history" in body else [],
                                       load_config()[0])
        except grader.GraderError as exc:
            return self.send_json(exc.code, {"error": str(exc)})
        return self.send_json(200, {"ok": True, "probe": res["probe"], "turn": res["turn"], "done": res["done"]})


def add_types():
    for ctype, ext in (("text/javascript", ".js"), ("text/javascript", ".mjs"), ("text/css", ".css"),
                       ("font/woff2", ".woff2"), ("font/woff", ".woff"), ("font/ttf", ".ttf"),
                       ("image/svg+xml", ".svg"), ("image/png", ".png"), ("application/json", ".json"),
                       ("text/plain", ".md")):
        mimetypes.add_type(ctype, ext)


class Server(ThreadingHTTPServer):
    def server_bind(self):
        """Bind without http.server's reverse DNS lookup of 127.0.0.1 (socket.getfqdn): on a Mac with slow reverse
        DNS (a VPN, CI's macOS runners) it held the start for about 35 s. The name it would find is never used."""
        socketserver.TCPServer.server_bind(self)
        self.server_name, self.server_port = self.server_address[:2]


def migrate_before_serving():
    try:
        with open(STATE, encoding="utf-8") as fh:
            state = json.load(fh)
    except (OSError, ValueError):
        return
    if not isinstance(state, dict) or state.get("schema") != 1:
        return
    try:
        migrate.run(ROOT, datetime.now().astimezone())
    except Exception as exc:
        if sys.stderr is not None:
            sys.stderr.write("migration to schema 2 failed: %s\n" % exc)


def make_server(vault, port):
    configure(vault, port)
    migrate_before_serving()
    add_types()
    httpd = Server((HOST, PORT), Handler)
    httpd.daemon_threads = True
    return httpd


def main(argv=None):
    if os.name == "nt":
        for _s in (sys.stdout, sys.stderr):
            if _s is not None and hasattr(_s, "reconfigure"):
                _s.reconfigure(encoding="utf-8", errors="replace")
    ap = argparse.ArgumentParser(description="edu4self dashboard server")
    ap.add_argument("--vault", default=os.environ.get("EDU4SELF_VAULT"), help="the learning vault folder")
    ap.add_argument("--port", type=int, default=int(os.environ.get("EDU4SELF_PORT", "4747")))
    args = ap.parse_args(argv)
    if not args.vault or not os.path.isfile(os.path.join(os.path.expanduser(args.vault), "_system", "state.json")):
        sys.stderr.write("no vault: pass --vault PATH (a folder made by `edu4self init`)\n")
        return 2
    httpd = make_server(args.vault, args.port)
    if sys.stderr is None or sys.stdout is None:     # pythonw.exe (Windows login task) has no console: log to a file
        os.makedirs(os.path.join(ROOT, "_system", "logs"), exist_ok=True)
        log = open(os.path.join(ROOT, "_system", "logs", "dashboard.log"), "a", encoding="utf-8", buffering=1)
        sys.stderr = sys.stderr or log
        sys.stdout = sys.stdout or log
    sys.stderr.write("%s edu4self %s on http://%s:%d (vault %s)\n" % (now_iso(), VERSION, HOST, PORT, ROOT))
    try:
        httpd.serve_forever()
    except KeyboardInterrupt:
        pass


if __name__ == "__main__":
    sys.exit(main())
