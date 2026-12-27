import assert from 'node:assert/strict';
import fs from 'node:fs';
import os from 'node:os';
import path from 'node:path';
import { freePort, initVault, launchBrowser, run, startServer, stopServer } from './harness.mjs';

const VIEWPORT = { width: 1440, height: 900 };
const RULE_TEXT =
  'When a step is written in different words but means the same thing, count the point as met.';
const SUGGESTED_ID = 't-aaaaaaaaaaaa';

const delay = (ms) => new Promise((resolve) => setTimeout(resolve, ms));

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
log = os.environ.get("FAKE_CLAUDE_LOG")
if log:
    with open(log, "a", encoding="utf-8") as fh:
        fh.write(json.dumps({"prompt": prompt}) + "\\n")
print(json.dumps({
    "type": "result", "subtype": "success", "is_error": False, "session_id": "e2e-w3b1",
    "modelUsage": {"fake-model": {"input_tokens": 1}},
    "structured_output": {"title": "Checked", "detail": "Graded against the answer key.",
                          "questions": [], "follow_up": None},
}))
`;

function base(port) {
  return 'http://127.0.0.1:' + port + '/';
}

function reasonOf(error) {
  const message = error && error.message ? error.message : String(error);
  return message.replace(/\s+/g, ' ').slice(0, 2000);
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

function writeFakeClaude(dir) {
  fs.mkdirSync(dir, { recursive: true });
  const file = path.join(dir, 'fake-claude.py');
  fs.writeFileSync(file, FAKE_SOURCE, 'utf8');
  fs.chmodSync(file, 0o755);
  return file;
}

function normalize(text) {
  return String(text === null || text === undefined ? '' : text).replace(/\s+/g, ' ').trim();
}

function writeText(file, text) {
  fs.mkdirSync(path.dirname(file), { recursive: true });
  fs.writeFileSync(file, text, 'utf8');
}

function writeJson(file, value) {
  writeText(file, JSON.stringify(value, null, 1) + '\n');
}

function writeLines(file, entries) {
  writeText(file, entries.map((entry) => JSON.stringify(entry)).join('\n') + '\n');
}

function isoDaysAgo(days, hour = 12) {
  const value = new Date(Date.now() - days * 86400000);
  value.setHours(hour, 0, 0, 0);
  return value.toISOString();
}

function localIso(date) {
  const pad = (value) => String(value).padStart(2, '0');
  const offset = -date.getTimezoneOffset();
  const sign = offset >= 0 ? '+' : '-';
  const abs = Math.abs(offset);
  return (
    `${date.getFullYear()}-${pad(date.getMonth() + 1)}-${pad(date.getDate())}` +
    `T${pad(date.getHours())}:${pad(date.getMinutes())}:${pad(date.getSeconds())}` +
    `${sign}${pad(Math.floor(abs / 60))}:${pad(abs % 60)}`
  );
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

function seedEmptyVault(vault) {
  const statePath = path.join(vault, '_system', 'state.json');
  const state = JSON.parse(fs.readFileSync(statePath, 'utf8'));
  state.topics = [];
  writeJson(statePath, state);
}

function localDayKey(date) {
  const pad = (value) => String(value).padStart(2, '0');
  return `${date.getFullYear()}-${pad(date.getMonth() + 1)}-${pad(date.getDate())}`;
}

function activeDaysThisWeek(blocks) {
  const now = new Date();
  const monday = new Date(now.getFullYear(), now.getMonth(), now.getDate());
  const offset = (monday.getDay() + 6) % 7;
  monday.setDate(monday.getDate() - offset);
  const start = localDayKey(monday);
  const end = localDayKey(now);
  const days = new Set();
  for (const block of blocks) {
    const day = block.ts.slice(0, 10);
    if (day >= start && day <= end) days.add(day);
  }
  return days.size;
}

function seedCadenceBlocks(vault) {
  const today = new Date();
  const yesterday = new Date(today.getFullYear(), today.getMonth(), today.getDate() - 1);
  const blocks = [
    { ts: localIso(today), block: 'lessons', minutes: 25 },
    { ts: localIso(yesterday), block: 'lessons', minutes: 20 },
  ];
  writeLines(path.join(vault, '_system', 'blocks.jsonl'), blocks);
  return blocks;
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
      requires: [],
    })),
  };
}

function keyText(task, skill) {
  return [
    '# Answer key: ' + task,
    '',
    '## 1. A question',
    '',
    'Skill: ' + skill,
    '',
    'Required:',
    '- 1a. Point 1a.',
    '',
  ].join('\n');
}

function metGrade(topic, task, skill, q, daysAgo, attempt) {
  const ts = isoDaysAgo(daysAgo);
  return {
    type: 'grade',
    id: 'g-' + attempt,
    ts,
    answered: ts,
    topic,
    task,
    attempt,
    passed: true,
    questions: [{ q, skill, points: {}, errors: [], outcome: 'met' }],
  };
}

function seedFadingVault(vault) {
  const statePath = path.join(vault, '_system', 'state.json');
  const state = JSON.parse(fs.readFileSync(statePath, 'utf8'));
  state.topics = [
    {
      id: 'alpha',
      title: 'Alpha Topic',
      path: 'alpha',
      color: '#13a38b',
      queue: [
        {
          id: 'a-1',
          kind: 'lesson',
          status: 'done',
          label: 'A-1',
          title: 'a-1',
          submit: { type: 'answers', fields: ['Explain alpha in your own words.'] },
        },
      ],
    },
  ];
  writeJson(statePath, state);
  writeJson(
    path.join(vault, 'alpha', 'graph.json'),
    graphOf('alpha', [
      { id: 'skill-a', name: 'Alpha Skill' },
      { id: 'skill-b', name: 'Beta Skill' },
    ]),
  );
  writeText(path.join(vault, '_system', 'keys', 'alpha', 'a-1.md'), keyText('a-1', 'skill-a'));
  writeLines(path.join(vault, '_system', 'grades.jsonl'), [
    metGrade('alpha', 'a-1', 'skill-a', 'a-1#1', 24, 'alpha-a-1'),
    metGrade('alpha', 'a-1', 'skill-a', 'a-1#1', 21, 'alpha-a-2'),
    metGrade('alpha', 'a-1', 'skill-b', 'a-1#1', 24, 'alpha-b-1'),
    metGrade('alpha', 'a-1', 'skill-b', 'a-1#1', 21, 'alpha-b-2'),
  ]);
}

function seedSuggestedRule(vault) {
  writeJson(path.join(vault, '_system', 'overseer', 'rules.json'), {
    rules: [
      {
        id: SUGGESTED_ID,
        pattern: 'grading:dispute_won',
        applies_to: 'grading',
        text: RULE_TEXT,
        status: 'proposed',
        cases: [],
        replay: null,
        proposed_at: '2026-12-10T10:00:00+03:00',
        decided_at: null,
      },
    ],
  });
}

async function topBarTabs(browser, root, env) {
  await withServer(root, env, 'vault-w3b1-topbar', null, async (server) => {
    await withPage(browser, server, async (page) => {
      await page.getByTestId('nav-today').waitFor({ state: 'visible', timeout: 30000 });
      const tabs = await page.locator('header [role="tab"]').evaluateAll((elements) =>
        elements.map((element) => ({
          testid: element.getAttribute('data-testid'),
          text: (element.textContent || '').replace(/\s+/g, ' ').trim(),
        })),
      );
      assert.deepEqual(
        tabs,
        [
          { testid: 'nav-today', text: 'Today' },
          { testid: 'nav-topics', text: 'Topics' },
          { testid: 'nav-progress', text: 'Progress' },
        ],
        'the top bar must show exactly Today, Topics and Progress',
      );
      assert.equal(await page.getByTestId('nav-you').count(), 0, 'there must be no You tab');
      assert.equal(await page.getByTestId('nav-tutor').count(), 0, 'there must be no Tutor tab');
      const author = page.getByTestId('author-btn');
      await author.waitFor({ state: 'visible', timeout: 10000 });
      assert.equal(normalize(await author.innerText()), 'Ask tutor', 'the top bar button must say Ask tutor');
    });
  });
}

async function weeklyCadence(browser, root, env) {
  await withServer(root, env, 'vault-w3b1-cadence-empty', seedEmptyVault, async (server) => {
    await withPage(browser, server, async (page) => {
      await page.getByTestId('nav-today').waitFor({ state: 'visible', timeout: 30000 });
      assert.equal(
        await anyVisible(page.getByTestId('week-cadence')),
        false,
        'an empty vault must hide the weekly cadence',
      );
    });
  });
  let seeded = [];
  await withServer(
    root,
    env,
    'vault-w3b1-cadence',
    (vault) => {
      seeded = seedCadenceBlocks(vault);
    },
    async (server) => {
      await withPage(browser, server, async (page) => {
        const cadence = page.getByTestId('week-cadence');
        await cadence.waitFor({ state: 'visible', timeout: 30000 });
        const response = await page.request.get(new URL('api/state', page.url()).href);
        assert.equal(response.status(), 200, 'GET /api/state must return 200');
        const payload = await response.json();
        const target = payload.config.goals.week_days;
        const active = activeDaysThisWeek(seeded);
        assert.equal(
          normalize(await cadence.innerText()),
          `${active} of ${target} days`,
          'the weekly cadence must show N of M days',
        );
      });
    },
  );
}

async function progressStructure(browser, root, env) {
  await withServer(root, env, 'vault-w3b1-progress', null, async (server) => {
    await withPage(browser, server, async (page) => {
      const progressTab = page.getByTestId('nav-progress');
      await progressTab.waitFor({ state: 'visible', timeout: 30000 });
      await progressTab.click();
      for (const id of ['weekly-card', 'next-checks-card', 'you-view', 'history-view']) {
        await page.getByTestId(id).first().waitFor({ state: 'visible', timeout: 20000 });
      }
      const ordered = await page.evaluate(() => {
        const ids = ['weekly-card', 'next-checks-card', 'you-view', 'history-view'];
        const elements = ids.map((id) => document.querySelector(`[data-testid="${id}"]`));
        if (elements.some((element) => element === null)) return false;
        for (let index = 0; index < elements.length - 1; index += 1) {
          const position = elements[index].compareDocumentPosition(elements[index + 1]);
          if (!(position & Node.DOCUMENT_POSITION_FOLLOWING)) return false;
        }
        return true;
      });
      assert.equal(
        ordered,
        true,
        'weekly-card, next-checks-card and you-view must come before history-view',
      );
      const details = await page.evaluate(() => {
        const element = document.querySelector('[data-testid="progress-details"]');
        if (element === null) return null;
        return {
          tag: element.tagName,
          open: element.hasAttribute('open'),
          summary: (element.querySelector('summary')?.textContent || '').trim(),
          calibration: element.querySelector('[data-testid="calibration-section"]') !== null,
          trophies: element.querySelector('[data-testid="trophies-section"]') !== null,
        };
      });
      assert.notEqual(details, null, 'the Progress tab must render progress-details');
      assert.equal(details.tag, 'DETAILS', 'progress-details must be a details element');
      assert.equal(details.open, false, 'progress-details must start closed');
      assert.match(details.summary, /Details/i, 'progress-details summary must say Details');
      assert.equal(details.calibration, true, 'calibration must live inside progress-details');
      assert.equal(details.trophies, true, 'trophies must live inside progress-details');
    });
  });
}

async function checkNowOnlyWithRecallQuestion(browser, root, env) {
  await withServer(root, env, 'vault-w3b1-next-checks', seedFadingVault, async (server) => {
    await withPage(browser, server, async (page) => {
      const stateResponse = await page.request.get(new URL('api/state', page.url()).href);
      assert.equal(stateResponse.status(), 200, 'GET /api/state must return 200');
      const payload = await stateResponse.json();
      const fading = payload.derived.fading_soon || [];
      assert.equal(fading.length, 2, 'the seed must produce two fading skills: ' + JSON.stringify(fading));
      const questions = (payload.derived.recall && payload.derived.recall.questions) || [];
      assert.ok(
        questions.some((item) => item.skill === 'skill-a'),
        'the seed must produce a recall question for skill-a: ' + JSON.stringify(questions),
      );
      assert.equal(
        questions.some((item) => item.skill === 'skill-b'),
        false,
        'the seed must not produce a recall question for skill-b: ' + JSON.stringify(questions),
      );

      const progressTab = page.getByTestId('nav-progress');
      await progressTab.waitFor({ state: 'visible', timeout: 30000 });
      await progressTab.click();
      const card = page.getByTestId('next-checks-card');
      await card.waitFor({ state: 'visible', timeout: 20000 });
      const cardText = normalize(await card.innerText());
      assert.ok(cardText.includes('Alpha Skill'), 'next checks must list Alpha Skill');
      assert.ok(cardText.includes('Beta Skill'), 'next checks must list Beta Skill');
      assert.ok(cardText.includes('Fading soon'), 'fading skills must say Fading soon');
      const owners = await card.evaluate((rootElement) => {
        const buttons = [...rootElement.querySelectorAll('button, a, [role="button"]')].filter(
          (element) => (element.textContent || '').replace(/\s+/g, ' ').trim() === 'Check now',
        );
        return buttons.map((button) => {
          let node = button.parentElement;
          while (node !== null && node !== rootElement) {
            const text = node.textContent || '';
            if (text.includes('Alpha Skill') || text.includes('Beta Skill')) {
              return text.includes('Alpha Skill') ? 'skill-a' : 'skill-b';
            }
            node = node.parentElement;
          }
          return 'unknown';
        });
      });
      assert.deepEqual(
        owners,
        ['skill-a'],
        'Check now must show only for the fading skill with a recall question, got ' + JSON.stringify(owners),
      );
      await card.getByRole('button', { name: 'Check now' }).click();
      await waitFor(
        async () => (await page.getByTestId('nav-today').getAttribute('aria-selected')) === 'true',
        'Check now must open Today',
      );
      await page.getByText('Explain alpha in your own words.').first().waitFor({ state: 'visible', timeout: 20000 });
    });
  });
}

function subtab(drawer, label) {
  const escaped = label.replace(/[.*+?^${}()|[\]\\]/g, '\\$&');
  const exact = new RegExp('^\\s*' + escaped + '\\s*$');
  return drawer.locator('button, [role="tab"]').filter({ hasText: exact }).first();
}

async function settingsSubtabs(browser, root, env) {
  await withServer(root, env, 'vault-w3b1-settings', null, async (server) => {
    await withPage(browser, server, async (page) => {
      await page.getByTestId('nav-today').waitFor({ state: 'visible', timeout: 30000 });
      await page.getByTestId('settings-btn').click();
      const drawer = page.getByTestId('settings-drawer');
      await drawer.waitFor({ state: 'visible', timeout: 15000 });
      const general = subtab(drawer, 'General');
      const tutorTab = subtab(drawer, 'How your tutor grades');
      await general.waitFor({ state: 'visible', timeout: 15000 });
      await tutorTab.waitFor({ state: 'visible', timeout: 15000 });
      await page.getByTestId('settings-save').waitFor({ state: 'visible', timeout: 15000 });
      const reset = drawer.getByRole('button', { name: 'Reset', exact: true });
      assert.equal(await anyVisible(reset), true, 'Reset must show on General');
      await tutorTab.click();
      await page.getByTestId('tutor-view').waitFor({ state: 'visible', timeout: 15000 });
      await page.getByTestId('settings-save').waitFor({ state: 'hidden', timeout: 10000 });
      assert.equal(
        await anyVisible(page.getByTestId('settings-save')),
        false,
        'Save must be hidden on How your tutor grades',
      );
      assert.equal(await anyVisible(reset), false, 'Reset must be hidden on How your tutor grades');
      await general.click();
      await page.getByTestId('settings-save').waitFor({ state: 'visible', timeout: 10000 });
      assert.equal(
        await anyVisible(page.getByTestId('tutor-view')),
        false,
        'the tutor view must hide on General',
      );
    });
  });
}

async function reviewOpensTutorSettings(browser, root, env) {
  await withServer(root, env, 'vault-w3b1-review', seedSuggestedRule, async (server) => {
    await withPage(browser, server, async (page) => {
      await page.getByTestId('nav-today').waitFor({ state: 'visible', timeout: 30000 });
      const review = page
        .getByRole('button', { name: /Review it/ })
        .or(page.getByRole('link', { name: /Review it/ }));
      await review.first().waitFor({ state: 'visible', timeout: 20000 });
      assert.equal(await review.count(), 1, 'Today must show one Review it control for the suggested rule');
      await review.first().click();
      const drawer = page.getByTestId('settings-drawer');
      await drawer.waitFor({ state: 'visible', timeout: 15000 });
      const tutorView = page.getByTestId('tutor-view');
      await tutorView.waitFor({ state: 'visible', timeout: 20000 });
      assert.ok(
        normalize(await tutorView.innerText()).includes(RULE_TEXT),
        'the tutor settings must show the suggested rule',
      );
      await page.getByRole('button', { name: 'Use this rule' }).waitFor({ state: 'visible', timeout: 10000 });
      assert.equal(
        await anyVisible(page.getByTestId('settings-save')),
        false,
        'Review it must open How your tutor grades without the Save footer',
      );
      const reset = drawer.getByRole('button', { name: 'Reset', exact: true });
      assert.equal(
        await anyVisible(reset),
        false,
        'Review it must open How your tutor grades without the Reset footer',
      );
      const general = subtab(drawer, 'General');
      const tutorTab = subtab(drawer, 'How your tutor grades');
      await tutorTab.waitFor({ state: 'visible', timeout: 10000 });
      await general.waitFor({ state: 'visible', timeout: 10000 });
    });
  });
}

const TEST_NAMES = [
  'W3B1.1 top bar has Today, Topics and Progress tabs and an Ask tutor button',
  'W3B1.2 weekly cadence hides on an empty vault and shows N of M days otherwise',
  'W3B1.3 Progress renders weekly, next checks, you and history in order with details closed',
  'W3B1.4 Next checks shows Check now only for a fading skill with a recall question',
  'W3B1.5 Settings has General and How your tutor grades subtabs with no footer on tutor',
  'W3B1.6 Review it on Today opens Settings on How your tutor grades with tutor view',
];

async function main() {
  const root = fs.mkdtempSync(path.join(os.tmpdir(), 'edu4self-wave3b1-'));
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
    [TEST_NAMES[0], () => topBarTabs(browser, root, env)],
    [TEST_NAMES[1], () => weeklyCadence(browser, root, env)],
    [TEST_NAMES[2], () => progressStructure(browser, root, env)],
    [TEST_NAMES[3], () => checkNowOnlyWithRecallQuestion(browser, root, env)],
    [TEST_NAMES[4], () => settingsSubtabs(browser, root, env)],
    [TEST_NAMES[5], () => reviewOpensTutorSettings(browser, root, env)],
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
