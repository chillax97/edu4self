import { useMemo, useState } from "react";
import { postInbox } from "../api";
import type {
  CalibrationBucket,
  HistoryEntry,
  KeepsakeItem,
  StatePayload,
  Topic,
} from "../types";

export interface HistoryViewProps {
  data: StatePayload;
  streakDays: number;
  onRefresh: () => void;
}

function errorText(err: unknown): string {
  return err instanceof Error ? err.message : "Something went wrong.";
}

function trophyLabel(item: KeepsakeItem): string {
  switch (item.kind) {
    case "day":
      return item.minutes !== undefined ? `${item.minutes} min day` : "Focus day";
    case "week":
      return item.days !== undefined ? `${item.days}-day week` : "Full week";
    case "die":
      if (item.n !== undefined && item.won !== undefined) return `Die ${item.n}: ${item.won}`;
      if (item.n !== undefined) return `Die ${item.n}`;
      return "Die";
    default:
      return "Trophy";
  }
}

function AttemptRow({
  entry,
  topic,
  grade,
  onRefresh,
}: {
  entry: HistoryEntry;
  topic: Topic;
  grade: string;
  onRefresh: () => void;
}) {
  const [open, setOpen] = useState(false);
  const [disputing, setDisputing] = useState(false);
  const [note, setNote] = useState("");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);

  const checklist: Array<{ label: string; outcome: "met" | "missed" }> = [
    {
      label: entry.title ?? entry.task ?? "Attempt",
      outcome: entry.evidence ? "met" : "missed",
    },
  ];
  if (entry.follow_up !== undefined) {
    checklist.push({
      label: entry.follow_up.q,
      outcome: entry.evidence ? "met" : "missed",
    });
  }

  async function sendDispute() {
    if (entry.task === null || note.trim().length === 0) return;
    setBusy(true);
    setError(null);
    try {
      await postInbox({
        topic: topic.id,
        task: entry.task,
        kind: "dispute",
        ref: grade,
        note,
      });
      setDisputing(false);
      setNote("");
      onRefresh();
    } catch (err) {
      setError(errorText(err));
    } finally {
      setBusy(false);
    }
  }

  return (
    <div className="attempt">
      <span className={`pill ${entry.evidence ? "pill-passed" : "pill-failed"}`}>
        {entry.evidence ? "passed" : "not yet"}
      </span>
      <div className="attempt-body stack">
        <div className="row">
          <div>
            <div className="attempt-title">{entry.title ?? entry.task ?? "Attempt"}</div>
            <div className="attempt-date">
              {entry.date} · {entry.kind} · {topic.title}
            </div>
          </div>
          <span className="spacer" />
          <button
            className="btn btn-sm btn-ghost"
            type="button"
            onClick={() => setOpen((value) => !value)}
          >
            {open ? "Hide" : "Details"}
          </button>
        </div>
        {open && (
          <div className="stack">
            {entry.detail !== null && <p className="muted">{entry.detail}</p>}
            <ul className="checklist">
              {checklist.map((item, index) => (
                <li key={`${item.label}-${index}`} className="checklist-item" data-outcome={item.outcome}>
                  <span className="checklist-mark">{item.outcome === "met" ? "✓" : "✗"}</span>
                  <span>{item.label}</span>
                </li>
              ))}
            </ul>
            {entry.follow_up !== undefined && (
              <p className="muted">Follow-up point: {entry.follow_up.point}</p>
            )}
            {entry.record !== undefined && <p className="muted">Record: {entry.record}</p>}
            {disputing ? (
              <div className="stack">
                <label className="field">
                  <span className="field-label">Why should this be regraded?</span>
                  <textarea
                    className="textarea"
                    value={note}
                    onChange={(event) => setNote(event.target.value)}
                  />
                </label>
                <div className="row">
                  <button
                    className="btn btn-primary btn-sm"
                    type="button"
                    disabled={busy || note.trim().length === 0}
                    onClick={() => void sendDispute()}
                  >
                    {busy ? "Sending…" : "Send dispute"}
                  </button>
                  <button
                    className="btn btn-sm btn-ghost"
                    type="button"
                    onClick={() => {
                      setDisputing(false);
                      setNote("");
                      setError(null);
                    }}
                  >
                    Cancel
                  </button>
                </div>
                {error !== null && <p className="pill pill-error">{error}</p>}
              </div>
            ) : entry.task !== null ? (
              <div className="row">
                <button className="btn btn-sm" type="button" onClick={() => setDisputing(true)}>
                  Dispute
                </button>
              </div>
            ) : null}
          </div>
        )}
      </div>
    </div>
  );
}

export function HistoryView({ data, streakDays, onRefresh }: HistoryViewProps) {
  const rows = useMemo(() => {
    const out: Array<{ entry: HistoryEntry; topic: Topic; grade: string }> = [];
    for (const topic of data.state.topics) {
      for (const entry of topic.history ?? []) {
        if (typeof entry.grade !== "string") continue;
        out.push({ entry, topic, grade: entry.grade });
      }
    }
    out.sort((a, b) => {
      const byDate = b.entry.date.localeCompare(a.entry.date);
      if (byDate !== 0) return byDate;
      return b.grade.localeCompare(a.grade);
    });
    return out;
  }, [data]);

  const calibration = data.derived.calibration;
  const buckets: Array<{ key: "guessed" | "shaky" | "solid"; row: CalibrationBucket }> = [
    { key: "guessed", row: calibration.guessed },
    { key: "shaky", row: calibration.shaky },
    { key: "solid", row: calibration.solid },
  ];
  const trophies = data.keepsakes.items;

  return (
    <div className="history-view" data-testid="history-view">
      <div className="page-header">
        <div>
          <h1>History</h1>
          <p className="page-subtitle">Graded attempts, calibration and the trophy shelf.</p>
        </div>
        <span className="pill pill-active">{streakDays} day streak</span>
      </div>

      <div className="card">
        <div className="card-header">
          <span className="card-title">Graded attempts</span>
          <span className="pill">{rows.length}</span>
        </div>
        <div className="attempt-list">
          {rows.length === 0 ? (
            <div className="card-body muted">No graded attempts yet.</div>
          ) : (
            rows.map((row) => (
              <AttemptRow
                key={`${row.topic.id}-${row.grade}-${row.entry.date}`}
                entry={row.entry}
                topic={row.topic}
                grade={row.grade}
                onRefresh={onRefresh}
              />
            ))
          )}
        </div>
      </div>

      <section className="card" data-testid="calibration-section">
        <div className="card-header">
          <span className="card-title">Confidence calibration</span>
          <span className="pill">{calibration.rated} rated</span>
        </div>
        <div className="card-body">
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
              {buckets.map((bucket) => {
                const rate = bucket.row.n > 0 ? Math.round((bucket.row.passed / bucket.row.n) * 100) : 0;
                return (
                  <tr key={bucket.key}>
                    <td>{bucket.key}</td>
                    <td>{bucket.row.n}</td>
                    <td>{bucket.row.passed}</td>
                    <td>{rate}%</td>
                  </tr>
                );
              })}
            </tbody>
          </table>
        </div>
      </section>

      <section className="card" data-testid="trophies-section">
        <div className="card-header">
          <span className="card-title">Streak & trophies</span>
          <span className="pill">{streakDays} days</span>
        </div>
        <div className="card-body">
          {trophies.length === 0 ? (
            <p className="muted">No trophies yet. Finish a focus block to start the shelf.</p>
          ) : (
            <div className="trophy-shelf">
              {trophies.map((item) => (
                <div key={item.id} className="trophy" data-kind={item.kind}>
                  <strong>{trophyLabel(item)}</strong>
                  <span>{item.date}</span>
                </div>
              ))}
            </div>
          )}
        </div>
      </section>
    </div>
  );
}
