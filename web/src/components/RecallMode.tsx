import { useState } from "react";
import { ApiError, postGrade, postInbox, postWithdraw } from "../api";
import { clearDraft, readDraft, writeDraft } from "../drafts";
import { gradeFailure, plainFailure } from "../grading";
import type { Failure } from "../grading";
import { useElapsed } from "../hooks/useElapsed";
import type { GradeRecord, RecallMissing, RecallQuestion, StatePayload, Topic } from "../types";
import { FailureNotice } from "./Details";
import { GradeChecklist, VerdictBanner } from "./GradeChecklist";
import { TeachBlock } from "./TeachBlock";

function errorText(err: unknown): string {
  return err instanceof Error ? err.message : "Something went wrong.";
}

function recallDraftKey(question: string): string {
  return `edu4self.recall.${question}`;
}

interface SavedAttempt {
  questionId: string;
  id: string;
  fingerprint: string;
  topic: string;
  fields: Record<string, string>;
}

function attemptFingerprint(topic: string, questionId: string, fields: Record<string, string>): string {
  return JSON.stringify({ topic, questionId, fields });
}

export interface RecallModeProps {
  data: StatePayload;
  topic: Topic | null;
  questions: RecallQuestion[];
  missing: RecallMissing[];
  onRefresh: () => void;
  onDone: () => void;
}

export function RecallMode({ data, topic, questions, missing, onRefresh, onDone }: RecallModeProps) {
  const taskTitles = new Map(
    data.state.topics.flatMap((item) => item.queue.map((task) => [task.id, task.title] as const)),
  );
  const [index, setIndex] = useState(0);
  const [answers, setAnswers] = useState<Record<string, string>>(() => {
    const initial: Record<string, string> = {};
    for (const question of questions) {
      const saved = readDraft(recallDraftKey(question.id));
      if (saved !== null) initial[question.id] = saved;
    }
    return initial;
  });
  const [grades, setGrades] = useState<Record<string, GradeRecord>>({});
  const [grading, setGrading] = useState(false);
  const [gradingStartedAt, setGradingStartedAt] = useState<number | null>(null);
  const [error, setError] = useState<Failure | null>(null);
  const [savedAttempt, setSavedAttempt] = useState<SavedAttempt | null>(null);
  const [requested, setRequested] = useState<Set<string>>(new Set());
  const [pending, setPending] = useState(false);
  const elapsed = useElapsed(gradingStartedAt);

  const current = questions[index] ?? null;
  const currentGrade = current !== null ? grades[current.id] : undefined;

  function questionTopic(question: RecallQuestion): string {
    if (question.topic !== undefined) return question.topic;
    const owner = data.state.topics.find(
      (item) =>
        data.derived.graphs[item.id] !== undefined &&
        item.queue.some((task) => task.id === question.from),
    );
    return owner?.id ?? topic?.id ?? data.state.topics[0]?.id ?? "general";
  }

  function setAnswer(id: string, value: string) {
    writeDraft(recallDraftKey(id), value);
    setAnswers((currentAnswers) => ({ ...currentAnswers, [id]: value }));
  }

  async function submitCurrent() {
    if (current === null || grading) return;
    const raw = answers[current.id] ?? "";
    if (raw.trim().length === 0) {
      setError(plainFailure("Answer at least one question."));
      return;
    }
    const groupTopic = questionTopic(current);
    const label = current.q.trim().length > 0 ? current.q.trim() : `Recall ${index + 1}`;
    const fields: Record<string, string> = { [label]: raw };
    const fingerprint = attemptFingerprint(groupTopic, current.id, fields);
    let working: SavedAttempt | null =
      savedAttempt !== null && savedAttempt.questionId === current.id ? { ...savedAttempt } : null;
    let isSaved = working !== null;
    setGrading(true);
    setGradingStartedAt(Date.now());
    setError(null);
    setPending(false);
    try {
      if (working !== null && working.fingerprint !== fingerprint) {
        const previous = working.id;
        try {
          await postWithdraw(previous);
          working = null;
          isSaved = false;
        } catch (err) {
          if (err instanceof ApiError && err.status === 404) {
            let response: Awaited<ReturnType<typeof postGrade>> | null = null;
            try {
              response = await postGrade(previous);
            } catch {
              response = null;
            }
            if (response !== null && response.ok !== false && response.grade.type === "grade") {
              setSavedAttempt(null);
              setGrades((all) => ({ ...all, [current.id]: response.grade as GradeRecord }));
              clearDraft(recallDraftKey(current.id));
              onRefresh();
              return;
            }
            working = null;
            isSaved = false;
          } else {
            throw err;
          }
        }
      }
      if (working === null) {
        const receipt = await postInbox({
          topic: groupTopic,
          task: "recall",
          kind: "recall",
          title: "Warm-up Recall",
          fields,
          recall: [current.id],
        });
        working = {
          questionId: current.id,
          id: receipt.id,
          fingerprint,
          topic: groupTopic,
          fields,
        };
        isSaved = true;
        setSavedAttempt({ ...working });
      }
      const response = await postGrade(working.id);
      if (response.ok === false) {
        setSavedAttempt(null);
        setError(plainFailure(response.message));
        onRefresh();
        return;
      }
      if (response.grade.type === "grade") {
        const gradeRecord = response.grade;
        setSavedAttempt(null);
        setGrades((all) => ({ ...all, [current.id]: gradeRecord }));
        clearDraft(recallDraftKey(current.id));
      } else {
        setPending(true);
      }
      onRefresh();
    } catch (err) {
      setError(gradeFailure(err, isSaved));
      onRefresh();
    } finally {
      setGrading(false);
      setGradingStartedAt(null);
    }
  }

  async function requestQuestion(item: RecallMissing) {
    try {
      await postInbox({
        topic: item.topic,
        task: "recall",
        kind: "note",
        title: "Recall question needed",
        note: [item.skill, item.name, item.due].join("\n"),
      });
      setRequested((currentSet) => new Set(currentSet).add(`${item.topic}\u0000${item.skill}`));
      onRefresh();
    } catch (err) {
      setError(plainFailure(errorText(err)));
    }
  }

  function advance() {
    if (index < questions.length - 1) {
      setIndex(index + 1);
      setError(null);
      setPending(false);
    } else {
      onDone();
    }
  }

  const showNext = current !== null && currentGrade !== undefined;
  const missingView =
    missing.length > 0 ? (
      <div className="stack" data-testid="recall-missing">
        {missing.map((item) => {
          const itemTopic = data.state.topics.find((entry) => entry.id === item.topic);
          const key = `${item.topic}\u0000${item.skill}`;
          const alreadyPending = data.inbox.pending.some(
            (entry) =>
              entry.kind === "note" &&
              entry.task === "recall" &&
              entry.topic === item.topic &&
              (entry.note ?? "").includes(item.skill),
          );
          const isRequested = requested.has(key) || alreadyPending;
          return (
            <div className="card" key={key}>
              <div className="card-body stack">
                <p>
                  <strong>{item.name}</strong>
                  <span className="muted">
                    {" "}
                    · {itemTopic?.title ?? "Your topic"} · due {item.due}
                  </span>
                </p>
                <p className="muted">
                  This skill is fading soon, but there is no recall question with an answer key yet.
                </p>
                <div className="row">
                  <button
                    className="btn"
                    type="button"
                    data-testid="recall-request-btn"
                    disabled={isRequested}
                    onClick={() => void requestQuestion(item)}
                  >
                    {isRequested ? "Requested" : "Ask tutor to write one"}
                  </button>
                </div>
              </div>
            </div>
          );
        })}
      </div>
    ) : null;

  return (
    <div className="card warmup-card">
      <div className="card-header">
        <span className="card-title">Warm-up Recall</span>
        {questions.length > 0 ? (
          <span className="pill pill-due" data-testid="recall-progress">
            question {Math.min(index + 1, questions.length)} of {questions.length}
          </span>
        ) : (
          <span className="pill pill-due">{missing.length} fading soon</span>
        )}
      </div>
      <div className="card-body answer-form">
        {questions.length === 0 && missing.length === 0 ? (
          <p className="muted">Nothing needs a check right now.</p>
        ) : null}
        {current !== null && (
          <div className="stack">
            <label className="field">
              <span className="field-label">{current.q}</span>
              <span className="muted">
                From {taskTitles.get(current.from) ?? "your lesson"}
                {current.calculator === true ? " · calculator allowed" : ""}
              </span>
              <textarea
                className="textarea"
                value={answers[current.id] ?? ""}
                disabled={grading || showNext}
                onChange={(event) => setAnswer(current.id, event.target.value)}
              />
            </label>
            {!showNext && (
              <div className="row">
                <button
                  className="btn btn-primary"
                  type="button"
                  disabled={grading}
                  onClick={() => void submitCurrent()}
                >
                  {grading ? "Checking against answer key…" : "Check answer"}
                </button>
              </div>
            )}
            {grading && elapsed >= 10 && (
              <p className="muted wait-line" data-testid="grade-elapsed">
                Still working<span aria-hidden="true"> ({elapsed}s)</span>...
              </p>
            )}
            {pending && !grading && (
              <p className="muted" data-testid="recall-pending">
                Grading is in progress. This result will appear when ready.
              </p>
            )}
          </div>
        )}
        {questions.length === 0 && missing.length > 0 && (
          <div className="row">
            <button className="btn btn-primary" type="button" onClick={onDone}>
              Continue to lesson
            </button>
          </div>
        )}
        {error !== null && <FailureNotice failure={error} testId="recall-failure" />}
        {current !== null && currentGrade !== undefined && (
          <div className="stack" data-testid="grade-result" key={currentGrade.id}>
            <VerdictBanner grade={currentGrade} />
            <p>{currentGrade.detail}</p>
            <GradeChecklist grade={currentGrade} />
            <TeachBlock teach={currentGrade.teach} />
            <div className="row">
              <button
                className="btn btn-primary"
                type="button"
                data-testid="recall-advance"
                onClick={advance}
              >
                {index < questions.length - 1 ? "Next question" : "Continue to lesson"}
              </button>
            </div>
          </div>
        )}
        {missingView}
      </div>
    </div>
  );
}
