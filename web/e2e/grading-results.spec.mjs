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

const ANSWERS = [
  'Retrieval strength is how easily an idea comes to mind right now. Storage strength is how deeply it is learned and how well it lasts.',
  'Rereading raises retrieval strength, so the page feels familiar and easy, but it barely moves storage strength.',
  'I will close my notes and write down what I remember before checking, twice this week.',
];

const MISSING = [
  'You named the two kinds of strength but not what each one measures.',
  'You did not say which strength rereading raises.',
  'Your answer was too vague to judge storage strength.',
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
if (args.includes("--help") || args.includes("-h")) {
  writeSync(1, "Usage: claude [options]\\n\\nCommands:\\n  auth    Manage authentication\\n");
  process.exit(0);
}
if (args[0] === "auth" && args[1] === "status") { out({ loggedIn: true }); }
const structured = {
  title: "Not yet.",
  detail: "Some required points were missing.",
  follow_up: null,
  questions: [
    {
      n: 1,
      points: { "1b": false, "1a": false },
      errors: [],
      unsure: false,
      missing: {
        "1b": ${JSON.stringify(MISSING[1])},
        "1a": ${JSON.stringify(MISSING[0])}
      }
    },
    {
      n: 2,
      points: { "2a": false, "2b": true },
      errors: [],
      unsure: true,
      missing: { "2a": ${JSON.stringify(MISSING[2])} }
    },
    {
      n: 3,
      points: { "3a": true, "3b": true },
      errors: [],
      unsure: false,
      missing: { "3a": "This point was met, so this line must not show." }
    }
  ]
};
out({
  type: "result",
  subtype: "success",
  is_error: false,
  session_id: "grading-results-e2e",
  modelUsage: { "fake-model": {} },
  structured_output: structured
});
`;

function writeFakeClaude(dir) {
  fs.mkdirSync(dir, { recursive: true });
  const script = path.join(dir, 'fake-claude.mjs');
  const wrapper = path.join(dir, 'fake-claude.py');
  fs.writeFileSync(script, FAKE_SOURCE);
  fs.writeFileSync(
    wrapper,
    'import subprocess, sys\nsys.exit(subprocess.call([' + JSON.stringify(process.execPath) + ', ' + JSON.stringify(script) + '] + sys.argv[1:]))\n',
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
    stdio: ['ignore', 'pipe', 'pipe'],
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
  throw new Error('no 200 answer at ' + url + '\n' + (stderr || stdout));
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

async function openFirstTask(page) {
  await page.getByTestId('nav-topics').click();
  await page.getByTestId('topics-view').waitFor({ state: 'visible', timeout: 20000 });
  const start = page.locator('[data-testid="topics-view"] button').filter({ hasText: /start|open|begin|continue/i }).first();
  if (await start.count()) {
    await start.click().catch(() => {});
  }
  const session = page.getByTestId('nav-session');
  if (await session.count()) {
    await session.click().catch(() => {});
  }
}

async function openUnit(page) {
  const predict = page.getByTestId('step-predict');
  try {
    await predict.waitFor({ state: 'visible', timeout: 6000 });
    return;
  } catch {
    void 0;
  }
  const rail = page.getByTestId('rail-unit');
  if (await rail.count()) {
    await rail.click().catch(() => {});
  }
  try {
    await predict.waitFor({ state: 'visible', timeout: 6000 });
    return;
  } catch {
    void 0;
  }
  await openFirstTask(page);
  await predict.waitFor({ state: 'visible', timeout: 20000 });
}

async function next(page) {
  const button = page.getByTestId('step-next');
  await button.waitFor({ state: 'visible', timeout: 15000 });
  const worked = page.getByTestId('worked-next');
  while (await worked.count()) await worked.click();
  await waitUntil(() => button.isEnabled(), 5000, 100, 'next button to enable');
  await button.click();
}

async function walkToProduce(page) {
  await openUnit(page);
  const reveal = page.getByTestId('predict-reveal');
  await reveal.waitFor({ state: 'visible', timeout: 15000 });
  if (!(await reveal.isDisabled())) {
    await reveal.click();
    await page.reload({ waitUntil: 'load' });
    await delay(800);
    await openUnit(page);
  }
  await page.getByTestId('predict-input').fill('I expect the second reading to help only a little.');
  await waitUntil(() => reveal.isEnabled(), 10000, 100, 'predict reveal to enable after typing');
  await reveal.click();
  await next(page);
  await page.getByTestId('step-explain').waitFor({ state: 'visible', timeout: 15000 });
  await next(page);
  await page.getByTestId('step-worked').waitFor({ state: 'visible', timeout: 15000 });
  await next(page);
  await page.getByTestId('step-faded').waitFor({ state: 'visible', timeout: 15000 });
  const radios = page.locator('[data-testid="step-faded"] input[type="radio"]');
  if (await radios.count()) {
    try {
      await radios.first().check({ timeout: 3000 });
    } catch {
      await radios.first().click({ force: true }).catch(() => {});
    }
  } else {
    const numbers = page.locator('[data-testid="step-faded"] input[type="number"]');
    if (await numbers.count()) {
      await numbers.first().fill('0');
    } else {
      const texts = page.locator('[data-testid="step-faded"] input[type="text"], [data-testid="step-faded"] textarea');
      if (await texts.count()) {
        await texts.first().fill('Retrieval strength fell; storage strength may still have grown');
      }
    }
  }
  await page.getByTestId('faded-check-btn').click();
  await delay(300);
  await next(page);
  await page.getByTestId('step-produce').waitFor({ state: 'visible', timeout: 15000 });
}

async function submitAnswers(page, answers) {
  const areas = page.locator('[data-testid="step-produce"] textarea');
  const count = await areas.count();
  assert.ok(count >= answers.length, 'expected ' + answers.length + ' answer fields on produce, found ' + count);
  for (let index = 0; index < answers.length; index += 1) {
    await areas.nth(index).fill(answers[index]);
  }
  await page.getByTestId('confidence-solid').click({ timeout: 10000 });
  await page.getByTestId('check-answer-btn').click();
  const grade = page.getByTestId('grade-result');
  await grade.waitFor({ state: 'visible', timeout: 60000 });
  return grade;
}

async function missingLines(browser, root, env) {
  await withServer(root, env, 'vault-s1-missing', async (server) => {
    await withPage(browser, server, { viewport: VIEWPORT }, async (page) => {
      await walkToProduce(page);
      await submitAnswers(page, ANSWERS);
      const lines = page.locator('[data-testid="grade-missing"]');
      await waitUntil(
        async () => (await lines.count()) === MISSING.length,
        15000,
        100,
        MISSING.length + ' grade-missing lines',
      );
      const texts = await lines.evaluateAll((elements) => elements.map((el) => (el.textContent || '').trim()));
      assert.deepEqual(texts, MISSING, 'grade-missing lines must appear under missed/unsure questions in point-id order');
      for (let index = 0; index < MISSING.length; index += 1) {
        assert.ok(await lines.nth(index).isVisible(), 'grade-missing line ' + (index + 1) + ' must be visible');
      }
    });
  });
}

async function main() {
  const root = fs.mkdtempSync(path.join(os.tmpdir(), 'edu4self-grading-results-'));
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
    console.log('FAIL 5: missing lines under missed and unsure questions: harness: ' + reasonOf(setupError));
  } else {
    try {
      await missingLines(browser, root, env);
      passed += 1;
      console.log('PASS 5: missing lines under missed and unsure questions');
    } catch (error) {
      console.log('FAIL 5: missing lines under missed and unsure questions: ' + reasonOf(error));
    }
    if (browser) await browser.close().catch(() => {});
    browser = null;
  }
  if (browser) await browser.close().catch(() => {});
  fs.rmSync(root, { recursive: true, force: true });
  console.log(passed + '/1 PASS');
  if (passed !== 1) process.exitCode = 1;
}

await main();
