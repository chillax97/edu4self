import { describe, expect, it } from "vitest";
import { computeStreak } from "./streak";
import type { FocusBlock } from "./types";

function block(day: string, extra: Partial<FocusBlock> = {}): FocusBlock {
  return { ts: `${day}T09:00:00Z`, ...extra };
}

describe("computeStreak", () => {
  it("returns 0 when there are no blocks", () => {
    expect(computeStreak([], [], "2026-12-01")).toBe(0);
    expect(computeStreak([], ["sat", "sun"], "2026-12-01")).toBe(0);
    expect(computeStreak([], ["tue"], "2026-12-01")).toBe(0);
  });

  it("counts a block today as one", () => {
    expect(computeStreak([block("2026-12-01")], [], "2026-12-01")).toBe(1);
  });

  it("counts several blocks on the same day once", () => {
    const blocks = [
      block("2026-12-01", { block: "read" }),
      block("2026-12-01", { block: "probe" }),
      block("2026-12-01", { block: "review" }),
    ];
    expect(computeStreak(blocks, [], "2026-12-01")).toBe(1);
  });

  it("counts a single block yesterday when today is empty", () => {
    expect(computeStreak([block("2026-11-30")], [], "2026-12-01")).toBe(1);
  });

  it("gives 3 for today empty after a 3-day run", () => {
    const blocks = [block("2026-11-30"), block("2026-11-29"), block("2026-11-28")];
    expect(computeStreak(blocks, [], "2026-12-01")).toBe(3);
  });

  it("gives 4 for a block today after a 3-day run", () => {
    const blocks = [
      block("2026-12-01"),
      block("2026-11-30"),
      block("2026-11-29"),
      block("2026-11-28"),
    ];
    expect(computeStreak(blocks, [], "2026-12-01")).toBe(4);
  });

  it("gives 0 when yesterday is an empty non-rest day after an older run", () => {
    const blocks = [block("2026-11-29"), block("2026-11-28"), block("2026-11-27")];
    expect(computeStreak(blocks, [], "2026-12-01")).toBe(0);
  });

  it("counts only today when yesterday is an empty non-rest day", () => {
    const blocks = [block("2026-12-01"), block("2026-11-29"), block("2026-11-28")];
    expect(computeStreak(blocks, [], "2026-12-01")).toBe(1);
  });

  it("ends the run at an empty non-rest day in the middle", () => {
    const blocks = [block("2026-12-01"), block("2026-11-30"), block("2026-11-28")];
    expect(computeStreak(blocks, [], "2026-12-01")).toBe(2);
  });

  it("does not break the run on an empty rest day", () => {
    // Today has a block, Mon 2026-11-30 is an empty rest day, Sun 2026-11-29 has one.
    const blocks = [block("2026-12-01"), block("2026-11-29")];
    expect(computeStreak(blocks, ["mon"], "2026-12-01")).toBe(2);
  });

  it("skips an empty rest day yesterday and counts the day before", () => {
    // Today Tue 2026-12-01 is empty; Mon 2026-11-30 is a rest day with no block.
    const blocks = [block("2026-11-29"), block("2026-11-28")];
    expect(computeStreak(blocks, ["mon"], "2026-12-01")).toBe(2);
  });

  it("does not add an empty rest day to the count", () => {
    // Today Tue empty; Mon and Sat are empty rest days, so only Sun and Fri count.
    const blocks = [block("2026-11-29"), block("2026-11-27")];
    expect(computeStreak(blocks, ["sat", "sun", "mon"], "2026-12-01")).toBe(2);
  });

  it("adds a rest day that has a block", () => {
    // Fri 2026-11-27, Sat 2026-11-28, Sun 2026-11-29, Mon 2026-11-30, today Tue empty.
    const blocks = [
      block("2026-11-27"),
      block("2026-11-28"),
      block("2026-11-29"),
      block("2026-11-30"),
    ];
    expect(computeStreak(blocks, ["sat", "sun"], "2026-12-01")).toBe(4);
  });

  it("joins the run across a weekend of empty rest days", () => {
    // 2026-11-27 is a Friday; Sat and Sun are rest days with no blocks.
    const blocks = [block("2026-11-27"), block("2026-11-30")];
    expect(computeStreak(blocks, ["sat", "sun"], "2026-12-01")).toBe(2);
  });

  it("counts a block on today when today is a rest day", () => {
    expect(computeStreak([block("2026-12-01")], ["tue"], "2026-12-01")).toBe(1);
  });

  it("treats a rest day with a block as a counted day between empty rest days", () => {
    // Today Tue empty, Mon is a rest day empty, Sun is a rest day with a block,
    // Sat is not a rest day and has no block, so the run stops there.
    const blocks = [block("2026-11-29"), block("2026-11-27")];
    expect(computeStreak(blocks, ["sun", "mon"], "2026-12-01")).toBe(1);
  });

  it("compares rest day keys case-insensitively", () => {
    const blocks = [block("2026-11-27"), block("2026-11-30")];
    expect(computeStreak(blocks, ["SAT", "Sun"], "2026-12-01")).toBe(2);
  });

  it("reads the day from started when ts is missing", () => {
    const blocks: FocusBlock[] = [
      { started: "2026-12-01T08:00:00" },
      { started: "2026-11-30T08:00:00" },
    ];
    expect(computeStreak(blocks, [], "2026-12-01")).toBe(2);
  });

  it("prefers ts over started for a block's day", () => {
    // ts says two days ago, started says yesterday. The yesterday block is absent,
    // so the run is broken before today.
    const blocks: FocusBlock[] = [
      { ts: "2026-11-29T23:00:00Z", started: "2026-11-30T08:00:00" },
    ];
    expect(computeStreak(blocks, [], "2026-12-01")).toBe(0);
  });

  it("counts a long run that crosses a month boundary", () => {
    const blocks = [
      block("2026-12-01"),
      block("2026-11-30"),
      block("2026-11-29"),
      block("2026-11-28"),
      block("2026-11-27"),
      block("2026-11-26"),
      block("2026-11-25"),
    ];
    expect(computeStreak(blocks, [], "2026-12-01")).toBe(7);
  });
});
