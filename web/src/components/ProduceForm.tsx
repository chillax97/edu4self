import { useCallback, useEffect, useRef, useState } from "react";
import type { ReactNode } from "react";
import {
  ApiError,
  getAttempts,
  getHints,
  postGrade,
  postHint,
  postInbox,
  postQuestionHint,
  postSocratic,
  postWithdraw,
} from "../api";
import { evalCalcExpr } from "../checks";
import { clearDraft, readDraft, unitDraftKey, writeDraft } from "../drafts";
import { gradeFailure, plainFailure } from "../grading";
import type { Failure } from "../grading";
import { hintFallbackText, hintMode, hintResponseText } from "../hint";
import { useElapsed } from "../hooks/useElapsed";
import { unlockedLine, unprovenPrompt, waitingLine } from "../readiness";
import type { NextAction } from "../readiness";
import type {
  AttemptsResponse,
  CalcEntry,
  Confidence,
  GradeFollowUp,
  GradeRecord,
  HintsResponse,
  SocraticTurn,
  SubmitSpec,
  TaskKind,
} from "../types";
import { FailureNotice } from "./Details";
import { ExerciseTrace } from "./ExerciseTrace";
import { GradeChecklist } from "./GradeChecklist";
import { TeachBlock } from "./TeachBlock";

export interface ProduceFormProps {
  topic: string;
  task: string;
  kind: TaskKind;
  title: string;
  intro?: string;
  labels: string[];
  hints?: Array<string | null>;
  providerReady?: boolean;
  calculator: boolean;
  exercise: string | null;
  submissionKind: "answers" | "done";
  onRefresh: () => void;
  next?: NextAction | null;
  unproven?: string[];
  onStartTask?: (taskId: string) => void;
  onMoveOn?: () => void;
}

const CONFIDENCE_OPTIONS: Array<{ value: Confidence; label: string }> = [
  { value: "guessed", label: "Guessed" },
  { value: "shaky", label: "Shaky" },
  { value: "solid", label: "Solid" },
];

const HONOR_KINDS: ReadonlySet<TaskKind> = new Set(["probe", "checkpoint"]);

function errorText(err: unknown): string {
  return err instanceof Error ? err.message : "Something went wrong.";
}

export function labelsFor(submit: SubmitSpec | null): string[] {
  if (submit !== null && submit.fields !== undefined && submit.fields.length > 0) return submit.fields;
  return ["Answer"];
}

export function hintsFor(submit: SubmitSpec | null): Array<string | null> {
  if (submit !== null && submit.hints !== undefined && submit.hints.length > 0) return submit.hints;
  return [];
}

function buildAnswerFields(labels: string[], answers: string[]): Record<string, string> {
  const fields: Record<string, string> = {};
  labels.forEach((label, index) => {
    const base = label.trim().length > 0 ? label.trim() : `Answer ${index + 1}`;
    let key = base;
    let suffix = 2;
    while (Object.prototype.hasOwnProperty.call(fields, key)) {
      key = `${base} (${suffix})`;
      suffix += 1;
    }
    fields[key] = answers[index] ?? "";
  });
  return fields;
}

function fingerprintOf(value: {
  fields: Record<string, string>;
  confidence: Confidence | null;
  honor: boolean;
  calc: CalcEntry[];
  openedHints: number[];
}): string {
  return JSON.stringify({
    fields: value.fields,
    confidence: value.confidence,
    honor: value.honor,
    calc: value.calc,
    openedHints: value.openedHints,
  });
}

function ExercisePanel({ task }: { task: string }) {
  const [attempts, setAttempts] = useState<AttemptsResponse | null>(null);
  const [hints, setHints] = useState<HintsResponse | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);

  const load = useCallback(async () => {
    try {
      const [nextAttempts, nextHints] = await Promise.all([getAttempts(task), getHints(task)]);
      setAttempts(nextAttempts);
      setHints(nextHints);
      setError(null);
    } catch (err) {
      setError(errorText(err));
    }
  }, [task]);

  useEffect(() => {
    let live = true;
    Promise.all([getAttempts(task), getHints(task)])
      .then(([nextAttempts, nextHints]) => {
        if (!live) return;
        setAttempts(nextAttempts);
        setHints(nextHints);
        setError(null);
      })
      .catch((err) => {
        if (live) setError(errorText(err));
      });
    return () => {
      live = false;
    };
  }, [task]);

  async function openHint() {
    const next = attempts?.next_hint?.n ?? (hints?.hints.length ?? 0) + 1;
    setBusy(true);
    try {
      await postHint(task, next);
      await load();
    } catch (err) {
      setError(errorText(err));
    } finally {
      setBusy(false);
    }
  }

  return (
    <div className="card">
      <div className="card-header">
        <span className="card-title">Hints & attempts</span>
        {attempts?.stuck === true && <span className="pill pill-warning">Stuck</span>}
      </div>
      <div className="card-body stack">
        {error !== null && <p className="pill pill-error">{error}</p>}
        <div className="row">
          <span className="pill">
            {attempts === null ? "Loading…" : `${attempts.fails_in_a_row} failed runs in a row`}
          </span>
          <span className="spacer" />
          <button className="btn btn-sm" type="button" disabled={busy} onClick={() => void openHint()}>
            {busy ? "Opening…" : "Open next hint"}
          </button>
        </div>
        <ExerciseTrace attempts={attempts} hints={hints} />
      </div>
    </div>
  );
}

type GradePhase = "idle" | "grading" | "pending" | "graded";

interface PhaseNotice {
  testId: string;
  className: string;
  text: string;
  live: boolean;
}

const PHASE_NOTICES: Record<GradePhase, PhaseNotice | null> = {
  idle: null,
  grading: {
    testId: "grade-pending",
    className: "card grade-slot",
    text: "Checking against the answer key…",
    live: true,
  },
  pending: {
    testId: "grade-result",
    className: "card",
    text: "Grading is in progress. This result will appear when ready.",
    live: false,
  },
  graded: null,
};

function PhaseNoticeCard({ notice }: { notice: PhaseNotice | null }) {
  if (notice === null) return null;
  return (
    <div
      className={notice.className}
      data-testid={notice.testId}
      aria-live={notice.live ? "polite" : undefined}
    >
      <div className="card-body">
        <p className="muted">{notice.text}</p>
      </div>
    </div>
  );
}

type GradeOutcome = "passed" | "follow-up" | "failed";

const VERDICTS: Record<GradeOutcome, { tone: GradeOutcome; label: string }> = {
  passed: { tone: "passed", label: "Passed" },
  "follow-up": { tone: "follow-up", label: "Not yet" },
  failed: { tone: "failed", label: "Not yet" },
};

function outcomeOf(grade: GradeRecord): GradeOutcome {
  if (grade.passed) return "passed";
  if (grade.follow_up !== undefined) return "follow-up";
  return "failed";
}

export function FollowUpCard({
  followUp,
  topic,
  task,
  attemptId,
  onAttempt,
  onGrade,
  onRefresh,
}: {
  followUp: GradeFollowUp;
  topic: string;
  task: string;
  attemptId: string | null;
  onAttempt: (id: string) => void;
  onGrade: (grade: GradeRecord) => void;
  onRefresh: () => void;
}) {
  const [reply, setReply] = useState("");
  const [busy, setBusy] = useState(false);
  const [startedAtMs, setStartedAtMs] = useState<number | null>(null);
  const elapsed = useElapsed(startedAtMs);
  const [error, setError] = useState<Failure | null>(null);
  const savedFollowUp = useRef<{ id: string; reply: string } | null>(null);

  async function submit() {
    if (attemptId === null || reply.trim().length === 0) return;
    setBusy(true);
    setStartedAtMs(Date.now());
    setError(null);
    let saved = savedFollowUp.current !== null && savedFollowUp.current.reply === reply;
    try {
      let id: string;
      if (savedFollowUp.current !== null && savedFollowUp.current.reply === reply) {
        id = savedFollowUp.current.id;
      } else {
        if (savedFollowUp.current !== null) {
          const previous = savedFollowUp.current.id;
          try {
            await postWithdraw(previous);
          } catch (err) {
            if (err instanceof ApiError && err.status === 404) {
              let response: Awaited<ReturnType<typeof postGrade>> | null = null;
              try {
                response = await postGrade(previous);
              } catch {
                response = null;
              }
              if (response !== null && response.ok !== false && response.grade.type === "grade") {
                savedFollowUp.current = null;
                onAttempt(previous);
                onGrade(response.grade);
                setReply("");
                onRefresh();
                return;
              }
            } else {
              throw err;
            }
          }
          savedFollowUp.current = null;
        }
        const receipt = await postInbox({
          topic,
          task,
          kind: "follow-up",
          ref: attemptId,
          fields: { [followUp.text]: reply },
        });
        saved = true;
        savedFollowUp.current = { id: receipt.id, reply };
        id = receipt.id;
      }
      const response = await postGrade(id);
      if (response.ok === false) {
        savedFollowUp.current = null;
        setError(plainFailure(response.message));
        onRefresh();
        return;
      }
      if (response.grade.type === "grade") {
        savedFollowUp.current = null;
        onAttempt(id);
        onGrade(response.grade);
        setReply("");
        onRefresh();
        return;
      }
      onRefresh();
    } catch (err) {
      setError(gradeFailure(err, saved));
    } finally {
      setBusy(false);
      setStartedAtMs(null);
    }
  }

  return (
    <div className="card">
      <div className="card-body stack">
        <span className="field-label">One quick follow-up</span>
        <p data-testid="followup-question">{followUp.text}</p>
        <label className="field">
          <span className="field-label">Your answer</span>
          <textarea
            className="textarea"
            data-testid="followup-input"
            value={reply}
            onChange={(event) => setReply(event.target.value)}
          />
        </label>
        <div className="row">
          <button
            className="btn btn-primary"
            type="button"
            data-testid="followup-submit"
            disabled={busy || reply.trim().length === 0}
            onClick={() => void submit()}
          >
            {busy ? "Sending…" : "Submit follow-up"}
          </button>
        </div>
        {busy && elapsed >= 10 && (
          <p className="muted wait-line" data-testid="grade-elapsed">
            Still working<span aria-hidden="true"> ({elapsed}s)</span>...
          </p>
        )}
        {error !== null && <FailureNotice failure={error} testId="followup-failure" />}
      </div>
    </div>
  );
}

function SocraticPanel({
  attemptId,
  unproven,
  onRetry,
  onMoveOn,
}: {
  attemptId: string | null;
  unproven: string[];
  onRetry: () => void;
  onMoveOn?: () => void;
}) {
  const [input, setInput] = useState("");
  const [history, setHistory] = useState<SocraticTurn[]>([]);
  const [busy, setBusy] = useState(false);
  const [done, setDone] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const learnerTurns = history.filter((turn) => turn.role === "learner").length;

  async function send() {
    if (attemptId === null || input.trim().length === 0 || learnerTurns >= 2) return;
    setBusy(true);
    setError(null);
    const message = input;
    const prior = history;
    setHistory([...prior, { role: "learner", text: message }]);
    setInput("");
    try {
      const response = await postSocratic({ attempt: attemptId, message, history: prior });
      const nextTurns: SocraticTurn[] = [
        ...prior,
        { role: "learner", text: message },
        { role: "tutor", text: response.probe },
      ];
      setHistory(nextTurns);
      setDone(response.done);
    } catch (err) {
      setHistory(prior);
      setInput(message);
      setError(errorText(err));
    } finally {
      setBusy(false);
    }
  }

  const left = 2 - learnerTurns;
  return (
    <div className="socratic-panel">
      <div className="stack">
        <strong>Talk it over with the tutor</strong>
        <p className="muted">
          Ask what a missed question needs, or say why you think the grade is wrong. The tutor answers you and may ask
          one question back, so you can find the rest yourself. Then change your answers and try again.
        </p>
      </div>
      {history.map((turn, index) =>
        turn.role === "tutor" ? (
          <div
            key={`${turn.role}-${index}`}
            className="socratic-turn"
            data-role="tutor"
            data-testid="socratic-reply"
          >
            <span className="socratic-role">Tutor</span>
            {turn.text}
          </div>
        ) : (
          <div key={`${turn.role}-${index}`} className="socratic-turn" data-role="learner">
            <span className="socratic-role">You</span>
            {turn.text}
          </div>
        ),
      )}
      {busy && (
        <div className="socratic-turn" data-role="tutor" data-testid="socratic-pending" aria-live="polite">
          <span className="socratic-role">Tutor</span>…
        </div>
      )}
      {!done && (
        <label className="field">
          <span className="field-label">
            Your message · {left === 1 ? "1 message left" : `${left} messages left`}
          </span>
          <textarea
            className="textarea"
            data-testid="socratic-input"
            placeholder="For example: what is missing in question 2? Or: my answer to 4 is right, because…"
            value={input}
            disabled={busy || learnerTurns >= 2}
            onChange={(event) => setInput(event.target.value)}
            onKeyDown={(event) => {
              if (event.key === "Enter" && !event.shiftKey) {
                event.preventDefault();
                void send();
              }
            }}
          />
        </label>
      )}
      {done && (
        <p data-testid="socratic-done">That's the end of this conversation. Change your answers and try again.</p>
      )}
      {unproven.length > 0 && (
        <p data-testid="unproven-prompt">{unprovenPrompt(unproven)}</p>
      )}
      <div className="row">
        {!done && (
          <button
            className="btn"
            type="button"
            data-testid="socratic-send"
            disabled={busy || learnerTurns >= 2 || input.trim().length === 0}
            onClick={() => void send()}
          >
            Send
          </button>
        )}
        <button className="btn btn-ghost" type="button" onClick={onRetry}>
          Try again
        </button>
        {onMoveOn !== undefined && (
          <button className="btn" type="button" data-testid="move-on" onClick={onMoveOn}>
            Move on
          </button>
        )}
      </div>
      {error !== null && <p className="pill pill-error">{error}</p>}
    </div>
  );
}

function PassedActions({
  next,
  onReset,
  onStartTask,
}: {
  next: NextAction | null;
  onReset: () => void;
  onStartTask?: (taskId: string) => void;
}) {
  const again = (
    <button className="btn btn-ghost" type="button" onClick={onReset}>
      Answer again
    </button>
  );
  if (next === null || onStartTask === undefined) {
    return <div className="row">{again}</div>;
  }
  if (next.waiting !== null) {
    return (
      <div className="stack" data-testid="grade-next-waiting">
        <p data-testid="grade-waiting-line">{waitingLine(next.title, next.waiting.skillName)}</p>
        <div className="row">
          {next.open !== null && (
            <button
              className="btn btn-primary"
              type="button"
              data-testid="grade-open-lesson"
              onClick={() => onStartTask(next.open!.id)}
            >
              Open: {next.open.title}
            </button>
          )}
          <button
            className="btn"
            type="button"
            data-testid="grade-start-anyway"
            onClick={() => onStartTask(next.taskId)}
          >
            Start anyway
          </button>
          {again}
        </div>
      </div>
    );
  }
  return (
    <div className="stack">
      {next.unlocked !== undefined && (
        <p data-testid="grade-unlocked-line">{unlockedLine(next.unlocked)}</p>
      )}
      <div className="row">
        <button
          className="btn btn-primary"
          type="button"
          data-testid="grade-next-task"
          onClick={() => onStartTask(next.taskId)}
        >
          Next task
        </button>
        {again}
      </div>
    </div>
  );
}

function GradeResult({
  grade,
  labels,
  attemptId,
  next,
  unproven,
  onAttempt,
  onGrade,
  onRefresh,
  onReset,
  onStartTask,
  onMoveOn,
}: {
  grade: GradeRecord;
  labels: string[];
  attemptId: string | null;
  next: NextAction | null;
  unproven: string[];
  onAttempt: (id: string) => void;
  onGrade: (grade: GradeRecord) => void;
  onRefresh: () => void;
  onReset: () => void;
  onStartTask?: (taskId: string) => void;
  onMoveOn?: () => void;
}) {
  const outcome = outcomeOf(grade);
  const verdict = VERDICTS[outcome];
  const panels: Record<GradeOutcome, ReactNode> = {
    "follow-up":
      grade.follow_up === undefined ? null : (
        <FollowUpCard
          followUp={grade.follow_up}
          topic={grade.topic}
          task={grade.task}
          attemptId={attemptId}
          onAttempt={onAttempt}
          onGrade={onGrade}
          onRefresh={onRefresh}
        />
      ),
    failed: (
      <SocraticPanel
        attemptId={attemptId}
        unproven={unproven}
        onRetry={onReset}
        onMoveOn={onMoveOn}
      />
    ),
    passed: <PassedActions next={next} onReset={onReset} onStartTask={onStartTask} />,
  };
  return (
    <div className="stack grade-slot" data-testid="grade-result">
      <div className="verdict" data-tone={verdict.tone}>
        <span data-testid="grade-summary">
          <strong>{verdict.label}</strong> ·{" "}
          {grade.questions.filter((question) => question.outcome === "met").length} of{" "}
          {grade.questions.length} questions met
        </span>
      </div>
      {grade.passed && grade.questions.some((question) => question.outcome !== "met") && (
        <p data-testid="grade-earlier-met">Questions you met in an earlier try still count, so this task is passed.</p>
      )}
      <GradeChecklist grade={grade} labels={labels} />
      <p className="grade-detail" data-testid="grade-detail">{grade.detail}</p>
      <TeachBlock teach={grade.teach} />
      {panels[outcome]}
    </div>
  );
}

export function ProduceForm({
  topic,
  task,
  kind,
  title,
  intro,
  labels,
  hints = [],
  providerReady = true,
  calculator,
  exercise,
  submissionKind,
  onRefresh,
  next = null,
  unproven = [],
  onStartTask,
  onMoveOn,
}: ProduceFormProps) {
  const [hintViews, setHintViews] = useState<Record<number, { text: string; open: boolean }>>({});
  const [hintBusy, setHintBusy] = useState<number[]>([]);
  const [openedHints, setOpenedHints] = useState<number[]>([]);
  const [answers, setAnswers] = useState<string[]>(() => {
    const saved = readDraft(unitDraftKey(task, "produce"));
    if (saved !== null) {
      try {
        const parsed: unknown = JSON.parse(saved);
        if (Array.isArray(parsed)) {
          return labels.map((_, index) => (typeof parsed[index] === "string" ? parsed[index] : ""));
        }
      } catch {
        return labels.map(() => "");
      }
    }
    return labels.map(() => "");
  });
  const [confidence, setConfidence] = useState<Confidence | null>(null);
  const [honor, setHonor] = useState(false);
  const [calcExpr, setCalcExpr] = useState("");
  const [calc, setCalc] = useState<CalcEntry[]>([]);
  const [grading, setGrading] = useState(false);
  const [gradingStartedAt, setGradingStartedAt] = useState<number | null>(null);
  const elapsed = useElapsed(gradingStartedAt);
  const [attemptId, setAttemptId] = useState<string | null>(null);
  const [grade, setGrade] = useState<GradeRecord | null>(null);
  const [pending, setPending] = useState(false);
  const [error, setError] = useState<Failure | null>(null);
  const savedAttempt = useRef<{ id: string; fingerprint: string } | null>(null);

  const showHonor = HONOR_KINDS.has(kind);

  function setAnswer(index: number, value: string) {
    setAnswers((current) => {
      const next = [...current];
      next[index] = value;
      writeDraft(unitDraftKey(task, "produce"), JSON.stringify(next));
      return next;
    });
  }

  function markHintOpened(number: number) {
    setOpenedHints((current) => (current.includes(number) ? current : [...current, number]));
  }

  async function pressHint(index: number, number: number, staticHint: string | null) {
    const existing = hintViews[index];
    if (existing !== undefined) {
      if (!existing.open) markHintOpened(number);
      setHintViews((current) => {
        const view = current[index];
        if (view === undefined) return current;
        return { ...current, [index]: { ...view, open: !view.open } };
      });
      return;
    }
    if (!providerReady) {
      const text = hintFallbackText(staticHint);
      setHintViews((current) => ({ ...current, [index]: { text, open: true } }));
      markHintOpened(number);
      return;
    }
    setHintBusy((current) => (current.includes(index) ? current : [...current, index]));
    try {
      const result = await postQuestionHint({ topic, task, n: number });
      const text = hintResponseText(result, staticHint);
      setHintViews((current) => ({ ...current, [index]: { text, open: true } }));
      markHintOpened(number);
    } catch {
      const text = hintFallbackText(staticHint);
      setHintViews((current) => ({ ...current, [index]: { text, open: true } }));
      markHintOpened(number);
    } finally {
      setHintBusy((current) => current.filter((item) => item !== index));
    }
  }

  function applyCalc() {
    if (calcExpr.trim().length === 0) return;
    const result = evalCalcExpr(calcExpr);
    if (result === null) {
      setError(plainFailure("That expression could not be evaluated."));
      return;
    }
    setCalc((current) => [...current, { expr: calcExpr, result }]);
    setCalcExpr("");
    setError(null);
  }

  async function gradeAttempt(id: string) {
    const response = await postGrade(id);
    if (response.ok === false) {
      savedAttempt.current = null;
      setError(plainFailure(response.message));
      setPending(false);
      onRefresh();
      return;
    }
    if (response.grade.type === "grade") {
      savedAttempt.current = null;
      setGrade(response.grade);
      setPending(false);
      clearDraft(unitDraftKey(task, "produce"));
    } else {
      setPending(true);
    }
    onRefresh();
  }

  async function checkAnswer() {
    if (confidence === null) return;
    const fields = buildAnswerFields(labels, answers);
    const hasAnswer = Object.values(fields).some((value) => value.trim().length > 0);
    if (!hasAnswer) {
      setError(plainFailure("Write an answer before checking."));
      return;
    }
    const fingerprint = fingerprintOf({
      fields,
      confidence,
      honor,
      calc,
      openedHints: [...openedHints].sort((a, b) => a - b),
    });
    setGrading(true);
    setGradingStartedAt(Date.now());
    setError(null);
    setGrade(null);
    setPending(false);
    let saved = savedAttempt.current !== null && savedAttempt.current.fingerprint === fingerprint;
    try {
      if (saved && savedAttempt.current !== null) {
        const id = savedAttempt.current.id;
        setAttemptId(id);
        await gradeAttempt(id);
        return;
      }
      if (savedAttempt.current !== null) {
        const previous = savedAttempt.current.id;
        try {
          await postWithdraw(previous);
        } catch (err) {
          if (err instanceof ApiError && err.status === 404) {
            let response: Awaited<ReturnType<typeof postGrade>> | null = null;
            try {
              response = await postGrade(previous);
            } catch {
              response = null;
            }
            if (response !== null && response.ok !== false && response.grade.type === "grade") {
              savedAttempt.current = null;
              setAttemptId(previous);
              setGrade(response.grade);
              setPending(false);
              clearDraft(unitDraftKey(task, "produce"));
              onRefresh();
              return;
            }
          } else {
            throw err;
          }
        }
        savedAttempt.current = null;
      }
      const receipt = await postInbox({
        topic,
        task,
        kind: submissionKind,
        title,
        fields,
        confidence,
        honor,
        calc: calc.length > 0 ? calc : undefined,
        hints_opened: openedHints.length > 0 ? [...openedHints].sort((a, b) => a - b) : undefined,
      });
      saved = true;
      savedAttempt.current = { id: receipt.id, fingerprint };
      setAttemptId(receipt.id);
      await gradeAttempt(receipt.id);
    } catch (err) {
      setError(gradeFailure(err, saved));
    } finally {
      setGrading(false);
      setGradingStartedAt(null);
    }
  }

  function showGrade(next: GradeRecord) {
    setGrade((current) => {
      const answered = next.questions[0];
      if (current === null || next.kind !== "follow-up" || next.questions.length !== 1 || answered === undefined) {
        return next;
      }
      const questions = current.questions.map((question) =>
        String(question.q) === String(answered.q) ? answered : question,
      );
      return { ...next, kind: current.kind, questions };
    });
  }

  function resetForRetry() {
    savedAttempt.current = null;
    setGrade(null);
    setAttemptId(null);
    setPending(false);
    setError(null);
  }

  const phase: GradePhase =
    grading ? "grading" : pending ? "pending" : grade === null ? "idle" : "graded";
  const phaseView: Record<GradePhase, ReactNode> = {
    idle: null,
    grading: <PhaseNoticeCard notice={PHASE_NOTICES.grading} />,
    pending: <PhaseNoticeCard notice={PHASE_NOTICES.pending} />,
    graded:
      grade === null ? null : (
        <GradeResult
          grade={grade}
          labels={labels}
          attemptId={attemptId}
          next={next}
          unproven={unproven}
          onAttempt={setAttemptId}
          onGrade={showGrade}
          onRefresh={onRefresh}
          onReset={resetForRetry}
          onStartTask={onStartTask}
          onMoveOn={onMoveOn}
        />
      ),
  };

  return (
    <div className="stack" data-testid="step-produce">
      <div className="closed-book-banner" data-testid="closed-book-banner">
        <span>Closed book</span>
        <span>Answer from memory. Notes, tabs and earlier steps are put away.</span>
      </div>
      <div className="card">
        <div className="card-header">
          <span className="card-title">{title}</span>
          <span className="step-kicker">{kind}</span>
        </div>
        <div className="card-body answer-form">
          {intro !== undefined && intro.trim().length > 0 && <p className="muted">{intro}</p>}
          {labels.map((label, index) => {
            const hint = hints[index] ?? null;
            const staticHint = hint !== null && hint.trim().length > 0 ? hint : null;
            const number = index + 1;
            const mode = hintMode(providerReady, staticHint);
            const view = hintViews[index];
            const busy = hintBusy.includes(index);
            return (
              <div key={`${label}-${index}`} className="field">
                <label className="field">
                  <span className="field-label">{label}</span>
                  <textarea
                    className="textarea"
                    value={answers[index] ?? ""}
                    onChange={(event) => setAnswer(index, event.target.value)}
                  />
                </label>
                {mode !== "hidden" && (
                  <div className="row">
                    <button
                      className="btn btn-sm btn-ghost"
                      type="button"
                      aria-expanded={view?.open === true}
                      data-testid="question-hint-toggle"
                      disabled={busy}
                      onClick={() => void pressHint(index, number, staticHint)}
                    >
                      {busy ? "Writing a hint…" : "Hint"}
                    </button>
                  </div>
                )}
                {view?.open === true && (
                  <p className="muted" data-testid="question-hint">{view.text}</p>
                )}
              </div>
            );
          })}
          <div className="field">
            <span className="field-label">How sure are you?</span>
            <div className="confidence-row">
              {CONFIDENCE_OPTIONS.map((option) => (
                <button
                  key={option.value}
                  type="button"
                  className="choice"
                  data-selected={confidence === option.value}
                  data-testid={`confidence-${option.value}`}
                  onClick={() => setConfidence(option.value)}
                >
                  {option.label}
                </button>
              ))}
            </div>
            {confidence === null && (
              <p className="muted" data-testid="confidence-hint">
                Pick how sure you are to check your answer.
              </p>
            )}
          </div>
          {showHonor && (
            <label className="honor-check">
              <input
                type="checkbox"
                checked={honor}
                onChange={(event) => setHonor(event.target.checked)}
              />
              <span>I answered without notes. Unchecked, a pass is saved but does not count toward your level.</span>
            </label>
          )}
          {calculator && (
            <div className="calculator">
              <div className="calc-row">
                <input
                  className="text-input"
                  value={calcExpr}
                  placeholder="e.g. 2 * (3 + 4)"
                  aria-label="Calculator expression"
                  onChange={(event) => setCalcExpr(event.target.value)}
                />
                <button className="btn btn-sm" type="button" onClick={applyCalc}>
                  Evaluate
                </button>
              </div>
              {calc.length > 0 && (
                <div className="calc-history">
                  {calc.map((entry, index) => (
                    <span key={`${entry.expr}-${index}`}>
                      {entry.expr} = {entry.result}
                    </span>
                  ))}
                </div>
              )}
            </div>
          )}
          {exercise !== null && <ExercisePanel task={task} />}
          {error !== null && <FailureNotice failure={error} testId="grade-failure" />}
          <div className="row">
            <button
              className="btn btn-primary"
              type="button"
              data-testid="check-answer-btn"
              disabled={grading || confidence === null}
              onClick={() => void checkAnswer()}
            >
              {grading ? "Checking against answer key…" : "Check answer"}
            </button>
          </div>
          {grading && elapsed >= 10 && (
            <p className="muted wait-line" data-testid="grade-elapsed">
              Still working<span aria-hidden="true"> ({elapsed}s)</span>...
            </p>
          )}
          {phaseView[phase]}
        </div>
      </div>
    </div>
  );
}
