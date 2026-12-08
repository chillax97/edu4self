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
out({ type: "result", subtype: "success", is_error: false, session_id: "e2e", structured_output: null });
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

async function withPage(browser, server, route, fn) {
  const context = await browser.newContext({ viewport: VIEWPORT });
  try {
    const page = await context.newPage();
    await page.goto(route === undefined ? server.url : new URL(route, server.url).href, {
      waitUntil: 'load',
    });
    await delay(1000);
    return await fn(page, context);
  } finally {
    await context.close().catch(() => {});
  }
}

async function fetchState(server) {
  const response = await fetch(new URL('api/state', server.url), {
    signal: AbortSignal.timeout(5000),
  });
  assert.equal(response.status, 200, 'GET /api/state must return 200');
  return response.json();
}

function reorderVaultQueue(vault, firstTaskId) {
  const file = path.join(vault, '_system', 'state.json');
  const state = JSON.parse(fs.readFileSync(file, 'utf8'));
  for (const topic of state.topics || []) {
    if (!Array.isArray(topic.queue)) continue;
    const first = topic.queue.find((task) => task && task.id === firstTaskId);
    if (first === undefined) continue;
    const rest = topic.queue.filter((task) => task !== first);
    const lesson = rest.find((task) => task && task.id === 'hlw-lesson-01');
    const others = rest.filter((task) => task !== lesson);
    topic.queue = lesson === undefined ? [first, ...others] : [first, lesson, ...others];
  }
  fs.writeFileSync(file, JSON.stringify(state, null, 1) + '\n');
}

async function checkConfigErrorBanner(browser, root, env) {
  await withServer(root, env, 'vault-w11-config-error', async (server) => {
    fs.writeFileSync(path.join(server.vault, '_system', 'config.json'), '{ broken config ');
    const payload = await fetchState(server);
    const configError = payload && payload.server && payload.server.config_error;
    assert.ok(
      typeof configError === 'string' && configError.trim().length > 0,
      'GET /api/state must report a non-empty server.config_error for a broken config.json, got ' +
        JSON.stringify(configError),
    );
    const expected =
      'Your settings file has a problem: ' + configError + ". Using defaults until it's fixed.";
    await withPage(browser, server, undefined, async (page) => {
      const banner = page.getByTestId('config-error-banner');
      await banner.first().waitFor({ state: 'visible', timeout: 15000 });
      const text = ((await banner.first().textContent()) || '').replace(/\s+/g, ' ').trim();
      assert.equal(
        text,
        expected.replace(/\s+/g, ' ').trim(),
        'the config error banner must show the exact sentence naming the error',
      );
      const geometry = await page.evaluate(() => {
        const bar = document.querySelector('.topbar');
        const error = document.querySelector('[data-testid="config-error-banner"]');
        if (bar === null || error === null) return null;
        return {
          barBottom: bar.getBoundingClientRect().bottom,
          errorTop: error.getBoundingClientRect().top,
        };
      });
      assert.ok(geometry !== null, 'the config error banner and the top bar must both be mounted');
      assert.ok(
        geometry.errorTop >= geometry.barBottom - 1,
        'the config error banner must sit under the top bar; bar bottom ' +
          geometry.barBottom +
          ', banner top ' +
          geometry.errorTop,
      );
    });
  });
}

async function checkSubmitLink(browser, root, env) {
  await withServer(root, env, 'vault-w11-submit-link', async (server) => {
    reorderVaultQueue(server.vault, 'hlw-probe-01');
    await withPage(browser, server, undefined, async (page) => {
      assert.equal(
        await page.getByTestId('step-produce').count(),
        0,
        'precondition: the default task must be the probe, which is not on its answer step',
      );
      await page.goto('about:blank');
      await page.goto(server.url + '#submit=hlw-lesson-01', { waitUntil: 'load' });
      const produce = page.getByTestId('step-produce');
      await produce.first().waitFor({ state: 'visible', timeout: 20000 });
      const text = ((await produce.first().textContent()) || '').replace(/\s+/g, ' ');
      assert.match(
        text,
        /Retrieval beats rereading/,
        'the linked task must be selected: its answer step must show the lesson unit title',
      );
      assert.equal(
        await page.getByTestId('nav-session').getAttribute('aria-selected'),
        'true',
        'the submit link must open the Session tab',
      );
      assert.equal(
        await page.getByTestId('step-predict').count(),
        0,
        'the submit link must open the answer step, not the first step of the unit',
      );
      await waitUntil(
        async () =>
          (await page.evaluate(() => window.location.hash)).replace(/^#/, '') === '',
        10000,
        100,
        'the submit hash to clear',
      );
      assert.ok(
        await page.getByTestId('step-produce').first().isVisible(),
        'the answer step must stay open after the hash is cleared',
      );
    });
  });
}

function selectorUsesClass(selector, name) {
  return new RegExp('\\.' + name + '(?![A-Za-z0-9_-])').test(selector);
}

async function checkUnusedCssClasses(browser, root, env) {
  await withServer(root, env, 'vault-w11-css', async (server) => {
    await withPage(browser, server, undefined, async (page) => {
      const selectors = await page.evaluate(() => {
        const collected = [];
        const walk = (rules) => {
          for (const rule of Array.from(rules)) {
            if (typeof rule.selectorText === 'string') collected.push(rule.selectorText);
            if (rule.cssRules !== undefined && rule.cssRules !== null) walk(rule.cssRules);
          }
        };
        for (const sheet of Array.from(document.styleSheets)) {
          try {
            if (sheet.cssRules !== null) walk(sheet.cssRules);
          } catch {
            void 0;
          }
        }
        return collected;
      });
      assert.ok(selectors.length > 0, 'the page must expose at least one CSS rule to inspect');
      for (const name of ['avatar', 'btn-danger', 'icon-button']) {
        const found = selectors.filter((selector) => selectorUsesClass(selector, name));
        assert.equal(
          found.length,
          0,
          'the unused class .' + name + ' must be deleted; still declared in: ' + found.join(' | '),
        );
      }
      assert.ok(
        selectors.some((selector) => selectorUsesClass(selector, 'sr-only')),
        '.sr-only must be kept',
      );
    });
  });
}

const SKIPPED = [
  [
    'Item 3 deleteTraces / TracesResponse',
    'dead code removal in web/src/api.ts and web/src/types.ts has no learner- or API-visible behavior',
  ],
];

const TESTS = [
  ['Item 1 config error banner', checkConfigErrorBanner],
  ['Item 2 submit link', checkSubmitLink],
  ['Item 4 unused CSS classes', checkUnusedCssClasses],
];

async function main() {
  const root = fs.mkdtempSync(path.join(os.tmpdir(), 'edu4self-config-and-links-'));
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

  for (const [name, reason] of SKIPPED) console.log('SKIP ' + name + ': ' + reason);

  let passed = 0;
  let failed = 0;
  for (const [name, run] of TESTS) {
    if (setupError !== null) {
      failed += 1;
      console.log('FAIL ' + name + ': harness: ' + reasonOf(setupError));
      continue;
    }
    try {
      await run(browser, root, env);
      passed += 1;
      console.log('PASS ' + name);
    } catch (error) {
      failed += 1;
      console.log('FAIL ' + name + ': ' + reasonOf(error));
    }
  }

  if (browser !== null) await browser.close().catch(() => {});
  fs.rmSync(root, { recursive: true, force: true });
  console.log(passed + '/' + (passed + failed) + ' PASS');
  if (failed !== 0) process.exitCode = 1;
}

await main();
