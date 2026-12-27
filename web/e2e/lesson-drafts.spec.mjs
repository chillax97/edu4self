import assert from 'node:assert/strict';
import fs from 'node:fs';
import os from 'node:os';
import path from 'node:path';
import { freePort, initVault, launchBrowser, openAnswerForm, run, startServer, stopServer } from './harness.mjs';

const VIEWPORT = { width: 1440, height: 900 };
const STUB_DELAY = 1500;

const PRODUCE_DRAFTS = ['DRAFT-PRODUCE-ONE', 'DRAFT-PRODUCE-TWO', 'DRAFT-PRODUCE-THREE'];
const RECALL_DRAFT = 'DRAFT-RECALL-TEXT';
const RECALL_QUESTION = 'Explain storage strength in your own words.';
const RECALL_ID = 'recall-draft-1';
const RECALL_SOURCE = 'hlw-recall-source';
const NEXT_TASK_PROMPT = 'SPACING-PROMPT';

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
import { readFileSync, writeSync } from "node:fs";
const args = process.argv.slice(2);
const out = (value) => { writeSync(1, JSON.stringify(value) + "\\n"); process.exit(0); };
if (args.includes("--help") || args.includes("-h")) { writeSync(1, "Usage: claude [options]\\n"); process.exit(0); }
if (args.includes("--version")) { writeSync(1, "fake-claude 1.0.0\\n"); process.exit(0); }
if (args[0] === "auth" && args[1] === "status") { out({ loggedIn: true }); }
let stdinText = ""; try { stdinText = readFileSync(0, "utf8"); } catch { stdinText = ""; } const prompt = args.join("\\n") + "\\n" + stdinText;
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
const reply = grade(all(), null);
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

function prepareSecondLesson(vault) {
  const topicDir = path.join(vault, 'how-learning-works');
  fs.writeFileSync(
    path.join(topicDir, 'lessons', '0002-spacing.html'),
    '<!doctype html><html><body><h1>Spacing beats cramming</h1><p>' +
      NEXT_TASK_PROMPT + ': when should the second study session happen?</p></body></html>',
  );
  const state = readState(vault);
  const topic = topicOf(state);
  topic.queue.splice(1, 0, {
    id: 'hlw-lesson-02',
    kind: 'lesson',
    status: 'todo',
    label: 'Lesson 02',
    title: 'Spacing beats cramming',
    why: 'Spacing your practice over days beats cramming it into one sitting.',
    href: '/vault/how-learning-works/lessons/0002-spacing.html',
    effort: '5 min',
    submit: { type: 'answers', intro: 'Answer from memory.', fields: ['What is spacing?'] },
  });
  writeState(vault, state);
}

async function withServer(root, env, name, prepare, fn) {
  const vault = path.join(root, name);
  const port = await freePort();
  initVault(vault, port, env, { name: 'Kim' });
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

function assertNoErrors(watch, where) {
  assert.equal(watch.consoleErrors.length, 0, where + ': console errors: ' + watch.consoleErrors.join(' | '));
  assert.equal(watch.failed.length, 0, where + ': failed requests: ' + watch.failed.join(' | '));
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

async function answerDraftsSurviveBlockedStorage(browser, root, env) {
  await withServer(root, env, 'vault-drafts-blocked', null, async (server) => {
    await withPage(browser, server, { viewport: VIEWPORT }, async (page) => {
      const errors = [];
      page.on('pageerror', (error) => errors.push(String(error)));
      await openAnswerForm(page);
      const area = page.locator('[data-testid="step-produce"] textarea').first();
      await area.fill(PRODUCE_DRAFTS[0]);
      await delay(500);
      assert.equal(await area.inputValue(), PRODUCE_DRAFTS[0], 'typing must still work when localStorage is blocked');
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
  });
}

async function draftsSurvive(browser, root, env) {
  await withServer(root, env, 'vault-drafts', prepareRecallSource, async (server) => {
    await withPage(browser, server, { viewport: VIEWPORT }, async (page) => {
      watchPage(page);
      await openAnswerForm(page);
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
      await openAnswerForm(page);
      for (let index = 0; index < PRODUCE_DRAFTS.length; index += 1) {
        assert.equal(await areas.nth(index).inputValue(), PRODUCE_DRAFTS[index], 'produce answer ' + (index + 1) + ' must survive a Session to Skill Map round trip');
      }

      await page.reload({ waitUntil: 'load' });
      await delay(1200);
      await openAnswerForm(page);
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
  await withServer(root, env, 'vault-wrapup', prepareSecondLesson, async (server) => {
    await withPage(browser, server, { viewport: VIEWPORT }, async (page) => {
      const watch = watchPage(page);
      await openAnswerForm(page);
      await submitAnswers(page, [
        'Retrieval strength is how easily an idea comes to mind right now. Storage strength is how deeply it is learned and how well it lasts.',
        'Rereading raises retrieval strength, so the page feels familiar and easy, but it barely moves storage strength, so the feeling of knowing misleads.',
        'I will close my notes and write down what I remember before checking, twice this week while studying.',
      ]);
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
      const frame = page.getByTestId('legacy-iframe');
      await frame.waitFor({ state: 'visible', timeout: 20000 });
      await waitUntil(
        async () => String((await frame.getAttribute('src')) || '').includes('0002-spacing.html'),
        15000,
        100,
        'the Active Unit to open the next task\'s lesson page',
      );
      const src = String(await frame.getAttribute('src'));
      assert.ok(src.includes('0002-spacing.html'), 'the Active Unit must open the next task\'s lesson page; got ' + src);
      assert.notEqual(await page.getByTestId('rail-wrapup').getAttribute('aria-selected'), 'true', 'the Wrap-up tab must be left behind');
      assertNoErrors(watch, 'wrap-up next task');
    });
  });
}

const CHECKS = [
  ['1. drafts survive blocked localStorage', answerDraftsSurviveBlockedStorage],
  ['2. drafts across tabs and reload', draftsSurvive],
  ['3. wrap-up start next task', wrapupNextTask],
];

async function main() {
  const root = fs.mkdtempSync(path.join(os.tmpdir(), 'edu4self-e2e-'));
  let browser = null;
  let env = null;
  let setupError = null;
  try {
    const fake = writeFakeClaude(path.join(root, 'bin'));
    env = buildEnv(root, fake);
    browser = await launchBrowser();
  } catch (error) {
    setupError = error;
  }

  let passed = 0;
  let failed = 0;
  for (const [name, check] of CHECKS) {
    try {
      if (setupError) throw setupError;
      await check(browser, root, env);
      passed += 1;
      console.log('PASS ' + name);
    } catch (error) {
      failed += 1;
      console.log('FAIL ' + name + ': ' + ((error && error.message) || String(error)));
    }
  }
  if (browser) await browser.close().catch(() => {});
  fs.rmSync(root, { recursive: true, force: true });
  console.log(passed + '/' + (passed + failed) + ' PASS');
  if (failed !== 0) process.exitCode = 1;
}

await run(main);
