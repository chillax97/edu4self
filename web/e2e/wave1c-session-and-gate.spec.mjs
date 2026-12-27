import assert from 'node:assert/strict';
import fs from 'node:fs';
import os from 'node:os';
import path from 'node:path';
import { freePort, initVault, launchBrowser, run, startServer, stopServer } from './harness.mjs';

const VIEWPORT = { width: 1440, height: 900 };
const LESSON_TITLE = 'Retrieval beats rereading';
const UNCHECKED_LINE = "This lesson hasn't been checked yet.";
const GATE_NOTE = 'No model was available.';

const delay = (ms) => new Promise((resolve) => setTimeout(resolve, ms));

function base(port) {
  return 'http://127.0.0.1:' + port + '/';
}

function reasonOf(error) {
  const message = error && error.message ? error.message : String(error);
  return message.replace(/\s+/g, ' ').slice(0, 2000);
}

function buildEnv(root) {
  return {
    ...process.env,
    EDU4SELF_CLAUDE: path.join(root, 'missing-claude'),
    EDU4SELF_CODEX: path.join(root, 'missing-codex'),
    EDU4SELF_GEMINI: path.join(root, 'missing-gemini'),
    EDU4SELF_LLM_CONFIG: path.join(root, 'cfg', 'llm.json'),
    EDU4SELF_CONFIG_HOME: path.join(root, 'cfg'),
    EDU4SELF_NO_UPDATE_CHECK: '1',
  };
}

function normalize(text) {
  return String(text === null || text === undefined ? '' : text).replace(/\s+/g, ' ').trim();
}

async function waitFor(check, message, timeoutMs = 20000) {
  const end = Date.now() + timeoutMs;
  let lastError = null;
  while (Date.now() < end) {
    try {
      const value = await check();
      if (value) return value;
      lastError = null;
    } catch (error) {
      lastError = error;
    }
    await delay(100);
  }
  throw new Error(message + (lastError ? ' (last error: ' + reasonOf(lastError) + ')' : ''));
}

function writeJson(file, value) {
  fs.mkdirSync(path.dirname(file), { recursive: true });
  fs.writeFileSync(file, JSON.stringify(value, null, 1) + '\n');
}

function seedGateError(vault) {
  writeJson(path.join(vault, '_system', 'gate', 'hlw-lesson-01.json'), {
    task: 'hlw-lesson-01',
    at: '2026-12-12T09:00:00+00:00',
    status: 'error',
    exercise: null,
    key_audit: null,
    problems: [],
    notes: [GATE_NOTE],
  });
}

async function withServer(root, env, name, seed, fn) {
  const vault = path.join(root, name);
  const port = await freePort();
  initVault(vault, port, env, { name: 'Kim' });
  if (seed) seed(vault);
  const server = await startServer(vault, port, env);
  try {
    return await fn({ vault, port, url: base(port) });
  } finally {
    await stopServer(server);
  }
}

async function withPage(browser, server, fn) {
  const context = await browser.newContext({ viewport: VIEWPORT });
  try {
    const page = await context.newPage();
    await page.goto(server.url, { waitUntil: 'load' });
    return await fn(page);
  } finally {
    await context.close().catch(() => {});
  }
}

async function openTab(page, testId, viewTestId) {
  const tab = page.getByTestId(testId);
  await tab.waitFor({ state: 'visible', timeout: 30000 });
  await tab.click();
  await page.getByTestId(viewTestId).waitFor({ state: 'visible', timeout: 20000 });
}

async function tabSelected(page, id) {
  return (await page.getByTestId(id).getAttribute('aria-selected')) === 'true';
}

async function wrapupThenLessonFromTopics(browser, root, env) {
  await withServer(root, env, 'vault-w1c-wrapup-lesson', null, async (server) => {
    await withPage(browser, server, async (page) => {
      await openTab(page, 'nav-session', 'session-topic');
      const wrapup = page.getByTestId('rail-wrapup');
      await wrapup.waitFor({ state: 'visible', timeout: 20000 });
      await wrapup.click();
      await waitFor(() => tabSelected(page, 'rail-wrapup'), 'Wrap-up to be the open tab');
      await page.getByTestId('nav-topics').click();
      await page.getByTestId('topics-view').waitFor({ state: 'visible', timeout: 20000 });
      const row = page.locator('.queue-item').filter({ hasText: LESSON_TITLE }).first();
      await row.waitFor({ state: 'visible', timeout: 20000 });
      const start = row.getByRole('button', { name: /^(Start|Open|Begin|Continue)$/i }).first();
      await start.waitFor({ state: 'visible', timeout: 20000 });
      await start.click();
      await page.getByTestId('session-topic').waitFor({ state: 'visible', timeout: 20000 });
      await waitFor(() => tabSelected(page, 'rail-unit'), 'Active Unit to be the open tab');
      assert.equal(await tabSelected(page, 'rail-wrapup'), false, 'opening a lesson must leave Wrap-up behind');
      await page.getByTestId('legacy-ready-btn').waitFor({ state: 'visible', timeout: 20000 });
    });
  });
}

async function errorGateUncheckedAndStartable(browser, root, env) {
  await withServer(root, env, 'vault-w1c-gate-error', seedGateError, async (server) => {
    await withPage(browser, server, async (page) => {
      await openTab(page, 'nav-topics', 'topics-view');
      const row = page.locator('.queue-item').filter({ hasText: LESSON_TITLE }).first();
      await row.waitFor({ state: 'visible', timeout: 20000 });
      await waitFor(async () => normalize(await row.innerText()).includes(UNCHECKED_LINE),
        'the unchecked line "' + UNCHECKED_LINE + '"');
      const start = row.getByRole('button', { name: /^(Start|Open|Begin|Continue)$/i }).first();
      assert.equal(await start.count(), 1, 'the lesson must stay startable');
      assert.equal(await start.isEnabled(), true, 'an unchecked lesson must not be held back');
      const response = await fetch(new URL('api/unit?task=hlw-lesson-01', server.url));
      assert.equal(response.status, 200, 'an unchecked lesson unit must answer 200, not 409');
      await start.click();
      await page.getByTestId('session-topic').waitFor({ state: 'visible', timeout: 20000 });
      await page.getByTestId('legacy-ready-btn').waitFor({ state: 'visible', timeout: 20000 });
    });
  });
}

const TEST_NAMES = [
  'W1C.9 opening a lesson from Topics after Wrap-up shows lesson mode',
  'W1C.8 an error gate record shows the unchecked line and leaves the lesson startable',
];

async function main() {
  const root = fs.mkdtempSync(path.join(os.tmpdir(), 'edu4self-wave1c-'));
  let browser = null;
  let env = null;
  let setupError = null;
  try {
    env = buildEnv(root);
    browser = await launchBrowser();
  } catch (error) {
    setupError = error;
  }

  const tests = [
    [TEST_NAMES[0], () => wrapupThenLessonFromTopics(browser, root, env)],
    [TEST_NAMES[1], () => errorGateUncheckedAndStartable(browser, root, env)],
  ];

  let passed = 0;
  if (setupError) {
    for (const name of TEST_NAMES) {
      console.log('FAIL ' + name + ': harness: ' + reasonOf(setupError));
    }
  } else {
    for (const [name, runTest] of tests) {
      try {
        await runTest();
        passed += 1;
        console.log('PASS ' + name);
      } catch (error) {
        console.log('FAIL ' + name + ': ' + reasonOf(error));
      }
    }
  }
  fs.rmSync(root, { recursive: true, force: true });
  console.log(passed + '/' + TEST_NAMES.length + ' PASS');
  if (passed !== TEST_NAMES.length) process.exitCode = 1;
}

await run(main);
