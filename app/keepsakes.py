import json
import os
import threading
from datetime import datetime, timedelta

TILE_MIN = 25
DIE_TILES = 24
LOCK = threading.Lock()


def local_dt(iso):
    try:
        return datetime.fromisoformat(iso.replace("Z", "+00:00")).astimezone()
    except (AttributeError, ValueError):
        return None


def monday_of(d):
    return d - timedelta(days=d.weekday())


def earned(blocks, day_minutes, week_days):
    rows = []
    for b in blocks:
        end = local_dt(b.get("ts") or b.get("started") or "")
        mins = b.get("minutes")
        if end is None or not isinstance(mins, int) or mins <= 0:
            continue
        rows.append((end, mins, b.get("ts") or b.get("started")))
    rows.sort(key=lambda r: r[0])
    out, day_total, week_days_seen, total = [], {}, {}, 0
    days_won, weeks_won = set(), set()
    for end, mins, ts in rows:
        day = end.date()
        before = day_total.get(day, 0)
        day_total[day] = before + mins
        if before < day_minutes <= day_total[day] and day not in days_won:
            days_won.add(day)
            out.append({"id": "day-%s" % day.isoformat(), "kind": "day", "ts": ts, "date": day.isoformat(),
                        "minutes": day_total[day]})
        mon = monday_of(day)
        seen = week_days_seen.setdefault(mon, set())
        seen.add(day)
        if len(seen) >= week_days and mon not in weeks_won:
            weeks_won.add(mon)
            iso = mon.isocalendar()
            out.append({"id": "week-%d-W%02d" % (iso[0], iso[1]), "kind": "week", "ts": ts, "date": mon.isoformat(),
                        "days": len(seen)})
        old_dies = (total // TILE_MIN) // DIE_TILES
        total += mins
        for n in range(old_dies + 1, (total // TILE_MIN) // DIE_TILES + 1):
            out.append({"id": "die-%d" % n, "kind": "die", "ts": ts, "date": day.isoformat(), "n": n})
    return out


def is_now(item, now):
    d = datetime.fromisoformat(item["date"]).date()
    today = now.date()
    if item["kind"] == "day":
        return d == today
    if item["kind"] == "week":
        return d == monday_of(today)
    end = local_dt(item["ts"])
    return end is not None and now - end < timedelta(days=1)


def load(path):
    try:
        with open(path, encoding="utf-8") as fh:
            data = json.load(fh)
        if isinstance(data, dict) and isinstance(data.get("items"), list):
            return data
    except (OSError, ValueError):
        pass
    return None


def save(path, data):
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8") as fh:
        json.dump(data, fh, ensure_ascii=False, indent=1)
    os.replace(tmp, path)


def sync(path, blocks, day_minutes, week_days, now=None):
    now = now or datetime.now().astimezone()
    with LOCK:
        data = load(path)
        first = data is None
        if first:
            data = {"version": 1, "items": []}
        have = {i["id"] for i in data["items"]}
        new = []
        for item in earned(blocks, day_minutes, week_days):
            if item["id"] in have:
                continue
            item.update(won=now.isoformat(timespec="seconds"), backfill=first or not is_now(item, now))
            data["items"].append(item)
            have.add(item["id"])
            new.append(item)
        if new or first:
            save(path, data)
        return new
