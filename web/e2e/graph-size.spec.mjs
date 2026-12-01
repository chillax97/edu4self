import assert from 'node:assert/strict';
import { spawn, spawnSync } from 'node:child_process';
import fs from 'node:fs';
import net from 'node:net';
import os from 'node:os';
import path from 'node:path';
import { fileURLToPath, pathToFileURL } from 'node:url';

// The harness below mirrors web/e2e/ui-polish.spec.mjs. That file runs its whole
// suite on import and exports nothing, so its helpers cannot be imported here.
const HERE = path.dirname(fileURLToPath(import.meta.url));
const REPO = path.resolve(HERE, '..', '..');
const PYTHON = process.env.PYTHON || 'python3';
const VIEWPORT = { width: 1280, height: 900 };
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
  await page.getByTestId('nav-map').waitFor({ state: 'visible', timeout: 20000 });
  await page.getByTestId('nav-map').click();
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

const TEST_NAMES = [
  'R1 wide: .dag-node-title renders at least 13 px tall',
  'R2 wide: .skill-map-canvas scrolls sideways and the page does not',
  'R1 narrow: .dag-node-title renders at least 13 px tall',
  'R3 narrow: the graph is centered in .skill-map-canvas',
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
