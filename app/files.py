import errno
import json
import os
import time
import uuid


def atomic_write_text(path, text):
    folder = os.path.dirname(os.path.abspath(path))
    if folder:
        os.makedirs(folder, exist_ok=True)
    tmp = os.path.join(folder, ".%s.%d.%s.tmp" % (os.path.basename(path), os.getpid(), uuid.uuid4().hex[:8]))
    try:
        with open(tmp, "w", encoding="utf-8") as fh:
            fh.write(text)
            fh.flush()
            os.fsync(fh.fileno())
        for attempt in range(7):
            try:
                os.replace(tmp, path)
                return
            except OSError as exc:
                retryable = (isinstance(exc, PermissionError)
                             or exc.errno in (errno.EACCES, errno.EBUSY)
                             or getattr(exc, "winerror", None) in (5, 32))
                if not retryable or attempt == 6:
                    raise
                time.sleep(0.02 * (2 ** attempt))
    except BaseException:
        try:
            os.unlink(tmp)
        except OSError:
            pass
        raise


def atomic_write_json(path, data, indent=1, trailing_newline=True):
    text = json.dumps(data, ensure_ascii=False, indent=indent)
    if trailing_newline:
        text += "\n"
    atomic_write_text(path, text)


def append_jsonl_many(path, records):
    folder = os.path.dirname(os.path.abspath(path))
    if folder:
        os.makedirs(folder, exist_ok=True)
    payload = "".join(json.dumps(record, ensure_ascii=False) + "\n" for record in records).encode("utf-8")
    with open(path, "a+b") as fh:
        fh.seek(0, os.SEEK_END)
        if fh.tell() > 0:
            fh.seek(-1, os.SEEK_END)
            if fh.read(1) != b"\n":
                payload = b"\n" + payload
        fh.write(payload)


def append_jsonl(path, record):
    append_jsonl_many(path, [record])


def bad_jsonl_lines(path):
    bad = []
    try:
        with open(path, encoding="utf-8", errors="replace") as fh:
            for number, line in enumerate(fh, start=1):
                if not line.strip():
                    continue
                try:
                    item = json.loads(line)
                except ValueError:
                    bad.append(number)
                    continue
                if not isinstance(item, dict):
                    bad.append(number)
    except OSError:
        return []
    return bad
