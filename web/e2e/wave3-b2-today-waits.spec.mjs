import assert from 'node:assert/strict';
import fs from 'node:fs';
import os from 'node:os';
import path from 'node:path';
import { freePort, initVault, launchBrowser, run, startServer, stopServer } from './harness.mjs';

const VIEWPORT = { width: 1440, height: 900 };
const PRIVACY_COPY =
  'Your study files stay on this computer. Answers are sent only to your chosen model provider to grade.';
const QUESTION_ONE = 'What is retrieval strength in your own words?';
const QUESTION_TWO = 'What is storage strength in your own words?';
const PASS_STRUCTURED = {
  title: 'Checked against the answer key',
  detail: 'Every required point was checked.',
  teach: null,
  questions: [{ n: 1, points: { '1a': true }, errors: [], unsure: false }],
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

function normalize(text) {
  return String(text === null || text === undefined ? '' : text).replace(/\s+/g, ' ').trim();
}

function reasonOf(error) {
  const message = error && error.message ? error.message : String(error);
  return message.replace(/\s+/g, ' ').slice(0, 2000);
}

async function anyVisible(locator) {
  const count = await locator.count();
  for (let index = 0; index < count; index += 1) {
    if (await locator.nth(index).isVisible()) return true;
  }
  return false;
}

async function visibleLocator(locator, timeout, label) {
  let found = null;
  await waitUntil(
    async () => {
      const count = await locator.count();
      for (let index = 0; index < count; index += 1) {
        const item = locator.nth(index);
        if (await item.isVisible()) {
          found = item;
          return true;
        }
      }
      return false;
    },
    timeout,
    100,
    label,
  );
  return found;
}

async function visibleTextarea(root, timeout, label) {
  return visibleLocator(root.locator('textarea'), timeout, label);
}

async function waitForEnabledButton(page, pattern, timeout, label) {
  let found = null;
  await waitUntil(
    async () => {
      const buttons = page.getByRole('button', { name: pattern });
      const count = await buttons.count();
      for (let index = 0; index < count; index += 1) {
        const button = buttons.nth(index);
        if ((await button.isVisible()) && !(await button.isDisabled())) {
          found = button;
          return true;
        }
      }
      return false;
    },
    timeout,
    100,
    label,
  );
  return found;
}

async function bodyText(page) {
  return normalize(await page.locator('body').innerText());
}

function isoDaysAgo(days, hour = 12) {
  const value = new Date(Date.now() - days * 86400000);
  value.setHours(hour, 0, 0, 0);
  return value.toISOString();
}

function writeText(file, text) {
  fs.mkdirSync(path.dirname(file), { recursive: true });
  fs.writeFileSync(file, text, 'utf8');
}

function writeJson(file, value) {
  writeText(file, JSON.stringify(value, null, 1) + '\n');
}

function writeLines(file, entries) {
  fs.mkdirSync(path.dirname(file), { recursive: true });
  fs.writeFileSync(file, entries.map((entry) => JSON.stringify(entry)).join('\n') + '\n');
}

function graphOf(topic, skills) {
  return {
    schema: 1,
    topic,
    version: 1,
    regions: [{ code: 'A', name: 'Core' }],
    skills: skills.map((skill) => ({
      id: skill.id,
      name: skill.name,
      region: 'A',
      can: 'Can do it.',
      requires: skill.requires ?? [],
    })),
  };
}

function keyText(task, skill, points) {
  return [
    '# Answer key: ' + task,
    '',
    '## 1. A question',
    '',
    'Skill: ' + skill,
    '',
    'Required:',
    ...points.map((point) => '- ' + point + '. Point ' + point + '.'),
    '',
  ].join('\n');
}

function lessonTask(id, title, fieldLabel) {
  return {
    id,
    kind: 'lesson',
    status: 'todo',
    label: id.toUpperCase(),
    title,
    why: 'Read the key idea and answer from memory.',
    submit: { type: 'answers', fields: [fieldLabel] },
  };
}

function seedReadyLesson(vault) {
  const topic = {
    id: 'alpha',
    title: 'Alpha Topic',
    path: 'alpha',
    color: '#13a38b',
    milestones: [],
    queue: [lessonTask('lesson-1', 'Lesson One', '1. Explain alpha in your own words.')],
  };
  const state = { schema: 2, updated: isoDaysAgo(0), learner: 'Kim', topics: [topic], recall: [], linked_topics: [] };
  writeJson(path.join(vault, 'alpha', 'graph.json'), graphOf('alpha', [{ id: 'skill-a', name: 'Alpha Skill' }]));
  writeText(path.join(vault, '_system', 'keys', 'alpha', 'lesson-1.md'), keyText('lesson-1', 'skill-a', ['1a']));
  writeJson(path.join(vault, '_system', 'state.json'), state);
  writeLines(path.join(vault, '_system', 'grades.jsonl'), []);
  writeText(path.join(vault, '_system', 'inbox.jsonl'), '');
}

function seedWarmupVault(vault) {
  const topic = {
    id: 'alpha',
    title: 'Alpha Topic',
    path: 'alpha',
    color: '#13a38b',
    milestones: [],
    queue: [
      { ...lessonTask('lesson-1', 'Past Lesson', '1. Explain alpha in your own words.'), status: 'done' },
      lessonTask('lesson-2', 'Next Lesson', '1. Explain beta in your own words.'),
    ],
  };
  const state = {
    schema: 2,
    updated: isoDaysAgo(0),
    learner: 'Kim',
    topics: [topic],
    recall: [
      { id: 'recall-1', q: QUESTION_ONE, from: 'lesson-1', key: 'lesson-1#1' },
      { id: 'recall-2', q: QUESTION_TWO, from: 'lesson-1', key: 'lesson-1#1' },
    ],
    linked_topics: [],
  };
  writeJson(
    path.join(vault, 'alpha', 'graph.json'),
    graphOf('alpha', [
      { id: 'skill-a', name: 'Alpha Skill' },
      { id: 'skill-b', name: 'Beta Skill' },
    ]),
  );
  writeText(path.join(vault, '_system', 'keys', 'alpha', 'lesson-1.md'), keyText('lesson-1', 'skill-a', ['1a']));
  writeText(path.join(vault, '_system', 'keys', 'alpha', 'lesson-2.md'), keyText('lesson-2', 'skill-b', ['1a']));
  writeJson(path.join(vault, '_system', 'state.json'), state);
  writeLines(path.join(vault, '_system', 'grades.jsonl'), []);
  writeText(path.join(vault, '_system', 'inbox.jsonl'), '');
}

function seedHeldOnly(vault) {
  const topic = {
    id: 'alpha',
    title: 'Alpha Topic',
    path: 'alpha',
    color: '#13a38b',
    milestones: [],
    queue: [lessonTask('held-1', 'Held Lesson', '1. Explain alpha in your own words.')],
  };
  const state = { schema: 2, updated: isoDaysAgo(0), learner: 'Kim', topics: [topic], recall: [], linked_topics: [] };
  writeJson(path.join(vault, 'alpha', 'graph.json'), graphOf('alpha', [{ id: 'skill-a', name: 'Alpha Skill' }]));
  writeText(path.join(vault, '_system', 'keys', 'alpha', 'held-1.md'), keyText('held-1', 'skill-a', ['1a']));
  writeJson(path.join(vault, '_system', 'state.json'), state);
  writeJson(path.join(vault, '_system', 'gate', 'held-1.json'), {
    task: 'held-1',
    status: 'fail',
    problems: ['The answer key is missing question 2.'],
  });
  writeLines(path.join(vault, '_system', 'grades.jsonl'), []);
  writeText(path.join(vault, '_system', 'inbox.jsonl'), '');
}

function seedHeldWithReady(vault) {
  const topic = {
    id: 'alpha',
    title: 'Alpha Topic',
    path: 'alpha',
    color: '#13a38b',
    milestones: [],
    queue: [
      lessonTask('held-1', 'Held Lesson', '1. Explain alpha in your own words.'),
      lessonTask('ready-1', 'Ready Lesson', '1. Explain beta in your own words.'),
    ],
  };
  const state = { schema: 2, updated: isoDaysAgo(0), learner: 'Kim', topics: [topic], recall: [], linked_topics: [] };
  writeJson(
    path.join(vault, 'alpha', 'graph.json'),
    graphOf('alpha', [
      { id: 'skill-a', name: 'Alpha Skill' },
      { id: 'skill-b', name: 'Beta Skill' },
    ]),
  );
  writeText(path.join(vault, '_system', 'keys', 'alpha', 'held-1.md'), keyText('held-1', 'skill-a', ['1a']));
  writeText(path.join(vault, '_system', 'keys', 'alpha', 'ready-1.md'), keyText('ready-1', 'skill-b', ['1a']));
  writeJson(path.join(vault, '_system', 'state.json'), state);
  writeJson(path.join(vault, '_system', 'gate', 'held-1.json'), {
    task: 'held-1',
    status: 'fail',
    problems: ['The answer key is missing question 2.'],
  });
  writeLines(path.join(vault, '_system', 'grades.jsonl'), []);
  writeText(path.join(vault, '_system', 'inbox.jsonl'), '');
}

function seedEmptyVault(vault) {
  const state = { schema: 2, updated: isoDaysAgo(0), learner: 'Kim', topics: [], recall: [], linked_topics: [] };
  writeJson(path.join(vault, '_system', 'state.json'), state);
  writeLines(path.join(vault, '_system', 'grades.jsonl'), []);
  writeText(path.join(vault, '_system', 'inbox.jsonl'), '');
}

const FAKE_SOURCE = `
import { appendFileSync, readFileSync, writeFileSync, writeSync } from "node:fs";
import path from "node:path";
import { fileURLToPath } from "node:url";
const dir = path.dirname(fileURLToPath(import.meta.url));
const args = process.argv.slice(2);
const out = (value) => { writeSync(1, JSON.stringify(value) + "\\n"); process.exit(0); };
const envelope = (structured_output) => ({ type: "result", subtype: "success", is_error: false, session_id: "e2e-wave3b2", modelUsage: { "fake-model": { input_tokens: 1 } }, structured_output });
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
const isGrade = Object.prototype.hasOwnProperty.call(properties, "questions");
const isTeach = !isGrade && Object.prototype.hasOwnProperty.call(properties, "teach") && Object.keys(properties).length === 1;
let plan = [];
try { plan = JSON.parse(readFileSync(path.join(dir, "plan.json"), "utf8")); } catch { plan = []; }
if (!isGrade && !isTeach) {
  if (Object.prototype.hasOwnProperty.call(properties, "observations")) out(envelope({ observations: [] }));
  if (Object.prototype.hasOwnProperty.call(properties, "knows")) out(envelope({ knows: [], misconceptions: [], habits: [], resolved: [] }));
  if (Object.prototype.hasOwnProperty.call(properties, "probe")) out(envelope({ probe: "What makes you say that?", done: false }));
  if (Object.prototype.hasOwnProperty.call(properties, "items")) out(envelope({ items: [] }));
  if (Object.prototype.hasOwnProperty.call(properties, "text")) out(envelope({ text: "A hint." }));
  if (Object.prototype.hasOwnProperty.call(properties, "sections")) out(envelope({ sections: [] }));
  const slow = Array.isArray(plan) ? plan.find((entry) => entry && entry.kind === "slow-author") : null;
  if (slow) await new Promise((resolve) => setTimeout(resolve, slow.ms || 30000));
  out(envelope({}));
}
if (isTeach) out(envelope({ teach: "Here is the idea again, with an example." }));
const counterPath = path.join(dir, "counter.txt");
let index = 0;
try { index = parseInt(readFileSync(counterPath, "utf8").trim() || "0", 10) || 0; } catch { index = 0; }
writeFileSync(counterPath, String(index + 1));
try { appendFileSync(path.join(dir, "grading.log"), JSON.stringify({ prompt }) + "\\n"); } catch { void 0; }
const item = Array.isArray(plan) && plan.length > 0 ? plan[Math.min(index, plan.length - 1)] : { kind: "fail", stderr: "FAKE_PROVIDER_DOWN boom" };
if (item.kind === "fail") {
  writeSync(2, String(item.stderr || "FAKE_PROVIDER_DOWN boom") + "\\n");
  process.exit(1);
}
if (item.kind === "delay") await new Promise((resolve) => setTimeout(resolve, item.ms || 12000));
if (item.kind === "recall") {
  const items = [];
  const walk = (node) => {
    if (Array.isArray(node)) { node.forEach(walk); return; }
    if (!node || typeof node !== "object") return;
    const props = node.properties;
    if (props && typeof props === "object" && props.recall && props.points) {
      const ids = Array.isArray(props.recall.enum) ? props.recall.enum : [];
      const pointIds = Object.keys((props.points && props.points.properties) || {});
      if (ids.length > 0) {
        const points = {};
        for (const id of pointIds) points[id] = true;
        items.push({ recall: ids[0], points, errors: [], unsure: false });
      }
      return;
    }
    Object.values(node).forEach(walk);
  };
  walk(schema);
  out(envelope({ title: "Checked", detail: "Graded against the answer key.", teach: null, questions: items, follow_up: null }));
}
out(envelope(item.structured || {}));
`;

function writeFake(root, name, plan) {
  const dir = path.join(root, 'fake-' + name);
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
  fs.writeFileSync(path.join(dir, 'plan.json'), JSON.stringify(plan, null, 1));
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

function noModelEnv(root) {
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

function base(port) {
  return 'http://127.0.0.1:' + port + '/';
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
    page.setDefaultTimeout(8000);
    await page.goto(server.url, { waitUntil: 'load' });
    await delay(800);
    return await fn(page);
  } finally {
    await context.close().catch(() => {});
  }
}

async function emptyVault(browser, root) {
  const fake = writeFake(root, 'empty', []);
  const env = buildEnv(root, fake);
  await withServer(root, env, 'vault-w3b2-empty', seedEmptyVault, async (server) => {
    await withPage(browser, server, async (page) => {
      const empty = await visibleLocator(page.getByTestId('today-empty-vault'), 15000, 'today-empty-vault');
      const text = normalize(await empty.innerText());
      assert.ok(text.includes(PRIVACY_COPY), 'empty vault privacy copy, got: ' + text.slice(0, 400));
      const pageButtons = page.getByRole('button', { name: 'Start a new topic', exact: true });
      let visibleCount = 0;
      const count = await pageButtons.count();
      for (let index = 0; index < count; index += 1) {
        if (await pageButtons.nth(index).isVisible()) visibleCount += 1;
      }
      assert.equal(visibleCount, 1, 'exactly one Start a new topic button');
      assert.ok(await anyVisible(empty.getByRole('button', { name: 'Start a new topic', exact: true })));
      assert.equal(
        await anyVisible(page.getByTestId('today-status-strip')),
        false,
        'today-status-strip must be hidden on an empty vault',
      );
    });
  });
}

async function warmupOneAtATime(browser, root) {
  const fake = writeFake(root, 'warmup', [{ kind: 'recall' }, { kind: 'recall' }]);
  const env = buildEnv(root, fake);
  await withServer(root, env, 'vault-w3b2-warmup', seedWarmupVault, async (server) => {
    await withPage(browser, server, async (page) => {
      await visibleLocator(page.getByText(QUESTION_ONE, { exact: false }), 15000, 'question 1');
      assert.equal(
        await anyVisible(page.getByText(QUESTION_TWO, { exact: false })),
        false,
        'question 2 must not appear beside question 1',
      );
      assert.match(await bodyText(page), /(?:question\s+)?1\s*(?:of|\/)\s*2/i, 'warm-up must say 1 of 2');

      const firstBox = await visibleTextarea(page, 10000, 'question 1 answer box');
      await firstBox.fill('Retrieval strength is how easily something comes to mind right now.');
      const firstCheck = await waitForEnabledButton(page, /check/i, 10000, 'question 1 check button');
      await firstCheck.click();
      await visibleLocator(page.getByText('Passed', { exact: true }), 30000, 'question 1 grade');
      const next = await visibleLocator(
        page.getByRole('button', { name: 'Next question', exact: true }),
        15000,
        'Next question button',
      );
      assert.equal(
        await anyVisible(page.getByTestId('stage-lesson')),
        false,
        'grading question 1 must not jump straight to the lesson',
      );
      assert.equal(
        await anyVisible(page.getByText(QUESTION_TWO, { exact: false })),
        false,
        'question 2 must wait for Next question',
      );

      await next.click();
      await visibleLocator(page.getByText(QUESTION_TWO, { exact: false }), 10000, 'question 2');
      assert.match(await bodyText(page), /\b2\s*(?:of|\/)\s*2\b/i, 'warm-up must advance to 2 of 2');
      const secondBox = await visibleTextarea(page, 10000, 'question 2 answer box');
      await secondBox.fill('Storage strength is how deeply something is learned and how long it lasts.');
      const secondCheck = await waitForEnabledButton(page, /check/i, 10000, 'question 2 check button');
      await secondCheck.click();
      await visibleLocator(page.getByText('Passed', { exact: true }), 30000, 'question 2 grade');
      const proceed = await visibleLocator(
        page.getByRole('button', { name: 'Continue to lesson', exact: true }),
        15000,
        'Continue to lesson button',
      );
      await proceed.click();
      await visibleLocator(page.getByTestId('stage-lesson'), 15000, 'ready lesson after warm-up');
      assert.ok(
        await anyVisible(page.getByText('Next Lesson', { exact: false })),
        'the ready lesson must be shown after Continue to lesson',
      );
    });
  });
}

async function preservedSwitch(browser, root) {
  const fake = writeFake(root, 'switch', []);
  const env = buildEnv(root, fake);
  await withServer(root, env, 'vault-w3b2-switch', seedReadyLesson, async (server) => {
    await withPage(browser, server, async (page) => {
      await visibleLocator(page.getByTestId('stage-lesson'), 15000, 'stage-lesson');
      const answerTab = await visibleLocator(page.getByTestId('stage-answer'), 15000, 'stage-answer');
      await answerTab.click();
      await visibleLocator(page.getByTestId('step-produce'), 15000, 'step-produce');
      const answer = 'Retrieval strength is ease right now; storage strength is durable learning.';
      const box = await visibleTextarea(
        page.locator('[data-testid="step-produce"]'),
        10000,
        'produce answer box',
      );
      await box.fill(answer);
      const confidence = await visibleLocator(
        page.locator('[data-testid="step-produce"] [data-testid="confidence-solid"]'),
        10000,
        'confidence-solid',
      );
      await confidence.click();
      await page.evaluate(() => {
        const form = document.querySelector('[data-testid="step-produce"]');
        if (form) form.dataset.w3b2Marker = 'kept';
        const area = form ? form.querySelector('textarea') : null;
        if (area) area.dataset.w3b2Marker = 'kept';
      });

      const lessonTab = await visibleLocator(page.getByTestId('stage-lesson'), 10000, 'stage-lesson');
      await lessonTab.click();
      await waitUntil(
        async () => !(await page.getByTestId('step-produce').first().isVisible()),
        10000,
        100,
        'ProduceForm to hide when Lesson is selected',
      );
      assert.equal(
        await page.getByTestId('step-produce').count(),
        1,
        'ProduceForm must stay mounted while Lesson is shown',
      );
      assert.ok(await anyVisible(page.getByTestId('stage-lesson')), 'stage-lesson must be visible');

      const answerAgain = await visibleLocator(page.getByTestId('stage-answer'), 10000, 'stage-answer again');
      await answerAgain.click();
      await visibleLocator(page.getByTestId('step-produce'), 10000, 'step-produce again');
      const kept = await page.evaluate(() => {
        const form = document.querySelector('[data-testid="step-produce"]');
        const area = form ? form.querySelector('textarea') : null;
        const conf = form ? form.querySelector('[data-testid="confidence-solid"]') : null;
        const selected =
          conf !== null &&
          (conf.getAttribute('data-selected') === 'true' || conf.getAttribute('aria-pressed') === 'true');
        return {
          form: form ? form.dataset.w3b2Marker : null,
          area: area ? area.dataset.w3b2Marker : null,
          value: area ? area.value : null,
          selected,
        };
      });
      assert.equal(kept.form, 'kept', 'ProduceForm must not unmount across the Lesson/Answer switch');
      assert.equal(kept.area, 'kept', 'the answer textarea must not unmount across the switch');
      assert.equal(kept.value, answer, 'the typed answer must be preserved');
      assert.equal(kept.selected, true, 'the confidence choice must be preserved');
    });
  });
}

async function assertClosedHeldDetails(page) {
  const details = await visibleLocator(page.getByTestId('held-details'), 10000, 'held-details');
  const tag = await details.evaluate((node) => node.tagName);
  assert.equal(tag, 'DETAILS', 'held-details must be a details element');
  assert.equal(await details.getAttribute('open'), null, 'held-details must be closed by default');
}

async function heldOnly(browser, root) {
  const fake = writeFake(root, 'held', []);
  const env = buildEnv(root, fake);
  await withServer(root, env, 'vault-w3b2-held', seedHeldOnly, async (server) => {
    await withPage(browser, server, async (page) => {
      const card = await visibleLocator(page.getByTestId('held-lesson-card'), 15000, 'held-lesson-card');
      await assertClosedHeldDetails(page);
      assert.ok(
        await anyVisible(card.getByRole('button', { name: 'Ask tutor to fix this lesson', exact: true })),
        'Ask tutor to fix this lesson must be visible',
      );
      assert.equal(
        await anyVisible(page.getByRole('button', { name: 'Next ready lesson', exact: true })),
        false,
        'Next ready lesson must not show when no other ready lesson exists',
      );
    });
  });
}

async function heldWithReady(browser, root) {
  const fake = writeFake(root, 'held-ready', []);
  const env = buildEnv(root, fake);
  await withServer(root, env, 'vault-w3b2-held-ready', seedHeldWithReady, async (server) => {
    await withPage(browser, server, async (page) => {
      await page.getByTestId('nav-topics').click();
      await visibleLocator(page.getByTestId('topics-view'), 15000, 'topics-view');
      const queue = await visibleLocator(page.getByTestId('task-queue'), 10000, 'task-queue');
      const heldItem = queue.locator('.queue-item[data-held="true"]').first();
      await heldItem.waitFor({ state: 'visible', timeout: 10000 });
      await heldItem.getByTestId('task-held-open').click();
      const card = await visibleLocator(page.getByTestId('held-lesson-card'), 15000, 'held-lesson-card');
      assert.ok(
        await anyVisible(card.getByRole('button', { name: 'Ask tutor to fix this lesson', exact: true })),
        'Ask tutor to fix this lesson must be visible',
      );
      assert.ok(
        await anyVisible(card.getByRole('button', { name: 'Next ready lesson', exact: true })),
        'Next ready lesson must be visible when another ready lesson exists',
      );
    });
  });
}

async function noModelNotice(browser, root) {
  const env = noModelEnv(root);
  await withServer(root, env, 'vault-w3b2-nomodel', seedReadyLesson, async (server) => {
    await withPage(browser, server, async (page) => {
      const notice = await visibleLocator(page.getByTestId('no-model-notice'), 15000, 'no-model-notice');
      const again = await visibleLocator(notice.getByRole('button', { name: /check again/i }), 10000, 'Check again');
      const text = normalize(await notice.innerText());
      assert.ok(text.includes('Check again'), 'no-model-notice must offer Check again, got: ' + text.slice(0, 300));
      await visibleLocator(page.getByTestId('stage-lesson'), 15000, 'ready lesson below notice');
      assert.ok(
        await anyVisible(page.getByText('Lesson One', { exact: false })),
        'the ready lesson must remain readable below the notice',
      );
      await again.click();
      await delay(600);
      assert.ok(
        await anyVisible(page.getByTestId('no-model-notice')),
        'no-model-notice must remain after Check again while no provider is ready',
      );
      assert.ok(await anyVisible(page.getByTestId('stage-lesson')), 'lesson must stay visible after Check again');
    });
  });
}

function secondsOf(text, label) {
  const match = /(\d+)\s*s/.exec(text);
  assert.ok(match, label + ' must show elapsed seconds, got: ' + text.slice(0, 300));
  return Number(match[1]);
}

async function secondsAriaHidden(elapsed) {
  return elapsed.evaluate((node) => {
    if (node.getAttribute('aria-hidden') === 'true' && /\d/.test(node.textContent || '')) return true;
    return Array.from(node.querySelectorAll('[aria-hidden="true"]')).some((child) =>
      /\d/.test(child.textContent || ''),
    );
  });
}

async function gradeElapsed(browser, root) {
  const fake = writeFake(root, 'slow-grade', [
    { kind: 'delay', ms: 13000, structured: PASS_STRUCTURED },
  ]);
  const env = buildEnv(root, fake);
  await withServer(root, env, 'vault-w3b2-slow-grade', seedReadyLesson, async (server) => {
    await withPage(browser, server, async (page) => {
      const answerTab = await visibleLocator(page.getByTestId('stage-answer'), 15000, 'stage-answer');
      await answerTab.click();
      const box = await visibleTextarea(page.locator('[data-testid="step-produce"]'), 10000, 'answer box');
      await box.fill('Retrieval strength is ease right now; storage strength is durable learning.');
      const confidence = await visibleLocator(
        page.locator('[data-testid="step-produce"] [data-testid="confidence-solid"]'),
        10000,
        'confidence-solid',
      );
      await confidence.click();
      const check = await visibleLocator(page.getByTestId('check-answer-btn'), 10000, 'check-answer-btn');
      await check.click();
      const elapsed = await visibleLocator(page.getByTestId('grade-elapsed'), 20000, 'grade-elapsed');
      const seconds = secondsOf(normalize(await elapsed.innerText()), 'grade-elapsed');
      assert.ok(seconds >= 10, 'grade-elapsed must only appear at 10s or more, got ' + seconds);
      assert.match(await bodyText(page), /Still working \(\d+s\)\.\.\./, 'Still working line must be visible');
      assert.ok(await secondsAriaHidden(elapsed), 'the ticking grade seconds must be aria-hidden');
    });
  });
}

async function authorElapsed(browser, root) {
  const fake = writeFake(root, 'slow-author', [{ kind: 'slow-author', ms: 30000 }]);
  const env = buildEnv(root, fake);
  await withServer(root, env, 'vault-w3b2-slow-author', seedReadyLesson, async (server) => {
    await withPage(browser, server, async (page) => {
      try {
        await page.getByTestId('author-btn').click();
        const drawer = await visibleLocator(page.getByTestId('author-drawer'), 10000, 'author-drawer');
        const input = await visibleLocator(drawer.getByTestId('author-text'), 10000, 'author-text');
        await input.fill('Write a practice lesson for alpha.');
        const runButton = await visibleLocator(drawer.getByTestId('author-run'), 10000, 'author-run');
        await waitUntil(async () => runButton.isEnabled(), 10000, 100, 'author-run to enable');
        await runButton.click();
        const elapsed = await visibleLocator(page.getByTestId('author-elapsed'), 25000, 'author-elapsed');
        const seconds = secondsOf(normalize(await elapsed.innerText()), 'author-elapsed');
        assert.ok(seconds >= 10, 'author-elapsed must only appear at 10s or more, got ' + seconds);
        assert.match(
          await bodyText(page),
          /Working on your lesson \(\d+s\)\.\.\./,
          'Working on your lesson line must be visible',
        );
        assert.ok(await secondsAriaHidden(elapsed), 'the ticking author seconds must be aria-hidden');
        const stop = await visibleLocator(drawer.getByRole('button', { name: /stop/i }), 10000, 'Stop button');
        await stop.click().catch(() => {});
      } finally {
        await page
          .evaluate(() =>
            fetch('/api/author/stop', {
              method: 'POST',
              headers: { 'Content-Type': 'application/json' },
              body: '{}',
            }).catch(() => {}),
          )
          .catch(() => {});
      }
    });
  });
}

const CHECKS = [
  ['W3B2 empty vault shows privacy copy, one CTA, hides status strip', emptyVault],
  ['W3B2 warm-up shows 1 of 2 then grades one item at a time', warmupOneAtATime],
  ['W3B2 Lesson/Answer switch preserves ProduceForm answer and confidence', preservedSwitch],
  ['W3B2 held lesson with no other ready lesson hides Next ready lesson', heldOnly],
  ['W3B2 held lesson with another ready lesson shows both actions', heldWithReady],
  ['W3B2 no-model notice keeps ready lesson visible and readable', noModelNotice],
  ['W3B2 grade wait shows aria-hidden elapsed seconds past 10s', gradeElapsed],
  ['W3B2 author wait shows aria-hidden elapsed seconds past 10s', authorElapsed],
];

async function main() {
  const root = fs.mkdtempSync(path.join(os.tmpdir(), 'edu4self-wave3b2-'));
  let browser = null;
  let setupError = null;
  try {
    fs.mkdirSync(path.join(root, 'cfg'), { recursive: true });
    browser = await launchBrowser();
  } catch (error) {
    setupError = error;
  }

  let passed = 0;
  if (setupError) {
    for (const [name] of CHECKS) {
      console.log('FAIL ' + name + ': harness: ' + reasonOf(setupError));
    }
  } else {
    for (const [name, runCheck] of CHECKS) {
      try {
        await runCheck(browser, root);
        passed += 1;
        console.log('PASS ' + name);
      } catch (error) {
        console.log('FAIL ' + name + ': ' + reasonOf(error));
      }
    }
  }
  fs.rmSync(root, { recursive: true, force: true });
  console.log(passed + '/' + CHECKS.length + ' PASS');
  if (passed !== CHECKS.length) process.exitCode = 1;
}

await run(main);
