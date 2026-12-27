import assert from 'node:assert/strict';
import fs from 'node:fs';
import os from 'node:os';
import path from 'node:path';
import { freePort, initVault, launchBrowser, run, startServer, stopServer } from './harness.mjs';

const VIEWPORT = { width: 1440, height: 900 };
const PLACEHOLDER = 'What you already know, a goal, your time, or how you like to learn';
const SENT = 'Added. Your profile updates in a moment.';
const EMPTY_TEXT =
  "Your profile starts after your first graded lesson, a new topic's first questions, or a note you add below.";
const TOO_LONG = 'keep the note under 500 characters';

const PROFILE = {
  updated: '2026-12-11T14:32:00+03:00',
  knows: [],
  misconceptions: [],
  habits: [],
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
    id: 'obs-999fff000aaa',
    ts: '2026-12-09T09:00:00+03:00',
    kind: 'stated',
    skill_id: null,
    statement: 'The learner wants to pass the calculus exam by June.',
    evidence: {
      source: 'intake',
      file: 'how-learning-works/learning-records/intake.md',
      question: 'What do you want to learn, and by when?',
      quote: 'I want to pass the calculus exam by June.',
    },
  },
];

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

function seedProfile(vault) {
  const system = path.join(vault, '_system');
  fs.mkdirSync(system, { recursive: true });
  fs.writeFileSync(path.join(system, 'profile.json'), JSON.stringify(PROFILE, null, 1) + '\n');
  writeLines(path.join(system, 'observations.jsonl'), OBSERVATIONS);
  if (!fs.existsSync(path.join(system, 'inbox.jsonl'))) {
    fs.writeFileSync(path.join(system, 'inbox.jsonl'), '');
  }
}

function readInbox(vault) {
  const file = path.join(vault, '_system', 'inbox.jsonl');
  if (!fs.existsSync(file)) return [];
  return fs
    .readFileSync(file, 'utf8')
    .split('\n')
    .filter((row) => row.trim().length > 0)
    .map((row) => JSON.parse(row));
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
  const pageErrors = [];
  try {
    const page = await context.newPage();
    page.on('pageerror', (error) => pageErrors.push(String(error)));
    await page.goto(server.url, { waitUntil: 'load' });
    await page.getByTestId('nav-progress').waitFor({ state: 'visible', timeout: 30000 });
    await page.getByTestId('nav-progress').click();
    await page.getByTestId('you-view').waitFor({ state: 'visible', timeout: 20000 });
    await fn(page);
    assert.deepEqual(pageErrors, [], 'the page must raise no errors');
  } finally {
    await context.close().catch(() => {});
  }
}

async function noteForm(page) {
  const box = page.getByPlaceholder(PLACEHOLDER);
  await box.waitFor({ state: 'visible', timeout: 15000 });
  const add = page.getByRole('button', { name: 'Add', exact: true });
  await add.waitFor({ state: 'visible', timeout: 10000 });
  return { box, add };
}

async function notePosts(browser, root, env) {
  await withServer(root, env, 'vault-note-post', true, async (server) => {
    await withPage(browser, server, async (page) => {
      const { box, add } = await noteForm(page);
      assert.equal(await add.isDisabled(), true, 'Add is disabled while the note is blank');
      await box.fill('I already know pointers from C.');
      assert.equal(await add.isDisabled(), false, 'Add works once the note has text');
      await add.click();

      const sent = page.getByText(SENT, { exact: true });
      await sent.waitFor({ state: 'visible', timeout: 15000 });

      const note = readInbox(server.vault).find((entry) => entry.kind === 'profile-note');
      assert.ok(note !== undefined, 'the note must be written to the inbox');
      assert.equal(note.note, 'I already know pointers from C.', 'the note must be stored as typed');
    });
  });
}

async function noteErrorShows(browser, root, env) {
  await withServer(root, env, 'vault-note-error', true, async (server) => {
    await withPage(browser, server, async (page) => {
      const { box, add } = await noteForm(page);
      await box.fill('x'.repeat(501));
      await add.click();

      const pill = page.locator('.pill.pill-error').filter({ hasText: TOO_LONG });
      await pill.first().waitFor({ state: 'visible', timeout: 15000 });
      assert.equal(
        normalize(await pill.first().innerText()),
        TOO_LONG,
        'the server message must show under the form',
      );
      assert.equal(
        readInbox(server.vault).some((entry) => entry.kind === 'profile-note'),
        false,
        'a refused note is not written to the inbox',
      );
    });
  });
}

async function emptyProfileShowsTheForm(browser, root, env) {
  await withServer(root, env, 'vault-note-empty', false, async (server) => {
    await withPage(browser, server, async (page) => {
      const empty = page.getByTestId('profile-empty');
      await empty.waitFor({ state: 'visible', timeout: 20000 });
      assert.equal(
        normalize(await empty.innerText()),
        EMPTY_TEXT,
        'the empty profile text must name a note you add below',
      );
      const { box, add } = await noteForm(page);
      assert.equal(await box.isVisible(), true, 'the note form shows with no profile');
      assert.equal(await add.isVisible(), true, 'the Add button shows with no profile');
    });
  });
}

const TEST_NAMES = [
  'PN1. add posts a profile-note and says it will update',
  'PN2. a server 400 shows as a pill',
  'PN3. the form shows with no profile and the new empty text',
];

async function main() {
  const root = fs.mkdtempSync(path.join(os.tmpdir(), 'edu4self-note-'));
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
    ['PN1. add posts a profile-note and says it will update', () => notePosts(browser, root, env)],
    ['PN2. a server 400 shows as a pill', () => noteErrorShows(browser, root, env)],
    ['PN3. the form shows with no profile and the new empty text', () => emptyProfileShowsTheForm(browser, root, env)],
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
