import assert from 'node:assert/strict';
import fs from 'node:fs';
import os from 'node:os';
import path from 'node:path';
import { freePort, initVault, launchBrowser, run, startServer } from './harness.mjs';

const VIEWPORT = { width: 1440, height: 900 };
const LESSON_HREF = '/vault/how-learning-works/lessons/0001-retrieval-beats-rereading.html';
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

function readState(vault) {
  return JSON.parse(fs.readFileSync(path.join(vault, '_system', 'state.json'), 'utf8'));
}

function lessonFrom(vault) {
  for (const topic of readState(vault).topics || []) {
    for (const task of topic.queue || []) {
      if (task.href === LESSON_HREF) {
        return { id: task.id, title: task.title, href: task.href, topic: topic.id };
      }
    }
  }
  throw new Error('the example vault must hold the lesson at ' + LESSON_HREF);
}

function dropUnit(vault) {
  const statePath = path.join(vault, '_system', 'state.json');
  const state = readState(vault);
  for (const topic of state.topics || []) {
    for (const task of topic.queue || []) {
      if (task.href === LESSON_HREF) delete task.unit;
    }
  }
  fs.writeFileSync(statePath, JSON.stringify(state, null, 1));
}

function expectedEmbed(lesson) {
  return lesson.href + (lesson.href.includes('?') ? '&' : '?') + 'embed=1';
}

async function withPage(browser, server, hash, fn) {
  const context = await browser.newContext({ viewport: VIEWPORT });
  try {
    const page = await context.newPage();
    const errors = [];
    page.on('pageerror', (error) => errors.push(String(error)));
    await page.goto(server.url + (hash || ''), { waitUntil: 'load' });
    return await fn({ page, errors });
  } finally {
    await context.close().catch(() => {});
  }
}

async function openLessonCard(page, lesson) {
  await page.getByTestId('nav-topics').click();
  await page.getByTestId('topics-view').waitFor({ state: 'visible', timeout: 20000 });
  const row = page.locator('.queue-item').filter({ hasText: lesson.title }).first();
  await row.getByRole('button', { name: /start|open/i }).first().click();
}

function backLink(page) {
  return page.getByRole('link', { name: 'Back to the dashboard', exact: true });
}

async function readerFrame(page, lesson) {
  const iframes = page.locator('iframe');
  await iframes.first().waitFor({ state: 'visible', timeout: 15000 });
  assert.equal(await iframes.count(), 1, 'the reading tab must show exactly one lesson frame');
  const iframe = iframes.first();
  const sandbox = ((await iframe.getAttribute('sandbox')) || '').trim();
  assert.deepEqual(
    sandbox.split(/\s+/).sort(),
    ['allow-scripts'],
    'the lesson frame must keep sandbox="allow-scripts"; got ' + JSON.stringify(sandbox),
  );
  const src = (await iframe.getAttribute('src')) || '';
  assert.equal(src, expectedEmbed(lesson), 'the lesson frame must load the embed href; got ' + JSON.stringify(src));
  const handle = await iframe.elementHandle();
  assert.ok(handle !== null, 'the reading tab must render the lesson iframe');
  const frame = await handle.contentFrame();
  assert.ok(frame !== null, 'the lesson iframe must load a document');
  await frame.waitForSelector('h1', { timeout: 20000 });
  const heading = ((await frame.locator('h1').first().textContent()) || '').replace(/\s+/g, ' ').trim();
  assert.equal(heading, lesson.title, 'the frame must show the lesson; h1 is ' + JSON.stringify(heading));
  return frame;
}

async function selectParagraph(frame) {
  const found = await frame.evaluate((needle) => {
    const paragraph = [...document.querySelectorAll('p')].find((el) => (el.textContent || '').includes(needle));
    if (!paragraph) return false;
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

async function linkPointsAtReader(browser, server, lesson) {
  await withPage(browser, server, '', async ({ page }) => {
    await openLessonCard(page, lesson);
    const link = page.getByRole('link', { name: 'Open in new tab', exact: true }).first();
    await link.waitFor({ state: 'visible', timeout: 20000 });
    const href = await link.evaluate((el) => el.getAttribute('href'));
    assert.ok(href !== null, 'the Open in new tab link must carry an href');
    assert.equal(
      href.endsWith('/#read=' + lesson.id),
      true,
      'the Open in new tab link must point at /#read=' + lesson.id + '; got ' + JSON.stringify(href),
    );
  });
}

async function readerShowsLesson(browser, server, lesson) {
  await withPage(browser, server, '#read=' + lesson.id, async ({ page }) => {
    const back = backLink(page);
    await back.waitFor({ state: 'visible', timeout: 15000 });
    const href = (await back.getAttribute('href')) || '';
    const resolved = new URL(href, server.url);
    assert.equal(resolved.pathname, '/', 'the Back link must point at /; got ' + JSON.stringify(href));
    assert.equal(resolved.hash, '', 'the Back link must carry no hash; got ' + JSON.stringify(href));
    assert.equal(await page.getByRole('link').count(), 1, 'the reading tab shows only the Back link');
    const text = ((await page.locator('body').innerText()) || '').replace(/\s+/g, ' ');
    assert.equal(text.includes(lesson.title), true, 'the top bar must show the lesson title; text: ' + text.slice(0, 300));
    await readerFrame(page, lesson);
  });
}

async function readerHasNoExamForm(browser, server, lesson) {
  await withPage(browser, server, '#read=' + lesson.id, async ({ page }) => {
    await backLink(page).waitFor({ state: 'visible', timeout: 15000 });
    assert.equal(await page.locator('form').count(), 0, 'the reading tab must have no exam form');
    assert.equal(await page.locator('textarea').count(), 0, 'the reading tab must have no answer box');
    assert.equal(await page.getByRole('tablist').count(), 0, 'the reading tab must have no session tabs');
    assert.equal(await page.getByRole('button').count(), 0, 'the reading tab must have no session controls');
    const text = ((await page.locator('body').innerText()) || '').replace(/\s+/g, ' ');
    for (const label of ['Warm-up Recall', 'Active Unit', 'Wrap-up', 'Ready to answer closed-book']) {
      assert.equal(text.includes(label), false, 'the reading tab must not show ' + label + '; text: ' + text.slice(0, 300));
    }
  });
}

async function readerTitle(browser, server, lesson) {
  await withPage(browser, server, '#read=' + lesson.id, async ({ page }) => {
    await backLink(page).waitFor({ state: 'visible', timeout: 15000 });
    const title = (await page.title()).replace(/\s+/g, ' ').trim();
    assert.equal(title, lesson.title, 'the browser tab title must be the lesson title; got ' + JSON.stringify(title));
  });
}

async function readerExplain(browser, server, lesson) {
  await withPage(browser, server, '#read=' + lesson.id, async ({ page, errors }) => {
    await backLink(page).waitFor({ state: 'visible', timeout: 15000 });
    const frame = await readerFrame(page, lesson);
    const posts = [];
    page.on('request', (request) => {
      if (request.method() !== 'POST' || !request.url().includes('/api/explain')) return;
      try {
        posts.push(JSON.parse(request.postData() || '{}'));
      } catch {
        posts.push({});
      }
    });
    await selectParagraph(frame);
    const button = frame.locator('[data-edu-explain-btn]');
    await button.waitFor({ state: 'visible', timeout: 10000 });
    assert.equal((await button.innerText()).trim(), 'Explain', 'the selection gets a small Explain button');
    await button.evaluate((el) => el.click());
    await frame.locator('[data-edu-explain-box]').waitFor({ state: 'visible', timeout: 20000 });
    await waitForText(frame, '[data-edu-explain-box]', EXPLANATION.slice(0, 40));
    const text = ((await frame.locator('[data-edu-explain-box]').innerText()) || '').replace(/\s+/g, ' ').trim();
    assert.equal(text.includes(EXPLANATION), true, 'the box must show the explanation; got: ' + text);
    assert.ok(posts.length >= 1, 'Explain in the reading tab must call POST /api/explain');
    const body = posts[posts.length - 1];
    assert.equal(body.topic, lesson.topic, 'Explain must send the lesson topic; got ' + JSON.stringify(body));
    assert.equal(body.task, lesson.id, 'Explain must send the lesson task id; got ' + JSON.stringify(body));
    assert.equal(
      typeof body.selection === 'string' && body.selection.includes(PARAGRAPH),
      true,
      'Explain must send the selected text; got ' + JSON.stringify(body),
    );
    assert.equal(errors.length, 0, 'the reading tab must not raise a script error: ' + errors.join(' | '));
  });
}

async function readerUnknownTask(browser, server) {
  await withPage(browser, server, '#read=nope', async ({ page }) => {
    await page.getByText(NOT_ON_PLAN, { exact: true }).waitFor({ state: 'visible', timeout: 15000 });
    const back = backLink(page);
    await back.waitFor({ state: 'visible', timeout: 10000 });
    const href = (await back.getAttribute('href')) || '';
    assert.equal(new URL(href, server.url).pathname, '/', 'the Back link must still point at /; got ' + JSON.stringify(href));
    assert.equal(await page.locator('iframe').count(), 0, 'an unknown task must not render a lesson frame');
  });
}

const TESTS = [
  ['R1 Open in new tab on the lesson card points at /#read=<id>', linkPointsAtReader],
  ['R2 /#read=<id> shows the lesson frame and a Back link to /', readerShowsLesson],
  ['R3 the reading tab has no exam form, tabs or session controls', readerHasNoExamForm],
  ['R4 the browser tab title is the lesson title', readerTitle],
  ['R5 Explain inside the reading tab shows the explanation', readerExplain],
  ['R6 /#read=nope says This lesson is not on your plan.', readerUnknownTask],
];

async function main() {
  const root = fs.mkdtempSync(path.join(os.tmpdir(), 'edu4self-reader-tab-'));
  let browser = null;
  let server = null;
  let setupError = null;
  let lesson = null;
  try {
    const env = buildEnv(root, writeFakeClaude(path.join(root, 'bin')));
    const vault = path.join(root, 'vault');
    const port = await freePort();
    initVault(vault, port, env, { name: 'Kim' });
    dropUnit(vault);
    lesson = lessonFrom(vault);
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
    for (const [name, runTest] of TESTS) {
      try {
        await runTest(browser, server, lesson);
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
