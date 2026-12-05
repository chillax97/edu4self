import { Fragment, useCallback, useEffect, useMemo, useRef, useState } from "react";
import type { ReactNode } from "react";
import {
  getAttempts,
  getHints,
  getUnit,
  postGrade,
  postHint,
  postInbox,
  postSocratic,
} from "../api";
import { checkFaded, evalCalcExpr } from "../checks";
import { layoutSkillDag } from "../layoutGraph";
import { minutesOn, openingTab, todayLine } from "../today";
import { FormulaExplorer } from "../components/FormulaExplorer";
import { Markdown } from "../components/Markdown";
import { ExerciseTrace } from "../components/ExerciseTrace";
import type {
  AttemptsResponse,
  CalcEntry,
  CodeTraceStep,
  Confidence,
  ExplainVisual,
  GradeRecord,
  HintsResponse,
  ProduceQuestion,
  RecallMissing,
  RecallQuestion,
  SkillProgress,
  SocraticTurn,
  StatePayload,
  SubmitSpec,
  TaskKind,
  Topic,
  UnitResponse,
  UnitStep,
} from "../types";

export interface SessionViewProps {
  data: StatePayload;
  activeTopicId: string | null;
  activeTaskId: string | null;
  answerTaskId?: string | null;
  onSelectTask: (taskId: string) => void;
  onRefresh: () => void;
}

type SessionMode = "recall" | "unit" | "wrapup";

let lastSessionMode: SessionMode | null = null;

const CONFIDENCE_OPTIONS: Array<{ value: Confidence; label: string }> = [
  { value: "guessed", label: "Guessed" },
  { value: "shaky", label: "Shaky" },
  { value: "solid", label: "Solid" },
];

function errorText(err: unknown): string {
  return err instanceof Error ? err.message : "Something went wrong.";
}

function readDraft(key: string): string | null {
  try {
    return window.localStorage.getItem(key);
  } catch {
    return null;
  }
}

function writeDraft(key: string, value: string): void {
  try {
    window.localStorage.setItem(key, value);
  } catch {
    return;
  }
}

function clearDraft(key: string): void {
  try {
    window.localStorage.removeItem(key);
  } catch {
    return;
  }
}

function unitDraftKey(task: string, part: string): string {
  return `edu4self.unit.${task}.${part}`;
}

function recallDraftKey(question: string): string {
  return `edu4self.recall.${question}`;
}

const COACH_HIDDEN_KEY = "edu4self.coach.hidden";

function localDate(offset = 0): string {
  const now = new Date();
  const date = new Date(now.getFullYear(), now.getMonth(), now.getDate() + offset);
  const month = String(date.getMonth() + 1).padStart(2, "0");
  const day = String(date.getDate()).padStart(2, "0");
  return `${date.getFullYear()}-${month}-${day}`;
}

function stepLabel(kind: UnitStep["kind"]): string {
  switch (kind) {
    case "predict":
      return "Predict";
    case "explain":
      return "Read";
    case "worked":
      return "Worked example";
    case "faded":
      return "Fill the gap";
    case "produce":
      return "Answer";
    default:
      return "Step";
  }
}

function pickRecallTopic(data: StatePayload, questions: RecallQuestion[], active: Topic | null): string {
  const topics = data.state.topics;
  for (const question of questions) {
    const owner = topics.find(
      (topic) =>
        data.derived.graphs[topic.id] !== undefined &&
        topic.queue.some((task) => task.id === question.from),
    );
    if (owner !== undefined) return owner.id;
  }
  const linked = topics.find((topic) => data.derived.graphs[topic.id] !== undefined);
  if (linked !== undefined) return linked.id;
  if (active !== null) return active.id;
  return topics[0]?.id ?? "general";
}

function sanitizeSvg(raw: string): string {
  if (typeof DOMParser === "undefined" || raw.trim().length === 0) return "";
  const doc = new DOMParser().parseFromString(raw, "image/svg+xml");
  const root = doc.documentElement;
  if (root.nodeName.toLowerCase() !== "svg") return "";
  const blocked = new Set(["script", "foreignobject", "iframe", "object", "embed"]);
  const scrub = (element: Element): void => {
    for (const attribute of Array.from(element.attributes)) {
      const name = attribute.name.toLowerCase();
      const value = attribute.value.trim().toLowerCase();
      if (name.startsWith("on")) {
        element.removeAttribute(attribute.name);
      } else if ((name === "href" || name === "xlink:href") && value.startsWith("javascript:")) {
        element.removeAttribute(attribute.name);
      }
    }
    for (const child of Array.from(element.children)) {
      if (blocked.has(child.tagName.toLowerCase())) {
        child.remove();
        continue;
      }
      scrub(child);
    }
  };
  scrub(root);
  return root.outerHTML;
}

function SanitizedSvg({ svg, caption }: { svg: string; caption?: string }) {
  const clean = useMemo(() => sanitizeSvg(svg), [svg]);
  if (clean.length === 0) return <p className="muted">This diagram could not be displayed.</p>;
  return (
    <figure className="skill-map-canvas">
      <div dangerouslySetInnerHTML={{ __html: clean }} />
      {caption !== undefined && caption.length > 0 && (
        <figcaption className="muted">{caption}</figcaption>
      )}
    </figure>
  );
}

function CodeTrace({
  code,
  steps,
  language,
  caption,
}: {
  code: string;
  steps: CodeTraceStep[];
  language?: string;
  caption?: string;
}) {
  const [index, setIndex] = useState(0);
  const current = steps[index] ?? null;
  const lines = code.split("\n");
  return (
    <div className="stack">
      {caption !== undefined && caption.length > 0 && <p className="muted">{caption}</p>}
      <div className="step-body">
        <pre>
          <code>
            {lines.map((line, lineIndex) => (
              <span
                key={lineIndex}
                style={{
                  display: "block",
                  background:
                    current !== null && current.line === lineIndex + 1
                      ? "var(--cobalt-soft)"
                      : undefined,
                }}
              >
                {line.length > 0 ? line : " "}
              </span>
            ))}
          </code>
        </pre>
      </div>
      <div className="row">
        <span className="pill">{language ?? "trace"}</span>
        <span className="muted">
          Step {steps.length === 0 ? 0 : index + 1} of {steps.length}
        </span>
        <span className="spacer" />
        <button
          className="btn btn-sm"
          type="button"
          disabled={index <= 0}
          onClick={() => setIndex((value) => Math.max(0, value - 1))}
        >
          Previous
        </button>
        <button
          className="btn btn-sm"
          type="button"
          disabled={index >= steps.length - 1}
          onClick={() => setIndex((value) => Math.min(Math.max(0, steps.length - 1), value + 1))}
        >
          Next
        </button>
      </div>
      {current !== null && (
        <div className="given-list">
          <span>{current.note}</span>
          {current.state !== undefined && (
            <pre>{JSON.stringify(current.state, null, 2)}</pre>
          )}
        </div>
      )}
    </div>
  );
}

function renderVisual(visual: ExplainVisual): ReactNode {
  switch (visual.kind) {
    case "formula-explorer":
      return (
        <FormulaExplorer
          formula={visual.formula}
          params={visual.params}
          unit={visual.unit}
          caption={visual.caption}
        />
      );
    case "diagram-svg":
      return <SanitizedSvg svg={visual.svg} caption={visual.caption} />;
    case "code-trace":
      return (
        <CodeTrace
          code={visual.code}
          steps={visual.steps}
          language={visual.language}
          caption={visual.caption}
        />
      );
    default:
      return null;
  }
}

function VerdictBanner({ grade }: { grade: GradeRecord }) {
  const tone = grade.passed ? "passed" : grade.follow_up !== undefined ? "follow-up" : "failed";
  const label = grade.passed ? "Passed" : grade.follow_up !== undefined ? "One quick follow-up" : "Not yet";
  return (
    <div className="verdict" data-tone={tone}>
      <strong>{label}</strong>
      <span>{grade.title}</span>
    </div>
  );
}

function GradeChecklist({ grade, labels }: { grade: GradeRecord; labels?: string[] }) {
  if (grade.questions.length === 0) return null;
  return (
    <ul className="checklist">
      {grade.questions.map((question, index) => {
        const points = Object.entries(question.points);
        const metPoints = points.filter(([, met]) => met).length;
        const missing =
          question.outcome === "met"
            ? []
            : Object.entries(question.missing ?? {}).sort(([a], [b]) =>
                a.localeCompare(b, undefined, { numeric: true }),
              );
        let label: string;
        if (question.recall !== undefined && question.recall !== null) {
          label = question.recall;
        } else {
          const prompt = labels?.[index]?.trim() ?? "";
          if (prompt.length === 0) {
            label = `Q${index + 1}`;
          } else {
            const shown = prompt.length > 120 ? `${prompt.slice(0, 120)}…` : prompt;
            label = `Q${index + 1} · ${shown}`;
          }
        }
        return (
          <li
            key={`${label}-${index}`}
            className="checklist-item"
            data-testid="grade-question"
            data-outcome={question.outcome}
          >
            <span className="checklist-mark">
              {question.outcome === "met" ? "✓" : question.outcome === "missed" ? "✗" : "?"}
            </span>
            <div>
              <div>
                <strong>{label}</strong>
              </div>
              {points.length > 0 && (
                <div className="muted" data-testid="grade-points">
                  {metPoints} of {points.length} points met
                </div>
              )}
              {question.errors.length > 0 && (
                <div className="muted">{question.errors.join(" · ")}</div>
              )}
              {missing.map(([point, text]) => (
                <div className="muted" key={point} data-testid="grade-missing">
                  {text}
                </div>
              ))}
            </div>
          </li>
        );
      })}
    </ul>
  );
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

interface ProduceFormProps {
  topic: string;
  task: string;
  kind: TaskKind;
  title: string;
  intro?: string;
  labels: string[];
  calculator: boolean;
  exercise: string | null;
  submissionKind: "answers" | "done";
  onRefresh: () => void;
  onGraded?: () => void;
  onNextTask?: () => void;
}

function ProduceForm({
  topic,
  task,
  kind,
  title,
  intro,
  labels,
  calculator,
  exercise,
  submissionKind,
  onRefresh,
  onGraded,
  onNextTask,
}: ProduceFormProps) {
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
  const [attemptId, setAttemptId] = useState<string | null>(null);
  const [grade, setGrade] = useState<GradeRecord | null>(null);
  const [pending, setPending] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [followReply, setFollowReply] = useState("");
  const [followBusy, setFollowBusy] = useState(false);
  const [followError, setFollowError] = useState<string | null>(null);
  const [socraticInput, setSocraticInput] = useState("");
  const [socraticHistory, setSocraticHistory] = useState<SocraticTurn[]>([]);
  const [socraticBusy, setSocraticBusy] = useState(false);
  const [socraticDone, setSocraticDone] = useState(false);
  const [socraticError, setSocraticError] = useState<string | null>(null);

  const showHonor = kind === "probe" || kind === "checkpoint";
  const learnerTurns = socraticHistory.filter((turn) => turn.role === "learner").length;

  function setAnswer(index: number, value: string) {
    setAnswers((current) => {
      const next = [...current];
      next[index] = value;
      writeDraft(unitDraftKey(task, "produce"), JSON.stringify(next));
      return next;
    });
  }

  function applyCalc() {
    if (calcExpr.trim().length === 0) return;
    const result = evalCalcExpr(calcExpr);
    if (result === null) {
      setError("That expression could not be evaluated.");
      return;
    }
    setCalc((current) => [...current, { expr: calcExpr, result }]);
    setCalcExpr("");
    setError(null);
  }

  async function gradeAttempt(id: string) {
    const response = await postGrade(id);
    if (response.ok === false) {
      setError(response.message);
      setPending(false);
      onRefresh();
      return;
    }
    if (response.grade.type === "grade") {
      setGrade(response.grade);
      setPending(false);
      clearDraft(unitDraftKey(task, "produce"));
      onGraded?.();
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
      setError("Write an answer before checking.");
      return;
    }
    setGrading(true);
    setError(null);
    setGrade(null);
    setPending(false);
    setFollowError(null);
    setSocraticError(null);
    setSocraticDone(false);
    setSocraticHistory([]);
    setSocraticInput("");
    try {
      const receipt = await postInbox({
        topic,
        task,
        kind: submissionKind,
        title,
        fields,
        confidence,
        honor,
        calc: calc.length > 0 ? calc : undefined,
      });
      setAttemptId(receipt.id);
      await gradeAttempt(receipt.id);
    } catch (err) {
      setError(errorText(err));
    } finally {
      setGrading(false);
    }
  }

  async function submitFollowUp() {
    if (grade === null || grade.follow_up === undefined) return;
    const follow = grade.follow_up;
    if (attemptId === null || followReply.trim().length === 0) return;
    setFollowBusy(true);
    setFollowError(null);
    try {
      const receipt = await postInbox({
        topic: grade.topic,
        task: grade.task,
        kind: "follow-up",
        ref: attemptId,
        fields: { [follow.text]: followReply },
      });
      setAttemptId(receipt.id);
      const response = await postGrade(receipt.id);
      if (response.ok === false) {
        setFollowError(response.message);
        onRefresh();
        return;
      }
      if (response.grade.type === "grade") {
        setGrade(response.grade);
      }
      setFollowReply("");
      onRefresh();
    } catch (err) {
      setFollowError(errorText(err));
    } finally {
      setFollowBusy(false);
    }
  }

  async function sendSocratic() {
    if (attemptId === null || socraticInput.trim().length === 0 || learnerTurns >= 2) return;
    setSocraticBusy(true);
    setSocraticError(null);
    const message = socraticInput;
    const history = socraticHistory;
    setSocraticHistory([...history, { role: "learner", text: message }]);
    setSocraticInput("");
    try {
      const response = await postSocratic({ attempt: attemptId, message, history });
      const nextTurns: SocraticTurn[] = [
        ...history,
        { role: "learner", text: message },
        { role: "tutor", text: response.probe },
      ];
      setSocraticHistory(nextTurns);
      setSocraticDone(response.done);
    } catch (err) {
      setSocraticHistory(history);
      setSocraticInput(message);
      setSocraticError(errorText(err));
    } finally {
      setSocraticBusy(false);
    }
  }

  function resetForRetry() {
    setGrade(null);
    setAttemptId(null);
    setPending(false);
    setError(null);
    setFollowError(null);
    setSocraticError(null);
    setSocraticDone(false);
    setSocraticHistory([]);
    setSocraticInput("");
  }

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
          {labels.map((label, index) => (
            <label key={`${label}-${index}`} className="field">
              <span className="field-label">{label}</span>
              <textarea
                className="textarea"
                value={answers[index] ?? ""}
                onChange={(event) => setAnswer(index, event.target.value)}
              />
            </label>
          ))}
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
          {error !== null && <p className="pill pill-error">{error}</p>}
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
          {grading && (
            <div className="card grade-slot" data-testid="grade-pending" aria-live="polite">
              <div className="card-body">
                <p className="muted">Checking against the answer key…</p>
              </div>
            </div>
          )}
          {pending && !grading && (
            <div className="card" data-testid="grade-result">
              <div className="card-body">
                <p className="muted">Grading is in progress. This result will appear when ready.</p>
              </div>
            </div>
          )}
          {grade !== null && (
            <div className="stack grade-slot" data-testid="grade-result">
              <div
                className="verdict"
                data-tone={grade.passed ? "passed" : grade.follow_up !== undefined ? "follow-up" : "failed"}
              >
                <span data-testid="grade-summary">
                  <strong>{grade.passed ? "Passed" : "Not yet"}</strong> ·{" "}
                  {grade.questions.filter((question) => question.outcome === "met").length} of{" "}
                  {grade.questions.length} questions met
                </span>
              </div>
              <GradeChecklist grade={grade} labels={labels} />
              <p className="muted">{grade.detail}</p>
              {grade.follow_up !== undefined && (
                <div className="card">
                  <div className="card-body stack">
                    <span className="field-label">One quick follow-up</span>
                    <p data-testid="followup-question">{grade.follow_up.text}</p>
                    <label className="field">
                      <span className="field-label">Your answer</span>
                      <textarea
                        className="textarea"
                        data-testid="followup-input"
                        value={followReply}
                        onChange={(event) => setFollowReply(event.target.value)}
                      />
                    </label>
                    <div className="row">
                      <button
                        className="btn btn-primary"
                        type="button"
                        data-testid="followup-submit"
                        disabled={followBusy || followReply.trim().length === 0}
                        onClick={() => void submitFollowUp()}
                      >
                        {followBusy ? "Sending…" : "Submit follow-up"}
                      </button>
                    </div>
                    {followError !== null && <p className="pill pill-error">{followError}</p>}
                  </div>
                </div>
              )}
              {!grade.passed && grade.follow_up === undefined && (
                <div className="socratic-panel">
                  {socraticHistory.map((turn, index) =>
                    turn.role === "tutor" ? (
                      <div
                        key={`${turn.role}-${index}`}
                        className="socratic-turn"
                        data-role="tutor"
                        data-testid="socratic-reply"
                      >
                        {turn.text}
                      </div>
                    ) : (
                      <div
                        key={`${turn.role}-${index}`}
                        className="socratic-turn"
                        data-role="learner"
                      >
                        {turn.text}
                      </div>
                    ),
                  )}
                  {socraticBusy && (
                    <div className="socratic-turn" data-role="tutor" data-testid="socratic-pending" aria-live="polite">
                      …
                    </div>
                  )}
                  {!socraticDone && (
                    <label className="field">
                      <span className="field-label">Ask the tutor for a hint</span>
                      <textarea
                        className="textarea"
                        data-testid="socratic-input"
                        value={socraticInput}
                        disabled={socraticBusy || learnerTurns >= 2}
                        onChange={(event) => setSocraticInput(event.target.value)}
                        onKeyDown={(event) => {
                          if (event.key === "Enter" && !event.shiftKey) {
                            event.preventDefault();
                            void sendSocratic();
                          }
                        }}
                      />
                    </label>
                  )}
                  {socraticDone && (
                    <p data-testid="socratic-done">
                      The coach is done with this one. Try the question again.
                    </p>
                  )}
                  <div className="row">
                    {!socraticDone && (
                      <button
                        className="btn"
                        type="button"
                        data-testid="socratic-send"
                        disabled={socraticBusy || learnerTurns >= 2 || socraticInput.trim().length === 0}
                        onClick={() => void sendSocratic()}
                      >
                        Send
                      </button>
                    )}
                    <button className="btn btn-ghost" type="button" onClick={resetForRetry}>
                      Try again
                    </button>
                  </div>
                  {socraticError !== null && <p className="pill pill-error">{socraticError}</p>}
                </div>
              )}
              {grade.passed && (
                <div className="row">
                  {onNextTask !== undefined && (
                    <button
                      className="btn btn-primary"
                      type="button"
                      data-testid="grade-next-task"
                      onClick={onNextTask}
                    >
                      Next task
                    </button>
                  )}
                  <button className="btn btn-ghost" type="button" onClick={resetForRetry}>
                    Answer again
                  </button>
                </div>
              )}
            </div>
          )}
        </div>
      </div>
    </div>
  );
}

function labelsFor(questions: ProduceQuestion[] | undefined, submit: SubmitSpec | null): string[] {
  if (questions !== undefined && questions.length > 0) return questions.map((question) => question.prompt);
  if (submit !== null && submit.fields !== undefined && submit.fields.length > 0) return submit.fields;
  return ["Answer"];
}

function UnitRunner({
  response,
  onRefresh,
  onNextTask,
  startAtAnswer = false,
}: {
  response: Extract<UnitResponse, { mode: "unit" }>;
  onRefresh: () => void;
  onNextTask?: () => void;
  startAtAnswer?: boolean;
}) {
  const steps = response.unit.steps;
  const stepDraft = unitDraftKey(response.task, "step");
  const predictKey = (stepIndex: number) => unitDraftKey(response.task, `predict-${stepIndex}`);
  const workedKey = (stepIndex: number) => unitDraftKey(response.task, `worked-${stepIndex}`);
  const [index, setIndex] = useState(() => {
    const answerStep = startAtAnswer ? steps.findIndex((item) => item.kind === "produce") : -1;
    if (answerStep >= 0) return answerStep;
    const saved = readDraft(stepDraft);
    const parsed = saved === null ? Number.NaN : Number.parseInt(saved, 10);
    return Number.isInteger(parsed) && parsed >= 0 && parsed < steps.length ? parsed : 0;
  });
  const [predictText, setPredictText] = useState(() => readDraft(predictKey(index)) ?? "");
  const [revealedSteps, setRevealedSteps] = useState<Set<number>>(() => new Set());
  const [workedShown, setWorkedShown] = useState<Record<number, number>>(() => {
    const shown: Record<number, number> = {};
    steps.forEach((_, stepIndex) => {
      const parsed = Number.parseInt(readDraft(workedKey(stepIndex)) ?? "", 10);
      if (Number.isInteger(parsed) && parsed >= 1) shown[stepIndex] = parsed;
    });
    return shown;
  });
  const [fadedInput, setFadedInput] = useState("");
  const [fadedResult, setFadedResult] = useState<{ ok: boolean; detail: string } | null>(null);
  const [fadedError, setFadedError] = useState<string | null>(null);
  const [produceGraded, setProduceGraded] = useState(false);
  const lastIndex = useRef(index);

  useEffect(() => {
    if (lastIndex.current === index) return;
    lastIndex.current = index;
    setPredictText(readDraft(predictKey(index)) ?? "");
    setFadedInput("");
    setFadedResult(null);
    setFadedError(null);
    setProduceGraded(false);
  }, [index]);

  useEffect(() => {
    writeDraft(stepDraft, String(index));
  }, [stepDraft, index]);

  const step = steps[index] ?? null;
  if (step === null) {
    return (
      <div className="card">
        <div className="card-body muted">This unit has no steps yet.</div>
      </div>
    );
  }

  const last = index >= steps.length - 1;
  const revealed = revealedSteps.has(index);
  const workedVisible = step.kind === "worked" ? Math.min(workedShown[index] ?? 1, step.steps.length) : 0;
  const workedPending = step.kind === "worked" && workedVisible < step.steps.length;
  const nextBlocked = (step.kind === "predict" && !revealed) || workedPending;

  function renderStep(current: UnitStep): ReactNode {
    switch (current.kind) {
      case "predict":
        return (
          <div data-testid="step-predict">
            {current.title !== undefined && <h3 className="step-title">{current.title}</h3>}
            <p className="step-body">{current.prompt}</p>
            {!revealed ? (
              <>
                <label className="field">
                  <span className="field-label">Your prediction</span>
                  <textarea
                    className="textarea"
                    data-testid="predict-input"
                    value={predictText}
                    onChange={(event) => {
                      setPredictText(event.target.value);
                      writeDraft(predictKey(index), event.target.value);
                    }}
                  />
                </label>
                {predictText.trim().length === 0 && (
                  <p className="muted" data-testid="predict-hint">
                    Write a prediction to unlock Reveal.
                  </p>
                )}
                <div className="step-actions">
                  <button
                    className="btn btn-primary"
                    type="button"
                    data-testid="predict-reveal"
                    disabled={predictText.trim().length === 0}
                    onClick={() => {
                      setRevealedSteps((current) => new Set(current).add(index));
                    }}
                  >
                    Reveal
                  </button>
                </div>
              </>
            ) : (
              <>
                <div className="field">
                  <span className="field-label">Your prediction</span>
                  <p className="step-body" data-testid="predict-yours">
                    {predictText}
                  </p>
                </div>
                <div className="field">
                  <span className="field-label">What happens</span>
                  <div className="given-list">{current.reveal}</div>
                </div>
              </>
            )}
          </div>
        );
      case "explain":
        return (
          <div data-testid="step-explain">
            <h3 className="step-title">{current.heading}</h3>
            <div className="step-body">
              <Markdown text={current.body} />
            </div>
            {current.visual !== undefined && renderVisual(current.visual)}
          </div>
        );
      case "worked": {
        const shown = Math.min(workedShown[index] ?? 1, current.steps.length);
        return (
          <div data-testid="step-worked">
            {current.title !== undefined && <h3 className="step-title">{current.title}</h3>}
            <p className="step-body">{current.prompt}</p>
            <ol className="worked-steps">
              {current.steps.slice(0, shown).map((line, stepIndex) => (
                <li key={stepIndex}>{line}</li>
              ))}
            </ol>
            {shown < current.steps.length && (
              <div className="step-actions">
                <button
                  className="btn"
                  type="button"
                  data-testid="worked-next"
                  onClick={() => {
                    setWorkedShown((current) => ({ ...current, [index]: shown + 1 }));
                    writeDraft(workedKey(index), String(shown + 1));
                  }}
                >
                  Show next step
                </button>
              </div>
            )}
          </div>
        );
      }
      case "faded":
        return (
          <div data-testid="step-faded">
            {current.title !== undefined && <h3 className="step-title">{current.title}</h3>}
            <p className="step-body">{current.prompt}</p>
            {current.given !== undefined && current.given.length > 0 && (
              <div className="given-list">
                {current.given.map((line, givenIndex) => (
                  <span key={givenIndex}>{line}</span>
                ))}
              </div>
            )}
            <p className="field-label">{current.ask}</p>
            {current.check.type === "mcq" ? (
              <div className="stack">
                {current.check.options.map((option, optionIndex) => (
                  <label key={optionIndex} className="choice" data-selected={fadedInput === String(optionIndex)}>
                    <input
                      type="radio"
                      name={`faded-${index}`}
                      value={String(optionIndex)}
                      checked={fadedInput === String(optionIndex)}
                      onChange={(event) => setFadedInput(event.target.value)}
                    />
                    <span>{option}</span>
                  </label>
                ))}
              </div>
            ) : current.check.type === "number" ? (
              <input
                className="text-input"
                type="number"
                value={fadedInput}
                onChange={(event) => setFadedInput(event.target.value)}
              />
            ) : (
              <input
                className="text-input"
                type="text"
                value={fadedInput}
                onChange={(event) => setFadedInput(event.target.value)}
              />
            )}
            <div className="step-actions">
              <button
                className="btn btn-primary"
                type="button"
                data-testid="faded-check-btn"
                onClick={() => {
                  if (fadedInput.trim().length === 0) {
                    setFadedError("Pick or type an answer first.");
                    setFadedResult(null);
                    return;
                  }
                  setFadedError(null);
                  setFadedResult(checkFaded(current.check, fadedInput));
                }}
              >
                Check
              </button>
            </div>
            {fadedError !== null && <p className="pill pill-error">{fadedError}</p>}
            {fadedResult !== null && (
              <div className="stack">
                <span className={`pill ${fadedResult.ok ? "pill-passed" : "pill-failed"}`}>
                  {fadedResult.detail}
                </span>
                <div className="step-body">
                  <Markdown text={current.explain} />
                </div>
              </div>
            )}
          </div>
        );
      case "produce":
        return (
          <ProduceForm
            key={`${response.task}-produce`}
            topic={response.topic}
            task={response.task}
            kind={response.kind}
            title={response.unit.title}
            intro={current.intro ?? response.submit?.intro}
            labels={labelsFor(current.questions, response.submit)}
            calculator={response.calculator || current.calculator === true}
            exercise={current.exercise ?? response.exercise}
            submissionKind={response.submit?.type === "done" ? "done" : "answers"}
            onRefresh={onRefresh}
            onGraded={() => setProduceGraded(true)}
            onNextTask={onNextTask}
          />
        );
      default:
        return null;
    }
  }

  return (
    <div className="step-runner">
      <div className="step-progress">
        {steps.map((item, dotIndex) => (
          <span
            key={dotIndex}
            className="step-dot"
            data-state={dotIndex === index ? "current" : dotIndex < index ? "done" : undefined}
          >
            {dotIndex + 1} · {stepLabel(item.kind)}
          </span>
        ))}
      </div>
      <div className="step-card">
        <span className="step-kicker">
          {index + 1} / {steps.length} · {stepLabel(step.kind)}
        </span>
        {renderStep(step)}
      </div>
      <div className="step-actions">
        <button
          className="btn"
          type="button"
          data-testid="step-prev"
          disabled={index === 0 || (step.kind === "produce" && !produceGraded)}
          title={
            step.kind === "produce" && !produceGraded
              ? "Earlier steps are put away while you answer."
              : undefined
          }
          onClick={() => setIndex((value) => Math.max(0, value - 1))}
        >
          Back
        </button>
        <span className="spacer" />
        <button
          className="btn btn-primary"
          type="button"
          data-testid="step-next"
          disabled={last || nextBlocked}
          onClick={() => setIndex((value) => Math.min(steps.length - 1, value + 1))}
        >
          Next
        </button>
      </div>
    </div>
  );
}

function LegacyRunner({
  response,
  onRefresh,
  onNextTask,
  startAtAnswer = false,
}: {
  response: Extract<UnitResponse, { mode: "legacy" }>;
  onRefresh: () => void;
  onNextTask?: () => void;
  startAtAnswer?: boolean;
}) {
  const [phase, setPhase] = useState<"study" | "produce">(startAtAnswer ? "produce" : "study");
  const iframeRef = useRef<HTMLIFrameElement | null>(null);
  const [iframeHeight, setIframeHeight] = useState<number | null>(null);

  useEffect(() => {
    const onMessage = (event: MessageEvent) => {
      if (event.source !== iframeRef.current?.contentWindow) return;
      const height = (event.data as { edu4selfHeight?: unknown } | null)?.edu4selfHeight;
      if (typeof height === "number" && height > 0) setIframeHeight(Math.ceil(height));
    };
    window.addEventListener("message", onMessage);
    return () => window.removeEventListener("message", onMessage);
  }, []);

  if (phase === "produce") {
    return (
      <ProduceForm
        topic={response.topic}
        task={response.task}
        kind={response.kind}
        title={response.title}
        intro={response.submit?.intro}
        labels={labelsFor(undefined, response.submit)}
        calculator={response.calculator}
        exercise={response.exercise}
        submissionKind={response.submit?.type === "done" ? "done" : "answers"}
        onRefresh={onRefresh}
        onNextTask={onNextTask}
      />
    );
  }

  const embeddable =
    (response.content_type === "html" || response.content_type === "markdown") &&
    response.embed_href !== null;

  return (
    <div className="card">
      <div className="card-header">
        <div>
          <span className="step-kicker">
            {response.kind}
            {response.effort.length > 0 ? ` · ${response.effort}` : ""}
          </span>
        </div>
        {response.href !== null && (
          <a className="btn btn-sm" href={response.href} target="_blank" rel="noreferrer">
            Open in new tab
          </a>
        )}
      </div>
      <div className="card-body stack">
        {embeddable ? (
          <iframe
            ref={iframeRef}
            className="step-body"
            data-testid="legacy-iframe"
            src={response.embed_href ?? ""}
            sandbox="allow-scripts"
            title={response.title}
            style={{
              width: "100%",
              height: iframeHeight !== null ? `${iframeHeight}px` : "80vh",
              border: "1px solid var(--border)",
              borderRadius: "var(--radius)",
            }}
          />
        ) : (
          <div className="stack">
            {response.why.length > 0 && <p>{response.why}</p>}
            {response.rules.length > 0 && <div className="given-list">{response.rules}</div>}
          </div>
        )}
        <div className="row legacy-ready-bar">
          <button
            className="btn btn-primary"
            type="button"
            data-testid="legacy-ready-btn"
            onClick={() => setPhase("produce")}
          >
            Ready to answer closed-book →
          </button>
        </div>
      </div>
    </div>
  );
}

interface FrontierItem {
  id: string;
  label: string;
  state: "done" | "active" | "next";
  requires: string[];
}

function FrontierStrip({ data, topic }: { data: StatePayload; topic: Topic | null }) {
  const items = useMemo<FrontierItem[]>(() => {
    if (topic === null) return [];
    const topicId = topic.id;
    const graph = data.derived.graphs[topicId];
    if (graph !== undefined) {
      const skills: Record<string, SkillProgress> =
        data.derived.progress.topics[topicId]?.skills ?? {};
      const due = new Set(
        data.derived.progress.recall_due
          .filter((row) => row.topic === topicId)
          .map((row) => row.skill),
      );
      const layout = layoutSkillDag(graph, skills, due);
      const done = layout.nodes.filter((node) => node.state === "done");
      const current =
        layout.nodes.find((node) => node.state === "due") ??
        layout.nodes.find((node) => node.state === "ready");
      const next = layout.nodes.find(
        (node) => node.state === "ready" && node.id !== current?.id,
      );
      const out: FrontierItem[] = [];
      const lastDone = done[done.length - 1];
      if (lastDone !== undefined) {
        out.push({ id: lastDone.id, label: lastDone.skill.name, state: "done", requires: lastDone.skill.requires });
      }
      if (current !== undefined) {
        out.push({ id: current.id, label: current.skill.name, state: "active", requires: current.skill.requires });
      }
      if (next !== undefined) {
        out.push({ id: next.id, label: next.skill.name, state: "next", requires: next.skill.requires });
      }
      if (out.length === 0) {
        const first = layout.nodes[0];
        if (first !== undefined) {
          out.push({ id: first.id, label: first.skill.name, state: "next", requires: first.skill.requires });
        }
      }
      return out;
    }
    const doneTasks = topic.queue.filter((task) => task.status === "done");
    const todo = topic.queue.find((task) => task.status === "todo");
    const locked = topic.queue.find((task) => task.status === "locked");
    const out: FrontierItem[] = [];
    const lastDone = doneTasks[doneTasks.length - 1];
    if (lastDone !== undefined) {
      out.push({ id: lastDone.id, label: lastDone.title, state: "done", requires: [] });
    }
    if (todo !== undefined) {
      out.push({ id: todo.id, label: todo.title, state: "active", requires: [] });
    }
    if (locked !== undefined) {
      out.push({ id: locked.id, label: locked.title, state: "next", requires: [] });
    }
    return out;
  }, [data, topic]);

  return (
    <div className="frontier-strip" data-testid="frontier-strip">
      <span className="frontier-item">
        <strong>Your path</strong>
      </span>
      {items.length === 0 ? (
        <span className="frontier-item">Nothing mapped yet.</span>
      ) : (
        items.map((item, index) => {
          const previous = items[index - 1];
          const joined = previous !== undefined && item.requires.includes(previous.id);
          return (
            <Fragment key={`${item.label}-${index}`}>
              {index > 0 && <span className={joined ? "frontier-arrow" : "frontier-dot"}>{joined ? "→" : "·"}</span>}
              <span className="frontier-item" data-state={item.state}>
                {item.label}
              </span>
            </Fragment>
          );
        })
      )}
    </div>
  );
}

function RecallMode({
  data,
  topic,
  onRefresh,
}: {
  data: StatePayload;
  topic: Topic | null;
  onRefresh: () => void;
}) {
  const questions = data.derived.recall.questions;
  const missing = data.derived.recall.missing ?? [];
  const taskTitles = new Map(
    data.state.topics.flatMap((item) => item.queue.map((task) => [task.id, task.title] as const)),
  );
  const [answers, setAnswers] = useState<Record<string, string>>(() => {
    const initial: Record<string, string> = {};
    for (const question of questions) {
      const saved = readDraft(recallDraftKey(question.id));
      if (saved !== null) initial[question.id] = saved;
    }
    return initial;
  });
  const [grading, setGrading] = useState(false);
  const [grades, setGrades] = useState<GradeRecord[]>([]);
  const [error, setError] = useState<string | null>(null);
  const [requested, setRequested] = useState<Set<string>>(new Set());

  function questionTopic(question: RecallQuestion): string {
    if (question.topic !== undefined) return question.topic;
    const owner = data.state.topics.find(
      (item) =>
        data.derived.graphs[item.id] !== undefined &&
        item.queue.some((task) => task.id === question.from),
    );
    return owner?.id ?? topic?.id ?? data.state.topics[0]?.id ?? "general";
  }

  async function submitRecall() {
    if (questions.length === 0) return;
    const byTopic = new Map<string, { ids: string[]; fields: Record<string, string> }>();
    const order: string[] = [];
    questions.forEach((question, index) => {
      const groupTopic = questionTopic(question);
      let group = byTopic.get(groupTopic);
      if (group === undefined) {
        group = { ids: [], fields: {} };
        byTopic.set(groupTopic, group);
        order.push(groupTopic);
      }
      const base = question.q.trim().length > 0 ? question.q.trim() : `Recall ${index + 1}`;
      let key = base;
      let suffix = 2;
      while (Object.prototype.hasOwnProperty.call(group.fields, key)) {
        key = `${base} (${suffix})`;
        suffix += 1;
      }
      group.fields[key] = answers[question.id] ?? "";
      group.ids.push(question.id);
    });
    const submitted: Array<{ topic: string; ids: string[]; fields: Record<string, string> }> = [];
    for (const groupTopic of order) {
      const group = byTopic.get(groupTopic);
      if (group === undefined) continue;
      if (Object.values(group.fields).some((value) => value.trim().length > 0)) {
        submitted.push({ topic: groupTopic, ids: group.ids, fields: group.fields });
      }
    }
    if (submitted.length === 0) {
      setError("Answer at least one question.");
      return;
    }
    setGrading(true);
    setError(null);
    setGrades([]);
    try {
      const nextGrades: GradeRecord[] = [];
      for (const group of submitted) {
        const receipt = await postInbox({
          topic: group.topic,
          task: "recall",
          kind: "recall",
          title: "Warm-up Recall",
          fields: group.fields,
          recall: group.ids,
        });
        const response = await postGrade(receipt.id);
        if (response.ok === false) {
          setError(response.message);
          onRefresh();
          return;
        }
        if (response.grade.type === "grade") {
          nextGrades.push(response.grade);
        }
      }
      setGrades(nextGrades);
      for (const group of submitted) {
        for (const id of group.ids) clearDraft(recallDraftKey(id));
      }
      onRefresh();
    } catch (err) {
      setError(errorText(err));
    } finally {
      setGrading(false);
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
      setRequested((current) => new Set(current).add(`${item.topic}\u0000${item.skill}`));
      onRefresh();
    } catch (err) {
      setError(errorText(err));
    }
  }

  return (
    <div className="card">
      <div className="card-header">
        <span className="card-title">Warm-up Recall</span>
        <span className="pill pill-due">{questions.length} due</span>
      </div>
      <div className="card-body answer-form">
        {questions.length === 0 && missing.length === 0 ? (
          <p className="muted">Nothing is due for recall right now.</p>
        ) : (
          questions.map((question, index) => (
            <label key={question.id} className="field">
              <span className="field-label">
                {index + 1}. {question.q}
              </span>
              <span className="muted">
                From {taskTitles.get(question.from) ?? question.from}
                {question.calculator === true ? " · calculator allowed" : ""}
              </span>
              <textarea
                className="textarea"
                value={answers[question.id] ?? ""}
                onChange={(event) => {
                  const value = event.target.value;
                  writeDraft(recallDraftKey(question.id), value);
                  setAnswers((current) => ({ ...current, [question.id]: value }));
                }}
              />
            </label>
          ))
        )}
        {questions.length > 0 && (
          <div className="row">
            <button
              className="btn btn-primary"
              type="button"
              disabled={grading}
              onClick={() => void submitRecall()}
            >
              {grading ? "Checking against answer key…" : "Check answers"}
            </button>
          </div>
        )}
        {error !== null && <p className="pill pill-error">{error}</p>}
        {grades.map((grade) => (
          <div className="stack" data-testid="grade-result" key={grade.id}>
            <VerdictBanner grade={grade} />
            <p>{grade.detail}</p>
            <GradeChecklist grade={grade} />
          </div>
        ))}
        {missing.length > 0 && (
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
                        · {itemTopic?.title ?? item.topic} · due {item.due}
                      </span>
                    </p>
                    <p className="muted">
                      This skill is due for recall but has no recall question with an answer key yet.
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
        )}
      </div>
    </div>
  );
}

function WrapupMode({
  data,
  onStartTask,
}: {
  data: StatePayload;
  onStartTask: (taskId: string) => void;
}) {
  const today = data.server.now.length >= 10 ? data.server.now.slice(0, 10) : new Date().toISOString().slice(0, 10);
  const todayBlocks = data.blocks.filter(
    (block) => (block.ts ?? block.started ?? "").slice(0, 10) === today,
  );
  const minutes = todayBlocks.reduce((total, block) => total + (block.minutes ?? 0), 0);
  const completed = data.state.topics.flatMap((topic) =>
    (topic.history ?? [])
      .filter((entry) => entry.date === today && entry.evidence)
      .map((entry) => ({ topic: topic.title, title: entry.title ?? entry.task ?? "Task" })),
  );
  const leveled = data.state.topics.flatMap((topic) => {
    const skills: Record<string, SkillProgress> = data.derived.progress.topics[topic.id]?.skills ?? {};
    return Object.values(skills)
      .filter((skill) => skill.level >= 2 && skill.last_met === today)
      .map((skill) => ({ topic: topic.title, name: skill.name }));
  });
  const nextTask = data.state.topics
    .flatMap((topic) => topic.queue.filter((task) => task.status === "todo"))
    .find((task) => task !== undefined);

  return (
    <div className="stack">
      <div className="card">
        <div className="card-header">
          <span className="card-title">Today</span>
          <span className="pill">{minutes} focus minutes</span>
        </div>
        <div className="card-body stack">
          <div className="row">
            <span className="pill pill-done">{completed.length} tasks done</span>
            <span className="pill pill-active">{leveled.length} skills leveled up</span>
            <span className="pill">{todayBlocks.length} focus blocks</span>
          </div>
          {completed.length === 0 ? (
            <p className="muted">No completed tasks logged today yet.</p>
          ) : (
            <ul className="checklist">
              {completed.slice(0, 8).map((item, index) => (
                <li key={`${item.topic}-${index}`} className="checklist-item" data-outcome="met">
                  <span className="checklist-mark">✓</span>
                  <span>
                    {item.title} <span className="muted">· {item.topic}</span>
                  </span>
                </li>
              ))}
            </ul>
          )}
          {leveled.length > 0 && (
            <div className="row">
              {leveled.map((item, index) => (
                <span key={`${item.name}-${index}`} className="pill pill-done">
                  {item.name}
                </span>
              ))}
            </div>
          )}
        </div>
      </div>
      <div className="card">
        <div className="card-body row">
          {nextTask !== undefined ? (
            <button
              className="btn btn-primary"
              type="button"
              data-testid="wrapup-next-task"
              onClick={() => onStartTask(nextTask.id)}
            >
              Start next task: {nextTask.title}
            </button>
          ) : (
            <span className="muted">Every queued task is done. Nice work.</span>
          )}
        </div>
      </div>
    </div>
  );
}

export function SessionView({
  data,
  activeTopicId,
  activeTaskId,
  answerTaskId = null,
  onSelectTask,
  onRefresh,
}: SessionViewProps) {
  const [mode, setMode] = useState<SessionMode>(() =>
    answerTaskId !== null ? "unit" : (lastSessionMode ?? openingTab(data.derived.recall)),
  );

  useEffect(() => {
    lastSessionMode = mode;
  }, [mode]);
  const [unit, setUnit] = useState<UnitResponse | null>(null);
  const [unitLoading, setUnitLoading] = useState(false);
  const [unitError, setUnitError] = useState<string | null>(null);
  const [hiddenCoach, setHiddenCoach] = useState<string | null>(() => readDraft(COACH_HIDDEN_KEY));

  useEffect(() => {
    if (answerTaskId !== null) setMode("unit");
  }, [answerTaskId]);

  const topics = data.state.topics;
  const topic = useMemo(() => {
    if (activeTopicId !== null) {
      const found = topics.find((item) => item.id === activeTopicId);
      if (found !== undefined) return found;
    }
    if (activeTaskId !== null) {
      const owner = topics.find((item) => item.queue.some((task) => task.id === activeTaskId));
      if (owner !== undefined) return owner;
    }
    return topics[0] ?? null;
  }, [topics, activeTopicId, activeTaskId]);

  useEffect(() => {
    if (activeTaskId === null) {
      setUnit(null);
      setUnitError(null);
      setUnitLoading(false);
      return;
    }
    let live = true;
    setUnitLoading(true);
    setUnitError(null);
    setUnit(null);
    getUnit(activeTaskId)
      .then((response) => {
        if (!live) return;
        setUnit(response);
        setUnitLoading(false);
      })
      .catch((err) => {
        if (!live) return;
        setUnitError(errorText(err));
        setUnitLoading(false);
      });
    return () => {
      live = false;
    };
  }, [activeTaskId]);

  const recallDue = data.derived.recall.questions.length;
  const nextTask = data.state.topics
    .flatMap((topic) => topic.queue.filter((task) => task.status === "todo"))
    .find((task) => task.id !== activeTaskId);

  const recallDone = recallDue === 0 && data.derived.recall.sent_today;
  const comebackDays =
    data.derived.recall.comeback && typeof data.derived.recall.days_away === "number"
      ? data.derived.recall.days_away
      : null;

  const activeUnit = topic?.queue.find((task) => task.id === activeTaskId) ?? null;
  const todayKey = localDate();
  const todayText = todayLine({
    due: recallDue,
    unit: activeUnit?.title ?? null,
    minutes: minutesOn(data.blocks, todayKey),
    goal: data.config.goals.day_minutes,
  });

  const coach = data.state.coach;
  const coachShown =
    coach !== undefined &&
    (coach.date === todayKey || coach.date === localDate(-1)) &&
    coach.date !== hiddenCoach;

  const startUnitTask = useCallback(
    (taskId: string) => {
      clearDraft(unitDraftKey(taskId, "step"));
      onSelectTask(taskId);
      setMode("unit");
    },
    [onSelectTask],
  );

  return (
    <div className="stack">
      {coachShown && coach !== undefined && (
        <section className="coach-note" data-testid="coach-note">
          <div className="coach-note-head">
            <strong>{coach.headline}</strong>
            <button
              className="btn btn-ghost btn-sm"
              type="button"
              onClick={() => {
                setHiddenCoach(coach.date);
                writeDraft(COACH_HIDDEN_KEY, coach.date);
              }}
            >
              Hide
            </button>
          </div>
          <p className="coach-note-body">{coach.body}</p>
          {(coach.voices ?? []).map((voice, index) => (
            <p className="coach-note-voice muted" key={index}>
              {voice.text}
            </p>
          ))}
        </section>
      )}

      {topic !== null && (
        <header className="session-header">
          <h1 className="session-topic" data-testid="session-topic">
            {topic.title}
          </h1>
          {todayText !== "" && (
            <p className="today-line" data-testid="today-line">
              {todayText}
            </p>
          )}
        </header>
      )}

      <div className="session-rail" role="tablist" aria-label="Session mode">
        <button
          className="rail-pill"
          type="button"
          role="tab"
          aria-selected={mode === "recall"}
          data-testid="rail-recall"
          onClick={() => setMode("recall")}
        >
          Warm-up Recall
          {recallDue > 0 ? (
            <span className="badge">{recallDue}</span>
          ) : recallDone ? (
            <span className="recall-done" data-testid="recall-done">
              Done for today
            </span>
          ) : null}
        </button>
        <button
          className="rail-pill"
          type="button"
          role="tab"
          aria-selected={mode === "unit"}
          data-testid="rail-unit"
          onClick={() => setMode("unit")}
        >
          Active Unit
        </button>
        <button
          className="rail-pill"
          type="button"
          role="tab"
          aria-selected={mode === "wrapup"}
          data-testid="rail-wrapup"
          onClick={() => setMode("wrapup")}
        >
          Wrap-up
        </button>
      </div>

      {mode === "recall" && comebackDays !== null && (
        <p className="recall-comeback" data-testid="recall-comeback">
          Welcome back. You were away {comebackDays} days, so start with a few questions from memory.
        </p>
      )}

      <FrontierStrip data={data} topic={topic} />

      {mode === "recall" && <RecallMode data={data} topic={topic} onRefresh={onRefresh} />}

      {mode === "unit" &&
        (activeTaskId === null ? (
          <div className="card">
            <div className="card-body stack">
              <p className="muted">
                Pick a task from Topics or the Skill Map to start an active unit.
              </p>
            </div>
          </div>
        ) : unitLoading ? (
          <div className="card">
            <div className="card-body muted">Loading your unit…</div>
          </div>
        ) : unitError !== null ? (
          <div className="card">
            <div className="card-body stack">
              <p className="pill pill-error">{unitError}</p>
              <div className="row">
                <button
                  className="btn"
                  type="button"
                  onClick={() => {
                    setUnitError(null);
                    if (activeTaskId !== null) {
                      setUnitLoading(true);
                      getUnit(activeTaskId)
                        .then((response) => {
                          setUnit(response);
                          setUnitLoading(false);
                        })
                        .catch((err) => {
                          setUnitError(errorText(err));
                          setUnitLoading(false);
                        });
                    }
                  }}
                >
                  Retry
                </button>
              </div>
            </div>
          </div>
        ) : unit !== null ? (
          unit.mode === "unit" ? (
            <UnitRunner
              key={`unit-${unit.task}`}
              response={unit}
              startAtAnswer={unit.task === answerTaskId}
              onRefresh={onRefresh}
              onNextTask={nextTask !== undefined ? () => startUnitTask(nextTask.id) : undefined}
            />
          ) : (
            <LegacyRunner
              key={`legacy-${unit.task}`}
              response={unit}
              startAtAnswer={unit.task === answerTaskId}
              onRefresh={onRefresh}
              onNextTask={nextTask !== undefined ? () => startUnitTask(nextTask.id) : undefined}
            />
          )
        ) : null)}

      {mode === "wrapup" && <WrapupMode data={data} onStartTask={startUnitTask} />}
    </div>
  );
}
