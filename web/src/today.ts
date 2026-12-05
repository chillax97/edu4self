import type { BlockKind, FocusBlock, RecallState } from "./types";

export const TILE_MIN = 25;
export const DIE_TILES = 24;

export interface Tile {
  minutes: number;
  parts: Record<string, number>;
}

export interface DieProgress {
  number: number;
  etched: number;
  won: number;
  tiles: Tile[];
}

const KIND_TOKENS = new Set([
  "lesson",
  "probe",
  "checkpoint",
  "reading",
  "project",
  "mock",
  "coral",
  "amber",
  "green",
]);

function dayOf(block: FocusBlock): string {
  return (block.ts ?? block.started ?? "").slice(0, 10);
}

function counted(block: FocusBlock): boolean {
  const minutes = block.minutes;
  return typeof minutes === "number" && Number.isInteger(minutes) && minutes > 0;
}

function ordered(blocks: FocusBlock[]): FocusBlock[] {
  return blocks
    .filter(counted)
    .sort((a, b) => (a.ts ?? a.started ?? "").localeCompare(b.ts ?? b.started ?? ""));
}

export function tileModel(blocks: FocusBlock[]): Tile[] {
  const tiles: Tile[] = [];
  let current: Tile | null = null;
  for (const block of ordered(blocks)) {
    let remaining = block.minutes ?? 0;
    const kind = block.block ?? "free";
    while (remaining > 0) {
      if (current === null) current = { minutes: 0, parts: {} };
      const take = Math.min(TILE_MIN - current.minutes, remaining);
      current.minutes += take;
      current.parts[kind] = (current.parts[kind] ?? 0) + take;
      remaining -= take;
      if (current.minutes === TILE_MIN) {
        tiles.push(current);
        current = null;
      }
    }
  }
  if (current !== null) tiles.push(current);
  return tiles;
}

export function dieProgress(blocks: FocusBlock[]): DieProgress {
  const tiles = tileModel(blocks);
  const full = tiles.filter((tile) => tile.minutes === TILE_MIN).length;
  const won = Math.floor(full / DIE_TILES);
  const etched = full - DIE_TILES * won;
  return {
    number: won + 1,
    etched,
    won,
    tiles: tiles.slice(won * DIE_TILES, won * DIE_TILES + DIE_TILES),
  };
}

export function minutesOn(blocks: FocusBlock[], day: string): number {
  let total = 0;
  for (const block of blocks) {
    if (!counted(block)) continue;
    if (dayOf(block) !== day) continue;
    total += block.minutes ?? 0;
  }
  return total;
}

function shiftDay(iso: string, delta: number): string {
  const [year, month, day] = iso.split("-").map(Number);
  const date = new Date(Date.UTC(year ?? 0, (month ?? 1) - 1, day ?? 1));
  date.setUTCDate(date.getUTCDate() + delta);
  return date.toISOString().slice(0, 10);
}

export function weekDays(blocks: FocusBlock[], today: string): boolean[] {
  const present = new Set<string>();
  for (const block of blocks) {
    if (counted(block)) present.add(dayOf(block));
  }
  const [year, month, day] = today.split("-").map(Number);
  const date = new Date(Date.UTC(year ?? 0, (month ?? 1) - 1, day ?? 1));
  const monday = (date.getUTCDay() + 6) % 7;
  const start = shiftDay(today, -monday);
  return Array.from({ length: 7 }, (_, index) => present.has(shiftDay(start, index)));
}

export function kindColor(kinds: BlockKind[], id: string): string {
  const color = kinds.find((kind) => kind.id === id)?.color;
  if (color !== undefined && /^#[0-9a-fA-F]{6}$/.test(color)) return color;
  if (color !== undefined && KIND_TOKENS.has(color)) return `var(--kind-${color})`;
  return "var(--kind-probe)";
}

export interface TodayLineInput {
  due: number;
  unit: string | null;
  minutes: number;
  goal: number;
}

export function todayLine(input: TodayLineInput): string {
  const parts: string[] = [];
  if (input.due > 0) parts.push(`${input.due} to review`);
  const unit = input.unit?.trim() ?? "";
  if (unit !== "") parts.push(unit);
  if (input.goal > 0) parts.push(`${input.minutes} of ${input.goal} focus minutes today`);
  return parts.join(" · ");
}

export function openingTab(recall: Pick<RecallState, "questions">): "recall" | "unit" {
  return recall.questions.length > 0 ? "recall" : "unit";
}
