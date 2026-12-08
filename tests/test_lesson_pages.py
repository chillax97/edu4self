import http.client
import json
import os
import re
import shutil
import socket
import subprocess
import sys
import tempfile
import threading
import unittest

ENGINE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
from test_server import make_vault  # noqa: E402

APP = os.path.join(ENGINE, "app")
CLI = os.path.join(ENGINE, "edu4self")
TOKENS = os.path.join(ENGINE, "web", "src", "tokens.css")
sys.path.insert(0, APP)
import server  # noqa: E402
import vault_pages  # noqa: E402


def free_port():
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


class LessonBackBarTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="edu4self-backbar-")
        env = dict(os.environ, EDU4SELF_CONFIG_HOME=os.path.join(self.tmp, "cfg"))
        self.vault = os.path.join(self.tmp, "vault")
        subprocess.run([sys.executable, CLI, "init", self.vault, "--name", "Tester"], env=env, check=True,
                       stdout=subprocess.PIPE, stderr=subprocess.PIPE)
        self.port = free_port()
        self.httpd = server.make_server(self.vault, self.port)
        threading.Thread(target=self.httpd.serve_forever, daemon=True).start()

    def tearDown(self):
        self.httpd.shutdown()
        self.httpd.server_close()
        shutil.rmtree(self.tmp, ignore_errors=True)

    def get(self, path):
        c = http.client.HTTPConnection("127.0.0.1", self.port, timeout=5)
        c.request("GET", path, headers={"Host": "127.0.0.1:%d" % self.port})
        r = c.getresponse()
        body = r.read()
        c.close()
        return r.status, body, r

    def anchors(self, html):
        out = []
        for tag in re.findall(r"<a\b[^>]*>", html, re.I):
            out.append({m.group(1).lower(): m.group(3) for m in re.finditer(r"""([\w:-]+)\s*=\s*(["'])(.*?)\2""", tag, re.S)})
        return out

    def state_path(self):
        return os.path.join(self.vault, "_system", "state.json")

    def test_A2_1_the_lesson_page_has_a_back_bar_to_its_submit_form_and_the_dashboard(self):
        code, body, _ = self.get("/vault/how-learning-works/lessons/0001-retrieval-beats-rereading.html")
        self.assertEqual(code, 200)
        html = body.decode("utf-8")
        self.assertIn("data-edu-back", html)
        anchors = self.anchors(html)
        submit = [a for a in anchors if a.get("href") == "/#submit=hlw-lesson-01"]
        home = [a for a in anchors if a.get("href") == "/"]
        self.assertTrue(submit, "a link back to the lesson's submit form")
        self.assertTrue(home, "a link back to the dashboard")
        self.assertEqual(submit[0].get("target"), "_top")
        self.assertEqual(home[0].get("target"), "_top")

    def test_A2_2_a_probe_markdown_page_has_the_back_bar_and_its_submit_link(self):
        code, body, _ = self.get("/vault/how-learning-works/probes/0001-how-you-study-now.md")
        self.assertEqual(code, 200)
        html = body.decode("utf-8")
        self.assertIn("data-edu-back", html)
        self.assertIn("/#submit=hlw-probe-01", [a.get("href") for a in self.anchors(html)])

    def test_A2_3_the_same_markdown_as_raw_text_has_no_back_bar(self):
        code, body, _ = self.get("/vault/how-learning-works/probes/0001-how-you-study-now.md?raw=1")
        self.assertEqual(code, 200)
        self.assertNotIn("data-edu-back", body.decode("utf-8", "replace"))

    def test_A2_4_a_note_that_is_no_task_has_no_back_bar(self):
        code, body, _ = self.get("/vault/Home.md")
        self.assertEqual(code, 200)
        self.assertNotIn("data-edu-back", body.decode("utf-8", "replace"))

    def test_A2_5_a_done_task_gets_no_back_bar(self):
        with open(self.state_path(), encoding="utf-8") as fh:
            st = json.load(fh)
        task = next(t for t in st["topics"][0]["queue"] if t["id"] == "hlw-probe-01")
        task["status"] = "done"
        with open(self.state_path(), "w", encoding="utf-8") as fh:
            json.dump(st, fh)
        code, body, _ = self.get("/vault/how-learning-works/probes/0001-how-you-study-now.md")
        self.assertEqual(code, 200)
        self.assertNotIn("data-edu-back", body.decode("utf-8", "replace"))


def read_json(path):
    with open(path, encoding="utf-8") as fh:
        return json.load(fh)


def write_json(path, data):
    with open(path, "w", encoding="utf-8") as fh:
        json.dump(data, fh)


def request(port, path, headers=None):
    c = http.client.HTTPConnection("127.0.0.1", port, timeout=5)
    h = {"Host": "127.0.0.1:%d" % port}
    h.update(headers or {})
    c.request("GET", path, headers=h)
    r = c.getresponse()
    data = r.read()
    c.close()
    return r.status, data, r


def opt(args, name):
    return args[args.index(name) + 1] if name in args else None


class FenceTest(unittest.TestCase):
    def test_fenced_kinds_deny_writes_to_the_system_files_and_still_deny_bash(self):
        kinds = ["chat", "topic"] + list(server.FENCED)
        for kind in kinds:
            args = server.claude_args("prompt", None, kind)
            self.assertIsInstance(args, list, kind)
            denied = opt(args, "--disallowedTools")
            self.assertIsNotNone(denied, kind)
            rules = denied.split(",")
            self.assertIn("Bash", rules, kind)
            for tool in ("Edit", "Write", "MultiEdit"):
                for path in ("./_system/inbox.jsonl", "./_system/blocks.jsonl"):
                    rule = "%s(%s)" % (tool, path)
                    self.assertIn(rule, rules, "%s: %s" % (kind, rule))


PROBE_MARKDOWN = ("---\ntags: [probe]\nstatus: open\n---\n# Probe 0001: Title\n\nSome **bold** and `code` text.\n\n"
         "1. First question\n2. Second <script>alert(1)</script>\n\n- item a\n- item b\n\n```\nx = 1 < 2\n```\n")


class MarkdownServedReadableTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.mkdtemp(prefix="edu4self-backlog-md-")
        cls.vault, _ = make_vault(cls.tmp)
        cls.probe = os.path.join(cls.vault, "how-learning-works", "probes", "x.md")
        with open(cls.probe, "w", encoding="utf-8", newline="") as fh:
            fh.write(PROBE_MARKDOWN)
        cls.httpd = None
        cls.start_error = None
        try:
            cls.port = free_port()
            cls.httpd = server.make_server(cls.vault, cls.port)
            threading.Thread(target=cls.httpd.serve_forever, daemon=True).start()
        except OSError as exc:
            cls.start_error = str(exc)

    @classmethod
    def tearDownClass(cls):
        if cls.httpd is not None:
            cls.httpd.shutdown()
            cls.httpd.server_close()
        shutil.rmtree(cls.tmp, ignore_errors=True)

    def require_server(self):
        if self.start_error is not None:
            self.fail("could not start the test server: " + self.start_error)

    def test_markdown_renders_to_sandboxed_html(self):
        self.require_server()
        code, data, r = request(self.port, "/vault/how-learning-works/probes/x.md")
        self.assertEqual(code, 200)
        ctype = r.getheader("Content-Type") or ""
        self.assertTrue(ctype.startswith("text/html"), ctype)
        self.assertIn("sandbox", r.getheader("Content-Security-Policy") or "")
        body = data.decode("utf-8")
        self.assertNotIn("status: open", body)
        self.assertIn("<h1>Probe 0001: Title</h1>", body)
        self.assertIn("<strong>bold</strong>", body)
        self.assertIn("<code>code</code>", body)
        self.assertIn("<ol>", body)
        self.assertIn("</ol>", body)
        ordered = body[body.index("<ol>"):body.index("</ol>")]
        self.assertEqual(ordered.count("<li>"), 2)
        self.assertIn("<ul>", body)
        self.assertIn("<pre><code>", body)
        self.assertIn("x = 1 &lt; 2", body)
        self.assertIn("&lt;script&gt;", body)
        self.assertNotIn("<script>alert", body)

    def test_raw_serves_the_original_text(self):
        self.require_server()
        code, data, r = request(self.port, "/vault/how-learning-works/probes/x.md?raw=1")
        self.assertEqual(code, 200)
        ctype = r.getheader("Content-Type") or ""
        self.assertTrue(ctype.startswith("text/plain"), ctype)
        self.assertEqual(data.decode("utf-8"), PROBE_MARKDOWN)

PROBE_PAGE = "/vault/how-learning-works/probes/0001-how-you-study-now.md"
LESSON_PAGE = "/vault/how-learning-works/lessons/0002-a-lesson.md"
LESSON_MD = "\n".join([
    "# Reading and running",
    "",
    "Read the **notes**, run `python3 edu4self serve`, then open the docs.",
    "",
    "```python",
    'print("hello")',
    "```",
    "",
    "- first point",
    "- second point",
    "",
])


def read_tokens():
    with open(TOKENS, encoding="utf-8") as fh:
        return fh.read()


def token_value(css, name):
    m = re.search(r"%s\s*:\s*([^;]+);" % re.escape(name), css)
    return m.group(1).strip() if m else None


def style_text(page):
    blocks = re.findall(r"<style[^>]*>(.*?)</style>", page, re.S | re.I)
    return "\n".join(blocks)


def css_rules(css):
    return [(" ".join(m.group(1).split()), m.group(2))
            for m in re.finditer(r"([^{}]+)\{([^{}]*)\}", css)]


def declarations(block):
    out = {}
    for part in block.split(";"):
        if ":" in part:
            key, value = part.split(":", 1)
            out[key.strip().lower()] = value.strip()
    return out


def selector_list(selector):
    return [" ".join(s.split()).lower() for s in selector.split(",") if s.strip()]


def has_simple_selector(selector, tag):
    return re.search(r"(?<![\w-])" + re.escape(tag) + r"(?![\w-])", selector) is not None


def rules_for(css, tag, without=None):
    found = []
    for selector, block in css_rules(css):
        sels = selector_list(selector)
        if any(has_simple_selector(s, tag) and (without is None or not has_simple_selector(s, without))
               for s in sels):
            found.append((selector, declarations(block)))
    return found


def font_parts(value):
    return [re.sub(r"\s+", " ", p.strip().strip("\"'").lower()) for p in value.split(",")]


def css_variables(css):
    return {m.group(1).lower(): m.group(2).strip()
            for m in re.finditer(r"(--[a-z0-9-]+)\s*:\s*([^;}]+)", css, re.I)}


def resolve_value(value, variables):
    m = re.fullmatch(r"var\(\s*(--[a-z0-9-]+)\s*(?:,\s*([^)]+))?\)", value.strip(), re.I)
    if m:
        return variables.get(m.group(1).lower(), (m.group(2) or "").strip())
    return value.strip()


def same_colour(a, b):
    return re.sub(r"\s+", "", a).lower() == re.sub(r"\s+", "", b).lower()


def parse_hex(value):
    v = value.strip().lower()
    if not re.fullmatch(r"#[0-9a-f]{3}|#[0-9a-f]{6}", v):
        return None
    if len(v) == 4:
        v = "#" + "".join(c * 2 for c in v[1:])
    return tuple(int(v[i:i + 2], 16) for i in (1, 3, 5))


def channel(value):
    value = value / 255.0
    return value / 12.92 if value <= 0.03928 else ((value + 0.055) / 1.055) ** 2.4


def luminance(rgb):
    r, g, b = rgb
    return 0.2126 * channel(r) + 0.7152 * channel(g) + 0.0722 * channel(b)


def contrast_ratio(rgb_a, rgb_b):
    la, lb = luminance(rgb_a), luminance(rgb_b)
    hi, lo = max(la, lb), min(la, lb)
    return (hi + 0.05) / (lo + 0.05)


class MarkdownLookTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.mkdtemp(prefix="edu4self-look-")
        context = dict(os.environ, EDU4SELF_CONFIG_HOME=os.path.join(cls.tmp, "cfg"))
        cls.vault = os.path.join(cls.tmp, "vault")
        subprocess.run([sys.executable, CLI, "init", cls.vault, "--name", "Kim"], env=context, check=True,
                       stdout=subprocess.PIPE, stderr=subprocess.PIPE)
        lesson_path = os.path.join(cls.vault, "how-learning-works", "lessons", "0002-a-lesson.md")
        with open(lesson_path, "w", encoding="utf-8") as fh:
            fh.write(LESSON_MD)
        cls.httpd = None
        cls.direct = False
        cls.port = 0
        try:
            cls.port = free_port()
        except PermissionError:
            cls.direct = True
            print("NOTE: local port binding is blocked here; reading md_page's output directly")
        else:
            try:
                cls.httpd = server.make_server(cls.vault, cls.port)
            except PermissionError as exc:
                if exc.errno != 1:
                    raise
                cls.direct = True
                print("NOTE: local port binding is blocked here; reading md_page's output directly")
            else:
                threading.Thread(target=cls.httpd.serve_forever, daemon=True).start()

    @classmethod
    def tearDownClass(cls):
        if cls.httpd is not None:
            cls.httpd.shutdown()
            cls.httpd.server_close()
        shutil.rmtree(cls.tmp, ignore_errors=True)

    def get(self, path):
        if self.direct:
            rel = path[len("/vault/"):]
            target = os.path.join(self.vault, *rel.split("/"))
            with open(target, "rb") as fh:
                page = vault_pages.md_page(fh.read().decode("utf-8", errors="replace"), rel.rsplit("/", 1)[-1])
            return 200, page.decode("utf-8", errors="replace")
        conn = http.client.HTTPConnection("127.0.0.1", self.port, timeout=10)
        conn.request("GET", path, headers={"Host": "127.0.0.1:%d" % self.port})
        response = conn.getresponse()
        body = response.read()
        conn.close()
        return response.status, body.decode("utf-8", errors="replace")

    def check_pages(self):
        tokens = read_tokens()
        sans = token_value(tokens, "--font-sans")
        serif = token_value(tokens, "--font-serif")
        accent = token_value(tokens, "--cobalt")
        self.assertIsNotNone(sans, "--font-sans missing from tokens.css")
        self.assertIsNotNone(serif, "--font-serif missing from tokens.css")
        self.assertIsNotNone(accent, "--cobalt missing from tokens.css")
        sans, serif = font_parts(sans), font_parts(serif)

        pages = {}
        for label, path in (("probe", PROBE_PAGE), ("lesson", LESSON_PAGE)):
            code, page = self.get(path)
            self.assertEqual(code, 200, "the %s markdown page did not load" % label)
            self.assertIn("<style", page.lower(), "the %s page carries no inline style" % label)
            pages[label] = page

        for label, page in pages.items():
            css = style_text(page)
            low = page.lower()
            self.assertNotIn("<link", low, "%s: a <link> tag asks for an external file" % label)
            self.assertNotIn("@import", css.lower(), "%s: @import asks for an external stylesheet" % label)
            self.assertNotIn("url(http", css.lower(), "%s: an external url() request" % label)
            self.assertNotIn("url(//", css.lower(), "%s: an external url() request" % label)

            self.assertRegex(css, r"max-width\s*:\s*72ch", "%s: page width is not 72ch" % label)
            self.assertRegex(css, r"line-height\s*:\s*1\.6(?![\d.])", "%s: line-height is not 1.6" % label)

            body_fonts = [d["font-family"] for _, d in rules_for(css, "body") if "font-family" in d]
            self.assertTrue(any(font_parts(v) == sans for v in body_fonts),
                            "%s: body font stack is not tokens.css --font-sans (%r)" % (label, body_fonts))

            for tag in ("h1", "h2", "h3"):
                fonts = [d["font-family"] for _, d in rules_for(css, tag) if "font-family" in d]
                self.assertTrue(any(font_parts(v) == serif for v in fonts),
                                "%s: %s font stack is not tokens.css --font-serif (%r)" % (label, tag, fonts))

            pre_rules = rules_for(css, "pre")
            self.assertTrue(any("background" in d and "padding" in d for _, d in pre_rules),
                            "%s: code blocks are not styled (pre needs a background and padding)" % label)

            code_rules = rules_for(css, "code", without="pre")
            self.assertTrue(any("font-family" in d and "mono" in d["font-family"].lower() for _, d in code_rules),
                            "%s: inline code has no monospace font" % label)
            self.assertTrue(any(any(k in d for k in ("background", "border", "padding")) for _, d in code_rules),
                            "%s: inline code is not styled" % label)

            variables = css_variables(css)
            link_colours = [resolve_value(d["color"], variables)
                            for _, d in rules_for(css, "a") if "color" in d]
            self.assertTrue(any(same_colour(c, accent) for c in link_colours),
                            "%s: links are not in the accent colour %s (%r)" % (label, accent, link_colours))

    def check_ink_faint(self):
        tokens = read_tokens()
        faint = parse_hex(token_value(tokens, "--ink-faint") or "")
        muted = parse_hex(token_value(tokens, "--ink-muted") or "")
        canvas = parse_hex(token_value(tokens, "--canvas") or "")
        self.assertIsNotNone(faint, "--ink-faint is not a hex colour")
        self.assertIsNotNone(muted, "--ink-muted is not a hex colour")
        self.assertIsNotNone(canvas, "--canvas is not a hex colour")

        white = (255, 255, 255)
        for label, background in (("#ffffff", white), ("the page background (--canvas)", canvas)):
            ratio = contrast_ratio(faint, background)
            self.assertGreaterEqual(ratio, 4.5 - 1e-9,
                                    "--ink-faint on %s is %.2f:1, below 4.5:1" % (label, ratio))

        self.assertGreater(luminance(faint), luminance(muted),
                           "--ink-faint reads darker than --ink-muted")

    def test_1_markdown_pages_use_the_dashboard_look(self):
        self.check_pages()

    def test_2_ink_faint_is_readable(self):
        self.check_ink_faint()


if __name__ == "__main__":
    unittest.main()
