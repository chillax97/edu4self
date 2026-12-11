import { describe, expect, it } from "vitest";
import { NO_HINT_TEXT, hintFallbackText, hintMode, hintResponseText, questionNumbers } from "./hint";
import type { ProduceQuestion } from "./types";

describe("hintMode", () => {
  it("offers a personal hint whenever a provider is ready", () => {
    expect(hintMode(true, null)).toBe("personal");
    expect(hintMode(true, "Think about the difference between the two kinds.")).toBe("personal");
  });

  it("offers the static hint directly when no provider is ready", () => {
    expect(hintMode(false, "Think about the difference between the two kinds.")).toBe("static");
  });

  it("hides the button when no provider is ready and no static hint exists", () => {
    expect(hintMode(false, null)).toBe("hidden");
    expect(hintMode(false, "   ")).toBe("hidden");
  });
});

describe("hintFallbackText", () => {
  it("keeps the static hint when the personal one fails", () => {
    expect(hintFallbackText("Compare the two strengths.")).toBe("Compare the two strengths.");
  });

  it("offers the no-hint line without a static hint", () => {
    expect(hintFallbackText(null)).toBe(NO_HINT_TEXT);
    expect(hintFallbackText("  ")).toBe(NO_HINT_TEXT);
  });
});

describe("hintResponseText", () => {
  it("shows a personal or static hint from the server", () => {
    expect(hintResponseText({ text: "Start from the example.", source: "personal" }, null)).toBe(
      "Start from the example.",
    );
    expect(hintResponseText({ text: "Start from the example.", source: "static" }, "Static hint")).toBe(
      "Start from the example.",
    );
  });

  it("falls back to the static hint when the server has none", () => {
    expect(hintResponseText({ text: "", source: "none" }, "Static hint")).toBe("Static hint");
    expect(hintResponseText({ text: "", source: "none" }, null)).toBe(NO_HINT_TEXT);
  });
});

describe("questionNumbers", () => {
  it("uses each question's own number", () => {
    const questions: ProduceQuestion[] = [
      { n: 3, prompt: "Third" },
      { n: 7, prompt: "Seventh", hint: "A hint" },
    ];
    expect(questionNumbers(questions)).toEqual([3, 7]);
  });

  it("falls back to the field position when a number is missing", () => {
    const questions = [
      { n: 0, prompt: "Unnumbered" },
      { n: 5, prompt: "Fifth" },
    ] as ProduceQuestion[];
    expect(questionNumbers(questions)).toEqual([1, 5]);
  });

  it("returns nothing when there are no questions", () => {
    expect(questionNumbers(undefined)).toBeUndefined();
    expect(questionNumbers([])).toBeUndefined();
  });
});
