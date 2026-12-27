import assert from 'node:assert/strict';
import fs from 'node:fs';
import os from 'node:os';
import path from 'node:path';
import { fileURLToPath } from 'node:url';
import { freePort, initVault, launchBrowser, run, startServer, stopServer } from './harness.mjs';

const HERE = path.dirname(fileURLToPath(import.meta.url));
const REPO = path.resolve(HERE, '..', '..');
const VIEWPORT = { width: 1440, height: 900 };
const STUB_DELAY = 1500;

const EXPECTED_HEADLINE = 'Welcome. Try the loop once with the example lesson.';
const EXPECTED_BODY =
  'Open the lesson on the Today page, read the lesson, then answer the questions from memory and press Check answer. When you want a real topic, press Ask tutor and choose New topic.';
const OLD_CONTROLS = [/Submit answers/i, /✦/, /\+ New topic/i, /Lesson 01/i];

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

function localDate(offset) {
  const date = new Date();
  date.setDate(date.getDate() + offset);
  const pad = (value) => String(value).padStart(2, '0');
  return date.getFullYear() + '-' + pad(date.getMonth() + 1) + '-' + pad(date.getDate());
}

const FAKE_SOURCE = `
import { writeSync } from "node:fs";
const args = process.argv.slice(2);
const out = (value) => { writeSync(1, JSON.stringify(value) + "\\n"); process.exit(0); };
if (args.includes("--help") || args.includes("-h")) { writeSync(1, "Usage: claude [options]\\n"); process.exit(0); }
if (args.includes("--version")) { writeSync(1, "fake-claude 1.0.0\\n"); process.exit(0); }
if (args[0] === "auth" && args[1] === "status") { out({ loggedIn: true }); }
const envelope = (structured_output) => ({ type: "result", subtype: "success", is_error: false, session_id: "e2e", structured_output });
setTimeout(() => out(envelope({ probe: "What changes when you close the book?", done: false })), ${STUB_DELAY});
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

function setCoach(vault, coach) {
  const file = path.join(vault, '_system', 'state.json');
  const state = JSON.parse(fs.readFileSync(file, 'utf8'));
  state.coach = coach;
  fs.writeFileSync(file, JSON.stringify(state, null, 1) + '\n');
}

async function withServer(root, env, name, prepare, fn) {
  const vault = path.join(root, name);
  const port = await freePort();
  initVault(vault, port, env, { name: 'Kim' });
  if (prepare) prepare(vault);
  const server = await startServer(vault, port, env);
  try {
    return await fn({ vault, port, url: base(port) });
  } finally {
    await stopServer(server);
  }
}

async function withPage(browser, server, options, fn) {
  const context = await browser.newContext(options);
  try {
    const page = await context.newPage();
    await page.goto(server.url, { waitUntil: 'load' });
    return await fn(page, context);
  } finally {
    await context.close().catch(() => {});
  }
}

function watchPage(page) {
  const errors = [];
  page.on('console', (message) => {
    if (message.type() === 'error') errors.push(message.text());
  });
  page.on('pageerror', (error) => {
    errors.push(String(error));
  });
  return errors;
}

async function waitForSession(page) {
  const strip = page.getByTestId('today-status-strip');
  await strip.waitFor({ state: 'visible', timeout: 30000 });
  return strip;
}

async function coachCard(page) {
  return page.evaluate(() => {
    const root = document.querySelector('[data-testid="coach-note"]');
    if (!root) return null;
    const probe = document.createElement('span');
    probe.style.color = 'var(--ink-muted)';
    document.body.appendChild(probe);
    const muted = window.getComputedStyle(probe).color;
    probe.remove();
    const visible = (el) => {
      const rect = el.getBoundingClientRect();
      if (rect.width <= 0 || rect.height <= 0) return false;
      for (let node = el; node !== null; node = node.parentElement) {
        const style = window.getComputedStyle(node);
        if (style.display === 'none' || style.visibility === 'hidden' || Number(style.opacity) <= 0) return false;
      }
      return true;
    };
    const read = (el) => {
      const style = window.getComputedStyle(el);
      const rect = el.getBoundingClientRect();
      let faded = 1;
      let mutedClass = false;
      for (let node = el; node !== null; node = node.parentElement) {
        const nodeStyle = window.getComputedStyle(node);
        faded *= Number(nodeStyle.opacity);
        if (String(node.className || '').split(/\s+/).includes('muted')) mutedClass = true;
        if (node === root) break;
      }
      return {
        text: (el.textContent || '').trim(),
        tag: el.tagName.toLowerCase(),
        className: String(el.className || ''),
        color: style.color,
        fontWeight: style.fontWeight,
        opacity: faded,
        display: style.display,
        mutedClass,
        visible: visible(el),
        rect: { top: rect.top, bottom: rect.bottom, left: rect.left, right: rect.right, width: rect.width, height: rect.height },
      };
    };
    const box = root.getBoundingClientRect();
    const leaves = Array.from(root.querySelectorAll('*')).filter(
      (el) => el.children.length === 0 && (el.textContent || '').trim() !== '',
    );
    return {
      visible: visible(root),
      rect: { top: box.top, bottom: box.bottom, left: box.left, right: box.right, width: box.width, height: box.height },
      muted,
      leaves: leaves.map(read),
    };
  });
}

function leafFor(card, text) {
  return card.leaves.find((leaf) => leaf.text === text) || null;
}

function isBold(weight) {
  const numeric = weight === 'bold' ? 700 : Number(weight);
  return Number.isFinite(numeric) && numeric >= 600;
}

const COACH = {
  date: localDate(0),
  headline: 'A quiet note for today',
  body: 'Start with the lesson you left open, then recall it without notes.',
  voices: [
    { voice: 'regular', text: 'The bar is open. What are we learning?' },
    { voice: 'coach', text: 'One small step beats a perfect plan.' },
  ],
};

async function coachNoteToday(browser, root, env) {
  await withServer(root, env, 'vault-s4-today', (vault) => setCoach(vault, COACH), async (server) => {
    await withPage(browser, server, { viewport: VIEWPORT }, async (page) => {
      watchPage(page);
      const strip = await waitForSession(page);
      await waitUntil(async () => (await coachCard(page)) !== null, 20000, 100, 'coach-note');
      const card = await coachCard(page);
      assert.ok(card.visible, 'the coach note must be visible');
      const stripBox = await strip.boundingBox();
      assert.ok(stripBox, 'the status strip must have a box');
      assert.ok(
        card.rect.bottom <= stripBox.y + 1,
        'the coach note must sit above the status strip; note bottom ' + card.rect.bottom + ' px, strip top ' + stripBox.y + ' px',
      );
      const headline = leafFor(card, COACH.headline);
      assert.ok(headline, 'the headline must be shown verbatim inside coach-note');
      assert.ok(headline.visible, 'the headline must be visible');
      assert.ok(isBold(headline.fontWeight), 'the headline must be bold, got weight ' + headline.fontWeight);
      const body = leafFor(card, COACH.body);
      assert.ok(body, 'the body must be shown verbatim inside coach-note');
      assert.ok(body.visible, 'the body must be visible');
      assert.ok(
        body.rect.top >= headline.rect.bottom - 2,
        'the body must sit under the headline; body top ' + body.rect.top + ' px, headline bottom ' + headline.rect.bottom + ' px',
      );
      let previousTop = body.rect.top;
      for (const voice of COACH.voices) {
        const line = leafFor(card, voice.text);
        assert.ok(line, 'voice text must be shown verbatim: ' + voice.text);
        assert.ok(line.visible, 'voice line must be visible: ' + voice.text);
        assert.ok(
          line.rect.top >= previousTop - 2,
          'each voice must be its own line under the body: ' + voice.text,
        );
        assert.ok(
          line.mutedClass || line.color === card.muted || line.opacity < 1,
          'voice lines must be muted: ' + voice.text + ' color ' + line.color,
        );
        previousTop = line.rect.top;
      }
    });
  });
}

async function hiddenUntilDateChanges(browser, root, env) {
  await withServer(root, env, 'vault-s4-hide', (vault) => setCoach(vault, COACH), async (server) => {
    await withPage(browser, server, { viewport: VIEWPORT }, async (page) => {
      watchPage(page);
      await waitForSession(page);
      await waitUntil(async () => (await coachCard(page)) !== null, 20000, 100, 'coach-note');
      assert.ok((await coachCard(page)).visible, 'the coach note must start visible');
      const hide = page.locator('[data-testid="coach-note"] button').filter({ hasText: /^\s*Hide\s*$/ });
      assert.ok((await hide.count()) > 0, 'coach-note must contain a Hide button');
      await hide.first().click();
      await waitUntil(async () => {
        const card = await coachCard(page);
        return card === null || !card.visible;
      }, 5000, 100, 'coach note to hide after Hide');
      const stored = await page.evaluate(() => {
        const out = {};
        for (let index = 0; index < window.localStorage.length; index += 1) {
          const key = window.localStorage.key(index);
          out[key] = window.localStorage.getItem(key);
        }
        return out;
      });
      assert.ok(
        Object.values(stored).some((value) => typeof value === 'string' && value.includes(COACH.date)),
        'the hidden coach date must be remembered in localStorage; stored ' + JSON.stringify(stored),
      );
      await page.reload({ waitUntil: 'load' });
      await waitForSession(page);
      await delay(1000);
      const afterReload = await coachCard(page);
      assert.ok(
        afterReload === null || !afterReload.visible,
        'a reload on the same coach date must keep the note hidden',
      );
      const tomorrow = { ...COACH, date: localDate(-1), body: 'A new day, a fresh note.' };
      setCoach(server.vault, tomorrow);
      await delay(300);
      await page.reload({ waitUntil: 'load' });
      await waitForSession(page);
      await waitUntil(async () => {
        const card = await coachCard(page);
        return card !== null && card.visible && leafFor(card, tomorrow.body) !== null;
      }, 20000, 100, 'coach note to return after its date changes');
    });

    const context = await browser.newContext({ viewport: VIEWPORT });
    try {
      await context.addInitScript(() => {
        Object.defineProperty(window, 'localStorage', {
          configurable: true,
          get() {
            throw new Error('localStorage is blocked in this test');
          },
        });
      });
      const page = await context.newPage();
      const pageErrors = watchPage(page);
      await page.goto(server.url, { waitUntil: 'load' });
      await waitForSession(page);
      await waitUntil(async () => (await coachCard(page)) !== null, 20000, 100, 'coach-note with blocked localStorage');
      assert.ok((await coachCard(page)).visible, 'blocked localStorage must not stop the note from showing');
      const hide = page.locator('[data-testid="coach-note"] button').filter({ hasText: /^\s*Hide\s*$/ });
      if ((await hide.count()) > 0) await hide.first().click();
      await delay(500);
      assert.equal(pageErrors.length, 0, 'blocked localStorage must not raise a page error: ' + pageErrors.join(' | '));
    } finally {
      await context.close().catch(() => {});
    }
  });
}

async function oldNoteHidden(browser, root, env) {
  const old = {
    date: localDate(-2),
    headline: 'An old note that must stay away',
    body: 'This note is older than yesterday and must not be shown.',
    voices: [{ voice: 'regular', text: 'An old voice line.' }],
  };
  await withServer(root, env, 'vault-s4-old', (vault) => setCoach(vault, old), async (server) => {
    await withPage(browser, server, { viewport: VIEWPORT }, async (page) => {
      watchPage(page);
      await waitForSession(page);
      await delay(1500);
      const card = await coachCard(page);
      assert.ok(
        card === null || !card.visible,
        'a coach note dated before yesterday must not be shown',
      );
      const text = await page.evaluate(() => document.body.innerText);
      assert.ok(!text.includes(old.headline), 'the stale headline must not appear anywhere on the page');
    });
  });
}

async function templateCoachText(browser, root, env) {
  const templatePath = path.join(REPO, 'template', '_system', 'state.json');
  const template = JSON.parse(fs.readFileSync(templatePath, 'utf8'));
  const coach = template.coach || {};
  assert.equal(coach.headline, EXPECTED_HEADLINE, 'template coach headline must be the new text');
  assert.equal(coach.body, EXPECTED_BODY, 'template coach body must be the new text');
  const written = String(coach.headline || '') + ' ' + String(coach.body || '');
  for (const pattern of OLD_CONTROLS) {
    assert.ok(!pattern.test(written), 'template coach text must not mention v1 controls: ' + pattern);
  }
  await withServer(root, env, 'vault-s4-template', null, async (server) => {
    const response = await fetch(server.url + 'api/state', { signal: AbortSignal.timeout(20000) });
    assert.equal(response.status, 200, 'GET /api/state must return 200');
    const payload = await response.json();
    const served = payload && payload.state && payload.state.coach ? payload.state.coach : {};
    assert.equal(served.headline, EXPECTED_HEADLINE, 'a fresh vault must serve the new coach headline');
    assert.equal(served.body, EXPECTED_BODY, 'a fresh vault must serve the new coach body');
  });
}

const CHECKS = [
  { name: 'S4 1 coach note above the phase pills', needsBrowser: true, run: coachNoteToday },
  { name: 'S4 2 Hide keeps the note away until its date changes', needsBrowser: true, run: hiddenUntilDateChanges },
  { name: 'S4 3 a note older than yesterday is not shown', needsBrowser: true, run: oldNoteHidden },
  { name: 'S4 4 template coach note uses the new lesson and tutor wording', needsBrowser: false, run: templateCoachText },
];

async function main() {
  const root = fs.mkdtempSync(path.join(os.tmpdir(), 'edu4self-coach-note-'));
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

  let passed = 0;
  for (const check of CHECKS) {
    if (check.needsBrowser && setupError) {
      console.log('FAIL ' + check.name + ': harness: ' + reasonOf(setupError));
      continue;
    }
    try {
      await check.run(browser, root, env);
      passed += 1;
      console.log('PASS ' + check.name);
    } catch (error) {
      console.log('FAIL ' + check.name + ': ' + reasonOf(error));
    }
  }
  fs.rmSync(root, { recursive: true, force: true });
  console.log(passed + '/' + CHECKS.length + ' PASS');
  if (passed !== CHECKS.length) process.exitCode = 1;
}

await run(main);
