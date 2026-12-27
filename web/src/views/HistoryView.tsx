import { useMemo, useState } from "react";
import { postInbox } from "../api";
import type { DisputeState, HistoryEntry, StatePayload, Topic } from "../types";
import { FollowUpCard } from "../components/ProduceForm";
import { TeachBlock } from "../components/TeachBlock";

export interface HistoryViewProps {
  data: StatePayload;
  onRefresh: () => void;
}

function errorText(err: unknown): string {
  return err instanceof Error ? err.message : "Something went wrong.";
}

const DISPUTE_LINES: Partial<Record<DisputeState, string>> = {
  running: "Regrading your answer...",
  won: "Regraded: you were right.",
  stands: "Regraded: the grade stands.",
  failed: "The regrade didn't finish. Your tutor will look at it in the next session.",
};

const WEEKDAYS = ["Sun", "Mon", "Tue", "Wed", "Thu", "Fri", "Sat"];
const MONTHS = ["Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"];

function formatDate(value: string, weekday = true): string {
  const parts = value.slice(0, 10).split("-");
  if (parts.length !== 3) return value;
  const year = Number(parts[0]);
  const month = Number(parts[1]);
  const day = Number(parts[2]);
  if (!Number.isFinite(year) || !Number.isFinite(month) || !Number.isFinite(day)) return value;
  const date = new Date(year, month - 1, day);
  if (Number.isNaN(date.getTime())) return value;
  const suffix = year === new Date().getFullYear() ? "" : ` ${year}`;
  const dayMonth = `${day} ${MONTHS[date.getMonth()] ?? ""}${suffix}`;
  return weekday ? `${WEEKDAYS[date.getDay()] ?? ""} ${dayMonth}` : dayMonth;
}

function AttemptRow({
  entry,
  topic,
  grade,
  legacy,
  followUpAnswered,
  onRefresh,
}: {
  entry: HistoryEntry;
  topic: Topic;
  grade: string | null;
  legacy: boolean;
  followUpAnswered: boolean;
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
        ref: grade ?? undefined,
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
        {entry.evidence ? "Passed" : legacy ? "Not passed" : "Not yet"}
      </span>
      <div className="attempt-body stack">
        <div className="row">
          <div>
            <div className="attempt-title">{entry.title ?? entry.task ?? "Attempt"}</div>
            <div className="attempt-date">
              <span>{formatDate(entry.date)}</span> · {entry.kind} · {topic.title}
              {legacy && (
                <span className="attempt-legacy" data-testid="attempt-legacy">
                  {" "}
                  older record
                </span>
              )}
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
        {entry.dispute !== undefined && DISPUTE_LINES[entry.dispute] !== undefined && (
          <p className="muted" data-testid="dispute-state">
            {DISPUTE_LINES[entry.dispute]}
          </p>
        )}
        {open && (
          <div className="stack">
            {entry.detail !== null && <p className="muted">{entry.detail}</p>}
            <TeachBlock teach={entry.teach} />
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
            {entry.follow_up !== undefined && entry.inbox !== null && entry.task !== null &&
              !followUpAnswered && (
                <FollowUpCard
                  followUp={{ q: entry.follow_up.q, point: entry.follow_up.point, text: entry.follow_up.q }}
                  topic={topic.id}
                  task={entry.task}
                  attemptId={entry.inbox}
                  onAttempt={() => undefined}
                  onGrade={() => undefined}
                  onRefresh={onRefresh}
                />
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
            ) : entry.task !== null && !legacy ? (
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

export function HistoryView({ data, onRefresh }: HistoryViewProps) {
  const rows = useMemo(() => {
    const out: Array<{
      entry: HistoryEntry;
      topic: Topic;
      grade: string | null;
      legacy: boolean;
      followUpAnswered: boolean;
    }> = [];
    for (const topic of data.state.topics) {
      for (const entry of topic.history ?? []) {
        out.push({
          entry,
          topic,
          grade: typeof entry.grade === "string" ? entry.grade : null,
          legacy: entry.legacy === true || typeof entry.grade !== "string",
          followUpAnswered:
            entry.inbox !== null &&
            data.inbox.all_submissions.some(
              (item) => item.kind === "follow-up" && item.ref === entry.inbox,
            ),
        });
      }
    }
    out.sort((a, b) => {
      const byDate = b.entry.date.localeCompare(a.entry.date);
      if (byDate !== 0) return byDate;
      return (b.grade ?? "").localeCompare(a.grade ?? "");
    });
    return out;
  }, [data]);

  return (
    <div className="history-view" data-testid="history-view">
      <div className="card">
        <div className="card-header">
          <h2 className="card-title">Recent grades and feedback</h2>
          <span className="pill">{rows.length}</span>
        </div>
        <div className="attempt-list">
          {rows.length === 0 ? (
            <div className="card-body muted">No graded attempts yet.</div>
          ) : (
            rows.map((row) => (
              <AttemptRow
                key={`${row.topic.id}-${row.grade ?? "legacy"}-${row.entry.date}`}
                entry={row.entry}
                topic={row.topic}
                grade={row.grade}
                legacy={row.legacy}
                followUpAnswered={row.followUpAnswered}
                onRefresh={onRefresh}
              />
            ))
          )}
        </div>
      </div>
    </div>
  );
}
