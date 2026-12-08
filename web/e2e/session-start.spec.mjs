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
const TOPIC = 'how-learning-works';
const TASK = 'hlw-probe-01';
const UNIT_TITLE = 'Retrieval beats rereading';
const REVIEW_IDS = ['hlw-r1', 'hlw-r2'];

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
out({ type: "result", subtype: "success", is_error: false, session_id: "e2e", structured_output: { title: "Checked", detail: "ok", questions: [], follow_up: null } });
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
  const roots = [path.join(REPO, 'web', 'node_modules'), path.join(REPO, 'node_modules')];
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

async function withVault(browser, root, env, name, seed, fn) {
  const vault = path.join(root, name);
  const port = await freePort();
  initVault(vault, port, env);
  seed(vault);
  const server = await startServer(vault, port, env);
  const context = await browser.newContext({ viewport: VIEWPORT });
  try {
    const page = await context.newPage();
    await page.goto(base(port), { waitUntil: 'load' });
    return await fn({ vault, page });
  } finally {
    await context.close().catch(() => {});
    await stopServer(server);
  }
}

function pad(value) {
  return String(value).padStart(2, '0');
}

function localDay(offset) {
  const date = new Date();
  date.setDate(date.getDate() + offset);
  return { year: date.getFullYear(), month: date.getMonth(), day: date.getDate() };
}

function localDate(offset) {
  const { year, month, day } = localDay(offset);
  return year + '-' + pad(month + 1) + '-' + pad(day);
}

function localNoon(offset) {
  const { year, month, day } = localDay(offset);
  return new Date(year, month, day, 12, 0, 0).toISOString();
}

function systemFile(vault, name) {
  return path.join(vault, '_system', name);
}

function editState(vault, mutate) {
  const file = systemFile(vault, 'state.json');
  const state = JSON.parse(fs.readFileSync(file, 'utf8'));
  mutate(state);
  fs.writeFileSync(file, JSON.stringify(state, null, 1) + '\n');
}

function writeBlocks(vault, blocks) {
  const lines = blocks.map((block) => JSON.stringify({
    ts: localNoon(block.offset),
    started: localNoon(block.offset),
    block: 'lessons',
    minutes: block.minutes,
  }) + '\n');
  fs.writeFileSync(systemFile(vault, 'blocks.jsonl'), lines.join(''));
}

function recallEntry(ids) {
  return {
    id: 'seed-recall-1',
    ts: new Date().toISOString(),
    topic: TOPIC,
    task: 'recall',
    kind: 'recall',
    title: 'Warm-up Recall',
    fields: {},
    note: '',
    honor: false,
    recall: ids,
  };
}

function appendInbox(vault, entry) {
  fs.appendFileSync(systemFile(vault, 'inbox.jsonl'), JSON.stringify(entry) + '\n');
}

function dueRecall(state) {
  for (const topic of state.topics || []) {
    for (const task of topic.queue || []) {
      if (task.id === TASK) task.status = 'done';
    }
  }
  state.recall = REVIEW_IDS.map((id, index) => ({
    id,
    q: index === 0
      ? 'How does retrieval strength differ from storage strength?'
      : 'Why does rereading feel like learning?',
    from: TASK,
    key: 'hlw-lesson-01#' + (index + 1),
    added: localDate(-10) + 'T09:00:00',
  }));
}

function seedDue(vault) {
  editState(vault, dueRecall);
  writeBlocks(vault, [{ offset: 0, minutes: 35 }]);
}

function seedPlain(vault) {
  void vault;
}

function seedAnswered(vault) {
  editState(vault, dueRecall);
  appendInbox(vault, recallEntry(REVIEW_IDS));
}

function seedComeback(vault) {
  editState(vault, dueRecall);
  writeBlocks(vault, [{ offset: -5, minutes: 25 }]);
}

async function waitForTestId(page, id) {
  const locator = page.getByTestId(id);
  await locator.first().waitFor({ state: 'visible', timeout: 20000 });
  return locator.first();
}

async function openSession(page) {
  await waitForTestId(page, 'session-topic');
  await waitForTestId(page, 'rail-recall');
}

async function tabSelected(page, id) {
  return (await page.getByTestId(id).getAttribute('aria-selected')) === 'true';
}

async function checkTodayLine(browser, root, env) {
  await withVault(browser, root, env, 'vault-s2a-today', seedDue, async ({ page }) => {
    await openSession(page);
    const line = await waitForTestId(page, 'today-line');
    const expected = '2 to review · ' + UNIT_TITLE + ' · 35 of 60 focus minutes today';
    const read = async () => ((await line.textContent()) || '').replace(/\s+/g, ' ').trim();
    await waitUntil(async () => (await read()) === expected, 20000, 100, 'the today line "' + expected + '"');
    assert.equal(await read(), expected);
  });
}

async function checkOpeningTabDue(browser, root, env) {
  await withVault(browser, root, env, 'vault-s2a-open-due', seedDue, async ({ page }) => {
    await openSession(page);
    await waitUntil(() => tabSelected(page, 'rail-recall'), 20000, 100, 'Warm-up Recall to be the open tab');
    assert.equal(await tabSelected(page, 'rail-unit'), false);
  });
}

async function checkOpeningTabQuiet(browser, root, env) {
  await withVault(browser, root, env, 'vault-s2a-open-quiet', seedPlain, async ({ page }) => {
    await openSession(page);
    await waitUntil(() => tabSelected(page, 'rail-unit'), 20000, 100, 'Active Unit to be the open tab');
    assert.equal(await tabSelected(page, 'rail-recall'), false);
    assert.equal(await page.locator('[data-testid="rail-recall"] .badge').count(), 0);
  });
}

async function checkManualTabWins(browser, root, env) {
  await withVault(browser, root, env, 'vault-s2a-manual', seedDue, async ({ vault, page }) => {
    await openSession(page);
    await waitUntil(() => tabSelected(page, 'rail-recall'), 20000, 100, 'Warm-up Recall to be the open tab');
    let refreshes = 0;
    page.on('response', (response) => {
      if (response.url().includes('/api/state')) refreshes += 1;
    });
    await page.getByTestId('rail-unit').click();
    await delay(200);
    assert.equal(await tabSelected(page, 'rail-unit'), true);
    const before = refreshes;
    appendInbox(vault, {
      id: 'seed-note-1',
      ts: new Date().toISOString(),
      topic: TOPIC,
      task: TASK,
      kind: 'note',
      title: '',
      fields: {},
      note: 'refresh',
      honor: false,
    });
    await waitUntil(() => refreshes > before, 10000, 100, 'a state refresh after the vault changed');
    await delay(500);
    assert.equal(await tabSelected(page, 'rail-unit'), true);
    assert.equal(await tabSelected(page, 'rail-recall'), false);
  });
}

async function checkRecallDone(browser, root, env) {
  await withVault(browser, root, env, 'vault-s2a-done', seedAnswered, async ({ page }) => {
    await openSession(page);
    const done = await waitForTestId(page, 'recall-done');
    assert.equal(((await done.textContent()) || '').trim(), 'Done for today');
    assert.equal(await page.locator('[data-testid="rail-recall"] [data-testid="recall-done"]').count(), 1);
    assert.equal(await page.locator('[data-testid="rail-recall"] .badge').count(), 0);
    const label = ((await page.getByTestId('rail-recall').textContent()) || '').replace(/\s+/g, ' ').trim();
    assert.ok(label.includes('Warm-up Recall'), 'the tab must keep its name, saw ' + label);
  });
}

async function checkComeback(browser, root, env) {
  await withVault(browser, root, env, 'vault-s2a-comeback', seedComeback, async ({ page }) => {
    await openSession(page);
    const note = await waitForTestId(page, 'recall-comeback');
    const text = ((await note.textContent()) || '').replace(/\s+/g, ' ').trim();
    assert.equal(text, 'Welcome back. You were away 5 days, so start with a few questions from memory.');
  });
}

const CHECKS = [
  ['S2a item 1 today line', checkTodayLine],
  ['S2a item 2 opens Warm-up Recall when due', checkOpeningTabDue],
  ['S2a item 2 opens Active Unit when nothing is due', checkOpeningTabQuiet],
  ['S2a item 2 manual tab wins after a refresh', checkManualTabWins],
  ['S2a item 3 recall done for today', checkRecallDone],
  ['S2a item 4 comeback sentence', checkComeback],
];

async function main() {
  const root = fs.mkdtempSync(path.join(os.tmpdir(), 'edu4self-session-start-'));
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
  if (setupError) {
    for (const [name] of CHECKS) {
      console.log('FAIL ' + name + ': harness: ' + reasonOf(setupError));
    }
  } else {
    for (const [name, run] of CHECKS) {
      try {
        await run(browser, root, env);
        passed += 1;
        console.log('PASS ' + name);
      } catch (error) {
        console.log('FAIL ' + name + ': ' + reasonOf(error));
      }
    }
    if (browser) await browser.close().catch(() => {});
    browser = null;
  }
  if (browser) await browser.close().catch(() => {});
  fs.rmSync(root, { recursive: true, force: true });
  console.log(passed + '/' + CHECKS.length + ' PASS');
  if (passed !== CHECKS.length) process.exitCode = 1;
}

await main();
