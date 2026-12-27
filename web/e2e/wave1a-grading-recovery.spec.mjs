import assert from 'node:assert/strict';
import fs from 'node:fs';
import os from 'node:os';
import path from 'node:path';
import { fileURLToPath } from 'node:url';
import { freePort, initVault, launchBrowser, run, startServer, stopServer } from './harness.mjs';

const VIEWPORT = { width: 1440, height: 900 };
const RAW_REASON = 'FAKE_PROVIDER_DOWN boom';
const SAVED_SUFFIX = "Your answer is saved.";
const OLD_FAILURE_TEXT = "We couldn't grade this. Try again in a minute.";
const ANSWERS = [
  'Retrieval strength is how easily an idea comes to mind right now. Storage strength is how deeply it is learned and how well it lasts.',
  'Rereading raises retrieval strength, so the page feels familiar and easy, but it barely moves storage strength, so the feeling of knowing misleads.',
  'I will close my notes and write down what I remember before checking, twice this week while studying.',
];
const FOLLOWUP_TEXT = 'How does retrieval strength differ from storage strength, in your own words?';
const FOLLOWUP_REPLY = 'Retrieval strength is ease right now; storage strength is how long it lasts.';
const EDITED_REPLY = 'Retrieval strength is short-term ease; storage strength is durable learning.';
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
const FOLLOWUP_TRIGGER_STRUCTURED = {
  title: 'Not yet',
  detail: 'One question needs a follow-up.',
  teach: null,
  questions: [
    { n: 1, points: { '1a': true, '1b': true }, errors: [], unsure: true },
    { n: 2, points: { '2a': true, '2b': true }, errors: [], unsure: false },
    { n: 3, points: { '3a': true, '3b': true }, errors: [], unsure: false },
  ],
  follow_up: { n: 1, point: '1a', q: FOLLOWUP_TEXT },
};
const FOLLOWUP_REPLY_STRUCTURED = {
  title: 'Checked',
  detail: 'The follow-up was checked.',
  teach: null,
  questions: [{ n: 1, points: { '1a': true, '1b': true }, errors: [], unsure: false }],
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

const FAKE_SOURCE = `
import { appendFileSync, readFileSync, writeFileSync, writeSync } from "node:fs";
import path from "node:path";
import { fileURLToPath } from "node:url";
const dir = path.dirname(fileURLToPath(import.meta.url));
const args = process.argv.slice(2);
const out = (value) => { writeSync(1, JSON.stringify(value) + "\\n"); process.exit(0); };
const envelope = (structured_output) => ({ type: "result", subtype: "success", is_error: false, session_id: "e2e-wave1a", modelUsage: { "fake-model": { input_tokens: 1 } }, structured_output });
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
if (!isGrade && !isTeach) {
  if (Object.prototype.hasOwnProperty.call(properties, "observations")) out(envelope({ observations: [] }));
  if (Object.prototype.hasOwnProperty.call(properties, "knows")) out(envelope({ knows: [], misconceptions: [], habits: [], resolved: [] }));
  if (Object.prototype.hasOwnProperty.call(properties, "probe")) out(envelope({ probe: "What makes you say that?", done: false }));
  if (Object.prototype.hasOwnProperty.call(properties, "items")) out(envelope({ items: [] }));
  if (Object.prototype.hasOwnProperty.call(properties, "text")) out(envelope({ text: "A hint." }));
  if (Object.prototype.hasOwnProperty.call(properties, "sections")) out(envelope({ sections: [] }));
  out(envelope({}));
}
if (isTeach) out(envelope({ teach: "Here is the idea again, with an example." }));
let plan = [];
try { plan = JSON.parse(readFileSync(path.join(dir, "plan.json"), "utf8")); } catch { plan = []; }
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
    'import subprocess, sys\nsys.exit(subprocess.call([' + JSON.stringify(process.execPath) + ', ' + JSON.stringify(script) + '] + sys.argv[1:]))\n',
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

function base(port) {
  return 'http://127.0.0.1:' + port + '/';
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

function readJsonl(file) {
  if (!fs.existsSync(file)) return [];
  return fs
    .readFileSync(file, 'utf8')
    .split('\n')
    .filter((line) => line.trim().length > 0)
    .map((line) => JSON.parse(line));
}

function withdrawnIds(entries) {
  return new Set(
    entries
      .filter((entry) => entry && entry.kind === 'withdraw' && typeof entry.ref === 'string')
      .map((entry) => entry.ref),
  );
}

function liveOf(entries, kind) {
  const withdrawn = withdrawnIds(entries);
  return entries.filter((entry) => entry && entry.kind === kind && !withdrawn.has(entry.id));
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
    await delay(1000);
    return await fn(page);
  } finally {
    await context.close().catch(() => {});
  }
}

async function openFirstTask(page) {
  await page.getByTestId('nav-topics').click();
  await page.getByTestId('topics-view').waitFor({ state: 'visible', timeout: 20000 });
  const start = page
    .locator('[data-testid="topics-view"] button')
    .filter({ hasText: /start|open|begin|continue/i })
    .first();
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

async function nextStep(page) {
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
  await page.getByTestId('predict-input').fill('I expect the second reading to help only a little.');
  await waitUntil(() => reveal.isEnabled(), 10000, 100, 'predict reveal to enable after typing');
  await reveal.click();
  await nextStep(page);
  await page.getByTestId('step-explain').waitFor({ state: 'visible', timeout: 15000 });
  await nextStep(page);
  await page.getByTestId('step-worked').waitFor({ state: 'visible', timeout: 15000 });
  await nextStep(page);
  await page.getByTestId('step-faded').waitFor({ state: 'visible', timeout: 15000 });
  const radios = page.locator('[data-testid="step-faded"] input[type="radio"]');
  if (await radios.count()) {
    try {
      await radios.first().check({ timeout: 3000 });
    } catch {
      await radios.first().click({ force: true }).catch(() => {});
    }
  } else {
    const texts = page.locator('[data-testid="step-faded"] input[type="text"], [data-testid="step-faded"] textarea');
    if (await texts.count()) {
      await texts.first().fill('Retrieval strength fell; storage strength may still have grown');
    }
  }
  await page.getByTestId('faded-check-btn').click();
  await delay(300);
  await nextStep(page);
  await page.getByTestId('step-produce').waitFor({ state: 'visible', timeout: 15000 });
}

async function fillAnswers(page) {
  const areas = page.locator('[data-testid="step-produce"] textarea');
  const count = await areas.count();
  assert.ok(count >= ANSWERS.length, 'expected ' + ANSWERS.length + ' answer fields on produce, found ' + count);
  for (let index = 0; index < ANSWERS.length; index += 1) {
    await areas.nth(index).fill(ANSWERS[index]);
  }
  await page.getByTestId('confidence-solid').click({ timeout: 10000 });
}

async function assertSavedFailure(page, testId, rawReason) {
  const notice = page.getByTestId(testId);
  await notice.waitFor({ state: 'visible', timeout: 60000 });
  const line = notice.locator('p').first();
  await waitUntil(
    async () => normalize(await line.textContent()).endsWith(SAVED_SUFFIX),
    30000,
    200,
    testId + ' to show the 503 cause and "Your answer is saved.", got: ' + normalize(await notice.textContent()).slice(0, 300),
  );
  const shown = normalize(await line.textContent());
  const cause = shown.slice(0, shown.length - SAVED_SUFFIX.length).trim();
  assert.ok(cause.length > 0, 'the learner must see a cause before "Your answer is saved."');
  assert.notEqual(cause, OLD_FAILURE_TEXT, 'a 503 must show the server cause, not the generic failed line');
  assert.equal(cause.includes(rawReason), false, 'the raw provider detail must not appear inline');
  assert.equal(
    await anyVisible(page.getByText(rawReason, { exact: false })),
    false,
    'raw provider detail must sit behind Details, not on screen',
  );
  const details = notice.getByText('Details', { exact: true }).first();
  await details.waitFor({ state: 'visible', timeout: 10000 });
  await details.click();
  await waitUntil(
    () => anyVisible(notice.getByText(rawReason, { exact: false })),
    10000,
    100,
    'Details must show the raw provider detail "' + rawReason + '"',
  );
}

async function waitForPassed(page) {
  const summary = page.getByTestId('grade-summary');
  await summary.waitFor({ state: 'visible', timeout: 30000 });
  await waitUntil(
    async () => /^Passed\b/.test(normalize(await summary.textContent())),
    30000,
    200,
    'the grade summary to read Passed',
  );
}

function gradeLines(vault) {
  return readJsonl(path.join(vault, '_system', 'grades.jsonl')).filter((line) => line && line.type === 'grade');
}

async function answerProviderFailure(browser, root) {
  const fake = writeFake(root, 'answer', [
    { kind: 'fail', stderr: RAW_REASON },
    { kind: 'structured', structured: PASS_STRUCTURED },
  ]);
  const env = buildEnv(root, fake);
  await withServer(root, env, 'vault-w1a-answer', null, async (server) => {
    await withPage(browser, server, async (page) => {
      await walkToProduce(page);
      await fillAnswers(page);
      await page.getByTestId('check-answer-btn').click();
      await assertSavedFailure(page, 'grade-failure', RAW_REASON);

      const saved = readJsonl(path.join(server.vault, '_system', 'inbox.jsonl'));
      assert.equal(liveOf(saved, 'answers').length, 1, 'the failed answer must be saved exactly once');
      assert.ok(Object.values(liveOf(saved, 'answers')[0].fields || {}).includes(ANSWERS[0]));

      const retry = page.getByTestId('check-answer-btn');
      await waitUntil(() => retry.isEnabled(), 10000, 100, 'the retry button to enable');
      await retry.click();
      await page.getByTestId('grade-result').waitFor({ state: 'visible', timeout: 60000 });
      await waitForPassed(page);

      const inbox = readJsonl(path.join(server.vault, '_system', 'inbox.jsonl'));
      const live = liveOf(inbox, 'answers');
      assert.equal(live.length, 1, 'retrying must not post a duplicate answer: ' + JSON.stringify(inbox));
      const grades = gradeLines(server.vault).filter((grade) => grade.attempt === live[0].id);
      assert.equal(grades.length, 1, 'the saved answer must be graded once');
      assert.equal(grades[0].passed, true);
    });
  });
}

async function followUpProviderFailure(browser, root, edited) {
  const name = edited ? 'followup-edited' : 'followup-unchanged';
  const fake = writeFake(root, name, [
    { kind: 'structured', structured: FOLLOWUP_TRIGGER_STRUCTURED },
    { kind: 'fail', stderr: RAW_REASON },
    { kind: 'structured', structured: FOLLOWUP_REPLY_STRUCTURED },
  ]);
  const env = buildEnv(root, fake);
  await withServer(root, env, 'vault-w1a-' + name, null, async (server) => {
    await withPage(browser, server, async (page) => {
      await walkToProduce(page);
      await fillAnswers(page);
      await page.getByTestId('check-answer-btn').click();
      const input = page.getByTestId('followup-input');
      await input.waitFor({ state: 'visible', timeout: 60000 });
      await input.fill(FOLLOWUP_REPLY);
      await page.getByTestId('followup-submit').click();
      await assertSavedFailure(page, 'followup-failure', RAW_REASON);

      const answersId = liveOf(readJsonl(path.join(server.vault, '_system', 'inbox.jsonl')), 'answers')[0].id;
      const afterFailure = readJsonl(path.join(server.vault, '_system', 'inbox.jsonl'));
      const firstFollowUp = liveOf(afterFailure, 'follow-up');
      assert.equal(firstFollowUp.length, 1, 'the failed follow-up must be saved exactly once');
      assert.equal(firstFollowUp[0].ref, answersId, 'the follow-up must stay linked to the original answer');

      if (edited) {
        await input.fill(EDITED_REPLY);
      } else {
        assert.equal(await input.inputValue(), FOLLOWUP_REPLY, 'an unchanged retry keeps the learner reply');
      }
      const submit = page.getByTestId('followup-submit');
      await waitUntil(() => submit.isEnabled(), 10000, 100, 'the follow-up submit to enable');
      await submit.click();
      await waitForPassed(page);

      const inbox = readJsonl(path.join(server.vault, '_system', 'inbox.jsonl'));
      const allFollowUps = inbox.filter((entry) => entry && entry.kind === 'follow-up');
      const liveFollowUps = liveOf(inbox, 'follow-up');
      assert.equal(liveFollowUps.length, 1, 'exactly one live follow-up must remain: ' + JSON.stringify(allFollowUps));
      const live = liveFollowUps[0];
      assert.equal(live.ref, answersId, 'the follow-up must remain linked to the original answer, not locked out');
      const reply = Object.values(live.fields || {})[0];
      assert.equal(reply, edited ? EDITED_REPLY : FOLLOWUP_REPLY);
      if (edited) {
        assert.equal(allFollowUps.length, 2, 'editing the reply withdraws the old follow-up and adds one new');
        assert.ok(
          inbox.some((entry) => entry.kind === 'withdraw' && entry.ref === allFollowUps[0].id),
          'the old follow-up must be withdrawn',
        );
      } else {
        assert.equal(allFollowUps.length, 1, 'an unchanged retry must not post another follow-up');
      }
      const followGrades = gradeLines(server.vault).filter((grade) => grade.kind === 'follow-up');
      assert.equal(followGrades.length, 1, 'the follow-up must be graded once');
      assert.equal(followGrades[0].attempt, live.id);
      assert.equal(followGrades[0].passed, true);
    });
  });
}

function isoDaysAgo(days, hour = 12) {
  const value = new Date(Date.now() - days * 86400000);
  value.setHours(hour, 0, 0, 0);
  return value.toISOString();
}

function metGrade(topic, task, skill, q, daysAgo, attempt) {
  const ts = isoDaysAgo(daysAgo);
  return {
    type: 'grade', id: 'g-' + attempt, ts, answered: ts, topic, task, attempt, passed: true,
    questions: [{ q, skill, points: {}, errors: [], outcome: 'met' }],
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

function unitOf(topic, task, prompt) {
  return {
    schema: 1,
    id: task,
    topic,
    title: task,
    steps: [{
      kind: 'produce',
      closed_book: true,
      calculator: false,
      questions: [{ n: 1, prompt }],
    }],
  };
}

function graphOf(topic, skills) {
  return {
    schema: 1,
    topic,
    version: 1,
    regions: [{ code: 'A', name: 'Core' }],
    skills: skills.map((skill) => ({
      id: skill.id, name: skill.name, region: 'A', can: 'Can do it.', requires: [],
    })),
  };
}

function seedRecallVault(vault) {
  const topics = [
    {
      id: 'alpha', title: 'Alpha Topic', task: 'a-1', skill: 'skill-a', skillName: 'Alpha Skill',
      ghost: 'ghost-a', ghostName: 'Ghost Alpha', prompt: 'Explain alpha in your own words.',
    },
    {
      id: 'beta', title: 'Beta Topic', task: 'b-1', skill: 'skill-b', skillName: 'Beta Skill',
      ghost: 'ghost-b', ghostName: 'Ghost Beta', prompt: 'Explain beta in your own words.',
    },
  ];
  const state = { schema: 2, updated: isoDaysAgo(0), learner: 'Kim', topics: [], recall: [], linked_topics: [] };
  const grades = [];
  for (const topic of topics) {
    state.topics.push({
      id: topic.id,
      title: topic.title,
      path: topic.id,
      color: '#13a38b',
      queue: [{
        id: topic.task, kind: 'lesson', status: 'done',
        label: topic.task.toUpperCase(), title: topic.task,
        unit: topic.id + '/units/' + topic.task + '.json',
      }],
    });
    writeJson(path.join(vault, topic.id, 'graph.json'), graphOf(topic.id, [
      { id: topic.skill, name: topic.skillName },
      { id: topic.ghost, name: topic.ghostName },
    ]));
    writeJson(path.join(vault, topic.id, 'units', topic.task + '.json'),
      unitOf(topic.id, topic.task, topic.prompt));
    writeText(path.join(vault, '_system', 'keys', topic.id, topic.task + '.md'),
      keyText(topic.task, topic.skill, ['1a']));
    grades.push(
      metGrade(topic.id, topic.task, topic.skill, topic.task + '#1', 24, topic.id + '-1'),
      metGrade(topic.id, topic.task, topic.skill, topic.task + '#1', 21, topic.id + '-2'),
      metGrade(topic.id, 'ghost-task', topic.ghost, 'ghost-task#1', 24, topic.id + '-ghost-1'),
      metGrade(topic.id, 'ghost-task', topic.ghost, 'ghost-task#1', 21, topic.id + '-ghost-2'),
    );
  }
  writeJson(path.join(vault, '_system', 'state.json'), state);
  writeLines(path.join(vault, '_system', 'grades.jsonl'), grades);
  writeText(path.join(vault, '_system', 'inbox.jsonl'), '');
}

async function findEnabledRetryButton(page) {
  const buttons = page.getByRole('button', { name: /check answers|retry/i });
  const count = await buttons.count();
  for (let index = 0; index < count; index += 1) {
    const button = buttons.nth(index);
    if ((await button.isVisible()) && !(await button.isDisabled())) return button;
  }
  return null;
}

async function recallProviderFailure(browser, root) {
  const fake = writeFake(root, 'recall', [
    { kind: 'fail', stderr: RAW_REASON },
    { kind: 'recall' },
    { kind: 'recall' },
  ]);
  const env = buildEnv(root, fake);
  await withServer(root, env, 'vault-w1a-recall', seedRecallVault, async (server) => {
    await withPage(browser, server, async (page) => {
      await page.goto(server.url, { waitUntil: 'load' });
      await delay(800);
      await page.getByTestId('rail-recall').click();
      await page.locator('.card-title', { hasText: 'Warm-up Recall' }).waitFor({ state: 'visible', timeout: 20000 });
      const areas = page.locator('textarea');
      const count = await areas.count();
      assert.ok(count >= 2, 'expected two recall answer fields, found ' + count);
      for (let index = 0; index < count; index += 1) {
        await areas.nth(index).fill('An answer from memory ' + index);
      }
      const first = await findEnabledRetryButton(page);
      assert.ok(first, 'Check answers must be enabled');
      await first.click();
      await assertSavedFailure(page, 'recall-failure', RAW_REASON);

      await waitUntil(
        async () => (await anyVisible(page.getByText('Explain alpha in your own words.', { exact: false })))
          && (await anyVisible(page.getByText('Explain beta in your own words.', { exact: false }))),
        15000,
        200,
        'the submitted recall questions to stay on screen after the failure',
      );
      let retry = null;
      await waitUntil(async () => {
        retry = await findEnabledRetryButton(page);
        return retry !== null;
      }, 15000, 200, 'the recall check or retry button to enable');
      await retry.click();
      await waitUntil(
        async () => (await page.getByTestId('grade-result').count()) >= 2,
        60000,
        250,
        'two recall grade results after retry',
      );

      const inbox = readJsonl(path.join(server.vault, '_system', 'inbox.jsonl'));
      const liveRecall = liveOf(inbox, 'recall');
      assert.equal(liveRecall.length, 2, 'retrying recall must not post duplicate entries: ' + JSON.stringify(inbox));
      assert.deepEqual([...new Set(liveRecall.map((entry) => entry.topic))].sort(), ['alpha', 'beta']);
      const recallGrades = gradeLines(server.vault).filter((grade) => grade.kind === 'recall');
      assert.equal(recallGrades.length, 2, 'each recall group must be graded once');
    });
  });
}

const CHECKS = [
  ['W1A answer provider failure shows saved 503 line and retries once', answerProviderFailure],
  ['W1A follow-up provider failure unchanged retry', (browser, root) => followUpProviderFailure(browser, root, false)],
  ['W1A follow-up provider failure edited retry', (browser, root) => followUpProviderFailure(browser, root, true)],
  ['W1A recall provider failure shows saved 503 line and retries once', recallProviderFailure],
];

async function main() {
  const root = fs.mkdtempSync(path.join(os.tmpdir(), 'edu4self-wave1a-'));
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
