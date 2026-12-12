# Traces: values moving between structures

A trace is a small animated figure in a lesson. It shows named structures (a cache, a queue, a
stack, a table, one box) and how values move between them, one step at a time. Use one when the
idea of the lesson is values moving over steps. Do not use one for content with nothing that
moves: a trace is not decoration.

Write the figure inside a lesson page:

```html
<figure class="step-trace">
  <script type="application/json">{ "schema": "trace/1", "title": "...", "structures": [...], "start": {...}, "steps": [...] }</script>
</figure>
```

The class is `step-trace`. A lesson's numbered steps use `<ol class="trace">`, which is a different
thing and is styled by the shared lesson stylesheet. Keep the two apart.

The learner gets a figure with Next and Back, a step counter and the step's note under it. On a
predict step the cells become choices before the step plays. With reduced motion or on paper, every
step appears as a small copy with its note.

## The trace object

Top level:

```json
{
  "schema": "trace/1",
  "title": "One decode step with a KV cache",
  "structures": [
    {"id": "cacheK", "label": "Cached keys", "kind": "slots", "size": 4},
    {"id": "n", "label": "New word", "kind": "vector", "size": 3},
    {"id": "out", "label": "Output", "kind": "value"}
  ],
  "start": {"cacheK": ["k1", "k2", "k3", null], "n": ["q4", "k4", "v4"], "out": null},
  "steps": [
    {"note": "Word 4 arrives. Its query, key and value are computed.", "ops": []},
    {"note": "k4 is appended to the cache. The earlier keys stay.",
     "ops": [{"op": "move", "from": "n[1]", "to": "cacheK[3]"}],
     "highlight": ["cacheK[3]"],
     "predict": {"ask": "Where does k4 go?", "answer": "cacheK[3]"}}
  ]
}
```

A matrix carries its labels:

```json
{"id": "acct", "label": "Accounts", "kind": "matrix", "rows": 3, "cols": 2,
 "row_labels": ["Inventory", "Payable", "Cash"], "col_labels": ["Debit", "Credit"]}
```

## Structures

Each structure has:

- `id`, letters, digits and underscores, starting with a letter, at most 24 characters, unique;
- `label`, required and non-empty, at most 40 characters. It is what the learner reads beside the
  structure, so name the thing, not its type;
- `kind`, one of:
  - `vector`, `slots`, `stack` or `queue`: one row of cells, with `size` from 1 to 16;
  - `matrix`: rows and columns, `rows` and `cols` from 1 to 8;
  - `value`: a single cell.

A matrix may have `row_labels` and `col_labels`. Each is a list of exactly `rows` or `cols` labels,
each at most 16 characters. The figure prints them beside and above the cells.

A trace holds at most 6 structures. `title` is at most 80 characters.

Drawing hints: `stack[0]` is the bottom and the stack grows up. `queue[0]` is the front and the
queue reads left to right, with the front marked.

## Cells and states

A cell value is a string of at most 20 characters, a number, or `null` for empty. A boolean is not
a cell value.

A state maps every structure id to its value: a list of `size` cells for a one-row structure, a
list of `rows` lists of `cols` cells for a matrix, one cell for a value. A state may not name an id
that is not a structure, and may not skip one.

## Refs

A ref names a place:

- `id` for a whole structure;
- `id[i]` for one cell of a one-row structure;
- `id[r]` for one row of a matrix;
- `id[r][c]` for one cell of a matrix.

Indexes start at 0 and must be in range. A single-cell ref is `id[i]`, `id[r][c]`, or `id` when the
structure is a `value`. A ref to a whole structure or to a matrix row covers every cell inside it.

## Steps

There are 2 to 12 steps. Step 0 has no ops: its state is `start`. Every step has:

- `note`, 1 to 200 characters, plain lesson text. The exam may draw on it, so write it as teaching,
  and do not put the answer to a later exercise in it;
- `ops`, the operations for the step;
- optionally `highlight`, a list of refs to outline;
- optionally `predict`, `{"ask": "...", "answer": "a single-cell ref"}`. The ask is 1 to 100
  characters. The answer must be the `to` of one of this step's ops. Step 0 may not predict, and a
  trace has at most 2 predict steps.

## Ops

Ops apply in order within a step, starting from the previous step's state.

- `{"op": "move", "from": cell, "to": cell}`: the target gets the source's current value and the
  source becomes empty.
- `{"op": "copy", "from": cell, "to": cell}`: the target gets the source's current value and the
  source stays.
- `{"op": "new", "to": ref, "value": V, "from": optional}`: `V` fills the target. Its shape is one
  cell for a single-cell ref, a list for a one-row structure or a matrix row, and a list of lists for
  a whole matrix. `from` is optional: a ref or a list of refs that the new value comes from, used
  only to animate where it came from.
- `{"op": "drop", "from": cell}`: the source becomes empty.

Here "cell" means a single-cell ref, and `from` and `to` must differ.

Replay: a `move`, `copy` or `drop` whose source is empty at that moment is an error. For `new`,
every ref in `from` must cover at least one non-empty cell at that moment.

Ops may chain inside a step. A value can land in a box and be copied onward in the same step: the
figure plays the move that lands first, then the move that reads it. Two moves that do not depend
on each other play together.

## Predict

Use exactly one predict step, on the move the learner is most likely to get wrong. The question
appears before the step plays and the cells become choices. A right choice says "Right." and a
wrong one says "Not quite, it goes here." Either way the step plays. Skip plays it without asking.
Answers stay in the page and are not recorded.

## Limits

- at most 8 steps for a lesson, though the format accepts up to 12;
- one idea per trace;
- notes are plain sentences, not labels;
- every structure gets a real label.

## Checking

`edu4self check` validates every trace in every task page and names the task, the page and the
trace number when one is broken. A broken trace still leaves the rest of the page working: the
figure shows one line and puts the problems behind a Details toggle. Fix the trace rather than
leaving it broken, because the gate holds the task back while it is broken.
