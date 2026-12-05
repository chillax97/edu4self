import { describe, expect, it } from "vitest";
import { dieProgress, kindColor, minutesOn, openingTab, tileModel, todayLine, weekDays } from "./today";
import type { BlockKind, FocusBlock } from "./types";

function block(overrides: Partial<FocusBlock> = {}): FocusBlock {
  return { ...overrides };
}

function kind(overrides: Partial<BlockKind> = {}): BlockKind {
  return { id: "kind", label: "Kind", color: "#123456", ...overrides };
}

describe("tileModel", () => {
  it("lays a 30-minute block then a 20-minute block end to end", () => {
    const blocks = [
      block({ ts: "2026-12-02T09:00:00+03:00", block: "lessons", minutes: 30 }),
      block({ ts: "2026-12-02T09:30:00+03:00", block: "reading", minutes: 20 }),
    ];
    expect(tileModel(blocks)).toEqual([
      { minutes: 25, parts: { lessons: 25 } },
      { minutes: 25, parts: { lessons: 5, reading: 20 } },
    ]);
  });

  it("returns no tiles when there are no counted blocks", () => {
    expect(tileModel([])).toEqual([]);
  });

  it("puts a block without a block id under free", () => {
    const blocks = [block({ ts: "2026-12-02T09:00:00+03:00", minutes: 25 })];
    expect(tileModel(blocks)).toEqual([{ minutes: 25, parts: { free: 25 } }]);
  });

  it("ignores zero, negative, missing and non-integer minutes", () => {
    const blocks = [
      block({ ts: "2026-12-02T09:00:00+03:00", block: "a", minutes: 0 }),
      block({ ts: "2026-12-02T09:00:00+03:00", block: "a", minutes: -10 }),
      block({ ts: "2026-12-02T09:00:00+03:00", block: "a" }),
      block({ ts: "2026-12-02T09:00:00+03:00", block: "a", minutes: 12.5 }),
    ];
    expect(tileModel(blocks)).toEqual([]);
  });

  it("keeps the counted blocks and drops the ignored ones", () => {
    const blocks = [
      block({ ts: "2026-12-02T09:00:00+03:00", block: "a", minutes: 0 }),
      block({ ts: "2026-12-02T09:10:00+03:00", block: "a", minutes: 10 }),
      block({ ts: "2026-12-02T09:20:00+03:00", block: "b", minutes: -1 }),
    ];
    expect(tileModel(blocks)).toEqual([{ minutes: 10, parts: { a: 10 } }]);
  });

  it("sorts blocks by ts, oldest first", () => {
    const blocks = [
      block({ ts: "2026-12-02T11:00:00+03:00", block: "b", minutes: 10 }),
      block({ ts: "2026-12-02T09:00:00+03:00", block: "a", minutes: 15 }),
    ];
    expect(tileModel(blocks)).toEqual([{ minutes: 25, parts: { a: 15, b: 10 } }]);
  });

  it("uses started for order when ts is missing", () => {
    const blocks = [
      block({ started: "2026-12-02T10:00:00+03:00", block: "later", minutes: 5 }),
      block({ started: "2026-12-02T08:00:00+03:00", block: "first", minutes: 20 }),
    ];
    expect(tileModel(blocks)).toEqual([{ minutes: 25, parts: { first: 20, later: 5 } }]);
  });
});

describe("dieProgress", () => {
  it("reports 13 full tiles plus a 10-minute tile as die 1, 13 etched, 0 won, 14 tiles", () => {
    const blocks: FocusBlock[] = [];
    for (let index = 0; index < 13; index += 1) {
      blocks.push(
        block({ ts: `2026-12-02T${String(index).padStart(2, "0")}:00:00+03:00`, block: "lessons", minutes: 25 }),
      );
    }
    blocks.push(block({ ts: "2026-12-02T20:00:00+03:00", block: "lessons", minutes: 10 }));

    const progress = dieProgress(blocks);
    expect(progress.number).toBe(1);
    expect(progress.etched).toBe(13);
    expect(progress.won).toBe(0);
    expect(progress.tiles).toHaveLength(14);
    expect(progress.tiles.every((tile, index) => index === 13 || tile.minutes === 25)).toBe(true);
    expect(progress.tiles[13]).toEqual({ minutes: 10, parts: { lessons: 10 } });
  });

  it("treats exactly 600 minutes as a won die with no current tiles", () => {
    const blocks: FocusBlock[] = [];
    for (let index = 0; index < 24; index += 1) {
      blocks.push(
        block({ ts: `2026-12-02T${String(index).padStart(2, "0")}:00:00+03:00`, block: "lessons", minutes: 25 }),
      );
    }

    const progress = dieProgress(blocks);
    expect(progress.number).toBe(2);
    expect(progress.etched).toBe(0);
    expect(progress.won).toBe(1);
    expect(progress.tiles).toEqual([]);
  });

  it("treats 610 minutes as a won die with one 10-minute tile", () => {
    const blocks: FocusBlock[] = [];
    for (let index = 0; index < 24; index += 1) {
      blocks.push(
        block({ ts: `2026-12-02T${String(index).padStart(2, "0")}:00:00+03:00`, block: "lessons", minutes: 25 }),
      );
    }
    blocks.push(block({ ts: "2026-12-03T00:00:00+03:00", block: "lessons", minutes: 10 }));

    const progress = dieProgress(blocks);
    expect(progress.number).toBe(2);
    expect(progress.etched).toBe(0);
    expect(progress.won).toBe(1);
    expect(progress.tiles).toHaveLength(1);
    expect(progress.tiles[0]).toEqual({ minutes: 10, parts: { lessons: 10 } });
  });
});

describe("minutesOn", () => {
  it("sums only counted minutes on the given day", () => {
    const blocks = [
      block({ ts: "2026-12-02T09:00:00+03:00", block: "a", minutes: 10 }),
      block({ ts: "2026-12-02T10:00:00+03:00", block: "b", minutes: 15 }),
      block({ ts: "2026-12-01T09:00:00+03:00", block: "a", minutes: 50 }),
    ];
    expect(minutesOn(blocks, "2026-12-02")).toBe(25);
  });

  it("uses started for the day when ts is missing", () => {
    const blocks = [
      block({ started: "2026-12-02T08:00:00+03:00", block: "a", minutes: 10 }),
      block({ ts: "2026-12-03T09:00:00+03:00", block: "a", minutes: 20 }),
    ];
    expect(minutesOn(blocks, "2026-12-02")).toBe(10);
  });

  it("skips blocks with invalid minutes", () => {
    const blocks = [
      block({ ts: "2026-12-02T09:00:00+03:00", block: "a", minutes: 0 }),
      block({ ts: "2026-12-02T10:00:00+03:00", block: "a", minutes: -5 }),
      block({ ts: "2026-12-02T11:00:00+03:00", block: "a", minutes: 30.5 }),
      block({ ts: "2026-12-02T12:00:00+03:00", block: "a", minutes: 12 }),
    ];
    expect(minutesOn(blocks, "2026-12-02")).toBe(12);
  });
});

describe("weekDays", () => {
  it("marks Monday and Sunday of the week holding today", () => {
    const blocks = [
      block({ ts: "2026-11-30T09:00:00+03:00", block: "a", minutes: 10 }),
      block({ ts: "2026-12-06T09:00:00+03:00", block: "a", minutes: 10 }),
      block({ ts: "2026-11-29T09:00:00+03:00", block: "a", minutes: 10 }),
    ];
    expect(weekDays(blocks, "2026-12-02")).toEqual([
      true,
      false,
      false,
      false,
      false,
      false,
      true,
    ]);
  });

  it("returns all false for a week with no counted blocks", () => {
    expect(weekDays([], "2026-12-02")).toEqual([
      false,
      false,
      false,
      false,
      false,
      false,
      false,
    ]);
  });

  it("ignores blocks with invalid minutes", () => {
    const blocks = [
      block({ ts: "2026-12-01T09:00:00+03:00", block: "a", minutes: 0 }),
      block({ ts: "2026-12-02T09:00:00+03:00", block: "a", minutes: -3 }),
    ];
    expect(weekDays(blocks, "2026-12-02")).toEqual([
      false,
      false,
      false,
      false,
      false,
      false,
      false,
    ]);
  });
});

describe("todayLine", () => {
  it("joins the review count, unit title and focus progress with the dot separator", () => {
    expect(
      todayLine({ due: 3, unit: "Retrieval beats rereading", minutes: 25, goal: 120 }),
    ).toBe("3 to review · Retrieval beats rereading · 25 of 120 focus minutes today");
  });

  it("drops the review part when nothing is due", () => {
    expect(todayLine({ due: 0, unit: "Retrieval beats rereading", minutes: 0, goal: 120 })).toBe(
      "Retrieval beats rereading · 0 of 120 focus minutes today",
    );
  });

  it("drops the unit part when there is no unit title", () => {
    expect(todayLine({ due: 2, unit: null, minutes: 10, goal: 60 })).toBe(
      "2 to review · 10 of 60 focus minutes today",
    );
  });

  it("drops the unit part when the title is blank", () => {
    expect(todayLine({ due: 0, unit: "  ", minutes: 10, goal: 60 })).toBe(
      "10 of 60 focus minutes today",
    );
  });

  it("drops the focus part when there is no goal", () => {
    expect(todayLine({ due: 1, unit: "Fractions", minutes: 40, goal: 0 })).toBe(
      "1 to review · Fractions",
    );
  });

  it("returns an empty line when no part has anything in it", () => {
    expect(todayLine({ due: 0, unit: null, minutes: 0, goal: 0 })).toBe("");
  });
});

describe("openingTab", () => {
  it("opens on Warm-up Recall when questions are due", () => {
    expect(openingTab({ questions: [{ id: "q", q: "Question", from: "task" }] })).toBe("recall");
  });

  it("opens on Active Unit when nothing is due", () => {
    expect(openingTab({ questions: [] })).toBe("unit");
  });
});

describe("kindColor", () => {
  it("returns a hex colour as is", () => {
    const kinds = [kind({ id: "probe", color: "#ff0000" })];
    expect(kindColor(kinds, "probe")).toBe("#ff0000");
  });

  it("maps a token colour to its custom property", () => {
    const kinds = [kind({ id: "reading", color: "reading" })];
    expect(kindColor(kinds, "reading")).toBe("var(--kind-reading)");
  });

  it("falls back to the probe token for an unknown kind id", () => {
    expect(kindColor([], "missing")).toBe("var(--kind-probe)");
  });
});
