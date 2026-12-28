#!/usr/bin/env python3
"""Validate a vault's _system/state.json before the dashboard reads it. Exit 0 = valid.

Run after every edit to state.json:  edu4self check   (or: python3 validate_state.py VAULT)
"""
import html, json, os, re, sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import content
import files
import step_trace

if os.name == "nt":
    for _s in (sys.stdout, sys.stderr):
        if _s is not None and hasattr(_s, "reconfigure"):
            _s.reconfigure(encoding="utf-8", errors="replace")

_flags = [a for a in sys.argv[1:] if a.startswith("-")]
if _flags:
    print("unknown option: %s" % " ".join(_flags), file=sys.stderr)
    sys.exit(2)
_args = sys.argv[1:]
ARG = os.path.abspath(os.path.expanduser(_args[0] if _args else os.environ.get("EDU4SELF_VAULT", ".")))
ROOT = os.path.dirname(os.path.dirname(ARG)) if ARG.endswith(".json") else ARG
PATH = ARG if ARG.endswith(".json") else os.path.join(ROOT, "_system", "state.json")
KINDS = {"lesson", "probe", "checkpoint", "reading", "project", "mock"}
STATUSES = {"todo", "done", "locked"}
errors = []
notes = []


LABEL_NUMBER = re.compile(r"^\s*(\d+[a-z]?[.)]|\([a-z]\))\s*")
QUOTES = str.maketrans({"\u201c": '"', "\u201d": '"', "\u2018": "'", "\u2019": "'"})


def _plain(text):
    return " ".join(text.translate(QUOTES).split())


EXERCISES = re.compile(r"<ol\b[^>]*\bclass=[\"'][^\"']*\bexercises\b[^\"']*[\"'][^>]*>(.*?)</ol>", re.S | re.I)
ITEM = re.compile(r"<li\b[^>]*>(.*?)</li>", re.S | re.I)
QUESTIONS_HEADING = re.compile(r"^##\s+Questions\s*$", re.I)
MD_QUESTION = re.compile(r"^\d+\.\s+(.*)$")
MD_CONTINUATION = re.compile(r"^[ \t]+\S")


def _page_path(href):
    if not isinstance(href, str) or not href:
        return None
    clean = href.split("#")[0].split("?")[0]
    parts = [p for p in clean.split("/") if p]
    if parts and parts[0] == "vault":
        parts = parts[1:]
    if not parts or any(p.startswith(".") for p in parts):
        return None
    target = os.path.realpath(os.path.join(ROOT, *parts))
    if not target.startswith(os.path.realpath(ROOT) + os.sep) or not os.path.isfile(target):
        return None
    return target


def _trace_errors(task_id, href):
    if not isinstance(href, str) or not href.lower().split("?")[0].split("#")[0].endswith((".html", ".htm")):
        return
    path = _page_path(href)
    if path is None:
        return
    try:
        with open(path, encoding="utf-8") as fh:
            text = fh.read()
    except (OSError, UnicodeDecodeError):
        return
    for index, _start, _end, _trace, problems in step_trace.page_traces(text):
        for problem in problems:
            err("task %s page %s trace %d: %s" % (task_id, href, index + 1, problem))


def _markdown_questions(text):
    lines = text.splitlines()
    in_fence = False
    start = None
    for index, line in enumerate(lines):
        if line.strip().startswith("```"):
            in_fence = not in_fence
            continue
        if not in_fence and QUESTIONS_HEADING.match(line):
            start = index + 1
            break
    if start is None:
        return None
    items = []
    current = None
    in_fence = False
    for line in lines[start:]:
        stripped = line.strip()
        if stripped.startswith("```"):
            if current is not None:
                items.append(current)
                current = None
            in_fence = not in_fence
            continue
        if in_fence:
            continue
        if re.match(r"^##\s", line):
            break
        match = MD_QUESTION.match(line)
        if match:
            if current is not None:
                items.append(current)
            current = match.group(1)
            continue
        if MD_CONTINUATION.match(line):
            if current is not None:
                current = current + " " + stripped
            continue
        if stripped:
            if current is not None:
                items.append(current)
                current = None
    if current is not None:
        items.append(current)
    if not items:
        return None
    asked = set()
    for item in items:
        asked.add(_plain(item))
        asked.add(_plain(item.replace("`", "")))
    return asked


def _page_exercises(href):
    if not isinstance(href, str) or not href.startswith("/vault/") or not href.endswith((".html", ".md")):
        return None
    path = os.path.join(ROOT, href[len("/vault/"):])
    if not os.path.isfile(path):
        return None
    with open(path, encoding="utf-8") as fh:
        text = fh.read()
    if href.endswith(".md"):
        return _markdown_questions(text)
    found = EXERCISES.search(text)
    if found is None:
        return None
    return {_plain(html.unescape(re.sub(r"<[^>]+>", "", item))) for item in ITEM.findall(found.group(1))}


def err(msg):
    errors.append(msg)


try:
    s = json.load(open(PATH, encoding="utf-8"))
except (OSError, ValueError) as exc:
    print("INVALID: cannot parse state.json:", exc)
    sys.exit(1)

for key in ("schema", "updated", "topics"):
    if key not in s:
        err("missing top-level key: %s" % key)
if "schema" in s and s.get("schema") != 2:
    if s.get("schema") == 1:
        err("schema must be 2, got 1 (run edu4self migrate or start edu4self serve)")
    else:
        err("schema must be 2, got %r" % (s.get("schema"),))
if "processed_inbox" in s:
    err("schema 2 keeps no processed_inbox: grades go in _system/grading/ and levels are computed")

KIND_IDS = {"lessons", "practice", "reading", "free", "play"}
try:
    _cfg = json.load(open(os.path.join(ROOT, "_system", "config.json"), encoding="utf-8"))
    if (_cfg.get("blocks") or {}).get("kinds"):
        KIND_IDS = {k.get("id") for k in _cfg["blocks"]["kinds"]}
except (OSError, ValueError, AttributeError):
    pass

ids = set()
for t in s.get("topics", []):
    tid = t.get("id", "?")
    for key in ("id", "title", "path", "color", "milestones", "queue"):
        if key not in t:
            err("topic %s missing %s" % (tid, key))
    if "history" in t:
        err("topic %s: schema 2 keeps no history: grades go in _system/grading/ and levels are computed" % tid)
    if "regions" in t:
        err("topic %s: schema 2 keeps no regions: grades go in _system/grading/ and levels are computed" % tid)
    if not os.path.isdir(os.path.join(ROOT, t.get("path", ""))):
        err("topic %s path does not exist: %s" % (tid, t.get("path")))
    _resources = os.path.join(ROOT, t.get("path") or "", "RESOURCES.md")
    if os.path.isfile(_resources):
        try:
            with open(_resources, encoding="utf-8") as _fh:
                _notes = content.resources_problems(_fh.read())
        except OSError:
            _notes = []
        for _line, _problem in _notes:
            err("topic %s RESOURCES.md:%d: %s" % (tid, _line, _problem))
    if "gate" in t and (t.get("gate") or {}).get("level") not in ("RED", "AMBER", "GREEN"):
        err("topic %s gate.level must be RED/AMBER/GREEN (or leave the gate out)" % tid)
    if t.get("block") is not None and t["block"] not in KIND_IDS:
        notes.append("topic %s block %r isn't a block kind in Settings any more; the first kind is used" % (tid, t["block"]))
    for task in t.get("queue", []):
        k = task.get("id")
        if k in ids:
            err("duplicate task id %s" % k)
        ids.add(k)
        if task.get("kind") not in KINDS:
            err("task %s kind %r not in %s" % (k, task.get("kind"), sorted(KINDS)))
        if task.get("status") not in STATUSES:
            err("task %s status %r not in %s" % (k, task.get("status"), sorted(STATUSES)))
        if task.get("status") == "done" and task.get("submit"):
            err("task %s: done is computed from a passing grade; write todo or locked" % k)
        href = task.get("href")
        if task.get("status") == "todo" and not href and not task.get("submit"):
            err("task %s is actionable but has neither href nor submit" % k)
        if href and href.startswith("/vault/") and not os.path.isfile(os.path.join(ROOT, href[len("/vault/"):])):
            err("task %s href points at a missing file: %s" % (k, href))
        _trace_errors(k, href)
        ex = task.get("exercise")
        if ex is not None:
            bad = not isinstance(ex, str) or ex.startswith("/") or ".." in ex.split("/") or ex.split("/")[0] == "_system"
            if bad or not os.path.isdir(os.path.join(ROOT, ex)):
                err("task %s exercise must be a folder in the vault: %r" % (k, ex))
        if "calculator" in task and not isinstance(task["calculator"], bool):
            err("task %s calculator must be true or false, got %r" % (k, task["calculator"]))
        if "skills" in task and (not isinstance(task["skills"], list)
                                 or not all(isinstance(x, str) and x.strip() for x in task["skills"])):
            err("task %s skills must be a list of skill ids" % k)
        if task.get("status") == "locked" and not task.get("unlock"):
            err("task %s is locked but says nothing about how it unlocks" % k)
        sub = task.get("submit")
        if sub and sub.get("type") == "answers" and not sub.get("fields"):
            err("task %s submit.type=answers needs fields" % k)
        for label in (sub or {}).get("fields") or []:
            if len(label) > 1000:
                err("task %s has a question label of %d characters; the server accepts at most 1000" % (k, len(label)))
        if isinstance(sub, dict) and "hints" in sub:
            hints = sub.get("hints")
            fields = sub.get("fields") or []
            if not isinstance(hints, list) or len(hints) != len(fields):
                err("task %s submit.hints must be a list the same length as fields" % k)
            else:
                for i, hint in enumerate(hints):
                    if hint is not None and (not isinstance(hint, str) or not 1 <= len(hint) <= 600 or not hint.strip()):
                        err("task %s submit.hints[%d] must be a string of 1 to 600 characters or null" % (k, i))
        asked = _page_exercises(href) if sub and sub.get("type") == "answers" else None
        for label in ((sub or {}).get("fields") or []) if asked is not None else []:
            if isinstance(label, str) and LABEL_NUMBER.match(label) and _plain(LABEL_NUMBER.sub("", label, count=1)) not in asked:
                err("task %s asks %r, which isn't an item of its page's exercises list. Copy the question from the page word for word" % (k, label))
    for m in t.get("milestones", []):
        if m.get("status") not in ("active", "locked", "done"):
            err("milestone %s bad status" % m.get("id"))

_body = (s.get("coach") or {}).get("body")
if isinstance(_body, str) and len(_body.split()) > 60:
    notes.append("coach.body is %d words; aim for 40 or fewer, and put the detail in the grade request's detail" % len(_body.split()))

recall = s.get("recall", [])
if not isinstance(recall, list):
    err("recall must be a list of {id, q, from}")
    recall = []
seen = set()
for r in recall:
    if not isinstance(r, dict):
        err("recall: each question must be {id, q, from}")
        continue
    rid = r.get("id")
    if not isinstance(rid, str) or not re.match(r"^[A-Za-z0-9._-]{1,80}$", rid):
        err("recall question id %r must be letters, digits, . _ or -" % (rid,))
    elif rid in seen:
        err("duplicate recall question id %s" % rid)
    seen.add(rid)
    q = r.get("q")
    if not isinstance(q, str) or not 0 < len(q.strip()) <= 300 or "\n" in q:
        err("recall %s: q must be one line of 1-300 characters" % rid)
    if "calculator" in r and not isinstance(r["calculator"], bool):
        err("recall %s: calculator must be true or false, got %r" % (rid, r["calculator"]))
    if "added" in r and (not isinstance(r["added"], str) or not re.match(r"^\d{4}-\d{2}-\d{2}$", r["added"])):
        err("recall %s: added must be a date like 2026-11-11, got %r" % (rid, r["added"]))
    if r.get("from") not in ids:
        err("recall %s: from must be the id of the task it tests, got %r" % (rid, r.get("from")))

_keys = os.path.join(ROOT, "_system", "keys")
if os.path.isdir(_keys):
    for _base, _dirs, _files in os.walk(_keys):
        for _f in sorted(_files):
            if _f.endswith(".md") and _f[:-3] not in ids:
                notes.append("answer key for a task that isn't in the queue: %s"
                             % os.path.relpath(os.path.join(_base, _f), ROOT).replace(os.sep, "/"))

for link in s.get("linked_topics", []):
    if not os.path.isdir(link.get("root", "")):
        err("linked topic root missing: %s" % link.get("root"))

_loaded, _found = content.problems(ROOT, s)
for _p in _found:
    err(_p)

for _topic in s.get("topics", []):
    _tid = _topic.get("id") if isinstance(_topic.get("id"), str) else _topic.get("path")
    _queue = _topic.get("queue") or []
    _tc = _loaded.get(_tid)
    if _tc is None or _tc.graph is None or not _queue:
        continue
    _active = {_s.id for _s in _tc.graph.skills if not _s.retired}
    _linked = 0
    for _task in _queue:
        if not isinstance(_task, dict) or not isinstance(_task.get("id"), str):
            continue
        _task_id = _task["id"]
        _skill_ids = [x for x in content.task_skills(_tc, _task_id, _task) if x in _active]
        if _skill_ids:
            _linked += 1
    if _linked == 0:
        notes.append("topic %s: graph.json exists but 0 of %d tasks link to its skills; "
                     "add Skill: lines to answer keys" % (_tid, len(_queue)))

for _name in ("inbox.jsonl", "grades.jsonl", "blocks.jsonl", "observations.jsonl"):
    _jsonl_path = os.path.join(ROOT, "_system", _name)
    for _line in files.bad_jsonl_lines(_jsonl_path):
        notes.append("_system/%s line %d is unreadable (not valid JSON)" % (_name, _line))

for n in notes:
    print("  note:", n)
if errors:
    print("INVALID (%d):" % len(errors))
    for e in errors:
        print("  -", e)
    sys.exit(1)
print("state.json valid: %d topic(s), %d task(s), %d linked%s" % (len(s["topics"]), len(ids), len(s.get("linked_topics", [])),
                                                                 ", %d recall question(s)" % len(recall) if recall else ""))
