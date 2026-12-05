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
const SCREENSHOT_DIR = process.env.E2E_SCREENSHOT_DIR ? path.resolve(process.env.E2E_SCREENSHOT_DIR) : null;
const LEGACY_SOURCE = process.env.E2E_LEGACY_VAULT || path.resolve(HERE, '..', '..', 'template');
const VIEWPORT = { width: 1280, height: 800 };
const MOBILE = { width: 390, height: 844 };

const ANSWERS = [
  'Retrieval strength is how easily an idea comes to mind right now. Storage strength is how deeply it is learned and how well it lasts.',
  'Rereading raises retrieval strength, so the page feels familiar and easy, but it barely moves storage strength, so the feeling of knowing misleads.',
  'I will close my notes and write down what I remember before checking, twice this week while studying.',
];
const ANSWER_UNSURE = 'TRIGGER_UNSURE. Retrieval strength is short-term ease; storage strength is durable learning.';
const ANSWER_MISS = 'TRIGGER_MISS. Familiarity is the same thing as learning, so rereading is enough.';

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

const FAKE_SOURCE = `
import { writeSync } from "node:fs";
const args = process.argv.slice(2);
const out = (value) => { writeSync(1, JSON.stringify(value) + "\\n"); process.exit(0); };
if (args.includes("--help") || args.includes("-h")) { writeSync(1, "Usage: claude [options]\\n"); process.exit(0); }
if (args.includes("--version")) { writeSync(1, "fake-claude 1.0.0\\n"); process.exit(0); }
if (args[0] === "auth" && args[1] === "status") { out({ loggedIn: true }); }
const prompt = args.join("\\n");
const envelope = (structured_output) => ({ type: "result", subtype: "success", is_error: false, session_id: "e2e", structured_output });
const item = (n, ids, value, errors, unsure) => {
  const points = {};
  for (const id of ids) points[id] = value;
  return { n: n, points: points, errors: errors, unsure: unsure };
};
const grade = (questions, follow_up) => envelope({ title: "Checked against the answer key", detail: "Every required point was checked.", questions: questions, follow_up: follow_up });
const all = () => [
  item(1, ["1a", "1b"], true, [], false),
  item(2, ["2a", "2b"], true, [], false),
  item(3, ["3a", "3b"], true, [], false)
];
if (prompt.indexOf("Socratic tutor") >= 0) {
  out({ type: "result", subtype: "success", is_error: false, session_id: "e2e-soc", structured_output: { probe: "What changes when you close the book?", done: false } });
}
if (prompt.indexOf("This is a follow-up reply") >= 0) {
  out(grade([item(1, ["1a", "1b"], true, [], false)], null));
}
if (prompt.indexOf("TRIGGER_MISS") >= 0) {
  out(grade([
    item(1, ["1a", "1b"], false, ["conflated familiarity with learning"], false),
    item(2, ["2a", "2b"], true, [], false),
    item(3, ["3a", "3b"], true, [], false)
  ], null));
}
if (prompt.indexOf("TRIGGER_UNSURE") >= 0) {
  out(grade([
    item(1, ["1a", "1b"], true, [], true),
    item(2, ["2a", "2b"], true, [], false),
    item(3, ["3a", "3b"], true, [], false)
  ], { n: 1, point: "1a", q: "How does retrieval strength differ from storage strength?" }));
}
out(grade(all(), null));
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
  throw new Error('cannot load playwright-core or playwright; install it in web/. Tried: ' + errors.join(' | '));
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
  const result = spawnSync(PYTHON, ['edu4self', 'init', vault, '--port', String(port)], {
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

function watchPage(page) {
  const consoleErrors = [];
  const failed = [];
  page.on('console', (message) => {
    if (message.type() === 'error') consoleErrors.push(message.text());
  });
  page.on('pageerror', (error) => {
    consoleErrors.push(String(error));
  });
  page.on('response', (response) => {
    if (response.status() >= 400) failed.push(response.status() + ' ' + response.url());
  });
  return { consoleErrors, failed };
}

function assertNoErrors(watch, where) {
  assert.equal(watch.consoleErrors.length, 0, where + ': console errors: ' + watch.consoleErrors.join(' | '));
  assert.equal(watch.failed.length, 0, where + ': failed requests: ' + watch.failed.join(' | '));
}

function countLines(file) {
  try {
    return fs.readFileSync(file, 'utf8').split('\n').filter((line) => line.trim()).length;
  } catch {
    return 0;
  }
}

async function shot(page, name) {
  if (!SCREENSHOT_DIR) return;
  fs.mkdirSync(SCREENSHOT_DIR, { recursive: true });
  await page.screenshot({ path: path.join(SCREENSHOT_DIR, name) });
}

async function waitForText(locator, regex, timeout, label) {
  const end = Date.now() + timeout;
  let last = '';
  while (Date.now() < end) {
    try {
      last = (await locator.textContent({ timeout: 1000 })) || '';
    } catch {
      last = last || '';
    }
    if (regex.test(last)) return last;
    await delay(200);
  }
  throw new Error('timed out waiting for ' + label + ', last text: ' + last.slice(0, 300));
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
    assert.equal(
      await page.getByTestId('step-next').count(),
      0,
      'predict must not advance before the learner types a prediction',
    );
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

async function assertClosedBook(page) {
  await page.getByTestId('closed-book-banner').waitFor({ state: 'visible', timeout: 10000 });
  for (const id of ['step-predict', 'step-explain', 'step-worked', 'step-faded']) {
    assert.equal(await page.getByTestId(id).count(), 0, id + ' must not be mounted on the produce step');
  }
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

async function waitForSkillsLeveled(page) {
  const ids = ['storage-vs-retrieval-strength', 'rereading-familiarity', 'plan-retrieval-practice'];
  await waitUntil(async () => {
    const levels = [];
    for (const id of ids) {
      const node = page.getByTestId('skill-node-' + id);
      if ((await node.count()) === 0) return false;
      levels.push((await node.textContent()) || '');
    }
    return levels.every((text) => /L2\b|Level\s*2\b/i.test(text));
  }, 30000, 300, 'the three unit skills to reach level 2');
}

async function withVault(browser, root, env, name, fn) {
  const vault = path.join(root, name);
  const port = await freePort();
  initVault(vault, port, env);
  const server = await startServer(vault, port, env);
  let context = null;
  try {
    context = await browser.newContext({ viewport: VIEWPORT });
    const page = await context.newPage();
    const watch = watchPage(page);
    await page.goto(base(port), { waitUntil: 'load' });
    await delay(1000);
    return await fn(page, vault, watch, port);
  } finally {
    if (context) await context.close();
    await stopServer(server);
  }
}

async function test1UnitLoop(browser, root, env) {
  await withVault(browser, root, env, 'vault-unit', async (page, vault, watch) => {
    assertNoErrors(watch, 'initial load');
    await walkToProduce(page);
    await assertClosedBook(page);
    const grade = await submitAnswers(page, ANSWERS);
    await waitForText(grade, /pass/i, 60000, 'grade result to pass');
    await shot(page, 'session.png');
    await page.getByTestId('nav-topics').click();
    await page.getByTestId('milestone-path').waitFor({ state: 'visible', timeout: 20000 });
    await page.getByTestId('milestone-lane-M1').waitFor({ state: 'visible', timeout: 20000 });
    await page.getByTestId('skill-dag').waitFor({ state: 'visible', timeout: 20000 });
    for (const id of ['storage-vs-retrieval-strength', 'rereading-familiarity', 'plan-retrieval-practice']) {
      await page.getByTestId('skill-node-' + id).waitFor({ state: 'visible', timeout: 20000 });
    }
    await waitForSkillsLeveled(page);
    const toggle = page.getByTestId('toggle-all-connections');
    await toggle.waitFor({ state: 'visible', timeout: 10000 });
    await toggle.click();
    await page.getByTestId('skill-dag').waitFor({ state: 'hidden', timeout: 10000 });
    await toggle.click();
    await page.getByTestId('skill-dag').waitFor({ state: 'visible', timeout: 10000 });
    await page.getByTestId('skill-node-storage-vs-retrieval-strength').click();
    await page.getByTestId('skill-inspector').waitFor({ state: 'visible', timeout: 10000 });
    await page.getByTestId('skill-action-open').waitFor({ state: 'visible', timeout: 10000 });
    const action = (await page.getByTestId('skill-action-open').textContent()) || '';
    assert.match(action, /open|verify cold|review/i, 'the skill action must name a real linked task: ' + action);
    assert.equal(await page.getByTestId('write-skill-unit-btn').count(), 0, 'a skill with a linked task must not fall back to write-unit');
    await shot(page, 'skill-map-linked.png');
    assertNoErrors(watch, 'after session and skill map');
  });
}

async function test2UnsureAndSocratic(browser, root, env) {
  await withVault(browser, root, env, 'vault-unsure', async (page) => {
    await walkToProduce(page);
    await assertClosedBook(page);
    const grade = await submitAnswers(page, [ANSWER_UNSURE, ANSWERS[1], ANSWERS[2]]);
    const followup = page.getByTestId('followup-input');
    await followup.waitFor({ state: 'visible', timeout: 60000 });
    await followup.fill('Retrieval strength is short-term ease; storage strength is durable learning.');
    await page.getByTestId('followup-submit').click();
    await waitForText(grade, /pass/i, 60000, 'grade to pass after the follow-up');
  });

  await withVault(browser, root, env, 'vault-miss', async (page, vault) => {
    await walkToProduce(page);
    await assertClosedBook(page);
    await submitAnswers(page, [ANSWER_MISS, ANSWERS[1], ANSWERS[2]]);
    const socratic = page.getByTestId('socratic-input');
    await socratic.waitFor({ state: 'visible', timeout: 60000 });
    const grades = path.join(vault, '_system', 'grades.jsonl');
    const before = countLines(grades);
    await socratic.fill('I think familiarity is the same as learning.');
    await page.getByTestId('socratic-send').click();
    const reply = page.getByTestId('socratic-reply');
    await reply.waitFor({ state: 'visible', timeout: 60000 });
    await waitForText(reply, /What changes when you close the book\?/, 60000, 'socratic probe');
    await delay(500);
    assert.equal(countLines(grades), before, 'the Socratic coach must not write to grades.jsonl');
  });
}

async function test3FocusSettingsViews(browser, root, env) {
  await withVault(browser, root, env, 'vault-focus', async (page, vault) => {
    await page.getByTestId('focus-timer-btn').click();
    await page.getByTestId('focus-start').click({ timeout: 15000 });
    await delay(600);
    await page.getByTestId('focus-finish').click({ timeout: 15000 });
    const blocks = path.join(vault, '_system', 'blocks.jsonl');
    await waitUntil(() => countLines(blocks) > 0, 20000, 250, 'focus block to be written');
    const first = fs.readFileSync(blocks, 'utf8').split('\n').find((line) => line.trim());
    assert.equal(typeof JSON.parse(first), 'object', 'blocks.jsonl must hold JSON objects');
    await page.getByTestId('streak-pill').waitFor({ state: 'visible', timeout: 10000 });

    await page.getByTestId('settings-btn').click();
    await page.getByTestId('settings-drawer').waitFor({ state: 'visible', timeout: 15000 });
    const provider = page.getByTestId('provider-select');
    await provider.waitFor({ state: 'visible', timeout: 15000 });
    try {
      await provider.selectOption('claude', { timeout: 3000 });
    } catch {
      const radio = page.locator('[data-testid="provider-select"] input[value="claude"]');
      if (await radio.count()) {
        await radio.first().check().catch(() => {});
      }
    }
    const saved = page.waitForResponse(
      (response) => response.url().includes('/api/config') && response.request().method() === 'POST',
      { timeout: 20000 },
    );
    await page.getByTestId('settings-save').click();
    const response = await saved;
    assert.equal(response.status(), 200, 'settings save must return 200');
    await page.getByTestId('settings-drawer').waitFor({ state: 'hidden', timeout: 15000 });

    await page.getByTestId('nav-topics').click();
    await page.getByTestId('topics-view').waitFor({ state: 'visible', timeout: 20000 });
    await shot(page, 'topics.png');
    await page.getByTestId('nav-history').click();
    await page.getByTestId('history-view').waitFor({ state: 'visible', timeout: 20000 });
    await page.getByTestId('calibration-section').waitFor({ state: 'visible', timeout: 20000 });
    await page.getByTestId('trophies-section').waitFor({ state: 'visible', timeout: 20000 });
    await shot(page, 'history.png');
  });
}

async function ensureLegacy(page) {
  const frame = page.getByTestId('legacy-iframe');
  try {
    await frame.waitFor({ state: 'visible', timeout: 6000 });
    return;
  } catch {
    void 0;
  }
  const rail = page.getByTestId('rail-unit');
  if (await rail.count()) {
    await rail.click().catch(() => {});
  }
  try {
    await frame.waitFor({ state: 'visible', timeout: 6000 });
    return;
  } catch {
    void 0;
  }
  await openFirstTask(page);
  await frame.waitFor({ state: 'visible', timeout: 20000 });
}

async function test4LegacyVaultAndMobile(browser, root, env) {
  assert.ok(fs.existsSync(LEGACY_SOURCE), 'legacy vault copy not found at ' + LEGACY_SOURCE);
  const sourceState = path.join(LEGACY_SOURCE, '_system', 'state.json');
  const sourceMtime = fs.statSync(sourceState).mtimeMs;
  const vault = path.join(root, 'vault-legacy');
  fs.cpSync(LEGACY_SOURCE, vault, { recursive: true });
  const vaultState = path.join(vault, '_system', 'state.json');
  const legacyState = JSON.parse(fs.readFileSync(vaultState, 'utf8'));
  const legacyTopic = (legacyState.topics || []).find((topic) => topic.id === 'how-learning-works');
  const legacyLesson = legacyTopic && legacyTopic.queue.find((task) => task.id === 'hlw-lesson-01');
  if (legacyLesson) {
    delete legacyLesson.unit;
    fs.writeFileSync(vaultState, JSON.stringify(legacyState, null, 1));
  }
  const port = await freePort();
  const server = await startServer(vault, port, env);
  let context = null;
  try {
    context = await browser.newContext({ viewport: VIEWPORT });
    const page = await context.newPage();
    const watch = watchPage(page);
    await page.goto(base(port), { waitUntil: 'load' });
    await delay(1500);
    await ensureLegacy(page);
    const frame = page.getByTestId('legacy-iframe');
    assert.equal(await frame.getAttribute('sandbox'), 'allow-scripts', 'legacy iframe must be sandboxed with allow-scripts');
    await delay(1500);
    assertNoErrors(watch, 'legacy load');

    await page.getByTestId('legacy-ready-btn').click();
    await waitUntil(async () => (await page.getByTestId('legacy-iframe').count()) === 0, 15000, 100, 'legacy iframe to unmount');
    await page.getByTestId('closed-book-banner').waitFor({ state: 'visible', timeout: 15000 });

    await page.getByTestId('nav-topics').click();
    await page.getByTestId('milestone-path').waitFor({ state: 'visible', timeout: 20000 });
    const m1 = page.getByTestId('milestone-lane-M1');
    await m1.waitFor({ state: 'visible', timeout: 20000 });
    const m1Text = (await m1.textContent()) || '';
    assert.match(m1Text, /0\s*\/\s*3/, 'M1 must show 0 / 3');
    assert.match(m1Text, /Explain storage vs retrieval strength without notes/, 'M1 must show its goal');
    await page.getByTestId('skill-dag').waitFor({ state: 'visible', timeout: 20000 });

    fs.writeFileSync(path.join(vault, 'how-learning-works', 'graph.json'), JSON.stringify({
      schema: 1,
      topic: 'how-learning-works',
      version: 1,
      regions: [{ code: 'CORE', name: 'Core' }],
      skills: [
        { id: 'synthetic-skill-one', name: 'Synthetic Skill One', region: 'CORE', can: 'Explain one idea', requires: [] },
        { id: 'synthetic-skill-two', name: 'Synthetic Skill Two', region: 'CORE', can: 'Explain two ideas', requires: ['synthetic-skill-one'] },
      ],
    }, null, 2));
    await page.reload({ waitUntil: 'load' });
    await delay(1500);
    await page.getByTestId('nav-topics').click();
    await page.getByTestId('unlinked-graph-notice').waitFor({ state: 'visible', timeout: 20000 });
    await page.getByTestId('link-skills-btn').waitFor({ state: 'visible', timeout: 20000 });
    assert.equal(await page.getByTestId('skill-dag').count(), 0, 'an unlinked graph must not render a misleading skill DAG');
    await page.getByTestId('milestone-path').waitFor({ state: 'visible', timeout: 20000 });
    await page.getByTestId('milestone-lane-M1').waitFor({ state: 'visible', timeout: 20000 });
    await shot(page, 'skill-map-unlinked.png');

    await page.setViewportSize(MOBILE);
    await delay(600);
    const mapWidth = await page.evaluate(() => document.documentElement.scrollWidth);
    assert.ok(mapWidth <= 395, 'horizontal overflow on the skill map at 390px: ' + mapWidth);
    await shot(page, 'mobile-map.png');

    await page.getByTestId('nav-session').click();
    await delay(600);
    const sessionWidth = await page.evaluate(() => document.documentElement.scrollWidth);
    assert.ok(sessionWidth <= 395, 'horizontal overflow on the session view at 390px: ' + sessionWidth);
    await shot(page, 'mobile-session.png');
    assertNoErrors(watch, 'legacy interactions and mobile');

    assert.equal(fs.statSync(sourceState).mtimeMs, sourceMtime, 'the source vault copy must not be mutated');
  } finally {
    if (context) await context.close();
    await stopServer(server);
  }
}

async function main() {
  const root = fs.mkdtempSync(path.join(os.tmpdir(), 'edu4self-e2e-'));
  let browser = null;
  const failures = [];
  try {
    const fake = writeFakeClaude(path.join(root, 'bin'));
    const env = buildEnv(root, fake);
    if (SCREENSHOT_DIR) fs.mkdirSync(SCREENSHOT_DIR, { recursive: true });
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
    const tests = [
      ['test 1: structured unit closed-book loop and live grade', () => test1UnitLoop(browser, root, env)],
      ['test 2: unsure follow-up and Socratic coach', () => test2UnsureAndSocratic(browser, root, env)],
      ['test 3: focus block, settings, topics and history', () => test3FocusSettingsViews(browser, root, env)],
      ['test 4: legacy vault compatibility and mobile layout', () => test4LegacyVaultAndMobile(browser, root, env)],
    ];
    for (const [name, run] of tests) {
      try {
        await run();
        console.log('PASS  ' + name);
      } catch (error) {
        failures.push([name, error]);
        console.log('FAIL  ' + name);
        console.log('      ' + String((error && error.stack) || error).split('\n').join('\n      '));
      }
    }
  } catch (error) {
    failures.push(['harness', error]);
    console.log('FAIL  harness');
    console.log('      ' + String((error && error.stack) || error).split('\n').join('\n      '));
  } finally {
    if (browser) {
      await browser.close().catch(() => {});
    }
    fs.rmSync(root, { recursive: true, force: true });
  }
  if (failures.length) {
    console.log('FAILED ' + failures.length + ' of 4 test groups');
    process.exitCode = 1;
  } else {
    console.log('PASSED all 4 test groups');
  }
}

await main();
