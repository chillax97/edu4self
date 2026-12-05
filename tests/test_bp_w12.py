"""W12: legacy markdown pages share the dashboard look; --ink-faint is readable.

One check per numbered item of W12.md: the pages a learner opens over HTTP from a
freshly initialised vault, and the token values in web/src/tokens.css.
"""
import http.client
import os
import re
import shutil
import socket
import subprocess
import sys
import tempfile
import threading
import traceback
import unittest

ENGINE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
APP = os.path.join(ENGINE, "app")
CLI = os.path.join(ENGINE, "edu4self")
TOKENS = os.path.join(ENGINE, "web", "src", "tokens.css")
sys.path.insert(0, APP)
import server  # noqa: E402

PROBE = "/vault/how-learning-works/probes/0001-how-you-study-now.md"
LESSON = "/vault/how-learning-works/lessons/0002-a-lesson.md"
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


def free_port():
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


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


class W12Test(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.mkdtemp(prefix="edu4self-w12-")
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
        if cls.direct:
            server.configure(cls.vault, cls.port)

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
                page = server.md_page(fh.read().decode("utf-8", errors="replace"), rel.rsplit("/", 1)[-1])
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
        for label, path in (("probe", PROBE), ("lesson", LESSON)):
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


class Reporter(unittest.TestResult):
    def _name(self, test):
        return test.id().rsplit(".", 1)[-1]

    def addSuccess(self, test):
        super().addSuccess(test)
        print("PASS %s" % self._name(test))

    def addFailure(self, test, err):
        super().addFailure(test, err)
        print("FAIL %s: %s" % (self._name(test), err[1]))
        sys.stdout.write("".join(traceback.format_exception(*err)))

    def addError(self, test, err):
        super().addError(test, err)
        if isinstance(test, unittest.suite._ErrorHolder) or not hasattr(test, "id"):
            print("SETUP ERROR %s: %s" % (test, err[1]))
        else:
            print("ERROR %s: %s" % (self._name(test), err[1]))
        sys.stdout.write("".join(traceback.format_exception(*err)))

    def addSkip(self, test, reason):
        super().addSkip(test, reason)
        print("SKIP %s: %s" % (self._name(test), reason))


if __name__ == "__main__":
    suite = unittest.defaultTestLoader.loadTestsFromTestCase(W12Test)
    result = Reporter(descriptions=False)
    suite.run(result)
    sys.exit(0 if result.wasSuccessful() else 1)
