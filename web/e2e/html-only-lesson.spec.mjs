import assert from 'node:assert/strict';
import fs from 'node:fs';
import os from 'node:os';
import path from 'node:path';
import { freePort, initVault, launchBrowser, run, startServer, stopServer } from './harness.mjs';

const VIEWPORT = { width: 1440, height: 900 };
const ANSWERS = [
  'Retrieval strength is how easily an idea comes to mind right now. Storage strength is how deeply it is learned and how well it lasts.',
  'Rereading raises retrieval strength, so the page feels familiar and easy, but it barely moves storage strength, so the feeling of knowing misleads.',
  'I will close my notes and write down what I remember before checking, twice this week while studying.',
];
const PASS_STRUCTURED = {
  title: 'Checked against the answer key',
  detail: 'Every required point was checked.',
  teach: null,
  questions: [
    { n: 1, points: { '1a': true, '1b': true }, errors: [], unsure: false },
    { n: 2, points: { '2a': true, '2b': true }, errors: [], unsure: false },
    { n: 3, points: { '3a': true, '3b': true }, errors: [], unsure: false },
  ],
  follow_up: null,
};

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
if (args.includes("--help") || args.includes("-h")) { writeSync(1, "Usage: claude [options]\\n\\nCommands:\\n  auth   Manage authentication\\n"); process.exit(0); }
if (args.includes("--version") || args.includes("-V")) { writeSync(1, "fake-claude 1.0.0\\n"); process.exit(0); }
if (args[0] === "auth" && args[1] === "status") out({ loggedIn: true, authMethod: "claude.ai", apiProvider: "firstParty" });
let prompt = "";
if (args.includes("-p")) {
  const position = args.indexOf("-p");
  const candidate = position + 1 < args.length ? args[position + 1] : "";
  if (candidate && !candidate.startsWith("-")) prompt = candidate;
}
if (!prompt) {
  try { prompt = readFileSync(0, "utf8"); } catch { prompt = ""; }
}
let schema = {};
if (args.includes("--json-schema")) {
  try { schema = JSON.parse(args[args.indexOf("--json-schema") + 1]); } catch { schema = {}; }
}
const properties = (schema && typeof schema === "object" && schema.properties) || {};
const envelope = (structured_output) => ({ type: "result", subtype: "success", is_error: false, session_id: "e2e-html-only", modelUsage: { "fake-model": { input_tokens: 1 } }, structured_output });
if (Object.prototype.hasOwnProperty.call(properties, "questions")) out(envelope(${JSON.stringify(PASS_STRUCTURED)}));
if (Object.prototype.hasOwnProperty.call(properties, "observations")) out(envelope({ observations: [] }));
if (Object.prototype.hasOwnProperty.call(properties, "knows")) out(envelope({ knows: [], misconceptions: [], habits: [], resolved: [] }));
if (Object.prototype.hasOwnProperty.call(properties, "items")) out(envelope({ items: [] }));
if (Object.prototype.hasOwnProperty.call(properties, "text")) out(envelope({ text: "A hint." }));
if (Object.prototype.hasOwnProperty.call(properties, "sections")) out(envelope({ sections: [] }));
out(envelope({}));
`;

function writeFakeClaude(root) {
  const dir = path.join(root, 'fake');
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

async function openLesson(page) {
  const frame = page.getByTestId('legacy-iframe');
  try {
    await frame.waitFor({ state: 'visible', timeout: 5000 });
    return;
  } catch {
    void 0;
  }
  await page.getByTestId('nav-topics').click().catch(() => {});
  await page.getByTestId('topics-view').waitFor({ state: 'visible', timeout: 20000 });
  const start = page
    .locator('[data-testid="topics-view"] button')
    .filter({ hasText: /start|open|begin|continue/i })
    .first();
  if (await start.count()) {
    await start.click().catch(() => {});
  }
  const session = page.getByTestId('nav-today');
  if (await session.count()) {
    await session.click().catch(() => {});
  }
  await frame.waitFor({ state: 'visible', timeout: 20000 });
}

async function runScenario(page) {
  await openLesson(page);
  const iframe = page.getByTestId('legacy-iframe');
  const frame = await (await iframe.elementHandle()).contentFrame();
  assert.ok(frame, 'the HTML lesson must render inside the lesson frame');
  await waitUntil(
    async () => {
      const text = await frame.evaluate(() => (document.body ? document.body.innerText : ''));
      return text.includes('Retrieval beats rereading');
    },
    15000,
    150,
    'the HTML lesson to render its content',
  );
  assert.equal(
    await page.getByTestId('step-predict').count(),
    0,
    'an HTML-only lesson must not render a step-predict control',
  );
  assert.equal(
    await page.getByTestId('step-faded').count(),
    0,
    'an HTML-only lesson must not render a step-faded control',
  );
  const ready = page.getByRole('button', { name: /Close lesson and answer from memory/ }).first();
  await ready.waitFor({ state: 'visible', timeout: 15000 });
  await ready.click();
  await page.getByTestId('step-produce').waitFor({ state: 'visible', timeout: 20000 });
  const areas = page.locator('[data-testid="step-produce"] textarea');
  await waitUntil(
    async () => (await areas.count()) === 3,
    15000,
    100,
    'three answer fields on the produce step',
  );
  for (let index = 0; index < ANSWERS.length; index += 1) {
    await areas.nth(index).fill(ANSWERS[index]);
  }
  await page.getByTestId('confidence-solid').click();
  const check = page.getByTestId('check-answer-btn');
  await waitUntil(() => check.isEnabled(), 10000, 100, 'the check answer button to enable');
  await check.click();
  const grade = page.getByTestId('grade-result');
  await grade.waitFor({ state: 'visible', timeout: 60000 });
  const text = ((await grade.textContent()) || '').replace(/\s+/g, ' ');
  assert.match(text, /pass/i, 'the submitted HTML lesson answers must get a graded result: ' + text);
}

async function main() {
  const root = fs.mkdtempSync(path.join(os.tmpdir(), 'edu4self-html-only-'));
  let browser = null;
  try {
    fs.mkdirSync(path.join(root, 'cfg'), { recursive: true });
    const fake = writeFakeClaude(root);
    const env = buildEnv(root, fake);
    browser = await launchBrowser();
    const vault = path.join(root, 'vault');
    const port = await freePort();
    initVault(vault, port, env, { name: 'Kim' });
    const server = await startServer(vault, port, env);
    try {
      const context = await browser.newContext({ viewport: VIEWPORT });
      try {
        const page = await context.newPage();
        await page.goto(base(port), { waitUntil: 'load' });
        await delay(1000);
        await runScenario(page);
        console.log('PASS html-only lesson closed-book flow');
      } finally {
        await context.close().catch(() => {});
      }
    } finally {
      await stopServer(server);
    }
  } finally {
    if (browser) await browser.close().catch(() => {});
    fs.rmSync(root, { recursive: true, force: true });
  }
}

await run(main);
