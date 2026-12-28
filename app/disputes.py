import json
import os
import threading
from datetime import datetime

import files

LOCK = threading.Lock()


def path(vault):
    return os.path.join(vault, "_system", "disputes.json")


def read(vault):
    try:
        with open(path(vault), encoding="utf-8") as fh:
            data = json.load(fh)
    except (OSError, ValueError):
        return {}
    return data if isinstance(data, dict) else {}


def put(vault, grade_id, state, regrade=None, now=None, up=None, down=None):
    if not isinstance(grade_id, str) or not grade_id:
        return None
    now = now or datetime.now().astimezone()
    entry = {"state": state, "regrade": regrade,
             "ts": now.isoformat(timespec="seconds")}
    if isinstance(up, list) and up:
        entry["up"] = list(up)
    if isinstance(down, list) and down:
        entry["down"] = list(down)
    with LOCK:
        entries = read(vault)
        entries[grade_id] = entry
        files.atomic_write_json(path(vault), entries, indent=1)
    return entry
