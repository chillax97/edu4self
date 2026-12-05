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
const STUB_DELAY = 1500;

const HINT = 'Write a prediction to unlock Reveal.';
const NO_ANSWER = 'Pick or type an answer first.';
const FADED_EXPLAIN = 'Retrieval strength is what fades quickly.';
const CLOSED_TITLE = 'Earlier steps are put away while you answer.';
const PREDICT = 'I expect the second reading to help only a little.';
const PREDICT_DRAFT = 'DRAFT-PREDICT-TEXT';
const PRODUCE_DRAFTS = ['DRAFT-PRODUCE-ONE', 'DRAFT-PRODUCE-TWO', 'DRAFT-PRODUCE-THREE'];
const RECALL_DRAFT = 'DRAFT-RECALL-TEXT';
const RECALL_QUESTION = 'Explain storage strength in your own words.';
const RECALL_ID = 'recall-draft-1';
const RECALL_SOURCE = 'hlw-recall-source';
const NEXT_TASK_PROMPT = 'SPACING-PROMPT';

const ANSWERS = [
  'Retrieval strength is how easily an idea comes to mind right now. Storage strength is how deeply it is learned and how well it lasts.',
  'Rereading raises retrieval strength, so the page feels familiar and easy, but it barely moves storage strength, so the feeling of knowing misleads.',
  'I will close my notes and write down what I remember before checking, twice this week while studying.',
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

function readState(vault) {
  return JSON.parse(fs.readFileSync(path.join(vault, '_system', 'state.json'), 'utf8'));
}

function writeState(vault, state) {
  fs.writeFileSync(path.join(vault, '_system', 'state.json'), JSON.stringify(state, null, 1));
}

function topicOf(state) {
  return state.topics.find((topic) => topic.id === 'how-learning-works');
}

function prepareRecallSource(vault) {
  const state = readState(vault);
  const topic = topicOf(state);
  topic.queue.push({
    id: RECALL_SOURCE,
    kind: 'reading',
    status: 'done',
    label: 'Reference reading',
    title: 'Reference reading',
  });
  state.recall = [
    {
      id: RECALL_ID,
      q: RECALL_QUESTION,
      from: RECALL_SOURCE,
      added: '2026-01-01',
    },
  ];
  writeState(vault, state);
}

function prepareSecondUnit(vault) {
  const topicDir = path.join(vault, 'how-learning-works');
  const unit = {
    schema: 1,
    id: 'hlw-lesson-02',
    topic: 'how-learning-works',
    title: 'Spacing beats cramming',
    minutes: 5,
    steps: [
      {
        kind: 'predict',
        title: 'Before you read',
        prompt: NEXT_TASK_PROMPT + ': when should the second study session happen?',
        reveal: 'Later, after some forgetting, so the second session has to work for its answer.',
      },
      {
        kind: 'explain',
        heading: 'Space it out',
        body: 'Spreading practice over days beats cramming it into one sitting.',
      },
    ],
  };
  fs.writeFileSync(path.join(topicDir, 'units', 'hlw-lesson-02.json'), JSON.stringify(unit, null, 1));
  const state = readState(vault);
  const topic = topicOf(state);
  topic.queue.splice(1, 0, {
    id: 'hlw-lesson-02',
    kind: 'lesson',
    status: 'todo',
    label: 'Lesson 02',
    title: 'Spacing beats cramming',
    why: 'Spacing your practice over days beats cramming it into one sitting.',
    unit: 'how-learning-works/units/hlw-lesson-02.json',
    effort: '5 min',
    submit: { type: 'answers', intro: 'Answer from memory.', fields: ['What is spacing?'] },
  });
  writeState(vault, state);
}

async function withServer(root, env, name, prepare, fn) {
  const vault = path.join(root, name);
  const port = await freePort();
  initVault(vault, port, env);
  if (prepare) prepare(vault);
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

async function openUnit(page) {
  const predict = page.getByTestId('step-predict');
  try {
    await predict.waitFor({ state: 'visible', timeout: 10000 });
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

async function answerPrediction(page) {
  await page.getByTestId('predict-input').fill(PREDICT);
  const reveal = page.getByTestId('predict-reveal');
  await waitUntil(() => reveal.isEnabled(), 10000, 100, 'predict reveal to enable after typing');
  await reveal.click();
  await next(page);
}

async function advanceToFaded(page) {
  await openUnit(page);
  await answerPrediction(page);
  await page.getByTestId('step-explain').waitFor({ state: 'visible', timeout: 15000 });
  await next(page);
  await page.getByTestId('step-worked').waitFor({ state: 'visible', timeout: 15000 });
  await next(page);
  await page.getByTestId('step-faded').waitFor({ state: 'visible', timeout: 15000 });
}

async function answerFaded(page) {
  const radios = page.locator('[data-testid="step-faded"] input[type="radio"]');
  if (await radios.count()) {
    try {
      await radios.first().check({ timeout: 3000 });
    } catch {
      await radios.first().click({ force: true }).catch(() => {});
    }
  } else {
    const texts = page.locator('[data-testid="step-faded"] input[type="text"], [data-testid="step-faded"] textarea, [data-testid="step-faded"] input[type="number"]');
    assert.ok((await texts.count()) > 0, 'the faded step must offer a way to answer');
    await texts.first().fill('0');
  }
  await page.getByTestId('faded-check-btn').click();
  await delay(300);
}

async function advanceToProduce(page) {
  await advanceToFaded(page);
  await answerFaded(page);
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
  const confidence = page.getByTestId('confidence-solid');
  if (await confidence.count()) await confidence.click({ timeout: 10000 });
  await page.getByTestId('check-answer-btn').click();
  const grade = page.getByTestId('grade-result');
  await grade.waitFor({ state: 'visible', timeout: 60000 });
  return grade;
}

async function storageText(page) {
  return page.evaluate(() => {
    const parts = [];
    for (let index = 0; index < window.localStorage.length; index += 1) {
      const key = window.localStorage.key(index);
      parts.push(key);
      parts.push(String(window.localStorage.getItem(key)));
    }
    return parts.join('\n');
  });
}

function fieldWithQuestion(page, question) {
  return page.locator('label.field').filter({ hasText: question }).first().locator('textarea');
}

async function predictHint(browser, root, env) {
  await withServer(root, env, 'vault-predict-hint', null, async (server) => {
    await withPage(browser, server, { viewport: VIEWPORT }, async (page) => {
      watchPage(page);
      await openUnit(page);
      const input = page.getByTestId('predict-input');
      const hint = page.getByTestId('predict-hint');
      await hint.waitFor({ state: 'visible', timeout: 15000 });
      assert.equal((await hint.textContent() || '').trim(), HINT, 'the predict hint must carry the exact text');
      const layout = await page.evaluate(() => {
        const box = document.querySelector('[data-testid="predict-input"]');
        const line = document.querySelector('[data-testid="predict-hint"]');
        if (!box || !line) return null;
        return { boxBottom: box.getBoundingClientRect().bottom, lineTop: line.getBoundingClientRect().top };
      });
      assert.ok(layout !== null, 'the predict input and hint must both be in the page');
      assert.ok(layout.lineTop >= layout.boxBottom - 8, 'the predict hint must sit under the prediction box; box bottom ' + layout.boxBottom + ', hint top ' + layout.lineTop);
      await input.fill(PREDICT_DRAFT);
      await waitUntil(async () => (await hint.count()) === 0 || !(await hint.first().isVisible()), 5000, 100, 'the predict hint to disappear once text is typed');
    });
  });
}

async function fadedNoAnswerGate(browser, root, env) {
  await withServer(root, env, 'vault-faded-gate', null, async (server) => {
    await withPage(browser, server, { viewport: VIEWPORT }, async (page) => {
      watchPage(page);
      await advanceToFaded(page);
      await page.getByTestId('faded-check-btn').click();
      const message = page.getByText(NO_ANSWER, { exact: false }).first();
      await message.waitFor({ state: 'visible', timeout: 8000 });
      const fadedText = (await page.getByTestId('step-faded').textContent()) || '';
      assert.ok(!fadedText.includes(FADED_EXPLAIN), 'the explanation must not appear before a real answer is checked');
      assert.ok(!/Correct|Not yet|the answer is option/i.test(fadedText), 'the right answer must not be revealed before a real answer is checked');
      await answerFaded(page);
      await waitForText(page.getByTestId('step-faded'), new RegExp(FADED_EXPLAIN.replace(/[.*+?^${}()|[\]\\]/g, '\\$&')), 10000, 'the faded explanation after a real answer');
    });
  });
}

async function closedBookBackButton(browser, root, env) {
  await withServer(root, env, 'vault-closed-book', null, async (server) => {
    await withPage(browser, server, { viewport: VIEWPORT }, async (page) => {
      watchPage(page);
      await advanceToProduce(page);
      const prev = page.getByTestId('step-prev');
      await prev.waitFor({ state: 'visible', timeout: 10000 });
      assert.equal(await prev.isDisabled(), true, 'Back must be disabled on the closed-book produce step');
      assert.equal(await prev.getAttribute('title'), CLOSED_TITLE, 'Back must explain why it is disabled');
      await submitAnswers(page, ANSWERS);
      await waitUntil(() => prev.isEnabled(), 15000, 200, 'Back to be enabled once the answer is graded');
    });
  });
}

async function draftsSurvive(browser, root, env) {
  await withServer(root, env, 'vault-drafts', prepareRecallSource, async (server) => {
    await withPage(browser, server, { viewport: VIEWPORT }, async (page) => {
      const errors = [];
      page.on('pageerror', (error) => errors.push(String(error)));
      await openUnit(page);
      const input = page.getByTestId('predict-input');
      await input.fill(PREDICT_DRAFT);
      await delay(500);
      assert.equal(await input.inputValue(), PREDICT_DRAFT, 'typing must still work when localStorage is blocked');
      assert.equal(errors.length, 0, 'blocked localStorage must not raise a page error: ' + errors.join(' | '));
    }, async (context) => {
      await context.addInitScript(() => {
        Object.defineProperty(window, 'localStorage', {
          configurable: true,
          get() {
            throw new Error('localStorage is blocked in this test');
          },
        });
      });
    });

    await withPage(browser, server, { viewport: VIEWPORT }, async (page) => {
      watchPage(page);
      await openUnit(page);
      await page.getByTestId('predict-input').fill(PREDICT_DRAFT);
      await page.getByTestId('nav-topics').click();
      await page.getByTestId('milestone-path').waitFor({ state: 'visible', timeout: 20000 });
      await page.getByTestId('nav-session').click();
      await page.getByTestId('predict-input').waitFor({ state: 'visible', timeout: 20000 });
      assert.equal(await page.getByTestId('predict-input').inputValue(), PREDICT_DRAFT, 'the prediction draft must survive a Session to Skill Map round trip');
      await waitUntil(async () => {
        const saved = await storageText(page);
        return saved.includes(PREDICT_DRAFT) && saved.includes('hlw-lesson-01');
      }, 5000, 100, 'the prediction draft to be stored under the task id');

      await answerPrediction(page);
      await page.getByTestId('step-explain').waitFor({ state: 'visible', timeout: 15000 });
      await next(page);
      await page.getByTestId('step-worked').waitFor({ state: 'visible', timeout: 15000 });
      await next(page);
      await page.getByTestId('step-faded').waitFor({ state: 'visible', timeout: 15000 });
      await page.getByTestId('nav-topics').click();
      await page.getByTestId('milestone-path').waitFor({ state: 'visible', timeout: 20000 });
      await page.getByTestId('nav-session').click();
      await page.getByTestId('step-faded').waitFor({ state: 'visible', timeout: 20000 });
      await answerFaded(page);
      await next(page);
      await page.getByTestId('step-produce').waitFor({ state: 'visible', timeout: 15000 });

      const areas = page.locator('[data-testid="step-produce"] textarea');
      assert.ok((await areas.count()) >= PRODUCE_DRAFTS.length, 'the produce step must show its answer fields');
      for (let index = 0; index < PRODUCE_DRAFTS.length; index += 1) {
        await areas.nth(index).fill(PRODUCE_DRAFTS[index]);
      }
      await waitUntil(async () => {
        const stored = await storageText(page);
        return stored.includes(PRODUCE_DRAFTS[0]) && stored.includes('hlw-lesson-01');
      }, 5000, 100, 'produce answers to be stored under the task id');

      await page.getByTestId('nav-topics').click();
      await page.getByTestId('milestone-path').waitFor({ state: 'visible', timeout: 20000 });
      await page.getByTestId('nav-session').click();
      await page.getByTestId('step-produce').waitFor({ state: 'visible', timeout: 20000 });
      for (let index = 0; index < PRODUCE_DRAFTS.length; index += 1) {
        assert.equal(await areas.nth(index).inputValue(), PRODUCE_DRAFTS[index], 'produce answer ' + (index + 1) + ' must survive a Session to Skill Map round trip');
      }

      await page.reload({ waitUntil: 'load' });
      await delay(1200);
      await page.getByTestId('rail-unit').click();
      await page.getByTestId('step-produce').waitFor({ state: 'visible', timeout: 20000 });
      for (let index = 0; index < PRODUCE_DRAFTS.length; index += 1) {
        assert.equal(await areas.nth(index).inputValue(), PRODUCE_DRAFTS[index], 'produce answer ' + (index + 1) + ' must survive a reload');
      }

      const confidence = page.getByTestId('confidence-solid');
      if (await confidence.count()) await confidence.click({ timeout: 10000 });
      await page.getByTestId('check-answer-btn').click();
      await page.getByTestId('grade-result').waitFor({ state: 'visible', timeout: 60000 });
      await waitUntil(async () => !(await storageText(page)).includes(PRODUCE_DRAFTS[0]), 15000, 200, 'the graded produce draft to be cleared');

      await page.getByTestId('rail-recall').click();
      const recallArea = fieldWithQuestion(page, RECALL_QUESTION);
      await recallArea.waitFor({ state: 'visible', timeout: 15000 });
      await recallArea.fill(RECALL_DRAFT);
      await waitUntil(async () => {
        const recalled = await storageText(page);
        return recalled.includes(RECALL_DRAFT) && recalled.includes(RECALL_ID);
      }, 5000, 100, 'the recall draft to be stored under the recall item id');

      await page.getByTestId('nav-topics').click();
      await page.getByTestId('milestone-path').waitFor({ state: 'visible', timeout: 20000 });
      await page.getByTestId('nav-session').click();
      await page.getByTestId('rail-recall').click();
      await fieldWithQuestion(page, RECALL_QUESTION).waitFor({ state: 'visible', timeout: 20000 });
      assert.equal(await fieldWithQuestion(page, RECALL_QUESTION).inputValue(), RECALL_DRAFT, 'the recall draft must survive a Session to Skill Map round trip');

      await page.reload({ waitUntil: 'load' });
      await delay(1200);
      await page.getByTestId('rail-recall').click();
      await fieldWithQuestion(page, RECALL_QUESTION).waitFor({ state: 'visible', timeout: 20000 });
      assert.equal(await fieldWithQuestion(page, RECALL_QUESTION).inputValue(), RECALL_DRAFT, 'the recall draft must survive a reload');
    });
  });
}

async function wrapupNextTask(browser, root, env) {
  await withServer(root, env, 'vault-wrapup', prepareSecondUnit, async (server) => {
    await withPage(browser, server, { viewport: VIEWPORT }, async (page) => {
      watchPage(page);
      await advanceToProduce(page);
      await submitAnswers(page, ANSWERS);
      await page.getByTestId('rail-wrapup').click();
      const button = page.getByTestId('wrapup-next-task');
      await button.waitFor({ state: 'visible', timeout: 15000 });
      await waitUntil(async () => {
        const text = (await button.textContent()) || '';
        return /Start next task/i.test(text) && text.includes('Spacing beats cramming');
      }, 15000, 200, 'Start next task to point at the queued lesson');
      const label = (await button.textContent()) || '';
      assert.match(label, /Start next task/i, 'the wrap-up button must offer the next task');
      await button.click();
      await waitUntil(async () => (await page.getByTestId('rail-unit').getAttribute('aria-selected')) === 'true', 15000, 100, 'the Active Unit tab to be selected');
      await page.getByTestId('step-predict').waitFor({ state: 'visible', timeout: 20000 });
      const firstStep = (await page.getByTestId('step-predict').textContent()) || '';
      assert.ok(firstStep.includes(NEXT_TASK_PROMPT), 'the Active Unit must show the next task\'s first step; got ' + firstStep.slice(0, 400));
      assert.notEqual(await page.getByTestId('rail-wrapup').getAttribute('aria-selected'), 'true', 'the Wrap-up tab must be left behind');
    });
  });
}

const CHECKS = [
  ['1. predict hint', predictHint],
  ['2. faded empty-answer gate', fadedNoAnswerGate],
  ['3. closed-book back button', closedBookBackButton],
  ['4. drafts across tabs and reload', draftsSurvive],
  ['5. wrap-up start next task', wrapupNextTask],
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

  let passed = 0;
  let failed = 0;
  if (setupError) {
    for (const [name] of CHECKS) {
      console.log('FAIL ' + name + ': harness: ' + reasonOf(setupError));
    }
    failed = CHECKS.length;
  } else {
    for (const [name, run] of CHECKS) {
      try {
        await run(browser, root, env);
        passed += 1;
        console.log('PASS ' + name);
      } catch (error) {
        failed += 1;
        console.log('FAIL ' + name + ': ' + reasonOf(error));
      }
    }
    if (browser) await browser.close().catch(() => {});
    browser = null;
  }
  if (browser) await browser.close().catch(() => {});
  fs.rmSync(root, { recursive: true, force: true });
  console.log(passed + '/' + CHECKS.length + ' PASS');
  if (failed > 0) process.exitCode = 1;
}

await main();
