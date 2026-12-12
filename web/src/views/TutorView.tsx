import { TutorRuleRow, TutorSuggestedCard } from "../components/TutorCards";
import type { TutorResponse } from "../types";

export interface TutorViewProps {
  tutor: TutorResponse | null;
  error: string | null;
  onChanged: () => Promise<void> | void;
}

export function TutorView({ tutor, error, onChanged }: TutorViewProps) {
  const suggested = tutor?.suggested ?? null;
  const active = tutor?.active ?? [];
  const empty = suggested === null && active.length === 0;

  return (
    <div className="tutor-view" data-testid="tutor-view">
      <div className="page-header">
        <div>
          <h1>Tutor</h1>
        </div>
      </div>
      {error !== null && <p className="pill pill-error">{error}</p>}
      {tutor === null ? (
        error === null && <p className="muted">Loading…</p>
      ) : (
        <>
          {suggested !== null && <TutorSuggestedCard rule={suggested} onChanged={onChanged} />}
          {active.length > 0 && (
            <section className="card" data-testid="tutor-rules">
              <div className="card-header">
                <h2 className="card-title">Rules in effect</h2>
              </div>
              <div className="card-body stack">
                {active.map((rule) => (
                  <TutorRuleRow key={rule.id} rule={rule} onChanged={onChanged} />
                ))}
              </div>
            </section>
          )}
          {empty && tutor.status_line !== "" && (
            <p className="muted" data-testid="tutor-empty">
              {tutor.status_line}
            </p>
          )}
        </>
      )}
    </div>
  );
}
