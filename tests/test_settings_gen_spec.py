import os
import shutil
import subprocess
import sys
import tempfile
import unittest

ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
TS_FILE = os.path.join("web", "src", "settings.generated.ts")
DOCS_FILE = os.path.join("docs", "CUSTOMIZING.md")
START = b"<!-- settings:start -->"
END = b"<!-- settings:end -->"
NEW_ROW = (
    '    Setting("water.sound", True, bool, "boolean",\n'
    '            "play a chime with each water reminder",\n'
    '            "`true` or `false`"),\n'
)


def copy_repo(dest):
    ignore = shutil.ignore_patterns("__pycache__")
    os.makedirs(os.path.join(dest, "web"))
    for name in ("app", "tools", "docs"):
        shutil.copytree(os.path.join(ROOT, name), os.path.join(dest, name), ignore=ignore)
    shutil.copytree(os.path.join(ROOT, "web", "src"), os.path.join(dest, "web", "src"), ignore=ignore)


def read_bytes(root, relative):
    with open(os.path.join(root, relative), "rb") as fh:
        return fh.read()


def outside_markers(data):
    return data[:data.index(START)], data[data.index(END) + len(END):]


def run_generator(root, *args):
    return subprocess.run(
        [sys.executable, os.path.join("tools", "gen_settings.py")] + list(args),
        cwd=root,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        universal_newlines=True,
    )


def add_water_sound_row(root):
    path = os.path.join(root, "app", "config.py")
    with open(path, encoding="utf-8") as fh:
        text = fh.read()
    marker = "SETTINGS = (\n"
    if marker not in text:
        raise AssertionError("app/config.py no longer starts SETTINGS with %r" % marker)
    with open(path, "w", encoding="utf-8") as fh:
        fh.write(text.replace(marker, marker + NEW_ROW, 1))


def ts_block(text, name):
    lines = text.splitlines()
    header = "  %s: {" % name
    if header not in lines:
        raise AssertionError("no %s block in settings.generated.ts" % name)
    body = []
    for line in lines[lines.index(header) + 1:]:
        if line == "  };":
            return "\n".join(body)
        body.append(line)
    raise AssertionError("%s block in settings.generated.ts is never closed" % name)


class SettingsGenSpecTest(unittest.TestCase):
    def setUp(self):
        self.root = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.root, True)
        copy_repo(self.root)

    def test_check_passes_on_committed_repo(self):
        result = run_generator(self.root, "--check")
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)

    def test_new_row_makes_check_name_both_files(self):
        add_water_sound_row(self.root)
        result = run_generator(self.root, "--check")
        self.assertEqual(result.returncode, 1, result.stdout + result.stderr)
        lines = [line for line in result.stdout.splitlines() if line.strip()]
        self.assertEqual(len(lines), 2, result.stdout)
        self.assertTrue(any(TS_FILE in line for line in lines), result.stdout)
        self.assertTrue(any(DOCS_FILE in line for line in lines), result.stdout)

    def test_generator_refreshes_both_files(self):
        add_water_sound_row(self.root)
        ts_before = read_bytes(self.root, TS_FILE)
        docs_before = read_bytes(self.root, DOCS_FILE)

        check = run_generator(self.root, "--check")
        self.assertEqual(check.returncode, 1, check.stdout + check.stderr)
        self.assertEqual(read_bytes(self.root, TS_FILE), ts_before)
        self.assertEqual(read_bytes(self.root, DOCS_FILE), docs_before)

        result = run_generator(self.root)
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)

        ts_after = read_bytes(self.root, TS_FILE).decode("utf-8")
        self.assertIn("sound: boolean", ts_block(ts_after, "water"))

        docs_after = read_bytes(self.root, DOCS_FILE)
        self.assertEqual(outside_markers(docs_before), outside_markers(docs_after))
        rows = [line for line in docs_after.decode("utf-8").splitlines()
                if line.startswith("| `water.sound` |")]
        self.assertEqual(len(rows), 1, docs_after.decode("utf-8"))
        self.assertIn("play a chime with each water reminder", rows[0])
        self.assertIn("`true` or `false`", rows[0])
        self.assertTrue(rows[0].rstrip().endswith("`true` |"), rows[0])

        final = run_generator(self.root, "--check")
        self.assertEqual(final.returncode, 0, final.stdout + final.stderr)


if __name__ == "__main__":
    unittest.main()
