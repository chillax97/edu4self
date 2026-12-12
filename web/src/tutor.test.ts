import { describe, expect, it } from "vitest";
import {
  appliesToLabel,
  caseLead,
  caseToggleLabel,
  replayLine,
  retireLine,
  seenLine,
  startedLine,
  suggestedTitle,
  timesWord,
} from "./tutor";

describe("replayLine", () => {
  it("copies the tested line from the replay numbers", () => {
    expect(replayLine({ fixed: 3, of: 3, held_kept: 6, held: 6 }, "grading:dispute_won")).toBe(
      "Tested on your past answers: the 3 disputed answers now pass, and 6 other answers kept their grades.",
    );
  });

  it("says one answer where there is one", () => {
    expect(replayLine({ fixed: 1, of: 1, held_kept: 1, held: 1 }, "grading:dispute_won")).toBe(
      "Tested on your past answers: the 1 disputed answer now passes, and 1 other answer kept its grade.",
    );
  });

  it("does not call a right-idea answer disputed", () => {
    expect(replayLine({ fixed: 3, of: 3, held_kept: 6, held: 6 }, "grading:right_idea_other_words")).toBe(
      "Tested on your past answers: the 3 answers marked wrong now pass, and 6 other answers kept their grades.",
    );
    expect(replayLine({ fixed: 1, of: 1, held_kept: 1, held: 1 }, "grading:right_idea_other_words")).toBe(
      "Tested on your past answers: the 1 answer marked wrong now passes, and 1 other answer kept its grade.",
    );
  });

  it("is absent when there was no replay", () => {
    expect(replayLine(null, "grading:dispute_won")).toBeNull();
  });
});

describe("retireLine", () => {
  it("says how often the mistake came back since the rule started", () => {
    expect(retireLine(3, "2026-12-12T09:30:00+03:00")).toBe(
      "This rule didn't stop the mistake. It came back 3 times since 12 Dec 2026.",
    );
  });

  it("reads one time as a singular", () => {
    expect(retireLine(1, "2026-12-12T09:30:00+03:00")).toBe(
      "This rule didn't stop the mistake. It came back 1 time since 12 Dec 2026.",
    );
  });

  it("falls back when there is no date", () => {
    expect(retireLine(3, null)).toBe("This rule didn't stop the mistake. It came back 3 times.");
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
  it("uses the spec's words for every kind of rule", () => {
    expect(suggestedTitle("grading")).toBe("Your tutor suggests a change to how it grades");
    expect(suggestedTitle("hints")).toBe("Your tutor suggests a change to how it gives hints");
    expect(suggestedTitle("lessons")).toBe("Your tutor suggests a change to how it writes lessons");
    expect(suggestedTitle("exams")).toBe("Your tutor suggests a change to how it writes exams");
  });
});

describe("seenLine", () => {
  it("says a rule was not seen again when nothing came up", () => {
    expect(seenLine(0, "2026-12-12T09:30:00+03:00")).toBe("Not seen again since 12 Dec 2026");
  });

  it("counts the times the same mistake came up", () => {
    expect(seenLine(1, "2026-12-12T09:30:00+03:00")).toBe("Seen again 1 time since 12 Dec 2026");
    expect(seenLine(3, "2026-12-12T09:30:00+03:00")).toBe("Seen again 3 times since 12 Dec 2026");
  });

  it("falls back when there is no date", () => {
    expect(seenLine(0, null)).toBe("Not seen again yet");
    expect(seenLine(2, "not a date")).toBe("Seen again 2 times since it started");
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
