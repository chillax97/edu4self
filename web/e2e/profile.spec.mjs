import assert from 'node:assert/strict';
import fs from 'node:fs';
import os from 'node:os';
import path from 'node:path';
import { freePort, initVault, launchBrowser, run, startServer, stopServer } from './harness.mjs';

const VIEWPORT = { width: 1440, height: 900 };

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

const QUESTION_ONE = 'What does retrieval strength mean?';
const QUESTION_TWO = 'Why does rereading feel easy?';
const QUESTION_THREE = 'When do you review your notes?';
const INTAKE_QUESTION = 'What do you want to learn, and by when?';

const ANSWER_ONE = 'Retrieval strength is how easily an idea comes to mind right now.';
const ANSWER_TWO = 'It makes the page feel familiar and easy.';
const ANSWER_THREE = 'I review my notes late in the evening, once the house is quiet.';
const INTAKE_REPLY = 'I want to pass the calculus exam by June.';

const PROFILE = {
  updated: '2026-12-11T14:32:00+03:00',
  knows: [
    {
      id: 'p-a1b2c3d4e5f6',
      skill_id: 'skill-retrieval',
      text: 'You can say what retrieval strength is in your own words.',
      evidence_ids: ['obs-111aaa222bbb'],
    },
  ],
  misconceptions: [
    {
      id: 'p-9f8e7d6c5b4a',
      skill_id: 'skill-retrieval',
      text: 'You think rereading is the same as learning.',
      evidence_ids: ['obs-333ccc444ddd'],
    },
  ],
  habits: [
    {
      id: 'p-0123456789ab',
      skill_id: null,
      text: 'You do your best thinking late in the evening.',
      evidence_ids: ['obs-555eee666fff'],
    },
  ],
  said: [
    {
      id: 'p-77aa88bb99cc',
      skill_id: null,
      text: 'You want to pass the calculus exam by June.',
      evidence_ids: ['obs-999fff000aaa'],
    },
  ],
  resolved: [],
};

const OBSERVATIONS = [
  {
    id: 'obs-111aaa222bbb',
    ts: '2026-12-10T19:10:00+03:00',
    kind: 'strength',
    skill_id: 'skill-retrieval',
    statement: 'The learner can say what retrieval strength is.',
    evidence: { attempt: 'a-y1', question: 1, quote: ANSWER_ONE },
    passed: true,
  },
  {
    id: 'obs-333ccc444ddd',
    ts: '2026-12-10T19:10:00+03:00',
    kind: 'misconception',
    skill_id: 'skill-retrieval',
    statement: 'The learner treats familiarity as learning.',
    evidence: { attempt: 'a-y1', question: 2, quote: ANSWER_TWO },
    passed: false,
  },
  {
    id: 'obs-555eee666fff',
    ts: '2026-12-10T19:10:00+03:00',
    kind: 'habit',
    skill_id: null,
    statement: 'The learner studies late in the evening.',
    evidence: { attempt: 'a-y1', question: 3, quote: ANSWER_THREE },
    passed: true,
  },
  {
    id: 'obs-999fff000aaa',
    ts: '2026-12-09T09:00:00+03:00',
    kind: 'stated',
    skill_id: null,
    statement: 'The learner wants to pass the calculus exam by June.',
    evidence: {
      source: 'intake',
      file: 'how-learning-works/learning-records/intake.md',
      question: INTAKE_QUESTION,
      quote: INTAKE_REPLY,
    },
  },
];

const ATTEMPT = {
  id: 'a-y1',
  ts: '2026-12-10T19:00:00+03:00',
  topic: 'how-learning-works',
  task: 'hlw-lesson-01',
  kind: 'answers',
  title: '',
  fields: {
    ['1. ' + QUESTION_ONE]: ANSWER_ONE,
    ['2. ' + QUESTION_TWO]: ANSWER_TWO,
    ['3. ' + QUESTION_THREE]: ANSWER_THREE,
  },
  note: '',
  honor: true,
};

function seedProfile(vault) {
  const system = path.join(vault, '_system');
  fs.mkdirSync(system, { recursive: true });
  fs.writeFileSync(path.join(system, 'profile.json'), JSON.stringify(PROFILE, null, 1) + '\n');
  writeLines(path.join(system, 'observations.jsonl'), OBSERVATIONS);
  writeLines(path.join(system, 'inbox.jsonl'), [ATTEMPT]);
}

async function withServer(root, env, name, seed, fn) {
  const vault = path.join(root, name);
  const port = await freePort();
  initVault(vault, port, env, { name: 'Kim' });
  if (seed) seedProfile(vault);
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
    await page.getByTestId('nav-progress').waitFor({ state: 'visible', timeout: 30000 });
    await page.getByTestId('nav-progress').click();
    await page.getByTestId('you-view').waitFor({ state: 'visible', timeout: 20000 });
    return await fn(page);
  } finally {
    await context.close().catch(() => {});
  }
}

async function profileShows(browser, root, env) {
  await withServer(root, env, 'vault-you-profile', true, async (server) => {
    await withPage(browser, server, async (page) => {
      const updated = page.getByTestId('profile-updated');
      await updated.waitFor({ state: 'visible', timeout: 20000 });
      assert.equal(
        normalize(await updated.innerText()),
        'Profile updated 11 Dec 2026, 14:32.',
        'the status line must say when the profile last changed',
      );

      const sections = page.getByTestId('profile-section');
      assert.equal(await sections.count(), 4, 'the tab must show four sections');
      const titles = [];
      for (let index = 0; index < 4; index += 1) {
        titles.push(normalize(await sections.nth(index).locator('h2').innerText()));
      }
      assert.deepEqual(titles, ['What you know', 'Misconceptions you still have', 'Habits', 'You said']);

      const lines = page.getByTestId('profile-line');
      assert.equal(await lines.count(), 4, 'each profile line must be shown once');
      const body = normalize(await page.locator('body').textContent());
      assert.equal(body.includes(PROFILE.knows[0].text), true, 'the known line must show as written');
      assert.equal(
        body.includes(PROFILE.misconceptions[0].text),
        true,
        'the misconception line must show as written',
      );
      assert.equal(body.includes(PROFILE.habits[0].text), true, 'the habit line must show as written');
      assert.equal(body.includes(PROFILE.said[0].text), true, 'the said line must show as written');
      assert.equal(body.includes('obs-'), false, 'no observation id may appear');
      assert.equal(body.includes('p-9f8e'), false, 'no profile line id may appear');
    });
  });
}

async function evidenceOpens(browser, root, env) {
  await withServer(root, env, 'vault-you-evidence', true, async (server) => {
    await withPage(browser, server, async (page) => {
      const line = page.getByTestId('profile-line').filter({ hasText: PROFILE.misconceptions[0].text });
      await line.first().waitFor({ state: 'visible', timeout: 10000 });
      assert.equal(await line.count(), 1, 'the misconception line must be on the page');
      await line.getByRole('button', { name: 'From your answer' }).click();
      const evidence = line.getByTestId('profile-evidence');
      await evidence.waitFor({ state: 'visible', timeout: 10000 });
      const text = normalize(await evidence.innerText());
      assert.match(text, /Why does rereading feel easy\?/, 'the evidence must show the question, got: ' + text);
      assert.equal(text.includes(ANSWER_TWO), true, 'the evidence must quote the answer, got: ' + text);
    });
  });
}

async function disputeSends(browser, root, env) {
  await withServer(root, env, 'vault-you-dispute', true, async (server) => {
    await withPage(browser, server, async (page) => {
      const line = page.getByTestId('profile-line').filter({ hasText: PROFILE.misconceptions[0].text });
      await line.getByRole('button', { name: 'Dispute' }).click();
      const box = line.getByLabel("What's wrong with this?");
      await box.waitFor({ state: 'visible', timeout: 10000 });
      await box.fill('I stopped believing this after the last lesson.');
      await line.getByRole('button', { name: 'Send' }).click();
      const sent = page.getByTestId('profile-dispute-sent');
      await sent.waitFor({ state: 'visible', timeout: 15000 });
      assert.equal(
        normalize(await sent.innerText()),
        'Sent. Your profile updates in a moment.',
        'sending a dispute must show the sent line',
      );

      const inbox = fs
        .readFileSync(path.join(server.vault, '_system', 'inbox.jsonl'), 'utf8')
        .trim()
        .split('\n')
        .filter((row) => row.length > 0)
        .map((row) => JSON.parse(row));
      const dispute = inbox.find((entry) => entry.kind === 'profile-dispute');
      assert.ok(dispute !== undefined, 'the dispute must be written to the inbox');
      assert.equal(dispute.ref, PROFILE.misconceptions[0].id, 'the dispute must point at the line');
      assert.equal(
        dispute.note,
        'I stopped believing this after the last lesson.',
        'the dispute must carry the note',
      );
    });
  });
}

async function saidLineShows(browser, root, env) {
  await withServer(root, env, 'vault-you-said', true, async (server) => {
    await withPage(browser, server, async (page) => {
      const line = page.getByTestId('profile-line').filter({ hasText: PROFILE.said[0].text });
      await line.first().waitFor({ state: 'visible', timeout: 10000 });
      assert.equal(await line.count(), 1, 'the said line must be in the You said section');
      await line.getByRole('button', { name: 'What you said' }).click();
      const evidence = line.getByTestId('profile-evidence');
      await evidence.waitFor({ state: 'visible', timeout: 10000 });
      const text = normalize(await evidence.innerText());
      assert.equal(text.includes(INTAKE_QUESTION), true, 'the evidence must show the question, got: ' + text);
      assert.equal(text.includes(INTAKE_REPLY), true, 'the evidence must quote the reply, got: ' + text);

      await line.getByRole('button', { name: 'Dispute' }).click();
      const box = line.getByLabel("What's wrong with this?");
      await box.waitFor({ state: 'visible', timeout: 10000 });
      await box.fill('June is the deadline for the course, not the exam.');
      await line.getByRole('button', { name: 'Send' }).click();
      await page.getByTestId('profile-dispute-sent').waitFor({ state: 'visible', timeout: 15000 });

      const inbox = fs
        .readFileSync(path.join(server.vault, '_system', 'inbox.jsonl'), 'utf8')
        .trim()
        .split('\n')
        .filter((row) => row.length > 0)
        .map((row) => JSON.parse(row));
      const dispute = inbox.find((entry) => entry.kind === 'profile-dispute');
      assert.ok(dispute !== undefined, 'the dispute must be written to the inbox');
      assert.equal(dispute.ref, PROFILE.said[0].id, 'the dispute must point at the said line');
    });
  });
}

async function emptyState(browser, root, env) {
  await withServer(root, env, 'vault-you-empty', false, async (server) => {
    await withPage(browser, server, async (page) => {
      const empty = page.getByTestId('profile-empty');
      await empty.waitFor({ state: 'visible', timeout: 20000 });
      assert.equal(
        normalize(await empty.innerText()),
        "Your profile starts after your first graded lesson, a new topic's first questions, or a note you add below.",
        'the empty state must read exactly as written',
      );
      assert.equal(await page.getByTestId('profile-section').count(), 0, 'no sections before a profile exists');
      assert.equal(await page.getByTestId('profile-updated').count(), 0, 'no status line before a profile exists');
    });
  });
}

const TEST_NAMES = [
  'Y1.1 four sections and the status line',
  'Y1.2 evidence opens',
  'Y1.3 dispute sends',
  'Y1.4 empty state',
  'Y1.5 a said line shows what you said and takes a dispute',
];

async function main() {
  const root = fs.mkdtempSync(path.join(os.tmpdir(), 'edu4self-profile-'));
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
    ['Y1.1 four sections and the status line', () => profileShows(browser, root, env)],
    ['Y1.2 evidence opens', () => evidenceOpens(browser, root, env)],
    ['Y1.3 dispute sends', () => disputeSends(browser, root, env)],
    ['Y1.4 empty state', () => emptyState(browser, root, env)],
    ['Y1.5 a said line shows what you said and takes a dispute', () => saidLineShows(browser, root, env)],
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
