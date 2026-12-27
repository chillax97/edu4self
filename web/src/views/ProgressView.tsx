import type { CalibrationBucket, FadingSkill, KeepsakeItem, RecallQuestion, StatePayload } from "../types";
import { dueLabel, findRecallForSkill, weeklyLine } from "../weekly";
import { HistoryView } from "./HistoryView";
import { YouView } from "./YouView";

export interface ProgressViewProps {
  data: StatePayload;
  streakDays: number;
  bestStreak: number;
  onRefresh: () => void;
  onCheckNow: (question: RecallQuestion) => void;
}

const MONTHS = ["Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"];

function formatDay(value: string): string {
  const parts = value.slice(0, 10).split("-");
  if (parts.length !== 3) return value;
  const year = Number(parts[0]);
  const month = Number(parts[1]);
  const day = Number(parts[2]);
  if (!Number.isFinite(year) || !Number.isFinite(month) || !Number.isFinite(day)) return value;
  const date = new Date(year, month - 1, day);
  if (Number.isNaN(date.getTime())) return value;
  const suffix = year === new Date().getFullYear() ? "" : ` ${year}`;
  return `${day} ${MONTHS[date.getMonth()] ?? ""}${suffix}`;
}

function trophyLabel(item: KeepsakeItem): string {
  switch (item.kind) {
    case "day":
      return item.minutes !== undefined ? `${item.minutes} min day` : "Focus day";
    case "week":
      return item.days !== undefined ? `${item.days}-day week` : "Full week";
    case "die":
      return item.n !== undefined ? `Die ${item.n}` : "Die";
    default:
      return "Trophy";
  }
}

const CALIBRATION_LABELS: ReadonlyArray<{
  key: "guessed" | "shaky" | "solid";
  label: string;
}> = [
  { key: "guessed", label: "Guessed" },
  { key: "shaky", label: "Unsure" },
  { key: "solid", label: "Sure" },
];

const TROPHY_GROUPS: ReadonlyArray<{ kind: KeepsakeItem["kind"]; title: string }> = [
  { kind: "die", title: "Dice" },
  { kind: "day", title: "Focus days" },
  { kind: "week", title: "Full weeks" },
];

function NextCheckRow({
  item,
  topicTitle,
  question,
  onCheckNow,
}: {
  item: FadingSkill;
  topicTitle: string;
  question: RecallQuestion | null;
  onCheckNow: (question: RecallQuestion) => void;
}) {
  return (
    <div className="list-row" data-testid="next-check-item">
      <div className="stack">
        <strong>{item.name}</strong>
        <span className="muted">{topicTitle}</span>
        {item.days_until_due <= 0 ? (
          <span className="pill pill-due">Fading soon</span>
        ) : (
          <span className="muted">{dueLabel(item.days_until_due)}</span>
        )}
      </div>
      {question !== null && (
        <button
          className="btn btn-sm"
          type="button"
          data-testid="check-now"
          onClick={() => onCheckNow(question)}
        >
          Check now
        </button>
      )}
    </div>
  );
}

export function ProgressView({
  data,
  streakDays,
  bestStreak,
  onRefresh,
  onCheckNow,
}: ProgressViewProps) {
  const weekly = data.derived.weekly;
  const line = weeklyLine(weekly);
  const calibration = data.derived.calibration;
  const trophies = data.keepsakes.items;
  const nextChecks = data.derived.fading_soon.slice(0, 3);

  return (
    <div className="progress-view stack" data-testid="progress-view">
      <section className="card" data-testid="weekly-card">
        <div className="card-header">
          <h2 className="card-title">This week</h2>
        </div>
        <div className="card-body stack">
          <p data-testid="weekly-line">{line.length > 0 ? line : "Nothing logged this week yet."}</p>
          <details data-testid="progress-details">
            <summary>Details</summary>
            <div className="stack progress-details-body">
              <section className="card" data-testid="calibration-section">
                <div className="card-header">
                  <span className="card-title">How sure vs how right</span>
                  <span className="pill">{calibration.rated} rated</span>
                </div>
                <div className="card-body">
                  {calibration.rated === 0 ? (
                    <p className="muted" data-testid="calibration-empty">
                      Rate how sure you are when you answer. This table then shows whether your
                      confidence matches your results.
                    </p>
                  ) : (
                    <table className="calibration-table">
                      <thead>
                        <tr>
                          <th>Confidence</th>
                          <th>Attempts</th>
                          <th>Passed</th>
                          <th>Pass rate</th>
                        </tr>
                      </thead>
                      <tbody>
                        {CALIBRATION_LABELS.map((bucket) => {
                          const row: CalibrationBucket = calibration[bucket.key];
                          const rate = row.n > 0 ? Math.round((row.passed / row.n) * 100) : 0;
                          return (
                            <tr key={bucket.key}>
                              <td>{bucket.label}</td>
                              <td>{row.n}</td>
                              <td>{row.passed}</td>
                              <td>{rate}%</td>
                            </tr>
                          );
                        })}
                      </tbody>
                    </table>
                  )}
                </div>
              </section>
              <section className="card" data-testid="trophies-section">
                <div className="card-header">
                  <span className="card-title">Streak &amp; trophies</span>
                  <span className="pill" data-testid="streak-summary">
                    {streakDays} days
                  </span>
                </div>
                <div className="card-body stack">
                  <p className="muted">Best streak: {bestStreak} days.</p>
                  {trophies.length === 0 ? (
                    <p className="muted">No trophies yet. Finish a focus block to start the shelf.</p>
                  ) : (
                    <div className="trophy-groups">
                      {TROPHY_GROUPS.map((group) => {
                        const items = trophies
                          .filter((item) => item.kind === group.kind)
                          .sort((a, b) => {
                            const byDate = b.date.localeCompare(a.date);
                            if (byDate !== 0) return byDate;
                            return b.ts.localeCompare(a.ts);
                          });
                        return (
                          <div key={group.kind} className="trophy-group" data-testid="trophy-group">
                            <h4 className="trophy-group-title">{group.title}</h4>
                            {items.length === 0 ? (
                              <p className="muted">None yet.</p>
                            ) : (
                              <div className="trophy-shelf">
                                {items.map((item) => (
                                  <div key={item.id} className="trophy" data-kind={item.kind}>
                                    <strong>{trophyLabel(item)}</strong> · {formatDay(item.date)}
                                  </div>
                                ))}
                              </div>
                            )}
                          </div>
                        );
                      })}
                    </div>
                  )}
                </div>
              </section>
            </div>
          </details>
        </div>
      </section>
      <section className="card" data-testid="next-checks-card">
        <div className="card-header">
          <h2 className="card-title">Next checks</h2>
        </div>
        <div className="card-body stack">
          {nextChecks.length === 0 ? (
            <p className="muted">Nothing is fading right now.</p>
          ) : (
            nextChecks.map((item) => (
              <NextCheckRow
                key={`${item.topic}-${item.skill}`}
                item={item}
                topicTitle={data.state.topics.find((topic) => topic.id === item.topic)?.title ?? "Your topic"}
                question={findRecallForSkill(data, item.topic, item.skill)}
                onCheckNow={onCheckNow}
              />
            ))
          )}
        </div>
      </section>
      <section className="stack" data-testid="tutor-knows-card">
        <h2>What your tutor knows about you</h2>
        <YouView />
      </section>
      <section className="stack" data-testid="recent-grades-card">
        <HistoryView data={data} onRefresh={onRefresh} />
      </section>
    </div>
  );
}
