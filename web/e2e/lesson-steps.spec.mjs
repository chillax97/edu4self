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

const PREDICTION = 'I expect the second reading to help only a little.';
const REVEAL_SNIPPET = 'Most people expect a large gain';
const WORKED_STEPS = [
  'Name the feeling',
  'Separate the two strengths',
  'Replace review with retrieval',
  'Repeat the closed-book recall',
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
if (args[0] === "auth" && args[1] === "status") { out({ loggedIn: true }); }
out({ type: "result", subtype: "success", is_error: false, session_id: "e2e", structured_output: {} });
`;

function writeFakeClaude(dir) {
  fs.mkdirSync(dir, { recursive: true });
  const script = path.join(dir, 'fake-claude.mjs');
  const wrapper = path.join(dir, 'fake-claude.py');
  fs.writeFileSync(script, FAKE_SOURCE);
  fs.writeFileSync(wrapper, 'import subprocess, sys\nsys.exit(subprocess.call([' + JSON.stringify(process.execPath) + ', ' + JSON.stringify(script) + '] + sys.argv[1:]))\n');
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
  const result = spawnSync(PYTHON, ['edu4self', 'init', vault, '--name', 'Kim', '--port', String(port)], {
    cwd: REPO,
    env,
    encoding: 'utf8',
  });
  if (result.status !== 0) {
    throw new Error('edu4self init failed: ' + (result.stderr || result.stdout));
  }
}

async function startServer(vault, port, env) {
  const child = spawn(PYTHON, ['edu4self', 'serve', '--vault', vault, '--port', String(port)], {
    cwd: REPO,
    env,
    stdio: ['ignore', 'pipe', 'pipe'],
  });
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
      if (response.ok) return { child, port, output: () => stderr || stdout };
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

async function withServer(root, env, name, fn) {
  const vault = path.join(root, name);
  const port = await freePort();
  initVault(vault, port, env);
  const server = await startServer(vault, port, env);
  try {
    return await fn({ vault, port, url: base(port) });
  } finally {
    await stopServer(server);
  }
}

async function openUnit(page) {
  const predict = page.getByTestId('step-predict');
  try {
    await predict.waitFor({ state: 'visible', timeout: 8000 });
    return;
  } catch {
    void 0;
  }
  const rail = page.getByTestId('rail-unit');
  if (await rail.count()) {
    await rail.click().catch(() => {});
  }
  try {
    await predict.waitFor({ state: 'visible', timeout: 8000 });
    return;
  } catch {
    void 0;
  }
  await page.getByTestId('nav-topics').click().catch(() => {});
  await page.getByTestId('topics-view').waitFor({ state: 'visible', timeout: 20000 });
  const start = page.locator('[data-testid="topics-view"] button').filter({ hasText: /start|open|begin|continue/i }).first();
  if (await start.count()) {
    await start.click().catch(() => {});
  }
  const session = page.getByTestId('nav-session');
  if (await session.count()) {
    await session.click().catch(() => {});
  }
  await predict.waitFor({ state: 'visible', timeout: 20000 });
}

async function revealPrediction(page) {
  const input = page.getByTestId('predict-input');
  await input.waitFor({ state: 'visible', timeout: 15000 });
  await input.fill(PREDICTION);
  const reveal = page.getByTestId('predict-reveal');
  await waitUntil(() => reveal.isEnabled(), 10000, 100, 'predict reveal to enable');
  await reveal.click();
  await delay(400);
}

async function next(page) {
  const button = page.getByTestId('step-next');
  await button.waitFor({ state: 'visible', timeout: 15000 });
  await waitUntil(() => button.isEnabled(), 5000, 100, 'next button to enable');
  await button.click();
}

async function prev(page) {
  const button = page.getByTestId('step-prev');
  await button.waitFor({ state: 'visible', timeout: 15000 });
  await waitUntil(() => button.isEnabled(), 5000, 100, 'prev button to enable');
  await button.click();
}

async function gotoWorked(page) {
  await openUnit(page);
  await revealPrediction(page);
  await next(page);
  await page.getByTestId('step-explain').waitFor({ state: 'visible', timeout: 15000 });
  await next(page);
  await page.getByTestId('step-worked').waitFor({ state: 'visible', timeout: 15000 });
}

async function predictionState(page, typed) {
  return page.evaluate((prediction) => {
    const el = document.querySelector('[data-testid="predict-yours"]');
    const root = document.querySelector('[data-testid="step-predict"]');
    const otherEditable = root
      ? [...root.querySelectorAll('input,textarea')].filter((node) => !node.readOnly && !node.disabled && String(node.value || '').includes(prediction)).length
      : 0;
    if (!el) return { found: false, otherEditable };
    const style = window.getComputedStyle(el);
    const rect = el.getBoundingClientRect();
    const tag = el.tagName;
    let editable = false;
    if (tag === 'INPUT' || tag === 'TEXTAREA') editable = !el.readOnly && !el.disabled;
    else editable = el.isContentEditable === true;
    const innerEditable = [...el.querySelectorAll('input,textarea,[contenteditable="true"]')].filter((node) => {
      if (node.tagName === 'INPUT' || node.tagName === 'TEXTAREA') return !node.readOnly && !node.disabled;
      return node.isContentEditable === true;
    });
    return {
      found: true,
      text: el.value !== undefined && el.value !== null ? String(el.value) : String(el.textContent || ''),
      visible: rect.width > 0 && rect.height > 0 && style.display !== 'none' && style.visibility !== 'hidden' && Number(style.opacity) !== 0,
      editable,
      innerEditable: innerEditable.length,
      otherEditable,
      top: rect.top,
      bottom: rect.bottom,
    };
  }, typed);
}

async function labelState(page, label) {
  return page.evaluate((text) => {
    const root = document.querySelector('[data-testid="step-predict"]');
    if (!root) return { root: false };
    const matches = [...root.querySelectorAll('*')].filter((el) => String(el.textContent || '').trim() === text);
    const visible = (el) => {
      const rect = el.getBoundingClientRect();
      const style = window.getComputedStyle(el);
      return rect.width > 0 && rect.height > 0 && style.display !== 'none' && style.visibility !== 'hidden' && Number(style.opacity) !== 0;
    };
    const el = matches.find(visible) || matches[0] || null;
    if (!el) return { root: true, found: false };
    const rect = el.getBoundingClientRect();
    const predict = document.querySelector('[data-testid="predict-yours"]');
    const before = predict && el !== predict && (el.compareDocumentPosition(predict) & Node.DOCUMENT_POSITION_FOLLOWING) !== 0;
    return {
      root: true,
      found: true,
      visible: rect.width > 0 && rect.height > 0,
      top: rect.top,
      bottom: rect.bottom,
      beforePrediction: Boolean(before),
    };
  }, label);
}

async function revealState(page) {
  return page.evaluate((snippet) => {
    const root = document.querySelector('[data-testid="step-predict"]');
    const predict = document.querySelector('[data-testid="predict-yours"]');
    if (!root) return { root: false };
    const all = [...root.querySelectorAll('*')].filter((el) => String(el.textContent || '').includes(snippet));
    const leaves = all.filter((el) => !all.some((other) => other !== el && el.contains(other)));
    const shown = (el) => {
      const rect = el.getBoundingClientRect();
      const style = window.getComputedStyle(el);
      return rect.width > 0 && rect.height > 0 && style.display !== 'none' && style.visibility !== 'hidden' && Number(style.opacity) !== 0;
    };
    const el = leaves.find(shown) || leaves[0] || all[all.length - 1] || null;
    if (!el) return { root: true, found: false };
    const rect = el.getBoundingClientRect();
    const follows = predict ? (predict.compareDocumentPosition(el) & Node.DOCUMENT_POSITION_FOLLOWING) !== 0 : false;
    return {
      root: true,
      found: true,
      visible: shown(el),
      top: rect.top,
      afterPredictionInDom: follows,
    };
  }, REVEAL_SNIPPET);
}

async function workedState(page) {
  return page.evaluate((snippets) => {
    const root = document.querySelector('[data-testid="step-worked"]');
    if (!root) return { root: false, steps: [] };
    const visible = (el) => {
      const rect = el.getBoundingClientRect();
      const style = window.getComputedStyle(el);
      if (rect.width <= 0 || rect.height <= 0) return false;
      if (style.display === 'none' || style.visibility === 'hidden' || Number(style.opacity) === 0) return false;
      if (typeof el.checkVisibility === 'function') {
        return el.checkVisibility({ checkOpacity: true, checkVisibilityCSS: true });
      }
      return true;
    };
    const steps = snippets.map((snippet) => {
      const all = [...root.querySelectorAll('*')].filter((el) => String(el.textContent || '').includes(snippet));
      const leaves = all.filter((el) => !all.some((other) => other !== el && el.contains(other)));
      const el = leaves.find(visible) || leaves[0] || null;
      if (!el) return { present: false, visible: false, top: null, bottom: null };
      const rect = el.getBoundingClientRect();
      return { present: true, visible: visible(el), top: rect.top, bottom: rect.bottom };
    });
    return { root: true, steps, scrollY: window.scrollY };
  }, WORKED_STEPS);
}

async function visibleWorkedIndexes(page) {
  const state = await workedState(page);
  return state.steps.map((step, index) => (step.visible ? index : -1)).filter((index) => index >= 0);
}

function describeWorked(state) {
  return JSON.stringify(state.steps.map((step) => ({ present: step.present, visible: step.visible })));
}

async function checkPredictLabel(page) {
  const yours = await labelState(page, 'Your prediction');
  assert.ok(yours.root, 'the predict step must still be mounted after Reveal');
  assert.ok(yours.found, 'the prediction must be labelled "Your prediction"');
  assert.ok(yours.visible, 'the "Your prediction" label must be visible');

  const what = await labelState(page, 'What happens');
  assert.ok(what.found, 'the revealed text must be labelled "What happens"');
  assert.ok(what.visible, 'the "What happens" label must be visible');

  const prediction = await predictionState(page, PREDICTION);
  assert.ok(prediction.found, 'after Reveal the prediction must stay visible as data-testid="predict-yours"');
  assert.ok(prediction.visible, 'predict-yours must be visible after Reveal');
  assert.ok(prediction.text.includes(PREDICTION), 'predict-yours must show the typed prediction, got ' + JSON.stringify(prediction.text.slice(0, 200)));
  assert.equal(prediction.editable, false, 'predict-yours must be read-only');
  assert.equal(prediction.innerEditable, 0, 'predict-yours must contain no editable field');
  assert.equal(prediction.otherEditable, 0, 'the prediction must not stay editable elsewhere in the predict step');

  const reveal = await revealState(page);
  assert.ok(reveal.found, 'the revealed text must be visible after Reveal');
  assert.ok(reveal.visible, 'the revealed text must be visible');
  assert.ok(prediction.bottom <= reveal.top + 2, 'predict-yours must sit above the revealed text; prediction bottom ' + prediction.bottom + ' px, reveal top ' + reveal.top + ' px');
  assert.ok(yours.beforePrediction, 'the "Your prediction" label must come before the prediction text');
  assert.ok(what.top < reveal.top + 2, 'the "What happens" label must sit above the revealed text');

  return { prediction, reveal, yours, what };
}

async function checkPredictPersists(page) {
  await openUnit(page);
  await revealPrediction(page);
  const { prediction } = await checkPredictLabel(page);
  await next(page);
  await page.getByTestId('step-explain').waitFor({ state: 'visible', timeout: 15000 });
  await prev(page);
  await page.getByTestId('step-predict').waitFor({ state: 'visible', timeout: 15000 });
  await delay(400);
  const after = await checkPredictLabel(page);
  assert.equal(after.prediction.text.trim(), prediction.text.trim(), 'the prediction text must survive Next then Back');
  assert.ok(after.reveal.visible, 'the revealed text must survive Next then Back');
  assert.ok(Math.abs(after.prediction.top - prediction.top) <= 2 || after.prediction.bottom <= after.reveal.top + 2, 'the prediction must stay above the reveal after Next then Back');
}

async function checkWorkedSteps(page) {
  await gotoWorked(page);
  const first = await workedState(page);
  assert.ok(first.root, 'the worked step must be mounted');
  assert.deepEqual(
    await visibleWorkedIndexes(page),
    [0],
    'only the first numbered worked step must show at first; got ' + describeWorked(first),
  );

  assert.ok(first.steps[0].visible, 'the first worked step must be visible');

  const button = page.getByTestId('worked-next');
  await button.waitFor({ state: 'visible', timeout: 10000 });
  assert.equal((await button.textContent()).trim(), 'Show next step', 'the reveal button must read "Show next step"');

  const nextButton = page.getByTestId('step-next');
  await nextButton.waitFor({ state: 'visible', timeout: 10000 });
  assert.equal(await nextButton.isDisabled(), true, 'step-next must be disabled while worked steps remain hidden');

  for (let shown = 2; shown <= WORKED_STEPS.length; shown += 1) {
    await button.click();
    await waitUntil(async () => {
      const state = await workedState(page);
      return state.steps[shown - 1].visible;
    }, 5000, 50, 'worked step ' + shown + ' to appear');
    await delay(150);
    const state = await workedState(page);
    const visible = state.steps.map((step, index) => (step.visible ? index : -1)).filter((index) => index >= 0);
    const expected = Array.from({ length: shown }, (_, index) => index);
    assert.deepEqual(visible, expected, 'after ' + shown + ' shown the work must show steps ' + expected.join(',') + '; got ' + describeWorked(state));
    if (shown < WORKED_STEPS.length) {
      assert.equal(await nextButton.isDisabled(), true, 'step-next must stay disabled until every worked step is shown');
    }
  }

  const gone = await page.getByTestId('worked-next').count();
  if (gone > 0) {
    assert.equal(await page.getByTestId('worked-next').first().isVisible(), false, 'the "Show next step" button must disappear when every step is shown');
  }
  assert.equal(await nextButton.isEnabled(), true, 'step-next must be enabled once every worked step is shown');

  await prev(page);
  await page.getByTestId('step-explain').waitFor({ state: 'visible', timeout: 15000 });
  await next(page);
  await page.getByTestId('step-worked').waitFor({ state: 'visible', timeout: 15000 });
  await delay(300);
  const back = await workedState(page);
  const allVisible = back.steps.every((step) => step.visible);
  assert.ok(allVisible, 'going Back then forward must keep every shown worked step; got ' + describeWorked(back));
  const again = await page.getByTestId('worked-next').count();
  if (again > 0) {
    assert.equal(await page.getByTestId('worked-next').first().isVisible(), false, 'the reveal button must stay gone when returning forward');
  }
}

async function checkWorkedLayout(page) {
  await gotoWorked(page);
  const button = page.getByTestId('worked-next');
  await button.waitFor({ state: 'visible', timeout: 10000 });
  await button.scrollIntoViewIfNeeded();
  await delay(300);
  const before = await workedState(page);
  assert.ok(before.steps[0].visible, 'the first worked step must be visible before revealing the next one');
  assert.equal(before.steps[1].visible, false, 'the second worked step must be hidden before the click');

  await button.click();
  await waitUntil(async () => (await workedState(page)).steps[1].visible, 5000, 50, 'second worked step to appear');
  await delay(400);
  const after = await workedState(page);

  assert.ok(Math.abs(after.scrollY - before.scrollY) <= 1, 'revealing a worked step must not scroll the page; before ' + before.scrollY + ' px, after ' + after.scrollY + ' px');
  assert.ok(Math.abs(after.steps[0].top - before.steps[0].top) <= 1, 'the earlier step must not move; before ' + before.steps[0].top + ' px, after ' + after.steps[0].top + ' px');
  assert.ok(after.steps[1].top >= before.steps[0].bottom - 1, 'the new step must appear below the previous one; previous bottom ' + before.steps[0].bottom + ' px, new top ' + after.steps[1].top + ' px');
}

const CHECKS = [
  ['S6.1 prediction stays above the reveal, labelled, through Next and Back', checkPredictPersists],
  ['S6.2 worked steps reveal one at a time, button disappears, Next gated', checkWorkedSteps],
  ['S6.3 a revealed step appears below without scrolling the page', checkWorkedLayout],
];

async function main() {
  const root = fs.mkdtempSync(path.join(os.tmpdir(), 'edu4self-lesson-steps-'));
  let browser = null;
  let env = null;
  let setupError = null;
  try {
    const fake = writeFakeClaude(path.join(root, 'bin'));
    env = buildEnv(root, fake);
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
      await withServer(root, env, 'vault-' + CHECKS.findIndex((entry) => entry[0] === name), async (server) => {
        const context = await browser.newContext({ viewport: VIEWPORT });
        try {
          const page = await context.newPage();
          page.on('pageerror', (error) => console.log('pageerror: ' + reasonOf(error)));
          await page.goto(server.url, { waitUntil: 'load' });
          await delay(1000);
          await check(page);
        } finally {
          await context.close().catch(() => {});
        }
      });
      passed += 1;
      console.log('PASS ' + name);
    } catch (error) {
      console.log('FAIL ' + name + ': ' + reasonOf(error));
    }
  }

  if (browser) await browser.close().catch(() => {});
  fs.rmSync(root, { recursive: true, force: true });
  console.log(passed + '/' + CHECKS.length + ' PASS');
  if (passed !== CHECKS.length) process.exitCode = 1;
}

await main();
