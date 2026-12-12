// The learner-facing side of the loop fixes (SPEC-loop-fixes.md: W1.3, W1.10, W2.6, W3.6, W4).
// Every vault is seeded directly on disk; no model is called. Only learner-visible text and
// roles are asserted, plus the few test ids the existing views already use for navigation.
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

// The grading reasons and the failed-grade reasons both sit behind a "Details" control
// (a button or a <details> summary); matching the text covers either.
async function clickDetails(scope, label = 'Details') {
  const control = scope.getByText(label, { exact: true }).first();
  await control.waitFor({ state: 'visible', timeout: 20000 });
  await control.click();
}

const ANSWER_ONE = 'Retrieval strength is how easily an idea comes to mind right now.';

const PROFILE = {
  updated: '2026-12-11T14:32:00+03:00',
  knows: [
    {
      id: 'p-a1b2c3d4e5f6',
      skill_id: 'skill-retrieval',
      text: 'You can say what retrieval strength is in your own words.',
      evidence_ids: [],
    },
  ],
  misconceptions: [],
  habits: [],
  said: [],
  resolved: [],
};

function seedProfile(vault) {
  writeJson(path.join(vault, '_system', 'profile.json'), PROFILE);
}

// W2.6 learner-status.json, exactly the documented shape.
function seedLearnerStatus(vault, status) {
  writeJson(
    path.join(vault, '_system', 'learner-status.json'),
    Object.assign({ ts: '2026-12-12T10:00:00+03:00', running: false, ok: null, error: null, retry: [] }, status),
  );
}

function seedRules(vault, rules) {
  writeJson(path.join(vault, '_system', 'overseer', 'rules.json'), { rules });
}

function seedGrades(vault, grades) {
  writeLines(path.join(vault, '_system', 'grades.jsonl'), grades);
}

function seedDisputes(vault, entries) {
  writeJson(path.join(vault, '_system', 'disputes.json'), entries);
}

function rule(fields) {
  return Object.assign(
    {
      id: 't-000000000001',
      pattern: 'grading:dispute_won',
      applies_to: 'grading',
      text: 'When a step is written in different words but means the same thing, count the point as met.',
      status: 'active',
      cases: [],
      replay: null,
      proposed_at: '2026-12-01T09:00:00+03:00',
      decided_at: '2026-12-01T10:00:00+03:00',
    },
    fields,
  );
}

let gradeSequence = 0;

// A grade line the History list keeps. attempt is unique per (topic, task) unless a
// regrade deliberately reuses it.
function grade(fields) {
  gradeSequence += 1;
  return {
    type: 'grade',
    id: fields.id || 'g-loop-' + gradeSequence,
    ts: (fields.ts || '2026-12-05T12:30:00+03:00'),
    attempt: fields.attempt || 'a-loop-' + gradeSequence,
    answered: (fields.answered || '2026-12-05') + 'T12:00:00+03:00',
    topic: 'how-learning-works',
    task: fields.task || 'hlw-lesson-01',
    kind: 'answers',
    honor: true,
    title: fields.title || 'Attempt',
    detail: fields.detail || 'Every required point was checked.',
    passed: fields.passed === undefined ? true : fields.passed,
    regrade_of: fields.regrade_of,
    follow_up: fields.follow_up,
    questions: [
      { q: 'hlw-lesson-01#1', skill: 'retrieval', points: { '1a': fields.passed === undefined ? true : fields.passed }, errors: [], outcome: 'met', missing: {} },
    ],
  };
}

// W1.3: a proposed rule must name what it changes, in the same words on Session and Tutor.
async function hintsRuleWording(browser, root, env) {
  const hintRule = rule({
    id: 't-hints0000001',
    pattern: 'hints:giveaway_caught',
    applies_to: 'hints',
    status: 'proposed',
    text: 'Never show a hint that gives away or copies a line from the answer key.',
    cases: [
      {
        key: 'hints:giveaway_caught|h-1a2b3c4d5e|hlw-lesson-01#1',
        grade: null,
        hint: 'h-1a2b3c4d5e',
        q: 'hlw-lesson-01#1',
        quote: null,
      },
    ],
    proposed_at: '2026-12-10T10:00:00+03:00',
    decided_at: null,
  });
  await withServer(root, env, 'vault-loop-hint-wording', (vault) => seedRules(vault, [hintRule]), async (server) => {
    await withPage(browser, server, async (page) => {
      const line = page.getByText(/Your tutor suggests a change to how it gives hints\. Review it/);
      await line.first().waitFor({ state: 'visible', timeout: 20000 });

      const link = page.getByRole('link', { name: /Review it/ }).or(page.getByRole('button', { name: /Review it/ }));
      assert.equal(await link.count(), 1, 'the status line must carry one link to the Tutor tab');
      await link.click();
      await openTab(page, 'nav-tutor', 'tutor-view');

      const view = page.getByTestId('tutor-view');
      const title = page.getByRole('heading', { name: 'Your tutor suggests a change to how it gives hints' });
      await title.first().waitFor({ state: 'visible', timeout: 20000 });
      const text = normalize(await view.innerText());
      assert.equal(
        text.includes('Your tutor suggests a change to how it helps'),
        false,
        'the hints card must say how it gives hints, not how it helps',
      );
    });
  });
}

// W1.10: active rules say whether their pattern was seen again since the rule started.
async function seenSinceWording(browser, root, env) {
  const seen = rule({
    id: 't-seen00000001',
    pattern: 'grading:dispute_won',
    applies_to: 'grading',
    text: 'When a dispute is won, count the point as met on the next try.',
    cases: [
      { key: 'grading:dispute_won|g-seen-1|hlw-lesson-01#1', grade: 'g-seen-1', hint: null, q: 'hlw-lesson-01#1', quote: 'A' },
      { key: 'grading:dispute_won|g-seen-2|hlw-lesson-01#2', grade: 'g-seen-2', hint: null, q: 'hlw-lesson-01#2', quote: 'B' },
      // The same key again: judged cases are deduplicated by key, so this is still 2.
      { key: 'grading:dispute_won|g-seen-1|hlw-lesson-01#1', grade: 'g-seen-1', hint: null, q: 'hlw-lesson-01#1', quote: 'A' },
    ],
    decided_at: '2026-12-01T10:00:00+03:00',
  });
  const quiet = rule({
    id: 't-quiet0000001',
    pattern: 'grading:right_idea_other_words',
    applies_to: 'grading',
    text: 'Before marking an answer wrong, check whether it says the point in other words.',
    cases: [
      { key: 'grading:right_idea_other_words|g-gone-1|hlw-lesson-01#1', grade: 'g-gone-1', hint: null, q: 'hlw-lesson-01#1', quote: 'C' },
    ],
    decided_at: '2026-12-01T10:00:00+03:00',
  });
  const grades = [
    grade({ id: 'g-orig-1', attempt: 'a-seen-1', ts: '2026-12-02T12:00:00+03:00', answered: '2026-12-02', passed: false }),
    grade({ id: 'g-seen-1', attempt: 'a-seen-1', ts: '2026-12-02T12:30:00+03:00', answered: '2026-12-02', regrade_of: 'g-orig-1' }),
    grade({ id: 'g-orig-2', attempt: 'a-seen-2', ts: '2026-12-03T12:00:00+03:00', answered: '2026-12-03', passed: false }),
    grade({ id: 'g-seen-2', attempt: 'a-seen-2', ts: '2026-12-03T12:30:00+03:00', answered: '2026-12-03', regrade_of: 'g-orig-2' }),
  ];
  await withServer(
    root,
    env,
    'vault-loop-seen-since',
    (vault) => {
      seedRules(vault, [seen, quiet]);
      seedGrades(vault, grades);
    },
    async (server) => {
      await withPage(browser, server, async (page) => {
        await openTab(page, 'nav-tutor', 'tutor-view');
        const view = page.getByTestId('tutor-view');
        await page.getByText('Rules in effect').first().waitFor({ state: 'visible', timeout: 20000 });

        await view
          .getByText(/Not seen again since 1 Dec 2026/)
          .first()
          .waitFor({ state: 'visible', timeout: 20000 });
        await view
          .getByText(/Seen again 2 times since 1 Dec 2026/)
          .first()
          .waitFor({ state: 'visible', timeout: 20000 });

        const text = normalize(await view.innerText());
        assert.equal(text.includes('t-seen00000001'), false, 'no rule id may appear');
        assert.equal(text.includes('t-quiet0000001'), false, 'no rule id may appear');
        assert.equal(text.includes(quiet.text), true, 'a rule that was not seen again must stay in effect');
      });
    },
  );
}

// W2.6: while the observer runs, the You page says so in plain words.
async function profileUpdating(browser, root, env) {
  await withServer(
    root,
    env,
    'vault-loop-profile-running',
    (vault) => {
      seedProfile(vault);
      seedLearnerStatus(vault, { running: true, ok: null, error: null });
    },
    async (server) => {
      await withPage(browser, server, async (page) => {
        await openTab(page, 'nav-you', 'you-view');
        await page.getByText('Updating your profile...').first().waitFor({ state: 'visible', timeout: 20000 });
        const body = normalize(await page.locator('body').textContent());
        assert.equal(
          body.includes('Your profile didn\'t update'),
          false,
          'a running update must not also show a failure',
        );
      });
    },
  );
}

// W2.6: a failed update leaves one plain sentence and when it tries again.
async function profileUpdateFailed(browser, root, env) {
  await withServer(
    root,
    env,
    'vault-loop-profile-failed',
    (vault) => {
      seedProfile(vault);
      seedLearnerStatus(vault, {
        running: false,
        ok: false,
        error: 'the model didn\'t answer',
        retry: [],
      });
    },
    async (server) => {
      await withPage(browser, server, async (page) => {
        await openTab(page, 'nav-you', 'you-view');
        await page
          .getByText("Your profile didn't update: the model didn't answer. It tries again after your next graded answer.")
          .first()
          .waitFor({ state: 'visible', timeout: 20000 });
        assert.equal(
          normalize(await page.locator('body').textContent()).includes('Updating your profile...'),
          false,
          'a finished failure must not keep the updating line',
        );
      });
    },
  );
}

// W3.6: History shows what happened to each disputed grade.
async function historyDisputeStates(browser, root, env) {
  const grades = [
    // running: no regrade yet.
    grade({ id: 'g-run', attempt: 'a-run', ts: '2026-12-04T12:30:00+03:00', answered: '2026-12-04', title: 'Dispute running', passed: false }),
    // won: the regrade replaces the disputed grade (same attempt, newer ts).
    grade({ id: 'g-won-old', attempt: 'a-won', ts: '2026-12-03T12:30:00+03:00', answered: '2026-12-03', title: 'Dispute won', passed: false }),
    grade({ id: 'g-won-new', attempt: 'a-won', ts: '2026-12-03T13:30:00+03:00', answered: '2026-12-03', title: 'Dispute won', passed: true, regrade_of: 'g-won-old' }),
    // stands: the regrade keeps the same grade.
    grade({ id: 'g-stands-old', attempt: 'a-stands', ts: '2026-12-02T12:30:00+03:00', answered: '2026-12-02', title: 'Dispute stands', passed: false }),
    grade({
      id: 'g-stands-new',
      attempt: 'a-stands',
      ts: '2026-12-02T13:30:00+03:00',
      answered: '2026-12-02',
      title: 'Dispute stands',
      passed: false,
      regrade_of: 'g-stands-old',
      detail: 'The regrade still misses the point: it names the wrong mechanism.',
    }),
    // failed: the regrade never finished.
    grade({ id: 'g-failed', attempt: 'a-failed', ts: '2026-12-01T12:30:00+03:00', answered: '2026-12-01', title: 'Dispute failed', passed: false }),
  ];
  const disputes = {
    'g-run': { state: 'running', regrade: null, ts: '2026-12-04T12:35:00+03:00' },
    'g-won-old': { state: 'won', regrade: 'g-won-new', ts: '2026-12-03T13:30:00+03:00' },
    'g-stands-old': { state: 'stands', regrade: 'g-stands-new', ts: '2026-12-02T13:30:00+03:00' },
    'g-failed': { state: 'failed', regrade: null, ts: '2026-12-01T12:35:00+03:00' },
  };
  await withServer(
    root,
    env,
    'vault-loop-disputes',
    (vault) => {
      seedGrades(vault, grades);
      seedDisputes(vault, disputes);
    },
    async (server) => {
      await withPage(browser, server, async (page) => {
        await openTab(page, 'nav-history', 'history-view');
        const rows = page.locator('.attempt');

        const expectations = [
          ['Dispute running', 'Regrading your answer...'],
          ['Dispute won', 'Regraded: you were right.'],
          ['Dispute stands', 'Regraded: the grade stands.'],
          ['Dispute failed', "The regrade didn't finish. Your tutor will look at it in the next session."],
        ];
        for (const [title, line] of expectations) {
          const row = rows.filter({ hasText: title }).first();
          assert.equal(await row.count(), 1, 'the attempt "' + title + '" must be listed');
          const text = normalize(await row.textContent());
          assert.equal(text.includes(line), true, 'the "' + title + '" row must read "' + line + '", row: ' + text);
        }

        const stands = rows.filter({ hasText: 'Dispute stands' }).first();
        const detail = 'The regrade still misses the point: it names the wrong mechanism.';
        assert.equal(
          normalize(await stands.textContent()).includes(detail),
          false,
          'the regrade detail must sit behind Details',
        );
        await clickDetails(stands);
        await waitFor(
          () => anyVisible(stands.getByText(detail, { exact: false })),
          'the stands detail must show once Details is open',
        );
      });
    },
  );
}

// W4.3: an unanswered follow-up in History keeps a reply box, so a reload never strands it.
async function historyFollowUpReply(browser, root, env) {
  const follow = 'In your own words, why does spacing help more than one long reread?';
  const grades = [
    grade({
      id: 'g-follow',
      attempt: 'a-follow',
      ts: '2026-12-04T12:30:00+03:00',
      answered: '2026-12-04',
      title: 'Follow-up pending',
      passed: false,
      follow_up: { q: 'hlw-lesson-01#1', point: '1a', text: follow },
    }),
  ];
  await withServer(root, env, 'vault-loop-follow-up', (vault) => seedGrades(vault, grades), async (server) => {
    await withPage(browser, server, async (page) => {
      await openTab(page, 'nav-history', 'history-view');
      const row = page.locator('.attempt').filter({ hasText: 'Follow-up pending' }).first();
      assert.equal(await row.count(), 1, 'the attempt with a follow-up must be listed');

      await clickDetails(row);
      await row.getByText(follow).first().waitFor({ state: 'visible', timeout: 20000 });

      await waitFor(
        async () => {
          const box = row.getByRole('textbox');
          return (await anyVisible(box)) ? true : false;
        },
        'an unanswered follow-up must offer a reply box in History',
      );
      const submit = row.getByRole('button', { name: /submit follow-up/i });
      assert.equal(
        await anyVisible(submit),
        true,
        'the reply box must carry the same Submit follow-up button as the in-session card',
      );
    });
  });
}

// W4.2: Session says how many grades are stuck, with the technical reasons behind Details.
async function sessionGradingLines(browser, root, env) {
  await withServer(root, env, 'vault-loop-grading-files', (vault) => {
    const folder = path.join(vault, '_system', 'grading');
    fs.mkdirSync(folder, { recursive: true });
    const old = new Date(Date.now() - 10 * 60 * 1000);
    const future = new Date(Date.now() + 60 * 60 * 1000);
    for (const name of ['old-1.json', 'old-2.json']) {
      const file = path.join(folder, name);
      fs.writeFileSync(file, '{ this is not json\n');
      fs.utimesSync(file, old, old);
    }
    for (const name of ['fresh-1.json', 'fresh-2.json']) {
      const file = path.join(folder, name);
      fs.writeFileSync(file, '{ this is not json yet\n');
      fs.utimesSync(file, future, future);
    }
  }, async (server) => {
    await withPage(browser, server, async (page) => {
      await openTab(page, 'nav-session', 'session-topic');
      await page
        .getByText(/2 grades weren't recorded\. Your tutor will look at them\./)
        .first()
        .waitFor({ state: 'visible', timeout: 20000 });
      await page.getByText(/2 grades waiting to be recorded\./).first().waitFor({ state: 'visible', timeout: 20000 });

      assert.equal(
        await anyVisible(page.getByText('not valid JSON', { exact: false })),
        false,
        'the grading reasons must sit behind Details',
      );
      await clickDetails(page);
      await waitFor(
        () => anyVisible(page.getByText('not valid JSON', { exact: false })),
        'Details must show why the grades were not recorded',
      );
    });
  });
}

// --- W4.1: reaching the closed-book answer form on the example unit ------------------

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

// The example lesson's study steps are local content, no model involved.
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
  await nextStep(page);
  await page.getByTestId('step-produce').waitFor({ state: 'visible', timeout: 15000 });
}

const FAIL_REASONS = ["the model didn't answer", 'the answer key could not be read'];

// W4.1: a failed grade never shows a raw error, and the reasons sit behind Details.
async function gradeFailureLine(browser, root, env) {
  await withServer(root, env, 'vault-loop-grade-failure', null, async (server) => {
    await withPage(browser, server, async (page) => {
      await page.route('**/api/grade', (route) =>
        route.fulfill({
          status: 502,
          contentType: 'application/json',
          body: JSON.stringify({ error: FAIL_REASONS[0], reasons: FAIL_REASONS }),
        }),
      );

      await walkToProduce(page);
      const areas = page.locator('[data-testid="step-produce"] textarea');
      const count = await areas.count();
      assert.ok(count >= 1, 'the answer form must offer a text field');
      for (let index = 0; index < count; index += 1) {
        await areas.nth(index).fill('A short answer from memory.');
      }
      await page.getByTestId('confidence-solid').click({ timeout: 10000 });
      await page.getByTestId('check-answer-btn').click();

      await page
        .getByText("We couldn't grade this. Try again in a minute.")
        .first()
        .waitFor({ state: 'visible', timeout: 30000 });

      for (const reason of FAIL_REASONS) {
        assert.equal(
          await anyVisible(page.getByText(reason, { exact: false })),
          false,
          'the grading reason must sit behind Details, not on screen',
        );
      }
      await clickDetails(page);
      for (const reason of FAIL_REASONS) {
        await waitFor(
          () => anyVisible(page.getByText(reason, { exact: false })),
          'Details must show the reason "' + reason + '"',
        );
      }
    });
  });
}

const TEST_NAMES = [
  'W1.3 a hints rule says how it gives hints on Session and Tutor',
  'W1.10 active rules say when they were last seen again',
  'W2.6a You shows the profile update in progress',
  'W2.6b You shows a plain profile failure line',
  'W3.6 History shows running, won, stands and failed disputes',
  'W4.3 History keeps a reply box for an unanswered follow-up',
  'W4.2 Session says how many grades are stuck, reasons behind Details',
  'W4.1 a failed grade shows the plain retry line',
];

async function main() {
  const root = fs.mkdtempSync(path.join(os.tmpdir(), 'edu4self-loop-fixes-'));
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
    ['W1.3 a hints rule says how it gives hints on Session and Tutor', () => hintsRuleWording(browser, root, env)],
    ['W1.10 active rules say when they were last seen again', () => seenSinceWording(browser, root, env)],
    ['W2.6a You shows the profile update in progress', () => profileUpdating(browser, root, env)],
    ['W2.6b You shows a plain profile failure line', () => profileUpdateFailed(browser, root, env)],
    ['W3.6 History shows running, won, stands and failed disputes', () => historyDisputeStates(browser, root, env)],
    ['W4.3 History keeps a reply box for an unanswered follow-up', () => historyFollowUpReply(browser, root, env)],
    ['W4.2 Session says how many grades are stuck, reasons behind Details', () => sessionGradingLines(browser, root, env)],
    ['W4.1 a failed grade shows the plain retry line', () => gradeFailureLine(browser, root, env)],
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
