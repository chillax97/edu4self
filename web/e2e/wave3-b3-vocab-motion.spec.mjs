import assert from 'node:assert/strict';
import fs from 'node:fs';
import os from 'node:os';
import path from 'node:path';
import { fileURLToPath } from 'node:url';
import { freePort, initVault, launchBrowser, openAnswerForm, run, startServer, stopServer } from './harness.mjs';

const HERE = path.dirname(fileURLToPath(import.meta.url));
const REPO = path.resolve(HERE, '..', '..');
const VIEWPORT = { width: 1440, height: 900 };
const FORBIDDEN = ['Active Unit', 'Estimate ', 'Stability '];
const CHIP_LABELS = [
  ['skill-done', 'You can do this now'],
  ['skill-skipped', 'Skipped'],
  ['skill-due', 'Fading soon'],
  ['skill-covered', 'Done in a lesson, not checked yet'],
  ['skill-ready', 'Ready to learn'],
  ['skill-progress', 'In progress'],
  ['skill-locked', 'Locked'],
];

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

function normalize(text) {
  return String(text === null || text === undefined ? '' : text).replace(/\s+/g, ' ').trim();
}

function reasonOf(error) {
  const message = error && error.message ? error.message : String(error);
  return message.replace(/\s+/g, ' ').slice(0, 2000);
}

async function visibleLocator(locator, timeout, label) {
  let found = null;
  await waitUntil(
    async () => {
      const count = await locator.count();
      for (let index = 0; index < count; index += 1) {
        const item = locator.nth(index);
        if (await item.isVisible()) {
          found = item;
          return true;
        }
      }
      return false;
    },
    timeout,
    100,
    label,
  );
  return found;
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
      requires: skill.requires ?? [],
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

function gradeOf(id, task, attempt, skill, outcome, daysAgo) {
  const ts = isoDaysAgo(daysAgo);
  return {
    type: 'grade',
    id,
    ts,
    answered: ts,
    topic: 'alpha',
    task,
    attempt,
    passed: outcome === 'met',
    questions: [{ q: task + '#1', skill, points: {}, errors: [], outcome }],
  };
}

function lessonTask(id, status, title, label) {
  return {
    id,
    kind: 'lesson',
    status,
    label,
    title,
    why: 'Read the key idea and answer from memory.',
    submit: { type: 'answers', fields: ['1. Explain it in your own words.'] },
  };
}

function seedVocabVault(vault) {
  const topic = {
    id: 'alpha',
    title: 'Alpha Topic',
    path: 'alpha',
    color: '#13a38b',
    milestones: [],
    queue: [
      lessonTask('lesson-1', 'done', 'Done Lesson', 'L1'),
      lessonTask('lesson-covered', 'done', 'Covered Lesson', 'LC'),
      lessonTask('lesson-ready', 'todo', 'Ready Lesson', 'LR'),
      lessonTask('lesson-attempt', 'todo', 'Attempt Lesson', 'LA'),
    ],
  };
  const state = {
    schema: 2,
    updated: isoDaysAgo(0),
    learner: 'Kim',
    topics: [topic],
    recall: [],
    linked_topics: [],
  };
  writeJson(path.join(vault, '_system', 'state.json'), state);
  writeJson(
    path.join(vault, 'alpha', 'graph.json'),
    graphOf('alpha', [
      { id: 'skill-done', name: 'Alpha Skill' },
      { id: 'skill-skipped', name: 'Beta Skill' },
      { id: 'skill-due', name: 'Gamma Skill' },
      { id: 'skill-covered', name: 'Delta Skill' },
      { id: 'skill-ready', name: 'Epsilon Skill' },
      { id: 'skill-progress', name: 'Zeta Skill' },
      { id: 'skill-locked', name: 'Eta Skill', requires: ['skill-ready'] },
    ]),
  );
  writeText(path.join(vault, '_system', 'keys', 'alpha', 'lesson-1.md'), keyText('lesson-1', 'skill-done'));
  writeText(
    path.join(vault, '_system', 'keys', 'alpha', 'lesson-covered.md'),
    keyText('lesson-covered', 'skill-covered'),
  );
  writeText(
    path.join(vault, '_system', 'keys', 'alpha', 'lesson-ready.md'),
    keyText('lesson-ready', 'skill-ready'),
  );
  writeText(
    path.join(vault, '_system', 'keys', 'alpha', 'lesson-attempt.md'),
    keyText('lesson-attempt', 'skill-progress'),
  );
  writeLines(path.join(vault, '_system', 'grades.jsonl'), [
    gradeOf('g-done', 'lesson-1', 'done-1', 'skill-done', 'met', 1),
    gradeOf('g-skip', 'lesson-1', 'skip-1', 'skill-skipped', 'met', 1),
    gradeOf('g-due', 'lesson-1', 'due-1', 'skill-due', 'met', 6),
    gradeOf('g-prog', 'lesson-attempt', 'prog-1', 'skill-progress', 'missed', 1),
  ]);
  writeLines(path.join(vault, '_system', 'inbox.jsonl'), [
    { id: 'skip-1', ts: isoDaysAgo(1), topic: 'alpha', task: 'skip', kind: 'skip', skill: 'skill-skipped' },
  ]);
}

const FAKE_SOURCE = `
import { readFileSync, writeSync } from "node:fs";
const args = process.argv.slice(2);
const out = (value) => { writeSync(1, JSON.stringify(value) + "\\n"); process.exit(0); };
if (args.includes("--help") || args.includes("-h")) { writeSync(1, "Usage: claude [options]\\n"); process.exit(0); }
if (args.includes("--version")) { writeSync(1, "fake-claude 1.0.0\\n"); process.exit(0); }
if (args[0] === "auth" && args[1] === "status") { out({ loggedIn: true }); }
let prompt = "";
if (args.includes("-p")) {
  const index = args.indexOf("-p");
  const next = index + 1 < args.length ? args[index + 1] : "";
  if (next && !next.startsWith("-")) prompt = next;
}
if (!prompt) {
  try { prompt = readFileSync(0, "utf8"); } catch { prompt = ""; }
}
const envelope = (structured_output) => ({ type: "result", subtype: "success", is_error: false, session_id: "e2e-w3b3", structured_output });
out(envelope({ title: "Checked", detail: "Checked.", teach: null, questions: [], follow_up: null }));
`;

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

function base(port) {
  return 'http://127.0.0.1:' + port + '/';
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

async function withPage(browser, server, fn, options = { viewport: VIEWPORT }) {
  const context = await browser.newContext(options);
  try {
    const page = await context.newPage();
    page.setDefaultTimeout(8000);
    await page.goto(server.url, { waitUntil: 'load' });
    await delay(800);
    return await fn(page);
  } finally {
    await context.close().catch(() => {});
  }
}

async function staticCssContract() {
  const css = fs.readFileSync(path.join(REPO, 'web', 'src', 'tokens.css'), 'utf8');
  const token = (name) => {
    const match = new RegExp('--' + name + '\\s*:\\s*([^;]+);').exec(css);
    return match ? match[1].replace(/\s+/g, '') : null;
  };
  assert.equal(
    token('ease-out'),
    'cubic-bezier(0.23,1,0.32,1)',
    'tokens.css must define --ease-out: cubic-bezier(0.23, 1, 0.32, 1)',
  );
  assert.equal(
    token('ease-drawer'),
    'cubic-bezier(0.32,0.72,0,1)',
    'tokens.css must define --ease-drawer: cubic-bezier(0.32, 0.72, 0, 1)',
  );
  assert.equal(/--ease\s*:/.test(css), false, 'tokens.css must not define the legacy --ease token');
  assert.equal(/var\(\s*--ease\s*\)/.test(css), false, 'tokens.css must not reference the legacy --ease token');
  assert.equal(/\btransition\s*:\s*all\b/.test(css), false, 'tokens.css must not contain transition: all');
  const blocks = [...css.matchAll(/\.drawer-backdrop[^{}]*\{([^{}]*)\}/g)];
  assert.ok(blocks.length > 0, 'tokens.css must contain a .drawer-backdrop rule');
  for (const match of blocks) {
    assert.equal(
      /backdrop-filter\s*:[^;]*blur/i.test(match[1]),
      false,
      '.drawer-backdrop must not use backdrop-filter blur',
    );
  }
}

async function staticSourceContract() {
  const drawer = fs.readFileSync(path.join(REPO, 'web', 'src', 'components', 'useDrawer.ts'), 'utf8');
  assert.match(
    drawer,
    /const\s+EXIT_MS\s*=\s*180\b/,
    'useDrawer.ts must set EXIT_MS to 180 to match the drawer exit duration',
  );
  const topics = fs.readFileSync(path.join(REPO, 'web', 'src', 'views', 'TopicsView.tsx'), 'utf8');
  assert.equal(
    /behavior\s*:\s*["']smooth["']/.test(topics),
    false,
    'TopicsView.tsx must not use behavior: "smooth"',
  );
}

async function todayVocab(browser, root, env) {
  await withServer(root, env, 'vault-w3b3-today', seedVocabVault, async (server) => {
    await withPage(browser, server, async (page) => {
      const strip = await visibleLocator(page.getByTestId('today-status-strip'), 15000, 'today-status-strip');
      const stripText = normalize(await strip.innerText());
      const match = /(\d+)\s+of\s+7\s+skills you can do now/.exec(stripText);
      assert.notEqual(match, null, 'Today strip must show N of 7 skills you can do now, got: ' + stripText);
      assert.equal(
        Number(match[1]),
        2,
        'skipped skills must be excluded from skills you can do now, got: ' + stripText,
      );
      const text = normalize(await page.locator('body').innerText());
      for (const term of FORBIDDEN) {
        assert.equal(text.includes(term), false, 'Today must not show "' + term + '"');
      }
    });
  });
}

async function topicsVocab(browser, root, env) {
  await withServer(root, env, 'vault-w3b3-topics', seedVocabVault, async (server) => {
    await withPage(browser, server, async (page) => {
      await page.getByTestId('nav-topics').click();
      await visibleLocator(page.getByTestId('topics-view'), 15000, 'topics-view');
      await visibleLocator(page.getByTestId('skill-chip-skill-done'), 15000, 'skill chips');
      for (const [id, label] of CHIP_LABELS) {
        const chip = page.getByTestId('skill-chip-' + id);
        assert.equal(await chip.first().isVisible(), true, 'chip ' + id + ' must be visible');
        const stateSpan = chip.first().locator('.skill-chip-state');
        const text = normalize(
          (await stateSpan.count()) > 0 ? await stateSpan.first().innerText() : await chip.first().innerText(),
        );
        assert.ok(text.includes(label), 'chip ' + id + ' must say "' + label + '", got: ' + text);
      }
      const topicsText = normalize(await page.locator('body').innerText());
      for (const term of FORBIDDEN) {
        assert.equal(
          topicsText.includes(term),
          false,
          'Topics with the inspector details closed must not show "' + term + '"',
        );
      }
      const inspector = await visibleLocator(page.getByTestId('skill-inspector'), 10000, 'skill-inspector');
      const details = inspector.locator('details').first();
      assert.ok((await details.count()) > 0, 'the skill inspector must contain a details element');
      assert.equal(
        await details.evaluate((node) => node.tagName),
        'DETAILS',
        'the skill inspector details must be a details element',
      );
      assert.equal(await details.getAttribute('open'), null, 'the skill inspector details must start closed');
      await page.getByTestId('skill-chip-skill-due').click();
      await waitUntil(
        async () => normalize(await inspector.innerText()).includes('Fading soon'),
        5000,
        100,
        'inspector plain status for the due skill',
      );
      const dueText = normalize(await inspector.innerText());
      assert.equal(dueText.includes('Estimate '), false, 'the inspector must keep Estimate inside details');
      assert.equal(dueText.includes('Stability '), false, 'the inspector must keep Stability inside details');

      await page.getByTestId('skill-chip-skill-done').click();
      await waitUntil(
        async () => normalize(await inspector.innerText()).includes('You can do this now'),
        5000,
        100,
        'inspector plain status for the done skill',
      );
      const doneText = normalize(await inspector.innerText());
      assert.ok(
        /Check again in\s+\d+\s+days?/i.test(doneText),
        'the done skill inspector must show Check again in N days outside details, got: ' + doneText,
      );
      assert.equal(doneText.includes('Estimate '), false, 'the done inspector must not show Estimate outside details');
      assert.equal(doneText.includes('Stability '), false, 'the done inspector must not show Stability outside details');

      await details.locator('summary').first().click();
      await waitUntil(async () => (await details.getAttribute('open')) !== null, 5000, 100, 'details to open');
      const openText = normalize(await details.innerText());
      assert.match(openText, /Estimate\s*:?\s*\d+%/, 'opening details must reveal Estimate N%, got: ' + openText);
      assert.match(
        openText,
        /Stability\s*:?\s*\d+\s+days?/,
        'opening details must reveal Stability N days, got: ' + openText,
      );
    });
  });
}

async function progressVocab(browser, root, env) {
  await withServer(root, env, 'vault-w3b3-progress', seedVocabVault, async (server) => {
    await withPage(browser, server, async (page) => {
      await page.getByTestId('nav-progress').click();
      const view = await visibleLocator(page.getByTestId('progress-view'), 15000, 'progress-view');
      const card = await visibleLocator(page.getByTestId('next-checks-card'), 10000, 'next-checks-card');
      const cardText = normalize(await card.innerText());
      assert.ok(cardText.includes('Fading soon'), 'Next checks must say Fading soon, got: ' + cardText);
      assert.match(
        cardText,
        /Check again in\s+\d+\s+days?/,
        'Next checks must say Check again in N days, got: ' + cardText,
      );
      const details = page.getByTestId('progress-details');
      assert.equal(await details.count(), 1, 'Progress must render progress-details');
      assert.equal(
        await details.evaluate((node) => node.tagName),
        'DETAILS',
        'progress-details must be a details element',
      );
      assert.equal(await details.getAttribute('open'), null, 'progress-details must start closed');
      const text = normalize(await view.innerText());
      for (const term of FORBIDDEN) {
        assert.equal(
          text.includes(term),
          false,
          'Progress with progress-details closed must not show "' + term + '"',
        );
      }
    });
  });
}

async function confidenceLabels(browser, root, env) {
  await withServer(root, env, 'vault-w3b3-confidence', seedVocabVault, async (server) => {
    await withPage(browser, server, async (page) => {
      await openAnswerForm(page);
      const form = await visibleLocator(page.getByTestId('step-produce'), 15000, 'step-produce');
      const expected = [
        ['confidence-guessed', 'Guessed'],
        ['confidence-shaky', 'Unsure'],
        ['confidence-solid', 'Sure'],
      ];
      for (const [id, label] of expected) {
        const button = form.getByTestId(id).first();
        await button.waitFor({ state: 'visible', timeout: 8000 });
        assert.equal(normalize(await button.innerText()), label, id + ' must read ' + label);
      }
    });
  });
}

async function askTutorHeading(browser, root, env) {
  await withServer(root, env, 'vault-w3b3-ask-tutor', seedVocabVault, async (server) => {
    await withPage(browser, server, async (page) => {
      await page.getByTestId('author-btn').click();
      const drawer = await visibleLocator(page.getByTestId('author-drawer'), 15000, 'author-drawer');
      const heading = drawer.locator('h1, h2, h3').first();
      await heading.waitFor({ state: 'visible', timeout: 8000 });
      const headingText = normalize(await heading.innerText());
      assert.equal(headingText, 'Ask tutor', 'the author drawer heading must read Ask tutor, got: ' + headingText);
    });
  });
}

async function instantSwitchesAndNoFade(browser, root, env) {
  await withServer(root, env, 'vault-w3b3-motion', seedVocabVault, async (server) => {
    await withPage(browser, server, async (page) => {
      await page.getByTestId('nav-topics').click();
      await visibleLocator(page.getByTestId('topics-view'), 15000, 'topics-view');
      await visibleLocator(page.getByTestId('skill-dag'), 15000, 'skill-dag');
      const nav = await page.evaluate(() =>
        Array.from(document.querySelectorAll('.nav-tab')).map((el) => getComputedStyle(el).transitionDuration),
      );
      assert.ok(nav.length > 0, 'expected at least one .nav-tab on the Topics tab');
      for (const duration of nav) {
        assert.equal(duration, '0s', '.nav-tab must switch instantly, got transition-duration ' + duration);
      }
      const dag = await page.evaluate(() => {
        const el = document.querySelector('.skill-dag');
        if (el === null) return null;
        const style = getComputedStyle(el);
        return { animationName: style.animationName, transitionDuration: style.transitionDuration };
      });
      assert.notEqual(dag, null, '.skill-dag must be rendered');
      assert.equal(
        dag.animationName,
        'none',
        '.skill-dag must not fade in with an animation, got animation-name ' + dag.animationName,
      );
      assert.equal(
        dag.transitionDuration,
        '0s',
        '.skill-dag must not fade in with a transition, got transition-duration ' + dag.transitionDuration,
      );
    });
  });
}

async function timerPopoverOrigin(browser, root, env) {
  await withServer(root, env, 'vault-w3b3-timer', seedVocabVault, async (server) => {
    await withPage(browser, server, async (page) => {
      await page.getByTestId('focus-timer-btn').click();
      const popover = await visibleLocator(page.getByTestId('focus-popover'), 10000, 'focus-popover');
      await delay(200);
      const info = await popover.evaluate((el) => {
        const style = getComputedStyle(el);
        const rect = el.getBoundingClientRect();
        return { origin: style.transformOrigin, width: rect.width, height: rect.height };
      });
      const tokens = info.origin.trim().split(/\s+/);
      assert.ok(tokens.length >= 2, 'expected a two-value transform-origin, got ' + info.origin);
      let xToken = tokens[0];
      let yToken = tokens[1];
      if (/^(top|bottom|center)$/.test(xToken) && /^(left|right|center)$/.test(yToken)) {
        const swap = xToken;
        xToken = yToken;
        yToken = swap;
      }
      const ratio = (token, size, upperKeyword, lowerKeyword) => {
        if (token === upperKeyword) return 1;
        if (token === lowerKeyword) return 0;
        if (token === 'center') return 0.5;
        if (token.endsWith('%')) return Number(token.slice(0, -1)) / 100;
        if (token.endsWith('px')) return size > 0 ? Number(token.slice(0, -2)) / size : NaN;
        const value = Number(token);
        return Number.isFinite(value) && size > 0 ? value / size : NaN;
      };
      const xRatio = ratio(xToken, info.width, 'right', 'left');
      const yRatio = ratio(yToken, info.height, 'bottom', 'top');
      assert.ok(
        Number.isFinite(xRatio) && xRatio >= 0.9,
        'the timer popover must grow from its right edge, origin ' + info.origin + ' width ' + info.width,
      );
      assert.ok(
        Number.isFinite(yRatio) && yRatio <= 0.1,
        'the timer popover must grow from its top edge, origin ' + info.origin + ' height ' + info.height,
      );
    });
  });
}

async function reducedMotionSvgTransforms(browser, root, env) {
  await withServer(root, env, 'vault-w3b3-reduced', seedVocabVault, async (server) => {
    await withPage(
      browser,
      server,
      async (page) => {
        await page.getByTestId('nav-topics').click();
        await visibleLocator(page.getByTestId('topics-view'), 15000, 'topics-view');
        await visibleLocator(page.getByTestId('skill-dag'), 15000, 'skill-dag');
        await delay(400);
        const result = await page.evaluate(() => {
          const svg = document.querySelector('.skill-dag');
          const node = svg === null ? null : svg.querySelector('.dag-node');
          if (node === null) return { error: 'no .dag-node in the skill map' };
          const original = node.getAttribute('transform');
          const before = node.getBoundingClientRect();
          node.setAttribute('transform', 'translate(40 30)');
          const after = node.getBoundingClientRect();
          const computed = window.getComputedStyle(node).transform;
          const attr = node.getAttribute('transform');
          if (original === null) node.removeAttribute('transform');
          else node.setAttribute('transform', original);
          return { attr, computed, dx: after.x - before.x, dy: after.y - before.y };
        });
        assert.equal(result.error, undefined, result.error);
        assert.equal(result.attr, 'translate(40 30)', 'the SVG skill node transform attribute must stay intact');
        assert.notEqual(
          result.computed,
          'none',
          'reduced motion must not wipe SVG transforms through a global transform: none rule',
        );
        assert.ok(
          Math.abs(result.dx - 40) <= 1.5 && Math.abs(result.dy - 30) <= 1.5,
          'the SVG skill node transform must still position the node under reduced motion, got dx ' +
            result.dx +
            ' dy ' +
            result.dy,
        );
      },
      { viewport: VIEWPORT, reducedMotion: 'reduce' },
    );
  });
}

const CHECKS = [
  ['W3B3.1 CSS contract: motion tokens, no transition: all, no drawer backdrop blur', staticCssContract],
  ['W3B3.2 source contract: drawer EXIT_MS 180 and no smooth scrolling in TopicsView', staticSourceContract],
  ['W3B3.3 Today strip counts skills without skipped and shows no engine terms', todayVocab],
  ['W3B3.4 Topics chips and inspector use plain skill vocabulary and hide numbers in details', topicsVocab],
  ['W3B3.5 Progress visible surface shows plain labels and no engine terms with details closed', progressVocab],
  ['W3B3.6 Answer form confidence buttons read Guessed, Unsure, Sure with stable test ids', confidenceLabels],
  ['W3B3.7 Ask tutor drawer heading reads Ask tutor', askTutorHeading],
  ['W3B3.8 nav tabs and skill map switch without transitions or fade-in', instantSwitchesAndNoFade],
  ['W3B3.9 timer popover transform-origin is anchored top right', timerPopoverOrigin],
  ['W3B3.10 reduced motion keeps SVG skill-map transform attributes working', reducedMotionSvgTransforms],
];

async function main() {
  const root = fs.mkdtempSync(path.join(os.tmpdir(), 'edu4self-wave3b3-'));
  let browser = null;
  let env = null;
  let setupError = null;
  try {
    fs.mkdirSync(path.join(root, 'cfg'), { recursive: true });
    const fake = writeFakeClaude(path.join(root, 'bin'));
    env = buildEnv(root, fake);
    browser = await launchBrowser();
  } catch (error) {
    setupError = error;
  }

  let passed = 0;
  if (setupError) {
    for (const [name] of CHECKS) {
      console.log('FAIL ' + name + ': harness: ' + reasonOf(setupError));
    }
  } else {
    for (const [name, check] of CHECKS) {
      try {
        await check(browser, root, env);
        passed += 1;
        console.log('PASS ' + name);
      } catch (error) {
        console.log('FAIL ' + name + ': ' + reasonOf(error));
      }
    }
  }
  fs.rmSync(root, { recursive: true, force: true });
  console.log(passed + '/' + CHECKS.length + ' PASS');
  if (passed !== CHECKS.length) process.exitCode = 1;
}

await run(main);
