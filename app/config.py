import copy
import json
import os
import re
from collections import namedtuple

import llm

WEEKDAYS = ("mon", "tue", "wed", "thu", "fri", "sat", "sun")
COLOR_TOKENS = {"lesson", "probe", "checkpoint", "reading", "project", "mock", "coral", "amber", "green"}
HEX = re.compile(r"^#[0-9a-fA-F]{6}$")
ID = re.compile(r"^[a-z][a-z0-9_-]{0,23}$")
SECTIONS = ("goals", "blocks", "streak", "water", "obsidian", "llm")


def _text(v, limit, what):
    if not isinstance(v, str) or len(v) > limit:
        raise ValueError("%s must be text of at most %d characters" % (what, limit))
    return v.strip()


def _int(v, lo, hi, what):
    if not isinstance(v, int) or isinstance(v, bool) or not lo <= v <= hi:
        raise ValueError("%s must be a whole number from %d to %d" % (what, lo, hi))
    return v


def _water_every(v):
    if not isinstance(v, int) or isinstance(v, bool) or v not in (0, 15, 30):
        raise ValueError("water reminder must be 0 (off), 15 or 30 minutes")
    return v


def _rest_days(v):
    if not isinstance(v, list):
        raise ValueError("rest days must be a list of weekdays: %s" % ", ".join(WEEKDAYS))
    days = set()
    for d in v:
        d = d.strip().lower() if isinstance(d, str) else d
        if d not in WEEKDAYS:
            raise ValueError("rest days are weekdays written %s" % ", ".join(WEEKDAYS))
        days.add(d)
    if len(days) == len(WEEKDAYS):
        raise ValueError("rest days: leave at least one day that counts")
    return [d for d in WEEKDAYS if d in days]


def _presets(v):
    if not isinstance(v, list) or not 1 <= len(v) <= 4:
        raise ValueError("block presets: give 1 to 4 durations")
    return [_int(p, 1, 240, "preset") for p in v]


def _kinds(v):
    if not isinstance(v, list) or not 1 <= len(v) <= 8:
        raise ValueError("block kinds: give 1 to 8")
    seen, out = set(), []
    for k in v:
        if not isinstance(k, dict) or not isinstance(k.get("id"), str) or not ID.match(k["id"]):
            raise ValueError("block kind ids are lowercase letters, digits, - or _ (max 24)")
        if k["id"] in seen:
            raise ValueError("block kind %s appears twice" % k["id"])
        seen.add(k["id"])
        color = k.get("color", "lesson")
        if color not in COLOR_TOKENS and not (isinstance(color, str) and HEX.match(color)):
            raise ValueError("block kind %s: color must be #rrggbb or one of %s" % (k["id"], ", ".join(sorted(COLOR_TOKENS))))
        item = {"id": k["id"], "label": _text(k.get("label") or k["id"], 24, "block label") or k["id"], "color": color}
        if k.get("minutes") not in (None, "", 0):
            item["minutes"] = _int(k["minutes"], 1, 240, "block minutes")
        out.append(item)
    return out


def _provider(v):
    if v not in llm.CONFIG_PROVIDERS:
        raise ValueError("llm provider must be one of %s" % ", ".join(llm.CONFIG_PROVIDERS))
    return v


BLOCK_KINDS = [
    {"id": "lessons", "label": "Lessons", "color": "lesson"},
    {"id": "practice", "label": "Practice", "color": "mock", "minutes": 60},
    {"id": "reading", "label": "Reading", "color": "reading"},
    {"id": "free", "label": "Free", "color": "probe"},
    {"id": "play", "label": "Play", "color": "checkpoint"},
]

Setting = namedtuple("Setting", "path default check ts_type summary values")

SETTINGS = (
    Setting("name", "", lambda v: _text(v, 60, "name"), "string",
            "your name, saved in config",
            "text up to 60 characters; empty uses the name in the plan"),
    Setting("goals.day_minutes", 60, lambda v: _int(v, 10, 960, "daily goal"), "number",
            "focused minutes a day",
            "whole number 10 to 960"),
    Setting("goals.week_days", 4, lambda v: _int(v, 1, 7, "weekly goal"), "number",
            "days a week with a block",
            "whole number 1 to 7"),
    Setting("water.every", 15, _water_every, "number",
            "minutes between glasses during a block",
            "15, 30, or 0 for off"),
    Setting("streak.rest_days", [], _rest_days, "string[]",
            "weekdays that never break your streak",
            'a list of `"mon"`, `"tue"`, `"wed"`, `"thu"`, `"fri"`, `"sat"`, `"sun"`, never all seven'),
    Setting("blocks.presets", [25, 50, 90], _presets, "number[]",
            "durations in the focus timer",
            "1 to 4 whole numbers, each 1 to 240 minutes"),
    Setting("blocks.kinds", BLOCK_KINDS, _kinds, "BlockKind[]",
            "kinds of focus block",
            "1 to 8, see below"),
    Setting("obsidian.enabled", False, bool, "boolean",
            "open `.md` links in Obsidian",
            "`true` or `false`"),
    Setting("obsidian.vault", "", lambda v: _text(v or "", 120, "Obsidian vault name"), "string",
            "Obsidian vault name",
            "text up to 120 characters"),
    Setting("llm.provider", "auto", _provider, "ProviderName",
            "the agent used to grade answers",
            "`auto`, `claude`, `codex`, `gemini` or `api`"),
    Setting("llm.fast_model", "", lambda v: _text(v or "", 80, "fast model"), "string",
            "model name for grading",
            "text up to 80 characters; empty uses the provider's default"),
    Setting("llm.deep_model", "", lambda v: _text(v or "", 80, "deep model"), "string",
            "model for the author panel's Claude Code runs (writing lessons and probes)",
            "text up to 80 characters; empty uses Claude Code's default"),
)


def _put(target, path, value):
    keys = path.split(".")
    for key in keys[:-1]:
        target = target.setdefault(key, {})
    target[keys[-1]] = value


def _take(source, path):
    for key in path.split("."):
        source = source[key]
    return source


def _defaults():
    out = {}
    for setting in SETTINGS:
        _put(out, setting.path, copy.deepcopy(setting.default))
    return out


DEFAULT_CONFIG = _defaults()


def merged_config(user):
    """Defaults, overlaid one level deep with what the user set."""
    c = copy.deepcopy(DEFAULT_CONFIG)
    for k, v in (user or {}).items():
        if k in c and isinstance(c[k], dict) and isinstance(v, dict):
            c[k].update(v)
        elif k in c:
            c[k] = v
    return c


def clean_config(body):
    """Validate a full config object. Raises ValueError with a message a person can act on."""
    if not isinstance(body, dict):
        raise ValueError("settings must be an object")
    c = merged_config(body)
    for section in SECTIONS:
        if not isinstance(c[section], dict):
            raise ValueError("settings section %s must be an object" % section)
    out = {}
    for setting in SETTINGS:
        _put(out, setting.path, setting.check(_take(c, setting.path)))
    return out


def load_config(vault):
    """The effective config. A broken file never breaks the dashboard: it falls back to defaults."""
    raw = vault.read_text(vault.config)
    if not raw.strip():
        return merged_config({}), None
    try:
        return clean_config(json.loads(raw)), None
    except ValueError as exc:
        return merged_config({}), "config.json ignored: %s" % exc


def save_config(vault, cfg):
    with vault.config_lock:
        tmp = vault.config + ".tmp"
        with open(tmp, "w", encoding="utf-8") as fh:
            json.dump(cfg, fh, indent=2, ensure_ascii=False)
            fh.write("\n")
        os.replace(tmp, vault.config)


def block_kinds(vault):
    return {k["id"] for k in load_config(vault)[0]["blocks"]["kinds"]}
