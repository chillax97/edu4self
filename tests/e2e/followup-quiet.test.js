import { test, before, after, beforeEach } from "node:test";
import assert from "node:assert/strict";
import fs from "node:fs";
import path from "node:path";
import { makeVault, freePort, startServer, stopServer, launch, closeBrowser, openPage, closePage, readJSON } from "./harness.js";

const Q = "You said plants need light. What do they make with it?";
const TASK = "hlw-lesson-01", TOPIC = "how-learning-works";
let v, server, browser, STATE0, INBOX, STATE, GRADES;

before(async () => {
  v = makeVault("Tester");
  STATE = path.join(v.vault, "_system", "state.json");
  INBOX = path.join(v.vault, "_system", "inbox.jsonl");
  GRADES = path.join(v.vault, "_system", "grades.jsonl");
  STATE0 = readJSON(STATE);
  server = await startServer(v, await freePort());
  browser = await launch();
});
after(async () => {
  await closeBrowser(browser);
  await stopServer(server);
  fs.rmSync(v.dir, { recursive: true, force: true });
});
beforeEach(() => {
  fs.writeFileSync(INBOX, "");
  fs.writeFileSync(GRADES, "");
});

function graded({ task = TASK, followUp = true, more = [], only = false } = {}) {
  const st = structuredClone(STATE0);
  const lines = [{ id: "ans1", ts: "2026-01-02T10:00:00+00:00", topic: TOPIC, task, kind: "answers", title: "t",
    fields: { "1. Q": "light" }, note: "", honor: false, confidence: "shaky" }];
  const grades = [{
    type: "grade", id: "g-ans1", ts: "2026-01-02T10:05:00+00:00", answered: "2026-01-02T10:00:00+00:00",
    topic: TOPIC, task, kind: "answers", attempt: "ans1", honor: false,
    title: followUp ? "Almost: one question first" : "Not yet", detail: "Close.", passed: false,
    questions: [], ...(followUp ? { follow_up: { q: `${task}#1`, point: "1a", text: Q } } : {}),
  }];
  if (only) {
    const others = st.topics[0].queue.filter((x) => x.id !== task).map((x) => x.id);
    grades.push({ type: "legacy_topic", id: `legacy-${TOPIC}`, ts: "2026-01-01T00:00:00+00:00", topic: TOPIC, regions: [], done: others });
  }
  for (const m of more) {
    lines.push(m.entry);
    if (m.grade) {
      grades.push({
        type: "grade", id: `g-${m.entry.id}`, ts: `${m.grade.date}T10:05:00+00:00`,
        answered: m.entry.ts, topic: TOPIC, task: m.entry.task || task, kind: m.entry.kind,
        attempt: m.entry.id, honor: false, title: m.grade.title, detail: m.grade.detail || "",
        passed: !!m.grade.evidence, questions: [],
      });
    }
  }
  fs.writeFileSync(STATE, JSON.stringify(st, null, 2));
  fs.writeFileSync(INBOX, lines.map((l) => JSON.stringify(l) + "\n").join(""));
  fs.writeFileSync(GRADES, grades.map((g) => JSON.stringify(g) + "\n").join(""));
}

const openBar = async () => {
  const page = await openPage(browser, server.url, { view: "bar", room: "front" });
  await page.waitForSelector('.room [data-slot="replies"] .bx-r');
  return page;
};

const openLessonMove = (page) => page.evaluate(() => {
  const e = [...document.querySelectorAll('.room [data-slot="replies"] .bx-r')].find((x) => x.textContent.trim().startsWith("Open lesson"));
  if (!e) return null;
  const s = getComputedStyle(e);
  return { text: e.textContent.trim(), bg: s.backgroundColor, line: s.textDecorationLine };
});

const formState = (page) => page.evaluate(() => {
  const f = document.querySelector(".room form.followup");
  if (!f) return null;
  const r = f.getBoundingClientRect(), s = getComputedStyle(f);
  return { visible: r.width > 0 && r.height > 0 && s.visibility !== "hidden" && !f.closest("[hidden]"),
    button: !!f.querySelector("button[type=submit]") };
});

test("with a follow-up open, the Open lesson move is a quiet link and the reply is the only filled action", async () => {
  graded();
  const page = await openBar();
  await page.waitForSelector(".room form.followup button[type=submit]");
  const move = await openLessonMove(page);
  assert.ok(move, "there is an Open lesson move");
  assert.ok(move.bg === "rgba(0, 0, 0, 0)" || move.bg === "transparent", `Open lesson is not a filled button: ${JSON.stringify(move)}`);
  assert.match(move.line, /underline/, `Open lesson is underlined: ${JSON.stringify(move)}`);
  assert.deepEqual(await formState(page), { visible: true, button: true });
  assert.deepEqual(page.errors, []);
  await closePage(page);
});

test("without a follow-up, the Open lesson move stays a filled button", async () => {
  graded({ followUp: false });
  const page = await openBar();
  const move = await openLessonMove(page);
  assert.ok(move, "there is an Open lesson move");
  assert.ok(move.bg !== "rgba(0, 0, 0, 0)" && move.bg !== "transparent", `Open lesson stays filled: ${JSON.stringify(move)}`);
  assert.equal(await page.$(".room form.followup"), null);
  assert.deepEqual(page.errors, []);
  await closePage(page);
});
