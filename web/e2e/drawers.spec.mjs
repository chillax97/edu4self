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
const out = (value) => writeSync(1, JSON.stringify(value) + "\\n");
if (args.includes("--help") || args.includes("-h")) {
  writeSync(1, "Usage: claude [options]\\n\\nCommands:\\n  auth    Manage authentication\\n");
  process.exit(0);
}
if (args.includes("--version")) { writeSync(1, "fake-claude 1.0.0\\n"); process.exit(0); }
if (args[0] === "auth" && args[1] === "status") {
  writeSync(1, JSON.stringify({ loggedIn: true }) + "\\n");
  process.exit(0);
}
const streaming = args.includes("stream-json");
if (streaming) {
  const ms = Number(process.env.FAKE_AUTHOR_MS || "500");
  out({ type: "system", subtype: "init", session_id: "e2e-author" });
  out({ type: "assistant", session_id: "e2e-author", message: { content: [{ type: "text", text: "Working on it." }] } });
  setTimeout(() => {
    out({ type: "result", subtype: "success", is_error: false, session_id: "e2e-author", result: "done" });
    process.exit(0);
  }, ms);
} else {
  out({ type: "result", subtype: "success", is_error: false, session_id: "e2e", structured_output: {} });
  process.exit(0);
}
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

function buildEnv(root, claude, authorMs) {
  const cfg = path.join(root, 'cfg');
  fs.mkdirSync(cfg, { recursive: true });
  return {
    ...process.env,
    EDU4SELF_CLAUDE: claude,
    EDU4SELF_CODEX: path.join(root, 'missing-codex'),
    EDU4SELF_GEMINI: path.join(root, 'missing-gemini'),
    EDU4SELF_LLM_CONFIG: path.join(cfg, 'llm.json'),
    EDU4SELF_CONFIG_HOME: cfg,
    EDU4SELF_NO_UPDATE_CHECK: '1',
    FAKE_AUTHOR_MS: String(authorMs),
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

async function withPage(browser, server, options, fn) {
  const context = await browser.newContext(options);
  try {
    const page = await context.newPage();
    await page.goto(server.url, { waitUntil: 'load' });
    await delay(1000);
    return await fn(page, context);
  } finally {
    await context.close().catch(() => {});
  }
}

async function getConfig(page) {
  const response = await page.request.get(new URL('api/config', page.url()).href);
  assert.equal(response.status(), 200, 'GET /api/config must return 200');
  const payload = await response.json();
  return payload.config;
}

async function openDrawer(page, buttonId, drawerId) {
  await page.getByTestId(buttonId).click();
  const drawer = page.getByTestId(drawerId);
  await drawer.waitFor({ state: 'visible', timeout: 15000 });
  return drawer;
}

async function closeDrawer(page, drawerId) {
  await page.keyboard.press('Escape');
  await waitUntil(async () => (await page.getByTestId(drawerId).count()) === 0, 5000, 100, drawerId + ' to close');
}

async function authorPolling(browser, root, env) {
  await withServer(root, env, 'vault-w10-polling', async (server) => {
    await withPage(browser, server, { viewport: VIEWPORT }, async (page) => {
      const authorButton = page.getByTestId('author-btn');
      const busyNow = async () => {
        const text = ((await authorButton.textContent()) || '').trim();
        const busy = await authorButton.getAttribute('aria-busy');
        return busy === 'true' || /Authoring/.test(text);
      };
      const drawer = await openDrawer(page, 'author-btn', 'author-drawer');
      await drawer.locator('button.choice').filter({ hasText: 'Write next unit' }).click();
      await page.getByTestId('author-run').click();
      await waitUntil(busyNow, 10000, 100, 'the top bar to show the running author');
      await closeDrawer(page, 'author-drawer');
      assert.ok(
        await busyNow(),
        'the Author button must still show the run in progress just after the drawer closes',
      );
      await waitUntil(async () => {
        const text = ((await authorButton.textContent()) || '').trim();
        const busy = await authorButton.getAttribute('aria-busy');
        return text === 'Author' && busy !== 'true';
      }, 20000, 200, 'the Author button to return to normal after the run ends with the drawer closed');
      assert.notEqual(
        await authorButton.getAttribute('aria-busy'),
        'true',
        'the Author button must no longer be busy once the run has ended',
      );
      const reopened = await openDrawer(page, 'author-btn', 'author-drawer');
      await waitUntil(
        async () => /Done/.test((await reopened.getByTestId('author-events').textContent()) || ''),
        15000,
        100,
        'the author log to show the finished run after reopening',
      );
    });
  });
}

async function authorButtonStates(browser, root, env) {
  const runEnv = { ...env, FAKE_AUTHOR_MS: '20000' };
  await withServer(root, runEnv, 'vault-w10-buttons', async (server) => {
    await withPage(browser, server, { viewport: VIEWPORT }, async (page) => {
      const drawer = await openDrawer(page, 'author-btn', 'author-drawer');
      const stop = drawer.getByRole('button', { name: /^Stop/ });
      const reset = drawer.getByRole('button', { name: /^Reset/ });
      await waitUntil(async () => (await reset.isDisabled()) === false, 15000, 100, 'Reset to enable');

      await page.route('**/api/author/reset', async (route) => {
        await delay(1500);
        await route.continue();
      });
      await reset.click();
      await waitUntil(
        async () => /Resetting/.test((await reset.textContent()) || ''),
        1200,
        50,
        'Reset to read Resetting… while its request runs',
      );
      assert.equal(await reset.isDisabled(), true, 'Reset must be disabled while its request runs');
      await waitUntil(
        async () => /^Reset$/.test(((await reset.textContent()) || '').trim()) && (await reset.isDisabled()) === false,
        10000,
        100,
        'Reset to settle',
      );
      await page.unroute('**/api/author/reset');

      await drawer.locator('button.choice').filter({ hasText: 'Write next unit' }).click();
      await page.getByTestId('author-run').click();
      await waitUntil(async () => (await stop.isDisabled()) === false, 10000, 100, 'Stop to enable while a run is going');

      await page.route('**/api/author/stop', async (route) => {
        await delay(1500);
        await route.continue();
      });
      await stop.click();
      await waitUntil(
        async () => /Stopping/.test((await stop.textContent()) || ''),
        1200,
        50,
        'Stop to read Stopping… while its request runs',
      );
      assert.equal(await stop.isDisabled(), true, 'Stop must be disabled while its request runs');
      await waitUntil(
        async () => /^Stop$/.test(((await stop.textContent()) || '').trim()),
        15000,
        100,
        'Stop to settle',
      );
      await page.unroute('**/api/author/stop');
    });
  });

  const missing = path.join(root, 'bin', 'no-claude-here.py');
  const offEnv = { ...env, EDU4SELF_CLAUDE: missing };
  await withServer(root, offEnv, 'vault-w10-unavailable', async (server) => {
    await withPage(browser, server, { viewport: VIEWPORT }, async (page) => {
      const drawer = await openDrawer(page, 'author-btn', 'author-drawer');
      await waitUntil(
        async () => !((await drawer.textContent()) || '').includes('Checking the author'),
        15000,
        100,
        'the author status to load',
      );
      const pills = (await drawer.locator('.pill').allTextContents()).map((text) => text.trim());
      const status = pills.find((text) => /Not available/.test(text));
      assert.ok(status, 'the unavailable status pill must read "Not available", pills were ' + JSON.stringify(pills));
      assert.ok(
        !pills.some((text) => /^Ready$/.test(text)),
        'the status pill must never read "Ready" when the author is unavailable, pills were ' + JSON.stringify(pills),
      );
      assert.match(status, /missing|not found|install/i, 'the status pill must carry the problem text, got ' + JSON.stringify(status));
    });
  });
}

async function settingsResetConfirm(browser, root, env) {
  await withServer(root, env, 'vault-w10-reset', async (server) => {
    await withPage(browser, server, { viewport: VIEWPORT }, async (page) => {
      const drawer = await openDrawer(page, 'settings-btn', 'settings-drawer');
      await page.getByTestId('provider-select').waitFor({ state: 'visible', timeout: 20000 });
      const resetTrigger = drawer.getByRole('button', { name: 'Reset', exact: true });
      await waitUntil(async () => (await resetTrigger.isDisabled()) === false, 15000, 100, 'settings Reset to enable');
      assert.equal(await resetTrigger.count(), 1, 'exactly one Reset trigger before the confirm opens');
      const before = await getConfig(page);
      assert.equal(before.name, 'Kim', 'the fresh vault starts with the learner name Kim');

      await resetTrigger.click();
      const confirm = page.getByTestId('settings-reset-confirm');
      await confirm.waitFor({ state: 'visible', timeout: 5000 });
      const text = (((await confirm.textContent()) || '').replace(/\s+/g, ' ')).trim();
      assert.ok(
        text.includes('Reset every setting to its default? Your block kinds, goals and rest days will be lost.'),
        'the inline confirm must show the exact warning, got ' + JSON.stringify(text),
      );
      const confirmReset = confirm.getByRole('button', { name: 'Reset', exact: true });
      const confirmCancel = confirm.getByRole('button', { name: 'Cancel', exact: true });
      assert.equal(await confirmReset.count(), 1, 'the inline confirm must offer a Reset button');
      assert.equal(await confirmCancel.count(), 1, 'the inline confirm must offer a Cancel button');

      await confirmCancel.click();
      await waitUntil(
        async () => (await confirm.count()) === 0 || (await confirm.isVisible()) === false,
        5000,
        100,
        'the inline confirm to close on Cancel',
      );
      const afterCancel = await getConfig(page);
      assert.equal(afterCancel.name, before.name, 'Cancel must not change the settings');

      assert.equal(await resetTrigger.count(), 1, 'exactly one Reset trigger after Cancel closes the confirm');
      await resetTrigger.click();
      await confirm.waitFor({ state: 'visible', timeout: 5000 });
      await confirm.getByRole('button', { name: 'Reset', exact: true }).click();
      await waitUntil(async () => (await getConfig(page)).name === '', 10000, 100, 'the settings to return to their defaults');
    });
  });
}

async function providerCheckFailure(browser, root, env) {
  await withServer(root, env, 'vault-w10-providers', async (server) => {
    await withPage(browser, server, { viewport: VIEWPORT }, async (page) => {
      await page.route('**/api/providers', async (route) => {
        await route.fulfill({
          status: 500,
          contentType: 'application/json',
          body: JSON.stringify({ error: 'the provider probe exploded' }),
        });
      });
      const drawer = await openDrawer(page, 'settings-btn', 'settings-drawer');
      const expected = "Couldn't check the AI providers: the provider probe exploded";
      await waitUntil(
        async () => ((await drawer.textContent()) || '').includes(expected),
        15000,
        100,
        'the provider check failure message ' + JSON.stringify(expected),
      );
      const options = (await drawer.locator('option').allTextContents()).map((text) => text.trim());
      assert.equal(
        options.filter((text) => text.includes('·')).length,
        0,
        'a failed provider check must not render blank badges, options were ' + JSON.stringify(options),
      );
    });
  });
}

async function drawerBackdrops(browser, root, env) {
  await withServer(root, env, 'vault-w10-backdrops', async (server) => {
    await withPage(browser, server, { viewport: VIEWPORT }, async (page) => {
      for (const [buttonId, drawerId] of [
        ['settings-btn', 'settings-drawer'],
        ['author-btn', 'author-drawer'],
      ]) {
        await openDrawer(page, buttonId, drawerId);
        const backdrop = page.locator('.drawer-backdrop').first();
        await backdrop.waitFor({ state: 'visible', timeout: 10000 });
        const info = await backdrop.evaluate((element) => ({
          tag: element.tagName,
          role: element.getAttribute('role'),
          tabIndex: element.getAttribute('tabindex'),
          ariaLabel: element.getAttribute('aria-label'),
        }));
        const isButton = info.tag === 'BUTTON';
        const isRoleButton = info.role === 'button' && info.tabIndex !== null && Number(info.tabIndex) >= 0;
        assert.ok(
          isButton || isRoleButton,
          drawerId + ' backdrop must be a <button> or role=button with tabIndex, got ' + JSON.stringify(info),
        );
        assert.equal(info.ariaLabel, 'Close', drawerId + ' backdrop must have aria-label "Close", got ' + JSON.stringify(info.ariaLabel));
        await closeDrawer(page, drawerId);
      }
    });
  });
}

const TESTS = [
  ['W10-1 author polling survives a closed drawer', (browser, root, env) => authorPolling(browser, root, env)],
  ['W10-2 author Stop and Reset labels, unavailable pill', (browser, root, env) => authorButtonStates(browser, root, env)],
  ['W10-3 settings Reset inline confirm', (browser, root, env) => settingsResetConfirm(browser, root, env)],
  ['W10-4 provider check failure message', (browser, root, env) => providerCheckFailure(browser, root, env)],
  ['W10-5 drawer backdrops are close buttons', (browser, root, env) => drawerBackdrops(browser, root, env)],
];

async function main() {
  const root = fs.mkdtempSync(path.join(os.tmpdir(), 'edu4self-drawers-'));
  let browser = null;
  let env = null;
  let setupError = null;
  try {
    const fake = writeFakeClaude(path.join(root, 'bin'));
    env = buildEnv(root, fake, 3000);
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
    if (browser) await browser.close().catch(() => {});
    browser = null;
  }
  if (browser) await browser.close().catch(() => {});
  fs.rmSync(root, { recursive: true, force: true });
  console.log(passed + '/' + TESTS.length + ' PASS');
  if (passed !== TESTS.length) process.exitCode = 1;
}

await main();
