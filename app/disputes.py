import json
import os
import threading
from datetime import datetime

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


def put(vault, grade_id, state, regrade=None, now=None):
    if not isinstance(grade_id, str) or not grade_id:
        return None
    now = now or datetime.now().astimezone()
    entry = {"state": state, "regrade": regrade,
             "ts": now.isoformat(timespec="seconds")}
    with LOCK:
        entries = read(vault)
        entries[grade_id] = entry
        tmp = path(vault) + ".tmp"
        with open(tmp, "w", encoding="utf-8") as fh:
            json.dump(entries, fh, ensure_ascii=False, indent=1)
        os.replace(tmp, path(vault))
    return entry
