import { spawn, spawnSync } from 'node:child_process';
import fs from 'node:fs';
import net from 'node:net';
import os from 'node:os';
import path from 'node:path';
import { fileURLToPath, pathToFileURL } from 'node:url';

const HERE = path.dirname(fileURLToPath(import.meta.url));
const REPO = path.resolve(HERE, '..', '..');
const PYTHON = process.env.PYTHON || 'python3';
const DEFAULT_LIMIT_MS = 300000;
const LAUNCH_TIMEOUT_MS = 30000;
const PROTOCOL_TIMEOUT_MS = 60000;
const CLOSE_TIMEOUT_MS = 4000;
const SERVER_STOP_MS = 3000;
const SERVER_KILL_MS = 1000;

const browsers = new Set();
const servers = new Set();

const delay = (ms) => new Promise((resolve) => setTimeout(resolve, ms));

function base(port) {
  return 'http://127.0.0.1:' + port + '/';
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

export async function launchBrowser(options = {}) {
  const playwright = await loadPlaywright();
  const chromium = chromiumOf(playwright);
  if (!chromium) throw new Error('the loaded playwright module exposes no chromium launcher');
  const executablePath = findChromium();
  console.log('chromium: ' + executablePath);
  const browser = await chromium.launch({
    headless: true,
    executablePath,
    timeout: LAUNCH_TIMEOUT_MS,
    protocolTimeout: PROTOCOL_TIMEOUT_MS,
    args: ['--no-sandbox', '--disable-dev-shm-usage'],
    ...options,
  });
  browsers.add(browser);
  return browser;
}

export function freePort() {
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

export function initVault(vault, port, env, options = {}) {
  const args = ['edu4self', 'init', vault];
  if (options.name) args.push('--name', options.name);
  args.push('--port', String(port));
  const result = spawnSync(PYTHON, args, {
    cwd: REPO,
    env,
    encoding: 'utf8',
  });
  if (result.status !== 0) {
    throw new Error('edu4self init failed: ' + (result.stderr || result.stdout));
  }
}

export async function openAnswerForm(page) {
  const form = page.getByTestId('step-produce');
  const isVisible = async () => (await form.count()) > 0 && form.first().isVisible().catch(() => false);
  if (await isVisible()) return form;
  const ready = page.getByTestId('legacy-ready-btn');
  const tryReady = async (timeout) => {
    try {
      await ready.first().waitFor({ state: 'visible', timeout });
      await ready.first().click();
      await form.first().waitFor({ state: 'visible', timeout: 8000 });
      return true;
    } catch {
      return false;
    }
  };
  if (await tryReady(3000)) return form;
  let targetTitle = null;
  try {
    const response = await page.request.get(new URL('api/state', page.url()).href);
    if (response.ok()) {
      const payload = await response.json();
      const progress = (payload.derived && payload.derived.progress && payload.derived.progress.topics) || {};
      const topics = (payload.state && payload.state.topics) || [];
      for (const topic of topics) {
        for (const task of topic.queue || []) {
          if (task.status !== 'todo' || task.held !== undefined) continue;
          const readiness = (progress[topic.id] && progress[topic.id].tasks && progress[topic.id].tasks[task.id]) || null;
          if (readiness === null || readiness.ready) {
            targetTitle = task.title;
            break;
          }
        }
        if (targetTitle !== null) break;
      }
    }
  } catch {
    targetTitle = null;
  }
  await page.getByTestId('nav-topics').click();
  await page.getByTestId('topics-view').waitFor({ state: 'visible', timeout: 20000 });
  if (targetTitle !== null) {
    const row = page.locator('.queue-item').filter({ hasText: targetTitle }).first();
    if ((await row.count()) > 0) {
      const button = row.getByRole('button', { name: /^(Start|Open)$/ }).first();
      if ((await button.count()) > 0) await button.click().catch(() => {});
    }
  } else {
    const start = page.locator('.queue-item button:not([disabled])').filter({ hasText: /^(Start|Open)$/ }).first();
    if ((await start.count()) > 0) await start.click().catch(() => {});
  }
  const session = page.getByTestId('nav-today');
  if ((await session.count()) > 0) await session.click().catch(() => {});
  await ready.first().waitFor({ state: 'visible', timeout: 20000 });
  await ready.first().click();
  await form.first().waitFor({ state: 'visible', timeout: 20000 });
  return form;
}

export async function startServer(vault, port, env) {
  const child = spawn(PYTHON, ['edu4self', 'serve', '--vault', vault, '--port', String(port)], {
    cwd: REPO,
    env,
    stdio: ['ignore', 'pipe', 'pipe'],
  });
  servers.add(child);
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
      servers.delete(child);
      throw new Error('edu4self serve exited with ' + child.exitCode + '\n' + (stderr || stdout));
    }
    try {
      const response = await fetch(url, { signal: AbortSignal.timeout(2000) });
      if (response.ok) return { child, port, url, output: () => stderr || stdout };
    } catch {
      void 0;
    }
    await delay(200);
  }
  servers.delete(child);
  try {
    child.kill('SIGKILL');
  } catch {
    void 0;
  }
  throw new Error('no 200 answer at ' + url + ' (is app/static built?)\n' + (stderr || stdout));
}

function waitForExit(child, ms) {
  if (child.exitCode !== null || child.signalCode !== null) return Promise.resolve(true);
  return new Promise((resolve) => {
    const done = () => {
      clearTimeout(timer);
      child.off('exit', done);
      child.off('error', done);
      resolve(true);
    };
    const timer = setTimeout(done, ms);
    child.once('exit', done);
    child.once('error', done);
  });
}

async function stopChild(child) {
  if (child.exitCode !== null || child.signalCode !== null) return;
  try {
    child.kill('SIGTERM');
  } catch {
    return;
  }
  if (await waitForExit(child, SERVER_STOP_MS)) return;
  try {
    child.kill('SIGKILL');
  } catch {
    return;
  }
  await waitForExit(child, SERVER_KILL_MS);
}

export async function stopServer(server) {
  if (!server) return;
  servers.delete(server.child);
  await stopChild(server.child);
}

async function cleanup() {
  const openBrowsers = [...browsers];
  browsers.clear();
  const startedServers = [...servers];
  servers.clear();
  await Promise.all(
    openBrowsers.map((browser) =>
      Promise.race([browser.close().catch(() => {}), delay(CLOSE_TIMEOUT_MS)]),
    ),
  );
  await Promise.all(startedServers.map((child) => stopChild(child)));
}

export async function run(main, options = {}) {
  const limitMs = options.limitMs === undefined ? DEFAULT_LIMIT_MS : options.limitMs;
  let timer = null;
  let timedOut = false;
  try {
    await Promise.race([
      Promise.resolve().then(main),
      new Promise((resolve, reject) => {
        timer = setTimeout(() => {
          timedOut = true;
          reject(new Error('timed out after ' + Math.round(limitMs / 1000) + ' s'));
        }, limitMs);
      }),
    ]);
  } catch (error) {
    console.log((error && error.message) || String(error));
    process.exitCode = 1;
  } finally {
    clearTimeout(timer);
    try {
      await cleanup();
    } catch (error) {
      console.log('cleanup failed: ' + ((error && error.message) || String(error)));
      process.exitCode = 1;
    }
  }
  if (timedOut) {
    process.exitCode = 1;
    process.stdout.write('', () => process.exit(1));
  }
}
