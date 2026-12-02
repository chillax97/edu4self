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
const VIEWPORT = { width: 1280, height: 800 };
const MOBILE = { width: 390, height: 844 };
const MOBILE_OPTIONS = { viewport: MOBILE, isMobile: true, hasTouch: true, deviceScaleFactor: 2 };
const STUB_DELAY = 1500;

const ANSWERS = [
  'Retrieval strength is how easily an idea comes to mind right now. Storage strength is how deeply it is learned and how well it lasts.',
  'Rereading raises retrieval strength, so the page feels familiar and easy, but it barely moves storage strength, so the feeling of knowing misleads.',
  'I will close my notes and write down what I remember before checking, twice this week while studying.',
];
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
let reply;
if (prompt.indexOf("Socratic tutor") >= 0) {
  reply = { type: "result", subtype: "success", is_error: false, session_id: "e2e-soc", structured_output: { probe: "What changes when you close the book?", done: false } };
} else if (prompt.indexOf("This is a follow-up reply") >= 0) {
  reply = grade([item(1, ["1a", "1b"], true, [], false)], null);
} else if (prompt.indexOf("TRIGGER_MISS") >= 0) {
  reply = grade([
    item(1, ["1a", "1b"], false, ["conflated familiarity with learning"], false),
    item(2, ["2a", "2b"], true, [], false),
    item(3, ["3a", "3b"], true, [], false)
  ], null);
} else if (prompt.indexOf("TRIGGER_UNSURE") >= 0) {
  reply = grade([
    item(1, ["1a", "1b"], true, [], true),
    item(2, ["2a", "2b"], true, [], false),
    item(3, ["3a", "3b"], true, [], false)
  ], { n: 1, point: "1a", q: "How does retrieval strength differ from storage strength?" });
} else {
  reply = grade(all(), null);
}
setTimeout(() => out(reply), ${STUB_DELAY});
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

async function withPage(browser, server, options, fn, configure) {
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

async function assertGone(locator, label) {
  const count = await locator.count();
  for (let index = 0; index < count; index += 1) {
    assert.equal(await locator.nth(index).isVisible(), false, label + ' must be gone');
  }
}

function zeroTranslation(value) {
  if (value === 'none' || value === '' || value === undefined) return true;
  const matrix = /^matrix\(([^)]+)\)$/.exec(value);
  if (matrix) {
    const parts = matrix[1].split(',').map((part) => Number(part.trim()));
    return parts.length === 6 && Math.abs(parts[4]) < 0.01 && Math.abs(parts[5]) < 0.01;
  }
  const matrix3d = /^matrix3d\(([^)]+)\)$/.exec(value);
  if (matrix3d) {
    const parts = matrix3d[1].split(',').map((part) => Number(part.trim()));
    return parts.length === 16 && Math.abs(parts[12]) < 0.01 && Math.abs(parts[13]) < 0.01 && Math.abs(parts[14]) < 0.01;
  }
  return false;
}

async function installRiseListener(page) {
  await page.evaluate(() => {
    if (!window.__levelRiseReady) {
      window.__levelRiseReady = true;
      window.__levelRise = [];
      document.addEventListener('animationstart', (event) => {
        if (event.animationName === 'level-rise') {
          const target = event.target;
          window.__levelRise.push(target && target.getAttribute ? target.getAttribute('data-testid') : null);
        }
      }, true);
    }
  });
}

async function resetRiseAnimations(page) {
  await page.evaluate(() => {
    window.__levelRise = [];
  });
}

async function riseAnimations(page) {
  return page.evaluate(() => (Array.isArray(window.__levelRise) ? window.__levelRise.slice() : []));
}

async function readState(page) {
  const url = new URL('api/state', page.url()).href;
  const response = await page.request.get(url);
  assert.equal(response.status(), 200, 'GET /api/state must return 200');
  return response.json();
}

function levelRows(payload) {
  const rows = [];
  const progress = payload && payload.derived && payload.derived.progress;
  const topics = progress && progress.topics;
  const stateTopics = payload && payload.state && Array.isArray(payload.state.topics) ? payload.state.topics : [];
  if (topics && typeof topics === 'object') {
    const topicEntries = Array.isArray(topics)
      ? topics.map((topic, index) => [String((topic && (topic.id || topic.topic_id)) || index), topic])
      : Object.entries(topics);
    for (const [topicKey, topic] of topicEntries) {
      const topicId = String((topic && (topic.id || topic.topic_id)) || topicKey);
      const skills = topic && topic.skills;
      if (!skills || typeof skills !== 'object') continue;
      const skillEntries = Array.isArray(skills)
        ? skills.map((skill, index) => [String((skill && (skill.id || skill.skill_id)) || index), skill])
        : Object.entries(skills);
      for (const [skillKey, skill] of skillEntries) {
        const skillId = String((skill && (skill.id || skill.skill_id)) || skillKey);
        const level = Number(skill && skill.level);
        if (Number.isFinite(level)) rows.push({ topicId, skillId, level });
      }
    }
  }
  if (rows.length > 0) return rows;
  const flat = progress && progress.skills;
  if (flat && typeof flat === 'object') {
    const fallbackTopic = stateTopics.length > 0 ? String(stateTopics[0].id || stateTopics[0].path || '') : '';
    const entries = Array.isArray(flat)
      ? flat.map((skill, index) => [String((skill && (skill.id || skill.skill_id)) || index), skill])
      : Object.entries(flat);
    for (const [skillKey, skill] of entries) {
      const skillId = String((skill && (skill.id || skill.skill_id)) || skillKey);
      const level = Number(skill && skill.level);
      if (Number.isFinite(level)) rows.push({ topicId: fallbackTopic, skillId, level });
    }
  }
  return rows;
}

function storedKey(stored, skillId) {
  if (stored === null || typeof stored !== 'object') return null;
  const keys = Object.keys(stored);
  return keys.find((key) => key === skillId || key.endsWith('/' + skillId)) || null;
}

async function seedSeenLevels(page, rows) {
  await page.evaluate((entries) => {
    let stored = {};
    try {
      const raw = window.localStorage.getItem('edu4self.seenLevels');
      if (raw !== null) stored = JSON.parse(raw);
    } catch {
      stored = {};
    }
    if (stored === null || typeof stored !== 'object' || Array.isArray(stored)) stored = {};
    for (const row of entries) {
      const keys = Object.keys(stored);
      let key = keys.find((candidate) => candidate === row.skillId || candidate.endsWith('/' + row.skillId)) || null;
      if (key === null) key = (row.topicId ? row.topicId + '/' : '') + row.skillId;
      stored[key] = row.level - 1;
    }
    window.localStorage.setItem('edu4self.seenLevels', JSON.stringify(stored));
    return stored;
  }, rows);
}

async function waitForChips(page, skillIds, timeout) {
  await waitUntil(async () => {
    for (const skillId of skillIds) {
      const chip = page.getByTestId('skill-chip-' + skillId);
      if ((await chip.count()) === 0) return false;
      if (!(await chip.first().isVisible())) return false;
    }
    return true;
  }, timeout, 100, 'chips ' + skillIds.join(', '));
}

async function coachTurn(browser, root, env, name, options) {
  await withServer(root, env, 'vault-coach-' + name, async (server) => {
    await withPage(browser, server, options, async (page) => {
      watchPage(page);
      await walkToProduce(page);
      await assertClosedBook(page);
      await submitAnswers(page, [ANSWER_MISS, ANSWERS[1], ANSWERS[2]]);
      const input = page.getByTestId('socratic-input');
      await input.waitFor({ state: 'visible', timeout: 60000 });
      const sent = 'I think familiarity is the same as learning.';
      await input.fill(sent);
      await page.getByTestId('socratic-send').click();
      let captured = null;
      let lastState = null;
      const deadline = Date.now() + 300;
      while (Date.now() <= deadline) {
        lastState = await page.evaluate((text) => {
          const visible = (el) => {
            if (!el) return false;
            const style = window.getComputedStyle(el);
            if (style.display === 'none' || style.visibility === 'hidden' || style.opacity === '0') return false;
            const rect = el.getBoundingClientRect();
            return rect.width > 0 && rect.height > 0;
          };
          const pending = document.querySelector('[data-testid="socratic-pending"]');
          const field = document.querySelector('[data-testid="socratic-input"]');
          const turns = Array.from(document.querySelectorAll('.socratic-turn[data-role="learner"]'));
          const rect = field ? field.getBoundingClientRect() : null;
          return {
            pending: visible(pending),
            value: field ? field.value : null,
            sent: turns.some((el) => visible(el) && (el.textContent || '').includes(text)),
            top: rect ? rect.top : null,
            reply: visible(document.querySelector('[data-testid="socratic-reply"]')),
          };
        }, sent);
        if (lastState.pending && lastState.value === '' && lastState.sent && lastState.reply === false) {
          captured = lastState.top;
          break;
        }
        await delay(15);
      }
      assert.ok(
        captured !== null,
        'within 300 ms of sending, the learner turn, the pending indicator and an empty input must all show; last state ' +
          JSON.stringify(lastState),
      );
      const reply = page.getByTestId('socratic-reply');
      await reply.first().waitFor({ state: 'visible', timeout: 60000 });
      await waitForText(reply.first(), /What changes when you close the book\?/, 60000, 'socratic reply');
      await delay(1000);
      const after = await page.evaluate(() => {
        const visible = (el) => {
          if (!el) return false;
          const style = window.getComputedStyle(el);
          if (style.display === 'none' || style.visibility === 'hidden' || style.opacity === '0') return false;
          const rect = el.getBoundingClientRect();
          return rect.width > 0 && rect.height > 0;
        };
        const field = document.querySelector('[data-testid="socratic-input"]');
        return {
          top: field ? field.getBoundingClientRect().top : null,
          pending: visible(document.querySelector('[data-testid="socratic-pending"]')),
          reply: visible(document.querySelector('[data-testid="socratic-reply"]')),
        };
      });
      assert.ok(after.reply, 'the socratic reply must be visible 1000 ms later');
      assert.ok(after.top !== null, 'the socratic input must still be mounted after the reply');
      assert.ok(
        Math.abs(after.top - captured) <= 1,
        'the top of the socratic input must not move when the reply arrives; pending ' + captured + ' px, after ' + after.top + ' px',
      );
      assert.equal(after.pending, false, 'socratic-pending must be gone once the reply has arrived');
    });
  });
}

async function pendingGradeSlot(browser, root, env) {
  await withServer(root, env, 'vault-grade-pending', async (server) => {
    await withPage(browser, server, MOBILE_OPTIONS, async (page) => {
      watchPage(page);
      await walkToProduce(page);
      await assertClosedBook(page);
      const areas = page.locator('[data-testid="step-produce"] textarea');
      const count = await areas.count();
      assert.ok(count >= ANSWERS.length, 'expected answer fields on produce, found ' + count);
      for (let index = 0; index < ANSWERS.length; index += 1) {
        await areas.nth(index).fill(ANSWERS[index]);
      }
      await page.getByTestId('confidence-solid').click({ timeout: 10000 });
      await page.getByTestId('check-answer-btn').click();
      const pending = page.getByTestId('grade-pending');
      await pending.first().waitFor({ state: 'visible', timeout: 1200 });
      await waitForText(pending.first(), /Checking against the answer key/, 1200, 'grade pending label');
      const height = await pending.first().evaluate((el) => el.getBoundingClientRect().height);
      assert.ok(height >= 360, 'the pending grade slot must be at least 360 px tall, got ' + height);
      const grade = page.getByTestId('grade-result');
      await grade.waitFor({ state: 'visible', timeout: 60000 });
      await assertGone(pending, 'grade-pending');
      assert.ok(await grade.isVisible(), 'grade-result must stay visible after the verdict');
    });
  });
}

async function reducedMotion(browser, root, env) {
  await withServer(root, env, 'vault-reduced-motion', async (server) => {
    await withPage(browser, server, { viewport: VIEWPORT, reducedMotion: 'reduce' }, async (page) => {
      watchPage(page);
      const sampler = page.evaluate(() => new Promise((resolve) => {
        const samples = [];
        const started = performance.now();
        let seenAt = null;
        const visible = (el) => {
          if (!el) return false;
          const style = window.getComputedStyle(el);
          if (style.display === 'none' || style.visibility === 'hidden' || style.opacity === '0') return false;
          const rect = el.getBoundingClientRect();
          return rect.width > 0 && rect.height > 0;
        };
        const tick = () => {
          const now = performance.now();
          const drawer = document.querySelector('[data-testid="settings-drawer"]');
          if (visible(drawer)) {
            if (seenAt === null) seenAt = now;
            samples.push(window.getComputedStyle(drawer).transform);
            if (now - seenAt >= 300) {
              resolve(samples);
              return;
            }
          }
          if (now - started > 5000) {
            resolve(samples);
            return;
          }
          window.requestAnimationFrame(tick);
        };
        window.requestAnimationFrame(tick);
      }));
      await page.getByTestId('settings-btn').click();
      const samples = await sampler;
      await page.getByTestId('settings-drawer').waitFor({ state: 'visible', timeout: 15000 });
      assert.ok(samples.length > 0, 'the settings drawer must be sampled while it animates');
      for (const sample of samples) {
        assert.ok(zeroTranslation(sample), 'reduced motion must not translate the drawer, sampled transform ' + sample);
      }
      await page.reload({ waitUntil: 'load' });
      await delay(800);
      await page.getByTestId('nav-topics').click();
      await page.getByTestId('topics-view').waitFor({ state: 'visible', timeout: 20000 });
      const bars = await page.evaluate(() => Array.from(document.querySelectorAll('.progress-bar-fill')).map((el) => {
        const style = window.getComputedStyle(el);
        return { duration: style.transitionDuration, property: style.transitionProperty };
      }));
      assert.ok(bars.length > 0, 'the Topics tab must render at least one .progress-bar-fill');
      for (const bar of bars) {
        const durations = bar.duration.split(',').map((token) => token.trim());
        const allZero = durations.every((token) => /^0(?:\.0+)?s$/.test(token));
        assert.ok(
          allZero,
          'reduced motion must give .progress-bar-fill a zero transition-duration, got ' + JSON.stringify(bar),
        );
      }
    });
  });
}

async function checkDrawer(page, buttonId, drawerId) {
  const problems = [];
  try {
    await page.getByTestId(buttonId).click({ timeout: 15000 });
    await page.getByTestId(drawerId).waitFor({ state: 'visible', timeout: 15000 });
    await delay(600);
    const inside = await page.evaluate((id) => {
      const root = document.querySelector('[data-testid="' + id + '"]');
      return root !== null && document.activeElement !== null && root.contains(document.activeElement);
    }, drawerId);
    if (!inside) problems.push(drawerId + ' did not contain document.activeElement after 600 ms');
    await page.keyboard.press('Escape');
    await delay(400);
    if ((await page.getByTestId(drawerId).count()) !== 0) problems.push(drawerId + ' was not removed from the DOM after Escape');
    const returned = await page.evaluate((id) => {
      const active = document.activeElement;
      return active !== null && active.getAttribute('data-testid') === id;
    }, buttonId);
    if (!returned) problems.push('focus did not return to ' + buttonId + ' after Escape');
  } catch (error) {
    problems.push(drawerId + ': ' + reasonOf(error));
  }
  if ((await page.getByTestId(drawerId).count()) !== 0) {
    await page.reload({ waitUntil: 'load' });
    await delay(800);
  }
  return problems;
}

async function drawerKeyboard(browser, root, env, name, options) {
  await withServer(root, env, 'vault-keyboard-' + name, async (server) => {
    await withPage(browser, server, options, async (page) => {
      const watch = watchPage(page);
      const problems = [];
      for (const [buttonId, drawerId] of [
        ['settings-btn', 'settings-drawer'],
        ['author-btn', 'author-drawer'],
      ]) {
        problems.push(...(await checkDrawer(page, buttonId, drawerId)));
      }
      if (problems.length > 0) {
        const shown = await page
          .evaluate(() => ({
            url: location.href,
            testids: [...document.querySelectorAll('[data-testid]')].map((el) => el.getAttribute('data-testid')).slice(0, 30),
            text: document.body.innerText.slice(0, 300),
          }))
          .catch((error) => String(error));
        problems.push('page: ' + JSON.stringify(shown) + ' console: ' + JSON.stringify(watch.consoleErrors) + ' failed: ' + JSON.stringify(watch.failed));
      }
      assert.equal(problems.length, 0, problems.join('; '));
    });
  });
}

async function hoverGate(browser, root, env) {
  await withServer(root, env, 'vault-hover-gate', async (server) => {
    await withPage(browser, server, MOBILE_OPTIONS, async (page) => {
      watchPage(page);
      const button = page.getByTestId('settings-btn');
      const before = await button.evaluate((el) => window.getComputedStyle(el).backgroundColor);
      await page.tap('[data-testid="settings-btn"]');
      await delay(400);
      await page.keyboard.press('Escape');
      await delay(400);
      const after = await button.evaluate((el) => window.getComputedStyle(el).backgroundColor);
      assert.equal(after, before, 'a tap must not leave a hover background on settings-btn; before ' + before + ', after ' + after);
      const bad = await page.evaluate(() => {
        const found = [];
        const walk = (rules, gated) => {
          for (const rule of Array.from(rules)) {
            if (rule.cssRules) {
              let nextGated = gated;
              const type = rule.type;
              const isMedia = type === 4 || (typeof window.CSSMediaRule !== 'undefined' && rule instanceof window.CSSMediaRule);
              if (isMedia) {
                const raw = rule.conditionText || (rule.media && rule.media.mediaText) || '';
                const condition = String(raw).toLowerCase().replace(/\s+/g, ' ');
                if (condition.includes('hover: hover') && condition.includes('pointer: fine')) nextGated = true;
              }
              walk(rule.cssRules, nextGated);
              continue;
            }
            const selector = rule.selectorText;
            if (typeof selector === 'string' && selector.includes(':hover') && !gated) found.push(selector);
          }
        };
        for (const sheet of Array.from(document.styleSheets)) {
          try {
            if (sheet.cssRules) walk(sheet.cssRules, false);
          } catch {
            void 0;
          }
        }
        return found;
      });
      assert.equal(bad.length, 0, 'hover rules must be gated behind (hover: hover) and (pointer: fine); found ' + bad.join(' | '));
    });
  });
}

async function skillLevelRise(browser, root, env) {
  await withServer(root, env, 'vault-level-rise', async (server) => {
    await withPage(browser, server, { viewport: VIEWPORT }, async (page) => {
      watchPage(page);
      await installRiseListener(page);
      await page.getByTestId('nav-map').click();
      await page.getByTestId('milestone-path').waitFor({ state: 'visible', timeout: 20000 });
      const chips = page.locator('[data-testid^="skill-chip-"]');
      await chips.first().waitFor({ state: 'visible', timeout: 20000 });
      await delay(500);
      const firstAnimations = await riseAnimations(page);
      assert.equal(
        firstAnimations.length,
        0,
        'a first Journey visit with empty storage must not start level-rise, got ' + JSON.stringify(firstAnimations),
      );
      const shown = await chips.evaluateAll((elements) => elements.map((el) => String(el.getAttribute('data-testid')).replace(/^skill-chip-/, '')));
      const stored = await page.evaluate(() => {
        try {
          const raw = window.localStorage.getItem('edu4self.seenLevels');
          return raw === null ? null : JSON.parse(raw);
        } catch (error) {
          return { error: String(error) };
        }
      });
      assert.ok(
        stored !== null && typeof stored === 'object' && !Array.isArray(stored) && !('error' in stored),
        'the Journey view must remember seen levels in localStorage.edu4self.seenLevels',
      );
      const missing = shown.filter((skillId) => storedKey(stored, skillId) === null);
      assert.equal(missing.length, 0, 'every skill shown must have a seen-level entry; missing ' + missing.join(', '));
      const notNumeric = shown.filter((skillId) => typeof stored[storedKey(stored, skillId)] !== 'number');
      assert.equal(notNumeric.length, 0, 'seen-level entries must be numbers; not numeric: ' + notNumeric.join(', '));

      await walkToProduce(page);
      await assertClosedBook(page);
      const grade = await submitAnswers(page, ANSWERS);
      await waitForText(grade, /pass/i, 60000, 'grade to pass');
      const payload = await readState(page);
      const rows = levelRows(payload);
      const leveled = rows.filter((row) => row.level >= 1);
      assert.ok(leveled.length > 0, 'at least one skill must reach level >= 1 after a pass; levels ' + JSON.stringify(rows));
      await seedSeenLevels(page, leveled);

      await installRiseListener(page);
      await resetRiseAnimations(page);
      await page.getByTestId('nav-map').click();
      await waitForChips(page, leveled.map((row) => row.skillId), 20000);
      await waitUntil(async () => {
        for (const row of leveled) {
          const value = await page.getByTestId('skill-chip-' + row.skillId).first().getAttribute('data-level-rose');
          if (value !== 'true') return false;
        }
        return true;
      }, 5000, 50, 'chips with data-level-rose=true');
      await waitUntil(async () => (await riseAnimations(page)).length > 0, 5000, 50, 'a level-rise animationstart');

      await resetRiseAnimations(page);
      await page.getByTestId('nav-session').click();
      await delay(600);
      await page.getByTestId('nav-map').click();
      await waitForChips(page, leveled.map((row) => row.skillId), 20000);
      await delay(1200);
      const replay = await riseAnimations(page);
      assert.equal(replay.length, 0, 'returning to the Journey must not replay level-rise, got ' + JSON.stringify(replay));
    });

    await withPage(browser, server, { viewport: VIEWPORT, reducedMotion: 'reduce' }, async (page) => {
      watchPage(page);
      const payload = await readState(page);
      const rows = levelRows(payload);
      const rising = rows.filter((row) => row.level >= 1);
      assert.ok(rising.length > 0, 'expected leveled skills to persist for the reduced-motion context; levels ' + JSON.stringify(rows));
      await seedSeenLevels(page, rising);
      await installRiseListener(page);
      await page.getByTestId('nav-map').click();
      await waitForChips(page, rising.map((row) => row.skillId), 20000);
      await waitUntil(async () => {
        for (const row of rising) {
          const value = await page.getByTestId('skill-chip-' + row.skillId).first().getAttribute('data-level-rose');
          if (value !== 'true') return false;
        }
        return true;
      }, 5000, 50, 'chips with data-level-rose=true under reduced motion');
      await delay(1200);
      const animations = await riseAnimations(page);
      assert.equal(
        animations.length,
        0,
        'reduced motion must mark chips without running level-rise, got ' + JSON.stringify(animations),
      );
    });

    const context = await browser.newContext({ viewport: VIEWPORT });
    try {
      await context.addInitScript(() => {
        Object.defineProperty(window, 'localStorage', {
          configurable: true,
          get() {
            throw new Error('localStorage is blocked in this test');
          },
        });
      });
      const page = await context.newPage();
      const pageErrors = [];
      page.on('pageerror', (error) => pageErrors.push(String(error)));
      await page.goto(server.url, { waitUntil: 'load' });
      await delay(1000);
      await page.getByTestId('nav-map').click();
      const chip = page.locator('[data-testid^="skill-chip-"]').first();
      await chip.waitFor({ state: 'visible', timeout: 20000 });
      assert.equal(pageErrors.length, 0, 'blocked localStorage must not raise a page error: ' + pageErrors.join(' | '));
      assert.ok(await chip.isVisible(), 'the Journey view must still render its skills when localStorage is blocked');
    } finally {
      await context.close().catch(() => {});
    }
  });
}

const TEST_NAMES = [
  'T1 coach turn desktop',
  'T1 coach turn mobile',
  'T2 pending grade slot mobile',
  'T3 reduced motion desktop',
  'T4 drawer keyboard desktop',
  'T4 drawer keyboard mobile',
  'T5 hover gate mobile',
  'T8 skill-level rise desktop',
];

async function main() {
  const root = fs.mkdtempSync(path.join(os.tmpdir(), 'edu4self-e2e-'));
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

  const tests = [
    ['T1 coach turn desktop', () => coachTurn(browser, root, env, 'desktop', { viewport: VIEWPORT })],
    ['T1 coach turn mobile', () => coachTurn(browser, root, env, 'mobile', MOBILE_OPTIONS)],
    ['T2 pending grade slot mobile', () => pendingGradeSlot(browser, root, env)],
    ['T3 reduced motion desktop', () => reducedMotion(browser, root, env)],
    ['T4 drawer keyboard desktop', () => drawerKeyboard(browser, root, env, 'desktop', { viewport: VIEWPORT })],
    ['T4 drawer keyboard mobile', () => drawerKeyboard(browser, root, env, 'mobile', MOBILE_OPTIONS)],
    ['T5 hover gate mobile', () => hoverGate(browser, root, env)],
    ['T8 skill-level rise desktop', () => skillLevelRise(browser, root, env)],
  ];

  let passed = 0;
  if (setupError) {
    for (const name of TEST_NAMES) {
      console.log('FAIL ' + name + ': harness: ' + reasonOf(setupError));
    }
  } else {
    for (const [name, run] of tests) {
      try {
        await run();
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
  console.log(passed + '/' + TEST_NAMES.length + ' PASS');
  if (passed !== TEST_NAMES.length) process.exitCode = 1;
}

await main();
