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
          const prompt = labels?.[index]?.trim() ?? "";
          if (prompt.length === 0) {
            label = `Q${index + 1}`;
          } else {
            const shown = prompt.length > 120 ? `${prompt.slice(0, 120)}…` : prompt;
            label = `Q${index + 1} · ${shown}`;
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
              {points.length > 0 && (
                <div className="muted" data-testid="grade-points">
                  {metPoints} of {points.length} points met
                </div>
              )}
              {question.errors.length > 0 && (
                <div className="muted">{question.errors.join(" · ")}</div>
              )}
              {missing.map(([point, text]) => (
                <div className="muted" key={point} data-testid="grade-missing">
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
