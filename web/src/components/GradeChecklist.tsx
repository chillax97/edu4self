import type { GradeRecord } from "../types";

export function VerdictBanner({ grade }: { grade: GradeRecord }) {
  const tone = grade.passed ? "passed" : grade.follow_up !== undefined ? "follow-up" : "failed";
  const label = grade.passed ? "Passed" : grade.follow_up !== undefined ? "One quick follow-up" : "Not yet";
  return (
    <div className="verdict" data-tone={tone}>
      <strong>{label}</strong>
      <span>{grade.title}</span>
    </div>
  );
}

export function GradeChecklist({ grade, labels }: { grade: GradeRecord; labels?: string[] }) {
  if (grade.questions.length === 0) return null;
  return (
    <ul className="checklist">
      {grade.questions.map((question, index) => {
        const points = Object.entries(question.points);
        const metPoints = points.filter(([, met]) => met).length;
        const missing =
          question.outcome === "met"
            ? []
            : Object.entries(question.missing ?? {}).sort(([a], [b]) =>
                a.localeCompare(b, undefined, { numeric: true }),
              );
        let label: string;
        if (question.recall !== undefined && question.recall !== null) {
          label = question.recall;
        } else {
          const parsed = Number.parseInt(String(question.q ?? "").split("#").pop() ?? "", 10);
          const number = Number.isInteger(parsed) && parsed > 0 ? parsed : index + 1;
          const prompt = labels?.[number - 1]?.trim() ?? "";
          const prefix = grade.kind === "follow-up" ? `Follow-up on Q${number}` : `Q${number}`;
          if (prompt.length === 0) {
            label = prefix;
          } else {
            const shown = prompt.length > 120 ? `${prompt.slice(0, 120)}…` : prompt;
            label = `${prefix} · ${shown}`;
          }
        }
        return (
          <li
            key={`${label}-${index}`}
            className="checklist-item"
            data-testid="grade-question"
            data-outcome={question.outcome}
          >
            <span className="checklist-mark">
              {question.outcome === "met" ? "✓" : question.outcome === "missed" ? "✗" : "?"}
            </span>
            <div>
              <div>
                <strong>{label}</strong>
              </div>
              {(points.length > 0 || question.errors.length > 0) && (
                <div className="muted">
                  {points.length > 0 && (
                    <span data-testid="grade-points">
                      {metPoints} of {points.length} points met
                    </span>
                  )}
                  {points.length > 0 && question.errors.length > 0 && " · "}
                  {question.errors.length > 0 && (
                    <span data-testid="grade-error-count">
                      {question.errors.length === 1 ? "1 wrong claim" : `${question.errors.length} wrong claims`}
                    </span>
                  )}
                </div>
              )}
              {question.errors.map((error, errorIndex) => (
                <div className="grade-note" key={`error-${errorIndex}`} data-testid="grade-error">
                  <strong>Wrong:</strong> {error}
                </div>
              ))}
              {missing.map(([point, text]) => (
                <div className="grade-note" key={point} data-testid="grade-missing">
                  {text}
                </div>
              ))}
            </div>
          </li>
        );
      })}
    </ul>
  );
}
