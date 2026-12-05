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

const FAKE_SOURCE = `
import { writeSync } from "node:fs";
const args = process.argv.slice(2);
const out = (value) => { writeSync(1, JSON.stringify(value) + "\\n"); process.exit(0); };
if (args.includes("--help") || args.includes("-h")) { writeSync(1, "Usage: claude [options]\\n"); process.exit(0); }
if (args.includes("--version")) { writeSync(1, "fake-claude 1.0.0\\n"); process.exit(0); }
if (args[0] === "auth" && args[1] === "status") { out({ loggedIn: true }); }
const reply = { type: "result", subtype: "success", is_error: false, session_id: "e2e-w8", structured_output: { probe: "What do you remember?", done: false } };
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

async function withMap(browser, server, fn) {
  const context = await browser.newContext({ viewport: VIEWPORT });
  try {
    const page = await context.newPage();
    await page.goto(server.url, { waitUntil: 'load' });
    await delay(800);
    await page.getByTestId('nav-map').waitFor({ state: 'visible', timeout: 20000 });
    await page.getByTestId('nav-map').click();
    await page.locator('h1').first().waitFor({ state: 'visible', timeout: 20000 });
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
  fs.writeFileSync(file, JSON.stringify(value, null, 1));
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

function lessonHref(vault) {
  return '/vault/how-learning-works/lessons/0001-retrieval-beats-rereading.html';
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
        href: lessonHref(vault),
        milestone: 'M1',
      },
      {
        id: 't-second',
        kind: 'reading',
        status: 'todo',
        label: 'Second task',
        title: 'Second milestone task',
        href: lessonHref(vault),
        milestone: 'M2',
      },
    ];
  });
}

function gateFixture(vault) {
  editState(vault, (state) => {
    const topic = firstTopic(state);
    topic.gate = {
      level: 'RED',
      label: 'Interview in ~5 days',
      why: 'GREEN means the day-5 full mock scores at least 80%.',
    };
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

async function checkHeading(browser, root, env) {
  await withServer(root, env, 'vault-w8-heading', async (server) => {
    await withMap(browser, server, async (page) => {
      const heading = page.locator('h1');
      const text = await waitForText(heading.first(), /^Skill Map$/, 15000, 'Skill Map heading');
      assert.equal(text, 'Skill Map', 'the Skill Map page heading must read "Skill Map"');
      const subtitle = page.locator('.page-subtitle').first();
      assert.equal(
        norm(await subtitle.textContent()),
        "Where you are, what's done, and what's ahead.",
        'the page subtitle must stay',
      );
    });
  });
}

async function checkProgress(browser, root, env) {
  await withServer(
    root,
    env,
    'vault-w8-progress',
    async (server) => {
      await withMap(browser, server, async (page) => {
        const progress = page.getByTestId('journey-progress');
        await progress.waitFor({ state: 'visible', timeout: 15000 });
        const text = await waitForText(
          progress,
          /1 of 3 milestones done · 2 of 3 tasks done/,
          10000,
          'one progress line',
        );
        assert.ok(
          text.includes('1 of 3 milestones done · 2 of 3 tasks done'),
          'journey-progress must read "1 of 3 milestones done · 2 of 3 tasks done", got "' + text + '"',
        );
        const bars = page.locator('[role="progressbar"], .progress-bar');
        assert.equal(await bars.count(), 1, 'the Skill Map must show exactly one task progress bar');

        const m1 = page.getByTestId('milestone-lane-M1');
        const m2 = page.getByTestId('milestone-lane-M2');
        await m1.waitFor({ state: 'visible', timeout: 15000 });
        await m2.waitFor({ state: 'visible', timeout: 15000 });
        assert.match(await visibleText(m1), /(?:^|\s)1\/1 tasks(?:\s|$)/, 'M1 must show "1/1 tasks"');
        assert.match(await visibleText(m2), /(?:^|\s)1\/2 tasks(?:\s|$)/, 'M2 must show "1/2 tasks"');
      });
    },
    progressFixture,
  );
}

async function checkEmptyMilestone(browser, root, env) {
  await withServer(
    root,
    env,
    'vault-w8-empty',
    async (server) => {
      await withMap(browser, server, async (page) => {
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

async function checkContinue(browser, root, env) {
  await withServer(
    root,
    env,
    'vault-w8-continue',
    async (server) => {
      await withMap(browser, server, async (page) => {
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
          'Continue on the second milestone must open its own task, not the topic\'s first todo task; got ' +
            JSON.stringify(requests),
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

async function checkGate(browser, root, env) {
  await withServer(
    root,
    env,
    'vault-w8-gate',
    async (server) => {
      await withMap(browser, server, async (page) => {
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
    await withMap(browser, server, async (page) => {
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
      await withMap(browser, server, async (page) => {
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
      await withMap(browser, server, async (page) => {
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

const TESTS = [
  ['1 Skill Map heading', checkHeading],
  ['2 one journey progress line', checkProgress],
  ['3 empty milestone message', checkEmptyMilestone],
  ['4 Continue opens its own milestone task', checkContinue],
  ['5 plain gate banner', checkGate],
  ['6 inspector level, review date and Details', checkInspector],
  ['7 DAG titles truncate before the badge', checkDagLabels],
  ['8 covered chip tooltip', checkCoveredTooltip],
];

async function main() {
  const root = fs.mkdtempSync(path.join(os.tmpdir(), 'edu4self-bp-w8-'));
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
