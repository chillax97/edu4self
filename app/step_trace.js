(function () {
  'use strict';

  var ONE_D = ['vector', 'slots', 'stack', 'queue'];
  var REDUCE = window.matchMedia ? window.matchMedia('(prefers-reduced-motion: reduce)') : null;

  function el(tag, cls) {
    var node = document.createElement(tag);
    if (cls) node.className = cls;
    return node;
  }

  function parseRef(ref) {
    if (typeof ref !== 'string') return null;
    var m = ref.match(/^([a-zA-Z][a-zA-Z0-9_]{0,23})((?:\[\d+\])*)$/);
    if (!m) return null;
    var idx = [];
    var re = /\[(\d+)\]/g;
    var hit;
    while ((hit = re.exec(m[2]))) idx.push(Number(hit[1]));
    return { id: m[1], idx: idx };
  }

  function covers(answer, ref) {
    if (!answer || !ref || answer.id !== ref.id) return false;
    if (answer.idx.length > ref.idx.length) return false;
    for (var i = 0; i < answer.idx.length; i++) {
      if (answer.idx[i] !== ref.idx[i]) return false;
    }
    return true;
  }

  function cellOk(value) {
    return value === null || typeof value === 'string' ||
      (typeof value === 'number' && isFinite(value));
  }

  function shapeProblem(def, value) {
    if (value === undefined) return 'missing';
    if (ONE_D.indexOf(def.kind) !== -1) {
      if (!Array.isArray(value) || value.length !== def.size) return 'expected ' + def.size + ' cells';
      for (var i = 0; i < value.length; i++) {
        if (!cellOk(value[i])) return 'a cell is not text, a number or empty';
      }
      return null;
    }
    if (def.kind === 'matrix') {
      if (!Array.isArray(value) || value.length !== def.rows) return 'expected ' + def.rows + ' rows';
      for (var r = 0; r < value.length; r++) {
        if (!Array.isArray(value[r]) || value[r].length !== def.cols) return 'expected ' + def.cols + ' cells per row';
        for (var c = 0; c < value[r].length; c++) {
          if (!cellOk(value[r][c])) return 'a cell is not text, a number or empty';
        }
      }
      return null;
    }
    if (def.kind === 'value') return cellOk(value) ? null : 'a value must be text, a number or empty';
    return 'unknown kind';
  }

  function validateTrace(trace) {
    if (!trace || typeof trace !== 'object' || Array.isArray(trace)) return 'the JSON is not an object';
    if (!Array.isArray(trace.structures) || trace.structures.length === 0) return 'there are no structures';
    if (!Array.isArray(trace.steps) || trace.steps.length === 0) return 'there are no steps';
    var seen = {};
    for (var i = 0; i < trace.structures.length; i++) {
      var def = trace.structures[i];
      if (!def || typeof def.id !== 'string' || !/^[a-zA-Z][a-zA-Z0-9_]{0,23}$/.test(def.id)) return 'a structure has no valid id';
      if (seen[def.id]) return 'two structures share the id ' + def.id;
      seen[def.id] = true;
      if (typeof def.label !== 'string' || def.label.length === 0) return 'structure ' + def.id + ' has no label';
      if (ONE_D.indexOf(def.kind) !== -1) {
        if (!Number.isInteger(def.size) || def.size < 1 || def.size > 16) return 'structure ' + def.id + ' needs a size from 1 to 16';
      } else if (def.kind === 'matrix') {
        if (!Number.isInteger(def.rows) || def.rows < 1 || def.rows > 8 ||
            !Number.isInteger(def.cols) || def.cols < 1 || def.cols > 8) {
          return 'structure ' + def.id + ' needs rows and cols from 1 to 8';
        }
      } else if (def.kind !== 'value') {
        return 'structure ' + def.id + ' has an unknown kind';
      }
    }
    for (var s = 0; s < trace.steps.length; s++) {
      var step = trace.steps[s];
      if (!step || typeof step.state !== 'object' || step.state === null) return 'step ' + (s + 1) + ' has no state';
      for (var d = 0; d < trace.structures.length; d++) {
        var problem = shapeProblem(trace.structures[d], step.state[trace.structures[d].id]);
        if (problem) return 'step ' + (s + 1) + ' is missing structure ' + trace.structures[d].id + ' (' + problem + ')';
      }
    }
    return null;
  }

  function refFor(def, coords) {
    if (def.kind === 'matrix') return def.id + '[' + coords[0] + '][' + coords[1] + ']';
    if (def.kind === 'value') return def.id;
    return def.id + '[' + coords[0] + ']';
  }

  function axisName(list, index, fallback) {
    if (Array.isArray(list) && typeof list[index] === 'string' && list[index].length) return list[index];
    return fallback;
  }

  function baseLabel(def, coords) {
    if (def.kind === 'matrix') {
      return def.label + ', ' + axisName(def.row_labels, coords[0], 'row ' + (coords[0] + 1)) +
        ', ' + axisName(def.col_labels, coords[1], 'column ' + (coords[1] + 1));
    }
    if (def.kind === 'value') return def.label;
    return def.label + ', cell ' + (coords[0] + 1);
  }

  function valueAt(state, def, coords) {
    var value = state[def.id];
    if (def.kind === 'matrix') return value[coords[0]][coords[1]];
    if (def.kind === 'value') return value === undefined ? null : value;
    return value[coords[0]];
  }

  function readAt(state, ref) {
    var p = parseRef(ref);
    if (!p || state[p.id] === undefined) return undefined;
    var value = state[p.id];
    for (var i = 0; i < p.idx.length; i++) {
      if (value === null || value === undefined) return null;
      value = value[p.idx[i]];
    }
    return value;
  }

  function writeAt(state, ref, value) {
    var p = parseRef(ref);
    if (!p || state[p.id] === undefined) return;
    if (p.idx.length === 0) {
      state[p.id] = value;
      return;
    }
    var holder = state[p.id];
    for (var i = 0; i < p.idx.length - 1; i++) holder = holder[p.idx[i]];
    holder[p.idx[p.idx.length - 1]] = value;
  }

  function matrixTemplate(def) {
    var parts = [];
    if (def.row_labels) parts.push('auto');
    parts.push('repeat(' + def.cols + ', var(--st-cell-w))');
    return parts.join(' ');
  }

  function buildBoard(trace, makeCell) {
    var board = el('div', 'step-trace-board');
    trace.structures.forEach(function (def) {
      var box = el('div', 'step-trace-struct');
      var label = el('div', 'step-trace-label');
      label.textContent = def.label;
      box.appendChild(label);
      if (def.kind === 'matrix') {
        var grid = el('div', 'step-trace-matrix');
        grid.style.gridTemplateColumns = matrixTemplate(def);
        if (def.col_labels) {
          if (def.row_labels) grid.appendChild(el('span', 'step-trace-corner'));
          for (var c0 = 0; c0 < def.cols; c0++) {
            var top = el('div', 'step-trace-axis');
            top.textContent = def.col_labels[c0];
            grid.appendChild(top);
          }
        }
        for (var r = 0; r < def.rows; r++) {
          if (def.row_labels) {
            var side = el('div', 'step-trace-axis');
            side.textContent = def.row_labels[r];
            grid.appendChild(side);
          }
          for (var c = 0; c < def.cols; c++) grid.appendChild(makeCell(def, [r, c]));
        }
        box.appendChild(grid);
      } else if (def.kind === 'queue') {
        var wrap = el('div', 'step-trace-queue-wrap');
        var front = el('div', 'step-trace-front');
        front.textContent = 'front';
        var row = el('div', 'step-trace-1d');
        for (var q = 0; q < def.size; q++) row.appendChild(makeCell(def, [q]));
        wrap.appendChild(front);
        wrap.appendChild(row);
        box.appendChild(wrap);
      } else if (def.kind === 'stack') {
        var stack = el('div', 'step-trace-1d step-trace-stack');
        for (var s = 0; s < def.size; s++) stack.appendChild(makeCell(def, [s]));
        box.appendChild(stack);
      } else if (def.kind === 'value') {
        var one = el('div', 'step-trace-value');
        one.appendChild(makeCell(def, []));
        box.appendChild(one);
      } else {
        var line = el('div', 'step-trace-1d');
        for (var i = 0; i < def.size; i++) line.appendChild(makeCell(def, [i]));
        box.appendChild(line);
      }
      board.appendChild(box);
    });
    return board;
  }

  function rectUnion(cells) {
    var left = Infinity;
    var top = Infinity;
    var right = -Infinity;
    var bottom = -Infinity;
    cells.forEach(function (cell) {
      var rect = cell.getBoundingClientRect();
      left = Math.min(left, rect.left);
      top = Math.min(top, rect.top);
      right = Math.max(right, rect.right);
      bottom = Math.max(bottom, rect.bottom);
    });
    return { left: left, top: top, width: right - left, height: bottom - top };
  }

  function hotRefs(highlights) {
    var out = [];
    (highlights || []).forEach(function (ref) {
      var p = parseRef(ref);
      if (p) out.push(p);
    });
    return out;
  }

  function moveSources(move) {
    if (!move || typeof move !== 'object') return [];
    var raw = move.from;
    if (raw === null || raw === undefined) return [];
    var list = Array.isArray(raw) ? raw : [raw];
    var out = [];
    list.forEach(function (ref) {
      var p = parseRef(ref);
      if (p) out.push(p);
    });
    return out;
  }

  function refsMeet(a, b) {
    return covers(a, b) || covers(b, a);
  }

  function planWaves(moves) {
    var written = [];
    var waves = [];
    moves.forEach(function (move) {
      var wave = 0;
      var sources = moveSources(move);
      written.forEach(function (entry) {
        if (entry.wave + 1 <= wave || entry.to === null) return;
        for (var i = 0; i < sources.length; i++) {
          if (refsMeet(sources[i], entry.to)) {
            wave = entry.wave + 1;
            break;
          }
        }
      });
      written.push({ to: move && typeof move.to === 'string' ? parseRef(move.to) : null, wave: wave });
      while (waves.length <= wave) waves.push([]);
      waves[wave].push(move);
    });
    return waves;
  }

  class TraceFigure {
    constructor(fig, trace) {
      this.fig = fig;
      this.trace = trace;
      this.steps = trace.steps;
      this.allCells = [];
      this.gen = 0;
      this.i = 0;
      this.phase = 'ready';
      this.animating = false;
      this.resolved = {};
      this.answers = {};
      this.verdicts = {};
      this.anims = new Set();
      this.timers = new Set();
      this.tokens = new Set();
      this.pending = new Set();
    }

    mount() {
      var self = this;
      var ui = el('div', 'step-trace-ui');

      this.stage = el('div', 'step-trace-stage');
      this.stage.tabIndex = 0;
      this.stage.setAttribute('role', 'group');
      this.stage.setAttribute('aria-label', (this.trace.title ? this.trace.title + '. ' : '') +
        'A trace with ' + this.steps.length + ' steps. Use the Left and Right arrow keys, or the buttons, to move through it.');
      this.stage.appendChild(buildBoard(this.trace, function (def, coords) {
        return self.makeCell(def, coords);
      }));
      ui.appendChild(this.stage);

      this.predictEl = el('div', 'step-trace-predict');
      this.predictEl.hidden = true;
      this.askEl = el('p', 'step-trace-ask');
      this.predictEl.appendChild(this.askEl);
      this.skipBtn = el('button', 'step-trace-skip');
      this.skipBtn.type = 'button';
      this.skipBtn.textContent = 'Skip';
      this.skipBtn.addEventListener('click', function () { self.skip(); });
      this.predictEl.appendChild(this.skipBtn);
      this.verdictEl = el('div', 'step-trace-verdict');
      this.verdictEl.setAttribute('aria-live', 'polite');
      this.predictEl.appendChild(this.verdictEl);
      ui.appendChild(this.predictEl);

      var controls = el('div', 'step-trace-controls');
      this.backBtn = el('button', 'step-trace-back');
      this.backBtn.type = 'button';
      this.backBtn.textContent = 'Back';
      this.backBtn.addEventListener('click', function () { self.back(); });
      this.nextBtn = el('button', 'step-trace-next');
      this.nextBtn.type = 'button';
      this.nextBtn.textContent = 'Next';
      this.nextBtn.addEventListener('click', function () { self.next(); });
      this.counterEl = el('span', 'step-trace-counter');
      controls.appendChild(this.backBtn);
      controls.appendChild(this.nextBtn);
      controls.appendChild(this.counterEl);
      ui.appendChild(controls);

      this.noteEl = el('p', 'step-trace-note');
      this.noteEl.setAttribute('aria-live', 'polite');
      ui.appendChild(this.noteEl);

      var multi = el('div', 'step-trace-multi');
      for (var i = 0; i < this.steps.length; i++) multi.appendChild(this.miniStep(i));
      ui.appendChild(multi);

      var caption = this.fig.querySelector('figcaption');
      if (caption) this.fig.insertBefore(ui, caption);
      else this.fig.appendChild(ui);

      this.fig.addEventListener('keydown', function (event) {
        if (event.altKey || event.ctrlKey || event.metaKey) return;
        if (event.key === 'ArrowRight') {
          event.preventDefault();
          self.next();
        } else if (event.key === 'ArrowLeft') {
          event.preventDefault();
          self.back();
        }
      });

      this.renderAll(0);
      this.fig.setAttribute('data-phase', this.phase);
    }

    makeCell(def, coords) {
      var self = this;
      var btn = document.createElement('button');
      btn.type = 'button';
      btn.className = 'step-trace-cell';
      btn.dataset.ref = refFor(def, coords);
      btn.dataset.base = baseLabel(def, coords);
      btn._traceDef = def;
      btn._traceCoords = coords;
      btn._traceValue = null;
      btn.disabled = true;
      btn.addEventListener('click', function () { self.onCell(btn); });
      this.allCells.push(btn);
      return btn;
    }

    miniStep(index) {
      var step = this.steps[index];
      var box = el('div', 'step-trace-mini');
      var head = el('div', 'step-trace-mini-step');
      head.textContent = 'Step ' + (index + 1);
      box.appendChild(head);
      var board = buildBoard(this.trace, function (def, coords) {
        var cell = el('span', 'step-trace-cell step-trace-cell-static');
        cell.dataset.ref = refFor(def, coords);
        cell._traceDef = def;
        cell._traceCoords = coords;
        return cell;
      });
      var hot = hotRefs(step.highlight);
      var cells = board.querySelectorAll('.step-trace-cell');
      for (var i = 0; i < cells.length; i++) {
        var cell = cells[i];
        var value = valueAt(step.state, cell._traceDef, cell._traceCoords);
        cell.textContent = value === null || value === undefined ? '' : String(value);
        cell.classList.toggle('is-empty', value === null || value === undefined);
        var p = parseRef(cell.dataset.ref);
        var isHot = hot.some(function (h) { return covers(h, p); });
        cell.classList.toggle('is-hot', isHot);
      }
      box.appendChild(board);
      var note = el('p', 'step-trace-mini-note');
      note.textContent = step.note === undefined || step.note === null ? '' : String(step.note);
      box.appendChild(note);
      return box;
    }

    cellsFor(ref) {
      var p = parseRef(ref);
      var out = [];
      if (!p) return out;
      for (var i = 0; i < this.allCells.length; i++) {
        var q = parseRef(this.allCells[i].dataset.ref);
        if (covers(p, q)) out.push(this.allCells[i]);
      }
      return out;
    }

    valueOfCell(state, cell) {
      return valueAt(state, cell._traceDef, cell._traceCoords);
    }

    setCellValue(cell, value) {
      var v = value === undefined ? null : value;
      cell._traceValue = v;
      cell.textContent = v === null ? '' : String(v);
      cell.classList.toggle('is-empty', v === null);
      cell.setAttribute('aria-label', this.cellLabel(cell));
    }

    cellLabel(cell) {
      var value = cell._traceValue === null || cell._traceValue === undefined ? 'empty' : String(cell._traceValue);
      var pick = this.phase === 'asking' && !cell.disabled;
      return (pick ? 'Choose ' : '') + cell.dataset.base + ', ' + value;
    }

    setPickable(on) {
      var active = document.activeElement;
      var lost = !on && this.allCells.indexOf(active) !== -1;
      for (var i = 0; i < this.allCells.length; i++) {
        var cell = this.allCells[i];
        cell.disabled = !on;
        cell.classList.toggle('is-pickable', on);
        cell.setAttribute('aria-label', this.cellLabel(cell));
      }
      if (lost) this.stage.focus();
    }

    clearMarks() {
      for (var i = 0; i < this.allCells.length; i++) {
        this.allCells[i].classList.remove('is-hot', 'is-answer', 'is-new');
      }
    }

    renderAll(index, opts) {
      opts = opts || {};
      var step = this.steps[index];
      var hot = hotRefs(step.highlight);
      var predict = this.steps[index].predict;
      var answer = this.answers[index] && predict ? parseRef(predict.answer) : null;
      this.clearMarks();
      for (var i = 0; i < this.allCells.length; i++) {
        var cell = this.allCells[i];
        this.setCellValue(cell, valueAt(step.state, cell._traceDef, cell._traceCoords));
        var p = parseRef(cell.dataset.ref);
        for (var h = 0; h < hot.length; h++) {
          if (covers(hot[h], p)) {
            cell.classList.add('is-hot');
            break;
          }
        }
        if (answer && covers(answer, p)) cell.classList.add('is-answer');
      }
      this.setPickable(!!opts.pickable);
      var counter = opts.counter === undefined ? index : opts.counter;
      this.counterEl.textContent = 'Step ' + (counter + 1) + ' of ' + this.steps.length;
      var note = opts.note === undefined ? step.note : opts.note;
      var verdict = this.verdicts[index];
      this.noteEl.textContent = (verdict ? verdict + ' ' : '') + (note === undefined || note === null ? '' : String(note));
      this.updateControls();
    }

    updateControls() {
      this.backBtn.disabled = this.i <= 0;
      this.nextBtn.disabled = this.phase === 'asking' || this.i >= this.steps.length - 1;
      this.fig.setAttribute('data-phase', this.phase);
    }

    prefersReduced() {
      return !!(REDUCE && REDUCE.matches);
    }

    next() {
      if (this.animating) this.snapCurrent();
      if (this.phase === 'asking') return;
      var target = this.i + 1;
      if (target >= this.steps.length) return;
      var step = this.steps[target];
      if (step.predict && step.predict.answer && !this.resolved[target]) this.enterAsk(target);
      else this.goTo(target, true);
    }

    back() {
      if (this.i <= 0) return;
      var target = this.i - 1;
      this.cancelAll();
      this.hidePredict();
      this.phase = 'ready';
      this.i = target;
      this.renderAll(target);
    }

    goTo(target, animate) {
      if (target < 0 || target >= this.steps.length) return;
      var from = this.i;
      var prev = this.steps[from];
      this.cancelAll();
      this.hidePredict();
      this.phase = 'ready';
      this.i = target;
      if (animate && !this.prefersReduced() && target === from + 1) {
        this.play(prev, target);
        return;
      }
      this.renderAll(target);
    }

    snapCurrent() {
      this.cancelAll();
      this.hidePredict();
      this.phase = 'ready';
      this.renderAll(this.i);
    }

    enterAsk(target) {
      this.cancelAll();
      this.hidePredict();
      var step = this.steps[target];
      if (!step.predict || target === 0) {
        this.goTo(target, true);
        return;
      }
      this.i = target;
      this.phase = 'asking';
      var before = this.steps[target - 1];
      this.renderAll(target - 1, { counter: target, note: before.note, pickable: true });
      this.showPredict(step.predict.ask);
      this.updateControls();
    }

    showPredict(ask) {
      this.askEl.textContent = ask === undefined || ask === null ? 'Where does it go?' : String(ask);
      this.verdictEl.textContent = '';
      this.verdictEl.className = 'step-trace-verdict';
      this.predictEl.hidden = false;
    }

    hidePredict() {
      var active = document.activeElement;
      if (active && this.predictEl.contains(active)) this.stage.focus();
      this.predictEl.hidden = true;
      this.verdictEl.textContent = '';
    }

    onCell(cell) {
      if (this.phase !== 'asking') return;
      var step = this.steps[this.i];
      if (!step || !step.predict) return;
      var answer = parseRef(step.predict.answer);
      var got = parseRef(cell.dataset.ref);
      var ok = covers(answer, got);
      var target = this.i;
      this.answers[target] = true;
      this.resolved[target] = true;
      this.verdicts[target] = ok ? 'Right.' : 'Not quite, it goes here.';
      this.verdictEl.textContent = this.verdicts[target];
      this.verdictEl.className = 'step-trace-verdict ' + (ok ? 'ok' : 'no');
      this.setPickable(false);
      this.phase = 'ready';
      this.play(this.steps[target - 1], target);
    }

    skip() {
      if (this.phase !== 'asking') return;
      var target = this.i;
      this.resolved[target] = true;
      this.hidePredict();
      this.phase = 'ready';
      this.play(this.steps[target - 1], target);
    }

    play(prev, target) {
      var self = this;
      var gen = this.gen;
      var step = this.steps[target];
      var working = JSON.parse(JSON.stringify(prev.state));
      this.animating = true;
      this.phase = 'playing';
      this.counterEl.textContent = 'Step ' + (target + 1) + ' of ' + this.steps.length;
      this.noteEl.textContent = step.note === undefined || step.note === null ? '' : String(step.note);
      this.clearMarks();
      this.setPickable(false);
      this.updateControls();
      var moves = Array.isArray(step.moves) ? step.moves : [];
      var waves = planWaves(moves);
      (async function () {
        try {
          for (var w = 0; w < waves.length; w++) {
            if (gen !== self.gen) return;
            var batch = waves[w].map(function (move) {
              return self.animateMove(move, working, step.state, gen);
            });
            await Promise.all(batch);
          }
        } catch (e) {}
        if (gen !== self.gen) return;
        self.animating = false;
        self.phase = 'ready';
        self.renderAll(target);
        self.hidePredict();
      })();
    }

    animateMove(move, working, state, gen) {
      if (!move || typeof move !== 'object') return Promise.resolve();
      if (move.kind === 'new') return this.animateNew(move, working, state, gen);
      if (move.kind === 'drop') return this.animateDrop(move, working, gen);
      if (move.kind === 'move' || move.kind === 'copy') return this.animateTransfer(move, working, state, gen);
      return Promise.resolve();
    }

    animateTransfer(move, working, state, gen) {
      var self = this;
      var fromCells = this.cellsFor(move.from);
      var toCells = this.cellsFor(move.to);
      if (fromCells.length === 0 || toCells.length === 0) return Promise.resolve();
      var fromValues = fromCells.map(function (cell) {
        return readAt(working, cell.dataset.ref);
      });
      var toValues = toCells.map(function (cell) {
        return self.valueOfCell(state, cell);
      });
      var flights = [];
      if (fromCells.length === toCells.length) {
        for (var i = 0; i < toCells.length; i++) {
          var value = fromValues[i];
          if (value === null || value === undefined) value = toValues[i];
          flights.push(self.flyToken(value === null || value === undefined ? '' : String(value),
            fromCells[i].getBoundingClientRect(), toCells[i].getBoundingClientRect(), 400, gen, i * 60));
        }
      } else {
        var text = toValues[0] === null || toValues[0] === undefined ? '' : String(toValues[0]);
        flights.push(self.flyToken(text, rectUnion(fromCells), rectUnion(toCells), 400, gen, 0));
      }
      if (move.kind === 'move') {
        fromCells.forEach(function (cell) {
          self.setCellValue(cell, null);
        });
      }
      return Promise.all(flights).then(function (results) {
        if (gen !== self.gen) return;
        for (var r = 0; r < results.length; r++) {
          if (!results[r]) return;
        }
        toCells.forEach(function (cell, k) {
          var next = k < fromValues.length && fromValues[k] !== null && fromValues[k] !== undefined
            ? fromValues[k] : toValues[k];
          self.setCellValue(cell, next);
          writeAt(working, cell.dataset.ref, next);
        });
        if (move.kind === 'move') {
          fromCells.forEach(function (cell) {
            self.setCellValue(cell, null);
            writeAt(working, cell.dataset.ref, null);
          });
        }
      });
    }

    animateNew(move, working, state, gen) {
      var self = this;
      var cells = this.cellsFor(move.to);
      if (cells.length === 0) return Promise.resolve();
      cells.forEach(function (cell) {
        var value = self.valueOfCell(state, cell);
        self.setCellValue(cell, value);
        writeAt(working, cell.dataset.ref, value);
      });
      var runs = cells.map(function (cell, k) {
        return self.pulse(cell, k * 45, gen);
      });
      return Promise.all(runs);
    }

    animateDrop(move, working, gen) {
      var self = this;
      var cells = this.cellsFor(move.from);
      var runs = cells.map(function (cell) {
        var fade = cell.animate([{ opacity: 1 }, { opacity: 0 }], { duration: 250, easing: 'ease-out' });
        self.anims.add(fade);
        return self.finish(fade, gen).then(function (ok) {
          if (!ok || gen !== self.gen) return false;
          self.setCellValue(cell, null);
          writeAt(working, cell.dataset.ref, null);
          var rise = cell.animate([{ opacity: 0 }, { opacity: 1 }], { duration: 150, easing: 'ease-out' });
          self.anims.add(rise);
          return self.finish(rise, gen);
        });
      });
      return Promise.all(runs);
    }

    pulse(cell, delay, gen) {
      var self = this;
      return this.wait(delay, gen).then(function (ok) {
        if (!ok || gen !== self.gen) return false;
        cell.classList.add('is-new');
        var anim = cell.animate([
          { transform: 'scale(0.7)', opacity: 0.2 },
          { transform: 'scale(1)', opacity: 1 }
        ], { duration: 300, easing: 'cubic-bezier(.2, .7, .3, 1)' });
        self.anims.add(anim);
        return self.finish(anim, gen);
      });
    }

    flyToken(text, srcRect, dstRect, duration, gen, delay) {
      var self = this;
      return new Promise(function (resolve) {
        if (gen !== self.gen) {
          resolve(false);
          return;
        }
        var token = el('div', 'step-trace-token');
        token.textContent = text;
        var figRect = self.fig.getBoundingClientRect();
        token.style.left = (srcRect.left - figRect.left) + 'px';
        token.style.top = (srcRect.top - figRect.top) + 'px';
        token.style.width = srcRect.width + 'px';
        token.style.height = srcRect.height + 'px';
        self.fig.appendChild(token);
        self.tokens.add(token);
        var dx = dstRect.left - srcRect.left;
        var dy = dstRect.top - srcRect.top;
        var sx = srcRect.width ? dstRect.width / srcRect.width : 1;
        var sy = srcRect.height ? dstRect.height / srcRect.height : 1;
        var anim = token.animate([
          { transform: 'translate(0px, 0px) scale(1, 1)' },
          { transform: 'translate(' + dx + 'px, ' + dy + 'px) scale(' + sx + ', ' + sy + ')' }
        ], { duration: duration, delay: delay || 0, easing: 'ease-in-out', fill: 'forwards' });
        self.anims.add(anim);
        self.finish(anim, gen).then(function (ok) {
          token.remove();
          self.tokens.delete(token);
          resolve(ok);
        });
      });
    }

    finish(anim, gen) {
      var self = this;
      return new Promise(function (resolve) {
        var settled = false;
        var rail = function (ok) {
          if (settled) return;
          settled = true;
          self.anims.delete(anim);
          self.pending.delete(rail);
          resolve(ok);
        };
        self.pending.add(rail);
        anim.finished.then(function () {
          rail(gen === self.gen);
        }, function () {
          rail(false);
        });
      });
    }

    wait(ms, gen) {
      var self = this;
      return new Promise(function (resolve) {
        var settled = false;
        var rail = function (ok) {
          if (settled) return;
          settled = true;
          clearTimeout(timer);
          self.timers.delete(timer);
          self.pending.delete(rail);
          resolve(ok);
        };
        var timer = setTimeout(function () {
          rail(gen === self.gen);
        }, ms);
        self.timers.add(timer);
        self.pending.add(rail);
      });
    }

    cancelAll() {
      this.gen += 1;
      var waiters = Array.from(this.pending);
      this.pending.clear();
      waiters.forEach(function (rail) {
        try { rail(false); } catch (e) {}
      });
      this.anims.forEach(function (anim) {
        try { anim.cancel(); } catch (e) {}
      });
      this.anims.clear();
      this.timers.forEach(function (timer) {
        clearTimeout(timer);
      });
      this.timers.clear();
      this.tokens.forEach(function (token) {
        token.remove();
      });
      this.tokens.clear();
      this.animating = false;
    }
  }

  function problemList(problems) {
    var list = el('ul', 'step-trace-problems');
    list.style.listStyle = 'none';
    var items = Array.isArray(problems) && problems.length ? problems : ['the trace could not be read'];
    items.forEach(function (problem) {
      var item = el('li');
      item.textContent = String(problem);
      list.appendChild(item);
    });
    return list;
  }

  function showError(fig, problems) {
    if (fig.getAttribute('data-trace')) return;
    fig.setAttribute('data-trace', 'broken');
    var box = el('div', 'step-trace-error');
    var line = el('p', 'step-trace-error-line');
    line.setAttribute('role', 'alert');
    line.textContent = "This picture couldn't be drawn.";
    box.appendChild(line);
    var details = el('details', 'step-trace-details');
    var summary = el('summary');
    summary.textContent = 'Details';
    details.appendChild(summary);
    details.appendChild(problemList(problems));
    box.appendChild(details);
    var caption = fig.querySelector('figcaption');
    if (caption) fig.insertBefore(box, caption);
    else fig.appendChild(box);
  }

  function setupFigure(fig) {
    if (fig.getAttribute('data-trace')) return;
    var script = fig.querySelector('script[type="application/json"]');
    if (!script) {
      showError(fig, ['This figure has no trace data.']);
      return;
    }
    var data;
    try {
      data = JSON.parse(script.textContent);
    } catch (e) {
      showError(fig, ['The trace is not valid JSON.']);
      return;
    }
    if (data && typeof data === 'object' && !Array.isArray(data) && Array.isArray(data.error)) {
      showError(fig, data.error);
      return;
    }
    var problem = validateTrace(data);
    if (problem) {
      showError(fig, [problem]);
      return;
    }
    try {
      var view = new TraceFigure(fig, data);
      view.mount();
      fig.setAttribute('data-trace', 'ready');
    } catch (e) {
      showError(fig, ['Rendering failed.']);
    }
  }

  function start() {
    var figures = document.querySelectorAll('figure.step-trace');
    for (var i = 0; i < figures.length; i++) setupFigure(figures[i]);
  }

  if (document.readyState === 'loading') document.addEventListener('DOMContentLoaded', start);
  else start();
})();
