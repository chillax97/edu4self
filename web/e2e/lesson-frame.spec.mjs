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
const STUB_DELAY = 300;
const LESSON_TITLE = 'Retrieval beats rereading';
const TOPIC_NAME = 'How learning works';
const EFFORT = '15 min · 3 exercises';
const TALL_HEIGHT = 2600;
const GRAPH_NAMES = ['Alpha Node', 'Beta Node', 'Gamma Node'];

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

function base(port) {
  return 'http://127.0.0.1:' + port + '/';
}

function reasonOf(error) {
  const message = error && error.message ? error.message : String(error);
  return message.replace(/\s+/g, ' ').slice(0, 2000);
}

const FAKE_SOURCE = `
import { writeSync } from "node:fs";
const args = process.argv.slice(2);
const out = (value) => { writeSync(1, JSON.stringify(value) + "\\n"); process.exit(0); };
if (args.includes("--help") || args.includes("-h")) { writeSync(1, "Usage: claude [options]\\n"); process.exit(0); }
if (args.includes("--version")) { writeSync(1, "fake-claude 1.0.0\\n"); process.exit(0); }
if (args[0] === "auth" && args[1] === "status") { out({ loggedIn: true }); }
const envelope = (structured_output) => ({ type: "result", subtype: "success", is_error: false, session_id: "e2e", structured_output });
const item = (n, ids, value) => {
  const points = {};
  for (const id of ids) points[id] = value;
  return { n: n, points: points, errors: [], unsure: false };
};
setTimeout(() => out(envelope({
  title: "Checked against the answer key",
  detail: "Every required point was checked.",
  questions: [item(1, ["1a"], true), item(2, ["2a"], true), item(3, ["3a"], true)],
  follow_up: null
})), ${STUB_DELAY});
`;

function writeFakeClaude(dir) {
  fs.mkdirSync(dir, { recursive: true });
  const script = path.join(dir, 'fake-claude.mjs');
  const wrapper = path.join(dir, 'fake-claude.py');
  fs.writeFileSync(script, FAKE_SOURCE);
  fs.writeFileSync(wrapper, 'import subprocess, sys\nsys.exit(subprocess.call([' + JSON.stringify(process.execPath) + ', ' + JSON.stringify(script) + '] + sys.argv[1:]))\n');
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
  const roots = [
    path.join(REPO, 'web', 'node_modules'),
    path.join(REPO, 'node_modules'),
    process.env.PLAYWRIGHT_NODE_MODULES,
  ].filter(Boolean);
  for (const root of roots) {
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
  const prefix = process.env.PLAYWRIGHT_INSTALL_DIR || path.join(os.tmpdir(), 'edu4self-e2e-playwright');
  const installed = path.join(prefix, 'node_modules', 'playwright-core', 'index.js');
  if (!fs.existsSync(installed)) {
    const npm = whichSync('npm');
    if (npm) {
      console.log('installing playwright-core into ' + prefix);
      const result = spawnSync(
        npm,
        ['install', '--prefix', prefix, '--no-save', '--no-audit', '--no-fund', 'playwright-core'],
        { encoding: 'utf8', timeout: 180000 },
      );
      if (result.status !== 0) {
        errors.push('npm install playwright-core: ' + (result.stderr || result.stdout || 'failed'));
      }
    }
  }
  if (fs.existsSync(installed)) {
    try {
      return await import(pathToFileURL(installed).href);
    } catch (error) {
      errors.push(installed + ': ' + error.message);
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
    } else if (entry.isFile() && /^(Chromium|chrome|headless_shell)$/.test(entry.name)) {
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
  const system = [
    '/Applications/Google Chrome.app/Contents/MacOS/Google Chrome',
    '/Applications/Chromium.app/Contents/MacOS/Chromium',
  ];
  for (const candidate of system) {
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
  const result = spawnSync(PYTHON, ['edu4self', 'init', vault, '--name', 'Kim', '--port', String(port)], {
    cwd: REPO,
    env,
    encoding: 'utf8',
  });
  if (result.status !== 0) {
    throw new Error('edu4self init failed: ' + (result.stderr || result.stdout));
  }
}

function prepareVault(vault) {
  const statePath = path.join(vault, '_system', 'state.json');
  const state = JSON.parse(fs.readFileSync(statePath, 'utf8'));
  const topic = (state.topics || [])[0];
  assert.ok(topic, 'the example vault must hold one topic');
  const lesson = (topic.queue || []).find((task) => task.id === 'hlw-lesson-01');
  assert.ok(lesson, 'the example vault must hold hlw-lesson-01');
  delete lesson.unit;
  fs.writeFileSync(statePath, JSON.stringify(state, null, 1));

  const graphPath = path.join(vault, 'how-learning-works', 'graph.json');
  const graph = JSON.parse(fs.readFileSync(graphPath, 'utf8'));
  graph.skills = [
    { id: 'alpha-node', name: 'Alpha Node', region: 'A', can: 'Explain the alpha idea.', requires: [] },
    { id: 'beta-node', name: 'Beta Node', region: 'A', can: 'Explain the beta idea.', requires: ['alpha-node'] },
    { id: 'gamma-node', name: 'Gamma Node', region: 'B', can: 'Explain the gamma idea.', requires: [] },
  ];
  fs.writeFileSync(graphPath, JSON.stringify(graph, null, 1));

  const keyPath = path.join(vault, '_system', 'keys', 'how-learning-works', 'hlw-lesson-01.md');
  const key = fs
    .readFileSync(keyPath, 'utf8')
    .replace('Skill: storage-vs-retrieval-strength', 'Skill: alpha-node')
    .replace('Skill: rereading-familiarity', 'Skill: beta-node')
    .replace('Skill: plan-retrieval-practice', 'Skill: gamma-node');
  fs.writeFileSync(keyPath, key);

  const lessonPath = path.join(vault, 'how-learning-works', 'lessons', '0001-retrieval-beats-rereading.html');
  const html = fs.readFileSync(lessonPath, 'utf8');
  fs.writeFileSync(
    lessonPath,
    html.replace('</body>', '<div data-w13-tall style="height:' + TALL_HEIGHT + 'px"></div>\n</body>'),
  );

  return graph;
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
      if (response.ok) return { child, port, url, output: () => stderr || stdout };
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

async function openLegacy(page) {
  const frame = page.getByTestId('legacy-iframe');
  try {
    await frame.waitFor({ state: 'visible', timeout: 6000 });
    return;
  } catch {
    void 0;
  }
  const rail = page.getByTestId('rail-unit');
  if (await rail.count()) {
    await rail.click().catch(() => {});
  }
  try {
    await frame.waitFor({ state: 'visible', timeout: 6000 });
    return;
  } catch {
    void 0;
  }
  await openFirstTask(page);
  await frame.waitFor({ state: 'visible', timeout: 20000 });
}

async function withPage(browser, server, fn) {
  const context = await browser.newContext({ viewport: VIEWPORT });
  try {
    const page = await context.newPage();
    await page.goto(server.url, { waitUntil: 'load' });
    await delay(1000);
    await openLegacy(page);
    return await fn(page);
  } finally {
    await context.close().catch(() => {});
  }
}

async function check1Height(browser, server) {
  await withPage(browser, server, async (page) => {
    const iframe = page.getByTestId('legacy-iframe');
    const frame = await (await iframe.elementHandle()).contentFrame();
    assert.ok(frame, 'the legacy iframe must expose a content frame');
    await waitUntil(async () => {
      const content = await frame.evaluate(() => document.documentElement.scrollHeight);
      const height = await iframe.evaluate((el) => el.getBoundingClientRect().height);
      return content >= TALL_HEIGHT && Math.abs(height - content) <= 8;
    }, 10000, 100, 'the iframe to grow to its content height');
    const contentHeight = await frame.evaluate(() => document.documentElement.scrollHeight);
    const frameHeight = await iframe.evaluate((el) => el.getBoundingClientRect().height);
    assert.ok(contentHeight >= TALL_HEIGHT, 'the lesson content must be tall; got ' + contentHeight);
    assert.ok(
      Math.abs(frameHeight - contentHeight) <= 8,
      'legacy-iframe must grow to its content height; iframe ' + frameHeight + ' px, content ' + contentHeight + ' px',
    );
    assert.ok(frameHeight > VIEWPORT.height * 0.8 + 200, 'the iframe must not stay at the 80vh fallback; got ' + frameHeight + ' px');
    const inner = await frame.evaluate(() => ({
      client: document.documentElement.clientHeight,
      scroll: document.documentElement.scrollHeight,
    }));
    assert.ok(inner.scroll - inner.client <= 8, 'the lesson must not scroll inside its own frame; ' + JSON.stringify(inner));
    const pageScroll = await page.evaluate(() => ({
      scroll: document.documentElement.scrollHeight,
      inner: window.innerHeight,
    }));
    assert.ok(pageScroll.scroll > pageScroll.inner, 'the page itself must scroll once; ' + JSON.stringify(pageScroll));

    await frame.evaluate(() => {
      const block = document.createElement('div');
      block.style.height = '700px';
      block.setAttribute('data-w13-grown', '1');
      document.body.appendChild(block);
    });
    await waitUntil(async () => {
      const content = await frame.evaluate(() => document.documentElement.scrollHeight);
      const height = await iframe.evaluate((el) => el.getBoundingClientRect().height);
      return content >= TALL_HEIGHT + 700 && Math.abs(height - content) <= 8;
    }, 8000, 100, 'the iframe to follow a content resize');
  });
}

async function check2OneTitle(browser, server) {
  await withPage(browser, server, async (page) => {
    const iframe = page.getByTestId('legacy-iframe');
    const frame = await (await iframe.elementHandle()).contentFrame();
    assert.ok(frame, 'the legacy iframe must expose a content frame');
    const lessonHeading = frame.locator('h1').first();
    await lessonHeading.waitFor({ state: 'visible', timeout: 15000 });
    const lessonTitle = (await lessonHeading.textContent()) || '';
    assert.equal(lessonTitle.replace(/\s+/g, ' ').trim(), LESSON_TITLE, 'the lesson h1 must be the title');

    const duplicates = await page.evaluate((title) => {
      const norm = (value) => (value || '').replace(/\s+/g, ' ').trim();
      return [...document.querySelectorAll('h1, h2, h3, h4, h5, h6')]
        .filter((el) => norm(el.textContent) === title)
        .map((el) => el.tagName);
    }, LESSON_TITLE);
    assert.equal(duplicates.length, 0, 'the app must not repeat the lesson title above the iframe; found ' + duplicates.join(', '));

    const card = await iframe.evaluate((el, title) => {
      const norm = (value) => (value || '').replace(/\s+/g, ' ').trim();
      const container = el.closest('.card');
      let header = container ? container.querySelector('.card-header') || container.firstElementChild : null;
      if (!header) {
        let node = el;
        while (node && node.parentElement && node.parentElement !== document.body) {
          const previous = node.previousElementSibling;
          if (previous && !previous.contains(el)) {
            header = previous;
            break;
          }
          node = node.parentElement;
        }
      }
      if (!header) return { error: 'no header above the iframe' };
      const titles = [...header.querySelectorAll('h1, h2, h3, h4, h5, h6')]
        .map((node) => norm(node.textContent))
        .filter((text) => text.includes(title));
      const clone = header.cloneNode(true);
      [...clone.querySelectorAll('a, button, [role="button"]')].forEach((node) => node.remove());
      return { titles, onlyText: norm(clone.textContent), headerText: norm(header.textContent) };
    }, LESSON_TITLE);
    assert.equal(card.error, undefined, card.error);
    assert.equal(card.titles.length, 0, 'the card above the iframe must not show the lesson title; found ' + card.titles.join(' | '));
    assert.match(card.onlyText, /lesson/i, 'the card must keep the kind line; text ' + JSON.stringify(card.onlyText));
    assert.ok(card.onlyText.includes(EFFORT), 'the card must keep the duration line; text ' + JSON.stringify(card.onlyText));
    assert.ok(!card.headerText.includes(LESSON_TITLE), 'the card must not show the lesson title; text ' + JSON.stringify(card.headerText));
    assert.ok(card.onlyText.length <= 60, 'the card header holds only the kind/duration line and buttons; text ' + JSON.stringify(card.onlyText));
  });
}

async function check3OpenNewTab(browser, server) {
  await withPage(browser, server, async (page) => {
    const openNewTab = page.getByText('Open in new tab', { exact: true }).first();
    await openNewTab.waitFor({ state: 'visible', timeout: 15000 });
    const label = ((await openNewTab.textContent()) || '').replace(/\s+/g, ' ').trim();
    assert.equal(label, 'Open in new tab', 'the link must read exactly "Open in new tab"');
    const old = page.getByText('Open source', { exact: true });
    assert.equal(await old.count(), 0, 'no visible "Open source" label may remain');
  });
}

async function check4Topic(browser, server) {
  await withPage(browser, server, async (page) => {
    const topic = page.getByTestId('session-topic');
    await topic.waitFor({ state: 'visible', timeout: 15000 });
    const text = ((await topic.textContent()) || '').replace(/\s+/g, ' ').trim();
    assert.equal(text, TOPIC_NAME, 'the session header must show the active topic name');
    const strip = page.getByTestId('frontier-strip');
    await strip.waitFor({ state: 'visible', timeout: 15000 });
    const before = await page.evaluate(() => {
      const topicEl = document.querySelector('[data-testid="session-topic"]');
      const stripEl = document.querySelector('[data-testid="frontier-strip"]');
      if (!topicEl || !stripEl) return null;
      return Boolean(topicEl.compareDocumentPosition(stripEl) & Node.DOCUMENT_POSITION_FOLLOWING);
    });
    assert.equal(before, true, 'session-topic must come before the path strip in the session header');
  });
}

function stripSequence(text, names) {
  const found = [];
  for (const name of names) {
    const at = text.indexOf(name);
    if (at >= 0) found.push({ name, at });
  }
  found.sort((a, b) => a.at - b.at);
  return found;
}

async function check5PathStrip(browser, server, graph) {
  await withPage(browser, server, async (page) => {
    const strip = page.getByTestId('frontier-strip');
    await strip.waitFor({ state: 'visible', timeout: 15000 });
    const text = ((await strip.innerText()) || '').replace(/\s+/g, ' ');
    const sequence = stripSequence(text, GRAPH_NAMES);
    assert.ok(sequence.length >= 2, 'the path strip must show at least two skills to join; text ' + JSON.stringify(text));
    const byName = new Map(graph.skills.map((skill) => [skill.name, skill]));
    const nameById = new Map(graph.skills.map((skill) => [skill.id, skill.name]));
    for (let index = 0; index + 1 < sequence.length; index += 1) {
      const left = sequence[index];
      const right = sequence[index + 1];
      const between = text.slice(left.at + left.name.length, right.at);
      const arrow = between.includes('→');
      const dot = between.includes('·');
      assert.ok(
        arrow !== dot,
        'expected exactly one joiner (→ or ·) between ' + left.name + ' and ' + right.name + '; got ' + JSON.stringify(between),
      );
      const required = ((byName.get(right.name) || {}).requires || []).map((id) => nameById.get(id));
      const needsLeft = required.includes(left.name);
      if (needsLeft) {
        assert.ok(arrow, right.name + ' requires ' + left.name + ', so the strip must join them with "→"; got ' + JSON.stringify(between));
      } else {
        assert.ok(!arrow, right.name + ' does not require ' + left.name + ', so the strip must separate them with "·"; got ' + JSON.stringify(between));
      }
    }
  });
}

async function scrollTo(page, px) {
  return page.evaluate((target) => {
    const documentScroller = document.scrollingElement || document.documentElement;
    documentScroller.scrollTop = target;
    if (documentScroller.scrollTop > 0) return documentScroller.scrollTop;
    const button = [...document.querySelectorAll('button')].find((node) => /Ready to answer closed-book/.test(node.textContent || ''));
    let node = button ? button.parentElement : null;
    while (node) {
      if (node.scrollHeight > node.clientHeight + 20) {
        node.scrollTop = target;
        if (node.scrollTop > 0) return node.scrollTop;
      }
      node = node.parentElement;
    }
    return 0;
  }, px);
}

async function readyRect(page) {
  return page.evaluate(() => {
    const buttons = [...document.querySelectorAll('button')].filter((node) => /Ready to answer closed-book/.test(node.textContent || ''));
    for (const button of buttons) {
      const rect = button.getBoundingClientRect();
      if (rect.height > 0) {
        return { top: rect.top, bottom: rect.bottom, height: rect.height, viewport: window.innerHeight, text: (button.textContent || '').replace(/\s+/g, ' ').trim() };
      }
    }
    return null;
  });
}

async function check6ReadySticky(browser, server) {
  await withPage(browser, server, async (page) => {
    const button = page.getByRole('button', { name: /Ready to answer closed-book/ }).first();
    await button.waitFor({ state: 'visible', timeout: 15000 });
    const text = ((await button.textContent()) || '').replace(/\s+/g, ' ').trim();
    assert.equal(text, 'Ready to answer closed-book →', 'the ready button must keep its exact label');

    for (const offset of [0, 700, 1500]) {
      const moved = await scrollTo(page, offset);
      if (offset > 0) assert.ok(moved > 0, 'the page must scroll when the lesson is read; asked for ' + offset);
      await delay(350);
      const position = await readyRect(page);
      assert.ok(position !== null, 'the ready button must stay mounted while the lesson is read');
      assert.ok(position.height > 0, 'the ready button must have a visible height');
      assert.ok(position.top >= -1, 'the ready button must stay inside the viewport; top ' + position.top + ' px at scroll ' + offset);
      assert.ok(
        position.bottom <= position.viewport + 1,
        'the ready button must not drop below the viewport; bottom ' + position.bottom + ' px, viewport ' + position.viewport + ' px',
      );
      assert.ok(
        position.bottom >= position.viewport - 200,
        'the ready button must sit at the bottom of the viewport; bottom ' + position.bottom + ' px, viewport ' + position.viewport + ' px at scroll ' + offset,
      );
    }
  });
}

const CHECKS = [
  ['W13 item 1: lesson iframe grows to its content height', check1Height],
  ['W13 item 2: one title, lesson h1 only', check2OneTitle],
  ['W13 item 3: "Open in new tab"', check3OpenNewTab],
  ['W13 item 4: session topic name before the path strip', check4Topic],
  ['W13 item 5: path strip arrow only between required skills', check5PathStrip],
  ['W13 item 6: ready button sticky at the viewport bottom', check6ReadySticky],
];

async function main() {
  const root = fs.mkdtempSync(path.join(os.tmpdir(), 'edu4self-lesson-frame-'));
  let browser = null;
  let server = null;
  let setupError = null;
  let graph = null;
  try {
    const fake = writeFakeClaude(path.join(root, 'bin'));
    const env = buildEnv(root, fake);
    const vault = path.join(root, 'vault');
    const port = await freePort();
    initVault(vault, port, env);
    graph = prepareVault(vault);
    server = await startServer(vault, port, env);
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
    for (const [name] of CHECKS) {
      console.log('FAIL ' + name + ': harness: ' + reasonOf(setupError));
    }
  } else {
    for (const [name, run] of CHECKS) {
      try {
        if (run === check5PathStrip) {
          await run(browser, server, graph);
        } else {
          await run(browser, server);
        }
        passed += 1;
        console.log('PASS ' + name);
      } catch (error) {
        console.log('FAIL ' + name + ': ' + reasonOf(error));
      }
    }
  }

  if (browser) await browser.close().catch(() => {});
  if (server) await stopServer(server);
  fs.rmSync(root, { recursive: true, force: true });
  console.log(path.join(HERE, 'lesson-frame.spec.mjs'));
  console.log(passed + '/' + CHECKS.length + ' PASS');
  if (passed !== CHECKS.length) process.exitCode = 1;
}

await main();
