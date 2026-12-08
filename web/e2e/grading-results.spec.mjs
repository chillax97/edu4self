import assert from 'node:assert/strict';
import fs from 'node:fs';
import os from 'node:os';
import path from 'node:path';
import { fileURLToPath } from 'node:url';
import { freePort, initVault, launchBrowser, run, startServer, stopServer } from './harness.mjs';

const HERE = path.dirname(fileURLToPath(import.meta.url));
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

async function withServer(root, env, name, fn) {
  const vault = path.join(root, name);
  const port = await freePort();
  initVault(vault, port, env, { name: 'Kim' });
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
    browser = await launchBrowser();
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
  }
  fs.rmSync(root, { recursive: true, force: true });
  console.log(passed + '/1 PASS');
  if (passed !== 1) process.exitCode = 1;
}

await run(main);
