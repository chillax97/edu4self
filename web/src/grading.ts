import { ApiError } from "./api";

export const GRADE_FAILED_TEXT = "We couldn't grade this. Try again in a minute.";

export interface Failure {
  text: string;
  reasons: string[];
}

export function plainFailure(text: string): Failure {
  return { text, reasons: [] };
}

export function gradeFailure(err: unknown): Failure {
  const reasons = err instanceof ApiError ? err.reasons : [];
  return { text: GRADE_FAILED_TEXT, reasons };
}
