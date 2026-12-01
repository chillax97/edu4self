import type { FocusBlock } from "./types";

const WEEKDAY_KEYS = ["sun", "mon", "tue", "wed", "thu", "fri", "sat"] as const;

function shiftDay(iso: string, delta: number): string {
  const parts = iso.split("-");
  const year = Number(parts[0] ?? "0");
  const month = Number(parts[1] ?? "1");
  const day = Number(parts[2] ?? "1");
  const date = new Date(Date.UTC(year, month - 1, day));
  date.setUTCDate(date.getUTCDate() + delta);
  return date.toISOString().slice(0, 10);
}

function weekdayKey(iso: string): string {
  const parts = iso.split("-");
  const year = Number(parts[0] ?? "0");
  const month = Number(parts[1] ?? "1");
  const day = Number(parts[2] ?? "1");
  const date = new Date(Date.UTC(year, month - 1, day));
  return WEEKDAY_KEYS[date.getUTCDay()] ?? "";
}

function blockDays(blocks: FocusBlock[]): Set<string> {
  const days = new Set<string>();
  for (const block of blocks) {
    const key = (block.ts ?? block.started ?? "").slice(0, 10);
    if (key.length === 10) days.add(key);
  }
  return days;
}

export function computeStreak(blocks: FocusBlock[], restDays: string[], today: string): number {
  const active = blockDays(blocks);
  const rest = new Set(restDays.map((day) => day.toLowerCase()));
  let count = 0;
  let cursor = today;
  for (let step = 0; step < 400; step += 1) {
    const present = active.has(cursor);
    const isRest = rest.has(weekdayKey(cursor));
    if (present) {
      count += 1;
    } else if (cursor !== today && !isRest) {
      break;
    }
    cursor = shiftDay(cursor, -1);
  }
  return count;
}

function joinedRun(from: string, to: string, rest: Set<string>): boolean {
  let cursor = shiftDay(from, 1);
  while (cursor < to) {
    if (!rest.has(weekdayKey(cursor))) return false;
    cursor = shiftDay(cursor, 1);
  }
  return true;
}

export function bestStreak(blocks: FocusBlock[], restDays: string[], today: string): number {
  const days = Array.from(blockDays(blocks)).sort();
  const rest = new Set(restDays.map((day) => day.toLowerCase()));
  let best = 0;
  let run = 0;
  let previous = "";
  for (const day of days) {
    if (run === 0 || !joinedRun(previous, day, rest)) {
      run = 1;
    } else {
      run += 1;
    }
    previous = day;
    if (run > best) best = run;
  }
  return Math.max(best, computeStreak(blocks, restDays, today));
}
