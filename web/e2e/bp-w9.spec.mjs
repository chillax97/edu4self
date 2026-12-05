import assert from 'node:assert/strict';
import { spawn, spawnSync } from 'node:child_process';
import fs from 'node:fs';
import net from 'node:net';
import os from 'node:os';
import path from 'node:path';
import { fileURLToPath, pathToFileURL } from 'node:url';

const HERE = path.dirname(fileURLToPath(import.meta.url));
const REPO = path.resolve(HERE, '..', '..');
const PYTHON = process.env.PYTHON || 'python3';
const VIEWPORT = { width: 1440, height: 900 };

const GATE_SENTENCE = 'Pass the day-5 full mock interview';
const UNLOCK_TEXT = 'Opens a few days after lesson 01 is graded. Ask Claude then.';

const MILESTONES = [
  {
    id: 'M1',
    title: 'Study like the research says',
    goal: 'Explain storage vs retrieval strength without notes',
    estimate: 'Day 2',
    day: 'Day 2',
    status: 'active',
    steps: [
      { title: 'Lesson 01: retrieval beats rereading', done: true },
      { title: 'Probe: how you study now', done: false, current: true },
    ],
  },
  {
    id: 'M2',
    title: 'Teach it back',
    goal: 'Explain the idea to a friend without notes',
    estimate: 'Day 5',
    day: 'Day 5',
    status: 'locked',
    steps: [{ title: 'Recall check, a few days later', done: false }],
  },
  {
    id: 'M3',
    title: 'Go deeper',
    goal: 'Read one source and summarise it',
    estimate: 'Day 9',
    day: 'Day 9',
    status: 'locked',
    steps: [],
  },
];

const delay = (ms) => new Promise((resolve) => setTimeout(resolve, ms));

async function waitUntil(fn, timeout, interval, label) {
  const end = Date.now() + timeout;
  let last = null;
  while (Date.now() < end) {
    try {
      if (await fn()) return;
    } catch (error) {
      last = error;
    }
    await delay(interval);
  }
  throw new Error('timed out waiting for ' + label + (last ? ': ' + last.message : ''));
}

function base(port) {
  return 'http://127.0.0.1:' + port + '/';
}

function reasonOf(error) {
  const message = error && error.message ? error.message : String(error);
  return message.replace(/\s+/g, ' ').slice(0, 2000);
}

const FAKE_SOURCE = `
import { writeSync } from "node:fs";
const args = process.argv.slice(2);
const out = (value) => { writeSync(1, JSON.stringify(value) + "\\n"); process.exit(0); };
if (args.includes("--help") || args.includes("-h")) { writeSync(1, "Usage: claude [options]\\n"); process.exit(0); }
if (args.includes("--version")) { writeSync(1, "fake-claude 1.0.0\\n"); process.exit(0); }
out({ type: "result", subtype: "success", is_error: false, session_id: "e2e", structured_output: {} });
`;

function writeFakeClaude(dir) {
  fs.mkdirSync(dir, { recursive: true });
  const script = path.join(dir, 'fake-claude.mjs');
  const wrapper = path.join(dir, 'fake-claude.py');
  fs.writeFileSync(script, FAKE_SOURCE);
  fs.writeFileSync(
    wrapper,
    'import subprocess, sys\nsys.exit(subprocess.call([' +
      JSON.stringify(process.execPath) +
      ', ' +
      JSON.stringify(script) +
      '] + sys.argv[1:]))\n',
  );
  fs.chmodSync(script, 0o755);
  fs.chmodSync(wrapper, 0o755);
  return wrapper;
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

async function loadPlaywright() {
  const errors = [];
  for (const name of ['playwright-core', 'playwright']) {
    try {
      return await import(name);
    } catch (error) {
      errors.push(name + ': ' + error.message);
    }
  }
  const roots = [
    path.join(REPO, 'web', 'node_modules'),
    path.join(REPO, 'node_modules'),
    process.env.PLAYWRIGHT_NODE_MODULES,
  ].filter(Boolean);
  for (const root of roots) {
    for (const name of ['playwright-core', 'playwright']) {
      const entry = path.join(root, name, 'index.js');
      if (!fs.existsSync(entry)) continue;
      try {
        return await import(pathToFileURL(entry).href);
      } catch (error) {
        errors.push(entry + ': ' + error.message);
      }
    }
  }
  throw new Error('cannot load playwright-core or playwright. Tried: ' + errors.join(' | '));
}

function chromiumOf(module) {
  return module.chromium || (module.default && module.default.chromium);
}

function whichSync(name) {
  for (const dir of (process.env.PATH || '').split(path.delimiter)) {
    if (!dir) continue;
    const candidate = path.join(dir, name);
    if (fs.existsSync(candidate)) return candidate;
  }
  return null;
}

function findExecutableIn(dir, depth) {
  if (depth > 6) return null;
  let entries;
  try {
    entries = fs.readdirSync(dir, { withFileTypes: true });
  } catch {
    return null;
  }
  for (const entry of entries) {
    const full = path.join(dir, entry.name);
    if (entry.isDirectory()) {
      const found = findExecutableIn(full, depth + 1);
      if (found) return found;
    } else if (entry.isFile() && /^(Chromium|chrome|headless_shell)$/.test(entry.name)) {
      try {
        fs.accessSync(full, fs.constants.X_OK);
        return full;
      } catch {
        continue;
      }
    }
  }
  return null;
}

function findChromium() {
  const explicit = process.env.E2E_CHROMIUM || process.env.CHROMIUM_EXECUTABLE;
  if (explicit && fs.existsSync(explicit)) return explicit;
  const caches = [
    process.env.PLAYWRIGHT_BROWSERS_PATH,
    path.join(os.homedir(), 'Library', 'Caches', 'ms-playwright'),
    path.join(os.homedir(), '.cache', 'ms-playwright'),
  ].filter(Boolean);
  for (const cache of caches) {
    const found = findExecutableIn(cache, 0);
    if (found) return found;
  }
  const system = [
    '/Applications/Google Chrome.app/Contents/MacOS/Google Chrome',
    '/Applications/Chromium.app/Contents/MacOS/Chromium',
  ];
  for (const candidate of system) {
    if (fs.existsSync(candidate)) return candidate;
  }
  for (const name of ['google-chrome', 'google-chrome-stable', 'chromium', 'chromium-browser']) {
    const found = whichSync(name);
    if (found) return found;
  }
  throw new Error('no Chromium or Chrome executable found; set E2E_CHROMIUM to its path');
}

function freePort() {
  return new Promise((resolve, reject) => {
    const server = net.createServer();
    server.unref();
    server.on('error', reject);
    server.listen(0, '127.0.0.1', () => {
      const port = server.address().port;
      server.close(() => resolve(port));
    });
  });
}

function initVault(vault, port, env) {
  const result = spawnSync(
    PYTHON,
    ['edu4self', 'init', vault, '--name', 'Kim', '--port', String(port)],
    { cwd: REPO, env, encoding: 'utf8' },
  );
  if (result.status !== 0) {
    throw new Error('edu4self init failed: ' + (result.stderr || result.stdout));
  }
}

function prepareVault(vault) {
  const statePath = path.join(vault, '_system', 'state.json');
  const state = JSON.parse(fs.readFileSync(statePath, 'utf8'));
  const topic = state.topics[0];
  topic.gate = { level: 'AMBER', label: GATE_SENTENCE, why: 'The mock is graded on day 5.' };
  topic.milestones = MILESTONES;
  fs.writeFileSync(statePath, JSON.stringify(state, null, 1) + '\n');
}

async function startServer(vault, port, env) {
  const child = spawn(
    PYTHON,
    ['edu4self', 'serve', '--vault', vault, '--port', String(port)],
    { cwd: REPO, env, stdio: ['ignore', 'pipe', 'pipe'] },
  );
  let stdout = '';
  let stderr = '';
  child.stdout.on('data', (chunk) => {
    stdout = (stdout + chunk.toString()).slice(-4000);
  });
  child.stderr.on('data', (chunk) => {
    stderr = (stderr + chunk.toString()).slice(-4000);
  });
  const url = base(port);
  const end = Date.now() + 45000;
  while (Date.now() < end) {
    if (child.exitCode !== null) {
      throw new Error('edu4self serve exited with ' + child.exitCode + '\n' + (stderr || stdout));
    }
    try {
      const response = await fetch(url, { signal: AbortSignal.timeout(2000) });
      if (response.ok) return { child, port, url };
    } catch {
      void 0;
    }
    await delay(200);
  }
  try {
    child.kill('SIGKILL');
  } catch {
    void 0;
  }
  throw new Error('no 200 answer at ' + url + ' (is app/static built?)\n' + (stderr || stdout));
}

async function stopServer(server) {
  const { child } = server;
  if (child.exitCode !== null) return;
  child.kill('SIGTERM');
  try {
    await waitUntil(() => child.exitCode !== null, 5000, 100, 'server to stop');
  } catch {
    child.kill('SIGKILL');
  }
}

async function openTopics(page) {
  await page.getByTestId('nav-topics').click();
  await page.getByTestId('topics-view').waitFor({ state: 'visible', timeout: 20000 });
  await delay(300);
}

const blockOrder = (block, spec) => {
  const elements = Array.from(block.querySelectorAll('*'));
  const norm = (value) => (value || '').replace(/\s+/g, ' ').trim();
  const lastIndex = (text, caseInsensitive) => {
    let found = -1;
    elements.forEach((node, index) => {
      const value = norm(node.textContent);
      const haystack = caseInsensitive ? value.toLowerCase() : value;
      const needle = caseInsensitive ? text.toLowerCase() : text;
      if (haystack.includes(needle)) found = index;
    });
    return found;
  };
  const bar = block.querySelector('.progress-bar');
  return {
    title: lastIndex(spec.title, false),
    status: lastIndex(spec.status, true),
    day: lastIndex(spec.day, false),
    goal: lastIndex(spec.goal, false),
    chips: spec.chips.map((chip) => lastIndex(chip, false)),
    bar: bar ? elements.indexOf(bar) : -1,
  };
};

async function milestoneOrder(block, milestone) {
  return block.evaluate(blockOrder, {
    title: milestone.title,
    status: milestone.status,
    day: milestone.day,
    goal: milestone.goal,
    chips: milestone.steps.map((step) => step.title),
  });
}

async function checkBlockOrder(page) {
  await openTopics(page);
  const blocks = page.locator('[data-testid="milestone"]');
  assert.equal(await blocks.count(), MILESTONES.length, 'one data-testid="milestone" block per milestone');

  for (let index = 0; index < MILESTONES.length; index += 1) {
    const milestone = MILESTONES[index];
    const block = blocks.nth(index);
    assert.ok(
      (await block.innerText()).includes(milestone.title),
      'milestone ' + milestone.id + ' block holds its own title',
    );
    assert.equal(
      await block.locator('.progress-bar').count() > 0,
      milestone.steps.length > 0,
      'milestone ' + milestone.id + ' shows a bar only when it has tasks',
    );
    const order = await milestoneOrder(block, milestone);
    assert.notEqual(order.title, -1, 'title shown in ' + milestone.id);
    assert.notEqual(order.status, -1, 'status shown in ' + milestone.id);
    assert.notEqual(order.day, -1, 'day shown in ' + milestone.id);
    assert.notEqual(order.goal, -1, 'description shown in ' + milestone.id);
    assert.ok(order.title < order.status, 'title before status in ' + milestone.id);
    assert.ok(order.status < order.day, 'status before day in ' + milestone.id);
    assert.ok(order.day < order.goal, 'heading row before description in ' + milestone.id);
    for (const [chipIndex, step] of milestone.steps.entries()) {
      assert.notEqual(order.chips[chipIndex], -1, 'chip "' + step.title + '" inside ' + milestone.id);
      assert.ok(order.goal < order.chips[chipIndex], 'description before chips in ' + milestone.id);
      assert.ok(order.chips[chipIndex] < order.bar, 'chips before the progress bar in ' + milestone.id);
    }
  }

  const m2Text = await blocks.nth(1).innerText();
  for (const step of MILESTONES[0].steps) {
    assert.ok(!m2Text.includes(step.title), 'M1 chip "' + step.title + '" does not fall into M2');
  }
  const m3Bar = await blocks.nth(2).locator('.progress-bar').count();
  assert.equal(m3Bar, 0, 'the zero-task milestone has no bar');
}

async function checkEmptyMilestone(page) {
  await openTopics(page);
  const block = page.locator('[data-testid="milestone"]').nth(2);
  assert.ok(await block.count(), 'the zero-task milestone block is present');
  const text = await block.innerText();
  assert.ok(text.includes('Tasks not written yet'), 'zero-task milestone says "Tasks not written yet"');
  assert.equal(await block.locator('.progress-bar').count(), 0, 'zero-task milestone shows no bar');
  const muted = await page.evaluate(() => {
    const blockEl = document.querySelectorAll('[data-testid="milestone"]')[2];
    if (!blockEl) return null;
    const elements = Array.from(blockEl.querySelectorAll('*'));
    const target = elements
      .filter((node) => (node.textContent || '').replace(/\s+/g, ' ').trim() === 'Tasks not written yet')
      .pop();
    if (!target) return null;
    const sample = document.querySelector('[data-testid="topics-view"] .muted');
    return {
      classes: String(target.className || '').split(/\s+/),
      color: getComputedStyle(target).color,
      sampleColor: sample ? getComputedStyle(sample).color : null,
    };
  });
  assert.ok(muted, 'the "Tasks not written yet" text element exists');
  assert.ok(
    muted.classes.includes('muted') || (muted.sampleColor !== null && muted.color === muted.sampleColor),
    '"Tasks not written yet" renders in muted text',
  );
}

async function checkTaskRows(page) {
  await openTopics(page);
  const view = page.getByTestId('topics-view');
  const text = await view.innerText();
  assert.ok(text.includes('Retrieval beats rereading'), 'the lesson task row is on the page');
  assert.ok(!text.includes('how-learning-works/units/hlw-lesson-01.json'), 'task rows do not show the unit file path');
  assert.ok(!/\b[\w.-]+\/units\/[\w./-]+\.json\b/.test(text), 'task rows show no units file path');
  assert.ok(!/\.json\b/.test(text), 'task rows show no .json path');
  assert.ok(/\blesson\b/.test(text), 'the task row still shows its kind');
  assert.ok(text.includes('15 min'), 'the task row still shows its duration');
  const meta = await page.evaluate(() => {
    const viewEl = document.querySelector('[data-testid="topics-view"]');
    if (!viewEl) return null;
    const elements = Array.from(viewEl.querySelectorAll('*'));
    const match = elements
      .filter((node) => {
        const value = (node.textContent || '').replace(/\s+/g, ' ').trim();
        return /\blesson\b/.test(value) && value.includes('15 min');
      })
      .pop();
    return match ? (match.textContent || '').replace(/\s+/g, ' ').trim() : null;
  });
  assert.ok(meta, 'found the kind and duration line of the lesson task');
  assert.ok(!meta.includes('.json'), 'the kind and duration line carries no file path');
}

async function checkLockedReason(page) {
  await openTopics(page);
  const reason = page.getByTestId('task-locked-reason');
  assert.equal(await reason.count(), 1, 'exactly the locked task shows a locked reason');
  assert.equal((await reason.innerText()).trim(), UNLOCK_TEXT, 'the locked reason is the task unlock text');
  const info = await page.evaluate((data) => {
    const viewEl = document.querySelector('[data-testid="topics-view"]');
    const reasonEl = document.querySelector('[data-testid="task-locked-reason"]');
    if (!viewEl || !reasonEl) return null;
    const norm = (value) => (value || '').replace(/\s+/g, ' ').trim();
    let row = reasonEl;
    while (row && !norm(row.textContent).includes(data.title)) row = row.parentElement;
    if (!row) return null;
    const inRow = Array.from(row.querySelectorAll('*'));
    const reasonIndex = inRow.indexOf(reasonEl);
    let titleIndex = -1;
    inRow.forEach((node, index) => {
      if (norm(node.textContent).includes(data.title)) titleIndex = index;
    });
    const sample = viewEl.querySelector('.muted');
    return {
      hasTitle: norm(row.textContent).includes(data.title),
      titleBeforeReason: titleIndex !== -1 && titleIndex < reasonIndex,
      classes: String(reasonEl.className || '').split(/\s+/),
      color: getComputedStyle(reasonEl).color,
      sampleColor: sample ? getComputedStyle(sample).color : null,
    };
  }, { title: 'Storage vs retrieval strength, cold' });
  assert.ok(info, 'the locked reason sits in the locked task row');
  assert.ok(info.hasTitle, 'the locked task title is in the same row as its reason');
  assert.ok(info.titleBeforeReason, 'the locked reason sits under its title');
  assert.ok(
    info.classes.includes('muted') || (info.sampleColor !== null && info.color === info.sampleColor),
    'the locked reason renders in muted text',
  );
}

async function checkGate(page) {
  await openTopics(page);
  const view = page.getByTestId('topics-view');
  const text = await view.innerText();
  assert.ok(text.includes(GATE_SENTENCE), 'the gate goal sentence is shown');
  assert.ok(!/\b(RED|AMBER|GREEN)\b/.test(text), 'the gate shows no RED/AMBER/GREEN words');
  const dot = await page.evaluate((sentence) => {
    const viewEl = document.querySelector('[data-testid="topics-view"]');
    if (!viewEl) return { found: false, dot: false };
    const elements = Array.from(viewEl.querySelectorAll('*'));
    const labels = elements.filter((node) =>
      (node.textContent || '').replace(/\s+/g, ' ').trim().includes(sentence),
    );
    const target = labels[labels.length - 1];
    if (!target) return { found: false, dot: false };
    const labelRect = target.getBoundingClientRect();
    const found = elements.some((node) => {
      if (node === target) return false;
      if (node.classList.contains('topic-swatch')) return false;
      if ((node.textContent || '').trim() !== '') return false;
      const rect = node.getBoundingClientRect();
      if (rect.width <= 0 || rect.height <= 0 || rect.width > 24 || rect.height > 24) return false;
      const background = getComputedStyle(node).backgroundColor;
      if (!background || background === 'transparent' || background === 'rgba(0, 0, 0, 0)') return false;
      const labelMiddle = labelRect.top + labelRect.height / 2;
      const dotMiddle = rect.top + rect.height / 2;
      return Math.abs(labelMiddle - dotMiddle) <= 10;
    });
    return { found: true, dot: found };
  }, GATE_SENTENCE);
  assert.ok(dot.found, 'the gate sentence is rendered');
  assert.ok(dot.dot, 'a coloured dot sits on the same line as the gate goal sentence');
}

const TESTS = [
  ['W9.1 milestone blocks hold their own chips in order', checkBlockOrder],
  ['W9.2 zero-task milestone', checkEmptyMilestone],
  ['W9.3 task rows hide file paths', checkTaskRows],
  ['W9.4 locked task reason', checkLockedReason],
  ['W9.5 gate dot and goal sentence', checkGate],
];

async function main() {
  const root = fs.mkdtempSync(path.join(os.tmpdir(), 'edu4self-w9-'));
  let browser = null;
  let server = null;
  let setupError = null;
  try {
    const fake = writeFakeClaude(path.join(root, 'bin'));
    const env = buildEnv(root, fake);
    const playwright = await loadPlaywright();
    const chromium = chromiumOf(playwright);
    if (!chromium) throw new Error('the loaded playwright module exposes no chromium launcher');
    const executablePath = findChromium();
    console.log('chromium: ' + executablePath);
    browser = await chromium.launch({
      headless: true,
      executablePath,
      args: ['--no-sandbox', '--disable-dev-shm-usage'],
    });
    const vault = path.join(root, 'vault');
    const port = await freePort();
    initVault(vault, port, env);
    prepareVault(vault);
    server = await startServer(vault, port, env);
  } catch (error) {
    setupError = error;
  }

  let passed = 0;
  if (setupError) {
    for (const [name] of TESTS) console.log('FAIL ' + name + ': harness: ' + reasonOf(setupError));
  } else {
    for (const [name, run] of TESTS) {
      const context = await browser.newContext({ viewport: VIEWPORT });
      const page = await context.newPage();
      try {
        await page.goto(server.url, { waitUntil: 'load' });
        await delay(800);
        await run(page);
        passed += 1;
        console.log('PASS ' + name);
      } catch (error) {
        console.log('FAIL ' + name + ': ' + reasonOf(error));
      } finally {
        await context.close().catch(() => {});
      }
    }
  }

  if (browser) await browser.close().catch(() => {});
  if (server) await stopServer(server);
  fs.rmSync(root, { recursive: true, force: true });
  console.log(passed + '/' + TESTS.length + ' PASS');
  if (passed !== TESTS.length) process.exitCode = 1;
}

await main();
