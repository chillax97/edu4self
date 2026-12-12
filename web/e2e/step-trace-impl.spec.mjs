import assert from 'node:assert/strict';
import fs from 'node:fs';
import os from 'node:os';
import path from 'node:path';
import { freePort, initVault, launchBrowser, run, startServer, stopServer } from './harness.mjs';

const VIEWPORT = { width: 1280, height: 900 };
const NARROW = { width: 360, height: 780 };
const TOPIC = 'how-learning-works';
const PAGE = '/vault/' + TOPIC + '/lessons/0002-traces.html';

const TRACE = {
  schema: 'trace/1',
  title: 'Breadth-first search from A',
  structures: [
    { id: 'queue', label: 'Queue', kind: 'queue', size: 4 },
    { id: 'visited', label: 'Visited, in order', kind: 'vector', size: 4 },
    { id: 'cur', label: 'Current', kind: 'value' },
  ],
  start: { queue: ['A', null, null, null], visited: [null, null, null, null], cur: null },
  steps: [
    { note: 'Start: A goes in the queue.', ops: [], highlight: ['queue[0]'] },
    {
      note: 'Take A from the front of the queue and visit it.',
      ops: [
        { op: 'move', from: 'queue[0]', to: 'cur' },
        { op: 'copy', from: 'cur', to: 'visited[0]' },
      ],
      highlight: ['cur'],
    },
    {
      note: "A's neighbours B and C join the back of the queue.",
      ops: [
        { op: 'new', to: 'queue[0]', value: 'B', from: ['cur'] },
        { op: 'new', to: 'queue[1]', value: 'C', from: ['cur'] },
      ],
      highlight: ['queue'],
      predict: { ask: 'Where does C go?', answer: 'queue[1]' },
    },
    {
      note: 'Take B from the front. D joins the back, behind C.',
      ops: [
        { op: 'move', from: 'queue[0]', to: 'cur' },
        { op: 'move', from: 'queue[1]', to: 'queue[0]' },
        { op: 'copy', from: 'cur', to: 'visited[1]' },
        { op: 'new', to: 'queue[1]', value: 'D', from: ['cur'] },
      ],
      highlight: ['queue[1]'],
    },
  ],
};

const BROKEN = { schema: 'trace/1', title: 'Broken' };

const delay = (ms) => new Promise((resolve) => setTimeout(resolve, ms));

async function waitUntil(fn, timeout, label) {
  const end = Date.now() + timeout;
  let last = null;
  while (Date.now() < end) {
    try {
      if (await fn()) return;
    } catch (error) {
      last = error;
    }
    await delay(120);
  }
  throw new Error('timed out waiting for ' + label + (last ? ': ' + last.message : ''));
}

function buildEnv(root, fake) {
  return {
    ...process.env,
    EDU4SELF_CLAUDE: fake,
    EDU4SELF_CODEX: path.join(root, 'missing-codex'),
    EDU4SELF_GEMINI: path.join(root, 'missing-gemini'),
    EDU4SELF_LLM_CONFIG: path.join(root, 'cfg', 'llm.json'),
    EDU4SELF_CONFIG_HOME: path.join(root, 'cfg'),
    EDU4SELF_NO_UPDATE_CHECK: '1',
  };
}

function writeFakeClaude(dir) {
  fs.mkdirSync(dir, { recursive: true });
  const wrapper = path.join(dir, 'fake-claude.py');
  fs.writeFileSync(
    wrapper,
    'import sys\nif "--version" in sys.argv:\n    print("fake-claude 1.0.0")\nelse:\n    print(\'{"type": "result", "subtype": "success", "structured_output": {}}\')\n',
  );
  fs.chmodSync(wrapper, 0o755);
  return wrapper;
}

function lessonPage() {
  return [
    '<!doctype html><html><head><meta charset="utf-8"><title>Traces</title></head><body>',
    '<p id="before">Before the figure.</p>',
    '<figure class="step-trace"><script type="application/json">',
    JSON.stringify(TRACE),
    '</script></figure>',
    '<figure class="step-trace" id="broken"><script type="application/json">',
    JSON.stringify(BROKEN),
    '</script></figure>',
    '<p id="after">After the figure.</p>',
    '</body></html>',
  ].join('');
}

function writePage(vault) {
  const file = path.join(vault, TOPIC, 'lessons', '0002-traces.html');
  fs.mkdirSync(path.dirname(file), { recursive: true });
  fs.writeFileSync(file, lessonPage());
}

async function counterOf(figure) {
  return ((await figure.locator('.step-trace-counter').textContent()) || '').trim();
}

async function waitPhase(figure, phase) {
  await waitUntil(
    async () => (await figure.getAttribute('data-phase')) === phase,
    15000,
    'the figure to reach phase ' + phase,
  );
}

async function stepTo(page, figure, count) {
  for (let i = 1; i < count; i += 1) {
    await figure.locator('.step-trace-next').click();
    await waitUntil(
      async () => (await counterOf(figure)) === 'Step ' + (i + 1) + ' of 4',
      15000,
      'step ' + (i + 1),
    );
    await waitUntil(
      async () => (await figure.getAttribute('data-phase')) !== 'playing',
      15000,
      'the step to finish',
    );
  }
}

async function runChecks(browser, env, root) {
  const vault = path.join(root, 'vault');
  const port = await freePort();
  initVault(vault, port, env, { name: 'Kim' });
  writePage(vault);
  const server = await startServer(vault, port, env);
  const url = new URL(PAGE, server.url).href;
  const errors = [];
  try {
    const context = await browser.newContext({ viewport: VIEWPORT });
    const page = await context.newPage();
    page.on('pageerror', (error) => errors.push(String(error)));
    await page.goto(url, { waitUntil: 'load' });
    const figure = page.locator('figure.step-trace').first();
    await figure.waitFor({ state: 'visible', timeout: 15000 });
    await waitUntil(
      async () => (await figure.getAttribute('data-trace')) === 'ready',
      15000,
      'the figure to mount',
    );
    const note = figure.locator('.step-trace-note');
    assert.match(await counterOf(figure), /^Step 1 of 4$/);
    assert.match((await note.textContent()) || '', /Start: A goes in the queue/);

    await figure.locator('.step-trace-next').click();
    await waitUntil(async () => (await counterOf(figure)) === 'Step 2 of 4', 15000, 'step 2');
    await waitPhase(figure, 'ready');
    assert.match((await note.textContent()) || '', /Take A from the front/);

    await figure.locator('.step-trace-next').click();
    await waitPhase(figure, 'asking');
    assert.equal(await counterOf(figure), 'Step 3 of 4');
    assert.equal(await figure.locator('.step-trace-predict').isVisible(), true);
    assert.match((await figure.locator('.step-trace-ask').textContent()) || '', /Where does C go\?/);

    await figure.locator('.step-trace-stage button[data-ref="queue[0]"]').click();
    assert.match(
      (await figure.locator('.step-trace-verdict').textContent()) || '',
      /Not quite, it goes here\./,
    );
    await waitUntil(async () => (await counterOf(figure)) === 'Step 3 of 4', 15000, 'step 3');
    await waitPhase(figure, 'ready');
    assert.match((await note.textContent()) || '', /neighbours B and C join/);

    await figure.locator('.step-trace-back').click();
    assert.equal(await counterOf(figure), 'Step 2 of 4');
    await figure.locator('.step-trace-back').click();
    assert.equal(await counterOf(figure), 'Step 1 of 4');
    assert.match((await note.textContent()) || '', /Start: A goes in the queue/);

    await figure.locator('.step-trace-stage').focus();
    await page.keyboard.press('ArrowRight');
    await waitUntil(async () => (await counterOf(figure)) === 'Step 2 of 4', 15000, 'arrow key next');
    await waitUntil(
      async () => (await figure.getAttribute('data-phase')) !== 'playing',
      15000,
      'the arrow key step to finish',
    );
    await page.keyboard.press('Control+ArrowRight');
    await delay(400);
    assert.equal(await counterOf(figure), 'Step 2 of 4', 'Ctrl+ArrowRight must be ignored');
    await page.keyboard.press('Meta+ArrowRight');
    await delay(400);
    assert.equal(await counterOf(figure), 'Step 2 of 4', 'Meta+ArrowRight must be ignored');

    const broken = page.locator('#broken');
    await waitUntil(
      async () => ((await broken.textContent()) || '').includes("This picture couldn't be drawn."),
      15000,
      'the broken line',
    );
    assert.equal(await broken.locator('details summary').isVisible(), true);
    await broken.locator('details summary').click();
    assert.ok((await broken.locator('details li').count()) >= 1);
    assert.match((await page.locator('#after').textContent()) || '', /After the figure/);

    await page.reload({ waitUntil: 'load' });
    const again = page.locator('figure.step-trace').first();
    await waitUntil(
      async () => (await again.getAttribute('data-trace')) === 'ready',
      15000,
      'the reloaded figure',
    );
    await stepTo(page, again, 3);
    await waitPhase(again, 'asking');
    await again.locator('.step-trace-stage button[data-ref="queue[1]"]').click();
    assert.match(
      (await again.locator('.step-trace-verdict').textContent()) || '',
      /Right\./,
    );
    await waitPhase(again, 'ready');
    assert.equal(await counterOf(again), 'Step 3 of 4');

    const narrow = await browser.newContext({ viewport: NARROW });
    const narrowPage = await narrow.newPage();
    narrowPage.on('pageerror', (error) => errors.push(String(error)));
    await narrowPage.goto(url, { waitUntil: 'load' });
    await narrowPage.locator('figure.step-trace').first().waitFor({ state: 'visible', timeout: 15000 });
    const overflow = await narrowPage.evaluate(() => {
      const width = window.innerWidth;
      return {
        doc: document.documentElement.scrollWidth,
        wide: [...document.querySelectorAll('figure.step-trace, .step-trace-stage, .step-trace-ui')]
          .filter((node) => node.getBoundingClientRect().right > width + 1)
          .length,
        width,
      };
    });
    assert.ok(
      overflow.doc <= overflow.width + 1 && overflow.wide === 0,
      'nothing may overflow a 360 px page: ' + JSON.stringify(overflow),
    );
    await narrow.close();

    const reduced = await browser.newContext({ viewport: VIEWPORT, reducedMotion: 'reduce' });
    const reducedPage = await reduced.newPage();
    reducedPage.on('pageerror', (error) => errors.push(String(error)));
    await reducedPage.goto(url, { waitUntil: 'load' });
    const reducedFigure = reducedPage.locator('figure.step-trace').first();
    await waitUntil(
      async () => (await reducedFigure.getAttribute('data-trace')) === 'ready',
      15000,
      'the reduced-motion figure',
    );
    assert.equal(await reducedFigure.locator('.step-trace-multi').isVisible(), true);
    assert.equal(await reducedFigure.locator('.step-trace-mini').count(), 4);
    assert.equal(await reducedFigure.locator('.step-trace-stage').isVisible(), false);
    const miniNotes = await reducedFigure.locator('.step-trace-mini-note').allTextContents();
    assert.match(miniNotes[3], /Take B from the front/);
    await reduced.close();

    await context.close();
    assert.deepEqual(errors, [], 'the page must have no errors: ' + errors.join(' | '));
  } finally {
    await stopServer(server);
  }
}

async function main() {
  const root = fs.mkdtempSync(path.join(os.tmpdir(), 'edu4self-step-trace-'));
  let browser = null;
  try {
    const env = buildEnv(root, writeFakeClaude(path.join(root, 'bin')));
    browser = await launchBrowser();
    await runChecks(browser, env, root);
    console.log('step traces: PASS');
  } finally {
    if (browser) await browser.close().catch(() => {});
    fs.rmSync(root, { recursive: true, force: true });
  }
}

await run(main);
