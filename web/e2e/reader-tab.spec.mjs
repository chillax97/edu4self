import assert from 'node:assert/strict';
import fs from 'node:fs';
import os from 'node:os';
import path from 'node:path';
import { freePort, initVault, launchBrowser, run, startServer, stopServer } from './harness.mjs';

const VIEWPORT = { width: 1440, height: 900 };
const LESSON_ID = 'hlw-lesson-01';
const LESSON_TITLE = 'Retrieval beats rereading';
const PARAGRAPH = 'Rereading raises retrieval strength.';
const EXPLANATION =
  'It means the page feels easy and known right now. Example: a page you have just read feels familiar, yet a week later you cannot say what it said.';
const NOT_ON_PLAN = 'This lesson is not on your plan.';

const FAKE_SOURCE = `
import { readFileSync, writeSync } from "node:fs";
const args = process.argv.slice(2);
const out = (value) => { writeSync(1, JSON.stringify(value) + "\\n"); process.exit(0); };
if (args.includes("--help") || args.includes("-h")) { writeSync(1, "Usage: claude [options]\\n"); process.exit(0); }
if (args.includes("--version")) { writeSync(1, "fake-claude 1.0.0\\n"); process.exit(0); }
if (args[0] === "auth" && args[1] === "status") { out({ loggedIn: true }); }
const envelope = (structured_output) => ({ type: "result", subtype: "success", is_error: false, session_id: "e2e", structured_output });
let stdinText = ""; try { stdinText = readFileSync(0, "utf8"); } catch { stdinText = ""; } const prompt = args.join("\\n") + "\\n" + stdinText;
if (prompt.indexOf("selected a passage") >= 0) { out(envelope({ explanation: ${JSON.stringify(EXPLANATION)} })); }
out(envelope({}));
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

function reasonOf(error) {
  const message = error && error.message ? error.message : String(error);
  return message.replace(/\s+/g, ' ').slice(0, 2000);
}

function dropUnit(vault) {
  const statePath = path.join(vault, '_system', 'state.json');
  const state = JSON.parse(fs.readFileSync(statePath, 'utf8'));
  for (const topic of state.topics || []) {
    for (const task of topic.queue || []) {
      if (task.href === '/vault/how-learning-works/lessons/0001-retrieval-beats-rereading.html') {
        delete task.unit;
      }
    }
  }
  fs.writeFileSync(statePath, JSON.stringify(state, null, 1));
}

async function withPage(browser, server, fn) {
  const context = await browser.newContext({ viewport: VIEWPORT });
  try {
    const page = await context.newPage();
    const errors = [];
    page.on('pageerror', (error) => errors.push(String(error)));
    await page.goto(server.url, { waitUntil: 'load' });
    return await fn({ page, errors });
  } finally {
    await context.close().catch(() => {});
  }
}

async function openLessonCard(page) {
  await page.getByTestId('nav-topics').click();
  await page.getByTestId('topics-view').waitFor({ state: 'visible', timeout: 20000 });
  const row = page.locator('.queue-item').filter({ hasText: LESSON_TITLE }).first();
  await row.getByRole('button', { name: /start|open/i }).click();
  await page.getByTestId('legacy-iframe').waitFor({ state: 'visible', timeout: 20000 });
}

async function lessonFrame(page) {
  const iframe = page.getByTestId('legacy-iframe');
  await iframe.waitFor({ state: 'visible', timeout: 20000 });
  const handle = await iframe.elementHandle();
  assert.ok(handle !== null, 'the reader must render the lesson iframe');
  const frame = await handle.contentFrame();
  assert.ok(frame !== null, 'the lesson iframe must load a document');
  await frame.waitForSelector('h1', { timeout: 20000 });
  return frame;
}

async function selectParagraph(frame) {
  const found = await frame.evaluate((needle) => {
    const paragraph = [...document.querySelectorAll('p')].find((el) => (el.textContent || '').includes(needle));
    if (!paragraph) return false;
    paragraph.setAttribute('data-e2e-selected', '1');
    paragraph.scrollIntoView({ block: 'center' });
    const range = document.createRange();
    range.selectNodeContents(paragraph);
    const selection = window.getSelection();
    selection.removeAllRanges();
    selection.addRange(range);
    document.dispatchEvent(new MouseEvent('mouseup', { bubbles: true, cancelable: true }));
    return true;
  }, PARAGRAPH);
  assert.equal(found, true, 'the lesson page must hold the paragraph to select');
}

async function waitForText(frame, selector, wanted) {
  await frame.waitForFunction(
    ([needleSelector, needle]) => {
      const node = document.querySelector(needleSelector);
      return Boolean(node) && (node.textContent || '').includes(needle);
    },
    [selector, wanted],
    { timeout: 30000 },
  );
}

async function readLink(browser, server) {
  await withPage(browser, server, async ({ page, errors }) => {
    await openLessonCard(page);
    const link = page.getByRole('link', { name: 'Open in new tab' }).first();
    await link.waitFor({ state: 'visible', timeout: 15000 });
    assert.equal(
      await link.getAttribute('href'),
      '/#read=' + LESSON_ID,
      'the lesson card must open the reader tab',
    );
    assert.equal(await link.getAttribute('target'), '_blank', 'the link must open a new browser tab');
    assert.equal(errors.length, 0, 'the dashboard must not raise a script error: ' + errors.join(' | '));
  });
}

async function readerShowsLesson(browser, server) {
  await withPage(browser, server, async ({ page, errors }) => {
    await page.goto(server.url + '#read=' + LESSON_ID, { waitUntil: 'load' });
    await page.getByTestId('reader-view').waitFor({ state: 'visible', timeout: 20000 });
    const frame = await lessonFrame(page);
    const heading = await frame.locator('h1').first().textContent();
    assert.equal((heading || '').replace(/\s+/g, ' ').trim(), LESSON_TITLE, 'the frame must show the lesson');
    assert.equal(await page.getByTestId('legacy-iframe').getAttribute('sandbox'), 'allow-scripts', 'the lesson must stay sandboxed');
    const title = ((await page.getByTestId('reader-title').textContent()) || '').replace(/\s+/g, ' ').trim();
    assert.equal(title, LESSON_TITLE, 'the reader bar must show the lesson title');
    assert.equal(await page.title(), LESSON_TITLE, 'the browser tab title must be the lesson title');
    const back = page.getByRole('link', { name: 'Back to the dashboard' });
    assert.equal(await back.getAttribute('href'), '/', 'the Back link must go to the dashboard');
    assert.equal(await page.locator('.nav-tabs').count(), 0, 'the reader must show no tabs');
    assert.equal(await page.getByRole('tab').count(), 0, 'the reader must show no tabs');
    assert.equal(await page.getByTestId('legacy-ready-btn').count(), 0, 'the reader must show no exam form');
    const box = await page.getByTestId('legacy-iframe').boundingBox();
    assert.ok(box !== null, 'the frame must have a box');
    assert.ok(box.width > VIEWPORT.width * 0.9, 'the lesson must read full width; got ' + box.width + ' px');
    assert.equal(errors.length, 0, 'the reader must not raise a script error: ' + errors.join(' | '));
  });
}

async function explainInReader(browser, server) {
  await withPage(browser, server, async ({ page, errors }) => {
    await page.goto(server.url + '#read=' + LESSON_ID, { waitUntil: 'load' });
    const frame = await lessonFrame(page);
    await selectParagraph(frame);
    const button = frame.locator('[data-edu-explain-btn]');
    await button.waitFor({ state: 'visible', timeout: 10000 });
    assert.equal((await button.innerText()).trim(), 'Explain', 'the selection gets a small Explain button');
    await button.evaluate((el) => el.click());
    await frame.locator('[data-edu-explain-box]').waitFor({ state: 'visible', timeout: 20000 });
    await waitForText(frame, '[data-edu-explain-box]', EXPLANATION.slice(0, 40));
    const text = ((await frame.locator('[data-edu-explain-box]').innerText()) || '').replace(/\s+/g, ' ');
    assert.equal(text.includes(EXPLANATION), true, 'the box must show the explanation; got: ' + text);
    assert.equal(errors.length, 0, 'the reader must not raise a script error: ' + errors.join(' | '));
  });
}

async function unknownLesson(browser, server) {
  await withPage(browser, server, async ({ page }) => {
    await page.goto(server.url + '#read=no-such-lesson', { waitUntil: 'load' });
    const line = page.getByTestId('reader-not-on-plan');
    await line.waitFor({ state: 'visible', timeout: 20000 });
    assert.equal(((await line.textContent()) || '').trim(), NOT_ON_PLAN, 'an unknown id must say it is not on the plan');
    assert.equal(await page.getByRole('link', { name: 'Back to the dashboard' }).count(), 1, 'the Back link must stay');
    assert.equal(await page.getByTestId('legacy-iframe').count(), 0, 'an unknown id must show no frame');
  });
}

const TESTS = [
  ['R1.1 the lesson card opens the reader tab', readLink],
  ['R1.2 the reader shows the sandboxed lesson with a Back link', readerShowsLesson],
  ['R1.3 Explain works inside the reader', explainInReader],
  ['R1.4 an unknown lesson id says it is not on the plan', unknownLesson],
];

async function main() {
  const root = fs.mkdtempSync(path.join(os.tmpdir(), 'edu4self-reader-tab-'));
  let browser = null;
  let server = null;
  let setupError = null;
  try {
    const fake = writeFakeClaude(path.join(root, 'bin'));
    const env = buildEnv(root, fake);
    const vault = path.join(root, 'vault');
    const port = await freePort();
    initVault(vault, port, env, { name: 'Kim' });
    dropUnit(vault);
    server = await startServer(vault, port, env);
    browser = await launchBrowser();
  } catch (error) {
    setupError = error;
  }

  let passed = 0;
  if (setupError) {
    for (const [name] of TESTS) {
      console.log('FAIL ' + name + ': harness: ' + reasonOf(setupError));
    }
  } else {
    for (const [name, test] of TESTS) {
      try {
        await test(browser, server);
        passed += 1;
        console.log('PASS ' + name);
      } catch (error) {
        console.log('FAIL ' + name + ': ' + reasonOf(error));
      }
    }
  }
  fs.rmSync(root, { recursive: true, force: true });
  console.log(passed + '/' + TESTS.length + ' PASS');
  if (passed !== TESTS.length) process.exitCode = 1;
}

await run(main);
