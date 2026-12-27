import { ApiError } from "./api";
import type { GradingState } from "./types";

export const GRADE_FAILED_TEXT = "We couldn't grade this. Try again in a minute.";

export interface Failure {
  text: string;
  reasons: string[];
}

export interface GradingNotice {
  key: "rejected" | "waiting";
  text: string;
  lines: string[];
}

export function plainFailure(text: string): Failure {
  return { text, reasons: [] };
}

export function gradeFailure(err: unknown, saved = false): Failure {
  const reasons = err instanceof ApiError ? err.reasons : [];
  let text = GRADE_FAILED_TEXT;
  if (
    err instanceof ApiError &&
    err.status === 503 &&
    err.message.trim().length > 0 &&
    !/^Request failed/.test(err.message)
  ) {
    text = err.message;
  }
  if (saved) text = `${text} Your answer is saved.`;
  return { text, reasons };
}

export function gradingNotices(grading: GradingState | undefined): GradingNotice[] {
  if (grading === undefined) return [];
  const notices: GradingNotice[] = [];
  const rejected = Object.entries(grading.rejected ?? {}).sort(([left], [right]) =>
    left.localeCompare(right),
  );
  if (rejected.length > 0) {
    notices.push({
      key: "rejected",
      text: rejected.length === 1 ? "1 grade wasn't recorded. Your tutor will look at it." : `${rejected.length} grades weren't recorded. Your tutor will look at them.`,
      lines: rejected.map(([file, reasons]) =>
        reasons.length > 0 ? `${file}: ${reasons.join(", ")}` : file,
      ),
    });
  }
  const waiting = [...(grading.waiting ?? [])].sort();
  if (waiting.length > 0) {
    notices.push({
      key: "waiting",
      text: waiting.length === 1 ? "1 grade is waiting to be recorded." : `${waiting.length} grades waiting to be recorded.`,
      lines: waiting,
    });
  }
  return notices;
}
