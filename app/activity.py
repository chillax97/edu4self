from datetime import datetime, timedelta

AWAY_STEPS = (3, 7, 15, 30)
AWAY_REPEAT = 30


def local_dt(iso):
    try:
        return datetime.fromisoformat(str(iso).replace("Z", "+00:00")).astimezone()
    except ValueError:
        return None


def monday(d):
    return d - timedelta(days=d.weekday())


def block_days(blocks):
    out = {}
    for b in blocks:
        t = local_dt(b.get("ts") or b.get("started") or "")
        m = b.get("minutes")
        if t and isinstance(m, int) and m > 0:
            out[t.date()] = out.get(t.date(), 0) + m
    return out


def last_activity(blocks, inbox):
    times = [local_dt(b.get("ts") or b.get("started") or "") for b in blocks]
    times += [local_dt(e.get("ts") or "") for e in inbox]
    times = [t for t in times if t]
    return max(times) if times else None


def away_step(last, now):
    if not last:
        return None
    days = (now.date() - last.date()).days
    if days < AWAY_STEPS[0]:
        return None
    if days < AWAY_REPEAT:
        return max(s for s in AWAY_STEPS if s <= days)
    return AWAY_REPEAT * (days // AWAY_REPEAT)
