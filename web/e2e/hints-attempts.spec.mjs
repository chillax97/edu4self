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
const TASK_ID = 'hlw-probe-01';
const TASK_TITLE = 'How you study now';
const TOPIC_ID = 'how-learning-works';
const EXERCISE_REL = 'how-learning-works/exercises/w2-hints';
const EMPTY_TEXT = 'No runs yet. Run the checker in your terminal; results appear here.';
const HINTS = [
  { title: 'Recall from memory', body: 'Try **closing your notes** and writing what you remember.' },
  { title: 'Compare afterwards', body: 'Check your list against *the source* after ten minutes.' },
  { title: 'Repeat soon', body: 'Do it again in a few days.' },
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

function flat(value) {
  return String(value).replace(/\s+/g, ' ').trim();
}

const FAKE_SOURCE = `
import { writeSync } from "node:fs";
const args = process.argv.slice(2);
const out = (value) => { writeSync(1, JSON.stringify(value) + "\\n"); process.exit(0); };
if (args.includes("--help") || args.includes("-h")) { writeSync(1, "Usage: claude [options]\\n"); process.exit(0); }
if (args.includes("--version")) { writeSync(1, "fake-claude 1.0.0\\n"); process.exit(0); }
if (args[0] === "auth" && args[1] === "status") { out({ loggedIn: true }); }
out({ type: "result", subtype: "success", is_error: false, session_id: "e2e-w2", structured_output: {} });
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
  const prefix = process.env.PLAYWRIGHT_INSTALL_DIR || path.join(os.tmpdir(), 'edu4self-e2e-playwright');
  const installed = path.join(prefix, 'node_modules', 'playwright-core', 'index.js');
  if (!fs.existsSync(installed)) {
    const npm = whichSync('npm');
    if (npm) {
      console.log('installing playwright-core into ' + prefix);
      const result = spawnSync(
        npm,
        ['install', '--prefix', prefix, '--no-save', '--no-audit', '--no-fund', 'playwright-core'],
        { encoding: 'utf8', timeout: 180000 },
      );
      if (result.status !== 0) {
        errors.push('npm install playwright-core: ' + (result.stderr || result.stdout || 'failed'));
      }
    }
  }
  if (fs.existsSync(installed)) {
    try {
      return await import(pathToFileURL(installed).href);
    } catch (error) {
      errors.push(installed + ': ' + error.message);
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

function hintsMarkdown() {
  return '# Hints\n\n' + HINTS.map((hint) => '## ' + hint.title + '\n\n' + hint.body).join('\n\n') + '\n';
}

function seedState(vault) {
  const statePath = path.join(vault, '_system', 'state.json');
  const state = JSON.parse(fs.readFileSync(statePath, 'utf8'));
  const topic = (state.topics || []).find((item) => item.id === TOPIC_ID);
  assert.ok(topic, 'the example topic must exist in the fresh vault');
  const task = (topic.queue || []).find((item) => item.id === TASK_ID);
  assert.ok(task, 'the probe task must exist in the fresh vault');
  task.exercise = EXERCISE_REL;
  fs.writeFileSync(statePath, JSON.stringify(state, null, 1) + '\n');
}

function writeTrace(vault, name, record) {
  const dir = path.join(vault, EXERCISE_REL, 'trace');
  fs.mkdirSync(dir, { recursive: true });
  fs.writeFileSync(path.join(dir, name), JSON.stringify({ edu4self_trace: 1, ...record }, null, 1) + '\n');
}

function hintRecord(n, ts) {
  return { kind: 'hint', ts, hint: n, title: HINTS[n - 1].title };
}

function seedVault(vault, opened, runs) {
  seedState(vault);
  const dir = path.join(vault, EXERCISE_REL);
  fs.mkdirSync(dir, { recursive: true });
  fs.writeFileSync(path.join(dir, 'HINTS.md'), hintsMarkdown());
  for (const entry of opened) writeTrace(vault, entry.file, hintRecord(entry.n, entry.ts));
  for (const entry of runs) writeTrace(vault, entry.file, { kind: 'run', ts: entry.ts, exit: entry.exit });
}

const OPENED_ALL = [
  { n: 1, file: '2026-01-01T09-00-00.000-hint-1.json', ts: '2026-01-01T09:00:00+00:00' },
  { n: 2, file: '2026-01-01T11-00-00.000-hint-2.json', ts: '2026-01-01T11:00:00+00:00' },
  { n: 3, file: '2026-01-02T09-00-00.000-hint-3.json', ts: '2026-01-02T09:00:00+00:00' },
];

const ORDERED_RUNS = [
  { file: '2026-01-01T10-00-00.000-run.json', ts: '2026-01-01T10:00:00+00:00', exit: 1 },
  { file: '2026-01-02T10-00-00.000-run.json', ts: '2026-01-03T10:00:00+00:00', exit: 0 },
];

async function withSeededServer(root, env, name, opened, runs, fn) {
  const vault = path.join(root, name);
  const port = await freePort();
  initVault(vault, port, env);
  seedVault(vault, opened, runs);
  const server = await startServer(vault, port, env);
  try {
    return await fn({ vault, port, url: base(port) });
  } finally {
    await stopServer(server);
  }
}

async function withPage(browser, server, fn) {
  const context = await browser.newContext({ viewport: VIEWPORT });
  try {
    const page = await context.newPage();
    await page.goto(server.url, { waitUntil: 'load' });
    await delay(1000);
    return await fn(page, context);
  } finally {
    await context.close().catch(() => {});
  }
}

async function queueItem(page) {
  await page.getByTestId('nav-topics').click();
  await page.getByTestId('topics-view').waitFor({ state: 'visible', timeout: 20000 });
  const item = page.locator('.queue-item').filter({ hasText: TASK_TITLE }).first();
  await item.waitFor({ state: 'visible', timeout: 20000 });
  return item;
}

async function openProduce(page, url) {
  await page.goto(url, { waitUntil: 'load' });
  await delay(1000);
  const item = await queueItem(page);
  await item.getByRole('button', { name: /^Start$/ }).click();
  const ready = page.getByTestId('legacy-ready-btn');
  await ready.waitFor({ state: 'visible', timeout: 20000 });
  await ready.click();
  await page.getByTestId('step-produce').waitFor({ state: 'visible', timeout: 20000 });
  await page.getByRole('button', { name: /Open next hint/ }).waitFor({ state: 'visible', timeout: 20000 });
  await delay(500);
}

async function openPreview(page, url) {
  await page.goto(url, { waitUntil: 'load' });
  await delay(1000);
  const item = await queueItem(page);
  const toggle = item.getByRole('button', { name: /Hints & attempts/ });
  await toggle.waitFor({ state: 'visible', timeout: 20000 });
  await toggle.click();
}

function hintBodies(page) {
  return page.locator('[data-testid="hint"]');
}

async function hintNumbers(page) {
  return page.locator('[data-testid="hint"]').evaluateAll((elements) =>
    elements.map((element) => Number(element.getAttribute('data-n'))),
  );
}

async function assertHintOne(page) {
  const hint = page.locator('[data-testid="hint"][data-n="1"]');
  await hint.waitFor({ state: 'visible', timeout: 12000 });
  assert.equal(await hint.getAttribute('data-n'), '1', 'the first hint must carry data-n="1"');
  const hintText = flat(await hint.innerText());
  assert.ok(hintText.includes(HINTS[0].title), 'the hint must show its title; got ' + hintText);
  const body = hint.getByTestId('hint-body');
  assert.equal(await body.count(), 1, 'the opened hint must hold its body in data-testid="hint-body"');
  await body.waitFor({ state: 'visible', timeout: 12000 });
  const bodyText = flat(await body.innerText());
  assert.ok(
    bodyText.includes('Try closing your notes and writing what you remember.'),
    'the hint body text must render; got ' + bodyText,
  );
  const strong = body.locator('strong');
  assert.ok((await strong.count()) > 0, 'the hint body must be rendered as Markdown: expected a <strong>');
  assert.match(flat(await strong.first().innerText()), /closing your notes/);
  const hintBox = await hint.boundingBox();
  const bodyBox = await body.boundingBox();
  assert.ok(hintBox && bodyBox, 'the hint title and body must be laid out');
  assert.ok(bodyBox.y > hintBox.y, 'the body must sit under the title');
}

async function assertNewestRunFirst(page) {
  const passed = page.getByText('Passed a run').first();
  const failed = page.getByText('Run did not pass').first();
  await passed.waitFor({ state: 'visible', timeout: 12000 });
  await failed.waitFor({ state: 'visible', timeout: 12000 });
  const passedBox = await passed.boundingBox();
  const failedBox = await failed.boundingBox();
  assert.ok(passedBox && failedBox, 'the attempt events must be laid out');
  assert.ok(
    passedBox.y < failedBox.y,
    'attempt events must be newest first by ts (the Jan 3 pass above the Jan 1 fail); pass y ' +
      passedBox.y +
      ', fail y ' +
      failedBox.y,
  );
}

const CHECKS = [
  [
    'W2.1 opened hint shows its title and Markdown body',
    async (browser, root, env) => {
      await withSeededServer(
        root,
        env,
        'w2-item-1',
        [{ n: 1, file: '2026-01-01T09-00-00.000-hint-1.json', ts: '2026-01-01T09:00:00+00:00' }],
        [],
        async (server) => {
          await withPage(browser, server, async (page) => {
            await openProduce(page, server.url);
            await assertHintOne(page);
          });
        },
      );
    },
  ],
  [
    'W2.2 hints ascend by n and attempts are newest first by ts',
    async (browser, root, env) => {
      await withSeededServer(root, env, 'w2-item-2', OPENED_ALL, ORDERED_RUNS, async (server) => {
        await withPage(browser, server, async (page) => {
          await openProduce(page, server.url);
          await waitUntil(async () => (await hintBodies(page).count()) >= 3, 12000, 100, 'three hints');
          const numbers = await hintNumbers(page);
          assert.deepEqual(numbers, [1, 2, 3], 'hints must be listed by n ascending; got ' + JSON.stringify(numbers));
          await assertNewestRunFirst(page);
        });
      });
    },
  ],
  [
    'W2.3 empty panel shows the no-runs message, not an empty list',
    async (browser, root, env) => {
      await withSeededServer(root, env, 'w2-item-3', [], [], async (server) => {
        await withPage(browser, server, async (page) => {
          await openProduce(page, server.url);
          const empty = page.getByTestId('exercise-empty');
          await empty.waitFor({ state: 'visible', timeout: 12000 });
          assert.equal(flat(await empty.innerText()), EMPTY_TEXT, 'the empty panel must show the exact no-runs text');
          assert.equal(await hintBodies(page).count(), 0, 'no hint may be listed when none is opened');
          const emptyLists = await page.locator('ul.checklist').evaluateAll((lists) =>
            lists.filter((list) => list.querySelectorAll('li').length === 0).length,
          );
          assert.equal(emptyLists, 0, 'the panel must not render an empty list when there is nothing to show');
        });
      });
    },
  ],
  [
    'W2.4 ExercisePreview renders opened hints and attempts the same way',
    async (browser, root, env) => {
      await withSeededServer(root, env, 'w2-item-4', OPENED_ALL, ORDERED_RUNS, async (server) => {
        await withPage(browser, server, async (page) => {
          await openPreview(page, server.url);
          await waitUntil(async () => (await hintBodies(page).count()) >= 3, 12000, 100, 'three hints in the preview');
          const numbers = await hintNumbers(page);
          assert.deepEqual(numbers, [1, 2, 3], 'preview hints must be listed by n ascending; got ' + JSON.stringify(numbers));
          await assertHintOne(page);
          await assertNewestRunFirst(page);
        });
      });
    },
  ],
];

const TEST_NAMES = CHECKS.map(([name]) => name);

async function main() {
  const root = fs.mkdtempSync(path.join(os.tmpdir(), 'edu4self-hints-attempts-'));
  let browser = null;
  let env = null;
  let setupError = null;
  try {
    const fake = writeFakeClaude(path.join(root, 'bin'));
    env = buildEnv(root, fake);
    fs.mkdirSync(path.join(root, 'cfg'), { recursive: true });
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
    for (const name of TEST_NAMES) {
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
    await browser.close().catch(() => {});
    browser = null;
  }
  if (browser) await browser.close().catch(() => {});
  fs.rmSync(root, { recursive: true, force: true });
  console.log(passed + '/' + TEST_NAMES.length + ' PASS');
  if (passed !== TEST_NAMES.length) process.exitCode = 1;
}

await main();
