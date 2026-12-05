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
  'Rereading raises retrieval strength, so the page feels familiar and easy, but it barely moves storage strength, so the feeling of knowing misleads.',
  'I will close my notes and write down what I remember before checking, twice this week while studying.',
];
const ANSWER_FOLLOWUP = 'TRIGGER_FOLLOWUP. Retrieval strength is ease right now; storage strength is how long it lasts.';
const ANSWER_PARTIAL = 'TRIGGER_PARTIAL. Retrieval strength is ease right now; storage strength is how long it lasts.';
const ANSWER_MISS = 'TRIGGER_MISS. Familiarity is the same thing as learning, so rereading is enough.';

const Q2_PROMPT = 'Why can rereading feel like learning while doing less for long-term memory?';
const Q3_PROMPT = 'Name one concrete way you will practise retrieval this week, on something you are learning.';
const LONG_PROMPT =
  'In your own words, what is the difference between retrieval strength and storage strength, and why does that difference matter for how you study over the next week?';

const FOLLOWUP_TEXT = 'How does retrieval strength differ from storage strength, in your own words?';
const HONOR_LABEL = 'I answered without notes. Unchecked, a pass is saved but does not count toward your level.';
const CONFIDENCE_HINT = 'Pick how sure you are to check your answer.';
const SOCRATIC_DONE = 'The coach is done with this one. Try the question again.';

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
  return String(text === null || text === undefined ? '' : text).replace(/\s+/g, ' ').trim();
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
const pointIds = (n) => {
  if (n === 1) return prompt.indexOf("1c.") >= 0 ? ["1a", "1b", "1c"] : ["1a", "1b"];
  if (n === 2) return ["2a", "2b"];
  return ["3a", "3b"];
};
const item = (n, values, errors, unsure) => {
  const points = {};
  const ids = pointIds(n);
  for (let index = 0; index < ids.length; index += 1) points[ids[index]] = values[index] === true;
  return { n: n, points: points, errors: errors || [], unsure: unsure === true };
};
const grade = (questions, follow_up) => envelope({ title: "Checked against the answer key", detail: "Every required point was checked.", questions: questions, follow_up: follow_up });
let reply;
if (prompt.indexOf("Socratic tutor") >= 0) {
  reply = { type: "result", subtype: "success", is_error: false, session_id: "e2e-soc", structured_output: { probe: "What changes when you close the book?", done: prompt.indexOf("DONE_NOW") >= 0 } };
} else if (prompt.indexOf("This is a follow-up reply") >= 0) {
  reply = grade([item(1, [true, true, true], [], false)], null);
} else if (prompt.indexOf("TRIGGER_FOLLOWUP") >= 0) {
  reply = grade([
    item(1, [true, true, false], [], true),
    item(2, [true, false], ["conflated familiarity with learning"], false),
    item(3, [true, true], [], false)
  ], { n: 1, point: "1a", q: ${JSON.stringify(FOLLOWUP_TEXT)} });
} else if (prompt.indexOf("TRIGGER_PARTIAL") >= 0) {
  reply = grade([
    item(1, [true, true], [], false),
    item(2, [false, false], [], false),
    item(3, [true, true], [], false)
  ], null);
} else if (prompt.indexOf("TRIGGER_MISS") >= 0) {
  reply = grade([
    item(1, [false, false], ["conflated familiarity with learning"], false),
    item(2, [true, true], [], false),
    item(3, [true, true], [], false)
  ], null);
} else {
  reply = grade([
    item(1, [true, true, true], [], false),
    item(2, [true, true], [], false),
    item(3, [true, true], [], false)
  ], null);
}
setTimeout(() => out(reply), 200);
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

async function withServer(root, env, name, fn, prepare) {
  const vault = path.join(root, name);
  const port = await freePort();
  initVault(vault, port, env);
  if (prepare) await prepare(vault);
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

async function fillAnswers(page, answers) {
  const areas = page.locator('[data-testid="step-produce"] textarea');
  const count = await areas.count();
  assert.ok(count >= answers.length, 'expected ' + answers.length + ' answer fields on produce, found ' + count);
  for (let index = 0; index < answers.length; index += 1) {
    await areas.nth(index).fill(answers[index]);
  }
}

async function submitAnswers(page, answers, confidence) {
  await fillAnswers(page, answers);
  await page.getByTestId('confidence-' + (confidence || 'solid')).click({ timeout: 10000 });
  await page.getByTestId('check-answer-btn').click();
  const grade = page.getByTestId('grade-result');
  await grade.waitFor({ state: 'visible', timeout: 60000 });
  return grade;
}

async function selectTask(page, titleText) {
  await page.getByTestId('nav-topics').click();
  await page.getByTestId('topics-view').waitFor({ state: 'visible', timeout: 20000 });
  const row = page.locator('[data-testid="topics-view"] .queue-item').filter({ hasText: titleText }).first();
  await row.waitFor({ state: 'visible', timeout: 20000 });
  const button = row.locator('button').first();
  await waitUntil(() => button.isEnabled(), 5000, 100, 'task button to enable');
  await button.click();
  const session = page.getByTestId('nav-session');
  if (await session.count()) await session.click().catch(() => {});
}

function addThirdPoint(vault) {
  const keyPath = path.join(vault, '_system', 'keys', 'how-learning-works', 'hlw-lesson-01.md');
  let text = fs.readFileSync(keyPath, 'utf8');
  const anchor = '- 1b. Storage strength is how deeply it is learned: how well it survives time.';
  if (!text.includes(anchor)) throw new Error('answer key anchor not found in ' + keyPath);
  text = text.replace(anchor, anchor + '\n- 1c. Retrieval strength fades with time while storage strength lasts.');
  fs.writeFileSync(keyPath, text);
}

function setLongPrompt(vault) {
  const unitPath = path.join(vault, 'how-learning-works', 'units', 'hlw-lesson-01.json');
  const unit = JSON.parse(fs.readFileSync(unitPath, 'utf8'));
  const produce = (unit.steps || []).find((step) => step && step.kind === 'produce');
  if (!produce || !Array.isArray(produce.questions) || produce.questions.length === 0) {
    throw new Error('produce questions not found in ' + unitPath);
  }
  produce.questions[0].prompt = LONG_PROMPT;
  fs.writeFileSync(unitPath, JSON.stringify(unit, null, 1));
}

async function checkFollowupText(page) {
  const question = page.getByTestId('followup-question');
  await question.waitFor({ state: 'visible', timeout: 15000 });
  const text = normalize(await question.textContent());
  assert.equal(text, FOLLOWUP_TEXT, 'the follow-up card must show follow_up.text');
  assert.ok(!text.includes('#'), 'the follow-up card must not show an id: ' + text);
}

async function checkQuestionLabels(page) {
  const rows = page.getByTestId('grade-question');
  await rows.first().waitFor({ state: 'visible', timeout: 15000 });
  assert.equal(await rows.count(), 3, 'one checklist row per question');
  const labels = await rows.evaluateAll((elements) =>
    elements.map((element) => String((element.querySelector('strong') || element).innerText || '').replace(/\s+/g, ' ').trim()),
  );
  const outcomes = await rows.evaluateAll((elements) => elements.map((element) => element.getAttribute('data-outcome')));

  assert.match(labels[0], /^Q1\b/, 'first row must be prefixed Q1: ' + labels[0]);
  const cut = LONG_PROMPT.length > 120 ? LONG_PROMPT.slice(0, 120) + '…' : LONG_PROMPT;
  assert.ok(labels[0].includes(cut), 'first row must use the form prompt, truncated to 120 chars with …: ' + labels[0]);
  assert.ok(!labels[0].includes(LONG_PROMPT.slice(0, 121)), 'first row must truncate the prompt: ' + labels[0]);

  assert.match(labels[1], /^Q2\b/, 'second row must be prefixed Q2: ' + labels[1]);
  assert.ok(labels[1].includes(Q2_PROMPT), 'second row must use the form prompt: ' + labels[1]);

  assert.match(labels[2], /^Q3\b/, 'third row must be prefixed Q3: ' + labels[2]);
  assert.ok(labels[2].includes(Q3_PROMPT), 'third row must use the form prompt: ' + labels[2]);

  const all = labels.join(' | ');
  assert.ok(!all.includes('hlw-lesson-01#'), 'rows must not show question ids: ' + all);
  assert.ok(!/Question\s+3/i.test(all), 'rows must not be labelled "Question 3": ' + all);
  assert.deepEqual(outcomes, ['unsure', 'missed', 'met'], 'data-outcome must be met, missed or unsure: ' + JSON.stringify(outcomes));
}

async function checkPointRows(page) {
  const rows = page.getByTestId('grade-question');
  await rows.first().waitFor({ state: 'visible', timeout: 15000 });
  const first = rows.nth(0);
  const firstPoints = first.locator('[data-testid="grade-points"]').first();
  await firstPoints.waitFor({ state: 'visible', timeout: 10000 });
  assert.equal(normalize(await firstPoints.textContent()), '2 of 3 points met', 'the point row must show a count');
  const firstText = normalize(await first.innerText());
  assert.ok(!/(^|[^A-Za-z0-9])\d[a-z]([^A-Za-z0-9]|$)/.test(firstText), 'point ids must not be shown as row text: ' + firstText);

  const second = rows.nth(1);
  const secondPoints = second.locator('[data-testid="grade-points"]').first();
  await secondPoints.waitFor({ state: 'visible', timeout: 10000 });
  assert.equal(normalize(await secondPoints.textContent()), '1 of 2 points met', 'the second point row must show a count');
  assert.ok(
    normalize(await second.innerText()).includes('conflated familiarity with learning'),
    'errors the grader names must stay listed under the question',
  );
}

async function checkSummaryLine(page) {
  const summary = page.getByTestId('grade-summary');
  await summary.waitFor({ state: 'visible', timeout: 15000 });
  const text = normalize(await summary.textContent());
  assert.match(text, /^Not yet\b/, 'the verdict must come before the summary count: ' + text);
  assert.ok(text.includes('2 of 3 questions met'), 'the summary must count the met questions: ' + text);

  const rows = page.getByTestId('grade-question');
  await rows.first().waitFor({ state: 'visible', timeout: 10000 });
  const order = await page.evaluate(() => {
    const summaryElement = document.querySelector('[data-testid="grade-summary"]');
    const firstRow = document.querySelector('[data-testid="grade-question"]');
    if (!summaryElement || !firstRow) return null;
    return Boolean(summaryElement.compareDocumentPosition(firstRow) & Node.DOCUMENT_POSITION_FOLLOWING);
  });
  assert.equal(order, true, 'the summary must be the first line of the result');

  const detail = page.getByText('Every required point was checked.', { exact: true }).first();
  await detail.waitFor({ state: 'visible', timeout: 10000 });
  const below = await page.evaluate(() => {
    const detailElement = Array.from(document.querySelectorAll('*'))
      .find((element) => (element.textContent || '').trim() === 'Every required point was checked.' && element.children.length === 0);
    const rows = document.querySelectorAll('[data-testid="grade-question"]');
    if (!detailElement || rows.length === 0) return null;
    const last = rows[rows.length - 1];
    return Boolean(last.compareDocumentPosition(detailElement) & Node.DOCUMENT_POSITION_FOLLOWING);
  });
  assert.equal(below, true, 'the generic grader detail must be below the checklist');
  const muted = await detail.evaluate((element) => {
    let node = element;
    for (let depth = 0; depth < 4 && node; depth += 1) {
      if (node.classList && node.classList.contains('muted')) return true;
      node = node.parentElement;
    }
    return false;
  });
  assert.equal(muted, true, 'the generic grader detail must be muted');
}

async function confidenceSelection(page) {
  const buttons = page.locator('[data-testid^="confidence-"]');
  const count = await buttons.count();
  assert.ok(count > 0, 'the produce form must show confidence options');
  const flags = await buttons.evaluateAll((elements) =>
    elements.map((element) => ({
      pressed: element.getAttribute('aria-pressed'),
      ariaChecked: element.getAttribute('aria-checked'),
      dataSelected: element.getAttribute('data-selected'),
      dataChecked: element.getAttribute('data-checked'),
      checked: element instanceof HTMLInputElement ? element.checked : null,
      classes: String(element.className || ''),
    })),
  );
  return flags.some((flag) =>
    flag.pressed === 'true' ||
    flag.ariaChecked === 'true' ||
    flag.dataSelected === 'true' ||
    flag.dataChecked === 'true' ||
    flag.checked === true ||
    /\b(selected|is-selected|active|is-active)\b/.test(flag.classes),
  );
}

async function checkConfidence(page) {
  await walkToProduce(page);
  await fillAnswers(page, ANSWERS);

  const heading = page.getByText(/How sure are you\?/).first();
  await heading.waitFor({ state: 'visible', timeout: 10000 });

  const hint = page.getByTestId('confidence-hint');
  await hint.waitFor({ state: 'visible', timeout: 10000 });
  assert.equal(normalize(await hint.textContent()), CONFIDENCE_HINT, 'the confidence hint must be shown while nothing is chosen');
  assert.equal(await confidenceSelection(page), false, 'confidence must start with nothing selected');

  const check = page.getByTestId('check-answer-btn');
  assert.equal(await check.isDisabled(), true, 'Check answer must be disabled until a confidence is chosen');

  await page.getByTestId('confidence-solid').click({ timeout: 10000 });
  await waitUntil(async () => {
    const hints = page.getByTestId('confidence-hint');
    if ((await hints.count()) === 0) return true;
    return !(await hints.first().isVisible());
  }, 5000, 100, 'confidence hint to disappear');
  await waitUntil(() => check.isEnabled(), 5000, 100, 'Check answer to enable after choosing confidence');
}

async function readHonorCheckbox(page) {
  const boxes = await page.evaluate(() => {
    const visible = (element) => {
      const rect = element.getBoundingClientRect();
      const style = window.getComputedStyle(element);
      return rect.width > 0 && rect.height > 0 && style.display !== 'none' && style.visibility !== 'hidden';
    };
    return Array.from(document.querySelectorAll('input[type="checkbox"]'))
      .filter(visible)
      .map((element) => {
        let label = '';
        if (element.labels && element.labels.length > 0) {
          label = element.labels[0].innerText || element.labels[0].textContent || '';
        }
        let context = '';
        let node = element.parentElement;
        for (let depth = 0; depth < 4 && node; depth += 1) {
          const text = node.innerText || node.textContent || '';
          if (text.length > 0 && text.length < 400) {
            context = text;
            break;
          }
          node = node.parentElement;
        }
        return {
          label: String(label).replace(/\s+/g, ' ').trim(),
          context: String(context).replace(/\s+/g, ' ').trim(),
          checked: element.checked,
          tag: element.tagName,
        };
      });
  });
  assert.ok(boxes.length > 0, 'the closed-book form must show its honor checkbox');
  const pattern = /notes|honou?r|closed.book|assisted/i;
  const chosen = boxes.find((box) => pattern.test(box.label)) || boxes.find((box) => pattern.test(box.context)) || boxes[0];
  return {
    label: pattern.test(chosen.label) ? chosen.label : chosen.context || chosen.label,
    checked: chosen.checked,
    tag: chosen.tag,
  };
}

async function checkHonor(page) {
  await selectTask(page, 'How you study now');
  const ready = page.getByTestId('legacy-ready-btn');
  if (await ready.count()) {
    await ready.first().click({ timeout: 15000 }).catch(() => {});
  }
  await waitUntil(async () => {
    if ((await page.locator('input[type="checkbox"]').count()) > 0) return true;
    return (await page.getByTestId('closed-book-banner').count()) > 0;
  }, 20000, 200, 'the closed-book answer form');
  await waitUntil(async () => (await page.locator('input[type="checkbox"]').count()) > 0, 20000, 200, 'the honor checkbox');
  const box = await readHonorCheckbox(page);
  assert.equal(box.tag, 'INPUT', 'the honor control must stay a checkbox');
  assert.equal(box.label, HONOR_LABEL, 'the honor checkbox label must say what it changes');
  assert.equal(box.checked, false, 'the honor checkbox must keep its default');
}

async function checkSocratic(page) {
  await walkToProduce(page);
  await submitAnswers(page, [ANSWER_MISS, ANSWERS[1], ANSWERS[2]]);
  const input = page.getByTestId('socratic-input');
  await input.waitFor({ state: 'visible', timeout: 30000 });
  const tag = await input.evaluate((element) => element.tagName);
  const reply = page.getByTestId('socratic-reply');

  await input.fill('I think familiarity is the same as learning.');
  await input.press('Enter');
  await reply.first().waitFor({ state: 'visible', timeout: 60000 });
  await waitForText(reply.first(), /What changes when you close the book\?/, 60000, 'socratic reply after Enter');
  assert.equal(await input.inputValue().catch(() => ''), '', 'Enter must send and clear the socratic input');

  if (tag === 'TEXTAREA') {
    await input.fill('first line');
    await input.press('Shift+Enter');
    const value = await input.inputValue();
    assert.ok(value.includes('\n'), 'Shift+Enter must insert a new line in the socratic textarea');
  }

  await input.fill('DONE_NOW, I am ready to finish.');
  await input.press('Enter');
  const done = page.getByTestId('socratic-done');
  await done.waitFor({ state: 'visible', timeout: 60000 });
  assert.equal(normalize(await done.textContent()), SOCRATIC_DONE, 'the done message must replace the input');
  assert.equal(await page.getByTestId('socratic-input').count(), 0, 'the socratic input must be replaced when the coach is done');
  assert.equal(await page.getByTestId('socratic-send').count(), 0, 'the Send button must be replaced when the coach is done');
}

async function checkNextTask(page) {
  await walkToProduce(page);
  const grade = await submitAnswers(page, ANSWERS);
  const summary = page.getByTestId('grade-summary');
  await summary.waitFor({ state: 'visible', timeout: 15000 });
  await waitForText(summary, /^Passed\b/, 15000, 'a passed verdict');

  const next = page.getByTestId('grade-next-task');
  await next.waitFor({ state: 'visible', timeout: 10000 });
  assert.ok(normalize(await next.textContent()).includes('Next task'), 'the next-task button must read "Next task"');
  const nextClass = String((await next.getAttribute('class')) || '');
  assert.match(nextClass, /\bbtn-primary\b/, 'the next-task button must be primary');

  const again = page.getByRole('button', { name: /Answer again/i });
  assert.ok((await again.count()) > 0, 'Answer again must stay available after a pass');
  const againClass = String((await again.first().getAttribute('class')) || '');
  assert.ok(!/\bbtn-primary\b/.test(againClass), 'Answer again must stay secondary');

  await next.click();
  await waitUntil(async () => {
    if ((await page.getByTestId('legacy-iframe').count()) > 0) return true;
    if ((await page.getByTestId('legacy-ready-btn').count()) > 0) return true;
    return false;
  }, 20000, 200, 'the next todo task (the probe) to open');
  assert.equal(await page.getByTestId('step-produce').count(), 0, 'the lesson produce form must be replaced by the next task');
}

async function gradedChecks(browser, root, env) {
  const names = ['W1 item 1 follow-up question text', 'W1 item 2 question labels', 'W1 item 3 point rows'];
  let setupError = null;
  try {
    await withServer(
      root,
      env,
      'vault-followup',
      async (server) => {
        await withPage(browser, server, { viewport: VIEWPORT }, async (page) => {
          watchPage(page);
          await walkToProduce(page);
          await submitAnswers(page, [ANSWER_FOLLOWUP, ANSWERS[1], ANSWERS[2]]);
          const checks = [
            ['W1 item 1 follow-up question text', () => checkFollowupText(page)],
            ['W1 item 2 question labels', () => checkQuestionLabels(page)],
            ['W1 item 3 point rows', () => checkPointRows(page)],
          ];
          for (const [name, run] of checks) {
            try {
              await run();
              console.log('PASS ' + name);
            } catch (error) {
              console.log('FAIL ' + name + ': ' + reasonOf(error));
              process.exitCode = 1;
            }
          }
        });
      },
      async (vault) => {
        addThirdPoint(vault);
        setLongPrompt(vault);
      },
    );
  } catch (error) {
    setupError = error;
  }
  if (setupError) {
    for (const name of names) {
      console.log('FAIL ' + name + ': harness: ' + reasonOf(setupError));
      process.exitCode = 1;
    }
  }
}

async function partialCheck(browser, root, env) {
  const name = 'W1 item 4 summary line';
  try {
    await withServer(root, env, 'vault-summary', async (server) => {
      await withPage(browser, server, { viewport: VIEWPORT }, async (page) => {
        watchPage(page);
        await walkToProduce(page);
        await submitAnswers(page, [ANSWER_PARTIAL, ANSWERS[1], ANSWERS[2]]);
        await checkSummaryLine(page);
      });
    });
    console.log('PASS ' + name);
  } catch (error) {
    console.log('FAIL ' + name + ': ' + reasonOf(error));
    process.exitCode = 1;
  }
}

async function simpleCheck(browser, root, env, name, vaultName, fn) {
  try {
    await withServer(root, env, vaultName, async (server) => {
      await withPage(browser, server, { viewport: VIEWPORT }, async (page) => {
        watchPage(page);
        await fn(page);
      });
    });
    console.log('PASS ' + name);
  } catch (error) {
    console.log('FAIL ' + name + ': ' + reasonOf(error));
    process.exitCode = 1;
  }
}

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

  if (setupError) {
    for (const name of [
      'W1 item 1 follow-up question text',
      'W1 item 2 question labels',
      'W1 item 3 point rows',
      'W1 item 4 summary line',
      'W1 item 5 confidence hint',
      'W1 item 6 honor label',
      'W1 item 7 coach Enter and done',
      'W1 item 8 next task after pass',
    ]) {
      console.log('FAIL ' + name + ': harness: ' + reasonOf(setupError));
    }
    console.log('SKIP W1 item 2 recall row text: the template vault has no recall questions and its Recall check task is locked with no answer key, so a recall grade cannot be observed.');
    fs.rmSync(root, { recursive: true, force: true });
    process.exitCode = 1;
    return;
  }

  await gradedChecks(browser, root, env);
  console.log('SKIP W1 item 2 recall row text: the template vault has no recall questions and its Recall check task is locked with no answer key, so a recall grade cannot be observed.');
  await partialCheck(browser, root, env);
  await simpleCheck(browser, root, env, 'W1 item 5 confidence hint', 'vault-confidence', checkConfidence);
  await simpleCheck(browser, root, env, 'W1 item 6 honor label', 'vault-honor', checkHonor);
  await simpleCheck(browser, root, env, 'W1 item 7 coach Enter and done', 'vault-socratic', checkSocratic);
  await simpleCheck(browser, root, env, 'W1 item 8 next task after pass', 'vault-next', checkNextTask);

  if (browser) await browser.close().catch(() => {});
  fs.rmSync(root, { recursive: true, force: true });
}

await main();
