import { describe, expect, it } from "vitest";
import { bestStreak, computeStreak } from "./streak";
import type { FocusBlock } from "./types";

function block(day: string, extra: Partial<FocusBlock> = {}): FocusBlock {
  return { ts: `${day}T09:00:00Z`, ...extra };
}

describe("bestStreak", () => {
  it("returns 0 when there are no blocks", () => {
    expect(bestStreak([], [], "2026-12-01")).toBe(0);
    expect(bestStreak([], ["sat", "sun"], "2026-12-01")).toBe(0);
    expect(bestStreak([], ["tue"], "2026-12-01")).toBe(0);
  });

  it("counts a single block as a best streak of one", () => {
    expect(bestStreak([block("2026-12-01")], [], "2026-12-01")).toBe(1);
  });

  it("keeps a past five-day run when the current run is two days", () => {
    const blocks = [
      block("2026-11-10"),
      block("2026-11-11"),
      block("2026-11-12"),
      block("2026-11-13"),
      block("2026-11-14"),
      block("2026-11-30"),
      block("2026-12-01"),
    ];
    expect(bestStreak(blocks, [], "2026-12-01")).toBe(5);
    expect(computeStreak(blocks, [], "2026-12-01")).toBe(2);
  });

  it("keeps a past run when the current streak is broken", () => {
    const blocks = [block("2026-11-10"), block("2026-11-11"), block("2026-11-12")];
    expect(bestStreak(blocks, [], "2026-12-01")).toBe(3);
    expect(computeStreak(blocks, [], "2026-12-01")).toBe(0);
  });

  it("joins a Friday and the next Monday across empty weekend rest days", () => {
    // 2026-11-27 is a Friday; Sat 28 and Sun 29 are empty rest days.
    const blocks = [block("2026-11-27"), block("2026-11-30")];
    expect(bestStreak(blocks, ["sat", "sun"], "2026-12-01")).toBe(2);
  });

  it("does not count empty rest days in the run length", () => {
    // The joined Friday-to-Monday run is two block days, not four.
    const blocks = [block("2026-11-27"), block("2026-11-30")];
    expect(bestStreak(blocks, ["sat", "sun"], "2026-12-01")).toBe(2);
  });

  it("does not join a Friday and the next Monday with no rest days", () => {
    const blocks = [block("2026-11-27"), block("2026-11-30")];
    expect(bestStreak(blocks, [], "2026-12-01")).toBe(1);
  });

  it("joins a past Friday-to-Tuesday run across empty weekend rest days", () => {
    // The current streak is 0, so bestStreak must do the rest-day joining itself.
    // Fri 2026-11-06, empty Sat 07 and Sun 08 rest days, Mon 09, Tue 10.
    const blocks = [block("2026-11-06"), block("2026-11-09"), block("2026-11-10")];
    expect(computeStreak(blocks, ["sat", "sun"], "2026-12-01")).toBe(0);
    expect(bestStreak(blocks, ["sat", "sun"], "2026-12-01")).toBe(3);
  });

  it("splits the same past run with no rest days", () => {
    // Fri 06 is separated from Mon 09 by two empty non-rest days, so only {09, 10} joins.
    const blocks = [block("2026-11-06"), block("2026-11-09"), block("2026-11-10")];
    expect(computeStreak(blocks, [], "2026-12-01")).toBe(0);
    expect(bestStreak(blocks, [], "2026-12-01")).toBe(2);
  });

  it("joins a past Friday, Saturday and Monday across an empty Sunday rest day", () => {
    // Fri 2026-11-06, Sat 07 (a rest day with a block), empty Sun 08 rest, Mon 09.
    const blocks = [block("2026-11-06"), block("2026-11-07"), block("2026-11-09")];
    expect(computeStreak(blocks, ["sat", "sun"], "2026-12-01")).toBe(0);
    expect(bestStreak(blocks, ["sat", "sun"], "2026-12-01")).toBe(3);
  });

  it("joins two block days that are next to each other", () => {
    const blocks = [block("2026-11-30"), block("2026-12-01")];
    expect(bestStreak(blocks, [], "2026-12-01")).toBe(2);
  });

  it("splits runs at an empty non-rest day in the middle", () => {
    // Sun 29 is empty and not a rest day, so {28} and {30, 12-01} are separate runs.
    const blocks = [block("2026-11-28"), block("2026-11-30"), block("2026-12-01")];
    expect(bestStreak(blocks, [], "2026-12-01")).toBe(2);
  });

  it("counts a rest day with a block like any other block day", () => {
    // Fri 27, Sat 28 (a rest day with a block), Sun 29 empty rest, Mon 30.
    const withBlock = [block("2026-11-27"), block("2026-11-28"), block("2026-11-30")];
    const withoutBlock = [block("2026-11-27"), block("2026-11-30")];
    expect(bestStreak(withBlock, ["sat", "sun"], "2026-12-01")).toBe(3);
    expect(bestStreak(withoutBlock, ["sat", "sun"], "2026-12-01")).toBe(2);
  });

  it("counts several blocks on the same day once", () => {
    const blocks = [
      block("2026-12-01", { block: "read" }),
      block("2026-12-01", { block: "probe" }),
      block("2026-12-01", { block: "review" }),
    ];
    expect(bestStreak(blocks, [], "2026-12-01")).toBe(1);
  });

  it("does not let duplicate blocks lengthen a multi-day run", () => {
    const blocks = [
      block("2026-11-30"),
      block("2026-11-30", { block: "probe" }),
      block("2026-12-01"),
    ];
    expect(bestStreak(blocks, [], "2026-12-01")).toBe(2);
  });

  it("equals computeStreak when the current run is the longest", () => {
    const blocks = [
      block("2026-11-10"),
      block("2026-11-11"),
      block("2026-11-28"),
      block("2026-11-29"),
      block("2026-11-30"),
      block("2026-12-01"),
    ];
    const current = computeStreak(blocks, [], "2026-12-01");
    expect(current).toBe(4);
    expect(bestStreak(blocks, [], "2026-12-01")).toBe(current);
  });

  it("is never less than computeStreak", () => {
    const blocks = [block("2026-11-20"), block("2026-11-30"), block("2026-12-01")];
    const current = computeStreak(blocks, [], "2026-12-01");
    expect(bestStreak(blocks, [], "2026-12-01")).toBeGreaterThanOrEqual(current);
  });

  it("compares rest day keys case-insensitively", () => {
    const blocks = [block("2026-11-27"), block("2026-11-30")];
    expect(bestStreak(blocks, ["SAT", "Sun"], "2026-12-01")).toBe(2);
  });

  it("reads the day from started when ts is missing", () => {
    const blocks: FocusBlock[] = [
      { started: "2026-11-30T08:00:00" },
      { started: "2026-12-01T08:00:00" },
    ];
    expect(bestStreak(blocks, [], "2026-12-01")).toBe(2);
  });

  it("prefers ts over started for a block's day", () => {
    // ts says Sun 29; started says Mon 30. Using started would join 2026-12-01
    // into a run of 2; using ts leaves two singleton runs.
    const blocks: FocusBlock[] = [
      { ts: "2026-11-29T23:00:00Z", started: "2026-11-30T08:00:00" },
      block("2026-12-01"),
    ];
    expect(bestStreak(blocks, [], "2026-12-01")).toBe(1);
  });
});
