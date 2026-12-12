// Spec tests for step-by-step traces (SPEC-trace.md v2), driven through the real server.
// The page lives in a throwaway vault; the engine compiles the ops shape into snapshots and
// injects the renderer. Nothing here starts a server by hand: harness.mjs does.
import assert from 'node:assert/strict';
import fs from 'node:fs';
import os from 'node:os';
import path from 'node:path';
import { freePort, initVault, launchBrowser, run, startServer, stopServer } from './harness.mjs';

const URL_PATH = 'vault/how-learning-works/lessons/trace-demo.html';
const VIEWPORT = { width: 1200, height: 900 };

const delay = (ms) => new Promise((resolve) => setTimeout(resolve, ms));

function reasonOf(error) {
  const message = error && error.message ? error.message : String(error);
  return message.replace(/\s+/g, ' ').slice(0, 2000);
}

function base(port) {
  return 'http://127.0.0.1:' + port + '/';
}

function traceJson(trace) {
  // An author keeps `</script>` and `<!--` out of the raw page the same way the engine does.
  return JSON.stringify(trace).replace(/</g, '\\u003c');
}

function figure(trace) {
  return '<figure class="step-trace"><script type="application/json">' + traceJson(trace) + '</script></figure>';
}

function pageHtml(figures) {
  return (
    '<!doctype html><html><head><meta charset="utf-8"><title>Step-by-step traces</title></head>' +
    '<body><h1>Step-by-step traces</h1>' + figures.join('') + '</body></html>'
  );
}

// Figure A: four steps, no predict. Step 1 moves a value into `cur` and then copies it out.
const TRACE_A = {
  schema: 'trace/1',
  title: 'A small queue walk',
  structures: [
    { id: 'queue', label: 'Queue', kind: 'queue', size: 3 },
    { id: 'cur', label: 'Current', kind: 'value' },
    { id: 'out', label: 'Output', kind: 'slots', size: 3 },
  ],
  start: { queue: ['A', 'B', 'C'], cur: null, out: [null, null, null] },
  steps: [
    { note: 'Three values wait in the queue.', ops: [] },
    {
      note: 'The front value moves into current, then is copied to the output.',
      ops: [
        { op: 'move', from: 'queue[1]', to: 'cur' },
        { op: 'copy', from: 'cur', to: 'out[0]' },
      ],
    },
    { note: 'The next value moves into current.', ops: [{ op: 'move', from: 'queue[2]', to: 'cur' }] },
    { note: 'The output keeps both values.', ops: [] },
  ],
};
const NOTES_A = TRACE_A.steps.map((step) => step.note);

// Figure B: two steps with one predict step. The answer is out[1], rendered as "beta".
const TRACE_B = {
  schema: 'trace/1',
  title: 'Pick the destination',
  structures: [{ id: 'out', label: 'Output', kind: 'slots', size: 2 }],
  start: { out: ['alpha', 'beta'] },
  steps: [
    { note: 'Two slots are open.', ops: [] },
    {
      note: 'The value lands in the second slot.',
      ops: [{ op: 'new', to: 'out[1]', value: '42' }],
      predict: { ask: 'Where does the new value land?', answer: 'out[1]' },
    },
  ],
};
const PREDICT_ASK = TRACE_B.steps[1].predict.ask;

// Figure C: broken before it is ever drawn.
const TRACE_BROKEN = {
  schema: 'trace/1',
  title: 'A broken figure',
  structures: [{ id: 'a', label: 'Slots', kind: 'slots', size: 2 }],
  start: { a: [null, null] },
  steps: [
    { note: 'Start.', ops: [] },
    { note: 'Move from an empty slot.', ops: [{ op: 'move', from: 'a[1]', to: 'a[0]' }] },
  ],
};

function prepareVault(vault) {
  const file = path.join(vault, 'how-learning-works', 'lessons', 'trace-demo.html');
  fs.writeFileSync(file, pageHtml([figure(TRACE_A), figure(TRACE_B), figure(TRACE_BROKEN)]));
}

async function withServer(root, env, name, fn) {
  const vault = path.join(root, name);
  const port = await freePort();
  initVault(vault, port, env, { name: 'Kim' });
  prepareVault(vault);
  const server = await startServer(vault, port, env);
  try {
    return await fn(server);
  } finally {
    await stopServer(server);
  }
}

function watchPage(page) {
  const errors = [];
  page.on('pageerror', (error) => errors.push(String(error)));
  page.on('console', (message) => {
    if (message.type() === 'error') errors.push(message.text());
  });
  return errors;
}

async function open(page, server) {
  await page.goto(server.url + URL_PATH, { waitUntil: 'load' });
  await delay(300);
}

function figureAt(page, index) {
  return page.locator('figure.step-trace').nth(index);
}

async function visibleCells(locator, value) {
  return locator.evaluate((root, v) => Array.from(root.querySelectorAll('*')).filter((el) => {
    if (el.children.length !== 0 || (el.textContent || '').trim() !== v) return false;
    if (el.closest('[aria-hidden="true"]')) return false;
    const r = el.getBoundingClientRect();
    const st = getComputedStyle(el);
    return r.width > 0 && r.height > 0 && st.visibility !== 'hidden' && st.opacity !== '0';
  }).length, value);
}

async function figureText(locator) {
  return (await locator.textContent()) || '';
}

async function waitForText(locator, needle, timeout, label) {
  const end = Date.now() + timeout;
  let last = '';
  while (Date.now() < end) {
    try {
      last = await figureText(locator);
      if (last.includes(needle)) return last;
    } catch {
      void 0;
    }
    await delay(80);
  }
  throw new Error('timed out waiting for ' + label + '; last text: ' + last.slice(0, 500));
}

function control(fig, name) {
  // The spec draws the controls as [Back] [Next]; match either the visible text or an exact label.
  const byText = fig.locator('button, [role="button"]').filter({ hasText: new RegExp('^\\s*' + name + '\\s*$', 'i') });
  const byLabel = fig.getByRole('button', { name: new RegExp('^\\s*' + name + '\\s*$', 'i') });
  return byText.or(byLabel).first();
}

async function clickControl(fig, name) {
  const button = control(fig, name);
  await button.waitFor({ state: 'visible', timeout: 8000 });
  await button.click();
}

function countToken(text, token) {
  return text.split(token).length - 1;
}

async function assertNoPageErrors(errors, label) {
  assert.deepEqual(errors, [], label + ' must leave 0 page errors, got ' + JSON.stringify(errors));
}

// ---------------------------------------------------------------- checks

async function figureShows(browser, server) {
  const context = await browser.newContext({ viewport: VIEWPORT });
  try {
    const page = await context.newPage();
    const errors = watchPage(page);
    await open(page, server);
    const figures = page.locator('figure.step-trace');
    await figures.nth(0).waitFor({ state: 'visible', timeout: 8000 });
    assert.equal(await figures.count(), 3, 'the page holds three step-trace figures');
    const text = await figureText(figures.nth(0));
    assert.ok(text.includes(NOTES_A[0]), 'the first step note is shown; got ' + text.slice(0, 300));
    assert.match(text, /Step 1 of 4/, 'the figure says which step it is on');
    assert.equal(await control(figures.nth(0), 'Next').count(), 1, 'the figure has a Next control');
    assert.equal(await control(figures.nth(0), 'Back').count(), 1, 'the figure has a Back control');
    await assertNoPageErrors(errors, 'the first figure');
  } finally {
    await context.close().catch(() => {});
  }
}

async function nextPlaysEveryStep(browser, server) {
  const context = await browser.newContext({ viewport: VIEWPORT });
  try {
    const page = await context.newPage();
    const errors = watchPage(page);
    await open(page, server);
    const fig = figureAt(page, 0);
    await fig.waitFor({ state: 'visible', timeout: 8000 });
    let previous = await figureText(fig);
    for (let step = 1; step < TRACE_A.steps.length; step += 1) {
      await clickControl(fig, 'Next');
      const text = await waitForText(fig, NOTES_A[step], 5000, 'step ' + (step + 1) + ' note');
      assert.match(text, new RegExp('Step ' + (step + 1) + ' of 4'), 'the step counter advances');
      assert.notEqual(text, previous, 'the note text changes with the step');
      previous = text;
    }
    await assertNoPageErrors(errors, 'playing every step');
  } finally {
    await context.close().catch(() => {});
  }
}

async function recordFigure(page, fig) {
  // A feedback word can be replaced the moment the step plays; keep every text the figure held.
  await fig.evaluate((node) => {
    window.__traceSeen = [];
    const record = () => window.__traceSeen.push(node.textContent || '');
    record();
    if (window.__traceObserver) window.__traceObserver.disconnect();
    window.__traceObserver = new MutationObserver(record);
    window.__traceObserver.observe(node, { childList: true, subtree: true, characterData: true });
  });
}

async function waitForSeen(page, needle, timeout, label) {
  const end = Date.now() + timeout;
  let seen = '';
  while (Date.now() < end) {
    seen = await page.evaluate(() => (window.__traceSeen || []).join('  '));
    if (seen.includes(needle)) return;
    await delay(40);
  }
  throw new Error('timed out waiting for ' + label + '; the figure showed: ' + seen.slice(-800));
}

async function predictCells(browser, server) {
  const context = await browser.newContext({ viewport: VIEWPORT });
  try {
    const page = await context.newPage();
    const errors = watchPage(page);
    await open(page, server);
    const fig = figureAt(page, 1);
    await fig.waitFor({ state: 'visible', timeout: 8000 });
    await clickControl(fig, 'Next');
    await waitForText(fig, PREDICT_ASK, 5000, 'the predict question');

    await recordFigure(page, fig);
    const right = fig.locator('button', { hasText: 'beta' }).first();
    await right.waitFor({ state: 'visible', timeout: 5000 });
    await right.click();
    await waitForSeen(page, 'Right.', 4000, 'Right.');

    // A fresh page for the wrong answer, because the first choice already played the step.
    await open(page, server);
    await fig.waitFor({ state: 'visible', timeout: 8000 });
    await clickControl(fig, 'Next');
    await waitForText(fig, PREDICT_ASK, 5000, 'the predict question again');
    await recordFigure(page, fig);
    const wrong = fig.locator('button', { hasText: 'alpha' }).first();
    await wrong.waitFor({ state: 'visible', timeout: 5000 });
    await wrong.click();
    await waitForSeen(page, 'Not quite, it goes here.', 4000, 'the correction');
    await assertNoPageErrors(errors, 'the predict step');
  } finally {
    await context.close().catch(() => {});
  }
}

async function backReturnsToStepOne(browser, server) {
  const context = await browser.newContext({ viewport: VIEWPORT });
  try {
    const page = await context.newPage();
    const errors = watchPage(page);
    await open(page, server);
    const fig = figureAt(page, 0);
    await fig.waitFor({ state: 'visible', timeout: 8000 });
    await clickControl(fig, 'Next');
    await waitForText(fig, NOTES_A[1], 5000, 'step 2');
    await clickControl(fig, 'Next');
    await waitForText(fig, NOTES_A[2], 5000, 'step 3');
    await clickControl(fig, 'Back');
    await waitForText(fig, NOTES_A[1], 5000, 'step 2 after Back');
    await clickControl(fig, 'Back');
    const text = await waitForText(fig, NOTES_A[0], 5000, 'step 1 after Back');
    assert.match(text, /Step 1 of 4/, 'Back returns to step 1');
    await assertNoPageErrors(errors, 'going back');
  } finally {
    await context.close().catch(() => {});
  }
}

async function chainedStepLandsBothValues(browser, server) {
  const context = await browser.newContext({ viewport: VIEWPORT });
  try {
    const page = await context.newPage();
    const errors = watchPage(page);
    await open(page, server);
    const fig = figureAt(page, 0);
    await fig.waitFor({ state: 'visible', timeout: 8000 });
    const before = await visibleCells(fig, 'B');
    assert.equal(before, 1, 'before the chained step B appears once, in the queue');

    await clickControl(fig, 'Next');
    await waitForText(fig, NOTES_A[1], 5000, 'the chained step note');
    // Wait for the moves to settle, so a flying token is not double-counted.
    const end = Date.now() + 5000;
    let text = '';
    let stable = 0;
    while (Date.now() < end) {
      text = await figureText(fig);
      stable = (await visibleCells(fig, 'B')) === 2 ? stable + 1 : 0;
      if (stable >= 3) break;
      await delay(120);
    }
    assert.equal(await visibleCells(fig, 'B'), 2,
      'the value into cur and the copy out of it both land; got ' + text.slice(0, 400));
    await assertNoPageErrors(errors, 'the chained step');
  } finally {
    await context.close().catch(() => {});
  }
}

async function reducedMotionShowsSmallMultiples(browser, server) {
  const context = await browser.newContext({ viewport: VIEWPORT, reducedMotion: 'reduce' });
  try {
    const page = await context.newPage();
    const errors = watchPage(page);
    await open(page, server);
    const fig = figureAt(page, 0);
    await fig.waitFor({ state: 'visible', timeout: 8000 });
    const text = await waitForText(fig, NOTES_A[0], 5000, 'the first small multiple');
    for (const note of NOTES_A) {
      assert.ok(text.includes(note), 'reduced motion shows every step as a small copy: missing ' + note);
    }
    await assertNoPageErrors(errors, 'reduced motion');
  } finally {
    await context.close().catch(() => {});
  }
}

async function brokenFigureStillReads(browser, server) {
  const context = await browser.newContext({ viewport: VIEWPORT });
  try {
    const page = await context.newPage();
    const errors = watchPage(page);
    await open(page, server);
    const broken = figureAt(page, 2);
    await broken.waitFor({ state: 'visible', timeout: 8000 });
    const text = await waitForText(broken, "This picture couldn't be drawn.", 5000, 'the broken line');
    assert.match(text, /Details/i, 'the problems sit behind a Details toggle');
    await assertNoPageErrors(errors, 'the broken figure');
  } finally {
    await context.close().catch(() => {});
  }
}

async function fitsAt360(browser, server) {
  const context = await browser.newContext({ viewport: { width: 360, height: 800 } });
  try {
    const page = await context.newPage();
    const errors = watchPage(page);
    await open(page, server);
    await figureAt(page, 0).waitFor({ state: 'visible', timeout: 8000 });
    await delay(400);
    const width = await page.evaluate(() => document.documentElement.scrollWidth);
    assert.ok(width <= 360, 'nothing overflows at 360 px; document scrollWidth is ' + width);
    await assertNoPageErrors(errors, 'the 360 px page');
  } finally {
    await context.close().catch(() => {});
  }
}

const CHECKS = [
  ['T1 the page shows the figure', figureShows],
  ['T2 Next plays every step and the note changes', nextPlaysEveryStep],
  ['T3 predict: Right and Not quite', predictCells],
  ['T4 Back returns to step 1', backReturnsToStepOne],
  ['T5 the chained step lands both values', chainedStepLandsBothValues],
  ['T6 reduced motion shows small multiples', reducedMotionShowsSmallMultiples],
  ['T7 the broken figure shows one line', brokenFigureStillReads],
  ['T8 nothing overflows at 360 px', fitsAt360],
];

async function main() {
  const root = fs.mkdtempSync(path.join(os.tmpdir(), 'edu4self-step-trace-'));
  const env = {
    ...process.env,
    EDU4SELF_CONFIG_HOME: path.join(root, 'cfg'),
    EDU4SELF_NO_UPDATE_CHECK: '1',
  };
  let browser = null;
  let setupError = null;
  try {
    browser = await launchBrowser();
  } catch (error) {
    setupError = error;
  }

  let passed = 0;
  for (const [name, check] of CHECKS) {
    if (setupError) {
      console.log('FAIL ' + name + ': harness: ' + reasonOf(setupError));
      continue;
    }
    try {
      await withServer(root, env, 'vault-' + CHECKS.findIndex((entry) => entry[0] === name),
        (server) => check(browser, server));
      passed += 1;
      console.log('PASS ' + name);
    } catch (error) {
      console.log('FAIL ' + name + ': ' + reasonOf(error));
    }
  }
  fs.rmSync(root, { recursive: true, force: true });
  console.log(passed + '/' + CHECKS.length + ' PASS');
  if (passed !== CHECKS.length) process.exitCode = 1;
}

await run(main);
