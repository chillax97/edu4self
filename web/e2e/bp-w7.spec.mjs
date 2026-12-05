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
const TIMER_KEY = 'edu.v2.timer';

const FAKE_SOURCE = `
import { writeSync } from "node:fs";
const args = process.argv.slice(2);
const out = (value) => { writeSync(1, JSON.stringify(value) + "\\n"); process.exit(0); };
if (args.includes("--help") || args.includes("-h")) { writeSync(1, "Usage: claude [options]\\n"); process.exit(0); }
if (args.includes("--version")) { writeSync(1, "fake-claude 1.0.0\\n"); process.exit(0); }
if (args[0] === "auth" && args[1] === "status") { out({ loggedIn: true }); }
out({ type: "result", subtype: "success", is_error: false, session_id: "e2e", structured_output: {} });
`;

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

function normalize(text) {
  return (text || '').replace(/\s+/g, ' ').trim();
}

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

async function withServer(root, env, name, seedLines, fn) {
  const vault = path.join(root, name);
  const port = await freePort();
  initVault(vault, port, env);
  if (seedLines.length > 0) {
    fs.writeFileSync(path.join(vault, '_system', 'blocks.jsonl'), seedLines.join('\n') + '\n');
  }
  const server = await startServer(vault, port, env);
  try {
    return await fn({ vault, port, url: base(port) });
  } finally {
    await stopServer(server);
  }
}

async function withPage(browser, server, options, configure, fn) {
  const context = await browser.newContext(options);
  try {
    if (configure) await configure(context);
    const page = await context.newPage();
    await page.goto(server.url, { waitUntil: 'load' });
    await delay(1000);
    return await fn(page, context);
  } finally {
    await context.close().catch(() => {});
  }
}

let seedCounter = 0;

function localDay(offset) {
  const now = new Date();
  const date = new Date(now.getFullYear(), now.getMonth(), now.getDate() + offset);
  const year = date.getFullYear();
  const month = String(date.getMonth() + 1).padStart(2, '0');
  const day = String(date.getDate()).padStart(2, '0');
  return year + '-' + month + '-' + day;
}

function blockEntry(day, minutes, kind) {
  seedCounter += 1;
  return JSON.stringify({
    id: 'seed-' + seedCounter,
    ts: day + 'T09:00:00Z',
    started: day + 'T09:00:00Z',
    block: kind || 'lessons',
    minutes,
  });
}

function installTimerZero(context, offsetMs) {
  const startedAt = Date.now() - offsetMs;
  return context.addInitScript((snapshot) => {
    try {
      window.localStorage.setItem('edu.v2.timer', JSON.stringify(snapshot));
    } catch {
      void 0;
    }
  }, {
    blockStartedAt: startedAt,
    startedAt,
    minutes: 25,
    elapsedMs: 0,
    paused: false,
    kind: 'lessons',
    task: null,
    waterDrunk: 0,
  });
}

function installAudioSpy(context) {
  return context.addInitScript(() => {
    window.__audioCalls = 0;
    const OriginalAudio = window.Audio;
    if (typeof OriginalAudio === 'function') {
      window.Audio = function (...args) {
        window.__audioCalls += 1;
        return new OriginalAudio(...args);
      };
    }
    const OriginalContext = window.AudioContext || window.webkitAudioContext;
    if (typeof OriginalContext === 'function') {
      const spy = function (...args) {
        window.__audioCalls += 1;
        return new OriginalContext(...args);
      };
      if (window.AudioContext) window.AudioContext = spy;
      if (window.webkitAudioContext) window.webkitAudioContext = spy;
    }
  });
}

async function streakPillZero(browser, root, env) {
  await withServer(root, env, 'w7-streak-zero', [], async (server) => {
    await withPage(browser, server, { viewport: VIEWPORT }, null, async (page) => {
      const pill = page.getByTestId('streak-pill');
      await pill.waitFor({ state: 'visible', timeout: 20000 });
      const text = normalize(await pill.textContent());
      assert.equal(text, '🔥 best 0', 'streak pill with no blocks must read the zero form, got ' + JSON.stringify(text));
      assert.equal(text.includes('🏆'), false, 'streak pill must not show a bare trophy number, got ' + JSON.stringify(text));
    });
  });
}

async function streakPillRun(browser, root, env) {
  const days = [-20, -19, -18, -17, -2, -1, 0].map((offset) => localDay(offset));
  const lines = days.map((day) => blockEntry(day, 30));
  await withServer(root, env, 'w7-streak-run', lines, async (server) => {
    await withPage(browser, server, { viewport: VIEWPORT }, null, async (page) => {
      const pill = page.getByTestId('streak-pill');
      await pill.waitFor({ state: 'visible', timeout: 20000 });
      await waitUntil(async () => normalize(await pill.textContent()).includes('best 4'), 10000, 100, 'streak pill best 4');
      const text = normalize(await pill.textContent());
      assert.equal(text, '🔥 3-day streak · best 4', 'streak pill must show the current run and the best run, got ' + JSON.stringify(text));
    });
  });
}

async function waterToast(browser, root, env) {
  await withServer(root, env, 'w7-water', [], async (server) => {
    await withPage(
      browser,
      server,
      { viewport: VIEWPORT },
      async (context) => {
        await installAudioSpy(context);
        await installTimerZero(context, 15 * 60 * 1000 - 5000);
      },
      async (page) => {
        const button = page.getByTestId('focus-timer-btn');
        await button.waitFor({ state: 'visible', timeout: 20000 });
        assert.equal(await button.getAttribute('data-running'), 'true', 'the seeded timer must be running');
        assert.equal(await page.getByTestId('focus-popover').count(), 0, 'the popover must start closed');
        const toast = page.getByTestId('water-toast');
        await toast.waitFor({ state: 'visible', timeout: 20000 });
        const text = normalize(await toast.textContent());
        assert.equal(text, 'Water break: drink a glass.', 'water toast text, got ' + JSON.stringify(text));
        assert.equal(await page.getByTestId('focus-popover').count(), 0, 'the water toast must be visible with the popover closed');
        const audio = await page.evaluate(() => ({
          calls: window.__audioCalls || 0,
          elements: document.querySelectorAll('audio').length,
        }));
        assert.equal(audio.calls, 0, 'the water reminder must not play a sound, audio calls: ' + audio.calls);
        assert.equal(audio.elements, 0, 'the water reminder must not add an audio element');
        const gap = await page.evaluate(() => {
          const toastEl = document.querySelector('[data-testid="water-toast"]');
          const buttonEl = document.querySelector('[data-testid="focus-timer-btn"]');
          if (toastEl === null || buttonEl === null) return 10000;
          const a = toastEl.getBoundingClientRect();
          const b = buttonEl.getBoundingClientRect();
          const dx = Math.max(0, Math.max(a.left - b.right, b.left - a.right));
          const dy = Math.max(0, Math.max(a.top - b.bottom, b.top - a.bottom));
          return Math.round(Math.hypot(dx, dy));
        });
        assert.ok(gap <= 320, 'the water toast must sit near the Focus button, gap ' + gap + ' px');
        await toast.click();
        await waitUntil(async () => {
          const current = page.getByTestId('water-toast');
          if ((await current.count()) === 0) return true;
          return !(await current.first().isVisible());
        }, 5000, 100, 'water toast to close after a click');
      },
    );

    await withPage(
      browser,
      server,
      { viewport: VIEWPORT },
      async (context) => {
        await installTimerZero(context, 15 * 60 * 1000 - 2000);
      },
      async (page) => {
        const toast = page.getByTestId('water-toast');
        await toast.waitFor({ state: 'visible', timeout: 20000 });
        await waitUntil(async () => {
          const current = page.getByTestId('water-toast');
          if ((await current.count()) === 0) return true;
          return !(await current.first().isVisible());
        }, 24000, 200, 'water toast to close on its own after 20 s');
      },
    );
  });
}

async function blockToast(browser, root, env) {
  await withServer(root, env, 'w7-block-toast', [], async (server) => {
    await withPage(browser, server, { viewport: VIEWPORT }, null, async (page) => {
      await page.getByTestId('focus-timer-btn').click();
      await page.getByTestId('focus-popover').waitFor({ state: 'visible', timeout: 15000 });
      await page.getByTestId('focus-start').click();
      const finish = page.getByTestId('focus-finish');
      await finish.waitFor({ state: 'visible', timeout: 15000 });
      await finish.click();
      const toast = page.getByTestId('block-toast');
      await toast.waitFor({ state: 'visible', timeout: 20000 });
      const text = normalize(await toast.textContent());
      assert.match(text, /^Block saved: 1 min of (Lessons|lessons)\.$/, 'block toast text, got ' + JSON.stringify(text));
      assert.equal(text.includes('New:'), false, 'a save with no new keepsake must not add a New line, got ' + JSON.stringify(text));
    });
  });

  const seeded = [blockEntry(localDay(-100), 240), blockEntry(localDay(-100), 240), blockEntry(localDay(-100), 119)];
  await withServer(root, env, 'w7-block-toast-new', seeded, async (server) => {
    await withPage(browser, server, { viewport: VIEWPORT }, null, async (page) => {
      await page.getByTestId('focus-timer-btn').click();
      await page.getByTestId('focus-popover').waitFor({ state: 'visible', timeout: 15000 });
      await page.getByTestId('focus-start').click();
      const finish = page.getByTestId('focus-finish');
      await finish.waitFor({ state: 'visible', timeout: 15000 });
      const [response] = await Promise.all([
        page.waitForResponse((candidate) => candidate.url().includes('/api/blocks') && candidate.request().method() === 'POST', { timeout: 20000 }),
        finish.click(),
      ]);
      const payload = await response.json();
      assert.ok(
        Array.isArray(payload.keepsakes) && payload.keepsakes.includes('die-1'),
        'saving the 600th focus minute must return the first die keepsake, got ' + JSON.stringify(payload),
      );
      const toast = page.getByTestId('block-toast');
      await toast.waitFor({ state: 'visible', timeout: 20000 });
      const text = normalize(await toast.textContent());
      assert.match(
        text,
        /^Block saved: 1 min of (Lessons|lessons)\. New: .*die/i,
        'block toast must add the new keepsake name, got ' + JSON.stringify(text),
      );
    });
  });
}

async function emptyKinds(browser, root, env) {
  await withServer(root, env, 'w7-empty-kinds', [], async (server) => {
    const context = await browser.newContext({ viewport: VIEWPORT });
    try {
      await context.route('**/api/state', async (route) => {
        const response = await route.fetch();
        const body = await response.json();
        body.config.blocks.kinds = [];
        await route.fulfill({
          status: response.status(),
          contentType: 'application/json',
          body: JSON.stringify(body),
        });
      });
      const page = await context.newPage();
      await page.goto(server.url, { waitUntil: 'load' });
      await delay(1000);
      await page.getByTestId('focus-timer-btn').click();
      const popover = page.getByTestId('focus-popover');
      await popover.waitFor({ state: 'visible', timeout: 15000 });
      const message = popover.getByText('Add a block kind in Settings to start.', { exact: true });
      await message.first().waitFor({ state: 'visible', timeout: 10000 });
      assert.equal(await message.first().isVisible(), true, 'the empty-kinds message must be visible');
      const starts = popover.getByTestId('focus-start');
      const startShown = (await starts.count()) > 0 && (await starts.first().isVisible());
      assert.equal(startShown, false, 'Start must be hidden when no block kinds are configured');
    } finally {
      await context.close().catch(() => {});
    }
  });
}

async function dieLabel(browser, root, env) {
  const seeded = [];
  for (let index = 0; index < 18; index += 1) seeded.push(blockEntry(localDay(-30), 240));
  seeded.push(blockEntry(localDay(-30), 55));
  await withServer(root, env, 'w7-die-label', seeded, async (server) => {
    await withPage(browser, server, { viewport: VIEWPORT }, null, async (page) => {
      await page.getByTestId('focus-timer-btn').click();
      const card = page.getByTestId('today-card');
      await card.waitFor({ state: 'visible', timeout: 15000 });
      const label = page.getByTestId('die-label');
      await label.waitFor({ state: 'visible', timeout: 10000 });
      const text = normalize(await label.textContent());
      assert.equal(text, 'Die 8: 7 of 24 tiles', 'today die label, got ' + JSON.stringify(text));
      const explainer = card.getByText('One tile per 25 focus minutes. Fill 24 to win the die.', { exact: true });
      await explainer.first().waitFor({ state: 'visible', timeout: 10000 });
      const labelBox = await label.boundingBox();
      const explainerBox = await explainer.first().boundingBox();
      assert.ok(labelBox !== null, 'the die label must have a box');
      assert.ok(explainerBox !== null, 'the die explainer must have a box');
      assert.ok(
        explainerBox.y >= labelBox.y + labelBox.height - 2,
        'the die explainer must sit under the label, label ' + JSON.stringify(labelBox) + ' explainer ' + JSON.stringify(explainerBox),
      );
    });
  });
}

const TESTS = [
  ['1 streak pill zero', streakPillZero],
  ['1 streak pill run', streakPillRun],
  ['2 water toast', waterToast],
  ['3 block saved toast', blockToast],
  ['4 empty kinds popover', emptyKinds],
  ['5 today die label', dieLabel],
];

async function main() {
  const root = fs.mkdtempSync(path.join(os.tmpdir(), 'edu4self-bp-w7-'));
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
    for (const [name] of TESTS) {
      console.log('FAIL ' + name + ': harness: ' + reasonOf(setupError));
    }
  } else {
    for (const [name, run] of TESTS) {
      try {
        await run(browser, root, env);
        passed += 1;
        console.log('PASS ' + name);
      } catch (error) {
        console.log('FAIL ' + name + ': ' + reasonOf(error));
      }
    }
  }
  if (browser) await browser.close().catch(() => {});
  fs.rmSync(root, { recursive: true, force: true });
  console.log(passed + '/' + TESTS.length + ' PASS');
  if (passed !== TESTS.length) process.exitCode = 1;
}

await main();
