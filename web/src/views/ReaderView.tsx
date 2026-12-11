import { useEffect, useState } from "react";
import { getUnit } from "../api";
import { LessonFrame } from "../components/LessonFrame";
import type { StatePayload, UnitResponse } from "../types";

export const NOT_ON_PLAN = "This lesson is not on your plan.";

export interface ReaderViewProps {
  data: StatePayload;
  taskId: string;
}

function errorText(err: unknown): string {
  return err instanceof Error ? err.message : "Something went wrong.";
}

export function ReaderView({ data, taskId }: ReaderViewProps) {
  const task =
    data.state.topics.flatMap((topic) => topic.queue).find((item) => item.id === taskId) ?? null;
  const known = task !== null;
  const [unit, setUnit] = useState<UnitResponse | null>(null);
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    setUnit(null);
    setError(null);
    if (!known) return;
    let live = true;
    getUnit(taskId)
      .then((response) => {
        if (live) setUnit(response);
      })
      .catch((err: unknown) => {
        if (live) setError(errorText(err));
      });
    return () => {
      live = false;
    };
  }, [taskId, known]);

  const title =
    unit === null ? (task?.title ?? "") : unit.mode === "legacy" ? unit.title : unit.unit.title;

  useEffect(() => {
    document.title = title.length > 0 ? title : "edu4self";
  }, [title]);

  const embeddable =
    unit !== null &&
    unit.mode === "legacy" &&
    (unit.content_type === "html" || unit.content_type === "markdown") &&
    unit.embed_href !== null;

  return (
    <div className="reader">
      <header className="reader-bar">
        <h1 className="reader-title" data-testid="reader-title">
          {title}
        </h1>
        <span className="spacer" />
        <a className="btn btn-sm" href="/" data-testid="reader-back">
          Back to the dashboard
        </a>
      </header>
      <main className="reader-page" data-testid="reader-view">
        {task === null ? (
          <p className="reader-note" data-testid="reader-not-on-plan">
            {NOT_ON_PLAN}
          </p>
        ) : error !== null ? (
          <p className="reader-note" data-testid="reader-error">
            {error}
          </p>
        ) : unit === null ? (
          <p className="reader-note muted" data-testid="reader-loading">
            Loading the lesson…
          </p>
        ) : embeddable && unit.mode === "legacy" && unit.embed_href !== null ? (
          <LessonFrame
            key={unit.task}
            topic={unit.topic}
            task={unit.task}
            src={unit.embed_href}
            title={unit.title}
          />
        ) : (
          <p className="reader-note muted" data-testid="reader-elsewhere">
            This lesson opens in the dashboard.
          </p>
        )}
      </main>
    </div>
  );
}
