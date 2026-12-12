import { describe, expect, it } from "vitest";
import {
  appliesToLabel,
  caseLead,
  caseToggleLabel,
  replayLine,
  startedLine,
  suggestedTitle,
  timesWord,
} from "./tutor";

describe("replayLine", () => {
  it("copies the tested line from the replay numbers", () => {
    expect(replayLine({ fixed: 3, of: 3, held_kept: 6, held: 6 })).toBe(
      "Tested on your past answers: the 3 disputed answers now pass, and 6 other answers kept their grades.",
    );
  });

  it("says one answer where there is one", () => {
    expect(replayLine({ fixed: 1, of: 1, held_kept: 1, held: 1 })).toBe(
      "Tested on your past answers: the 1 disputed answer now passes, and 1 other answer kept its grade.",
    );
  });

  it("is absent when there was no replay", () => {
    expect(replayLine(null)).toBeNull();
  });
});

describe("appliesToLabel", () => {
  it("names each of the four things a rule can apply to", () => {
    expect(appliesToLabel("grading")).toBe("Grading");
    expect(appliesToLabel("hints")).toBe("Hints");
    expect(appliesToLabel("lessons")).toBe("Lessons");
    expect(appliesToLabel("exams")).toBe("Exams");
  });
});

describe("caseLead", () => {
  it("counts a dispute the tutor lost", () => {
    expect(caseLead("grading:dispute_won", 3)).toBe(
      "Three times, you disputed a grade and the regrade agreed with you.",
    );
  });

  it("reads once and twice, not 1 times and 2 times", () => {
    expect(timesWord(1)).toBe("Once");
    expect(timesWord(2)).toBe("Twice");
    expect(timesWord(4)).toBe("Four times");
    expect(timesWord(13)).toBe("13 times");
  });
});

describe("caseToggleLabel", () => {
  it("says case for one and cases for many", () => {
    expect(caseToggleLabel(1)).toBe("See the 1 case");
    expect(caseToggleLabel(3)).toBe("See the 3 cases");
  });
});

describe("suggestedTitle", () => {
  it("uses the spec's words for a grading rule", () => {
    expect(suggestedTitle("grading")).toBe("Your tutor suggests a change to how it grades");
  });
});

describe("startedLine", () => {
  it("prints the day a rule started", () => {
    expect(startedLine("2026-12-12T09:30:00+03:00")).toBe("Started 12 Dec 2026.");
  });

  it("falls back when there is no date", () => {
    expect(startedLine(null)).toBe("Started recently.");
    expect(startedLine("not a date")).toBe("Started recently.");
  });
});
