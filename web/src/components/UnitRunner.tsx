import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import type { ReactNode } from "react";
import { ApiError, postExplain } from "../api";
import { checkFaded } from "../checks";
import { readDraft, unitDraftKey, writeDraft } from "../drafts";
import { NO_PROVIDER_TEXT, canExplain } from "../explain";
import { questionNumbers } from "../hint";
import type { NextAction } from "../readiness";
import type { CodeTraceStep, ExplainVisual, UnitResponse, UnitStep } from "../types";
import { FormulaExplorer } from "./FormulaExplorer";
import { Markdown } from "./Markdown";
import { ProduceForm, hintsFor, labelsFor } from "./ProduceForm";

const STEP_LABELS: Record<string, string> = {
  predict: "Predict",
  explain: "Read",
  worked: "Worked example",
  faded: "Fill the gap",
  produce: "Answer",
};

function stepLabel(kind: UnitStep["kind"]): string {
  return STEP_LABELS[kind] ?? "Step";
}

function explainErrorText(err: unknown): string {
  if (err instanceof ApiError && err.status === 503) return NO_PROVIDER_TEXT;
  return err instanceof Error ? err.message : "Something went wrong.";
}

interface ExplainState {
  stepIndex: number;
  blockIndex: number;
  selection: string;
  text: string | null;
  busy: boolean;
  error: string | null;
}

interface SelectionPick {
  stepIndex: number;
  text: string;
  blockIndex: number;
  top: number;
  left: number;
}

function ExplainBox({ explain, onClose }: { explain: ExplainState; onClose: () => void }) {
  return (
    <div className="explain-box" data-testid="explain-box">
      <div className="row">
        <span className="field-label">Explain</span>
        <span className="spacer" />
        <button className="btn btn-ghost btn-sm" type="button" data-testid="explain-close" onClick={onClose}>
          Close
        </button>
      </div>
      <blockquote className="explain-quote" data-testid="explain-quote">
        {explain.selection}
      </blockquote>
      {explain.busy && (
        <p className="muted" data-testid="explain-pending">
          Explaining…
        </p>
      )}
      {explain.error !== null && <p data-testid="explain-error">{explain.error}</p>}
      {explain.text !== null && <Markdown text={explain.text} className="explain-text" />}
    </div>
  );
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
export function UnitRunner({
  response,
  onRefresh,
  next,
  unproven,
  onStartTask,
  onMoveOn,
  providerReady,
  startAtAnswer = false,
}: {
  response: Extract<UnitResponse, { mode: "unit" }>;
  onRefresh: () => void;
  next?: NextAction | null;
  unproven?: string[];
  onStartTask?: (taskId: string) => void;
  onMoveOn?: () => void;
  providerReady: boolean;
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
  const [explain, setExplain] = useState<ExplainState | null>(null);
  const [pick, setPick] = useState<SelectionPick | null>(null);
  const lastIndex = useRef(index);
  const explainRef = useRef<HTMLDivElement | null>(null);
  const explainAbort = useRef<AbortController | null>(null);
  const explainSequence = useRef(0);

  const closeExplain = useCallback(() => {
    explainAbort.current?.abort();
    explainAbort.current = null;
    explainSequence.current += 1;
    setExplain(null);
    setPick(null);
  }, []);

  useEffect(() => {
    if (lastIndex.current === index) return;
    lastIndex.current = index;
    closeExplain();
    setPredictText(readDraft(predictKey(index)) ?? "");
    setFadedInput("");
    setFadedResult(null);
    setFadedError(null);
    setProduceGraded(false);
  }, [index, closeExplain]);

  useEffect(() => {
    const onKey = (event: KeyboardEvent) => {
      if (event.key === "Escape") closeExplain();
    };
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, [closeExplain]);

  useEffect(
    () => () => {
      explainAbort.current?.abort();
    },
    [],
  );

  function startExplain(chosen: SelectionPick) {
    setPick(null);
    explainAbort.current?.abort();
    explainAbort.current = null;
    const sequence = explainSequence.current + 1;
    explainSequence.current = sequence;
    if (!providerReady) {
      setExplain({
        stepIndex: chosen.stepIndex,
        blockIndex: chosen.blockIndex,
        selection: chosen.text,
        text: null,
        busy: false,
        error: NO_PROVIDER_TEXT,
      });
      return;
    }
    const controller = new AbortController();
    explainAbort.current = controller;
    setExplain({
      stepIndex: chosen.stepIndex,
      blockIndex: chosen.blockIndex,
      selection: chosen.text,
      text: null,
      busy: true,
      error: null,
    });
    postExplain({ topic: response.topic, task: response.task, selection: chosen.text }, controller.signal)
      .then((result) => {
        if (explainSequence.current !== sequence) return;
        setExplain((current) => (current === null ? current : { ...current, text: result.text, busy: false }));
      })
      .catch((err: unknown) => {
        if (explainSequence.current !== sequence) return;
        setExplain((current) =>
          current === null ? current : { ...current, busy: false, error: explainErrorText(err) },
        );
      });
  }

  function handleExplainMouseUp() {
    const selection = window.getSelection();
    if (selection === null || selection.rangeCount === 0 || selection.isCollapsed) {
      setPick(null);
      return;
    }
    const text = selection.toString().trim();
    if (!canExplain(text)) {
      setPick(null);
      return;
    }
    const range = selection.getRangeAt(0);
    const holder = explainRef.current;
    const node = range.startContainer;
    const element = node.nodeType === Node.ELEMENT_NODE ? (node as Element) : node.parentElement;
    const block = element?.closest("[data-block-index]") ?? null;
    if (
      holder === null ||
      block === null ||
      !holder.contains(block) ||
      block.closest('[data-testid="explain-box"]') !== null
    ) {
      setPick(null);
      return;
    }
    const blockIndex = Number.parseInt(block.getAttribute("data-block-index") ?? "", 10);
    if (!Number.isInteger(blockIndex)) {
      setPick(null);
      return;
    }
    const rect = range.getBoundingClientRect();
    setPick({
      stepIndex: index,
      text,
      blockIndex,
      top: Math.min(rect.bottom + 6, window.innerHeight - 48),
      left: Math.min(rect.right + 6, Math.max(8, window.innerWidth - 88)),
    });
  }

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
            <div className="step-body" ref={explainRef} onMouseUp={handleExplainMouseUp}>
              <Markdown
                text={current.body}
                blockExtras={(blockIndex) =>
                  explain !== null && explain.stepIndex === index && explain.blockIndex === blockIndex ? (
                    <ExplainBox explain={explain} onClose={closeExplain} />
                  ) : null
                }
              />
            </div>
            {pick !== null && pick.stepIndex === index && (
              <button
                className="btn btn-sm explain-trigger"
                type="button"
                data-testid="explain-trigger"
                style={{ top: `${pick.top}px`, left: `${pick.left}px` }}
                onMouseDown={(event) => event.preventDefault()}
                onClick={() => startExplain(pick)}
              >
                Explain
              </button>
            )}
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
            hints={hintsFor(current.questions, response.submit)}
            numbers={questionNumbers(current.questions)}
            providerReady={providerReady}
            calculator={response.calculator || current.calculator === true}
            exercise={current.exercise ?? response.exercise}
            submissionKind={response.submit?.type === "done" ? "done" : "answers"}
            onRefresh={onRefresh}
            onGraded={() => setProduceGraded(true)}
            next={next}
            unproven={unproven}
            onStartTask={onStartTask}
            onMoveOn={onMoveOn}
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
