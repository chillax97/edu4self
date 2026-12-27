import ast
import glob
import importlib.util
import os
import sys
import sysconfig
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
SOURCES = sorted(glob.glob(os.path.join(ROOT, "app", "*.py"))) + [os.path.join(ROOT, "edu4self")]
APP_MODULES = {os.path.splitext(os.path.basename(p))[0] for p in glob.glob(os.path.join(ROOT, "app", "*.py"))}
NETWORK_CALLERS = {
    ("app/llm.py", "complete_json"),
    ("app/mcp_server.py", "_open"),
    ("edu4self", "health"),
    ("edu4self", "latest_release"),
}
GRADES_WRITERS = {
    ("app/evidence.py", "_ingest"),
    ("app/evidence.py", "record_grade"),
    ("app/migrate.py", "run"),
}
WRITE_MARKS = ("_append(", "O_APPEND", '"a"', '"w"', "write_text", "append_jsonl(")


PLATFORM_ONLY = {"msvcrt", "winreg", "_winapi", "winsound", "fcntl", "termios", "pwd", "grp", "resource"}


def is_stdlib(name):
    if name in PLATFORM_ONLY or name in getattr(sys, "stdlib_module_names", ()) or name in sys.builtin_module_names:
        return True
    try:
        spec = importlib.util.find_spec(name)
    except (ImportError, ValueError):
        return False
    origin = (spec and spec.origin) or ""
    base = os.path.realpath(sysconfig.get_paths()["stdlib"])
    return origin in ("built-in", "frozen") or (os.path.realpath(origin).startswith(base) and "site-packages" not in origin)


def parsed():
    for path in SOURCES:
        with open(path, encoding="utf-8") as fh:
            src = fh.read()
        yield os.path.relpath(path, ROOT).replace(os.sep, "/"), src, ast.parse(src)


def innermost_functions(src, tree, needle):
    found = set()
    for fn in ast.walk(tree):
        if not isinstance(fn, (ast.FunctionDef, ast.AsyncFunctionDef)):
            continue
        body = ast.get_source_segment(src, fn) or ""
        if not needle(body):
            continue
        nested = [n for n in ast.walk(fn) if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef)) and n is not fn]
        if not any(needle(ast.get_source_segment(src, n) or "") for n in nested):
            found.add((fn.name, fn.lineno))
    return found


class ArchitectureTest(unittest.TestCase):
    def test_no_runtime_dependencies(self):
        bad = []
        for rel, _, tree in parsed():
            for node in ast.walk(tree):
                if isinstance(node, ast.Import):
                    names = [a.name for a in node.names]
                elif isinstance(node, ast.ImportFrom) and node.level == 0 and node.module:
                    names = [node.module]
                else:
                    continue
                bad += ["%s:%d imports %s" % (rel, node.lineno, n) for n in names if n.split(".")[0] not in APP_MODULES and not is_stdlib(n.split(".")[0])]
        self.assertEqual(bad, [], "no runtime dependencies (CONTRIBUTING.md ground rules)")

    def test_the_server_binds_to_loopback(self):
        with open(os.path.join(ROOT, "app", "server.py"), encoding="utf-8") as fh:
            tree = ast.parse(fh.read())
        hosts = [n.value.value for n in tree.body if isinstance(n, ast.Assign) and isinstance(n.value, ast.Constant)
                 and any(isinstance(t, ast.Name) and t.id == "HOST" for t in n.targets)]
        self.assertEqual(hosts, ["127.0.0.1"], "local-first: app/server.py HOST must be 127.0.0.1")

    def test_only_known_functions_call_the_network(self):
        found = set()
        for rel, src, tree in parsed():
            for name, line in innermost_functions(src, tree, lambda s: "urlopen(" in s or "http.client" in s):
                found.add((rel, name, line))
        unexpected = ["%s:%d %s" % (r, l, n) for r, n, l in sorted(found) if (r, n) not in NETWORK_CALLERS]
        self.assertEqual(unexpected, [], "local-first: a new network call needs a reason in CONTRIBUTING.md")
        self.assertEqual({(r, n) for r, n, _ in found}, NETWORK_CALLERS)

    def test_only_the_engine_writes_grades(self):
        found = set()
        for rel, src, tree in parsed():
            needle = lambda s: ("grades.jsonl" in s or "vault.grades" in s) and any(m in s for m in WRITE_MARKS)
            for name, line in innermost_functions(src, tree, needle):
                found.add((rel, name, line))
        unexpected = ["%s:%d %s" % (r, l, n) for r, n, l in sorted(found) if (r, n) not in GRADES_WRITERS]
        self.assertEqual(unexpected, [], "one writer per file: grades.jsonl is engine only (docs/ARCHITECTURE.md)")
        self.assertEqual({(r, n) for r, n, _ in found}, GRADES_WRITERS)

    def test_the_docs_name_the_rules_these_tests_check(self):
        with open(os.path.join(ROOT, "CONTRIBUTING.md"), encoding="utf-8") as fh:
            contributing = fh.read()
        with open(os.path.join(ROOT, "docs", "ARCHITECTURE.md"), encoding="utf-8") as fh:
            architecture = fh.read()
        self.assertIn("No new runtime dependencies", contributing)
        self.assertIn("Local-first", contributing)
        self.assertIn("api.github.com", contributing)
        self.assertIn("llm.json", contributing)
        self.assertIn("grades.jsonl", architecture)
        self.assertIn("engine only", architecture)


if __name__ == "__main__":
    unittest.main()
