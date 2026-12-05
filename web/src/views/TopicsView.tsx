import { useEffect, useState } from "react";
import { getAttempts, getHints } from "../api";
import { Markdown } from "../components/Markdown";
import type {
  AttemptsResponse,
  AuthorStart,
  HintsResponse,
  Milestone,
  StatePayload,
  TaskStatus,
  Topic,
} from "../types";

export interface TopicsViewProps {
  data: StatePayload;
  activeTopicId: string | null;
  onSelectTopic: (topicId: string) => void;
  onSelectTask: (taskId: string) => void;
  onOpenAuthor: (kind: AuthorStart["kind"], text?: string) => void;
}

function errorText(err: unknown): string {
  return err instanceof Error ? err.message : "Something went wrong.";
}

function statusPill(status: TaskStatus): string {
  switch (status) {
    case "done":
      return "pill-done";
    case "todo":
      return "pill-active";
    case "locked":
      return "pill-locked";
    default:
      return "";
  }
}

function milestonePill(status: Milestone["status"]): string {
  switch (status) {
    case "done":
      return "pill-done";
    case "active":
      return "pill-active";
    case "locked":
      return "pill-locked";
    default:
      return "";
  }
}

function ExercisePreview({ task }: { task: string }) {
  const [open, setOpen] = useState(false);
  const [attempts, setAttempts] = useState<AttemptsResponse | null>(null);
  const [hints, setHints] = useState<HintsResponse | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [loading, setLoading] = useState(false);

  useEffect(() => {
    if (!open) return;
    let live = true;
    setLoading(true);
    Promise.all([getAttempts(task), getHints(task)])
      .then(([nextAttempts, nextHints]) => {
        if (!live) return;
        setAttempts(nextAttempts);
        setHints(nextHints);
        setError(null);
      })
      .catch((err) => {
        if (live) setError(errorText(err));
      })
      .finally(() => {
        if (live) setLoading(false);
      });
    return () => {
      live = false;
    };
  }, [open, task]);

  const nextHint = attempts?.next_hint ?? null;
  const openHints = [...(hints?.hints ?? [])].sort((a, b) => a.n - b.n);

  return (
    <div className="stack">
      <button
        className="btn btn-sm btn-ghost"
        type="button"
        onClick={() => setOpen((value) => !value)}
      >
        {open ? "Hide hints & attempts" : "Hints & attempts"}
      </button>
      {open && (
        <div className="stack">
          {loading && <span className="muted">Loading…</span>}
          {error !== null && <p className="pill pill-error">{error}</p>}
          <div className="row">
            <span className="pill">
              {attempts === null ? "No attempts yet" : `${attempts.fails_in_a_row} fails in a row`}
            </span>
            {attempts?.stuck === true && <span className="pill pill-warning">Stuck</span>}
            {nextHint !== null && (
              <span className="pill pill-due">Next hint: {nextHint.title}</span>
            )}
          </div>
          {openHints.length > 0 && (
            <ul className="checklist">
              {openHints.map((hint) => (
                <li
                  key={hint.n}
                  className="checklist-item"
                  data-outcome={hint.opened === null ? "unsure" : "met"}
                  data-testid="hint"
                  data-n={hint.n}
                >
                  <span className="checklist-mark">{hint.n}</span>
                  <div>
                    <div>
                      <strong>{hint.title}</strong>
                      {hint.opened !== null ? (
                        <span className="muted"> · opened {hint.opened.slice(0, 10)}</span>
                      ) : null}
                    </div>
                    <div data-testid="hint-body">
                      <Markdown text={hint.body ?? ""} />
                    </div>
                  </div>
                </li>
              ))}
            </ul>
          )}
        </div>
      )}
    </div>
  );
}

function TopicCard({
  topic,
  onSelectTask,
}: {
  topic: Topic;
  onSelectTask: (taskId: string) => void;
}) {
  const totalSteps = topic.milestones.reduce((sum, milestone) => sum + milestone.steps.length, 0);
  const doneSteps = topic.milestones.reduce(
    (sum, milestone) => sum + milestone.steps.filter((step) => step.done === true).length,
    0,
  );
  const percent = totalSteps > 0 ? Math.round((doneSteps / totalSteps) * 100) : 0;
  const doneMilestones = topic.milestones.filter((milestone) => milestone.status === "done").length;

  return (
    <div className="topic-card">
      <div className="topic-card-header">
        <div className="stack">
          <div className="row">
            <span className="topic-swatch" style={{ background: topic.color }} />
            <h2>{topic.title}</h2>
            {topic.gate !== undefined && (
              <span className="row">
                <span className="gate-dot" data-level={topic.gate.level} />
                <span className="muted">{topic.gate.label ?? topic.gate.why}</span>
              </span>
            )}
          </div>
          {topic.tagline !== undefined && <p className="muted">{topic.tagline}</p>}
          <div className="row">
            {topic.phase !== undefined && <span className="pill">{topic.phase}</span>}
            {topic.block !== undefined && <span className="pill">{topic.block}</span>}
            <span className="pill">{topic.queue.length} tasks</span>
            <span className="pill pill-done">{doneMilestones} milestones done</span>
          </div>
        </div>
      </div>

      <div className="card-body stack">
        <div className="progress-bar">
          <div className="progress-bar-fill" style={{ width: `${percent}%` }} />
        </div>
        <span className="muted">
          {doneSteps} of {totalSteps} milestone steps complete
        </span>

        <div className="stack">
          {topic.milestones.length === 0 ? (
            <p className="muted">No milestones yet.</p>
          ) : (
            topic.milestones.map((milestone) => {
              const stepsDone = milestone.steps.filter((step) => step.done === true).length;
              const stepsPercent =
                milestone.steps.length > 0
                  ? Math.round((stepsDone / milestone.steps.length) * 100)
                  : 0;
              return (
                <div key={milestone.id} className="stack" data-testid="milestone">
                  <div className="row">
                    <strong>{milestone.title}</strong>
                    <span className={`pill ${milestonePill(milestone.status)}`}>
                      {milestone.status}
                    </span>
                    {milestone.estimate !== undefined && (
                      <span className="pill">{milestone.estimate}</span>
                    )}
                  </div>
                  <span className="muted">{milestone.goal}</span>
                  {milestone.steps.length === 0 ? (
                    <p className="muted">Tasks not written yet</p>
                  ) : (
                    <>
                      <div className="row">
                        {milestone.steps.map((step, index) => (
                          <span
                            key={`${step.title}-${index}`}
                            className={`pill ${step.done === true ? "pill-done" : step.current === true ? "pill-active" : "pill-locked"}`}
                          >
                            {step.done === true ? "✓" : step.current === true ? "▸" : "○"} {step.title}
                          </span>
                        ))}
                      </div>
                      <div className="progress-bar">
                        <div className="progress-bar-fill" style={{ width: `${stepsPercent}%` }} />
                      </div>
                    </>
                  )}
                </div>
              );
            })
          )}
        </div>
      </div>

      <div className="queue-list">
        {topic.queue.length === 0 ? (
          <div className="card-body muted">No tasks in this queue yet.</div>
        ) : (
          topic.queue.map((task) => (
            <div key={task.id} className="queue-item" data-status={task.status}>
              <span className={`pill ${statusPill(task.status)}`}>{task.status}</span>
              <div className="queue-item-body stack">
                <div className="queue-item-title">{task.title}</div>
                {task.status === "locked" && task.unlock !== undefined && (
                  <p className="muted" data-testid="task-locked-reason">
                    {task.unlock}
                  </p>
                )}
                <div className="queue-item-meta">
                  {task.kind}
                  {task.effort !== undefined ? ` · ${task.effort}` : ""}
                </div>
                {task.exercise !== undefined && <ExercisePreview task={task.id} />}
              </div>
              <button
                className="btn btn-sm"
                type="button"
                disabled={task.status === "locked"}
                onClick={() => onSelectTask(task.id)}
              >
                {task.status === "todo" ? "Start" : "Open"}
              </button>
            </div>
          ))
        )}
      </div>
    </div>
  );
}

export function TopicsView({
  data,
  activeTopicId,
  onSelectTopic,
  onSelectTask,
  onOpenAuthor,
}: TopicsViewProps) {
  const topics = data.state.topics;
  const selected = topics.find((topic) => topic.id === activeTopicId) ?? topics[0] ?? null;

  return (
    <div className="topics-view" data-testid="topics-view">
      <div className="page-header">
        <div>
          <h1>Topics</h1>
          <p className="page-subtitle">Milestones, the full queue, and exercise traces.</p>
        </div>
        <div className="row">
          <button
            className="btn"
            type="button"
            data-testid="new-topic-btn"
            onClick={() => onOpenAuthor("topic", "")}
          >
            + New topic
          </button>
          <button
            className="btn btn-primary"
            type="button"
            data-testid="write-unit-btn"
            disabled={selected === null}
            onClick={() => {
              if (selected !== null) {
                onOpenAuthor("chat", `Write the next unit for ${selected.title} (${selected.id}).`);
              }
            }}
          >
            Write next unit
          </button>
        </div>
      </div>

      {topics.length === 0 ? (
        <div className="card">
          <div className="card-body muted">No topics yet. Start one with + New topic.</div>
        </div>
      ) : (
        <>
          <div className="nav-tabs" role="tablist" aria-label="Topics">
            {topics.map((topic) => (
              <button
                key={topic.id}
                className="nav-tab"
                type="button"
                role="tab"
                aria-selected={selected !== null && selected.id === topic.id}
                onClick={() => onSelectTopic(topic.id)}
              >
                {topic.title}
              </button>
            ))}
          </div>
          {selected !== null && <TopicCard key={selected.id} topic={selected} onSelectTask={onSelectTask} />}
        </>
      )}
    </div>
  );
}
