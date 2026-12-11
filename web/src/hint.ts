import type { ProduceQuestion, QuestionHintResponse } from "./types";

export const NO_HINT_TEXT =
  "No hint for this one. Write what you do know, and the grade will say what's missing.";

export type HintMode = "hidden" | "static" | "personal";

function hasText(value: string | null): value is string {
  return value !== null && value.trim().length > 0;
}

export function hintMode(providerReady: boolean, staticHint: string | null): HintMode {
  if (providerReady) return "personal";
  return hasText(staticHint) ? "static" : "hidden";
}

export function hintFallbackText(staticHint: string | null): string {
  return hasText(staticHint) ? staticHint : NO_HINT_TEXT;
}

export function hintResponseText(result: QuestionHintResponse, staticHint: string | null): string {
  if (result.source !== "none" && result.text.trim().length > 0) return result.text;
  return hintFallbackText(staticHint);
}

export function questionNumbers(questions: ProduceQuestion[] | undefined): number[] | undefined {
  if (questions === undefined || questions.length === 0) return undefined;
  return questions.map((question, index) =>
    Number.isInteger(question.n) && question.n > 0 ? question.n : index + 1,
  );
}
