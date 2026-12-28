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
import config
import disputes
import evidence
import gate
import grader
import learner
import live_help
import llm
import migrate
import overseer
import postgrade
import progress
import state_view
import submissions
import traces
import vault_pages
from vault import Vault, now_iso, read_jsonl

# The dashboard page itself: scripts only from this server (so nothing in a theme can run), styles and
# images from here or inline/data:, audio from anywhere (a radio station the learner picks).
PAGE_CSP = ("default-src 'self'; script-src 'self'; style-src 'self' 'unsafe-inline'; img-src 'self' data: blob:; "
            "font-src 'self' data:; media-src 'self' blob:; connect-src 'self'; object-src 'none'; "
            "frame-src 'self'; base-uri 'none'; form-action 'self'")
VERSION = "2.0.0"

HOST = "127.0.0.1"
MAX_BODY = 64 * 1024

# ---------------------------------------------------------------- http

ENGINE = os.path.dirname(APP)
FONT_TYPES = (".woff2", ".woff", ".ttf", ".otf")
FENCED = llm.FENCED
LOGIN = llm.LOGIN
LOGIN_RECHECK = llm.LOGIN_RECHECK
claude_cmd = llm.claude_cmd
claude_ready = llm.claude_ready
claude_args = llm.claude_args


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
    def send_json(self, code, payload, headers=None):
        data = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        self.send_response(code)
        if self.command == "POST" and not getattr(self, "body_read", True):
            # refused before reading the body: its bytes are still on the line, so this connection can't carry on
            self.send_header("Connection", "close")
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Cache-Control", "no-store")
        for name, value in (headers or {}).items():
            self.send_header(name, value)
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
        if self.headers.get("Host", "") not in self.server.vault.allowed_hosts:
            self.send_error(403, "bad host")
            return False
        return True

    def within(self, base, rel):
        target = os.path.realpath(os.path.join(base, rel))
        base_real = os.path.realpath(base)
        return target if target == base_real or target.startswith(base_real + os.sep) else None

    def dispatch(self, spec, parsed, body):
        handler, needs_state, needs_task = spec
        state = None
        task = None
        if needs_state:
            try:
                state = state_view.load_view(self.server.vault)
            except ValueError:
                return self.send_json(500, {"error": "state.json is unreadable"})
        if needs_task:
            task_id = body.get("task") if body is not None else \
                urllib.parse.parse_qs(parsed.query).get("task", [""])[0]
            task = state_view.find_task(state, task_id)
        return handler(self, parsed, body, state, task)

    # routes
    def do_GET(self):
        if not self.host_ok():
            return
        parsed = urllib.parse.urlsplit(self.path)
        raw_path = urllib.parse.unquote(parsed.path)
        route = posixpath.normpath(raw_path)
        origin = self.headers.get("Origin")
        if route.startswith("/api/") and origin is not None and origin not in self.server.vault.allowed_origins:
            return self.send_json(403, {"error": "cross-origin request refused"})
        spec = GET_ROUTES.get(route)
        if spec is not None:
            return self.dispatch(spec, parsed, None)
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
        vault = self.server.vault
        parts = [p for p in rel.split("/") if p]
        if not parts or parts[0] in ("_system",) or any(p.startswith(".") for p in parts):
            return self.send_error(404)
        target = self.within(vault.root, "/".join(parts))
        if not target or not os.path.isfile(target):
            return self.send_error(404)
        obs = config.load_config(vault)[0]["obsidian"]
        embed = urllib.parse.parse_qs(query).get("embed", [""])[0] == "1"
        task, topic = state_view.task_and_topic_for_path(vault, "/vault/" + "/".join(parts))
        if target.endswith(".md") and (embed or "raw=1" not in query):
            if not embed and obs["enabled"] and not task:
                name = obs["vault"] or os.path.basename(vault.root)
                file_param = urllib.parse.quote("/".join(parts)[:-3], safe="")
                self.send_response(302)
                self.send_header("Location", "obsidian://open?vault=%s&file=%s" % (urllib.parse.quote(name), file_param))
                self.send_header("Content-Length", "0")
                self.end_headers()
                return
            with open(target, "rb") as fh:
                page = vault_pages.md_page(fh.read().decode("utf-8", errors="replace"), parts[-1])
            if embed:
                page = vault_pages.with_height_report(page)
                if task:
                    page = vault_pages.with_explain(page, task.get("id"), topic)
            elif task:
                page = vault_pages.with_back_bar(page, task)
            return self.send_text("text/html; charset=utf-8", page, {"Content-Security-Policy": vault_pages.VAULT_CSP})
        # Pages in the vault (lessons, maybe shared by someone) run in a sandbox: their own blank
        # origin, so they can't read the API, change settings or start Claude. Their scripts still run.
        if target.endswith((".html", ".htm")):
            with open(target, "rb") as fh:
                page = vault_pages.with_quiz_shuffle(fh.read())
            page = vault_pages.with_traces(page)
            if embed:
                page = vault_pages.with_height_report(page)
                if task:
                    page = vault_pages.with_explain(page, task.get("id"), topic)
            elif task:
                page = vault_pages.with_back_bar(page, task)
            return self.send_text("text/html; charset=utf-8", page, {"Content-Security-Policy": vault_pages.VAULT_CSP})
        if target.endswith(".svg"):
            return self.send_file(target, {"Content-Security-Policy": vault_pages.VAULT_CSP})
        # Browsers fetch fonts with CORS, and a sandboxed page's origin is "null", so its own fonts
        # (KaTeX's, for the maths) were refused. Allow exactly that: font files, to sandboxed pages.
        if target.lower().endswith(FONT_TYPES) and self.headers.get("Origin") == "null":
            return self.send_file(target, {"Access-Control-Allow-Origin": "null", "Vary": "Origin"})
        return self.send_file(target)

    def do_POST(self):
        self.body_read = False   # set once the body is read; until then a refusal also closes the connection
        if not self.host_ok():
            return
        parsed = urllib.parse.urlsplit(self.path)
        origin = self.headers.get("Origin")
        if origin is not None and origin not in self.server.vault.allowed_origins:
            return self.send_json(403, {"error": "cross-origin request refused"})
        spec = POST_ROUTES.get(parsed.path)
        if spec is None:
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
        return self.dispatch(spec, parsed, body)

    # GET handlers
    def get_traces(self, parsed, body, state, task):
        return self.send_json(200, traces.trace_summary(self.server.vault))

    def get_hints(self, parsed, body, state, task):
        hints = traces.hints_for(self.server.vault, task)
        if hints is None:
            return self.send_json(404, {"error": "this task has no hints"})
        return self.send_json(200, {"task": task["id"], "hints": hints})

    def get_attempts(self, parsed, body, state, task):
        a = traces.attempts(self.server.vault, task)
        if a is None:
            return self.send_json(404, {"error": "this task has no exercise"})
        return self.send_json(200, a)

    def get_unit(self, parsed, body, state, task):
        task_id = urllib.parse.parse_qs(parsed.query).get("task", [""])[0]
        if not task_id:
            return self.send_json(400, {"error": "missing task"})
        try:
            state = state_view.load_view(self.server.vault)
        except ValueError:
            return self.send_json(500, {"error": "state.json is unreadable"})
        code, payload = state_view.unit_payload(self.server.vault, state, task_id)
        return self.send_json(code, payload)

    def get_author(self, parsed, body, state, task):
        q = urllib.parse.parse_qs(parsed.query)
        return self.send_json(200, llm.author_status(q.get("since", ["0"])[0], q.get("recheck", [""])[0] == "1"))

    def get_providers(self, parsed, body, state, task):
        cfg = config.load_config(self.server.vault)[0]
        return self.send_json(200, {"providers": llm.detect_providers(), "active": llm.resolve_provider(cfg),
                                    "configured": cfg["llm"]["provider"]})

    def get_index(self, parsed, body, state, task):
        return self.send_file(os.path.join(DASH, "index.html"), {"Content-Security-Policy": PAGE_CSP})

    def get_state(self, parsed, body, state, task):
        return self.send_json(200, state_view.api_state(self.server.vault, VERSION))

    def get_stamp(self, parsed, body, state, task):
        return self.send_json(200, {"stamp": state_view.change_stamp(self.server.vault)})

    def get_favicon(self, parsed, body, state, task):
        return self.send_file(os.path.join(DASH, "favicon.svg"))

    def get_health(self, parsed, body, state, task):
        return self.send_json(200, {"ok": True, "now": now_iso(), "version": VERSION})

    def get_config(self, parsed, body, state, task):
        cfg, err = config.load_config(self.server.vault)
        return self.send_json(200, {"config": cfg, "defaults": config.DEFAULT_CONFIG, "error": err})

    def get_profile(self, parsed, body, state, task):
        return self.send_json(200, learner.profile_payload(self.server.vault.root))

    def get_tutor(self, parsed, body, state, task):
        return self.send_json(200, overseer.tutor_payload(self.server.vault.root))

    # POST handlers
    def post_config(self, parsed, body, state, task):
        """Save settings. {"reset": true} goes back to the defaults."""
        try:
            if body.get("reset"):
                cfg = config.merged_config({})
            else:
                cfg = config.clean_config(body.get("config"))
        except ValueError as exc:
            return self.send_json(400, {"error": str(exc)})
        config.save_config(self.server.vault, cfg)
        return self.send_json(200, {"ok": True, "config": cfg})

    def post_author(self, parsed, body, state, task):
        code, payload = llm.author_start(body)
        return self.send_json(code, payload)

    def post_author_stop(self, parsed, body, state, task):
        return self.send_json(200, llm.author_stop())

    def post_author_reset(self, parsed, body, state, task):
        return self.send_json(200, llm.author_reset())

    def post_grade(self, parsed, body, state, task):
        cfg = config.load_config(self.server.vault)[0]
        try:
            res = grader.grade_attempt(self.server.vault.root, body.get("attempt"), cfg,
                                       datetime.now().astimezone(), later=_in_background)
        except grader.GraderError as exc:
            payload = {"error": str(exc)}
            if exc.reasons:
                payload["reasons"] = exc.reasons
            return self.send_json(exc.code, payload)
        if isinstance(res, dict) and res.get("ok") is False:
            submissions.append_inbox(self.server.vault, {"id": uuid.uuid4().hex[:10], "ts": now_iso(),
                                                         "kind": "withdraw", "ref": body.get("attempt")})
            return self.send_json(200, res)
        postgrade.kick(self.server.vault.root, cfg)
        try:
            state_view.refresh_progress(self.server.vault)
        except (OSError, ValueError):
            pass
        return self.send_json(200, {"ok": True, "grade": res["grade"], "progress": res["progress"]})

    def post_question_hint(self, parsed, body, state, task):
        n = body.get("n")
        if task is None or type(n) is not int or n < 1 or \
                n not in live_help.question_numbers(self.server.vault.root, task):
            return self.send_json(400, {"error": "invalid task or n"})
        topic, _found = state_view.find_task_topic(state, task.get("id"))
        topic_id = topic.get("id") if isinstance(topic, dict) else body.get("topic")
        cfg = config.load_config(self.server.vault)[0]
        try:
            result = live_help.hint(self.server.vault.root, topic_id, task.get("id"), n, cfg)
        except live_help.LiveHelpError as exc:
            return self.send_json(exc.code, {"error": str(exc)})
        return self.send_json(200, {"text": result["text"], "source": result["source"]})

    def post_explain(self, parsed, body, state, task):
        selection = body.get("selection")
        if task is None:
            return self.send_json(400, {"error": "invalid task"})
        if not isinstance(selection, str) or not 2 <= len(selection.strip()) <= 1000:
            return self.send_json(400, {"error": "select between 2 and 1000 characters"})
        topic, _found = state_view.find_task_topic(state, task.get("id"))
        topic_id = topic.get("id") if isinstance(topic, dict) else body.get("topic")
        cfg = config.load_config(self.server.vault)[0]
        try:
            result = live_help.explain(self.server.vault.root, topic_id, task.get("id"), selection, cfg)
        except live_help.LiveHelpError as exc:
            return self.send_json(exc.code, {"error": str(exc)})
        return self.send_json(200, {"text": result["text"]})

    def post_socratic(self, parsed, body, state, task):
        try:
            res = grader.socratic_turn(self.server.vault.root, body.get("attempt"), body.get("message"),
                                       body.get("history") if "history" in body else [],
                                       config.load_config(self.server.vault)[0])
        except grader.GraderError as exc:
            return self.send_json(exc.code, {"error": str(exc)})
        return self.send_json(200, {"ok": True, "probe": res["probe"], "turn": res["turn"], "done": res["done"]})

    def post_traces_delete(self, parsed, body, state, task):
        if body.get("confirm") is not True:
            return self.send_json(400, {"error": "say confirm: true"})
        return self.send_json(200, {"ok": True, "deleted": traces.delete_traces(self.server.vault)})

    def post_hints(self, parsed, body, state, task):
        n = body.get("n")
        if traces.hints_for(self.server.vault, task) is None or not isinstance(n, int):
            return self.send_json(404, {"error": "no such hint"})
        try:
            return self.send_json(200, {"ok": True, "hint": traces.open_hint(self.server.vault, task, n)})
        except ValueError as exc:
            return self.send_json(404, {"error": str(exc)})

    def post_inbox(self, parsed, body, state, task):
        try:
            entry = submissions.clean_submission(self.server.vault, body, state)
        except ValueError as exc:
            return self.send_json(400, {"error": str(exc)})
        submissions.append_inbox(self.server.vault, entry)
        if entry.get("kind") in ("profile-note", "profile-dispute"):
            _in_background(lambda: _update_profile(self.server.vault))
        if entry.get("kind") == "dispute":
            disputes.put(self.server.vault.root, entry.get("ref"), "running", None,
                         datetime.now().astimezone())
            _in_background(lambda: _regrade(self.server.vault, entry))
        return self.send_json(201, {"ok": True, "id": entry["id"], "ts": entry["ts"]})

    def post_withdraw(self, parsed, body, state, task):
        ref = body.get("id")
        if ref not in {e.get("id") for e in evidence.pending(self.server.vault.inbox_entries(),
                                                            read_jsonl(self.server.vault.grades))}:
            return self.send_json(404, {"error": "no pending submission with that id"})
        submissions.append_inbox(self.server.vault, {"id": uuid.uuid4().hex[:10], "ts": now_iso(),
                                                     "kind": "withdraw", "ref": ref})
        return self.send_json(200, {"ok": True})

    def post_tutor_decide(self, parsed, body, state, task):
        try:
            rule = overseer.decide(self.server.vault.root, body.get("id"), body.get("decision"),
                                   now=datetime.now().astimezone())
        except overseer.OverseerError as exc:
            return self.send_json(exc.code, {"error": str(exc)})
        return self.send_json(200, {"ok": True, "rule": rule})

    def post_tutor_remove(self, parsed, body, state, task):
        try:
            rule = overseer.remove(self.server.vault.root, body.get("id"),
                                   now=datetime.now().astimezone())
        except overseer.OverseerError as exc:
            return self.send_json(exc.code, {"error": str(exc)})
        return self.send_json(200, {"ok": True, "rule": rule})

    def post_tutor_retire(self, parsed, body, state, task):
        try:
            rule = overseer.retire(self.server.vault.root, body.get("id"), body.get("decision"),
                                   now=datetime.now().astimezone())
        except overseer.OverseerError as exc:
            return self.send_json(exc.code, {"error": str(exc)})
        return self.send_json(200, {"ok": True, "rule": rule})

    def post_blocks(self, parsed, body, state, task):
        try:
            entry = submissions.clean_block(self.server.vault, body)
        except ValueError as exc:
            return self.send_json(400, {"error": str(exc)})
        added = submissions.append_block(self.server.vault, entry)
        new = state_view.sync_keepsakes(self.server.vault) if added else []
        return self.send_json(201 if added else 200, {"ok": True, "duplicate": not added,
                                                      "keepsakes": [i["id"] for i in new]})


def _in_background(task):
    threading.Thread(target=task, daemon=True).start()


def _regrade(vault, entry):
    now = datetime.now().astimezone()
    try:
        grader.regrade_dispute(vault.root, entry.get("ref"), config.load_config(vault)[0], now=now)
    except Exception as exc:
        disputes.put(vault.root, entry.get("ref"), "failed", None, now)
        if sys.stderr is not None:
            sys.stderr.write("regrade failed: %s\n" % exc)


def resume_pending_disputes(vault):
    now = datetime.now().astimezone()
    entries = disputes.read(vault.root)
    grades = read_jsonl(os.path.join(vault.root, "_system", "grades.jsonl"))
    for grade_id, entry in entries.items():
        if not isinstance(entry, dict) or entry.get("state") != "running":
            continue
        after = next((grade for grade in grades if isinstance(grade, dict)
                      and grade.get("type") == "grade" and grade.get("regrade_of") == grade_id), None)
        if after is not None:
            before = next((grade for grade in grades if isinstance(grade, dict)
                           and grade.get("type") == "grade" and grade.get("id") == grade_id), None)
            outcome, up, down = grader.dispute_outcome(before or {}, after)
            disputes.put(vault.root, grade_id, outcome, after.get("id"), now, up=up, down=down)
        else:
            _in_background(lambda gid=grade_id: _regrade(vault, {"ref": gid}))


def _recheck_held_exercises(vault):
    try:
        gate.recheck_held_exercises(vault.root)
    except Exception as exc:
        if sys.stderr is not None:
            sys.stderr.write("exercise recheck failed: %s\n" % exc)


def _update_profile(vault):
    try:
        learner.profile_after_learner_input(vault.root, config.load_config(vault)[0],
                                            now=datetime.now().astimezone())
    except Exception as exc:
        if sys.stderr is not None:
            sys.stderr.write("profile update failed: %s\n" % exc)


GET_ROUTES = {
    "/api/traces": (Handler.get_traces, False, False),
    "/api/hints": (Handler.get_hints, True, True),
    "/api/attempts": (Handler.get_attempts, True, True),
    "/api/unit": (Handler.get_unit, False, False),
    "/api/author": (Handler.get_author, False, False),
    "/api/providers": (Handler.get_providers, False, False),
    "/": (Handler.get_index, False, False),
    "/index.html": (Handler.get_index, False, False),
    "/api/state": (Handler.get_state, False, False),
    "/api/stamp": (Handler.get_stamp, False, False),
    "/favicon.ico": (Handler.get_favicon, False, False),
    "/api/health": (Handler.get_health, False, False),
    "/api/config": (Handler.get_config, False, False),
    "/api/profile": (Handler.get_profile, False, False),
    "/api/tutor": (Handler.get_tutor, False, False),
}

POST_ROUTES = {
    "/api/config": (Handler.post_config, False, False),
    "/api/author": (Handler.post_author, False, False),
    "/api/author/stop": (Handler.post_author_stop, False, False),
    "/api/author/reset": (Handler.post_author_reset, False, False),
    "/api/traces/delete": (Handler.post_traces_delete, True, False),
    "/api/hints": (Handler.post_hints, True, True),
    "/api/inbox": (Handler.post_inbox, True, False),
    "/api/withdraw": (Handler.post_withdraw, True, False),
    "/api/blocks": (Handler.post_blocks, True, False),
    "/api/tutor/decide": (Handler.post_tutor_decide, False, False),
    "/api/tutor/remove": (Handler.post_tutor_remove, False, False),
    "/api/tutor/retire": (Handler.post_tutor_retire, False, False),
    "/api/grade": (Handler.post_grade, False, False),
    "/api/socratic": (Handler.post_socratic, False, False),
    "/api/question-hint": (Handler.post_question_hint, True, True),
    "/api/explain": (Handler.post_explain, True, True),
}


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


def migrate_before_serving(vault):
    try:
        with open(vault.state, encoding="utf-8") as fh:
            state = json.load(fh)
    except (OSError, ValueError):
        return
    if not isinstance(state, dict) or state.get("schema") != 1:
        return
    try:
        migrate.run(vault.root, datetime.now().astimezone())
    except Exception as exc:
        if sys.stderr is not None:
            sys.stderr.write("migration to schema 2 failed: %s\n" % exc)


def make_server(vault, port):
    vault = Vault(vault, port)
    vault.install_trace_helper()
    llm.configure(vault.root, now_iso, lambda: evidence.pending(vault.inbox_entries(), read_jsonl(vault.grades)))
    migrate_before_serving(vault)
    add_types()
    httpd = Server((HOST, vault.port), Handler)
    httpd.vault = vault
    httpd.daemon_threads = True
    postgrade.start(vault.root)
    postgrade.kick(vault.root, config.load_config(vault)[0])
    threading.Thread(target=resume_pending_disputes, args=(vault,), daemon=True).start()
    threading.Thread(target=_recheck_held_exercises, args=(vault,), daemon=True).start()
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
    root = httpd.vault.root
    if sys.stderr is None or sys.stdout is None:     # pythonw.exe (Windows login task) has no console: log to a file
        os.makedirs(os.path.join(root, "_system", "logs"), exist_ok=True)
        log = open(os.path.join(root, "_system", "logs", "dashboard.log"), "a", encoding="utf-8", buffering=1)
        sys.stderr = sys.stderr or log
        sys.stdout = sys.stdout or log
    sys.stderr.write("%s edu4self %s on http://%s:%d (vault %s)\n"
                     % (now_iso(), VERSION, HOST, httpd.vault.port, root))
    try:
        httpd.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        llm.author_stop()
        httpd.server_close()


if __name__ == "__main__":
    sys.exit(main())
