import assert from 'node:assert/strict';
import { spawn, spawnSync } from 'node:child_process';
import fs from 'node:fs';
import net from 'node:net';
import os from 'node:os';
import path from 'node:path';
import { fileURLToPath, pathToFileURL } from 'node:url';

const HERE = path.dirname(fileURLToPath(import.meta.url));
const REPO = path.resolve(HERE, '..', '..');
const PYTHON = process.env.PYTHON || 'python3';
const VIEWPORT = { width: 1440, height: 900 };
const STUB_DELAY = 50;

const COVERED_TOOLTIP = 'Done in a lesson, not yet checked from memory.';
const GATE_LABEL = 'Interview in ~5 days';
const UNLOCK_TEXT = 'Opens a few days after lesson 01 is graded. Ask Claude then.';
const TAGLINE = 'The example topic: why recall beats rereading, and how this dashboard uses that.';

const GATE_SENTENCE = 'Pass the day-5 full mock interview';

const MILESTONES = [
  {
    id: 'M1',
    title: 'Study like the research says',
    goal: 'Explain storage vs retrieval strength without notes',
    estimate: 'Day 2',
    day: 'Day 2',
    status: 'active',
    steps: [
      { title: 'Lesson 01: retrieval beats rereading', done: true },
      { title: 'Probe: how you study now', done: false, current: true },
    ],
  },
  {
    id: 'M2',
    title: 'Teach it back',
    goal: 'Explain the idea to a friend without notes',
    estimate: 'Day 5',
    day: 'Day 5',
    status: 'locked',
    steps: [{ title: 'Recall check, a few days later', done: false }],
  },
  {
    id: 'M3',
    title: 'Go deeper',
    goal: 'Read one source and summarise it',
    estimate: 'Day 9',
    day: 'Day 9',
    status: 'locked',
    steps: [],
  },
];

const FAKE_SOURCE = `
import { writeSync } from "node:fs";
const args = process.argv.slice(2);
const out = (value) => { writeSync(1, JSON.stringify(value) + "\\n"); process.exit(0); };
if (args.includes("--help") || args.includes("-h")) { writeSync(1, "Usage: claude [options]\\n"); process.exit(0); }
if (args.includes("--version")) { writeSync(1, "fake-claude 1.0.0\\n"); process.exit(0); }
if (args[0] === "auth" && args[1] === "status") { out({ loggedIn: true }); }
const reply = { type: "result", subtype: "success", is_error: false, session_id: "e2e-s5", structured_output: { probe: "What do you remember?", done: false } };
setTimeout(() => out(reply), ${STUB_DELAY});
`;

const delay = (ms) => new Promise((resolve) => setTimeout(resolve, ms));
const norm = (value) => String(value ?? '').replace(/\s+/g, ' ').trim();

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

function base(port) {
  return 'http://127.0.0.1:' + port + '/';
}

function reasonOf(error) {
  const message = error && error.message ? error.message : String(error);
  return message.replace(/\s+/g, ' ').slice(0, 2000);
}

function writeFakeClaude(dir) {
  fs.mkdirSync(dir, { recursive: true });
  const script = path.join(dir, 'fake-claude.mjs');
  const wrapper = path.join(dir, 'fake-claude.py');
  fs.writeFileSync(script, FAKE_SOURCE);
  fs.writeFileSync(
    wrapper,
    'import subprocess, sys\nsys.exit(subprocess.call([' +
      JSON.stringify(process.execPath) +
      ', ' +
      JSON.stringify(script) +
      '] + sys.argv[1:]))\n',
  );
  fs.chmodSync(script, 0o755);
  fs.chmodSync(wrapper, 0o755);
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

async function loadPlaywright() {
  const errors = [];
  for (const name of ['playwright-core', 'playwright']) {
    try {
      return await import(name);
    } catch (error) {
      errors.push(name + ': ' + error.message);
    }
  }
  for (const root of [path.join(REPO, 'web', 'node_modules'), path.join(REPO, 'node_modules')]) {
    for (const name of ['playwright-core', 'playwright']) {
      const entry = path.join(root, name, 'index.js');
      if (!fs.existsSync(entry)) continue;
      try {
        return await import(pathToFileURL(entry).href);
      } catch (error) {
        errors.push(entry + ': ' + error.message);
      }
    }
  }
  throw new Error('cannot load playwright-core or playwright. Tried: ' + errors.join(' | '));
}

function chromiumOf(module) {
  return module.chromium || (module.default && module.default.chromium);
}

function whichSync(name) {
  for (const dir of (process.env.PATH || '').split(path.delimiter)) {
    if (!dir) continue;
    const candidate = path.join(dir, name);
    if (fs.existsSync(candidate)) return candidate;
  }
  return null;
}

function findExecutableIn(dir, depth) {
  if (depth > 6) return null;
  let entries;
  try {
    entries = fs.readdirSync(dir, { withFileTypes: true });
  } catch {
    return null;
  }
  for (const entry of entries) {
    const full = path.join(dir, entry.name);
    if (entry.isDirectory()) {
      const found = findExecutableIn(full, depth + 1);
      if (found) return found;
    } else if (
      entry.isFile() &&
      /^(Chromium|chrome|headless_shell|chrome-headless-shell)$/.test(entry.name)
    ) {
      try {
        fs.accessSync(full, fs.constants.X_OK);
        return full;
      } catch {
        continue;
      }
    }
  }
  return null;
}

function findChromium() {
  const explicit = process.env.E2E_CHROMIUM || process.env.CHROMIUM_EXECUTABLE;
  if (explicit && fs.existsSync(explicit)) return explicit;
  const caches = [
    process.env.PLAYWRIGHT_BROWSERS_PATH,
    path.join(os.homedir(), 'Library', 'Caches', 'ms-playwright'),
    path.join(os.homedir(), '.cache', 'ms-playwright'),
  ].filter(Boolean);
  for (const cache of caches) {
    const found = findExecutableIn(cache, 0);
    if (found) return found;
  }
  for (const candidate of [
    '/Applications/Google Chrome.app/Contents/MacOS/Google Chrome',
    '/Applications/Chromium.app/Contents/MacOS/Chromium',
  ]) {
    if (fs.existsSync(candidate)) return candidate;
  }
  for (const name of ['google-chrome', 'google-chrome-stable', 'chromium', 'chromium-browser']) {
    const found = whichSync(name);
    if (found) return found;
  }
  throw new Error('no Chromium or Chrome executable found; set E2E_CHROMIUM to its path');
}

function freePort() {
  return new Promise((resolve, reject) => {
    const server = net.createServer();
    server.unref();
    server.on('error', reject);
    server.listen(0, '127.0.0.1', () => {
      const port = server.address().port;
      server.close(() => resolve(port));
    });
  });
}

function initVault(vault, port, env) {
  const result = spawnSync(
    PYTHON,
    ['edu4self', 'init', vault, '--name', 'Kim', '--port', String(port)],
    { cwd: REPO, env, encoding: 'utf8' },
  );
  if (result.status !== 0) {
    throw new Error('edu4self init failed: ' + (result.stderr || result.stdout));
  }
}

async function startServer(vault, port, env) {
  const child = spawn(PYTHON, ['edu4self', 'serve', '--vault', vault, '--port', String(port)], {
    cwd: REPO,
    env,
    stdio: ['ignore', 'pipe', 'pipe'],
  });
  let stdout = '';
  let stderr = '';
  child.stdout.on('data', (chunk) => {
    stdout = (stdout + chunk.toString()).slice(-4000);
  });
  child.stderr.on('data', (chunk) => {
    stderr = (stderr + chunk.toString()).slice(-4000);
  });
  const url = base(port);
  const end = Date.now() + 45000;
  while (Date.now() < end) {
    if (child.exitCode !== null) {
      throw new Error('edu4self serve exited with ' + child.exitCode + '\n' + (stderr || stdout));
    }
    try {
      const response = await fetch(url, { signal: AbortSignal.timeout(2000) });
      if (response.ok) return { child, port, output: () => stderr || stdout };
    } catch {
      void 0;
    }
    await delay(200);
  }
  try {
    child.kill('SIGKILL');
  } catch {
    void 0;
  }
  throw new Error('no 200 answer at ' + url + ' (is app/static built?)\n' + (stderr || stdout));
}

async function stopServer(server) {
  const { child } = server;
  if (child.exitCode !== null) return;
  child.kill('SIGTERM');
  try {
    await waitUntil(() => child.exitCode !== null, 5000, 100, 'server to stop');
  } catch {
    child.kill('SIGKILL');
  }
}

async function withServer(root, env, name, fn, prepare) {
  const vault = path.join(root, name);
  const port = await freePort();
  initVault(vault, port, env);
  if (prepare) prepare(vault);
  const server = await startServer(vault, port, env);
  try {
    return await fn({ vault, port, url: base(port) });
  } finally {
    await stopServer(server);
  }
}

async function withTopics(browser, server, fn) {
  const context = await browser.newContext({ viewport: VIEWPORT });
  try {
    const page = await context.newPage();
    await page.goto(server.url, { waitUntil: 'load' });
    await delay(800);
    await page.getByTestId('nav-topics').waitFor({ state: 'visible', timeout: 20000 });
    await page.getByTestId('nav-topics').click();
    await page.getByTestId('topics-view').waitFor({ state: 'visible', timeout: 20000 });
    await page.locator('h1').first().waitFor({ state: 'visible', timeout: 20000 });
    await delay(300);
    return await fn(page, context);
  } finally {
    await context.close().catch(() => {});
  }
}

async function visibleText(locator) {
  try {
    return norm(await locator.innerText({ timeout: 2000 }));
  } catch {
    try {
      return norm(await locator.textContent({ timeout: 2000 }));
    } catch {
      return '';
    }
  }
}

async function waitForText(locator, regex, timeout, label) {
  const end = Date.now() + timeout;
  let last = '';
  while (Date.now() < end) {
    try {
      last = await locator.innerText({ timeout: 1000 });
    } catch {
      try {
        last = (await locator.textContent({ timeout: 1000 })) || '';
      } catch {
        last = last || '';
      }
    }
    if (regex.test(norm(last))) return norm(last);
    await delay(200);
  }
  throw new Error('timed out waiting for ' + label + ', last text: ' + last.slice(0, 300));
}

function readJson(file) {
  return JSON.parse(fs.readFileSync(file, 'utf8'));
}

function writeJson(file, value) {
  fs.writeFileSync(file, JSON.stringify(value, null, 1) + '\n');
}

function editState(vault, edit) {
  const file = path.join(vault, '_system', 'state.json');
  const state = readJson(file);
  edit(state);
  writeJson(file, state);
}

function firstTopic(state) {
  return state.topics[0];
}

function lessonHref() {
  return '/vault/how-learning-works/lessons/0001-retrieval-beats-rereading.html';
}

function gateFixture(vault) {
  editState(vault, (state) => {
    const topic = firstTopic(state);
    topic.gate = {
      level: 'AMBER',
      label: GATE_LABEL,
      why: 'The day-5 full mock must score at least 80%.',
    };
    topic.milestones = [
      {
        id: 'M1',
        title: 'First milestone',
        goal: 'Read the first lesson',
        status: 'done',
        steps: [{ title: 'Lesson 01: retrieval beats rereading', task: 'hlw-lesson-01', done: true }],
      },
      {
        id: 'M2',
        title: 'Second milestone',
        goal: 'Answer the probe',
        status: 'active',
        steps: [{ title: 'Probe: how you study now', task: 'hlw-probe-01', done: false, current: true }],
      },
      {
        id: 'M3',
        title: 'Later milestone',
        goal: 'Not planned yet',
        status: 'locked',
        steps: [],
      },
    ];
    for (const task of topic.queue) {
      if (task.id === 'hlw-lesson-01') {
        task.status = 'done';
        delete task.submit;
      }
      if (task.id === 'hlw-probe-01') {
        task.status = 'todo';
        task.exercise = 'how-learning-works/exercises/s5-hints';
      }
      if (task.id === 'hlw-recall-01') {
        task.status = 'locked';
      }
    }
  });
  const dir = path.join(vault, 'how-learning-works', 'exercises', 's5-hints');
  fs.mkdirSync(dir, { recursive: true });
  fs.writeFileSync(
    path.join(dir, 'HINTS.md'),
    '# Hints\n\n## Recall first\n\nClose the notes and write what you remember.\n',
  );
  const graphFile = path.join(vault, 'how-learning-works', 'graph.json');
  const graph = readJson(graphFile);
  graph.skills.push({
    id: 's5-unlinked-skill',
    name: 'A skill no task links to',
    region: 'A',
    can: 'Explain an idea that no task teaches yet.',
    requires: [],
  });
  writeJson(graphFile, graph);
}

function continueFixture(vault) {
  editState(vault, (state) => {
    const topic = firstTopic(state);
    topic.milestones = [
      {
        id: 'M1',
        title: 'First milestone',
        goal: 'Finish the first action',
        status: 'active',
        steps: [{ title: 'First milestone task', task: 't-first', done: false, current: true }],
      },
      {
        id: 'M2',
        title: 'Second milestone',
        goal: 'Finish the second action',
        status: 'active',
        steps: [{ title: 'Second milestone task', task: 't-second', done: false, current: true }],
      },
    ];
    topic.queue = [
      {
        id: 't-first',
        kind: 'reading',
        status: 'todo',
        label: 'First task',
        title: 'First milestone task',
        href: lessonHref(),
        milestone: 'M1',
      },
      {
        id: 't-second',
        kind: 'reading',
        status: 'todo',
        label: 'Second task',
        title: 'Second milestone task',
        href: lessonHref(),
        milestone: 'M2',
      },
    ];
  });
}

function noMilestonesFixture(vault) {
  editState(vault, (state) => {
    const topic = firstTopic(state);
    topic.milestones = [];
    delete topic.gate;
    topic.queue = [
      { id: 'n-a', kind: 'reading', status: 'done', label: 'A', title: 'Done task' },
      { id: 'n-b', kind: 'reading', status: 'todo', label: 'B', title: 'Open task', href: lessonHref() },
    ];
  });
}

function emptyTopicsFixture(vault) {
  editState(vault, (state) => {
    state.topics = [];
  });
}

function noGraphFixture(vault) {
  const state = readJson(path.join(vault, '_system', 'state.json'));
  const topic = firstTopic(state);
  const topicPath = typeof topic.path === 'string' ? topic.path : 'how-learning-works';
  fs.rmSync(path.join(vault, topicPath, 'graph.json'), { force: true });
}

function unlinkedFixture(vault) {
  editState(vault, (state) => {
    const topic = firstTopic(state);
    topic.queue = [
      { id: 'u-a', kind: 'reading', status: 'done', label: 'A', title: 'Done task' },
      { id: 'u-b', kind: 'reading', status: 'todo', label: 'B', title: 'Open task', href: lessonHref() },
    ];
  });
}

function progressFixture(vault) {
  editState(vault, (state) => {
    const topic = firstTopic(state);
    topic.milestones = [
      {
        id: 'M1',
        title: 'First milestone',
        goal: 'Read the first pair of lessons',
        status: 'done',
        steps: [{ title: 'Read A', task: 't-a', done: true }],
      },
      {
        id: 'M2',
        title: 'Second milestone',
        goal: 'Read the next lessons',
        status: 'active',
        steps: [
          { title: 'Read B', task: 't-b', done: true },
          { title: 'Read C', task: 't-c', done: false, current: true },
        ],
      },
      {
        id: 'M3',
        title: 'Later milestone',
        goal: 'Not planned yet',
        status: 'locked',
        steps: [],
      },
    ];
    topic.queue = [
      { id: 't-a', kind: 'reading', status: 'done', title: 'Read A', label: 'A', milestone: 'M1' },
      { id: 't-b', kind: 'reading', status: 'done', title: 'Read B', label: 'B', milestone: 'M2' },
      {
        id: 't-c',
        kind: 'reading',
        status: 'todo',
        title: 'Read C',
        label: 'C',
        href: lessonHref(vault),
        milestone: 'M2',
      },
    ];
  });
}

function coveredFixture(vault) {
  editState(vault, (state) => {
    const topic = firstTopic(state);
    for (const task of topic.queue) {
      if (task.id === 'hlw-lesson-01') {
        task.status = 'done';
        delete task.submit;
      }
    }
  });
}

function longGraphFixture(vault) {
  const topicFolder = path.join(vault, 'how-learning-works');
  const graphFile = path.join(topicFolder, 'graph.json');
  const graph = readJson(graphFile);
  const names = {
    'storage-vs-retrieval-strength': 'Storage and retrieval strength, and why ease of recall misleads',
    'rereading-familiarity': 'Why rereading feels like learning even though it barely helps at all',
    'plan-retrieval-practice': 'Plan a retrieval practice that produces answers from memory',
  };
  for (const skill of graph.skills) {
    if (names[skill.id]) skill.name = names[skill.id];
  }
  writeJson(graphFile, graph);
  editState(vault, (state) => {
    for (const task of firstTopic(state).queue) {
      if (task.id === 'hlw-lesson-01') {
        task.status = 'done';
        delete task.submit;
      }
    }
  });
}

function redGateFixture(vault) {
  editState(vault, (state) => {
    const topic = firstTopic(state);
    topic.gate = {
      level: 'RED',
      label: 'Interview in ~5 days',
      why: 'GREEN means the day-5 full mock scores at least 80%.',
    };
  });
}

function w9Fixture(vault) {
  editState(vault, (state) => {
    const topic = firstTopic(state);
    topic.gate = { level: 'AMBER', label: GATE_SENTENCE, why: 'The mock is graded on day 5.' };
    topic.milestones = MILESTONES;
  });
}

async function assertVerticalOrder(page, ids) {
  const result = await page.evaluate((wanted) => {
    const view = document.querySelector('[data-testid="topics-view"]');
    return wanted.map((id) => {
      const element = view ? view.querySelector('[data-testid="' + id + '"]') : null;
      if (!element) return null;
      return element.getBoundingClientRect().top + window.scrollY;
    });
  }, ids);
  for (const [index, element] of result.entries()) {
    assert.notEqual(element, null, ids[index] + ' must be rendered inside topics-view');
  }
  for (let index = 1; index < result.length; index += 1) {
    assert.ok(
      result[index] + 0.5 >= result[index - 1],
      ids[index] + ' must be below ' + ids[index - 1] + '; tops ' + JSON.stringify(result),
    );
  }
}

async function checkNavigation(browser, root, env) {
  await withServer(root, env, 'vault-s5-nav', async (server) => {
    await withTopics(browser, server, async (page) => {
      assert.equal(
        await page.getByTestId('nav-map').count(),
        0,
        'there must be no nav-map tab',
      );
      const topicsTab = page.getByTestId('nav-topics');
      assert.equal(await topicsTab.count(), 1, 'there must be exactly one nav-topics tab');
      assert.equal(norm(await topicsTab.innerText()), 'Topics', 'the single Topics tab must be labeled "Topics"');
      for (const id of ['nav-session', 'nav-history']) {
        assert.equal(await page.getByTestId(id).count(), 1, 'the ' + id + ' tab must stay');
      }
      const navLabels = (await page.locator('[data-testid^="nav-"]').allInnerTexts()).map(norm);
      assert.equal(
        navLabels.includes('Skill Map'),
        false,
        'no navigation tab may still be labeled "Skill Map", got ' + JSON.stringify(navLabels),
      );
      assert.equal(await page.getByTestId('topics-view').count(), 1, 'the merged view must be topics-view');
      assert.equal(
        norm(await page.locator('h1').first().innerText()),
        'Topics',
        'the merged view must be titled "Topics"',
      );
    });
  });
}

async function checkHeader(browser, root, env) {
  await withServer(root, env, 'vault-s5-header', async (server) => {
    await withTopics(browser, server, async (page) => {
      const heading = page.locator('h1').first();
      const text = await waitForText(heading, /^Topics$/, 15000, 'Topics heading');
      assert.equal(text, 'Topics', 'the page heading must read "Topics"');
      assert.equal(
        norm(await page.locator('.page-subtitle').first().textContent()),
        "Where you are, what's done, and what's ahead.",
        'the page subtitle must stay',
      );
      const newTopic = page.getByTestId('new-topic-btn');
      await newTopic.waitFor({ state: 'visible', timeout: 15000 });
      assert.equal(norm(await newTopic.innerText()), '+ New topic', 'the first header button must read "+ New topic"');
      assert.ok(
        ((await newTopic.getAttribute('class')) || '').split(/\s+/).includes('btn'),
        'the new topic button must have class btn',
      );
      assert.equal(await newTopic.isEnabled(), true, '+ New topic must always be enabled');
      const writeUnit = page.getByTestId('write-unit-btn');
      await writeUnit.waitFor({ state: 'visible', timeout: 15000 });
      assert.equal(norm(await writeUnit.innerText()), 'Write next unit', 'the second header button must read "Write next unit"');
      const writeClasses = ((await writeUnit.getAttribute('class')) || '').split(/\s+/);
      assert.ok(writeClasses.includes('btn'), 'write next unit must have class btn');
      assert.ok(writeClasses.includes('btn-primary'), 'write next unit must have class btn-primary');
      assert.equal(await writeUnit.isEnabled(), true, 'Write next unit must be enabled when a topic is selected');
      assert.equal(
        await page.locator('.page-header [data-testid="new-topic-btn"]').count(),
        1,
        '+ New topic must sit in the page header',
      );
      assert.equal(
        await page.locator('.page-header [data-testid="write-unit-btn"]').count(),
        1,
        'Write next unit must sit in the page header',
      );
      const switcher = page.locator('.nav-tabs[role="tablist"][aria-label="Topics"]');
      assert.equal(await switcher.count(), 1, 'a topic switcher tablist labeled Topics must render');
    });
  });
}

async function checkEmptyTopics(browser, root, env) {
  await withServer(
    root,
    env,
    'vault-s5-empty-topics',
    async (server) => {
      await withTopics(browser, server, async (page) => {
        const view = page.getByTestId('topics-view');
        assert.equal(norm(await page.locator('h1').first().innerText()), 'Topics', 'the empty view still has its heading');
        assert.equal(
          norm(await page.locator('.page-subtitle').first().textContent()),
          "Where you are, what's done, and what's ahead.",
          'the empty view still has its subtitle',
        );
        const card = view.locator('.card-body.muted');
        assert.equal(await card.count(), 1, 'the empty view shows one muted card body');
        assert.equal(
          norm(await card.first().innerText()),
          'No topics yet. Start one with + New topic.',
          'the empty card must read "No topics yet. Start one with + New topic."',
        );
        assert.equal(await page.getByTestId('new-topic-btn').count(), 1, 'the empty view keeps + New topic');
        assert.equal(await page.getByTestId('new-topic-btn').isEnabled(), true, '+ New topic stays enabled');
        const writeUnit = page.getByTestId('write-unit-btn');
        assert.equal(await writeUnit.count(), 1, 'the empty view keeps Write next unit');
        assert.equal(await writeUnit.isDisabled(), true, 'Write next unit is disabled with no selected topic');
        assert.equal(await view.locator('.nav-tabs').count(), 0, 'no topic switcher with zero topics');
        for (const id of ['topic-summary', 'milestone-path', 'task-queue', 'skill-section', 'build-skill-map', 'unlinked-graph-notice']) {
          assert.equal(await page.getByTestId(id).count(), 0, 'nothing may render below the empty card: ' + id);
        }
      });
    },
    emptyTopicsFixture,
  );
}

async function checkSectionOrder(browser, root, env) {
  await withServer(
    root,
    env,
    'vault-s5-sections',
    async (server) => {
      await withTopics(browser, server, async (page) => {
        const ids = ['topic-summary', 'gate-banner', 'milestone-path', 'task-queue', 'skill-section'];
        for (const id of ids) {
          await page.getByTestId(id).waitFor({ state: 'visible', timeout: 20000 });
        }
        const layout = await page.evaluate((wanted) => {
          const view = document.querySelector('[data-testid="topics-view"]');
          const overview = document.querySelector('.topic-overview');
          const nodes = wanted.map((id) => (view ? view.querySelector('[data-testid="' + id + '"]') : null));
          return {
            overviewCount: document.querySelectorAll('.topic-overview').length,
            overviewInside: Boolean(overview) && Boolean(view) && view.contains(overview),
            nodes: nodes.map((element) => {
              if (!element) return null;
              return {
                top: element.getBoundingClientRect().top + window.scrollY,
                insideOverview: Boolean(overview) && overview.contains(element),
              };
            }),
            domOrdered: nodes.every(
              (element, index) =>
                Boolean(element) &&
                (index === 0 ||
                  Boolean(nodes[index - 1].compareDocumentPosition(element) & Node.DOCUMENT_POSITION_FOLLOWING)),
            ),
          };
        }, ids);
        assert.equal(layout.overviewCount, 1, 'the selected topic must render one .topic-overview');
        assert.equal(layout.overviewInside, true, '.topic-overview must live inside topics-view');
        for (const [index, node] of layout.nodes.entries()) {
          assert.notEqual(node, null, ids[index] + ' must be rendered');
          assert.equal(node.insideOverview, true, ids[index] + ' must sit inside .topic-overview');
        }
        assert.equal(layout.domOrdered, true, 'the five sections must be in DOM order: ' + ids.join(', '));
        for (let index = 1; index < layout.nodes.length; index += 1) {
          assert.ok(
            layout.nodes[index].top + 0.5 >= layout.nodes[index - 1].top,
            ids[index] + ' must be below ' + ids[index - 1],
          );
        }

        const banner = page.getByTestId('gate-banner');
        const bannerText = await visibleText(banner);
        assert.ok(bannerText.length > 0, 'the gate banner must not be empty');
        assert.ok(bannerText.includes(GATE_LABEL), 'the gate banner must show the gate label');
        const words = bannerText.split(/[^A-Za-z]+/).filter(Boolean);
        assert.equal(
          words.some((word) => /^(RED|AMBER|GREEN)$/i.test(word)),
          false,
          'the gate banner must not show RED, AMBER or GREEN words, got "' + bannerText + '"',
        );

        assert.equal(
          await page.locator('.progress-bar').count(),
          1,
          'the merged page must show exactly one .progress-bar',
        );
        assert.equal(
          await page.locator('[role="progressbar"]').count(),
          1,
          'the merged page must show exactly one progressbar',
        );

        const queue = page.getByTestId('task-queue');
        assert.equal(norm(await queue.locator('.card-title').first().innerText()), 'Tasks', 'the queue header must be titled "Tasks"');
        const queueHeader = norm(await queue.locator('.card-header').first().innerText());
        assert.ok(queueHeader.includes('1/3 done'), 'the queue header must show "1/3 done", got "' + queueHeader + '"');
      });
    },
    gateFixture,
  );
}

async function checkProgressWithMilestones(browser, root, env) {
  await withServer(
    root,
    env,
    'vault-s5-progress',
    async (server) => {
      await withTopics(browser, server, async (page) => {
        const progress = page.getByTestId('journey-progress');
        await progress.waitFor({ state: 'visible', timeout: 15000 });
        const text = await waitForText(progress, /1 of 3 milestones done · 1 of 3 tasks done/, 10000, 'journey progress with milestones');
        assert.equal(text, '1 of 3 milestones done · 1 of 3 tasks done', 'journey-progress must count milestones and tasks');
        assert.equal(await page.locator('.milestone-lanes').count(), 1, 'milestone topics must render .milestone-lanes');
        assert.equal(
          await page.locator('[data-testid^="milestone-lane-"]').count(),
          3,
          'one milestone lane must render per milestone',
        );
        const m1 = page.getByTestId('milestone-lane-M1');
        const m2 = page.getByTestId('milestone-lane-M2');
        const m3 = page.getByTestId('milestone-lane-M3');
        for (const lane of [m1, m2, m3]) {
          await lane.waitFor({ state: 'visible', timeout: 15000 });
        }
        assert.match(await visibleText(m1), /(?:^|\s)1\/1 tasks(?:\s|$)/, 'M1 must show "1/1 tasks"');
        assert.match(await visibleText(m2), /(?:^|\s)0\/1 tasks(?:\s|$)/, 'M2 must show "0/1 tasks"');
        const empty = page.getByTestId('milestone-empty');
        await empty.waitFor({ state: 'visible', timeout: 15000 });
        assert.ok((await visibleText(empty)).includes('Tasks not written yet'), 'the zero-step milestone must say "Tasks not written yet"');
        assert.doesNotMatch(
          await visibleText(m3),
          /\d+\s*\/\s*\d+\s*tasks/,
          'an empty milestone must not show a task count',
        );
      });
    },
    gateFixture,
  );
}

async function checkProgressWithoutMilestones(browser, root, env) {
  await withServer(
    root,
    env,
    'vault-s5-no-milestones',
    async (server) => {
      await withTopics(browser, server, async (page) => {
        const progress = page.getByTestId('journey-progress');
        await progress.waitFor({ state: 'visible', timeout: 15000 });
        const text = await waitForText(progress, /1 of 2 tasks done/, 10000, 'journey progress without milestones');
        assert.equal(text, '1 of 2 tasks done', 'without milestones journey-progress must count tasks only');
        assert.equal(text.includes('milestone'), false, 'without milestones the progress line must not mention milestones');
        assert.equal(await page.locator('.milestone-lanes').count(), 0, 'no milestone lanes may render with zero milestones');
        assert.equal(
          await page.locator('[data-testid^="milestone-lane-"]').count(),
          0,
          'no milestone lane may render with zero milestones',
        );
        assert.equal(await page.getByTestId('milestone-path').count(), 1, 'milestone-path must still render its journey card');
        assert.equal(await page.getByTestId('gate-banner').count(), 0, 'no gate banner may render without a gate');
        assert.equal(await page.locator('.progress-bar').count(), 1, 'a zero-milestone topic still shows exactly one progress bar');
      });
    },
    noMilestonesFixture,
  );
}

async function checkContinue(browser, root, env) {
  await withServer(
    root,
    env,
    'vault-s5-continue',
    async (server) => {
      await withTopics(browser, server, async (page) => {
        const requests = [];
        page.on('request', (request) => {
          try {
            const url = new URL(request.url());
            if (url.pathname === '/api/unit') requests.push(url.searchParams.get('task'));
          } catch {
            void 0;
          }
        });
        const lane = page.getByTestId('milestone-lane-M2');
        await lane.waitFor({ state: 'visible', timeout: 15000 });
        const button = lane.getByRole('button', { name: /^Continue/ }).first();
        await button.waitFor({ state: 'visible', timeout: 15000 });
        requests.length = 0;
        await button.click();
        await waitUntil(
          () => requests.includes('t-second'),
          10000,
          100,
          'Continue on M2 to open t-second',
        );
        assert.deepEqual(
          requests.slice(-1),
          ['t-second'],
          'Continue on the second milestone must open its own task; got ' + JSON.stringify(requests),
        );
        assert.equal(
          requests.includes('t-first'),
          false,
          'Continue on the second milestone must not open the first milestone\'s task',
        );
      });
    },
    continueFixture,
  );
}

async function checkLockedReason(browser, root, env) {
  await withServer(
    root,
    env,
    'vault-s5-locked',
    async (server) => {
      await withTopics(browser, server, async (page) => {
        const reason = page.getByTestId('task-locked-reason');
        await reason.waitFor({ state: 'visible', timeout: 15000 });
        assert.equal(await reason.count(), 1, 'exactly one locked task shows a locked reason');
        assert.equal(norm(await reason.innerText()), UNLOCK_TEXT, 'the locked reason must be the task unlock text');
        const classes = ((await reason.getAttribute('class')) || '').split(/\s+/);
        assert.ok(classes.includes('muted'), 'the locked reason must render in muted text');
        const item = page.locator('.queue-item[data-status="locked"]').first();
        await item.waitFor({ state: 'visible', timeout: 15000 });
        assert.ok(
          (await visibleText(item)).includes('Storage vs retrieval strength, cold'),
          'the locked reason must sit in the locked task row',
        );
        assert.equal(
          await item.getByTestId('task-locked-reason').count(),
          1,
          'the locked reason must sit inside its queue item',
        );
        const lockedButton = item.getByRole('button', { name: /^Open$/ });
        assert.equal(await lockedButton.count(), 1, 'a locked task must offer an Open button');
        assert.equal(await lockedButton.isDisabled(), true, 'the locked task button must be disabled');
        const todoItem = page.locator('.queue-item').filter({ hasText: 'How you study now' }).first();
        const startButton = todoItem.getByRole('button', { name: /^Start$/ });
        assert.equal(await startButton.count(), 1, 'a todo task must offer a Start button');
        assert.equal(await startButton.isEnabled(), true, 'a todo task button must be enabled');
      });
    },
    gateFixture,
  );
}

async function checkExercisePreview(browser, root, env) {
  await withServer(
    root,
    env,
    'vault-s5-exercise',
    async (server) => {
      await withTopics(browser, server, async (page) => {
        const item = page.locator('.queue-item').filter({ hasText: 'How you study now' }).first();
        await item.waitFor({ state: 'visible', timeout: 20000 });
        const toggle = item.getByRole('button', { name: /Hints & attempts/ });
        await toggle.waitFor({ state: 'visible', timeout: 20000 });
        assert.equal(
          await page.getByRole('button', { name: /Hints & attempts/ }).count(),
          1,
          'only the exercise task shows a Hints & attempts toggle',
        );
      });
    },
    gateFixture,
  );
}

async function checkKeptTestIds(browser, root, env) {
  await withServer(
    root,
    env,
    'vault-s5-inventory',
    async (server) => {
      await withTopics(browser, server, async (page) => {
        const kept = [
          'topics-view',
          'topic-summary',
          'gate-banner',
          'milestone-path',
          'journey-progress',
          'milestone-lane-M1',
          'milestone-lane-M2',
          'milestone-lane-M3',
          'milestone-empty',
          'task-queue',
          'task-locked-reason',
          'skill-section',
          'nav-topics',
          'new-topic-btn',
          'write-unit-btn',
        ];
        for (const id of kept) {
          await page.getByTestId(id).waitFor({ state: 'visible', timeout: 20000 });
        }
        for (const id of ['nav-map', 'milestone', 'unlinked-journey']) {
          assert.equal(await page.getByTestId(id).count(), 0, 'the removed ' + id + ' testid must not render');
        }
        const summary = page.getByTestId('topic-summary');
        assert.equal(norm(await summary.locator('h2').first().innerText()), 'How learning works', 'topic-summary must show the topic title');
        const pills = (await summary.locator('.pill').allInnerTexts()).map(norm);
        assert.ok(pills.includes('Example'), 'topic-summary must show the phase pill, got ' + JSON.stringify(pills));
        assert.ok(pills.includes('lessons'), 'topic-summary must show the block pill, got ' + JSON.stringify(pills));
        assert.equal(
          norm(await summary.locator('p.muted').first().innerText()),
          TAGLINE,
          'topic-summary must show the tagline in muted text',
        );
        assert.equal(await summary.locator('.topic-swatch').count(), 1, 'topic-summary must show the topic swatch');
        const swatch = await summary.locator('.topic-swatch').first().evaluate((element) => getComputedStyle(element).backgroundColor);
        assert.notEqual(swatch, 'rgba(0, 0, 0, 0)', 'the topic swatch must carry the topic colour');
      });
    },
    gateFixture,
  );
}

async function checkSkillSectionTestIds(browser, root, env) {
  await withServer(
    root,
    env,
    'vault-s5-skills',
    async (server) => {
      const graph = readJson(path.join(server.vault, 'how-learning-works', 'graph.json'));
      await withTopics(browser, server, async (page) => {
        const section = page.getByTestId('skill-section');
        await section.waitFor({ state: 'visible', timeout: 20000 });
        assert.equal(await page.locator('[data-testid^="skill-chip-"]').count(), graph.skills.length, 'one skill chip per skill');
        for (const skill of graph.skills) {
          await page.getByTestId('skill-chip-' + skill.id).waitFor({ state: 'visible', timeout: 15000 });
        }
        const chip = page.getByTestId('skill-chip-storage-vs-retrieval-strength');
        assert.equal(await chip.getAttribute('data-state'), 'covered', 'a skill done in a lesson must be marked covered');
        const tooltip = await chip.evaluate((element) => {
          const candidates = [element].concat(Array.from(element.querySelectorAll('[title], [data-tooltip]')));
          for (const node of candidates) {
            const direct = node.getAttribute('title') || node.getAttribute('data-tooltip');
            if (direct) return direct.trim();
          }
          const descriptions = [element]
            .concat(Array.from(element.querySelectorAll('[aria-describedby]')))
            .map((node) => node.getAttribute('aria-describedby'))
            .filter(Boolean);
          if (!descriptions.length) return null;
          const parts = descriptions
            .join(' ')
            .split(/\s+/)
            .map((id) => {
              const target = document.getElementById(id);
              return target ? target.textContent || '' : '';
            })
            .filter(Boolean);
          return parts.join(' ').trim() || null;
        });
        assert.equal(tooltip, COVERED_TOOLTIP, 'a covered chip must carry the covered tooltip');

        await chip.click();
        const inspector = page.getByTestId('skill-inspector');
        await inspector.waitFor({ state: 'visible', timeout: 15000 });
        const inspectorText = norm(await inspector.innerText());
        for (const label of ['Prerequisites', 'Unlocks', 'Next step']) {
          assert.ok(inspectorText.includes(label), 'the skill inspector must show ' + label + ', got "' + inspectorText.slice(0, 400) + '"');
        }
        assert.ok(inspectorText.includes('Level'), 'the skill inspector must show a level');
        assert.ok(inspectorText.includes('of 4'), 'the skill inspector must show the level out of 4');
        const details = page.getByTestId('skill-details');
        await details.waitFor({ state: 'attached', timeout: 15000 });
        const closed = await details.evaluate((element) => ({
          tag: element.tagName,
          open: element.hasAttribute('open'),
          expanded: element.getAttribute('aria-expanded'),
        }));
        if (closed.tag === 'DETAILS') {
          assert.equal(closed.open, false, 'skill-details must be closed by default');
        } else {
          assert.notEqual(closed.expanded, 'true', 'skill-details must be closed by default');
        }
        const action = page.getByTestId('skill-action-open');
        assert.equal(await action.count(), 1, 'the inspector must show the skill-action-open next step');
        assert.equal(
          await page.getByTestId('write-skill-unit-btn').count(),
          0,
          'a skill with a linked task must not fall back to write-skill-unit-btn',
        );
        const unlinkedChip = page.getByTestId('skill-chip-s5-unlinked-skill');
        await unlinkedChip.waitFor({ state: 'visible', timeout: 15000 });
        await unlinkedChip.click();
        await page.getByTestId('write-skill-unit-btn').waitFor({ state: 'visible', timeout: 15000 });
        assert.equal(
          await page.getByTestId('skill-action-open').count(),
          0,
          'a skill with no linked task must not show skill-action-open',
        );

        const toggle = page.getByTestId('toggle-all-connections');
        await toggle.waitFor({ state: 'visible', timeout: 15000 });
        if (!(await page.getByTestId('skill-dag').isVisible())) {
          await toggle.click();
        }
        await page.getByTestId('skill-dag').waitFor({ state: 'visible', timeout: 15000 });
        const connections = norm(await page.locator('.skill-connections').first().innerText());
        assert.ok(
          connections.includes(graph.skills.length + ' skills in this graph'),
          'the connections row must count ' + graph.skills.length + ' skills, got "' + connections.slice(0, 300) + '"',
        );
        for (const skill of graph.skills) {
          await page.getByTestId('skill-node-' + skill.id).waitFor({ state: 'visible', timeout: 15000 });
        }
      });
    },
    gateFixture,
  );
}

async function checkBuildSkillMap(browser, root, env) {
  await withServer(
    root,
    env,
    'vault-s5-build-graph',
    async (server) => {
      await withTopics(browser, server, async (page) => {
        await page.getByTestId('build-skill-map').waitFor({ state: 'visible', timeout: 20000 });
        await page.getByTestId('build-skill-map-btn').waitFor({ state: 'visible', timeout: 20000 });
        assert.equal(await page.getByTestId('skill-section').count(), 0, 'no skill-section without a graph');
        assert.equal(await page.getByTestId('unlinked-graph-notice').count(), 0, 'no unlinked notice without a graph');
        await assertVerticalOrder(page, ['topic-summary', 'milestone-path', 'task-queue', 'build-skill-map']);
      });
    },
    noGraphFixture,
  );
}

async function checkUnlinkedNotice(browser, root, env) {
  await withServer(
    root,
    env,
    'vault-s5-unlinked',
    async (server) => {
      await withTopics(browser, server, async (page) => {
        await page.getByTestId('unlinked-graph-notice').waitFor({ state: 'visible', timeout: 20000 });
        await page.getByTestId('link-skills-btn').waitFor({ state: 'visible', timeout: 20000 });
        assert.equal(await page.getByTestId('skill-section').count(), 0, 'no skill-section when no task is linked');
        assert.equal(await page.getByTestId('build-skill-map').count(), 0, 'no build card when a graph exists');
        await assertVerticalOrder(page, ['topic-summary', 'milestone-path', 'task-queue', 'unlinked-graph-notice']);
      });
    },
    unlinkedFixture,
  );
}

async function checkEmptyMilestone(browser, root, env) {
  await withServer(
    root,
    env,
    'vault-w8-empty',
    async (server) => {
      await withTopics(browser, server, async (page) => {
        const lane = page.getByTestId('milestone-lane-M3');
        await lane.waitFor({ state: 'visible', timeout: 15000 });
        const empty = page.getByTestId('milestone-empty');
        await empty.waitFor({ state: 'visible', timeout: 15000 });
        assert.ok(
          (await visibleText(empty)).includes('Tasks not written yet'),
          'the empty milestone must show "Tasks not written yet"',
        );
        const muted = await empty.evaluate((el) => {
          const isMuted = (node) => /(?:^|\s)muted(?:\s|$)/.test(node.className || '');
          if (isMuted(el)) return true;
          return Array.from(el.querySelectorAll('*')).some(
            (node) => isMuted(node) && (node.textContent || '').includes('Tasks not written yet'),
          );
        });
        assert.equal(muted, true, 'the empty milestone message must be muted');
        assert.equal(
          await lane.getByRole('button', { name: /steps/i }).count(),
          0,
          'an empty milestone must not show a steps toggle',
        );
        assert.doesNotMatch(
          await visibleText(lane),
          /\d+\s*\/\s*\d+\s*tasks/,
          'an empty milestone must not show a task count',
        );
      });
    },
    progressFixture,
  );
}

async function checkPlainGateBanner(browser, root, env) {
  await withServer(
    root,
    env,
    'vault-w8-gate',
    async (server) => {
      await withTopics(browser, server, async (page) => {
        const banner = page.getByTestId('gate-banner');
        await banner.waitFor({ state: 'visible', timeout: 15000 });
        const text = await visibleText(banner);
        assert.ok(text.length > 0, 'the gate banner must not be empty');
        assert.doesNotMatch(
          text,
          /\b(?:RED|AMBER|GREEN)\b/i,
          'the gate banner must not show RED, AMBER or GREEN words, got "' + text + '"',
        );
        assert.match(text, /Interview/, 'the gate banner must name the gate goal');
        assert.match(text, /5 days/, 'the gate banner must name the gate date');
        assert.ok(
          /next/i.test(text) || /Retrieval beats rereading|Lesson 01/.test(text),
          'the gate banner must end with the next action, got "' + text + '"',
        );
      });
    },
    gateFixture,
  );
}

async function checkInspector(browser, root, env) {
  await withServer(root, env, 'vault-w8-inspector', async (server) => {
    await withTopics(browser, server, async (page) => {
      const chip = page.getByTestId('skill-chip-storage-vs-retrieval-strength');
      await chip.waitFor({ state: 'visible', timeout: 20000 });
      await chip.click();
      const inspector = page.getByTestId('skill-inspector');
      await inspector.waitFor({ state: 'visible', timeout: 15000 });
      const text = await waitForText(inspector, /Level 0 of 4/, 10000, 'plain level text');
      assert.match(text, /Level 0 of 4/, 'the inspector must read "Level 0 of 4"');
      assert.match(text, /No review scheduled/, 'an unscheduled skill must read "No review scheduled"');

      const details = page.getByTestId('skill-details');
      await details.waitFor({ state: 'attached', timeout: 15000 });
      const closed = await details.evaluate((el) => ({
        tag: el.tagName,
        open: el.hasAttribute('open'),
        expanded: el.getAttribute('aria-expanded'),
      }));
      if (closed.tag === 'DETAILS') {
        assert.equal(closed.open, false, 'skill-details must be closed by default');
      } else {
        assert.notEqual(closed.expanded, 'true', 'skill-details must be closed by default');
      }
      const before = await inspector.evaluate((el) => el.innerText || '');
      assert.doesNotMatch(before, /Estimate/i, 'Estimate must be hidden behind Details by default');
      assert.doesNotMatch(before, /Stability/i, 'Stability must be hidden behind Details by default');
      assert.doesNotMatch(before, /\bmet\b|\bmissed\b/, 'met/missed counts must be hidden behind Details by default');

      const summary = details.locator('summary');
      if (await summary.count()) {
        await summary.first().click();
      } else {
        const inner = details.locator('button');
        if (await inner.count()) {
          await inner.first().click();
        } else {
          await details.click();
        }
      }
      await waitUntil(
        async () => /Estimate/i.test(await inspector.evaluate((el) => el.innerText || '')),
        10000,
        100,
        'Details to reveal Estimate',
      );
      const after = await inspector.evaluate((el) => el.innerText || '');
      assert.match(after, /Estimate\s*\d+%/, 'Details must reveal Estimate');
      assert.match(after, /Stability\s*\d+/, 'Details must reveal Stability');
      assert.match(after, /\bmet\b/, 'Details must reveal the met count');
      assert.match(after, /\bmissed\b/, 'Details must reveal the missed count');
    });
  });
}

async function checkDagLabels(browser, root, env) {
  await withServer(
    root,
    env,
    'vault-w8-dag',
    async (server) => {
      await withTopics(browser, server, async (page) => {
        const graph = readJson(path.join(server.vault, 'how-learning-works', 'graph.json'));
        const dag = page.getByTestId('skill-dag');
        if ((await dag.count()) === 0) {
          await page.getByTestId('toggle-all-connections').click();
        }
        await dag.waitFor({ state: 'visible', timeout: 15000 });
        for (const skill of graph.skills) {
          const node = page.getByTestId('skill-node-' + skill.id);
          await node.waitFor({ state: 'visible', timeout: 15000 });
          const measured = await node.evaluate((el, expected) => {
            const texts = Array.from(el.querySelectorAll('text'));
            const titleEl = el.querySelector('.dag-node-title') || texts[0];
            const badgeEl =
              texts.find((text) => /^(Covered|Due|Ready|Locked|Skipped|L[0-4])$/.test((text.textContent || '').trim())) ||
              texts.find((text) => text.getAttribute('text-anchor') === 'end') ||
              texts[texts.length - 1];
            const titleRect = titleEl.getBoundingClientRect();
            const badgeRect = badgeEl.getBoundingClientRect();
            const attrs = [el.getAttribute('title')].concat(
              Array.from(el.querySelectorAll('[title]')).map((child) => child.getAttribute('title')),
            );
            const style = window.getComputedStyle(titleEl);
            const bboxWidth = typeof titleEl.getBBox === 'function' ? titleEl.getBBox().width : 0;
            return {
              title: (titleEl.textContent || '').trim(),
              titleRight: titleRect.right,
              badgeLeft: badgeRect.left,
              overlaps:
                titleRect.right > badgeRect.left &&
                titleRect.left < badgeRect.right &&
                titleRect.bottom > badgeRect.top &&
                titleRect.top < badgeRect.bottom,
              fullTitle: attrs.includes(expected),
              clipped:
                style.textOverflow === 'ellipsis' &&
                (titleEl.scrollWidth > titleEl.clientWidth || titleEl.scrollWidth > bboxWidth),
            };
          }, skill.name);
          assert.ok(
            /…$|\.\.\.$/.test(measured.title) || measured.clipped,
            'the DAG title for ' + skill.id + ' must truncate with an ellipsis, got "' + measured.title + '"',
          );
          assert.equal(
            measured.overlaps,
            false,
            'the DAG title for ' + skill.id + ' must not overlap its badge; title right ' +
              measured.titleRight + ' px, badge left ' + measured.badgeLeft + ' px',
          );
          assert.equal(
            measured.fullTitle,
            true,
            'the full DAG title must be in a title attribute for ' + skill.id,
          );
        }
      });
    },
    longGraphFixture,
  );
}

async function checkCoveredTooltip(browser, root, env) {
  await withServer(
    root,
    env,
    'vault-w8-covered',
    async (server) => {
      await withTopics(browser, server, async (page) => {
        const chips = page.locator('[data-testid^="skill-chip-"][data-state="covered"]');
        await waitUntil(async () => (await chips.count()) > 0, 20000, 100, 'covered skill chips');
        const count = await chips.count();
        for (let index = 0; index < count; index += 1) {
          const chip = chips.nth(index);
          const tooltip = await chip.evaluate((el) => {
            const candidates = [el].concat(Array.from(el.querySelectorAll('[title], [data-tooltip]')));
            for (const node of candidates) {
              const direct = node.getAttribute('title') || node.getAttribute('data-tooltip');
              if (direct) return direct.trim();
            }
            const descriptions = [el]
              .concat(Array.from(el.querySelectorAll('[aria-describedby]')))
              .map((node) => node.getAttribute('aria-describedby'))
              .filter(Boolean);
            if (!descriptions.length) return null;
            const parts = descriptions
              .join(' ')
              .split(/\s+/)
              .map((id) => {
                const target = document.getElementById(id);
                return target ? target.textContent || '' : '';
              })
              .filter(Boolean);
            return parts.join(' ').trim() || null;
          });
          const label = await chip.getAttribute('data-testid');
          assert.equal(
            tooltip,
            'Done in a lesson, not yet checked from memory.',
            'covered chip ' + label + ' must carry the covered tooltip',
          );
        }
      });
    },
    coveredFixture,
  );
}

async function checkTaskRows(browser, root, env) {
  await withServer(root, env, 'vault-topics-w9-rows', async (server) => {
    await withTopics(browser, server, async (page) => {
        const view = page.getByTestId('topics-view');
        const text = await view.innerText();
        assert.ok(text.includes('Retrieval beats rereading'), 'the lesson task row is on the page');
        assert.ok(!text.includes('how-learning-works/units/hlw-lesson-01.json'), 'task rows do not show the unit file path');
        assert.ok(!/\b[\w.-]+\/units\/[\w./-]+\.json\b/.test(text), 'task rows show no units file path');
        assert.ok(!/\.json\b/.test(text), 'task rows show no .json path');
        assert.ok(/\blesson\b/.test(text), 'the task row still shows its kind');
        assert.ok(text.includes('15 min'), 'the task row still shows its duration');
        const meta = await page.evaluate(() => {
          const viewEl = document.querySelector('[data-testid="topics-view"]');
          if (!viewEl) return null;
          const elements = Array.from(viewEl.querySelectorAll('*'));
          const match = elements
            .filter((node) => {
              const value = (node.textContent || '').replace(/\s+/g, ' ').trim();
              return /\blesson\b/.test(value) && value.includes('15 min');
            })
            .pop();
          return match ? (match.textContent || '').replace(/\s+/g, ' ').trim() : null;
        });
        assert.ok(meta, 'found the kind and duration line of the lesson task');
        assert.ok(!meta.includes('.json'), 'the kind and duration line carries no file path');
    });
  }, w9Fixture);
}

async function checkTaskRowLockedReason(browser, root, env) {
  await withServer(root, env, 'vault-topics-w9-locked', async (server) => {
    await withTopics(browser, server, async (page) => {
        const reason = page.getByTestId('task-locked-reason');
        assert.equal(await reason.count(), 1, 'exactly the locked task shows a locked reason');
        assert.equal((await reason.innerText()).trim(), UNLOCK_TEXT, 'the locked reason is the task unlock text');
        const info = await page.evaluate((data) => {
          const viewEl = document.querySelector('[data-testid="topics-view"]');
          const reasonEl = document.querySelector('[data-testid="task-locked-reason"]');
          if (!viewEl || !reasonEl) return null;
          const norm = (value) => (value || '').replace(/\s+/g, ' ').trim();
          let row = reasonEl;
          while (row && !norm(row.textContent).includes(data.title)) row = row.parentElement;
          if (!row) return null;
          const inRow = Array.from(row.querySelectorAll('*'));
          const reasonIndex = inRow.indexOf(reasonEl);
          let titleIndex = -1;
          inRow.forEach((node, index) => {
            if (norm(node.textContent).includes(data.title)) titleIndex = index;
          });
          const sample = viewEl.querySelector('.muted');
          return {
            hasTitle: norm(row.textContent).includes(data.title),
            titleBeforeReason: titleIndex !== -1 && titleIndex < reasonIndex,
            classes: String(reasonEl.className || '').split(/\s+/),
            color: getComputedStyle(reasonEl).color,
            sampleColor: sample ? getComputedStyle(sample).color : null,
          };
        }, { title: 'Storage vs retrieval strength, cold' });
        assert.ok(info, 'the locked reason sits in the locked task row');
        assert.ok(info.hasTitle, 'the locked task title is in the same row as its reason');
        assert.ok(info.titleBeforeReason, 'the locked reason sits under its title');
        assert.ok(
          info.classes.includes('muted') || (info.sampleColor !== null && info.color === info.sampleColor),
          'the locked reason renders in muted text',
        );
    });
  }, w9Fixture);
}

async function checkGateDotAndSentence(browser, root, env) {
  await withServer(root, env, 'vault-topics-w9-gate', async (server) => {
    await withTopics(browser, server, async (page) => {
        const view = page.getByTestId('topics-view');
        const text = await view.innerText();
        assert.ok(text.includes(GATE_SENTENCE), 'the gate goal sentence is shown');
        assert.ok(!/\b(RED|AMBER|GREEN)\b/.test(text), 'the gate shows no RED/AMBER/GREEN words');
        const dot = await page.evaluate((sentence) => {
          const viewEl = document.querySelector('[data-testid="topics-view"]');
          if (!viewEl) return { found: false, dot: false };
          const elements = Array.from(viewEl.querySelectorAll('*'));
          const labels = elements.filter((node) =>
            (node.textContent || '').replace(/\s+/g, ' ').trim().includes(sentence),
          );
          const target = labels[labels.length - 1];
          if (!target) return { found: false, dot: false };
          const labelRect = target.getBoundingClientRect();
          const found = elements.some((node) => {
            if (node === target) return false;
            if (node.classList.contains('topic-swatch')) return false;
            if ((node.textContent || '').trim() !== '') return false;
            const rect = node.getBoundingClientRect();
            if (rect.width <= 0 || rect.height <= 0 || rect.width > 24 || rect.height > 24) return false;
            const background = getComputedStyle(node).backgroundColor;
            if (!background || background === 'transparent' || background === 'rgba(0, 0, 0, 0)') return false;
            const labelMiddle = labelRect.top + labelRect.height / 2;
            const dotMiddle = rect.top + rect.height / 2;
            return Math.abs(labelMiddle - dotMiddle) <= 10;
          });
          return { found: true, dot: found };
        }, GATE_SENTENCE);
        assert.ok(dot.found, 'the gate sentence is rendered');
        assert.ok(dot.dot, 'a coloured dot sits on the same line as the gate goal sentence');
    });
  }, w9Fixture);
}

const TESTS = [
  ['skill-map: empty milestone message', checkEmptyMilestone],
  ['skill-map: plain gate banner', checkPlainGateBanner],
  ['skill-map: inspector level, review date and Details', checkInspector],
  ['skill-map: DAG titles truncate before the badge', checkDagLabels],
  ['skill-map: covered chip tooltip', checkCoveredTooltip],
  ['topics: task rows hide file paths', checkTaskRows],
  ['topics: locked reason under its title', checkTaskRowLockedReason],
  ['topics: gate dot and goal sentence', checkGateDotAndSentence],
  ['S5.1 one Topics tab and no nav-map', checkNavigation],
  ['S5.2 heading, subtitle and header buttons', checkHeader],
  ['S5.2 empty topics card', checkEmptyTopics],
  ['S5.3 five sections in order with a gate and one progress bar', checkSectionOrder],
  ['S5.3 journey progress with milestones', checkProgressWithMilestones],
  ['S5.3 journey progress without milestones', checkProgressWithoutMilestones],
  ['S5.3 Continue opens its own milestone task', checkContinue],
  ['S5.3 locked task reason and disabled Open', checkLockedReason],
  ['S5.3 exercise task shows Hints & attempts', checkExercisePreview],
  ['S5.5 kept testids on the merged page', checkKeptTestIds],
  ['S5.5 skill section testids and inspector', checkSkillSectionTestIds],
  ['S5.5 build-skill-map when graph is missing', checkBuildSkillMap],
  ['S5.5 unlinked-graph-notice when the graph has no linked tasks', checkUnlinkedNotice],
];

async function main() {
  const root = fs.mkdtempSync(path.join(os.tmpdir(), 'edu4self-topics-'));
  let browser = null;
  let env = null;
  let setupError = null;
  try {
    const fake = writeFakeClaude(path.join(root, 'bin'));
    env = buildEnv(root, fake);
    const playwright = await loadPlaywright();
    const chromium = chromiumOf(playwright);
    if (!chromium) throw new Error('the loaded playwright module exposes no chromium launcher');
    const executablePath = findChromium();
    console.log('chromium: ' + executablePath);
    browser = await chromium.launch({
      headless: true,
      executablePath,
      args: ['--no-sandbox', '--disable-dev-shm-usage'],
    });
  } catch (error) {
    setupError = error;
  }

  let passed = 0;
  if (setupError) {
    for (const [name] of TESTS) console.log('FAIL ' + name + ': harness: ' + reasonOf(setupError));
  } else {
    for (const [name, run] of TESTS) {
      try {
        await run(browser, root, env);
        passed += 1;
        console.log('PASS ' + name);
      } catch (error) {
        console.log('FAIL ' + name + ': ' + reasonOf(error));
      }
    }
    await browser.close().catch(() => {});
    browser = null;
  }
  if (browser) await browser.close().catch(() => {});
  fs.rmSync(root, { recursive: true, force: true });
  console.log(passed + '/' + TESTS.length + ' PASS');
  if (passed !== TESTS.length) process.exitCode = 1;
}

await main();
