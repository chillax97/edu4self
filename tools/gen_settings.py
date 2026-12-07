import json
import os
import re
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "app"))
import config

TS_PATH = os.path.join(ROOT, "web", "src", "settings.generated.ts")
DOC_PATH = os.path.join(ROOT, "docs", "CUSTOMIZING.md")
START = "<!-- settings:start -->"
END = "<!-- settings:end -->"
TABLE = ["| key | what it does | values | default |", "|---|---|---|---|"]


def tree(rows):
    out = {}
    for row in rows:
        node = out
        keys = row.path.split(".")
        for key in keys[:-1]:
            node = node.setdefault(key, {})
        node[keys[-1]] = row
    return out


def ts_lines(node, indent):
    lines = []
    for name, value in node.items():
        if isinstance(value, dict):
            lines.append(" " * indent + name + ": {")
            lines.extend(ts_lines(value, indent + 2))
            lines.append(" " * indent + "};")
        else:
            lines.append(" " * indent + name + ": " + value.ts_type + ";")
    return lines


def ts_text():
    refs = sorted({name for row in config.SETTINGS
                   for name in re.findall(r"\b[A-Z][A-Za-z0-9]*\b", row.ts_type)})
    lines = []
    if refs:
        lines.append("import type { %s } from \"./types\";" % ", ".join(refs))
        lines.append("")
    lines.append("export interface SettingsConfig {")
    lines.extend(ts_lines(tree(config.SETTINGS), 2))
    lines.append("}")
    return "\n".join(lines) + "\n"


def default_text(value):
    if isinstance(value, bool):
        return "`%s`" % ("true" if value else "false")
    if isinstance(value, int):
        return "`%d`" % value
    if isinstance(value, str):
        return "`\"%s\"`" % value
    if isinstance(value, list):
        if value and all(isinstance(item, dict) for item in value):
            return ", ".join(item.get("label") or item.get("id") for item in value)
        return "`[%s]`" % ", ".join(str(item) for item in value)
    return "`%s`" % json.dumps(value)


def doc_text(text):
    start = text.index(START) + len(START)
    end = text.index(END)
    rows = list(TABLE)
    for row in config.SETTINGS:
        rows.append("| `%s` | %s | %s | %s |"
                    % (row.path, row.summary, row.values, default_text(row.default)))
    return text[:start] + "\n\n" + "\n".join(rows) + "\n\n" + text[end:]


def read(path):
    if not os.path.exists(path):
        return ""
    with open(path, encoding="utf-8") as fh:
        return fh.read()


def write(path, text):
    with open(path, "w", encoding="utf-8", newline="\n") as fh:
        fh.write(text)


def main(argv):
    outputs = [(TS_PATH, ts_text()), (DOC_PATH, doc_text(read(DOC_PATH)))]
    stale = [path for path, text in outputs if read(path) != text]
    if "--check" in argv:
        for path in stale:
            print("stale: %s" % os.path.relpath(path, ROOT))
        return 1 if stale else 0
    for path, text in outputs:
        if path in stale:
            write(path, text)
            print("wrote: %s" % os.path.relpath(path, ROOT))
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
