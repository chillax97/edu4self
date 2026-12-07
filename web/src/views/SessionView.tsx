import { Fragment, useCallback, useEffect, useMemo, useRef, useState } from "react";
import { getUnit, postGrade, postInbox } from "../api";
import { clearDraft, readDraft, unitDraftKey, writeDraft } from "../drafts";
import { layoutSkillDag } from "../layoutGraph";
import { minutesOn, openingTab, todayLine } from "../today";
import { GradeChecklist, VerdictBanner } from "../components/GradeChecklist";
import { ProduceForm, labelsFor } from "../components/ProduceForm";
import { UnitRunner } from "../components/UnitRunner";
import type {
  GradeRecord,
  RecallMissing,
  RecallQuestion,
  SkillProgress,
  StatePayload,
  Topic,
  UnitResponse,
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

function errorText(err: unknown): string {
  return err instanceof Error ? err.message : "Something went wrong.";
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
