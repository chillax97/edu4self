import assert from 'node:assert/strict';
import fs from 'node:fs';
import os from 'node:os';
import path from 'node:path';
import { freePort, initVault, launchBrowser, run, startServer, stopServer } from './harness.mjs';

const VIEWPORT = { width: 1440, height: 900 };
const LESSON_TITLE = 'Retrieval beats rereading';
const PARAGRAPH = 'Rereading raises retrieval strength.';
const EXPLANATION =
  'It means the page feels easy and known right now. Example: a page you have just read feels familiar, yet a week later you cannot say what it said.';
const NO_PROVIDER = 'Explain needs an AI provider. Set one in';

const FAKE_SOURCE = `
import { readFileSync, writeSync } from "node:fs";
const args = process.argv.slice(2);
const out = (value) => { writeSync(1, JSON.stringify(value) + "\\n"); process.exit(0); };
if (args.includes("--help") || args.includes("-h")) { writeSync(1, "Usage: claude [options]\\n"); process.exit(0); }
if (args.includes("--version")) { writeSync(1, "fake-claude 1.0.0\\n"); process.exit(0); }
if (args[0] === "auth" && args[1] === "status") { out({ loggedIn: true }); }
const envelope = (structured_output) => ({ type: "result", subtype: "success", is_error: false, session_id: "e2e", structured_output });
let stdinText = ""; try { stdinText = readFileSync(0, "utf8"); } catch { stdinText = ""; } const prompt = args.join("\\n") + "\\n" + stdinText;
if (prompt.indexOf("checking a hint") >= 0) { out(envelope({ gives_away: false, reason: "" })); }
if (prompt.indexOf("asked for a hint") >= 0) { out(envelope({ hint: "Think about what feels easy now and what lasts." })); }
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

async function lessonFrame(page) {
  await page.getByTestId('nav-topics').click();
  await page.getByTestId('topics-view').waitFor({ state: 'visible', timeout: 20000 });
  const row = page.locator('.queue-item').filter({ hasText: LESSON_TITLE }).first();
  await row.getByRole('button', { name: /start|open/i }).click();
  const iframe = page.getByTestId('legacy-iframe');
  await iframe.waitFor({ state: 'visible', timeout: 20000 });
  const handle = await iframe.elementHandle();
  assert.ok(handle !== null, 'the dashboard must render the lesson iframe');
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

async function pressExplain(button) {
  assert.equal((await button.innerText()).trim(), 'Explain', 'the selection gets a small Explain button');
  await button.evaluate((el) => el.click());
}

async function openBox(frame) {
  await selectParagraph(frame);
  const button = frame.locator('[data-edu-explain-btn]');
  await button.waitFor({ state: 'visible', timeout: 10000 });
  await pressExplain(button);
  await frame.locator('[data-edu-explain-box]').waitFor({ state: 'visible', timeout: 20000 });
  await waitForText(frame, '[data-edu-explain-box]', EXPLANATION.slice(0, 40));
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

async function withLesson(browser, root, name, env, fn) {
  const vault = path.join(root, name);
  const port = await freePort();
  initVault(vault, port, env, { name: 'Kim' });
  dropUnit(vault);
  const server = await startServer(vault, port, env);
  const context = await browser.newContext({ viewport: VIEWPORT });
  try {
    const page = await context.newPage();
    const errors = [];
    page.on('pageerror', (error) => errors.push(String(error)));
    await page.goto(server.url, { waitUntil: 'load' });
    const frame = await lessonFrame(page);
    return await fn({ page, frame, errors });
  } finally {
    await context.close().catch(() => {});
    await stopServer(server);
  }
}

async function boxAfterParagraph(browser, root) {
  const env = buildEnv(root, writeFakeClaude(path.join(root, 'vault-box-bin')));
  await withLesson(browser, root, 'vault-box', env, async ({ frame, errors }) => {
    await openBox(frame);
    const state = await frame.evaluate(() => {
      const paragraph = document.querySelector('p[data-e2e-selected]');
      const box = document.querySelector('[data-edu-explain-box]');
      if (!box) return { found: false };
      return {
        found: true,
        text: (box.textContent || '').replace(/\s+/g, ' ').trim(),
        previousIsParagraph: box.previousElementSibling === paragraph,
      };
    });
    assert.equal(state.found, true, 'the explanation box must stay open');
    assert.equal(state.previousIsParagraph, true, 'the box must sit right after the paragraph that holds the selection');
    assert.equal(state.text.includes(EXPLANATION), true, 'the box must show the explanation; got: ' + state.text);
    assert.equal(state.text.includes(PARAGRAPH), true, 'the box must quote the selection; got: ' + state.text);
    assert.equal(errors.length, 0, 'the dashboard must not raise a script error: ' + errors.join(' | '));
  });
}

async function escapeCloses(browser, root) {
  const env = buildEnv(root, writeFakeClaude(path.join(root, 'vault-escape-bin')));
  await withLesson(browser, root, 'vault-escape', env, async ({ page, frame }) => {
    await openBox(frame);
    await frame.locator('[data-edu-explain-box]').click();
    await page.keyboard.press('Escape');
    await frame.waitForFunction(() => document.querySelector('[data-edu-explain-box]') === null, null, {
      timeout: 10000,
    });
    assert.equal(await frame.locator('[data-edu-explain-box]').count(), 0, 'Escape must close the box');
  });
}

async function noProviderLine(browser, root) {
  const env = {
    ...buildEnv(root, path.join(root, 'missing-claude')),
    EDU4SELF_CLAUDE: path.join(root, 'missing-claude'),
  };
  await withLesson(browser, root, 'vault-no-provider', env, async ({ frame }) => {
    await selectParagraph(frame);
    const button = frame.locator('[data-edu-explain-btn]');
    await button.waitFor({ state: 'visible', timeout: 10000 });
    await pressExplain(button);
    await frame.locator('[data-edu-explain-box]').waitFor({ state: 'visible', timeout: 10000 });
    await waitForText(frame, '[data-edu-explain-box]', NO_PROVIDER);
    const text = (await frame.locator('[data-edu-explain-box]').innerText()).replace(/\s+/g, ' ');
    assert.equal(text.includes(NO_PROVIDER), true, 'the box must name the missing provider; got: ' + text);
    assert.equal(text.includes('Settings'), true, 'the box must point at Settings; got: ' + text);
  });
}

const TEST_NAMES = [
  'L1.1 selecting text in a lesson inside the dashboard opens the box after that paragraph',
  'L1.2 Escape closes the explanation box',
  'L1.3 without a provider the box says where to set one',
];

async function main() {
  const root = fs.mkdtempSync(path.join(os.tmpdir(), 'edu4self-live-help-page-'));
  let browser = null;
  let setupError = null;
  try {
    browser = await launchBrowser();
  } catch (error) {
    setupError = error;
  }

  const tests = [
    [TEST_NAMES[0], () => boxAfterParagraph(browser, root)],
    [TEST_NAMES[1], () => escapeCloses(browser, root)],
    [TEST_NAMES[2], () => noProviderLine(browser, root)],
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
