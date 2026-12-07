"""Fail when a doc names a command, flag, setting, endpoint, skill, path or label the code lacks."""
import ast
import glob
import os
import re
import sys
FILE_EXTS = {
    "json", "jsonl", "py", "js", "ts", "tsx", "css", "md", "mjs", "html", "txt",
    "sh", "cfg", "yaml", "yml", "toml", "ini", "svg", "png", "gif", "pyc",
}
DOC_FILES = ["README.md", "AGENTS.md", "CONTRIBUTING.md", "CREDITS.md", "SECURITY.md"]
DOC_GLOBS = ["docs/*.md", "plugin/**/*.md", "template/**/*.md"]
PATH_ROOTS = r"app|web|plugin|template|docs|tests|\.claude-plugin|\.github"
URL_RE = re.compile(r"https?://\S+")
INVOC_RE = re.compile(r"(?P<pre>\./|python3?\s+)edu4self\s+(?P<cmd>[a-z][\w-]*)")
FLAG_RE = re.compile(r"--[a-z][a-z0-9-]*")
KEY_RE = re.compile(r"^[a-z][a-z0-9_]*(?:\.[a-z0-9_]+)+$")
ENDPOINT_RE = re.compile(r"/api/[A-Za-z0-9_/-]+")
SKILL_RE = re.compile(r"/edu4self:([a-z][\w-]*)")
PATH_RE = re.compile(r"(?<![\w./-])((?:%s)/[A-Za-z0-9_./-]+)" % PATH_ROOTS)
TOPBAR_RE = re.compile(r"top bar for (.+)")
ACTION_RE = re.compile(r"\b(?i:press|click|pick|choose|select)\s+"
                       r"((?:[✦+]\s*)?[A-Z][A-Za-z-]*(?:\s+[A-Za-z-]+){0,2})")
STOP_WORDS = {"at", "on", "in", "to", "the", "from", "and", "or", "for", "then",
              "with", "by", "of", "if", "when", "as", "that", "this"}
LABEL_OK = re.compile(r"^(?!.*[{}<>()/:.,=;\"'\\|$@#&*~^]).*$")


def read(path):
    with open(path, encoding="utf-8") as fh:
        return fh.read()


def cli_facts(root):
    tree = ast.parse(read(os.path.join(root, "edu4self")))
    main = next(n for n in tree.body if isinstance(n, ast.FunctionDef) and n.name == "main")
    commands = {}
    current = None

    def parser_name(node):
        if (isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute)
                and node.func.attr == "add_parser" and node.args):
            arg = node.args[0]
            if isinstance(arg, ast.Constant) and isinstance(arg.value, str):
                return arg.value
        return None

    def resolve_common(call):
        vault = True
        for kw in call.keywords:
            if kw.arg == "vault" and isinstance(kw.value, ast.Constant):
                vault = kw.value.value is not False
        return (parser_name(call.args[0]) if call.args else None), {"--port"} | ({"--vault"} if vault else set())

    for stmt in main.body:
        if isinstance(stmt, ast.Assign):
            targets_p = any(isinstance(t, ast.Name) and t.id == "p" for t in stmt.targets)
            value = stmt.value
            if targets_p and isinstance(value, ast.Call):
                if isinstance(value.func, ast.Name) and value.func.id == "common":
                    name, flags = resolve_common(value)
                    if name:
                        commands[name] = flags
                        current = name
                elif parser_name(value) is not None:
                    current = parser_name(value)
                    commands[current] = set()
        elif isinstance(stmt, ast.Expr) and isinstance(stmt.value, ast.Call):
            value = stmt.value
            if isinstance(value.func, ast.Name) and value.func.id == "common":
                name, flags = resolve_common(value)
                if name:
                    commands[name] = flags
            elif (isinstance(value.func, ast.Attribute) and value.func.attr == "add_argument"
                    and current and value.args):
                arg = value.args[0]
                if isinstance(arg, ast.Constant) and isinstance(arg.value, str):
                    commands[current].add(arg.value)
        elif isinstance(stmt, ast.For) and isinstance(stmt.iter, ast.Tuple):
            for elt in stmt.iter.elts:
                if (isinstance(elt, ast.Tuple) and elt.elts
                        and isinstance(elt.elts[0], ast.Constant)
                        and isinstance(elt.elts[0].value, str)):
                    commands[elt.elts[0].value] = {"--port", "--vault"}

    return {"commands": {name: sorted(f for f in fs if f.startswith("--")) for name, fs in sorted(commands.items())}}


def _flatten(d):
    return [(k, v) for key, value in d.items() for k, v in (
        [(key + "." + sub, sub_value) for sub, sub_value in value.items()] if isinstance(value, dict)
        else [(key, value)])]


def _llm_providers(root):
    providers = []
    for node in ast.parse(read(os.path.join(root, "app", "llm.py"))).body:
        if isinstance(node, ast.Assign) and any(isinstance(t, ast.Name) and t.id == "PROVIDERS" for t in node.targets):
            providers = list(ast.literal_eval(node.value))
    return ["auto"] + providers


def config_facts(root):
    src = read(os.path.join(root, "app", "server.py"))
    tree = ast.parse(src)
    default, weekdays = {}, []
    for node in tree.body:
        if isinstance(node, ast.Assign) and any(isinstance(t, ast.Name) and t.id == "DEFAULT_CONFIG" for t in node.targets):
            default = ast.literal_eval(node.value)
        if isinstance(node, ast.Assign) and any(isinstance(t, ast.Name) and t.id == "WEEKDAYS" for t in node.targets):
            weekdays = list(ast.literal_eval(node.value))

    ranges, int_limits, text_limits, counts = {}, {}, {}, {}
    for m in re.finditer(r'_int\(([^\n]*?),\s*(\d+),\s*(\d+),\s*"([^"]+)"\)', src):
        expr, lo, hi, label = m.group(1), int(m.group(2)), int(m.group(3)), m.group(4)
        key = re.search(r'c\["(\w+)"\](?:\.get\("(\w+)"\))?', expr)
        if key:
            ranges[key.group(1) + ("." + key.group(2) if key.group(2) else "")] = [lo, hi]
        int_limits[label] = [lo, hi]
    for m in re.finditer(r'_text\(([^\n]*?),\s*(\d+),\s*"([^"]+)"\)', src):
        expr, limit, label = m.group(1), int(m.group(2)), m.group(3)
        text_limits[label] = limit
        key = re.search(r'c\["(\w+)"\]', expr)
        if key:
            ranges.setdefault(key.group(1), {})["max_text"] = limit
    for m in re.finditer(r'1 <= len\((\w+)\) <= (\d+)', src):
        counts[m.group(1)] = int(m.group(2))
    water = re.search(r'v not in \(([\d,\s]+)\)', src)
    water_enum = [int(x) for x in water.group(1).split(",")] if water else [0, 15, 30]
    providers = _llm_providers(root)

    facts = {}
    for key, value in _flatten(default):
        f = {"default": value}
        if key == "name":
            f.update(type="str", max=text_limits.get("name", 60))
        elif key in ranges:
            f.update(type="int", min=ranges[key][0], max=ranges[key][1])
        elif key == "water.every":
            f.update(type="int", enum=water_enum)
        elif key == "llm.provider":
            f.update(type="str", enum=providers)
        elif key in ("llm.fast_model", "llm.deep_model"):
            f.update(type="str", max=text_limits.get({"llm.fast_model": "fast model",
                                                      "llm.deep_model": "deep model"}[key], 80))
        elif key == "obsidian.vault":
            f.update(type="str", max=text_limits.get("Obsidian vault name", 120))
        elif key == "obsidian.enabled":
            f.update(type="bool")
        elif key == "streak.rest_days":
            f.update(type="list", item_enum=weekdays, max_items=len(weekdays) - 1)
        elif key == "blocks.presets":
            f.update(type="list", count=[1, counts.get("presets", 4)], item_range=int_limits.get("preset", [1, 240]))
        elif key == "blocks.kinds":
            f.update(type="list", count=[1, counts.get("kinds", 8)])
        facts[key] = f
    return {"keys": facts, "roots": list(default.keys()), "weekdays": weekdays}


def allowed_numbers(fact):
    if "enum" in fact:
        return set(fact["enum"])
    if "min" in fact:
        return set(range(fact["min"], fact["max"] + 1))
    if fact.get("type") in ("str", "bool"):
        return {fact["max"]} if "max" in fact else set()
    if fact.get("type") != "list":
        return set()
    nums = set(range(fact["count"][0], fact["count"][1] + 1)) if "count" in fact else set()
    if "item_range" in fact:
        nums |= {fact["item_range"][0], fact["item_range"][1]}
    if "max_items" in fact:
        nums |= {fact["max_items"] + 1}
    return nums


def http_facts(root):
    tree = ast.parse(read(os.path.join(root, "app", "server.py")))
    methods = {}
    for node in ast.walk(tree):
        if not (isinstance(node, ast.FunctionDef) and node.name in ("do_GET", "do_POST")):
            continue
        verb = "GET" if node.name == "do_GET" else "POST"
        for sub in ast.walk(node):
            if not (isinstance(sub, ast.Compare) and isinstance(sub.left, ast.Name) and sub.left.id == "route"):
                continue
            for op, comp in zip(sub.ops, sub.comparators):
                if not isinstance(op, (ast.Eq, ast.In, ast.NotIn)):
                    continue
                for value in comp.elts if isinstance(comp, ast.Tuple) else [comp]:
                    if isinstance(value, ast.Constant) and isinstance(value.value, str) and value.value.startswith("/api/"):
                        methods.setdefault(value.value.rstrip("/"), set()).add(verb)
    return {"endpoints": sorted(methods)}


def skill_facts(root):
    skills_dir = os.path.join(root, "plugin", "skills")
    return {"skills": sorted(d for d in os.listdir(skills_dir) if os.path.isdir(os.path.join(skills_dir, d)))}


def _label_ok(cand):
    cand = cand.strip()
    return (1 <= len(cand) <= 30 and LABEL_OK.match(cand) is not None
            and any(c.isalpha() for c in cand) and cand[0].isupper())


def ui_facts(root):
    labels, topbar = set(), set()
    for dirpath, _, files in os.walk(os.path.join(root, "web", "src")):
        for name in files:
            if not name.endswith((".tsx", ".ts")) or ".test." in name:
                continue
            text = read(os.path.join(dirpath, name))
            for m in re.finditer(r'"([^"\n]{1,30})"', text):
                if _label_ok(m.group(1)):
                    labels.add(m.group(1).strip())
            for m in re.finditer(r"^\s*(\+?\s?[A-Z][A-Za-z +-]{1,28})\s*$", text, re.M):
                if _label_ok(m.group(1)):
                    labels.add(re.sub(r"^\+\s?", "", m.group(1).strip()))
            if name == "TopBar.tsx":
                for m in re.finditer(r'label:\s*"([^"]+)"', text):
                    topbar.add(m.group(1))
    topbar |= {"Focus", "Author", "Settings"} & labels
    return {"labels": sorted(labels), "topbar": sorted(topbar)}


def doc_files(root):
    paths = [os.path.join(root, name) for name in DOC_FILES]
    paths += [p for pattern in DOC_GLOBS for p in glob.glob(os.path.join(root, pattern), recursive=True)]
    return [p for p in paths if os.path.isfile(p)]


def config_row(line):
    m = re.match(r"\s*\|\s*`([a-z][a-z0-9_]*(?:\.[a-z0-9_]+)+)`\s*\|", line)
    return m.group(1) if m else None


def check_config_row(path, lineno, line, facts, add):
    key = config_row(line)
    if key is None:
        return
    root_key = key.split(".")[0]
    keys = facts["config"]["keys"]
    siblings = [k for k in keys if k.split(".")[0] == root_key]
    if key not in keys:
        if root_key not in facts["config"]["roots"]:
            return
        add(path, lineno, "config key `%s` is not in DEFAULT_CONFIG (known: %s)" % (key, ", ".join(siblings)))
        allowed = set()
        for sibling in siblings:
            allowed |= allowed_numbers(keys[sibling])
        if allowed:
            cells = [c.strip() for c in line.strip().strip("|").split("|")]
            bad = [n for n in re.findall(r"\d+", cells[2] if len(cells) > 2 else "") if int(n) not in allowed]
            if bad:
                add(path, lineno, "`%s`: values %s are not allowed by any %s.* key (allowed: %s)"
                    % (key, ", ".join(bad), root_key,
                       ", ".join(str(v) for v in sorted(allowed) if isinstance(v, int))))
        return
    cells = [c.strip() for c in line.strip().strip("|").split("|")]
    if len(cells) < 4:
        return
    values, default_cell = cells[2], cells[3]
    for number in re.findall(r"\d+", values):
        if int(number) not in allowed_numbers(keys[key]):
            add(path, lineno, "`%s`: %s is not an allowed value (code allows %s)"
                % (key, number, sorted(allowed_numbers(keys[key]))))
    if "enum" in keys[key] and keys[key]["type"] == "str":
        for word in re.findall(r"`([a-z][a-z0-9-]*)`", values):
            if word not in keys[key]["enum"]:
                add(path, lineno, "`%s`: %s is not an allowed value (code allows %s)"
                    % (key, word, ", ".join(keys[key]["enum"])))
    want = keys[key]["default"]
    if isinstance(want, int) and not isinstance(want, bool):
        got = [int(n) for n in re.findall(r"\d+", default_cell)]
        if got != [want]:
            add(path, lineno, "`%s`: default says %s, code says %s" % (key, got, want))
    elif isinstance(want, list) and all(isinstance(x, int) for x in want):
        got = [int(n) for n in re.findall(r"\d+", default_cell)]
        if got != want:
            add(path, lineno, "`%s`: default says %s, code says %s" % (key, got, want))


def clean_label(text):
    text = re.sub(r"^[✦+]\s*", "", text.replace("**", "").replace("`", "").strip()).strip()
    words = text.split()
    while words and words[-1].lower() in STOP_WORDS:
        words.pop()
    return " ".join(words)


def scan_line(root, path, lineno, raw, facts, add):
    line = URL_RE.sub(lambda m: " " * len(m.group(0)), raw)
    cli = facts["cli"]
    for m in INVOC_RE.finditer(line):
        cmd = m.group("cmd")
        if cmd not in cli["commands"]:
            add(path, lineno, "`edu4self %s` is not a command (commands: %s)" % (cmd, ", ".join(cli["commands"])))
            continue
        after = line[m.end():]
        for flag in FLAG_RE.findall(after.split("`", 1)[0] if "`" in after else after):
            if flag not in cli["commands"][cmd]:
                add(path, lineno, "`%s` is not a flag of `%s` (flags: %s)"
                    % (flag, cmd, ", ".join(cli["commands"][cmd])))
    for token in re.findall(r"`([^`\n]+)`", line):
        if KEY_RE.match(token) and token.rsplit(".", 1)[1] not in FILE_EXTS:
            if token.split(".")[0] in facts["config"]["roots"] and token not in facts["config"]["keys"]:
                add(path, lineno, "config key `%s` is not in DEFAULT_CONFIG" % token)
    for m in ENDPOINT_RE.finditer(line):
        token = m.group(0).rstrip("/.,;:)]")
        if "*" not in token and token != "/api" and token not in facts["http"]["endpoints"]:
            add(path, lineno, "`%s` is not an endpoint served by app/server.py" % token)
    for m in SKILL_RE.finditer(line):
        if m.group(1) not in facts["skills"]["skills"]:
            add(path, lineno, "`/edu4self:%s` is not a skill (skills: %s)"
                % (m.group(1), ", ".join(facts["skills"]["skills"])))
    for m in PATH_RE.finditer(line):
        token = re.sub(r":\d+$", "", m.group(1)).rstrip(".,;:)]*`_")
        if "*" in token or not token:
            continue
        target = os.path.join(root, token)
        if not (os.path.isdir(target) if token.endswith("/") else os.path.isfile(target)):
            add(path, lineno, "path `%s` does not exist" % token)
    m = TOPBAR_RE.search(line)
    if m:
        for item in re.split(r",\s*|\s+and\s+", m.group(1).split("]")[0].split("(")[0]):
            item = item.strip().strip("`*").strip()
            if item and item not in facts["ui"]["topbar"]:
                add(path, lineno, "`%s` is not in the top bar (it has: %s)"
                    % (item, ", ".join(facts["ui"]["topbar"])))
    for m in ACTION_RE.finditer(line.replace("**", "").replace("`", "")):
        label = clean_label(m.group(1))
        if label and label not in facts["ui"]["labels"]:
            add(path, lineno, "`%s` is not a button or view label in web/src" % label)


def check_protocol(root, add):
    a = os.path.join(root, "docs", "PROTOCOL.md")
    b = os.path.join(root, "plugin", "skills", "check-inbox", "PROTOCOL.md")
    if not (os.path.isfile(a) and os.path.isfile(b)):
        return
    left, right = read(a).splitlines(), read(b).splitlines()
    for n, (x, y) in enumerate(zip(left, right), start=1):
        if x != y:
            add(a, n, "differs from plugin/skills/check-inbox/PROTOCOL.md:%d "
                "(docs say %r, plugin says %r)" % (n, x[:70], y[:70]))
            return
    if len(left) != len(right):
        add(a, min(len(left), len(right)) + 1, "differs in length from plugin/skills/check-inbox/PROTOCOL.md")


def check(root):
    root = os.path.abspath(root)
    facts = {"cli": cli_facts(root), "config": config_facts(root), "http": http_facts(root),
             "skills": skill_facts(root), "ui": ui_facts(root)}
    reports = []

    def add(path, lineno, message):
        reports.append("%s:%d: %s" % (os.path.relpath(path, root), lineno, message))

    for path in doc_files(root):
        for lineno, line in enumerate(read(path).splitlines(), start=1):
            check_config_row(path, lineno, line, facts, add)
            scan_line(root, path, lineno, line, facts, add)
    check_protocol(root, add)
    seen, unique = set(), []
    for report in reports:
        key = re.sub(r" \(known:.*", "", report)
        if key not in seen:
            seen.add(key)
            unique.append(report)
    return unique


def main(argv=None):
    args = sys.argv[1:] if argv is None else argv
    problems = check(args[0] if args else ".")
    if problems:
        print("\n".join(problems))
    return 1 if problems else 0


if __name__ == "__main__":
    sys.exit(main())
