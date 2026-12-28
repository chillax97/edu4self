import assert from 'node:assert/strict';
import fs from 'node:fs';
import os from 'node:os';
import path from 'node:path';
import { freePort, initVault, launchBrowser, run, startServer, stopServer } from './harness.mjs';

const VIEWPORT = { width: 1440, height: 900 };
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
  return String(text === null || text === undefined ? '' : text)
    .replace(/\s+/g, ' ')
    .trim();
}

function writeJson(file, value) {
  fs.mkdirSync(path.dirname(file), { recursive: true });
  fs.writeFileSync(file, JSON.stringify(value, null, 1) + '\n');
}

function writeLines(file, entries) {
  fs.mkdirSync(path.dirname(file), { recursive: true });
  fs.writeFileSync(file, entries.map((entry) => JSON.stringify(entry)).join('\n') + '\n');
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
    await fn(page);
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

let gradeSequence = 0;

function grade(fields) {
  gradeSequence += 1;
  const passed = fields.passed === undefined ? true : fields.passed;
  return {
    type: 'grade',
    id: fields.id || 'g-w2i-' + gradeSequence,
    ts: fields.ts || '2026-12-05T12:30:00+03:00',
    attempt: fields.attempt || 'a-w2i-' + gradeSequence,
    answered: (fields.answered || '2026-12-05') + 'T12:00:00+03:00',
    topic: 'how-learning-works',
    task: 'hlw-lesson-01',
    kind: 'answers',
    honor: true,
    title: fields.title || 'Attempt',
    detail: fields.detail || 'Every required point was checked.',
    passed,
    regrade_of: fields.regrade_of,
    questions: [
      {
        q: 'hlw-lesson-01#1',
        skill: 'retrieval',
        points: { '1a': passed },
        errors: passed ? [] : ['Wrong.'],
        outcome: passed ? 'met' : 'missed',
        missing: {},
      },
    ],
  };
}

function rowPair(fields) {
  const oldGrade = grade({
    id: fields.oldId,
    attempt: fields.attempt,
    answered: fields.date,
    ts: fields.date + 'T12:30:00+03:00',
    title: fields.title,
    passed: false,
  });
  const newGrade = grade({
    id: fields.newId,
    attempt: fields.attempt,
    answered: fields.date,
    ts: fields.date + 'T13:30:00+03:00',
    title: fields.title,
    passed: fields.passed === undefined ? true : fields.passed,
    regrade_of: fields.oldId,
  });
  const dispute = {
    state: fields.state,
    regrade: fields.newId,
    ts: fields.date + 'T13:30:00+03:00',
  };
  if (fields.up) dispute.up = fields.up;
  if (fields.down) dispute.down = fields.down;
  return { oldGrade, newGrade, dispute };
}

const ROWS = [
  {
    title: 'Dispute mixed',
    oldId: 'g-mix-old',
    newId: 'g-mix-new',
    attempt: 'a-mix',
    date: '2026-12-05',
    state: 'mixed',
    up: ['hlw-lesson-01#1'],
    down: ['hlw-lesson-01#2'],
    expected: 'Regraded: Q1 went up and Q2 went down.',
  },
  {
    title: 'Dispute lowered',
    oldId: 'g-low-old',
    newId: 'g-low-new',
    attempt: 'a-low',
    date: '2026-12-04',
    state: 'lowered',
    down: ['hlw-lesson-01#2'],
    expected: 'Regraded: Q2 went down.',
  },
  {
    title: 'Dispute won named',
    oldId: 'g-won-old',
    newId: 'g-won-new',
    attempt: 'a-won',
    date: '2026-12-03',
    state: 'won',
    up: ['hlw-lesson-01#1'],
    expected: 'Regraded: you were right about Q1.',
  },
  {
    title: 'Dispute recall fallback',
    oldId: 'g-rec-old',
    newId: 'g-rec-new',
    attempt: 'a-rec',
    date: '2026-12-02',
    state: 'won',
    up: ['r1'],
    expected: 'Regraded: you were right (1 question went up).',
  },
  {
    title: 'Dispute cross-task fallback',
    oldId: 'g-cross-old',
    newId: 'g-cross-new',
    attempt: 'a-cross',
    date: '2026-12-01',
    state: 'won',
    up: ['other-task#1'],
    expected: 'Regraded: you were right (1 question went up).',
  },
  {
    title: 'Dispute mixed fallback',
    oldId: 'g-mixfb-old',
    newId: 'g-mixfb-new',
    attempt: 'a-mixfb',
    date: '2026-11-30',
    state: 'mixed',
    up: ['r1'],
    down: ['r2'],
    expected: 'Regraded: 1 question went up and 1 question went down.',
  },
];

async function historyMixedLoweredDisputes(browser, root, env) {
  const grades = [];
  const disputeTable = {};
  for (const fields of ROWS) {
    const pair = rowPair(fields);
    grades.push(pair.oldGrade, pair.newGrade);
    disputeTable[fields.oldId] = pair.dispute;
  }
  await withServer(
    root,
    env,
    'vault-w2i-disputes',
    (vault) => {
      writeLines(path.join(vault, '_system', 'grades.jsonl'), grades);
    },
    async (server) => {
      await delay(300);
      writeJson(path.join(server.vault, '_system', 'disputes.json'), disputeTable);
      await withPage(browser, server, async (page) => {
        await openTab(page, 'nav-progress', 'history-view');
        const rows = page.locator('.attempt');
        for (const fields of ROWS) {
          const row = rows.filter({ hasText: fields.title }).first();
          assert.equal(await row.count(), 1, 'the attempt "' + fields.title + '" must be listed');
          const state = row.getByTestId('dispute-state').first();
          await state.waitFor({ state: 'visible', timeout: 10000 });
          assert.equal(
            normalize(await state.textContent()),
            fields.expected,
            'the "' + fields.title + '" row must read "' + fields.expected + '"',
          );
        }
      });
    },
  );
}

const TEST_NAMES = [
  'W2I History shows mixed, lowered, won and count-fallback dispute lines',
];

async function main() {
  const root = fs.mkdtempSync(path.join(os.tmpdir(), 'edu4self-wave2i-disputes-'));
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
    ['W2I History shows mixed, lowered, won and count-fallback dispute lines', () => historyMixedLoweredDisputes(browser, root, env)],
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
