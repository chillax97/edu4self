import { describe, expect, it } from "vitest";
import { EXPLAIN_MAX_CHARS, EXPLAIN_MIN_CHARS, canExplain } from "./explain";

describe("canExplain", () => {
  it("accepts selections of two to one thousand characters", () => {
    expect(canExplain("ab")).toBe(true);
    expect(canExplain("a".repeat(EXPLAIN_MAX_CHARS))).toBe(true);
  });

  it("ignores spaces around a short selection", () => {
    expect(canExplain("  a  ")).toBe(false);
    expect(canExplain(" a ")).toBe(false);
    expect(canExplain(" ok ")).toBe(true);
  });

  it("rejects selections under two characters", () => {
    expect(canExplain("")).toBe(false);
    expect(canExplain("a")).toBe(false);
    expect(canExplain("   ")).toBe(false);
    expect(EXPLAIN_MIN_CHARS).toBe(2);
  });

  it("rejects selections over one thousand characters", () => {
    expect(canExplain("a".repeat(EXPLAIN_MAX_CHARS + 1))).toBe(false);
  });
});
