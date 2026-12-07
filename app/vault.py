import json
import os
import threading
from dataclasses import dataclass
from datetime import datetime

APP_DIR = os.path.dirname(os.path.abspath(__file__))


def now_iso():
    return datetime.now().astimezone().isoformat(timespec="seconds")


def read_text(path, limit=None):
    try:
        with open(path, encoding="utf-8") as fh:
            return fh.read(limit) if limit else fh.read()
    except (OSError, UnicodeDecodeError):
        return ""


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


@dataclass
class Vault:
    root: str
    port: int = 4747

    def __post_init__(self):
        self.root = os.path.abspath(os.path.expanduser(self.root))
        self.port = int(self.port)
        self.system = os.path.join(self.root, "_system")
        self.state = os.path.join(self.system, "state.json")
        self.inbox = os.path.join(self.system, "inbox.jsonl")
        self.blocks = os.path.join(self.system, "blocks.jsonl")
        self.config = os.path.join(self.system, "config.json")
        self.grades = os.path.join(self.system, "grades.jsonl")
        self.grading = os.path.join(self.system, "grading")
        self.progress = os.path.join(self.system, "progress.json")
        self.keepsakes = os.path.join(self.system, "keepsakes.json")
        self.allowed_hosts = {"127.0.0.1:%d" % self.port, "localhost:%d" % self.port}
        self.allowed_origins = {"http://" + h for h in self.allowed_hosts}
        self.inbox_lock = threading.Lock()
        self.blocks_lock = threading.Lock()
        self.config_lock = threading.Lock()

    def read_text(self, path, limit=None):
        return read_text(path, limit)

    def read_jsonl(self, path):
        return read_jsonl(path)

    def inbox_entries(self):
        return read_jsonl(self.inbox)

    def install_trace_helper(self):
        """Copy edu_trace.py into _system/, where every checker looks for it, and note the dashboard's address."""
        try:
            with open(os.path.join(APP_DIR, "edu_trace.py"), encoding="utf-8") as fh:
                src = fh.read()
            dest = os.path.join(self.system, "edu_trace.py")
            if os.path.isdir(self.system) and (not os.path.isfile(dest) or read_text(dest) != src):
                with open(dest, "w", encoding="utf-8") as fh:
                    fh.write(src)
            if os.path.isdir(self.system):
                want = json.dumps({"url": "http://127.0.0.1:%d/" % self.port})
                addr = os.path.join(self.system, "dashboard.json")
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
