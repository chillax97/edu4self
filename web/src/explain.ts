export const EXPLAIN_MIN_CHARS = 2;
export const EXPLAIN_MAX_CHARS = 1000;
export const NO_PROVIDER_TEXT = "Explain needs an AI provider. Set one in ⚙ Settings.";

export function canExplain(selection: string): boolean {
  const length = selection.trim().length;
  return length >= EXPLAIN_MIN_CHARS && length <= EXPLAIN_MAX_CHARS;
}
