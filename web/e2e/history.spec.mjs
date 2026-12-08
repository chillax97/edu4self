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

function whichSync(name) {
  for (const dir of (process.env.PATH || '').split(path.delimiter)) {
    if (!dir) continue;
    const candidate = path.join(dir, name);
    if (fs.existsSync(candidate)) return candidate;
  }
  return null;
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
      if (response.ok) return { child, port, url };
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

function writeLines(file, entries) {
  fs.mkdirSync(path.dirname(file), { recursive: true });
  fs.writeFileSync(file, entries.map((entry) => JSON.stringify(entry)).join('\n') + (entries.length > 0 ? '\n' : ''));
}

function seedVault(vault, seed) {
  const system = path.join(vault, '_system');
  if (seed.grades) writeLines(path.join(system, 'grades.jsonl'), seed.grades);
  if (seed.blocks) writeLines(path.join(system, 'blocks.jsonl'), seed.blocks);
  if (seed.keepsakes) {
    fs.writeFileSync(
      path.join(system, 'keepsakes.json'),
      JSON.stringify({ version: 1, items: seed.keepsakes }, null, 1),
    );
  }
}

let sequence = 0;

function modernGrade(fields) {
  sequence += 1;
  return {
    type: 'grade',
    id: 'g-w6-' + sequence,
    ts: (fields.answered || '') + 'T12:30:00+03:00',
    attempt: 'a-w6-' + sequence,
    answered: (fields.answered || '') + 'T12:00:00+03:00',
    topic: 'how-learning-works',
    task: fields.task || 'hlw-lesson-01',
    kind: 'lesson',
    honor: true,
    title: fields.title,
    detail: fields.detail || 'Every required point was checked.',
    passed: fields.passed,
    questions: [],
  };
}

function legacyGrade(fields) {
  sequence += 1;
  return {
    type: 'legacy',
    id: 'legacy-w6-' + sequence,
    ts: '2026-12-04T12:00:00+03:00',
    topic: 'how-learning-works',
    entry: {
      date: fields.date,
      kind: fields.kind || 'lesson',
      title: fields.title,
      detail: fields.detail || 'An older record.',
      evidence: fields.evidence,
      inbox: 'old-inbox-' + sequence,
    },
  };
}

function trophy(kind, date, extra) {
  const id = kind === 'die' ? 'die-' + extra.n : kind === 'day' ? 'day-' + date : 'week-' + date;
  return Object.assign({ id, kind, ts: date + 'T03:02:43+03:00', date }, extra);
}

function isoOf(year, month, day) {
  return String(year) + '-' + String(month).padStart(2, '0') + '-' + String(day).padStart(2, '0');
}

function weekdayShort(iso) {
  const parts = iso.split('-').map((part) => Number(part));
  return new Date(Date.UTC(parts[0], parts[1] - 1, parts[2])).toLocaleDateString('en-GB', {
    weekday: 'short',
    timeZone: 'UTC',
  });
}

async function withServer(root, env, name, seed, fn) {
  const vault = path.join(root, name);
  const port = await freePort();
  initVault(vault, port, env);
  seedVault(vault, seed);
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
    await page.getByTestId('nav-history').waitFor({ state: 'visible', timeout: 30000 });
    await page.getByTestId('nav-history').click();
    await page.locator('.history-view').waitFor({ state: 'visible', timeout: 20000 });
    await delay(300);
    return await fn(page);
  } finally {
    await context.close().catch(() => {});
  }
}

function normalize(text) {
  return String(text === null || text === undefined ? '' : text)
    .replace(/\s+/g, ' ')
    .trim();
}

async function visibleCount(locator) {
  const total = await locator.count();
  let visible = 0;
  for (let index = 0; index < total; index += 1) {
    if (await locator.nth(index).isVisible()) visible += 1;
  }
  return visible;
}

async function attemptTitles(page) {
  const texts = await page.locator('.attempt-title').allTextContents();
  return texts.map(normalize);
}

async function attemptHeaderText(page) {
  return page.evaluate(() => {
    const list = document.querySelector('.attempt-list');
    if (!list) return null;
    const card = list.closest('.card');
    const header = card ? card.querySelector('.card-header') : null;
    const source = header || card;
    return source ? String(source.textContent || '') : null;
  });
}

async function groupHeading(group) {
  const text = await group.evaluate((element) => {
    const node = element.querySelector('h1,h2,h3,h4,h5,h6,[role="heading"],.card-title,strong,b');
    return String((node || element).textContent || '');
  });
  return normalize(text);
}

async function groupText(group) {
  return normalize(await group.textContent());
}

async function legacyAttempts(browser, root, env) {
  const seed = {
    grades: [
      modernGrade({ title: 'Modern pass', passed: true, answered: '2026-12-02', task: 'hlw-lesson-01' }),
      modernGrade({ title: 'Modern miss', passed: false, answered: '2026-12-01', task: 'hlw-probe-01' }),
      legacyGrade({ title: 'Old lesson passed', date: '2026-11-20', evidence: true }),
      legacyGrade({ title: 'Old lesson failed', date: '2026-11-18', evidence: false }),
    ],
  };
  await withServer(root, env, 'vault-w6-legacy', seed, async (server) => {
    await withPage(browser, server, async (page) => {
      const tags = page.getByTestId('attempt-legacy');
      assert.equal(await visibleCount(tags), 2, 'both older records must carry an attempt-legacy tag');
      for (let index = 0; index < 2; index += 1) {
        assert.match(normalize(await tags.nth(index).textContent()), /older record/i, 'the legacy tag must read "older record"');
      }

      const rows = page.locator('.attempt');
      assert.equal(await rows.count(), 4, 'the attempt list must hold the two modern and the two legacy attempts');

      const passedRow = rows.filter({ hasText: 'Old lesson passed' }).first();
      assert.equal(await passedRow.count(), 1, 'the passed older record must be listed');
      const passedText = normalize(await passedRow.textContent());
      assert.match(passedText, /(^|\W)passed/i, 'the passed older record must show its outcome as passed');
      assert.doesNotMatch(passedText, /not passed/i, 'the passed older record must not read not passed');
      assert.equal(await passedRow.getByTestId('attempt-legacy').count(), 1, 'the passed older record keeps its older-record tag');

      const failedRow = rows.filter({ hasText: 'Old lesson failed' }).first();
      assert.equal(await failedRow.count(), 1, 'the failed older record must be listed');
      assert.match(normalize(await failedRow.textContent()), /not passed/i, 'the failed older record must show not passed');
      assert.equal(await failedRow.getByTestId('attempt-legacy').count(), 1, 'the failed older record keeps its older-record tag');

      const header = await attemptHeaderText(page);
      assert.ok(header !== null, 'the attempt list must sit in a card with a header');
      assert.match(normalize(header), /(^|\D)4(\D|$)/, 'the card header count must include the two older records, header: ' + normalize(header));
    });
  });
}

async function attemptOrder(browser, root, env) {
  const seed = {
    grades: [
      modernGrade({ title: 'Older attempt', passed: true, answered: '2026-11-01', task: 'hlw-probe-01' }),
      modernGrade({ title: 'Newer attempt', passed: true, answered: '2026-12-03', task: 'hlw-lesson-01' }),
    ],
    keepsakes: [
      trophy('die', '2026-12-01', { n: 3 }),
      trophy('die', '2026-12-04', { n: 7 }),
    ],
  };
  await withServer(root, env, 'vault-w6-order', seed, async (server) => {
    await withPage(browser, server, async (page) => {
      const titles = await attemptTitles(page);
      const newer = titles.findIndex((text) => text === 'Newer attempt');
      const older = titles.findIndex((text) => text === 'Older attempt');
      assert.ok(newer >= 0, 'the newer attempt must be listed, titles: ' + JSON.stringify(titles));
      assert.ok(older >= 0, 'the older attempt must be listed, titles: ' + JSON.stringify(titles));
      assert.ok(newer < older, 'attempts must run newest first, got ' + JSON.stringify(titles));

      const dice = (await page.locator('.trophy[data-kind="die"]').allTextContents()).map(normalize);
      const seven = dice.findIndex((text) => text.includes('Die 7'));
      const three = dice.findIndex((text) => text.includes('Die 3'));
      assert.ok(seven >= 0 && three >= 0, 'both dice must be on the shelf, dice: ' + JSON.stringify(dice));
      assert.ok(seven < three, 'trophies must run newest first by date, dice: ' + JSON.stringify(dice));
    });
  });
}

async function dateFormat(browser, root, env) {
  const year = new Date().getFullYear();
  const current = isoOf(year, 12, 1);
  const previous = isoOf(year - 1, 12, 1);
  const currentLabel = weekdayShort(current) + ' 1 Dec';
  const previousLabel = new RegExp(weekdayShort(previous) + ',? 1 Dec ' + String(year - 1));
  const seed = {
    grades: [
      modernGrade({ title: 'Current year attempt', passed: true, answered: current, task: 'hlw-lesson-01' }),
      modernGrade({ title: 'Last year attempt', passed: false, answered: previous, task: 'hlw-probe-01' }),
    ],
    keepsakes: [
      trophy('die', current, { n: 7 }),
      trophy('die', previous, { n: 1 }),
    ],
  };
  await withServer(root, env, 'vault-w6-dates', seed, async (server) => {
    await withPage(browser, server, async (page) => {
      const rows = page.locator('.attempt');
      const currentRow = rows.filter({ hasText: 'Current year attempt' }).first();
      const previousRow = rows.filter({ hasText: 'Last year attempt' }).first();
      const currentText = normalize(await currentRow.textContent());
      const previousText = normalize(await previousRow.textContent());
      assert.ok(currentText.includes(currentLabel), 'current-year dates must read "' + currentLabel + '", row: ' + currentText);
      assert.doesNotMatch(currentText, new RegExp(String(year)), 'current-year dates must not show the year, row: ' + currentText);
      assert.match(
        previousText,
        previousLabel,
        'other-year dates must add the year, row: ' + previousText,
      );

      const dice = (await page.locator('.trophy[data-kind="die"]').allTextContents()).map(normalize);
      const currentDie = dice.find((text) => text.includes('Die 7')) || '';
      const previousDie = dice.find((text) => text.includes('Die 1')) || '';
      assert.ok(currentDie.includes('Die 7 · 1 Dec'), 'the die trophy must read "Die 7 · 1 Dec", shelf: ' + JSON.stringify(dice));
      assert.ok(
        previousDie.includes('Die 1 · 1 Dec ' + String(year - 1)),
        'an older die trophy must add its year, shelf: ' + JSON.stringify(dice),
      );

      const body = normalize(await page.locator('body').textContent());
      assert.doesNotMatch(body, /\d{4}-\d{2}-\d{2}T\d{2}:\d{2}/, 'no raw ISO timestamp may appear');
      assert.doesNotMatch(body, /\d{4}-\d{2}-\d{2}/, 'no raw ISO date may appear');
    });
  });
}

async function trophyGrouping(browser, root, env) {
  const seed = {
    keepsakes: [
      trophy('die', '2026-12-01', { n: 7 }),
      trophy('die', '2026-12-04', { n: 3 }),
      trophy('day', '2026-12-02', {}),
      trophy('day', '2026-12-04', {}),
      trophy('week', '2026-11-16', { days: 4 }),
      trophy('week', '2026-11-23', { days: 5 }),
    ],
  };
  await withServer(root, env, 'vault-w6-trophies', seed, async (server) => {
    await withPage(browser, server, async (page) => {
      const groups = page.getByTestId('trophy-group');
      assert.equal(await groups.count(), 3, 'the shelf must have three trophy groups');
      const headings = [];
      for (let index = 0; index < 3; index += 1) headings.push(await groupHeading(groups.nth(index)));
      assert.ok(headings[0].startsWith('Dice'), 'the first group must be headed Dice, got ' + JSON.stringify(headings));
      assert.ok(headings[1].startsWith('Focus days'), 'the second group must be headed Focus days, got ' + JSON.stringify(headings));
      assert.ok(headings[2].startsWith('Full weeks'), 'the third group must be headed Full weeks, got ' + JSON.stringify(headings));

      const diceText = await groupText(groups.nth(0));
      assert.ok(diceText.indexOf('Die 3') >= 0 && diceText.indexOf('Die 7') >= 0, 'both dice must sit in the dice group');
      assert.ok(diceText.indexOf('Die 3') < diceText.indexOf('Die 7'), 'dice must run newest first, group: ' + diceText);

      const daysText = await groupText(groups.nth(1));
      assert.ok(daysText.indexOf('4 Dec') >= 0 && daysText.indexOf('2 Dec') >= 0, 'both focus days must sit in their group');
      assert.ok(daysText.indexOf('4 Dec') < daysText.indexOf('2 Dec'), 'focus days must run newest first, group: ' + daysText);

      const weeksText = await groupText(groups.nth(2));
      assert.ok(weeksText.indexOf('23 Nov') >= 0 && weeksText.indexOf('16 Nov') >= 0, 'both full weeks must sit in their group');
      assert.ok(weeksText.indexOf('23 Nov') < weeksText.indexOf('16 Nov'), 'full weeks must run newest first, group: ' + weeksText);
    });
  });
}

async function calibrationEmpty(browser, root, env) {
  const seed = {
    grades: [modernGrade({ title: 'Unrated attempt', passed: true, answered: '2026-12-02', task: 'hlw-lesson-01' })],
  };
  await withServer(root, env, 'vault-w6-calibration', seed, async (server) => {
    await withPage(browser, server, async (page) => {
      const empty = page.getByTestId('calibration-empty');
      assert.equal(await visibleCount(empty), 1, 'the calibration empty state must be shown once');
      const text = normalize(await empty.innerText());
      assert.equal(
        text,
        'Rate how sure you are when you answer. This table then shows whether your confidence matches your results.',
        'the calibration empty state must read exactly as written, got: ' + text,
      );
      assert.equal(await visibleCount(page.locator('.calibration-table')), 0, 'the calibration table must be replaced, not shown');
    });
  });
}

async function streakOnce(browser, root, env) {
  const now = new Date();
  const days = [0, 1, 2].map((back) => {
    const date = new Date(now.getFullYear(), now.getMonth(), now.getDate() - back, 10, 0, 0);
    return isoOf(date.getFullYear(), date.getMonth() + 1, date.getDate());
  });
  const blocks = days.map((date) => ({ started: date + 'T09:00:00', ts: date + 'T10:00:00', minutes: 30 }));
  await withServer(root, env, 'vault-w6-streak', { blocks }, async (server) => {
    await withPage(browser, server, async (page) => {
      const info = await page.evaluate(() => {
        const main = document.querySelector('main');
        const clean = (value) => String(value === null || value === undefined ? '' : value).replace(/\s+/g, ' ').trim();
        const isTitle = (element) =>
          /^H[1-6]$/.test(element.tagName) ||
          element.classList.contains('card-title') ||
          (element.parentElement !== null && element.parentElement.classList.contains('card-header'));
        const titles = Array.from(main.querySelectorAll('h1,h2,h3,h4,h5,h6,.card-title,.card-header > *')).filter(
          (element) => /^streak\b/.test(clean(element.textContent).toLowerCase()),
        );
        const pageHeader = main.querySelector('.page-header');
        const header = titles[0] ? titles[0].closest('.card-header') || titles[0].parentElement : null;
        return {
          titles: titles.map((element) => clean(element.textContent)),
          headingCount: titles.length,
          pageHeader: clean(pageHeader ? pageHeader.textContent : ''),
          header: clean(header ? header.textContent : ''),
        };
      });
      assert.match(info.pageHeader, /^History/, 'the History page header must be present, header: ' + info.pageHeader);
      assert.doesNotMatch(info.pageHeader, /streak/i, 'the page header must not repeat the streak, header: ' + info.pageHeader);
      assert.doesNotMatch(info.pageHeader, /🔥/, 'the page header must not carry a second streak pill, header: ' + info.pageHeader);
      assert.equal(info.headingCount, 1, 'the page must show the streak once, in the Streak card header, titles: ' + JSON.stringify(info.titles));
      assert.match(info.header, /(^|\D)3(\D|$)/, 'the Streak card header must show the three-day streak, header: ' + info.header);
    });
  });
}

const TEST_NAMES = [
  'W6.1 legacy attempts',
  'W6.2 order',
  'W6.3 dates',
  'W6.4 trophy grouping',
  'W6.5 calibration empty state',
  'W6.6 streak shown once',
];

async function main() {
  const root = fs.mkdtempSync(path.join(os.tmpdir(), 'edu4self-history-'));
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

  const tests = [
    ['W6.1 legacy attempts', () => legacyAttempts(browser, root, env)],
    ['W6.2 order', () => attemptOrder(browser, root, env)],
    ['W6.3 dates', () => dateFormat(browser, root, env)],
    ['W6.4 trophy grouping', () => trophyGrouping(browser, root, env)],
    ['W6.5 calibration empty state', () => calibrationEmpty(browser, root, env)],
    ['W6.6 streak shown once', () => streakOnce(browser, root, env)],
  ];

  let passed = 0;
  if (setupError) {
    for (const name of TEST_NAMES) {
      console.log('FAIL ' + name + ': harness: ' + reasonOf(setupError));
    }
  } else {
    for (const [name, run] of tests) {
      try {
        await run();
        passed += 1;
        console.log('PASS ' + name);
      } catch (error) {
        console.log('FAIL ' + name + ': ' + reasonOf(error));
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
