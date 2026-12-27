import assert from 'node:assert/strict';
import fs from 'node:fs';
import os from 'node:os';
import path from 'node:path';
import { freePort, initVault, launchBrowser, openAnswerForm, run, startServer, stopServer } from './harness.mjs';

const VIEWPORT = { width: 1440, height: 900 };
const TOPIC = 'how-learning-works';
const REPAIR = 'hlw-lesson-01';
const BLOCKED = 'hlw-lesson-02';
const NEXT_READY = 'hlw-probe-01';
const SKILL_NAME = 'Storage and retrieval strength';
const RECALL_QUESTION =
  "In your own words: what's the difference between retrieval strength and storage strength?";
const STATUS_LINE = 'Not checked from memory yet: ' + SKILL_NAME + '. It comes back in your next warm-up.';
const MISS_ANSWER = 'TRIGGER_MISS. Familiarity is the same thing as learning.';

const delay = (ms) => new Promise((resolve) => setTimeout(resolve, ms));

function base(port) {
  return 'http://127.0.0.1:' + port + '/';
}

function reasonOf(error) {
  const message = error && error.message ? error.message : String(error);
  return message.replace(/\s+/g, ' ').slice(0, 2000);
}

function normalize(text) {
  return String(text === null || text === undefined ? '' : text).replace(/\s+/g, ' ').trim();
}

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

const FAKE_CLAUDE = `#!/usr/bin/env python3
import json
import sys

args = sys.argv[1:]
if "--help" in args or "-h" in args:
    print("Usage: claude [options] [prompt]")
    sys.exit(0)
if args[:2] == ["auth", "status"]:
    print(json.dumps({"loggedIn": True, "authMethod": "claude.ai"}))
    sys.exit(0)
prompt = args[args.index("-p") + 1] if "-p" in args and args.index("-p") + 1 < len(args) and not args[args.index("-p") + 1].startswith("-") else sys.stdin.read()
schema = {}
if "--json-schema" in args:
    try:
        schema = json.loads(args[args.index("--json-schema") + 1])
    except ValueError:
        schema = {}

items = []
miss = "TRIGGER_MISS" in prompt


def walk(node):
    if isinstance(node, dict):
        props = node.get("properties")
        if isinstance(props, dict) and "points" in props:
            numbers = (props.get("n") or {}).get("enum") or []
            number = numbers[0] if numbers else None
            point_ids = list((props.get("points") or {}).get("properties") or {})
            missed = miss and number == 1
            items.append({"n": number, "points": {pid: not missed for pid in point_ids},
                          "errors": [], "unsure": False})
            return
        for value in node.values():
            walk(value)
    elif isinstance(node, list):
        for value in node:
            walk(value)


walk(schema)
print(json.dumps({
    "type": "result", "subtype": "success", "is_error": False, "session_id": "e2e-readiness",
    "structured_output": {"title": "Checked against the answer key",
                          "detail": "Every required point was checked.",
                          "teach": None, "questions": items, "follow_up": None},
}))
`;

function writeFakeClaude(root) {
  const file = path.join(root, 'fake-claude.py');
  fs.writeFileSync(file, FAKE_CLAUDE);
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
  };
}

function writeFile(file, text) {
  fs.mkdirSync(path.dirname(file), { recursive: true });
  fs.writeFileSync(file, text);
}

function seedReadiness(vault) {
  const system = path.join(vault, '_system');
  const statePath = path.join(system, 'state.json');
  const state = JSON.parse(fs.readFileSync(statePath, 'utf8'));
  const topic = state.topics.find((item) => item.id === TOPIC);
  if (!topic) throw new Error('example topic not found in ' + statePath);
  topic.queue.unshift({
    id: BLOCKED,
    kind: 'lesson',
    status: 'todo',
    label: 'Lesson 02',
    title: 'Spacing that sticks',
    why: 'Builds on what lesson 01 taught.',
    href: '/vault/' + TOPIC + '/lessons/0002-spacing.html',
    skills: ['rereading-familiarity'],
    effort: '10 min',
    submit: { type: 'answers', intro: 'Answer from memory.', fields: ['1. Why does spacing beat cramming?'] },
  });
  fs.writeFileSync(statePath, JSON.stringify(state, null, 1) + '\n');

  writeFile(
    path.join(vault, TOPIC, 'lessons', '0002-spacing.html'),
    '<!doctype html><html><body><p>Spacing beats cramming.</p></body></html>\n',
  );
  writeFile(
    path.join(system, 'keys', TOPIC, BLOCKED + '.md'),
    ['# Answer key: ' + BLOCKED, '', '## 1. Spacing', '', 'Skill: rereading-familiarity', '',
     'Required:', '- 1a. Spaced practice forces retrieval after forgetting.', ''].join('\n'),
  );

  const answered = new Date(Date.now() - 24 * 3600 * 1000).toISOString();
  const missed = {
    type: 'grade',
    id: 'g-seed-miss',
    ts: answered,
    answered,
    topic: TOPIC,
    task: REPAIR,
    attempt: 'a-seed-miss',
    kind: 'answers',
    honor: true,
    title: 'Checked against the answer key',
    detail: 'Two strengths were treated as one.',
    passed: false,
    questions: [
      {
        q: 1,
        skill: 'storage-vs-retrieval-strength',
        points: { '1a': false, '1b': false },
        errors: ['conflated familiarity with learning'],
        outcome: 'missed',
      },
    ],
  };
  fs.writeFileSync(path.join(system, 'grades.jsonl'), JSON.stringify(missed) + '\n');
}

async function withServer(root, env, name, fn) {
  const vault = path.join(root, name);
  const port = await freePort();
  initVault(vault, port, env, { name: 'Kim' });
  seedReadiness(vault);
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
    await page.getByTestId('nav-today').waitFor({ state: 'visible', timeout: 30000 });
    return await fn(page);
  } finally {
    await context.close().catch(() => {});
  }
}

async function openRepairLesson(page) {
  await page.getByTestId('nav-topics').click();
  await page.getByTestId('topics-view').waitFor({ state: 'visible', timeout: 20000 });
  const row = page.locator('.queue-item').filter({ hasText: 'Retrieval beats rereading' }).first();
  await row.getByRole('button', { name: /^(Start|Open)$/ }).first().click();
  await page.getByTestId('session-topic').waitFor({ state: 'visible', timeout: 20000 });
  const frame = page.getByTestId('legacy-iframe');
  await frame.waitFor({ state: 'visible', timeout: 20000 });
  const src = String(await frame.getAttribute('src'));
  assert.ok(
    src.includes('0001-retrieval-beats-rereading.html'),
    'the repair lesson (lesson 01) must open, not the blocked one; got ' + src,
  );
}

async function walkToProduce(page) {
  await openAnswerForm(page);
}

async function submitMiss(page) {
  const areas = page.locator('[data-testid="step-produce"] textarea');
  const count = await areas.count();
  assert.ok(count >= 3, 'expected three answer fields, found ' + count);
  for (let index = 0; index < 3; index += 1) await areas.nth(index).fill(MISS_ANSWER);
  await page.getByTestId('confidence-solid').click({ timeout: 10000 });
  await page.getByTestId('check-answer-btn').click();
  const grade = page.getByTestId('grade-result');
  await grade.waitFor({ state: 'visible', timeout: 60000 });
}

async function opensOnRepairLesson(browser, root, env) {
  await withServer(root, env, 'vault-readiness-open', async (server) => {
    await withPage(browser, server, async (page) => {
      await page.getByTestId('session-topic').waitFor({ state: 'visible', timeout: 30000 });
      await openRepairLesson(page);
    });
  });
}

async function statusLine(browser, root, env) {
  await withServer(root, env, 'vault-readiness-status', async (server) => {
    await withPage(browser, server, async (page) => {
      const status = page.getByTestId('unproven-status');
      await status.waitFor({ state: 'visible', timeout: 30000 });
      assert.equal(normalize(await status.innerText()), STATUS_LINE, 'the status line must read exactly as written');
    });
  });
}

async function warmupAsksUnproven(browser, root, env) {
  await withServer(root, env, 'vault-readiness-warmup', async (server) => {
    await withPage(browser, server, async (page) => {
      await page.getByTestId('recall-progress').waitFor({ state: 'visible', timeout: 20000 });
      const field = page.locator('label.field').filter({ hasText: RECALL_QUESTION }).first();
      await field.waitFor({ state: 'visible', timeout: 20000 });
      const text = normalize(await field.innerText());
      assert.ok(text.includes(RECALL_QUESTION), 'the warm-up must ask the unproven skill; got ' + text.slice(0, 300));
    });
  });
}

async function moveOnOpensNextReady(browser, root, env) {
  await withServer(root, env, 'vault-readiness-moveon', async (server) => {
    await withPage(browser, server, async (page) => {
      await walkToProduce(page);
      await submitMiss(page);
      const prompt = page.getByTestId('unproven-prompt');
      await prompt.waitFor({ state: 'visible', timeout: 30000 });
      assert.equal(
        normalize(await prompt.innerText()),
        'Not checked from memory yet: ' + SKILL_NAME + '.',
        'the failed panel must name the skill this lesson left unproven',
      );
      const moveOn = page.getByTestId('move-on');
      await moveOn.waitFor({ state: 'visible', timeout: 10000 });
      await moveOn.click();
      const iframe = page.getByTestId('legacy-iframe');
      await iframe.waitFor({ state: 'visible', timeout: 30000 });
      const src = String(await iframe.getAttribute('src'));
      assert.ok(
        src.includes('probes/0001-how-you-study-now.md'),
        'Move on must open the next ready task (' + NEXT_READY + '); got ' + src,
      );
    });
  });
}

const TEST_NAMES = [
  'R1.1 opens on the ready repair lesson, not the blocked one',
  'R1.2 Session names the skills not checked from memory yet',
  'R1.3 the warm-up asks the unproven skill',
  'R1.4 a failed grade offers Move on, which opens the next ready task',
];

async function main() {
  const root = fs.mkdtempSync(path.join(os.tmpdir(), 'edu4self-readiness-'));
  let browser = null;
  let env = null;
  let setupError = null;
  try {
    env = buildEnv(root, writeFakeClaude(root));
    browser = await launchBrowser();
  } catch (error) {
    setupError = error;
  }

  const tests = [
    [TEST_NAMES[0], () => opensOnRepairLesson(browser, root, env)],
    [TEST_NAMES[1], () => statusLine(browser, root, env)],
    [TEST_NAMES[2], () => warmupAsksUnproven(browser, root, env)],
    [TEST_NAMES[3], () => moveOnOpensNextReady(browser, root, env)],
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
