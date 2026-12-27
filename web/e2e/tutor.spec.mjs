import assert from 'node:assert/strict';
import fs from 'node:fs';
import os from 'node:os';
import path from 'node:path';
import { freePort, initVault, launchBrowser, openAnswerForm, run, startServer, stopServer } from './harness.mjs';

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

function writeLines(file, entries) {
  fs.mkdirSync(path.dirname(file), { recursive: true });
  fs.writeFileSync(file, entries.map((entry) => JSON.stringify(entry)).join('\n') + '\n');
}

const RULE_TEXT =
  'When a step is written in different words but means the same thing, count the point as met.';
const HINT_RULE_TEXT = 'Never show a hint that gives away or copies a line from the answer key.';
const SUGGESTED_ID = 't-aaaaaaaaaaaa';
const HINT_RULE_ID = 't-bbbbbbbbbbbb';
const TESTED_LINE =
  /Tested on your past answers: the 3 disputed answers now pass, and 6 other answers kept their grades\./;

// One graded lesson: a grade line of the answers kind with no regrade, so the
// trigger counts it and still needs two more before a review is due.
const GRADE = {
  type: 'grade',
  id: 'g-1a2b3c4d5e',
  ts: '2026-12-10T19:10:00+03:00',
  request: 'a-tutor01.json',
  request_sha: '0000000000000000000000000000000000000000',
  attempt: 'a-tutor01',
  answered: '2026-12-10T19:10:00+03:00',
  topic: 'how-learning-works',
  task: 'hlw-lesson-01',
  kind: 'answers',
  honor: false,
  grader: { agent: 'claude-code', model: 'claude-opus-5-5', session: '2026-12-10T19:10-tutor' },
  title: 'hlw-lesson-01 graded',
  detail: 'One answer met its point.',
  questions: [
    { q: 'hlw-lesson-01#1', skill: 'retrieval', points: { '1a': true }, errors: [], outcome: 'met', missing: {} },
  ],
  reused_questions: [],
  passed: true,
};

function disputeCases() {
  return [
    {
      key: 'grading:dispute_won|g-1a2b3c4d5e|hlw-lesson-01#1',
      grade: 'g-1a2b3c4d5e',
      hint: null,
      q: 'hlw-lesson-01#1',
      quote: 'Retrieval strength is how easily an idea comes to mind right now.',
    },
    {
      key: 'grading:dispute_won|g-6f7a8b9c0d|hlw-lesson-01#2',
      grade: 'g-6f7a8b9c0d',
      hint: null,
      q: 'hlw-lesson-01#2',
      quote: 'It makes the page feel familiar and easy.',
    },
    {
      key: 'grading:dispute_won|g-2b3c4d5e6f|hlw-lesson-01#3',
      grade: 'g-2b3c4d5e6f',
      hint: null,
      q: 'hlw-lesson-01#3',
      quote: 'I review my notes late in the evening, once the house is quiet.',
    },
  ];
}

function hintCases() {
  return [
    {
      key: 'hints:giveaway_caught|h-1a2b3c4d5e|hlw-lesson-01#1',
      grade: null,
      hint: 'h-1a2b3c4d5e',
      q: 'hlw-lesson-01#1',
      quote: null,
    },
    {
      key: 'hints:giveaway_caught|h-6f7a8b9c0d|hlw-lesson-01#2',
      grade: null,
      hint: 'h-6f7a8b9c0d',
      q: 'hlw-lesson-01#2',
      quote: null,
    },
    {
      key: 'hints:giveaway_caught|h-2b3c4d5e6f|hlw-lesson-01#3',
      grade: null,
      hint: 'h-2b3c4d5e6f',
      q: 'hlw-lesson-01#3',
      quote: null,
    },
  ];
}

function proposedRule() {
  return {
    id: SUGGESTED_ID,
    pattern: 'grading:dispute_won',
    applies_to: 'grading',
    text: RULE_TEXT,
    status: 'proposed',
    cases: disputeCases(),
    replay: { fixed: 3, of: 3, held_kept: 6, held: 6 },
    proposed_at: '2026-12-10T10:00:00+03:00',
    decided_at: null,
  };
}

function hintRule() {
  return {
    id: HINT_RULE_ID,
    pattern: 'hints:giveaway_caught',
    applies_to: 'hints',
    text: HINT_RULE_TEXT,
    status: 'proposed',
    cases: hintCases(),
    replay: null,
    proposed_at: '2026-12-10T10:00:00+03:00',
    decided_at: null,
  };
}

const REVIEWS = [
  {
    id: 'r-111111111111',
    ts: '2026-12-10T10:00:00+03:00',
    status: 'done',
    error: null,
    proposed: SUGGESTED_ID,
  },
  {
    id: 'r-222222222222',
    ts: '2026-12-09T09:00:00+03:00',
    status: 'failed',
    error: 'not enough past answers to test on',
    proposed: null,
  },
];

function seedOverseer(vault, options = {}) {
  const system = path.join(vault, '_system');
  const dir = path.join(system, 'overseer');
  fs.mkdirSync(dir, { recursive: true });
  if (options.rules) {
    fs.writeFileSync(path.join(dir, 'rules.json'), JSON.stringify({ rules: options.rules }, null, 1) + '\n');
  }
  if (options.reviews) writeLines(path.join(dir, 'reviews.jsonl'), options.reviews);
  if (options.grades) writeLines(path.join(system, 'grades.jsonl'), options.grades);
}

function rulesOnDisk(vault) {
  const file = path.join(vault, '_system', 'overseer', 'rules.json');
  return JSON.parse(fs.readFileSync(file, 'utf8')).rules || [];
}

function ruleOnDisk(vault, id) {
  return rulesOnDisk(vault).find((rule) => rule.id === id) || null;
}

async function waitFor(check, message, timeoutMs = 20000) {
  const end = Date.now() + timeoutMs;
  let lastError = null;
  while (Date.now() < end) {
    try {
      const value = await check();
      if (value) return value;
      lastError = null;
    } catch (error) {
      lastError = error;
    }
    await delay(100);
  }
  throw new Error(message + (lastError ? ' (last error: ' + reasonOf(lastError) + ')' : ''));
}

async function anyVisible(locator) {
  const count = await locator.count();
  for (let index = 0; index < count; index += 1) {
    if (await locator.nth(index).isVisible()) return true;
  }
  return false;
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
    return await fn(page);
  } finally {
    await context.close().catch(() => {});
  }
}

async function openTab(page, name) {
  const tab = page.getByRole('tab', { name, exact: true });
  await tab.waitFor({ state: 'visible', timeout: 30000 });
  await tab.click();
  await page
    .getByRole('tab', { name, exact: true, selected: true })
    .waitFor({ state: 'visible', timeout: 20000 });
}

async function openTutor(page) {
  await page.getByTestId('settings-btn').click();
  await page.getByTestId('settings-drawer').waitFor({ state: 'visible', timeout: 30000 });
  await page.getByTestId('settings-tab-tutor').click();
  const view = page.getByTestId('tutor-view');
  await view.waitFor({ state: 'visible', timeout: 20000 });
  return view;
}

async function statusLineAfterOneGrade(browser, root, env) {
  await withServer(
    root,
    env,
    'vault-tutor-one-grade',
    (vault) => seedOverseer(vault, { grades: [GRADE] }),
    async (server) => {
      await withPage(browser, server, async (page) => {
        await openTab(page, 'Today');
        await page.getByTestId('session-topic').waitFor({ state: 'visible', timeout: 20000 });
        await delay(1500);
        assert.equal(
          await page.getByTestId('tutor-status-line').count(),
          0,
          'the Today page must not show the tutor status line without a suggestion or retirement',
        );
      });
    },
  );
}

async function statusLineSuggestsAndLinks(browser, root, env) {
  await withServer(
    root,
    env,
    'vault-tutor-suggests',
    (vault) => seedOverseer(vault, { rules: [proposedRule()] }),
    async (server) => {
      await withPage(browser, server, async (page) => {
        await openTab(page, 'Today');
        const line = page.getByText(/Your tutor suggests a change to how it grades\. Review it/);
        await line.first().waitFor({ state: 'visible', timeout: 20000 });

        const link = page.getByRole('link', { name: /Review it/ }).or(page.getByRole('button', { name: /Review it/ }));
        assert.equal(await link.count(), 1, 'the status line must carry one link to the Tutor tab');
        await link.click();

        await page.getByTestId('settings-drawer').waitFor({ state: 'visible', timeout: 20000 });
        assert.equal(
          await page.getByTestId('settings-tab-tutor').getAttribute('aria-selected'),
          'true',
          'Review it must open Settings directly on How your tutor grades',
        );
        await page.getByTestId('tutor-view').waitFor({ state: 'visible', timeout: 20000 });
        await page.getByRole('button', { name: 'Use this rule' }).waitFor({ state: 'visible', timeout: 20000 });
      });
    },
  );
}

async function noCardWhileUnitFormActive(browser, root, env) {
  await withServer(
    root,
    env,
    'vault-tutor-unit-form',
    (vault) => seedOverseer(vault, { rules: [proposedRule()] }),
    async (server) => {
      await withPage(browser, server, async (page) => {
        await openTab(page, 'Today');
        await openAnswerForm(page);

        const field = page.getByRole('textbox').first();
        await field.waitFor({ state: 'visible', timeout: 20000 });

        assert.equal(
          await anyVisible(page.getByRole('button', { name: 'Use this rule' })),
          false,
          'the suggested card must not show on Session while a unit form is active',
        );
        assert.equal(
          await anyVisible(page.getByRole('button', { name: 'No thanks' })),
          false,
          'the suggested card must not show on Session while a unit form is active',
        );
        assert.equal(
          await anyVisible(page.getByText(TESTED_LINE)),
          false,
          'the replay line must not show on Session while a unit form is active',
        );
      });
    },
  );
}

async function useThenRemove(browser, root, env) {
  await withServer(
    root,
    env,
    'vault-tutor-use-remove',
    (vault) => seedOverseer(vault, { rules: [proposedRule()] }),
    async (server) => {
      await withPage(browser, server, async (page) => {
        const view = await openTutor(page);

        const use = page.getByRole('button', { name: 'Use this rule' });
        await use.waitFor({ state: 'visible', timeout: 20000 });
        assert.equal(
          await page.getByRole('button', { name: 'No thanks' }).count(),
          1,
          'the suggested card must offer No thanks',
        );

        let text = normalize(await view.innerText());
        assert.equal(text.includes(RULE_TEXT), true, 'the suggested card must show the rule text');
        assert.match(text, TESTED_LINE, 'a grading rule with a replay must show the Tested line');

        await use.click();
        await waitFor(
          () => {
            const rule = ruleOnDisk(server.vault, SUGGESTED_ID);
            return rule !== null && rule.status === 'active';
          },
          'rules.json must mark the rule active after Use this rule',
        );
        const active = ruleOnDisk(server.vault, SUGGESTED_ID);
        assert.ok(active.decided_at, 'accepting a rule must set decided_at');

        await waitFor(
          async () => (await page.getByRole('button', { name: 'Use this rule' }).count()) === 0,
          'the suggested card must go once the rule is active',
        );
        const remove = page.getByRole('button', { name: 'Remove' });
        await remove.first().waitFor({ state: 'visible', timeout: 20000 });

        text = normalize(await view.innerText());
        assert.equal(text.includes(RULE_TEXT), true, 'the active rule must show its text');
        assert.match(text, /grading/i, 'the active rule must say what it applies to');

        await remove.first().click();
        await waitFor(
          () => {
            const rule = ruleOnDisk(server.vault, SUGGESTED_ID);
            return rule !== null && rule.status === 'removed';
          },
          'rules.json must mark the rule removed after Remove',
        );
        await waitFor(
          async () => (await page.getByRole('button', { name: 'Remove' }).count()) === 0,
          'the active rule must go once it is removed',
        );
        await waitFor(
          async () => normalize(await view.innerText()).includes(RULE_TEXT) === false,
          'a removed rule must not stay on the Tutor page',
        );
      });
    },
  );
}

async function hintCardHasNoTestedLine(browser, root, env) {
  await withServer(
    root,
    env,
    'vault-tutor-hint',
    (vault) => seedOverseer(vault, { rules: [hintRule()] }),
    async (server) => {
      await withPage(browser, server, async (page) => {
        const view = await openTutor(page);
        await page.getByRole('button', { name: 'Use this rule' }).waitFor({ state: 'visible', timeout: 20000 });

        const text = normalize(await view.innerText());
        assert.equal(text.includes(HINT_RULE_TEXT), true, 'the hint card must show the rule text');
        assert.equal(
          TESTED_LINE.test(text),
          false,
          'a hint rule has no replay, so the card must not show the Tested line',
        );
      });
    },
  );
}

async function noReviewHistory(browser, root, env) {
  await withServer(
    root,
    env,
    'vault-tutor-no-history',
    (vault) => seedOverseer(vault, { rules: [proposedRule()], reviews: REVIEWS }),
    async (server) => {
      await withPage(browser, server, async (page) => {
        const view = await openTutor(page);
        await page.getByRole('button', { name: 'Use this rule' }).waitFor({ state: 'visible', timeout: 20000 });

        const text = normalize(await view.innerText());
        assert.equal(text.includes(RULE_TEXT), true, 'the suggested rule must still be on the Tutor tab');
        for (const review of REVIEWS) {
          assert.equal(
            text.includes(review.id),
            false,
            'the Tutor tab must not list review ' + review.id,
          );
        }
        assert.equal(
          text.includes('not enough past answers to test on'),
          false,
          'the Tutor tab must not show a review error',
        );
        assert.equal(
          /review history/i.test(text),
          false,
          'the Tutor tab must not carry a review history section',
        );
      });
    },
  );
}

const TEST_NAMES = [
  'T1.1 one graded lesson leaves two more before the tutor review',
  'T1.2 a suggested rule shows a status line whose link opens the Tutor tab',
  'T1.3 no suggested card on Session while a unit form is active',
  'T1.4 Use this rule activates it and Remove removes it',
  'T1.5 a hint rule card has no Tested line',
  'T1.6 the Tutor tab shows no review history',
];

async function main() {
  const root = fs.mkdtempSync(path.join(os.tmpdir(), 'edu4self-tutor-'));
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
    ['T1.1 one graded lesson leaves two more before the tutor review', () => statusLineAfterOneGrade(browser, root, env)],
    ['T1.2 a suggested rule shows a status line whose link opens the Tutor tab', () => statusLineSuggestsAndLinks(browser, root, env)],
    ['T1.3 no suggested card on Session while a unit form is active', () => noCardWhileUnitFormActive(browser, root, env)],
    ['T1.4 Use this rule activates it and Remove removes it', () => useThenRemove(browser, root, env)],
    ['T1.5 a hint rule card has no Tested line', () => hintCardHasNoTestedLine(browser, root, env)],
    ['T1.6 the Tutor tab shows no review history', () => noReviewHistory(browser, root, env)],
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
