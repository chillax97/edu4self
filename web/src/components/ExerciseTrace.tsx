import type { AttemptsResponse, HintsResponse } from "../types";
import { Markdown } from "./Markdown";

export function ExerciseTrace({
  attempts,
  hints,
}: {
  attempts: AttemptsResponse | null;
  hints: HintsResponse | null;
}) {
  const events = [...(attempts?.events ?? [])]
    .sort((a, b) => (b.ts ?? "").localeCompare(a.ts ?? ""))
    .slice(0, 6);
  const openHints = (hints?.hints ?? [])
    .filter((hint) => hint.opened !== null)
    .sort((a, b) => a.n - b.n);

  if (attempts === null) return null;
  if (events.length === 0 && openHints.length === 0) {
    return (
      <p className="muted" data-testid="exercise-empty">
        No runs yet. Run the checker in your terminal; results appear here.
      </p>
    );
  }
  return (
    <ul className="checklist">
      {events.map((event, index) => (
        <li
          key={`event-${index}`}
          className="checklist-item"
          data-outcome={event.kind === "run" ? (event.passed ? "met" : "missed") : "unsure"}
        >
          <span className="checklist-mark">
            {event.kind === "run" ? (event.passed ? "✓" : "✗") : "?"}
          </span>
          <span>
            {event.kind === "run" ? (event.passed ? "Passed a run" : "Run did not pass") : event.title}
          </span>
        </li>
      ))}
      {openHints.map((hint) => (
        <li key={`hint-${hint.n}`} className="checklist-item" data-testid="hint" data-n={hint.n}>
          <span className="checklist-mark">{hint.n}</span>
          <div>
            <div>
              <strong>{hint.title}</strong>
            </div>
            <div data-testid="hint-body">
              <Markdown text={hint.body ?? ""} />
            </div>
          </div>
        </li>
      ))}
    </ul>
  );
}
