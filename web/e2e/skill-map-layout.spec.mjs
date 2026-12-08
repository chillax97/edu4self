import assert from 'node:assert/strict';
import { spawn, spawnSync } from 'node:child_process';
import fs from 'node:fs';
import net from 'node:net';
import os from 'node:os';
import path from 'node:path';
import { fileURLToPath, pathToFileURL } from 'node:url';

// The harness below mirrors web/e2e/accessibility.spec.mjs. That file runs its whole
// suite on import and exports nothing, so its helpers cannot be imported here.
const HERE = path.dirname(fileURLToPath(import.meta.url));
const REPO = path.resolve(HERE, '..', '..');
const PYTHON = process.env.PYTHON || 'python3';
const VIEWPORT = { width: 1280, height: 900 };
const PAGE_WIDTH_VIEWPORT = { width: 1440, height: 1000 };
const ONE_COLUMN_VIEWPORT = { width: 800, height: 900 };
const EXAMPLE_TOPIC = 'how-learning-works';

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
  return message.replace(/\s+/g, ' ').slice(0, 700);
}

function buildEnv(root) {
  return {
    ...process.env,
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
  const result = spawnSync(PYTHON, ['edu4self', 'init', vault, '--port', String(port)], {
    cwd: REPO,
    env,
    encoding: 'utf8',
  });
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

async function withPage(browser, server, options, fn) {
  const context = await browser.newContext(options);
  try {
    const page = await context.newPage();
    await page.goto(server.url, { waitUntil: 'load' });
    await delay(1000);
    return await fn(page, context);
  } finally {
    await context.close().catch(() => {});
  }
}

// ---------------------------------------------------------- graph fixtures

// docs/PROTOCOL.md section 3: <topic>/graph.json holds regions and skills, each
// skill with an id, name, region, "can" and the ids it requires.
function graphDoc(skills) {
  return {
    schema: 1,
    topic: EXAMPLE_TOPIC,
    version: 1,
    regions: [{ code: 'A', name: 'Test skills' }],
    skills,
    changes: [{ version: 1, date: '2026-01-01', why: 'Fixture for the graph size e2e test.' }],
  };
}

// Ten skills, none with prerequisites: ten nodes in the top layer, laid out
// in one row (10 * 220 + 9 * 28 + 2 * 24 = 2500 px before the viewport is
// considered), so the graph is wider than any card at 1280 px.
function wideGraph() {
  const skills = [];
  for (let index = 1; index <= 10; index += 1) {
    const number = String(index).padStart(2, '0');
    skills.push({
      id: 'wide-skill-' + number,
      name: 'Wide skill ' + index,
      region: 'A',
      can: 'Do wide skill ' + index + '.',
      requires: [],
    });
  }
  return graphDoc(skills);
}

// Three skills in a single dependency chain: one column (220 + 2 * 24 = 268 px
// wide), so the graph is clearly narrower than its card.
function narrowGraph() {
  return graphDoc([
    {
      id: 'narrow-skill-01',
      name: 'Narrow skill 1',
      region: 'A',
      can: 'Do narrow skill 1.',
      requires: [],
    },
    {
      id: 'narrow-skill-02',
      name: 'Narrow skill 2',
      region: 'A',
      can: 'Do narrow skill 2.',
      requires: ['narrow-skill-01'],
    },
    {
      id: 'narrow-skill-03',
      name: 'Narrow skill 3',
      region: 'A',
      can: 'Do narrow skill 3.',
      requires: ['narrow-skill-02'],
    },
  ]);
}

function writeTopicGraph(vault, graph) {
  const graphPath = path.join(vault, EXAMPLE_TOPIC, 'graph.json');
  fs.writeFileSync(graphPath, JSON.stringify(graph, null, 1) + '\n');

  // The Skill Map draws the graph only once a task names one of its skills.
  // Point the example lesson's key sections at the fixture skills.
  const keyPath = path.join(vault, '_system', 'keys', EXAMPLE_TOPIC, 'hlw-lesson-01.md');
  const skillIds = graph.skills.map((skill) => skill.id);
  let section = 0;
  const key = fs.readFileSync(keyPath, 'utf8').replace(/^Skill:.*$/gm, () => {
    const id = skillIds[section % skillIds.length];
    section += 1;
    return 'Skill: ' + id;
  });
  fs.writeFileSync(keyPath, key);
}

async function withGraphVault(root, env, name, graph, fn) {
  const vault = path.join(root, name);
  const port = await freePort();
  initVault(vault, port, env);
  writeTopicGraph(vault, graph);
  const server = await startServer(vault, port, env);
  try {
    return await fn({ vault, port, url: base(port) });
  } finally {
    await stopServer(server);
  }
}

// ------------------------------------------------------------- page checks

async function openSkillGraph(page, expectedNodes) {
  await page.getByTestId('nav-topics').waitFor({ state: 'visible', timeout: 20000 });
  await page.getByTestId('nav-topics').click();
  await waitUntil(async () => {
    const dag = page.getByTestId('skill-dag');
    if ((await dag.count()) > 0 && (await dag.first().isVisible())) return true;
    const toggle = page.getByTestId('toggle-all-connections');
    if ((await toggle.count()) > 0 && (await toggle.first().isVisible())) return true;
    const notice = page.getByTestId('unlinked-graph-notice');
    if ((await notice.count()) > 0 && (await notice.first().isVisible())) return true;
    return false;
  }, 20000, 100, 'the Skill Map graph or its connections toggle');

  const notice = page.getByTestId('unlinked-graph-notice');
  if ((await notice.count()) > 0 && (await notice.first().isVisible())) {
    throw new Error('the Skill Map reports the fixture topic as unlinked (unlinked-graph-notice)');
  }

  const dag = page.getByTestId('skill-dag');
  if ((await dag.count()) === 0 || !(await dag.first().isVisible())) {
    const toggle = page.getByTestId('toggle-all-connections');
    assert.ok(
      (await toggle.count()) > 0,
      'the Skill Map must offer toggle-all-connections while the graph is hidden',
    );
    await toggle.first().click();
  }
  await page.getByTestId('skill-dag').first().waitFor({ state: 'visible', timeout: 20000 });
  await waitUntil(
    async () => (await page.locator('.dag-node-title').count()) >= expectedNodes,
    20000,
    100,
    expectedNodes + ' .dag-node-title elements',
  );
  await page.evaluate(() =>
    document.fonts && document.fonts.ready ? document.fonts.ready.then(() => true) : true,
  );
  await delay(300);
}

// Rule 1: node title text renders at least 13 px tall, whatever the number of
// skills. Measured with getBoundingClientRect() on each .dag-node-title.
async function checkNodeTitleHeight(page, label) {
  const heights = await page.locator('.dag-node-title').evaluateAll((elements) =>
    elements
      .map((element) => {
        const rect = element.getBoundingClientRect();
        const style = window.getComputedStyle(element);
        const shown =
          rect.width > 0 &&
          rect.height > 0 &&
          style.display !== 'none' &&
          style.visibility !== 'hidden';
        return shown ? rect.height : null;
      })
      .filter((height) => height !== null),
  );
  assert.ok(heights.length > 0, label + ': expected at least one visible .dag-node-title');
  const smallest = Math.min(...heights);
  assert.ok(
    smallest >= 13,
    label +
      ': every .dag-node-title must render at least 13 px tall, smallest was ' +
      smallest.toFixed(2) +
      ' px (heights ' +
      heights.map((height) => height.toFixed(2)).join(', ') +
      ' px)',
  );
}

// Rule 2: when the graph is wider than .skill-map-canvas, the container scrolls
// sideways (scrollWidth > clientWidth) and the page itself does not scroll
// sideways.
async function checkSidewaysScroll(page, label) {
  const metrics = await page.evaluate(() => {
    const canvas = document.querySelector('.skill-map-canvas');
    const dag = document.querySelector('[data-testid="skill-dag"]');
    const scroller = document.scrollingElement || document.documentElement;
    if (canvas === null) return null;
    return {
      canvasScrollWidth: canvas.scrollWidth,
      canvasClientWidth: canvas.clientWidth,
      canvasOverflowX: window.getComputedStyle(canvas).overflowX,
      dagWidth: dag === null ? null : dag.getBoundingClientRect().width,
      pageScrollWidth: scroller.scrollWidth,
      pageClientWidth: scroller.clientWidth,
    };
  });
  assert.ok(metrics !== null, label + ': expected a .skill-map-canvas element');
  assert.ok(
    metrics.canvasScrollWidth > metrics.canvasClientWidth,
    label +
      ': .skill-map-canvas must scroll sideways for a wide graph, got scrollWidth ' +
      metrics.canvasScrollWidth +
      ' px and clientWidth ' +
      metrics.canvasClientWidth +
      ' px',
  );
  if (metrics.dagWidth !== null) {
    assert.ok(
      metrics.dagWidth > metrics.canvasClientWidth,
      label +
        ': the graph must be drawn at its full size, not shrunk, got graph width ' +
        metrics.dagWidth +
        ' px in a ' +
        metrics.canvasClientWidth +
        ' px container',
    );
  }
  assert.ok(
    metrics.pageScrollWidth <= metrics.pageClientWidth + 1,
    label +
      ': the page itself must not scroll sideways, got page scrollWidth ' +
      metrics.pageScrollWidth +
      ' px and clientWidth ' +
      metrics.pageClientWidth +
      ' px',
  );
}

// Rule 3: when the graph is narrower than .skill-map-canvas, it is centered
// horizontally: the left and right gaps differ by at most 2 px.
async function checkCentered(page, label) {
  const metrics = await page.evaluate(() => {
    const canvas = document.querySelector('.skill-map-canvas');
    const dag = document.querySelector('[data-testid="skill-dag"]');
    if (canvas === null || dag === null) return null;
    const canvasRect = canvas.getBoundingClientRect();
    const dagRect = dag.getBoundingClientRect();
    const style = window.getComputedStyle(canvas);
    const px = (value) => {
      const number = parseFloat(value);
      return Number.isFinite(number) ? number : 0;
    };
    const contentLeft = canvasRect.left + px(style.borderLeftWidth) + px(style.paddingLeft);
    const contentRight = canvasRect.right - px(style.borderRightWidth) - px(style.paddingRight);
    return {
      leftGap: dagRect.left - contentLeft,
      rightGap: contentRight - dagRect.right,
      dagWidth: dagRect.width,
      contentWidth: contentRight - contentLeft,
    };
  });
  assert.ok(metrics !== null, label + ': expected .skill-map-canvas and [data-testid="skill-dag"]');
  assert.ok(
    metrics.dagWidth < metrics.contentWidth - 0.5,
    label +
      ': the narrow graph must be narrower than its container, got graph width ' +
      metrics.dagWidth.toFixed(2) +
      ' px and content width ' +
      metrics.contentWidth.toFixed(2) +
      ' px',
  );
  assert.ok(
    metrics.leftGap >= -0.5 && metrics.rightGap >= -0.5,
    label +
      ': the graph must not overflow its container, got left gap ' +
      metrics.leftGap.toFixed(2) +
      ' px and right gap ' +
      metrics.rightGap.toFixed(2) +
      ' px',
  );
  assert.ok(
    Math.abs(metrics.leftGap - metrics.rightGap) <= 2,
    label +
      ': the graph must be centered horizontally, got left gap ' +
      metrics.leftGap.toFixed(2) +
      ' px and right gap ' +
      metrics.rightGap.toFixed(2) +
      ' px',
  );
}

// Rule 4: the connections block (toggle, count, canvas) sits below the
// two-column area and spans the full width of the Skill Map tab: its left edge
// lines up with the milestone path's left edge and its right edge with the
// skill inspector's right edge, within 2 px, at 1440x1000.
async function checkConnectionsSpan(page, label) {
  const metrics = await page.evaluate(() => {
    const milestone = document.querySelector('[data-testid="milestone-path"]');
    const connections = document.querySelector('.skill-connections');
    const inspector = document.querySelector('[data-testid="skill-inspector"]');
    if (milestone === null || connections === null || inspector === null) return null;
    const box = (element) => {
      const rect = element.getBoundingClientRect();
      return { left: rect.left, right: rect.right, width: rect.width, height: rect.height };
    };
    return {
      milestone: box(milestone),
      connections: box(connections),
      inspector: box(inspector),
    };
  });
  assert.ok(
    metrics !== null,
    label + ': expected .skill-connections, [data-testid="milestone-path"] and [data-testid="skill-inspector"]',
  );
  assert.ok(
    metrics.milestone.width > 0 && metrics.inspector.width > 0 && metrics.connections.width > 0,
    label + ': the milestone path, connections block and skill inspector must all be laid out',
  );
  const leftDelta = metrics.connections.left - metrics.milestone.left;
  const rightDelta = metrics.connections.right - metrics.inspector.right;
  assert.ok(
    Math.abs(leftDelta) <= 2,
    label +
      ': .skill-connections must line up with the milestone path on the left, got left edges ' +
      metrics.connections.left.toFixed(2) +
      ' px and ' +
      metrics.milestone.left.toFixed(2) +
      ' px (delta ' +
      leftDelta.toFixed(2) +
      ' px)',
  );
  assert.ok(
    Math.abs(rightDelta) <= 2,
    label +
      ': .skill-connections must line up with the skill inspector on the right, got right edges ' +
      metrics.connections.right.toFixed(2) +
      ' px and ' +
      metrics.inspector.right.toFixed(2) +
      ' px (delta ' +
      rightDelta.toFixed(2) +
      ' px)',
  );
}

async function inspectorState(page) {
  return page.evaluate(() => {
    const element = document.querySelector('[data-testid="skill-inspector"]');
    if (element === null) return null;
    const rect = element.getBoundingClientRect();
    return {
      top: rect.top,
      bottom: rect.bottom,
      height: window.innerHeight,
      text: element.innerText || element.textContent || '',
    };
  });
}

// Rule 5: clicking or pressing Enter on a graph node selects that skill and
// scrolls the skill inspector into view (its top lands inside the viewport).
// Clicking a skill chip above does not scroll the page.
async function checkNodeSelectionReveal(page, label) {
  const nodes = page.locator('[data-testid^="skill-node-"]');
  const nodeCount = await nodes.count();
  assert.ok(nodeCount >= 3, label + ': expected at least three graph nodes, got ' + nodeCount);

  // A chip click selects a skill but leaves the page scroll position alone.
  const chip = page.locator('[data-testid^="skill-chip-"]').first();
  assert.ok(
    (await page.locator('[data-testid^="skill-chip-"]').count()) > 0,
    label + ': expected at least one skill chip above the graph',
  );
  await chip.scrollIntoViewIfNeeded();
  await delay(200);
  const beforeChip = await page.evaluate(() => window.scrollY);
  await chip.click();
  await delay(400);
  const afterChip = await page.evaluate(() => window.scrollY);
  assert.ok(
    Math.abs(afterChip - beforeChip) <= 1,
    label +
      ': clicking a skill chip must not scroll the page, scrollY went from ' +
      beforeChip +
      ' to ' +
      afterChip,
  );

  const insideViewport = (state) =>
    state !== null && state.top >= -0.5 && state.top < state.height;

  // A mouse click on a node selects it and brings the inspector into view.
  const clicked = nodes.nth(1);
  const clickedName = (await clicked.getAttribute('aria-label')) || '';
  await page.evaluate(() => window.scrollTo(0, 0));
  await delay(200);
  await clicked.click();
  await waitUntil(
    async () => (await clicked.getAttribute('data-selected')) === 'true',
    10000,
    100,
    'the clicked graph node to be selected',
  );
  await waitUntil(
    async () => insideViewport(await inspectorState(page)),
    10000,
    100,
    'the skill inspector to scroll into view after a node click',
  );
  let state = await inspectorState(page);
  assert.ok(
    state !== null && state.text.includes(clickedName),
    label +
      ': the skill inspector must show the clicked skill "' +
      clickedName +
      '", got "' +
      (state === null ? '' : state.text.replace(/\s+/g, ' ').slice(0, 200)) +
      '"',
  );

  // Enter on a focused node selects it and brings the inspector into view too.
  const pressed = nodes.nth(2);
  const pressedName = (await pressed.getAttribute('aria-label')) || '';
  await page.evaluate(() => window.scrollTo(0, 0));
  await delay(200);
  await pressed.focus();
  await page.keyboard.press('Enter');
  await waitUntil(
    async () => (await pressed.getAttribute('data-selected')) === 'true',
    10000,
    100,
    'the Enter-pressed graph node to be selected',
  );
  await waitUntil(
    async () => insideViewport(await inspectorState(page)),
    10000,
    100,
    'the skill inspector to scroll into view after Enter on a node',
  );
  state = await inspectorState(page);
  assert.ok(
    state !== null && state.text.includes(pressedName),
    label +
      ': the skill inspector must show the Enter-selected skill "' +
      pressedName +
      '", got "' +
      (state === null ? '' : state.text.replace(/\s+/g, ' ').slice(0, 200)) +
      '"',
  );
}

// Rule 6: the "N skills in this graph" count uses the same small text size as
// the toggle button beside it (var(--text-sm)).
async function checkCountTextSize(page, label) {
  const sizes = await page.evaluate(() => {
    const block = document.querySelector('.skill-connections');
    const toggle = document.querySelector('[data-testid="toggle-all-connections"]');
    if (block === null || toggle === null) return null;
    const candidates = Array.from(block.querySelectorAll('span, p, div')).filter((element) =>
      /skills in this graph/.test(element.textContent || ''),
    );
    // The deepest, last match is the count span itself rather than a wrapper.
    const count = candidates[candidates.length - 1];
    if (count === undefined) return null;
    const fontSize = (element) => parseFloat(window.getComputedStyle(element).fontSize);
    return {
      countText: (count.textContent || '').trim(),
      countSize: fontSize(count),
      toggleSize: fontSize(toggle),
    };
  });
  assert.ok(
    sizes !== null,
    label + ': expected a "skills in this graph" count and a toggle-all-connections button',
  );
  assert.ok(
    Number.isFinite(sizes.countSize) && Number.isFinite(sizes.toggleSize),
    label + ': both font sizes must be computable, got ' + JSON.stringify(sizes),
  );
  assert.ok(
    Math.abs(sizes.countSize - sizes.toggleSize) < 0.05,
    label +
      ': the "' +
      sizes.countText +
      '" text must use the toggle button\'s text size, got ' +
      sizes.countSize +
      ' px versus ' +
      sizes.toggleSize +
      ' px',
  );
}

// Rule 7: at 800x900 (the one-column layout) the connections block stays in the
// same column as the rest of the page, so its left edge matches the milestone
// path's left edge within 2 px.
async function checkOneColumnAlignment(page, label) {
  const metrics = await page.evaluate(() => {
    const milestone = document.querySelector('[data-testid="milestone-path"]');
    const connections = document.querySelector('.skill-connections');
    if (milestone === null || connections === null) return null;
    const milestoneRect = milestone.getBoundingClientRect();
    const connectionsRect = connections.getBoundingClientRect();
    return {
      milestoneLeft: milestoneRect.left,
      milestoneWidth: milestoneRect.width,
      connectionsLeft: connectionsRect.left,
      connectionsWidth: connectionsRect.width,
    };
  });
  assert.ok(
    metrics !== null,
    label + ': expected .skill-connections and [data-testid="milestone-path"]',
  );
  assert.ok(
    metrics.milestoneWidth > 0 && metrics.connectionsWidth > 0,
    label + ': the milestone path and connections block must both be laid out',
  );
  const delta = metrics.connectionsLeft - metrics.milestoneLeft;
  assert.ok(
    Math.abs(delta) <= 2,
    label +
      ': in the one-column layout .skill-connections must line up with the milestone path, got left edges ' +
      metrics.connectionsLeft.toFixed(2) +
      ' px and ' +
      metrics.milestoneLeft.toFixed(2) +
      ' px (delta ' +
      delta.toFixed(2) +
      ' px)',
  );
}

const TEST_NAMES = [
  'R1 wide: .dag-node-title renders at least 13 px tall',
  'R2 wide: .skill-map-canvas scrolls sideways and the page does not',
  'R1 narrow: .dag-node-title renders at least 13 px tall',
  'R3 narrow: the graph is centered in .skill-map-canvas',
  'R4 wide page: .skill-connections spans from the milestone path to the skill inspector',
  'R5 wide page: a node click or Enter selects and reveals the inspector; a chip click does not scroll',
  'R6 wide page: the skill count text uses the toggle button\'s text size',
  'R7 800 px: .skill-connections stays in the milestone path column',
];

async function wideSuite(check, browser, root, env) {
  await withGraphVault(root, env, 'vault-wide', wideGraph(), async (server) => {
    await withPage(browser, server, { viewport: VIEWPORT }, async (page) => {
      await openSkillGraph(page, 10);
      await check(TEST_NAMES[0], () => checkNodeTitleHeight(page, 'wide graph'));
      await check(TEST_NAMES[1], () => checkSidewaysScroll(page, 'wide graph'));
    });
  });
}

async function narrowSuite(check, browser, root, env) {
  await withGraphVault(root, env, 'vault-narrow', narrowGraph(), async (server) => {
    await withPage(browser, server, { viewport: VIEWPORT }, async (page) => {
      await openSkillGraph(page, 3);
      await check(TEST_NAMES[2], () => checkNodeTitleHeight(page, 'narrow graph'));
      await check(TEST_NAMES[3], () => checkCentered(page, 'narrow graph'));
    });
  });
}

// Part 2: the connections block gets the page width and the graph gains the
// inspector-reveal behaviour, measured at 1440x1000.
async function pageWidthSuite(check, browser, root, env) {
  await withGraphVault(root, env, 'vault-part-two', wideGraph(), async (server) => {
    await withPage(browser, server, { viewport: PAGE_WIDTH_VIEWPORT }, async (page) => {
      await openSkillGraph(page, 10);
      await check(TEST_NAMES[4], () => checkConnectionsSpan(page, 'wide graph at 1440 px'));
      await check(TEST_NAMES[5], () => checkNodeSelectionReveal(page, 'wide graph at 1440 px'));
      await check(TEST_NAMES[6], () => checkCountTextSize(page, 'wide graph at 1440 px'));
    });
  });
}

// Rule 7: the one-column layout below 900 px wide, measured at 800x900.
async function oneColumnSuite(check, browser, root, env) {
  await withGraphVault(root, env, 'vault-one-column', wideGraph(), async (server) => {
    await withPage(browser, server, { viewport: ONE_COLUMN_VIEWPORT }, async (page) => {
      await openSkillGraph(page, 10);
      await check(TEST_NAMES[7], () => checkOneColumnAlignment(page, 'wide graph at 800 px'));
    });
  });
}

async function main() {
  const root = fs.mkdtempSync(path.join(os.tmpdir(), 'edu4self-e2e-'));
  let browser = null;
  let env = null;
  let setupError = null;
  try {
    env = buildEnv(root);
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
    for (const name of TEST_NAMES) {
      console.log('FAIL ' + name + ': harness: ' + reasonOf(setupError));
    }
  } else {
    const reported = new Set();
    const check = async (name, fn) => {
      reported.add(name);
      try {
        await fn();
        passed += 1;
        console.log('PASS ' + name);
      } catch (error) {
        console.log('FAIL ' + name + ': ' + reasonOf(error));
      }
    };
    const suites = [
      { names: [TEST_NAMES[0], TEST_NAMES[1]], run: () => wideSuite(check, browser, root, env) },
      { names: [TEST_NAMES[2], TEST_NAMES[3]], run: () => narrowSuite(check, browser, root, env) },
      {
        names: [TEST_NAMES[4], TEST_NAMES[5], TEST_NAMES[6]],
        run: () => pageWidthSuite(check, browser, root, env),
      },
      { names: [TEST_NAMES[7]], run: () => oneColumnSuite(check, browser, root, env) },
    ];
    for (const suite of suites) {
      try {
        await suite.run();
      } catch (error) {
        for (const name of suite.names) {
          if (!reported.has(name)) console.log('FAIL ' + name + ': ' + reasonOf(error));
        }
      }
    }
    if (browser) await browser.close().catch(() => {});
    browser = null;
  }
  if (browser) await browser.close().catch(() => {});
  fs.rmSync(root, { recursive: true, force: true });
  console.log(passed + '/' + TEST_NAMES.length + ' PASS');
  if (passed !== TEST_NAMES.length) process.exitCode = 1;
}

await main();
