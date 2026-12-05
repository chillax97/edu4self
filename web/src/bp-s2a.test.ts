import { describe, expect, it } from "vitest";
import { openingTab, todayLine } from "./today";

const line = () => (reviews: number, unitTitle: string, minutes: number, goal: number) =>
  todayLine({ due: reviews, unit: unitTitle, minutes, goal });
const tab = () => (reviews: number) =>
  openingTab({ questions: Array.from({ length: reviews }, (_, n) => ({ id: `q${n}`, q: "Q", from: "task" })) });

describe("item 5: the today line", () => {
  it("joins reviews, the unit title and today's focus minutes", () => {
    expect(line()(2, "Retrieval beats rereading", 35, 60)).toBe(
      "2 to review · Retrieval beats rereading · 35 of 60 focus minutes today",
    );
  });

  it("uses the singular for one review", () => {
    expect(line()(1, "Retrieval beats rereading", 35, 60)).toBe(
      "1 to review · Retrieval beats rereading · 35 of 60 focus minutes today",
    );
  });

  it("drops the review part when no question is due", () => {
    const text = line()(0, "Retrieval beats rereading", 35, 60);
    expect(text).toBe("Retrieval beats rereading · 35 of 60 focus minutes today");
    expect(text).not.toContain("0 to review");
  });

  it("drops the unit part when there is no unit title", () => {
    expect(line()(2, "", 35, 60)).toBe("2 to review · 35 of 60 focus minutes today");
  });
});

describe("item 5: the opening tab", () => {
  it("opens on Warm-up Recall when questions are due", () => {
    expect(tab()(2)).toBe("recall");
  });

  it("opens on Active Unit when nothing is due", () => {
    expect(tab()(0)).toBe("unit");
  });
});
