import type { Failure } from "../grading";

export function Details({ lines, testId }: { lines: string[]; testId?: string }) {
  if (lines.length === 0) return null;
  return (
    <details className="skill-details" data-testid={testId}>
      <summary>Details</summary>
      <div className="skill-details-body">
        {lines.map((line, index) => (
          <span className="muted" key={index}>
            {line}
          </span>
        ))}
      </div>
    </details>
  );
}

export function FailureNotice({ failure, testId }: { failure: Failure; testId: string }) {
  return (
    <div className="stack" data-testid={testId}>
      <p className="pill pill-error">{failure.text}</p>
      <Details lines={failure.reasons} testId={`${testId}-details`} />
    </div>
  );
}
