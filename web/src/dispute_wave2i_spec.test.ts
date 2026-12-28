import { describe, expect, it } from "vitest";
import { disputeLine } from "./dispute";

describe("disputeLine", () => {
  it("shows running, failed, answered and stands lines", () => {
    expect(disputeLine("running", "sp-01")).toBe("Regrading your answer...");
    expect(disputeLine("failed", "sp-01")).toBe(
      "The regrade didn't finish. Your tutor will look at it in the next session.",
    );
    expect(disputeLine("answered", "sp-01")).toBeNull();
    expect(disputeLine("stands", "sp-01")).toBe("Regraded: the grade stands.");
  });

  it("shows a plain won line without ids", () => {
    expect(disputeLine("won", "sp-01")).toBe("Regraded: you were right.");
    expect(disputeLine("won", "sp-01", [])).toBe("Regraded: you were right.");
  });

  it("names one, two and three same-task question ids on a win", () => {
    expect(disputeLine("won", "sp-01", ["sp-01#1"])).toBe(
      "Regraded: you were right about Q1.",
    );
    expect(disputeLine("won", "sp-01", ["sp-01#1", "sp-01#2"])).toBe(
      "Regraded: you were right about Q1 and Q2.",
    );
    expect(disputeLine("won", "sp-01", ["sp-01#1", "sp-01#2", "sp-01#3"])).toBe(
      "Regraded: you were right about Q1, Q2 and Q3.",
    );
  });

  it("falls back to counts for recall, cross-task and duplicate ids on a win", () => {
    expect(disputeLine("won", "sp-01", ["r1"])).toBe(
      "Regraded: you were right (1 question went up).",
    );
    expect(disputeLine("won", "sp-01", ["sp-02#1"])).toBe(
      "Regraded: you were right (1 question went up).",
    );
    expect(disputeLine("won", "sp-01", ["sp-02#1", "sp-02#2"])).toBe(
      "Regraded: you were right (2 questions went up).",
    );
    expect(disputeLine("won", "sp-01", ["sp-01#1", "sp-01#1"])).toBe(
      "Regraded: you were right (2 questions went up).",
    );
    expect(disputeLine("won", null, ["sp-01#1"])).toBe(
      "Regraded: you were right (1 question went up).",
    );
  });

  it("names mixed question ids and falls back to counts", () => {
    expect(disputeLine("mixed", "sp-01", ["sp-01#1"], ["sp-01#2"])).toBe(
      "Regraded: Q1 went up and Q2 went down.",
    );
    expect(disputeLine("mixed", "sp-01", ["r1"], ["r2"])).toBe(
      "Regraded: 1 question went up and 1 question went down.",
    );
    expect(disputeLine("mixed", "sp-01", ["r1", "r2"], ["r3"])).toBe(
      "Regraded: 2 questions went up and 1 question went down.",
    );
    expect(disputeLine("mixed", "sp-01")).toBe("Regraded: mixed.");
    expect(disputeLine("mixed", "sp-01", ["sp-01#1"])).toBe("Regraded: mixed.");
    expect(disputeLine("mixed", "sp-01", undefined, ["sp-01#2"])).toBe("Regraded: mixed.");
  });

  it("names lowered question ids and falls back to counts", () => {
    expect(disputeLine("lowered", "sp-01", undefined, ["sp-01#2"])).toBe(
      "Regraded: Q2 went down.",
    );
    expect(disputeLine("lowered", "sp-01", undefined, ["r1", "r2"])).toBe(
      "Regraded: 2 questions went down.",
    );
    expect(disputeLine("lowered", "sp-01", undefined, [])).toBe(
      "Regraded: the grade went down.",
    );
    expect(disputeLine("lowered", "sp-01")).toBe("Regraded: the grade went down.");
  });
});
