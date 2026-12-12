import hashlib
import json
import os
import urllib.parse
from datetime import datetime

import config
import content
import disputes
import evidence
import keepsakes
import postgrade
import progress
import traces
import vault_pages
from vault import now_iso, read_jsonl, read_text

STAMP_SKIP = {"node_modules", "venv", "__pycache__", "target"}


def find_task_topic(state, task_id):
    for t in state.get("topics", []):
        for q in t.get("queue", []):
            if q.get("id") == task_id:
                return t, q
    return None, None


def find_task(state, task_id):
    return find_task_topic(state, task_id)[1]


def unit_payload(vault, state, task_id):
    topic, task = find_task_topic(state, task_id)
    if task is None:
        return 404, {"error": "task not found"}
    held = progress.gate_holds(vault.root)
    if task_id in held:
        return 409, {"error": "This lesson didn't pass its checks. Ask your tutor to fix it.",
                     "problems": held[task_id]}
    rel = task.get("unit")
    if "unit" in task and rel is not None:
        try:
            unit = content.load_unit(vault.root, rel)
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


def read_state_safe(vault):
    """state.json as a dict, or {} when it's missing or unreadable."""
    try:
        return json.loads(read_text(vault.state) or "{}")
    except ValueError:
        return {}


def project_state(vault, state, now):
    try:
        loaded = content.load_content(vault.root, state)
    except content.ContentError:
        loaded = {}
    grades = read_jsonl(vault.grades)
    entries = vault.inbox_entries()
    held = progress.gate_holds(vault.root)
    projection = progress.envelope(state, loaded, entries, grades, now, held=held)
    view = progress.view(state, grades, projection, disputes.read(vault.root),
                         content_map=loaded, vault_root=vault.root, held=held, inbox=entries)
    return view, projection


def load_view(vault):
    state = json.loads(read_text(vault.state) or "{}")
    if not isinstance(state, dict) or state.get("schema") != 2:
        raise ValueError("state.json is not schema 2")
    return project_state(vault, state, datetime.now().astimezone())[0]


def load_view_safe(vault):
    try:
        return load_view(vault)
    except ValueError:
        return {}


def task_and_topic_for_path(vault, path):
    for topic in load_view_safe(vault).get("topics", []):
        for task in topic.get("queue", []):
            if task.get("status") != "done" and urllib.parse.unquote(task.get("href") or "") == path:
                return task, topic.get("id")
    return None, None


def task_for_path(vault, path):
    return task_and_topic_for_path(vault, path)[0]


def keys_and_graphs(vault):
    paths = []
    for base, dirs, files in os.walk(os.path.join(vault.system, "keys")):
        dirs.sort()
        paths += [os.path.join(base, name) for name in sorted(files)]
    for topic in read_state_safe(vault).get("topics") or []:
        if isinstance(topic, dict) and isinstance(topic.get("path"), str):
            paths.append(os.path.join(vault.root, topic["path"], "graph.json"))
    return paths


def unit_paths(vault):
    paths = []
    for topic in read_state_safe(vault).get("topics") or []:
        if not isinstance(topic, dict):
            continue
        for task in topic.get("queue") or []:
            if isinstance(task, dict) and isinstance(task.get("unit"), str):
                paths.append(os.path.join(vault.root, task["unit"]))
    return paths


def change_stamp_paths(vault):
    paths = [vault.state, vault.inbox, vault.blocks, vault.config, vault.grades, vault.grading,
             os.path.join(vault.system, "disputes.json"),
             os.path.join(vault.system, "learner-status.json"),
             os.path.join(vault.system, "overseer", "rules.json"),
             os.path.join(vault.system, "overseer", "reviews.jsonl")]
    try:
        paths += [os.path.join(vault.grading, name) for name in sorted(os.listdir(vault.grading))]
    except OSError:
        pass
    try:
        gate = os.path.join(vault.system, "gate")
        paths += [os.path.join(gate, name) for name in sorted(os.listdir(gate))]
    except OSError:
        pass
    return paths + keys_and_graphs(vault) + unit_paths(vault)


def progress_stamp(vault):
    h = hashlib.sha1()
    paths = [vault.state, vault.inbox, vault.grades, vault.grading]
    try:
        paths += [os.path.join(vault.grading, name) for name in sorted(os.listdir(vault.grading))]
    except OSError:
        pass
    for path in paths + keys_and_graphs(vault):
        try:
            st = os.stat(path)
            h.update(("%s %d %d\n" % (path, st.st_mtime_ns, st.st_size)).encode())
        except OSError:
            h.update(("%s -\n" % path).encode())
    return h.hexdigest()[:16]


def change_stamp(vault):
    """A short fingerprint of everything the page shows: state.json, the inbox, the blocks, the settings and the
    checker runs in trace/ folders (size and time of each), plus the hour, for what turns with the clock. The page
    asks for it every few seconds and fetches /api/state only when it moves."""
    h = hashlib.sha1(datetime.now().astimezone().strftime("%Y-%m-%d %H").encode())
    paths = change_stamp_paths(vault)
    for base, dirs, files in os.walk(vault.root):
        dirs[:] = [d for d in dirs if not d.startswith(".") and d not in STAMP_SKIP
                   and not (base == vault.root and d == "_system")]
        if os.path.basename(base) == "trace":
            paths += [os.path.join(base, n) for n in sorted(files) if n.endswith(".json")]
    for path in paths:
        try:
            st = os.stat(path)
            h.update(("%s %d %d\n" % (path, st.st_mtime_ns, st.st_size)).encode())
        except OSError:
            h.update(("%s -\n" % path).encode())
    return h.hexdigest()[:16]


def write_progress(vault, projection, report, entries, grades, now):
    stamp = progress_stamp(vault)
    try:
        stored = json.loads(read_text(vault.progress) or "{}")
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
    tmp = vault.progress + ".tmp"
    with open(tmp, "w", encoding="utf-8") as fh:
        json.dump(payload, fh, indent=1, ensure_ascii=False)
        fh.write("\n")
    os.replace(tmp, vault.progress)


def refresh_progress(vault):
    """Rewrite progress.json from disk. Used after a grade changes what is pending."""
    report = evidence.ingest(vault.root, datetime.now().astimezone())
    if report["accepted"]:
        postgrade.kick(vault.root, config.load_config(vault)[0])
    try:
        state = json.loads(read_text(vault.state) or "{}")
    except ValueError:
        return
    if not isinstance(state, dict) or state.get("schema") != 2:
        return
    now = datetime.now().astimezone()
    state, projection = project_state(vault, state, now)
    entries = vault.inbox_entries()
    grades = read_jsonl(vault.grades)
    write_progress(vault, projection, report, entries, grades, now)


def shelf_for_page(vault):
    return {"items": (keepsakes.load(vault.keepsakes) or {"items": []})["items"]}


def sync_keepsakes(vault):
    cfg = config.load_config(vault)[0]
    return keepsakes.sync(vault.keepsakes, read_jsonl(vault.blocks),
                          cfg["goals"]["day_minutes"], cfg["goals"]["week_days"])


def build_graphs(vault, state, loaded):
    queues = {}
    for topic in state.get("topics", []):
        tid = topic.get("id") if isinstance(topic.get("id"), str) else topic.get("path")
        if isinstance(tid, str):
            queues[tid] = topic.get("queue") or []
    graphs = {}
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
                    unit = content.load_unit(vault.root, unit_rel)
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
        graphs[tid] = {
            "regions": [{"code": r.code, "name": r.name} for r in tc.graph.regions],
            "skills": {s.id: {"id": s.id, "name": s.name, "can": s.can, "region": s.region,
                              "requires": list(s.requires), "retired": s.retired}
                       for s in tc.graph.skills},
            "skill_tasks": skill_tasks,
            "linked_task_count": len(linked),
        }
    return graphs


def state_envelope(vault, version, cfg, grading, **extra):
    server = {"now": now_iso(), "version": version, "port": vault.port}
    server.update(extra.pop("server", {}))
    envelope = {"config": cfg, "grading": grading, "server": server}
    envelope.update(extra)
    return envelope


def api_state(vault, version):
    report = evidence.ingest(vault.root, datetime.now().astimezone())
    if report["accepted"]:
        postgrade.kick(vault.root, config.load_config(vault)[0])
    grading = {"rejected": report["rejected"], "waiting": report["waiting"]}
    raw = read_text(vault.state)
    try:
        state = json.loads(raw)
    except ValueError as exc:
        return state_envelope(vault, version, config.load_config(vault)[0], grading,
                              error="state.json could not be parsed: %s" % exc)
    if not isinstance(state, dict) or state.get("schema") != 2:
        got = state.get("schema") if isinstance(state, dict) else type(state).__name__
        return state_envelope(
            vault, version, config.load_config(vault)[0], grading,
            error="state.json is on schema %r; run edu4self migrate or restart the server" % (got,))
    now = datetime.now().astimezone()
    derived = {"topics": {}, "linked": [], "graphs": {}}
    state, projection = project_state(vault, state, now)
    derived["progress"] = projection
    entries = vault.inbox_entries()
    grades = read_jsonl(vault.grades)
    write_progress(vault, projection, report, entries, grades, now)
    for topic in state.get("topics", []):
        derived["topics"][topic["id"]] = vault_pages.local_topic(vault, topic)
    for link in state.get("linked_topics", []):
        derived["linked"].append(vault_pages.linked_topic(vault, link))
    try:
        mtime = datetime.fromtimestamp(os.path.getmtime(vault.state)).astimezone().isoformat(timespec="seconds")
    except OSError:
        mtime = None
    sync_keepsakes(vault)
    withdrawn = {e.get("ref") for e in entries if e.get("kind") == "withdraw"}
    derived["calibration"] = progress.calibration(entries, grades)
    derived["stuck"] = traces.stuck_tasks(vault, state)
    try:
        loaded = content.load_content(vault.root, state)
    except content.ContentError:
        loaded = {}
    derived["graphs"] = build_graphs(vault, state, loaded)
    derived["recall"] = progress.pick_recall(state, entries, read_jsonl(vault.blocks), grades, now,
                                             projection=projection, content_map=loaded, vault=vault.root)
    cfg, cfg_err = config.load_config(vault)
    return state_envelope(
        vault, version, cfg, grading,
        state=state,
        derived=derived,
        inbox={"pending": evidence.pending(entries, grades), "all_submissions": [
            dict({"id": e.get("id"), "ts": e.get("ts"), "task": e.get("task"), "kind": e.get("kind")},
                 **({"ref": e.get("ref")} if e.get("kind") in ("follow-up", "dispute") else {}),
                 **({"skill": e.get("skill")} if e.get("kind") == "skip" else {}))
            for e in entries if e.get("kind") != "withdraw" and e.get("id") not in withdrawn]},
        blocks=[{k: e.get(k) for k in ("ts", "started", "block", "minutes", "task", "water_served", "water_drunk") if k in e}
                for e in read_jsonl(vault.blocks)],
        keepsakes=shelf_for_page(vault),
        server={"state_mtime": mtime, "vault": os.path.basename(vault.root), "config_error": cfg_err})
