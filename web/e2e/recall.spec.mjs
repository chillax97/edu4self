import assert from 'node:assert/strict';
import fs from 'node:fs';
import os from 'node:os';
import path from 'node:path';
import { fileURLToPath } from 'node:url';
import { freePort, initVault, launchBrowser, run, startServer, stopServer } from './harness.mjs';

const HERE = path.dirname(fileURLToPath(import.meta.url));
const VIEWPORT = { width: 1440, height: 900 };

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

function reasonOf(error) {
  const message = error && error.message ? error.message : String(error);
  return message.replace(/\s+/g, ' ').slice(0, 2000);
}

const FAKE_SOURCE = `
import json
import os
import sys

args = sys.argv[1:]
if "--help" in args or "-h" in args:
    print("Usage: claude [options] [prompt]\\n\\nCommands:\\n  auth   Manage authentication")
    sys.exit(0)
if args[:2] == ["auth", "status"]:
    print(json.dumps({"loggedIn": True, "authMethod": "claude.ai", "apiProvider": "firstParty"}))
    sys.exit(0)
prompt = args[args.index("-p") + 1] if "-p" in args and args.index("-p") + 1 < len(args) and not args[args.index("-p") + 1].startswith("-") else sys.stdin.read()
schema = {}
if "--json-schema" in args:
    try:
        schema = json.loads(args[args.index("--json-schema") + 1])
    except ValueError:
        schema = {}
log = os.environ.get("FAKE_CLAUDE_LOG")
if log:
    with open(log, "a", encoding="utf-8") as fh:
        fh.write(json.dumps({"prompt": prompt}) + "\\n")
items = []

def walk(node):
    if isinstance(node, dict):
        props = node.get("properties")
        if isinstance(props, dict) and "recall" in props and "points" in props:
            enum = (props.get("recall") or {}).get("enum") or []
            point_ids = list(((props.get("points") or {}).get("properties") or {}).keys())
            if enum:
                items.append({"recall": enum[0], "points": {pid: True for pid in point_ids},
                              "errors": [], "unsure": False})
            return
        for value in node.values():
            walk(value)
    elif isinstance(node, list):
        for value in node:
            walk(value)

walk(schema)
print(json.dumps({
    "type": "result", "subtype": "success", "is_error": False, "session_id": "e2e-s2b",
    "modelUsage": {"fake-model": {"input_tokens": 1}},
    "structured_output": {"title": "Checked", "detail": "Graded against the answer key.",
                          "questions": items, "follow_up": None},
}))
`;

function writeFakeClaude(dir) {
  fs.mkdirSync(dir, { recursive: true });
  const file = path.join(dir, 'fake-claude.py');
  fs.writeFileSync(file, FAKE_SOURCE);
  fs.chmodSync(file, 0o755);
  return file;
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
    FAKE_CLAUDE_LOG: path.join(root, 'fake-claude.log'),
  };
}

function base(port) {
  return 'http://127.0.0.1:' + port + '/';
}

async function withServer(root, env, name, fn, inbox = []) {
  const vault = path.join(root, name);
  const port = await freePort();
  initVault(vault, port, env, { name: 'Kim' });
  seedVault(vault, inbox);
  const server = await startServer(vault, port, env);
  try {
    return await fn({ vault, port, url: server.url });
  } finally {
    await stopServer(server);
  }
}

function writeText(file, text) {
  fs.mkdirSync(path.dirname(file), { recursive: true });
  fs.writeFileSync(file, text, 'utf8');
}

function writeJson(file, value) {
  writeText(file, JSON.stringify(value, null, 1));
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

function seedVault(vault, inbox = []) {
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
        submit: { type: 'answers', fields: ['1. ' + topic.prompt] },
      }],
    });
    writeJson(path.join(vault, topic.id, 'graph.json'), graphOf(topic.id, [
      { id: topic.skill, name: topic.skillName },
      { id: topic.ghost, name: topic.ghostName },
    ]));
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
  writeText(path.join(vault, '_system', 'grades.jsonl'),
    grades.map((grade) => JSON.stringify(grade)).join('\n') + '\n');
  writeText(path.join(vault, '_system', 'inbox.jsonl'),
    inbox.map((entry) => JSON.stringify(entry)).join('\n') + (inbox.length ? '\n' : ''));
  return state;
}

async function readApiState(page) {
  const response = await page.request.get(new URL('api/state', page.url()).href);
  assert.equal(response.status(), 200, 'GET /api/state must return 200');
  return response.json();
}

function readJsonl(file) {
  if (!fs.existsSync(file)) return [];
  return fs
    .readFileSync(file, 'utf8')
    .split('\n')
    .filter((line) => line.trim().length > 0)
    .map((line) => JSON.parse(line));
}

async function openRecall(page, url) {
  await page.goto(url, { waitUntil: 'load' });
  await delay(800);
  await page.locator('.card-title', { hasText: 'Warm-up Recall' }).waitFor({ state: 'visible', timeout: 20000 });
}

async function recallQuestions(page) {
  const response = await page.request.get(new URL('api/state', page.url()).href);
  assert.equal(response.status(), 200, 'GET /api/state must return 200');
  const payload = await response.json();
  return (payload.derived && payload.derived.recall && payload.derived.recall.questions) || [];
}

async function answerCurrentRecall(page, answer) {
  const card = page.locator('.warmup-card');
  await card.locator('textarea').first().fill(answer);
  await card.getByRole('button', { name: 'Check answer', exact: true }).click();
  await page.getByTestId('grade-result').waitFor({ state: 'visible', timeout: 60000 });
}

async function advanceRecall(page) {
  await page.getByTestId('recall-advance').click();
}

async function missingButtonIndex(block, name) {
  return block.evaluate((root, wanted) => {
    const buttons = [...root.querySelectorAll('[data-testid="recall-request-btn"]')];
    return buttons.findIndex((button) => {
      let node = button;
      while (node && node !== root) {
        if ((node.textContent || '').includes(wanted)) return true;
        node = node.parentElement;
      }
      return false;
    });
  }, name);
}

async function requestButtonFor(page, name) {
  const block = page.getByTestId('recall-missing');
  const index = await missingButtonIndex(block, name);
  assert.ok(index >= 0, 'no Ask tutor to write one button inside the item for ' + name);
  return block.getByTestId('recall-request-btn').nth(index);
}

function topicTitle(state, topicId) {
  const topic = (state.topics || []).find((item) => item.id === topicId);
  return topic ? topic.title : topicId;
}

async function checkAutoQuestionRenders(browser, root, env) {
  await withServer(root, env, 's2b-question', async ({ url }) => {
    const context = await browser.newContext({ viewport: VIEWPORT });
    try {
      const page = await context.newPage();
      await openRecall(page, url);
      const questions = await recallQuestions(page);
      assert.equal(questions.length, 2, 'expected two due auto questions, got ' + JSON.stringify(questions));
      const progress = page.getByTestId('recall-progress');
      await waitUntil(
        async () => ((await progress.textContent()) || '').replace(/\s+/g, ' ').trim() === 'question 1 of 2',
        10000,
        100,
        'question 1 of 2',
      );
      await page.getByText(questions[0].q).first().waitFor({ state: 'visible', timeout: 10000 });
      assert.equal(await page.getByText(questions[1].q).count(), 0, 'question 2 must wait until question 1 is graded');
      await answerCurrentRecall(page, 'An answer from memory');
      assert.equal(await page.locator('.warmup-card textarea').count(), 1, 'only one question shows at a time');
      await advanceRecall(page);
      await page.getByText(questions[1].q).first().waitFor({ state: 'visible', timeout: 10000 });
      const label = ((await progress.textContent()) || '').replace(/\s+/g, ' ').trim();
      assert.equal(label, 'question 2 of 2');
    } finally {
      await context.close().catch(() => {});
    }
  });
}

async function checkMultiTopicSubmit(browser, root, env) {
  await withServer(root, env, 's2b-submit', async ({ url, vault }) => {
    const context = await browser.newContext({ viewport: VIEWPORT });
    try {
      const page = await context.newPage();
      await openRecall(page, url);
      const questions = await recallQuestions(page);
      assert.ok(questions.length >= 2, 'expected at least two due questions, found ' + questions.length);
      for (let index = 0; index < questions.length; index += 1) {
        await page.getByText(questions[index].q).first().waitFor({ state: 'visible', timeout: 15000 });
        assert.equal(await page.locator('.warmup-card textarea').count(), 1, 'one question item at a time');
        await answerCurrentRecall(page, 'An answer from memory ' + index);
        await advanceRecall(page);
      }
      await page.locator('.card-title', { hasText: 'Warm-up Recall' }).waitFor({ state: 'hidden', timeout: 15000 });
      const entries = readJsonl(path.join(vault, '_system', 'inbox.jsonl'))
        .filter((entry) => entry.kind === 'recall');
      assert.equal(entries.length, questions.length, 'one recall submission per question, got ' + entries.length);
      for (const entry of entries) {
        assert.equal(entry.task, 'recall');
        assert.equal(entry.recall.length, 1, 'each recall submission holds one question');
        assert.match(entry.recall[0], /^auto:/);
      }
      const topics = new Set(entries.map((entry) => entry.topic));
      assert.deepEqual([...topics].sort(), ['alpha', 'beta']);
      const grades = readJsonl(path.join(vault, '_system', 'grades.jsonl'))
        .filter((grade) => grade.type === 'grade' && grade.kind === 'recall');
      assert.ok(grades.length >= questions.length, 'each recall attempt must be graded');
    } finally {
      await context.close().catch(() => {});
    }
  });
}

async function checkMissingBlock(browser, root, env) {
  await withServer(root, env, 's2b-missing', async ({ url }) => {
    const context = await browser.newContext({ viewport: VIEWPORT });
    try {
      const page = await context.newPage();
      await openRecall(page, url);
      const block = page.getByTestId('recall-missing');
      await block.waitFor({ state: 'visible', timeout: 20000 });
      const payload = await readApiState(page);
      const missing = payload.derived.recall.missing;
      assert.ok(Array.isArray(missing) && missing.length >= 2, 'expected missing due skills, got ' + JSON.stringify(missing));
      const text = (await block.textContent()) || '';
      for (const item of missing) {
        assert.ok(text.includes(item.name), 'missing block must name ' + item.name);
        assert.ok(text.includes(topicTitle(payload.state, item.topic)),
          'missing block must show the topic title for ' + item.topic);
        assert.ok(text.includes(item.due), 'missing block must show the due date ' + item.due);
      }
      assert.match(text, /no recall question/i);
      assert.match(text, /answer key/i);
      const buttons = block.getByTestId('recall-request-btn');
      assert.equal(await buttons.count(), missing.length, 'one Ask tutor button per missing skill');
      for (let index = 0; index < missing.length; index += 1) {
        assert.equal((await buttons.nth(index).textContent()).trim(), 'Ask tutor to write one');
        assert.equal(await buttons.nth(index).isDisabled(), false);
      }
    } finally {
      await context.close().catch(() => {});
    }
  });
}

async function checkRequestButton(browser, root, env) {
  await withServer(root, env, 's2b-request', async ({ url, vault }) => {
    const context = await browser.newContext({ viewport: VIEWPORT });
    try {
      const page = await context.newPage();
      await openRecall(page, url);
      await page.getByTestId('recall-missing').waitFor({ state: 'visible', timeout: 20000 });
      const payload = await readApiState(page);
      const ghost = payload.derived.recall.missing.find((item) => item.name === 'Ghost Alpha');
      assert.ok(ghost, 'Ghost Alpha must be missing a recall question');
      const button = await requestButtonFor(page, 'Ghost Alpha');
      assert.equal((await button.textContent()).trim(), 'Ask tutor to write one');
      await button.click();
      await waitUntil(async () => ((await button.textContent()) || '').trim() === 'Requested', 15000, 200,
        'the button to say Requested');
      await waitUntil(async () => {
        const entries = readJsonl(path.join(vault, '_system', 'inbox.jsonl'));
        return entries.some((entry) => entry.kind === 'note' && entry.topic === ghost.topic);
      }, 15000, 200, 'the note inbox entry');
      const note = readJsonl(path.join(vault, '_system', 'inbox.jsonl'))
        .find((entry) => entry.kind === 'note' && entry.topic === ghost.topic);
      assert.equal(note.task, 'recall');
      assert.equal(note.title, 'Recall question needed');
      assert.ok(note.note.includes(ghost.skill), 'note must name the skill');
      assert.ok(note.note.includes(ghost.name), 'note must name the skill name');
      assert.ok(note.note.includes(ghost.due), 'note must name the due date');
      assert.equal(await button.isDisabled(), true, 'the button must be disabled once requested');
    } finally {
      await context.close().catch(() => {});
    }
  });
}

async function checkAlreadyRequested(browser, root, env) {
  const note = {
    id: 'n-preexisting',
    ts: isoDaysAgo(0, 9),
    topic: 'beta',
    task: 'recall',
    kind: 'note',
    title: 'Recall question needed',
    note: 'ghost-b Ghost Beta needs a recall question',
    fields: {},
    honor: false,
  };
  await withServer(root, env, 's2b-requested', async ({ url }) => {
    const context = await browser.newContext({ viewport: VIEWPORT });
    try {
      const page = await context.newPage();
      await openRecall(page, url);
      const block = page.getByTestId('recall-missing');
      await block.waitFor({ state: 'visible', timeout: 20000 });
      const button = await requestButtonFor(page, 'Ghost Beta');
      assert.equal((await button.textContent()).trim(), 'Requested',
        'a pending recall note must label its button Requested');
      assert.equal(await button.isDisabled(), true, 'a pending recall note must disable its button');
      const ghostA = await requestButtonFor(page, 'Ghost Alpha');
      assert.equal((await ghostA.textContent()).trim(), 'Ask tutor to write one');
      assert.equal(await ghostA.isDisabled(), false);
    } finally {
      await context.close().catch(() => {});
    }
  }, [note]);
}

const TEST_NAMES = [
  'item7 auto recall question renders',
  'item7 multi-topic recall submits per topic and grades',
  'item7 missing block lists due skills',
  'item7 request button posts a note and says Requested',
  'item7 pre-requested skill shows Requested on load',
];

async function main() {
  const root = fs.mkdtempSync(path.join(os.tmpdir(), 'edu4self-recall-'));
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

  const tests = [
    ['item7 auto recall question renders', () => checkAutoQuestionRenders(browser, root, env)],
    ['item7 multi-topic recall submits per topic and grades', () => checkMultiTopicSubmit(browser, root, env)],
    ['item7 missing block lists due skills', () => checkMissingBlock(browser, root, env)],
    ['item7 request button posts a note and says Requested', () => checkRequestButton(browser, root, env)],
    ['item7 pre-requested skill shows Requested on load', () => checkAlreadyRequested(browser, root, env)],
  ];

  let passed = 0;
  if (setupError) {
    for (const name of TEST_NAMES) {
      console.log('FAIL ' + name + ': harness: ' + reasonOf(setupError));
    }
  } else {
    for (const [name, run] of tests) {
      try {
        await run();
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
