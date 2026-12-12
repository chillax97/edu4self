// The learner-facing side of the post-audit scope items (SPEC-scope.md S2 to S5).
// Every vault is seeded directly on disk; no model runs. Assertions use learner-visible text,
// roles, and the task-row selector the existing Topics e2e already uses.
import assert from 'node:assert/strict';
import fs from 'node:fs';
import os from 'node:os';
import path from 'node:path';
import { freePort, initVault, launchBrowser, run, startServer, stopServer } from './harness.mjs';

const VIEWPORT = { width: 1440, height: 900 };
const TOPIC = 'how-learning-works';
const HELD = 'hlw-lesson-01';
const UNLOCKED = 'hlw-lesson-02';
const RECALL = 'hlw-recall-01';
const PREREQUISITE = 'storage-vs-retrieval-strength';
const PREREQUISITE_NAME = 'Storage and retrieval strength';
const NEXT_SKILL = 'rereading-familiarity';

const RULE_ID = 't-retire000001';
const RULE_TEXT = 'When a step is written in different words but means the same thing, count the point as met.';

const HELD_MESSAGE = "This lesson didn't pass its checks. Ask your tutor to fix it.";
const HELD_PROBLEM = 'section 2 point 2a is tested but not taught: "storage strength"';
const RETIRE_LINE = "This rule didn't stop the mistake.";
const SESSION_RETIRE_LINE = "Your tutor suggests removing a rule that didn't help. Review it";
const NOTE_LINE = 'Your tutor wrote a note for the edu4self maintainers.';
const NOTE_FILE = 'grading-dispute_won-2026-12-10.md';
const UNLOCKED_LINE = 'Unlocked because you proved ' + PREREQUISITE_NAME + '.';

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
  return String(text === null || text === undefined ? '' : text).replace(/\s+/g, ' ').trim();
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

async function waitForText(locator, regex, message, timeoutMs = 20000) {
  let last = '';
  await waitFor(async () => {
    last = normalize(await locator.innerText());
    return regex.test(last);
  }, message + '; last text: ' + last.slice(0, 400), timeoutMs);
  return last;
}

async function anyVisible(locator) {
  const count = await locator.count();
  for (let index = 0; index < count; index += 1) {
    if (await locator.nth(index).isVisible()) return true;
  }
  return false;
}

function writeText(file, text) {
  fs.mkdirSync(path.dirname(file), { recursive: true });
  fs.writeFileSync(file, text);
}

function writeJson(file, value) {
  writeText(file, JSON.stringify(value, null, 1) + '\n');
}

function writeLines(file, entries) {
  writeText(file, entries.map((entry) => JSON.stringify(entry)).join('\n') + '\n');
}

function editState(vault, mutate) {
  const file = path.join(vault, '_system', 'state.json');
  const state = JSON.parse(fs.readFileSync(file, 'utf8'));
  mutate(state);
  writeJson(file, state);
}

function topicOf(state) {
  const topic = (state.topics || []).find((item) => item.id === TOPIC);
  if (!topic) throw new Error('the example topic is missing');
  return topic;
}

function seedRules(vault, rules) {
  writeJson(path.join(vault, '_system', 'overseer', 'rules.json'), { rules });
}

function ruleOnDisk(vault) {
  const file = path.join(vault, '_system', 'overseer', 'rules.json');
  const data = JSON.parse(fs.readFileSync(file, 'utf8'));
  return (data.rules || []).find((rule) => rule.id === RULE_ID) || null;
}

function seedGrades(vault, grades) {
  writeLines(path.join(vault, '_system', 'grades.jsonl'), grades);
}

function seedNote(vault) {
  writeText(
    path.join(vault, '_system', 'overseer', 'engine-notes', NOTE_FILE),
    ['# Engine note: grading-dispute_won', '', 'Cases: 3', '', '- Example: "It makes the page feel familiar."', ''].join('\n'),
  );
}

function seedGate(vault) {
  writeJson(path.join(vault, '_system', 'gate', HELD + '.json'), {
    task: HELD,
    at: '2026-12-12T09:00:00+00:00',
    status: 'fail',
    exercise: null,
    key_audit: null,
    taught_audit: null,
    problems: [HELD_PROBLEM],
    notes: [],
  });
}

// A stored suggestion to retire an active rule. seen is the count the card shows, and
// afterSeen is the threshold the rule carried when the suggestion was made (seen >= it).
function retireRule(seen, afterSeen) {
  return {
    id: RULE_ID,
    pattern: 'grading:dispute_won',
    applies_to: 'grading',
    text: RULE_TEXT,
    status: 'active',
    cases: [],
    replay: null,
    proposed_at: '2026-12-01T09:00:00+03:00',
    decided_at: '2026-12-01T10:00:00+03:00',
    retire_after_seen: afterSeen,
    retire: { proposed_at: '2026-12-10T10:00:00+03:00', seen },
  };
}

let gradeSequence = 0;

function grade(fields) {
  gradeSequence += 1;
  const passed = fields.passed === true;
  const ts = fields.ts || '2026-12-08T12:00:00+03:00';
  return {
    type: 'grade',
    id: fields.id || 'g-scope-' + gradeSequence,
    ts,
    attempt: fields.attempt || 'a-scope-' + gradeSequence,
    answered: fields.answered || ts.slice(0, 10) + 'T11:00:00+03:00',
    topic: TOPIC,
    task: fields.task || HELD,
    kind: 'answers',
    honor: true,
    title: 'Attempt',
    detail: 'Every required point was checked.',
    passed,
    regrade_of: fields.regrade_of,
    questions: [
      {
        q: HELD + '#1',
        skill: fields.skill || PREREQUISITE,
        points: { '1a': passed },
        errors: [],
        outcome: passed ? 'met' : 'missed',
      },
    ],
  };
}

// Two grades per won dispute: the disputed one, then its regrade. The rule's decided_at is
// 2026-12-01, so every one of them is "seen since" the rule started. count grades seen = 2 * count.
function seenGrades(count) {
  const grades = [];
  for (let index = 1; index <= count; index += 1) {
    const day = '2026-12-0' + (index + 2);
    const oldId = 'g-seen-old-' + index;
    const attempt = 'a-seen-' + index;
    grades.push(grade({ id: oldId, attempt, ts: day + 'T12:00:00+03:00', passed: false }));
    grades.push(grade({ id: 'g-seen-new-' + index, attempt, ts: day + 'T12:30:00+03:00', passed: true, regrade_of: oldId }));
  }
  return grades;
}

// The lesson already passed its prerequisite skill (level 2), so a locked lesson that builds on
// it unlocks on its own. A locked recall check with the same proven skill must stay locked.
function seedUnlocked(vault) {
  editState(vault, (state) => {
    const topic = topicOf(state);
    for (const task of topic.queue) {
      if (task.id === HELD) task.status = 'done';
    }
    const index = topic.queue.findIndex((task) => task.id === HELD);
    topic.queue.splice(index + 1, 0, {
      id: UNLOCKED,
      kind: 'lesson',
      status: 'locked',
      label: 'Lesson 02',
      title: 'Spacing that sticks',
      why: 'Builds on what lesson 01 taught.',
      unit: TOPIC + '/units/' + UNLOCKED + '.json',
      effort: '10 min',
      unlock: 'Opens once you prove ' + PREREQUISITE_NAME + '.',
      submit: {
        type: 'answers',
        intro: 'Answer from memory.',
        fields: ['1. Why does spacing beat cramming?'],
      },
    });
  });
  writeJson(path.join(vault, TOPIC, 'units', UNLOCKED + '.json'), {
    schema: 1,
    id: UNLOCKED,
    topic: TOPIC,
    title: 'Spacing that sticks',
    skills: [NEXT_SKILL],
    steps: [
      {
        kind: 'predict',
        title: 'Before you read',
        prompt: 'Would studying on two days beat one long session?',
        reveal: 'Spacing wins for the same reason retrieval does: it forces recall after forgetting.',
      },
    ],
  });
  writeText(
    path.join(vault, '_system', 'keys', TOPIC, UNLOCKED + '.md'),
    ['# Answer key: ' + UNLOCKED, '', '## 1. Spacing', '', 'Skill: ' + NEXT_SKILL, '', 'Required:', '- 1a. Spaced practice forces retrieval after forgetting.', ''].join('\n'),
  );
  writeText(
    path.join(vault, '_system', 'keys', TOPIC, RECALL + '.md'),
    ['# Answer key: ' + RECALL, '', '## 1. Cold recall', '', 'Skill: ' + NEXT_SKILL, '', 'Required:', '- 1a. Retrieval strength falls while storage strength lasts.', ''].join('\n'),
  );
  const day = (offset) => new Date(Date.now() + offset * 24 * 3600 * 1000).toISOString();
  seedGrades(vault, [
    grade({ id: 'g-proof-miss', attempt: 'a-proof', ts: day(-6), task: HELD, passed: false }),
    grade({ id: 'g-proof-met', attempt: 'a-proof-2', ts: day(-1), task: HELD, passed: true }),
  ]);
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

async function openTab(page, testId, viewTestId) {
  const tab = page.getByTestId(testId);
  await tab.waitFor({ state: 'visible', timeout: 30000 });
  await tab.click();
  await page.getByTestId(viewTestId).waitFor({ state: 'visible', timeout: 20000 });
}

async function openTutor(page) {
  await openTab(page, 'nav-tutor', 'tutor-view');
  return page.getByTestId('tutor-view');
}

// A "Details" control is either a button or a <details> summary; matching the text covers both.
async function clickDetails(scope) {
  const control = scope.getByText('Details', { exact: true }).first();
  await control.waitFor({ state: 'visible', timeout: 20000 });
  await control.click();
}

function taskRow(page, title) {
  return page.locator('.queue-item').filter({ hasText: title }).first();
}

// A2.1 / A2.5: the Session line for a suggested removal links to the Tutor tab, where the card
// says how often the mistake came back, as a real plural, and offers Remove it and Keep it.
async function retireCardAndSessionLine(browser, root, env) {
  await withServer(
    root,
    env,
    'vault-scope-retire',
    (vault) => {
      seedRules(vault, [retireRule(5, 3)]);
      seedGrades(vault, seenGrades(5));
    },
    async (server) => {
      await withPage(browser, server, async (page) => {
        await openTab(page, 'nav-session', 'session-topic');
        const line = page.getByText(new RegExp(SESSION_RETIRE_LINE.replace(/[.*+?^${}()|[\]\\]/g, '\\$&')));
        await line.first().waitFor({ state: 'visible', timeout: 20000 });

        const link = page.getByRole('link', { name: /Review it/ }).or(page.getByRole('button', { name: /Review it/ }));
        assert.equal(await link.count(), 1, 'the retire status line must carry one link to the Tutor tab');
        await link.click();

        const view = page.getByTestId('tutor-view');
        await view.waitFor({ state: 'visible', timeout: 20000 });
        const text = await waitForText(view, /This rule didn't stop the mistake\. It came back 5 times since/, 'the retirement card');
        assert.match(
          text,
          /This rule didn't stop the mistake\. It came back 5 times since \d{1,2} [A-Z][a-z]{2} \d{4}\./,
          'the card must read "It came back 5 times since <date>."',
        );
        assert.equal(text.includes(RULE_TEXT), true, 'the retirement card must name the rule it is about');
        await page.getByRole('button', { name: 'Remove it', exact: true }).waitFor({ state: 'visible', timeout: 20000 });
        await page.getByRole('button', { name: 'Keep it', exact: true }).waitFor({ state: 'visible', timeout: 20000 });
      });
    },
  );
}

// A2.7: "time" is a real singular.
async function retireCardSingular(browser, root, env) {
  await withServer(
    root,
    env,
    'vault-scope-retire-one',
    (vault) => {
      seedRules(vault, [retireRule(1, 1)]);
      seedGrades(vault, seenGrades(1));
    },
    async (server) => {
      await withPage(browser, server, async (page) => {
        const view = await openTutor(page);
        const text = await waitForText(view, /This rule didn't stop the mistake\. It came back 1 time since/, 'the singular retirement card');
        assert.match(text, /It came back 1 time since \d/, 'a count of one must read "1 time"');
        assert.equal(/came back 1 times/.test(text), false, 'a count of one must not read "1 times"');
      });
    },
  );
}

// A2.8 remove: the rule leaves the Tutor tab and rules.json records it as removed.
async function retireRemove(browser, root, env) {
  await withServer(
    root,
    env,
    'vault-scope-retire-remove',
    (vault) => {
      seedRules(vault, [retireRule(5, 3)]);
      seedGrades(vault, seenGrades(5));
    },
    async (server) => {
      await withPage(browser, server, async (page) => {
        const view = await openTutor(page);
        await waitForText(view, /This rule didn't stop the mistake/, 'the retirement card');
        await page.getByRole('button', { name: 'Remove it', exact: true }).click();

        await waitFor(
          () => {
            const rule = ruleOnDisk(server.vault);
            return rule !== null && rule.status === 'removed' && typeof rule.decided_at === 'string' && rule.decided_at !== '';
          },
          'rules.json must mark the rule removed with a decided_at',
        );
        await waitFor(
          async () => normalize(await view.innerText()).includes(RETIRE_LINE) === false,
          'the retirement card must go once the rule is removed',
        );
        const text = normalize(await view.innerText());
        assert.equal(text.includes(RULE_TEXT), false, 'a removed rule must not stay on the Tutor tab');
      });
    },
  );
}

// A2.8 keep: the card goes, the rule stays active, and the next suggestion waits.
async function retireKeep(browser, root, env) {
  await withServer(
    root,
    env,
    'vault-scope-retire-keep',
    (vault) => {
      seedRules(vault, [retireRule(5, 3)]);
      seedGrades(vault, seenGrades(5));
    },
    async (server) => {
      await withPage(browser, server, async (page) => {
        const view = await openTutor(page);
        await waitForText(view, /This rule didn't stop the mistake/, 'the retirement card');
        await page.getByRole('button', { name: 'Keep it', exact: true }).click();

        await waitFor(
          () => {
            const rule = ruleOnDisk(server.vault);
            return rule !== null && rule.status === 'active' && !rule.retire && rule.retire_after_seen === 8;
          },
          'keeping the rule must clear retire and set retire_after_seen to the seen count (5) plus 3',
        );
        await waitFor(
          async () => normalize(await view.innerText()).includes(RETIRE_LINE) === false,
          'the retirement card must go once the rule is kept',
        );
        const text = normalize(await view.innerText());
        assert.equal(text.includes(RULE_TEXT), true, 'a kept rule must stay in effect on the Tutor tab');
      });
    },
  );
}

// A3.3: the Tutor tab names the maintainer note; the file names sit behind Details.
async function engineNoteLine(browser, root, env) {
  await withServer(root, env, 'vault-scope-note', seedNote, async (server) => {
    await withPage(browser, server, async (page) => {
      const view = await openTutor(page);
      await page.getByText(NOTE_LINE, { exact: false }).first().waitFor({ state: 'visible', timeout: 20000 });

      assert.equal(
        await anyVisible(view.getByText(NOTE_FILE, { exact: false })),
        false,
        'the note file name must sit behind Details',
      );
      await clickDetails(view);
      await waitFor(
        () => anyVisible(view.getByText(NOTE_FILE, { exact: false })),
        'Details must show the note file name',
      );
    });
  });
}

// A4.3: a held-back lesson stays in place, says why, and offers no way to start it.
async function heldLessonCard(browser, root, env) {
  await withServer(root, env, 'vault-scope-held', seedGate, async (server) => {
    await withPage(browser, server, async (page) => {
      await openTab(page, 'nav-topics', 'topics-view');
      const row = taskRow(page, 'Retrieval beats rereading');
      await row.waitFor({ state: 'visible', timeout: 20000 });

      assert.equal(
        normalize(await row.innerText()).includes(HELD_MESSAGE),
        true,
        'the held-back task row must say "This lesson didn\'t pass its checks. Ask your tutor to fix it."',
      );

      const buttons = row.getByRole('button');
      const count = await buttons.count();
      for (let index = 0; index < count; index += 1) {
        const name = normalize(await buttons.nth(index).innerText());
        if (!/^(Start|Open|Begin|Continue)$/i.test(name)) continue;
        assert.equal(
          await buttons.nth(index).isEnabled(),
          false,
          'a held-back lesson must not be startable; "' + name + '" was enabled',
        );
      }

      assert.equal(
        await anyVisible(row.getByText(HELD_PROBLEM, { exact: false })),
        false,
        'the gate problems must sit behind Details',
      );
      await clickDetails(row);
      await waitFor(
        () => anyVisible(row.getByText(HELD_PROBLEM, { exact: false })),
        'Details must show the gate problems',
      );
    });
  });
}

// A4.2: the engine refuses a held-back unit with 409 and the plain sentence.
async function heldLessonUnitApi(browser, root, env) {
  void browser;
  await withServer(root, env, 'vault-scope-held-api', seedGate, async (server) => {
    const response = await fetch(new URL('api/unit?task=' + encodeURIComponent(HELD), server.url));
    const body = await response.json().catch(() => ({}));
    assert.equal(response.status, 409, 'a held-back unit must answer 409, got ' + response.status);
    const payload = normalize(JSON.stringify(body));
    assert.equal(
      payload.includes(HELD_MESSAGE),
      true,
      'the 409 must carry the learner sentence; got ' + payload.slice(0, 300),
    );
  });
}

// A5.2: a locked lesson whose skill's requirements are proven shows as a normal next task and
// says why. The locked recall check with the same proven skill stays locked.
async function unlockedLessonAndLockedRecall(browser, root, env) {
  await withServer(root, env, 'vault-scope-unlocked', seedUnlocked, async (server) => {
    await withPage(browser, server, async (page) => {
      await openTab(page, 'nav-topics', 'topics-view');
      const view = page.getByTestId('topics-view');

      const unlocked = taskRow(page, 'Spacing that sticks');
      await unlocked.waitFor({ state: 'visible', timeout: 20000 });
      const start = unlocked.getByRole('button', { name: /^(Start|Open)$/ }).first();
      await start.waitFor({ state: 'visible', timeout: 20000 });
      assert.equal(await start.isEnabled(), true, 'an unlocked lesson must be startable');

      const text = normalize(await view.innerText());
      assert.equal(
        text.includes(UNLOCKED_LINE),
        true,
        'the dashboard must read "' + UNLOCKED_LINE + '"',
      );

      const recall = taskRow(page, 'Storage vs retrieval strength, cold');
      await recall.waitFor({ state: 'visible', timeout: 20000 });
      const open = recall.getByRole('button', { name: /^(Start|Open)$/ }).first();
      await open.waitFor({ state: 'visible', timeout: 20000 });
      assert.equal(await open.isDisabled(), true, 'a locked recall check must stay locked');
      assert.equal(
        normalize(await recall.innerText()).includes(UNLOCKED_LINE),
        false,
        'a locked recall check must not claim it was unlocked',
      );
    });
  });
}

const TEST_NAMES = [
  'A2.5 the Session retire line opens the Tutor card with a plural count',
  'A2.7 the retirement card uses the singular "1 time"',
  'A2.8a Remove it removes the rule and records it in rules.json',
  'A2.8b Keep it clears the card and keeps the rule',
  'A3.3 the Tutor tab shows the maintainer note with file names behind Details',
  'A4.3 a held-back lesson says why and cannot be started, problems behind Details',
  'A4.2 GET /api/unit for a held-back lesson answers 409',
  'A5.2 an unlocked lesson is startable and says why; a recall check with a proven skill stays locked',
];

async function main() {
  const root = fs.mkdtempSync(path.join(os.tmpdir(), 'edu4self-scope-'));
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
    [TEST_NAMES[0], () => retireCardAndSessionLine(browser, root, env)],
    [TEST_NAMES[1], () => retireCardSingular(browser, root, env)],
    [TEST_NAMES[2], () => retireRemove(browser, root, env)],
    [TEST_NAMES[3], () => retireKeep(browser, root, env)],
    [TEST_NAMES[4], () => engineNoteLine(browser, root, env)],
    [TEST_NAMES[5], () => heldLessonCard(browser, root, env)],
    [TEST_NAMES[6], () => heldLessonUnitApi(browser, root, env)],
    [TEST_NAMES[7], () => unlockedLessonAndLockedRecall(browser, root, env)],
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
