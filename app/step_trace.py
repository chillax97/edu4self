import copy
import json
import math
import re
from html.parser import HTMLParser

SCHEMA = "trace/1"
ID_RE = re.compile(r"^[a-zA-Z][a-zA-Z0-9_]{0,23}$")
REF_RE = re.compile(r"^([a-zA-Z][a-zA-Z0-9_]{0,23})((?:\[[0-9]+\]){0,2})$")
DIM_KINDS = ("vector", "slots", "stack", "queue")
ALL_KINDS = ("vector", "slots", "stack", "queue", "matrix", "value")
MOVE_KINDS = ("move", "copy", "new", "drop")
TRACE_CLASS = re.compile(r"(?:^|\s)step-trace(?:\s|$)")


def _is_int(value):
    return isinstance(value, int) and not isinstance(value, bool)


def _cell_problem(value):
    if value is None:
        return None
    if isinstance(value, bool):
        return "is a boolean"
    if isinstance(value, (int, float)):
        if isinstance(value, float) and not math.isfinite(value):
            return "is not finite"
        return None
    if isinstance(value, str):
        if len(value) > 20:
            return "is longer than 20 characters"
        return None
    return "is not a string, number or null"


def _same(a, b):
    if a is None or b is None:
        return a is b
    if isinstance(a, bool) or isinstance(b, bool):
        return False
    if isinstance(a, (int, float)) and isinstance(b, (int, float)):
        return a == b
    if type(a) is not type(b):
        return False
    return a == b


def _check_structures(trace, problems):
    title = trace.get("title")
    if not isinstance(title, str) or len(title) > 80:
        problems.append("Title: title must be a string of at most 80 characters")
    raw = trace.get("structures")
    if not isinstance(raw, list):
        problems.append("Structures: structures must be a list")
        return {}
    if len(raw) > 6:
        problems.append("Structures: %d structures, at most 6 are allowed" % len(raw))
    structs = {}
    for index, spec in enumerate(raw):
        if not isinstance(spec, dict):
            problems.append("Structure %d: is not an object" % index)
            continue
        sid = spec.get("id")
        name = sid if isinstance(sid, str) else "structure %d" % index
        if not isinstance(sid, str) or not ID_RE.match(sid):
            problems.append("Structure %s: id is not valid" % name)
            continue
        if sid in structs:
            problems.append("Structure %s: id is not unique" % sid)
            continue
        label = spec.get("label")
        if not isinstance(label, str) or not 1 <= len(label) <= 40:
            problems.append("Structure %s: label must be a string of 1 to 40 characters" % name)
        kind = spec.get("kind")
        if kind not in ALL_KINDS:
            problems.append("Structure %s: kind %r is unknown" % (name, kind))
            continue
        if kind in DIM_KINDS:
            size = spec.get("size")
            if not _is_int(size) or not 1 <= size <= 16:
                problems.append("Structure %s: size must be an integer from 1 to 16" % name)
                continue
            structs[sid] = {"id": sid, "kind": kind, "size": size}
            continue
        if kind == "matrix":
            rows = spec.get("rows")
            cols = spec.get("cols")
            if not _is_int(rows) or not 1 <= rows <= 8:
                problems.append("Structure %s: rows must be an integer from 1 to 8" % name)
                continue
            if not _is_int(cols) or not 1 <= cols <= 8:
                problems.append("Structure %s: cols must be an integer from 1 to 8" % name)
                continue
            for attr, expected in (("row_labels", rows), ("col_labels", cols)):
                if attr not in spec:
                    continue
                labels = spec[attr]
                if not isinstance(labels, list) or len(labels) != expected:
                    problems.append("Structure %s: %s must be a list of %d labels" % (name, attr, expected))
                    continue
                for pos, lab in enumerate(labels):
                    if not isinstance(lab, str) or len(lab) > 16:
                        problems.append("Structure %s: %s[%d] must be a string of at most 16 characters"
                                        % (name, attr, pos))
            structs[sid] = {"id": sid, "kind": "matrix", "rows": rows, "cols": cols}
            continue
        structs[sid] = {"id": sid, "kind": "value"}
    return structs


def _parse_ref(ref, structs):
    if not isinstance(ref, str):
        return None, "is not a string"
    match = REF_RE.match(ref)
    if not match:
        return None, "is not a valid ref"
    sid = match.group(1)
    spec = structs.get(sid)
    if spec is None:
        return None, "names unknown structure '%s'" % sid
    indexes = [int(part) for part in re.findall(r"\[([0-9]+)\]", match.group(2))]
    kind = spec["kind"]
    if kind == "value":
        if indexes:
            return None, "indexes a value structure"
        return ("all", sid), None
    if kind in DIM_KINDS:
        size = spec["size"]
        if not indexes:
            return ("all", sid), None
        if len(indexes) > 1:
            return None, "has too many indexes"
        if indexes[0] >= size:
            return None, "index %d is out of range 0..%d" % (indexes[0], size - 1)
        return ("cell", sid, indexes[0]), None
    rows = spec["rows"]
    cols = spec["cols"]
    if not indexes:
        return ("all", sid), None
    if len(indexes) == 1:
        if indexes[0] >= rows:
            return None, "row index %d is out of range 0..%d" % (indexes[0], rows - 1)
        return ("row", sid, indexes[0]), None
    if len(indexes) == 2:
        if indexes[0] >= rows:
            return None, "row index %d is out of range 0..%d" % (indexes[0], rows - 1)
        if indexes[1] >= cols:
            return None, "column index %d is out of range 0..%d" % (indexes[1], cols - 1)
        return ("mcell", sid, indexes[0], indexes[1]), None
    return None, "has too many indexes"


def _is_single(target, structs):
    if target[0] in ("cell", "mcell"):
        return True
    if target[0] == "all":
        return structs[target[1]]["kind"] == "value"
    return False


def _cell_key(target):
    if target[0] == "cell":
        return (target[1], target[2])
    if target[0] == "mcell":
        return (target[1], target[2], target[3])
    return (target[1],)


def _cell_text(key):
    if len(key) == 1:
        return key[0]
    if len(key) == 2:
        return "%s[%d]" % (key[0], key[1])
    return "%s[%d][%d]" % (key[0], key[1], key[2])


def _cover_cells(target, structs):
    if target[0] == "cell":
        return {(target[1], target[2])}
    if target[0] == "mcell":
        return {(target[1], target[2], target[3])}
    sid = target[1]
    spec = structs[sid]
    if spec["kind"] == "value":
        return {(sid,)}
    if target[0] == "row":
        return {(sid, target[2], c) for c in range(spec["cols"])}
    if spec["kind"] == "matrix":
        return {(sid, r, c) for r in range(spec["rows"]) for c in range(spec["cols"])}
    return {(sid, i) for i in range(spec["size"])}


def _get_key(state, key):
    if len(key) == 1:
        return state.get(key[0])
    if len(key) == 2:
        return state[key[0]][key[1]]
    return state[key[0]][key[1]][key[2]]


def _set_key(state, key, value):
    if len(key) == 1:
        state[key[0]] = value
    elif len(key) == 2:
        state[key[0]][key[1]] = value
    else:
        state[key[0]][key[1]][key[2]] = value


def _set_region(state, target, value, structs):
    if target[0] == "cell":
        state[target[1]][target[2]] = value
    elif target[0] == "mcell":
        state[target[1]][target[2]][target[3]] = value
    elif target[0] == "row":
        state[target[1]][target[2]] = list(value)
    else:
        sid = target[1]
        kind = structs[sid]["kind"]
        if kind == "value":
            state[sid] = value
        elif kind == "matrix":
            state[sid] = [list(row) for row in value]
        else:
            state[sid] = list(value)


def _any_nonnull(state, keys):
    return any(_get_key(state, key) is not None for key in keys)


def _check_cell_list(value, count, label, where, problems):
    if not isinstance(value, list) or len(value) != count:
        problems.append("%s: new value for '%s' must be a list of %d cells" % (where, label, count))
        return False
    ok = True
    for pos, item in enumerate(value):
        reason = _cell_problem(item)
        if reason:
            problems.append("%s: new value for '%s[%d]' %s" % (where, label, pos, reason))
            ok = False
    return ok


def _check_new_value(value, target, structs, where, ref, problems):
    if target[0] in ("cell", "mcell"):
        reason = _cell_problem(value)
        if reason:
            problems.append("%s: new value for '%s' %s" % (where, ref, reason))
            return False
        return True
    if target[0] == "row":
        cols = structs[target[1]]["cols"]
        return _check_cell_list(value, cols, "%s[%d]" % (target[1], target[2]), where, problems)
    sid = target[1]
    spec = structs[sid]
    if spec["kind"] == "value":
        reason = _cell_problem(value)
        if reason:
            problems.append("%s: new value for '%s' %s" % (where, ref, reason))
            return False
        return True
    if spec["kind"] in DIM_KINDS:
        return _check_cell_list(value, spec["size"], sid, where, problems)
    rows = spec["rows"]
    cols = spec["cols"]
    if not isinstance(value, list) or len(value) != rows:
        problems.append("%s: new value for '%s' must be a list of %d rows" % (where, ref, rows))
        return False
    ok = True
    for r in range(rows):
        row = value[r]
        if not isinstance(row, list) or len(row) != cols:
            problems.append("%s: new value for '%s' row %d must be a list of %d cells"
                            % (where, ref, r, cols))
            ok = False
            continue
        for c in range(cols):
            reason = _cell_problem(row[c])
            if reason:
                problems.append("%s: new value for '%s[%d][%d]' %s" % (where, ref, r, c, reason))
                ok = False
    return ok


def _check_state(state, structs, where, problems):
    if not isinstance(state, dict):
        problems.append("%s: state must be an object" % where)
        return None, None
    cells = {}
    ok = True
    for sid in state:
        if sid not in structs:
            problems.append("%s: state names unknown structure '%s'" % (where, sid))
            ok = False
    for sid, spec in structs.items():
        if sid not in state:
            problems.append("%s: state is missing structure '%s'" % (where, sid))
            ok = False
            continue
        value = state[sid]
        kind = spec["kind"]
        if kind == "value":
            reason = _cell_problem(value)
            if reason:
                problems.append("%s: state %s %s" % (where, sid, reason))
                ok = False
            else:
                cells[(sid,)] = value
            continue
        if kind in DIM_KINDS:
            size = spec["size"]
            if not isinstance(value, list):
                problems.append("%s: state %s must be a list of %d cells" % (where, sid, size))
                ok = False
                continue
            if len(value) != size:
                problems.append("%s: state %s has %d cells, needs %d" % (where, sid, len(value), size))
                ok = False
                continue
            for pos, item in enumerate(value):
                reason = _cell_problem(item)
                if reason:
                    problems.append("%s: state %s[%d] %s" % (where, sid, pos, reason))
                    ok = False
                else:
                    cells[(sid, pos)] = item
            continue
        rows = spec["rows"]
        cols = spec["cols"]
        if not isinstance(value, list) or len(value) != rows:
            problems.append("%s: state %s must be a list of %d rows" % (where, sid, rows))
            ok = False
            continue
        for r in range(rows):
            row = value[r]
            if not isinstance(row, list) or len(row) != cols:
                problems.append("%s: state %s row %d must be a list of %d cells" % (where, sid, r, cols))
                ok = False
                continue
            for c in range(cols):
                reason = _cell_problem(row[c])
                if reason:
                    problems.append("%s: state %s[%d][%d] %s" % (where, sid, r, c, reason))
                    ok = False
                else:
                    cells[(sid, r, c)] = row[c]
    if not ok:
        return None, None
    return copy.deepcopy(state), cells


def _check_steps(trace, structs, problems):
    raw = trace.get("steps")
    if not isinstance(raw, list):
        problems.append("Steps: steps must be a list")
        return []
    if not 2 <= len(raw) <= 12:
        problems.append("Steps: there are %d steps, need 2 to 12" % len(raw))
    predicts = 0
    for index, step in enumerate(raw):
        where = "Step %d" % index
        if not isinstance(step, dict):
            problems.append("%s: step is not an object" % where)
            continue
        note = step.get("note")
        if not isinstance(note, str) or not 1 <= len(note) <= 200:
            problems.append("%s: note must be 1 to 200 characters" % where)
        if "highlight" in step:
            highlight = step["highlight"]
            if not isinstance(highlight, list):
                problems.append("%s: highlight must be a list of refs" % where)
            else:
                for ref in highlight:
                    _, err = _parse_ref(ref, structs)
                    if err:
                        problems.append("%s: highlight ref '%s' %s" % (where, ref, err))
        if "predict" in step:
            predicts += 1
            if index == 0:
                problems.append("%s: step 0 may not predict" % where)
            predict = step["predict"]
            if not isinstance(predict, dict):
                problems.append("%s: predict must be an object" % where)
                continue
            ask = predict.get("ask")
            if not isinstance(ask, str) or not 1 <= len(ask) <= 100:
                problems.append("%s: predict ask must be 1 to 100 characters" % where)
            answer = predict.get("answer")
            target, err = _parse_ref(answer, structs)
            if err:
                problems.append("%s: predict answer '%s' %s" % (where, answer, err))
            elif not _is_single(target, structs):
                problems.append("%s: predict answer '%s' is not a single cell" % (where, answer))
    if predicts > 2:
        problems.append("Trace: %d predict steps, at most 2 are allowed" % predicts)
    return raw


def _check_predict_target(step, tos, where, problems, noun):
    predict = step.get("predict")
    if not isinstance(predict, dict):
        return
    answer = predict.get("answer")
    if isinstance(answer, str) and answer not in tos:
        problems.append("%s: predict answer '%s' is not the to of one of this step's %s"
                        % (where, answer, noun))


def _single_ref(ref, structs, where, field, problems):
    target, err = _parse_ref(ref, structs)
    if err:
        problems.append("%s: %s ref '%s' %s" % (where, field, ref, err))
        return None
    if not _is_single(target, structs):
        problems.append("%s: %s ref '%s' is not a single cell" % (where, field, ref))
        return None
    return target


def _any_ref(ref, structs, where, field, problems):
    target, err = _parse_ref(ref, structs)
    if err:
        problems.append("%s: %s ref '%s' %s" % (where, field, ref, err))
        return None
    return target


def _run_ops(step, index, structs, current, problems):
    where = "Step %d" % index
    ops = step.get("ops")
    tos = set()
    if not isinstance(ops, list):
        problems.append("%s: ops must be a list" % where)
        return tos
    for pos, op in enumerate(ops):
        spot = "%s op %d" % (where, pos)
        if not isinstance(op, dict):
            problems.append("%s: op is not an object" % spot)
            continue
        name = op.get("op")
        if name not in MOVE_KINDS:
            problems.append("%s: op %r is unknown" % (spot, name))
            continue
        if name in ("move", "copy"):
            source = _single_ref(op.get("from"), structs, spot, "from", problems)
            target = _single_ref(op.get("to"), structs, spot, "to", problems)
            if source is not None and target is not None and op.get("from") == op.get("to"):
                problems.append("%s: from and to are the same cell" % spot)
                continue
            if target is not None and isinstance(op.get("to"), str):
                tos.add(op["to"])
            if source is None or target is None or current is None:
                continue
            value = _get_key(current, _cell_key(source))
            if value is None:
                problems.append("%s: from ref '%s' is null at replay time" % (spot, op.get("from")))
                continue
            if name == "move":
                _set_key(current, _cell_key(source), None)
            _set_key(current, _cell_key(target), value)
            continue
        if name == "drop":
            source = _single_ref(op.get("from"), structs, spot, "from", problems)
            if source is None or current is None:
                continue
            if _get_key(current, _cell_key(source)) is None:
                problems.append("%s: from ref '%s' is null at replay time" % (spot, op.get("from")))
                continue
            _set_key(current, _cell_key(source), None)
            continue
        target_ref = op.get("to")
        target = _any_ref(target_ref, structs, spot, "to", problems)
        if target is None:
            continue
        if isinstance(target_ref, str):
            tos.add(target_ref)
        shape_ok = _check_new_value(op.get("value"), target, structs, spot, target_ref, problems)
        if "from" in op and op["from"] is not None:
            raw = op["from"]
            refs = raw if isinstance(raw, list) else ([raw] if isinstance(raw, str) else None)
            if refs is None:
                problems.append("%s: from must be null, a ref or a list of refs" % spot)
            else:
                for ref in refs:
                    source = _any_ref(ref, structs, spot, "from", problems)
                    if source is None or current is None:
                        continue
                    if not _any_nonnull(current, _cover_cells(source, structs)):
                        problems.append("%s: from ref '%s' covers no non-null cell" % (spot, ref))
        if shape_ok and current is not None:
            _set_region(current, target, op.get("value"), structs)
    return tos


def _analyze_ops(trace):
    problems = []
    states = []
    if not isinstance(trace, dict):
        return ["Trace: trace is not a JSON object"], {}, [], []
    if trace.get("schema") != SCHEMA:
        problems.append("Schema: schema must be 'trace/1'")
    structs = _check_structures(trace, problems)
    current, _ = _check_state(trace.get("start"), structs, "Start", problems)
    steps = _check_steps(trace, structs, problems)
    for index, step in enumerate(steps):
        if not isinstance(step, dict):
            states.append(None)
            continue
        where = "Step %d" % index
        if index == 0:
            ops = step.get("ops")
            if isinstance(ops, list) and ops:
                problems.append("%s: step 0 must have no ops" % where)
        tos = _run_ops(step, index, structs, current, problems)
        states.append(copy.deepcopy(current))
        _check_predict_target(step, tos, where, problems, "ops")
    return problems, structs, steps, states


def validate(trace):
    problems, _, _, _ = _analyze_ops(trace)
    return problems


def compile_ops(trace):
    problems, _, steps, states = _analyze_ops(trace)
    if problems:
        raise ValueError("invalid ops trace: " + problems[0])
    compiled_steps = []
    for step, state in zip(steps, states):
        moves = []
        for op in step["ops"]:
            move = {"kind": op["op"], "from": op.get("from")}
            if "to" in op:
                move["to"] = op["to"]
            moves.append(move)
        out = {"note": step["note"], "state": state, "moves": moves}
        for key in ("highlight", "predict"):
            if key in step:
                out[key] = copy.deepcopy(step[key])
        compiled_steps.append(out)
    return {
        "schema": trace["schema"],
        "title": trace["title"],
        "structures": copy.deepcopy(trace["structures"]),
        "steps": compiled_steps,
    }


def _check_snapshot_move(move, structs, where, problems):
    to_cover = set()
    from_cells = set()
    tos = set()
    if not isinstance(move, dict):
        problems.append("%s: move is not an object" % where)
        return to_cover, from_cells, tos
    kind = move.get("kind")
    if kind not in MOVE_KINDS:
        problems.append("%s: kind %r is unknown" % (where, kind))
        return to_cover, from_cells, tos
    source = move.get("from")
    target_ref = move.get("to")
    if kind in ("move", "copy"):
        source_target = _single_ref(source, structs, where, "from", problems)
        target = _single_ref(target_ref, structs, where, "to", problems)
        if source_target is not None and target is not None and source == target_ref:
            problems.append("%s: from and to are the same cell" % where)
        if target is not None:
            to_cover |= _cover_cells(target, structs)
            if isinstance(target_ref, str):
                tos.add(target_ref)
        if source_target is not None and kind == "move":
            from_cells.add(_cell_key(source_target))
        return to_cover, from_cells, tos
    if kind == "drop":
        source_target = _single_ref(source, structs, where, "from", problems)
        if "to" in move and move["to"] is not None:
            problems.append("%s: drop to must be null or absent" % where)
        if source_target is not None:
            from_cells.add(_cell_key(source_target))
        return to_cover, from_cells, tos
    target = _any_ref(target_ref, structs, where, "to", problems)
    if target is not None:
        to_cover |= _cover_cells(target, structs)
        if isinstance(target_ref, str):
            tos.add(target_ref)
    if "from" in move and move["from"] is not None:
        raw = move["from"]
        refs = raw if isinstance(raw, list) else ([raw] if isinstance(raw, str) else None)
        if refs is None:
            problems.append("%s: new from must be null, a ref or a list of refs" % where)
        else:
            for ref in refs:
                _any_ref(ref, structs, where, "from", problems)
    return to_cover, from_cells, tos


def _check_coverage(previous, current, to_cover, from_cells, where, problems):
    for key, value in current.items():
        if key not in previous:
            continue
        if _same(previous[key], value):
            continue
        if key in to_cover or key in from_cells:
            continue
        problems.append("%s: %s changed but no move covers it" % (where, _cell_text(key)))


def _validate_snapshots(trace):
    problems = []
    if not isinstance(trace, dict):
        return ["Trace: trace is not a JSON object"]
    if trace.get("schema") != SCHEMA:
        problems.append("Schema: schema must be 'trace/1'")
    structs = _check_structures(trace, problems)
    steps = _check_steps(trace, structs, problems)
    previous = None
    for index, step in enumerate(steps):
        where = "Step %d" % index
        if not isinstance(step, dict):
            previous = None
            continue
        state = step.get("state")
        _, current = _check_state(state, structs, where, problems)
        moves = step.get("moves")
        to_cover = set()
        from_cells = set()
        tos = set()
        if not isinstance(moves, list):
            problems.append("%s: moves must be a list" % where)
            moves = []
        for pos, move in enumerate(moves):
            move_to, move_from, move_tos = _check_snapshot_move(
                move, structs, "%s move %d" % (where, pos), problems)
            to_cover |= move_to
            from_cells |= move_from
            tos |= move_tos
        if index == 0 and moves:
            problems.append("%s: step 0 must have no moves" % where)
        elif index > 0 and current is not None and previous is not None:
            _check_coverage(previous, current, to_cover, from_cells, where, problems)
        _check_predict_target(step, tos, where, problems, "moves")
        previous = current
    return problems


def parse_trace(raw):
    try:
        trace = json.loads(raw)
    except ValueError:
        return None, ["Trace: the JSON is not valid"]
    if _has_non_finite(trace):
        return None, ["Trace: every number must be finite"]
    return trace, []


def _has_non_finite(value):
    if isinstance(value, float):
        return not math.isfinite(value)
    if isinstance(value, dict):
        return any(_has_non_finite(v) for v in value.values())
    if isinstance(value, list):
        return any(_has_non_finite(v) for v in value)
    return False


def _offsets(text):
    starts = [0]
    pos = text.find("\n")
    while pos != -1:
        starts.append(pos + 1)
        pos = text.find("\n", pos + 1)
    return starts


class _TraceParser(HTMLParser):
    def __init__(self, text):
        HTMLParser.__init__(self, convert_charrefs=False)
        self.text = text
        self.starts = _offsets(text)
        self.figures = []
        self.stack = []
        self.active = None
        self.script = None

    def at(self, pos):
        return self.starts[pos[0] - 1] + pos[1]

    def handle_starttag(self, tag, attrs):
        if tag == "figure":
            trace = bool(TRACE_CLASS.search(dict(attrs).get("class") or ""))
            nested = any(entry["trace"] for entry in self.stack)
            figure = None
            if trace and not nested:
                figure = {"start": self.at(self.getpos()), "end": None,
                          "script_start": None, "script_end": None}
                self.figures.append(figure)
                self.active = figure
            self.stack.append({"trace": trace, "figure": figure})
            return
        traces = sum(1 for entry in self.stack if entry["trace"])
        if tag == "script" and traces == 1 and self.active is not None \
                and self.active["script_start"] is None:
            if (dict(attrs).get("type") or "").strip().lower() == "application/json":
                self.script = self.active

    def handle_data(self, data):
        if self.script is not None and self.script["script_start"] is None:
            self.script["script_start"] = self.at(self.getpos())

    def handle_endtag(self, tag):
        if tag == "script" and self.script is not None:
            if self.script["script_start"] is None:
                position = self.at(self.getpos())
                self.script["script_start"] = position
                self.script["script_end"] = position
            else:
                self.script["script_end"] = self.at(self.getpos())
            self.script = None
            return
        if tag != "figure" or not self.stack:
            return
        entry = self.stack.pop()
        figure = entry["figure"]
        if figure is not None and figure["end"] is None:
            position = self.at(self.getpos())
            match = re.match(r"</figure\s*>", self.text[position:], re.I)
            figure["end"] = position + (len(match.group(0)) if match else len("</figure>"))
            if self.active is figure:
                self.active = None


def _parse_page(html_text):
    parser = _TraceParser(html_text)
    parser.feed(html_text)
    parser.close()
    found = []
    for index, figure in enumerate(parser.figures):
        start = figure["script_start"]
        end = figure["script_end"]
        if start is None or end is None:
            found.append({"index": index, "figure_start": figure["start"],
                          "figure_end": figure["end"], "start": None, "end": None,
                          "trace": None, "problems": ["Figure %d: there is no JSON script" % (index + 1)]})
            continue
        trace, problems = parse_trace(html_text[start:end])
        if trace is not None:
            problems = validate(trace)
        found.append({"index": index, "figure_start": figure["start"],
                      "figure_end": figure["end"], "start": start, "end": end,
                      "trace": trace if not problems else None, "problems": problems})
    return found


def page_traces(html_text):
    return [(item["index"], item["start"], item["end"], item["trace"], item["problems"])
            for item in _parse_page(html_text)]


def figure_texts(html_text):
    out = []
    for item in _parse_page(html_text):
        if item["trace"] is None or item["figure_end"] is None:
            continue
        trace = item["trace"]
        parts = [trace.get("title") or ""]
        for step in trace.get("steps") or []:
            if not isinstance(step, dict):
                continue
            parts.append(step.get("note") or "")
            predict = step.get("predict")
            if isinstance(predict, dict) and isinstance(predict.get("ask"), str):
                parts.append(predict["ask"])
        out.append((item["figure_start"], item["figure_end"], " ".join(p for p in parts if p)))
    return out


def dumps(value):
    return json.dumps(value, ensure_ascii=False, allow_nan=False).replace("<", "\\u003c")
