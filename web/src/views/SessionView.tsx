import { Fragment, useCallback, useEffect, useMemo, useState } from "react";
import { getUnit } from "../api";
import { Details } from "../components/Details";
import { LessonFrame } from "../components/LessonFrame";
import { TutorRetireCard, TutorSuggestedCard } from "../components/TutorCards";
import { clearDraft, readDraft, unitDraftKey, writeDraft } from "../drafts";
import { gradingNotices } from "../grading";
import { layoutSkillDag } from "../layoutGraph";
import { minutesOn, openingTab, todayLine } from "../today";
import { ProduceForm, hintsFor, labelsFor } from "../components/ProduceForm";
import { RecallMode } from "../components/RecallMode";
import { UnitRunner } from "../components/UnitRunner";
import {
  nextAction,
  notReadyLine,
  pickNextTask,
  unlockedLine,
  unprovenStatus,
  waitingLine,
} from "../readiness";
import type { NextAction } from "../readiness";
import type { SkillProgress, StatePayload, Topic, TutorResponse, UnitResponse } from "../types";

export interface SessionViewProps {
  data: StatePayload;
  activeTopicId: string | null;
  activeTaskId: string | null;
  answerTaskId?: string | null;
  providerReady: boolean;
  tutor: TutorResponse | null;
  onSelectTask: (taskId: string) => void;
  onRefresh: () => void;
  onOpenTutor: () => void;
  onTutorChanged: () => Promise<void> | void;
}

type SessionMode = "recall" | "unit" | "wrapup";

let lastSessionMode: SessionMode | null = null;

function errorText(err: unknown): string {
  return err instanceof Error ? err.message : "Something went wrong.";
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
  next,
  unproven,
  onStartTask,
  onMoveOn,
  providerReady,
  startAtAnswer = false,
}: {
  response: Extract<UnitResponse, { mode: "legacy" }>;
  onRefresh: () => void;
  next?: NextAction | null;
  unproven?: string[];
  onStartTask?: (taskId: string) => void;
  onMoveOn?: () => void;
  providerReady: boolean;
  startAtAnswer?: boolean;
}) {
  const [phase, setPhase] = useState<"study" | "produce">(startAtAnswer ? "produce" : "study");

  if (phase === "produce") {
    return (
      <ProduceForm
        topic={response.topic}
        task={response.task}
        kind={response.kind}
        title={response.title}
        intro={response.submit?.intro}
        labels={labelsFor(undefined, response.submit)}
        hints={hintsFor(undefined, response.submit)}
        providerReady={providerReady}
        calculator={response.calculator}
        exercise={response.exercise}
        submissionKind={response.submit?.type === "done" ? "done" : "answers"}
        onRefresh={onRefresh}
        next={next}
        unproven={unproven}
        onStartTask={onStartTask}
        onMoveOn={onMoveOn}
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
          <a
            className="btn btn-sm"
            href={embeddable ? `/#read=${encodeURIComponent(response.task)}` : response.href}
            target="_blank"
            rel="noreferrer"
          >
            Open in new tab
          </a>
        )}
      </div>
      <div className="card-body stack">
        {embeddable ? (
          <LessonFrame
            topic={response.topic}
            task={response.task}
            src={response.embed_href ?? ""}
            title={response.title}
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

const FRONTIER_STATE: Record<FrontierItem["state"], { word: string; title: string }> = {
  done: { word: "Done", title: "You've shown this skill in a graded answer." },
  active: { word: "Now", title: "The skill your current work builds." },
  next: { word: "Next", title: "The skill that opens after this one." },
};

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
        <strong>Skills in this topic</strong>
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
              <span className="frontier-item" data-state={item.state} title={FRONTIER_STATE[item.state].title}>
                <span className="frontier-state">{FRONTIER_STATE[item.state].word}</span>
                {item.label}
              </span>
            </Fragment>
          );
        })
      )}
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
  const next = nextAction(
    pickNextTask(data.state.topics, data.derived.progress.topics),
    data.state.topics,
    data.derived.graphs,
  );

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
        <div className="card-body stack">
          {next === null ? (
            <span className="muted">Every queued task is done. Nice work.</span>
          ) : next.waiting !== null ? (
            <div className="stack" data-testid="wrapup-next-waiting">
              <p data-testid="wrapup-waiting-line">{waitingLine(next.title, next.waiting.skillName)}</p>
              <div className="row">
                {next.open !== null && (
                  <button
                    className="btn btn-primary"
                    type="button"
                    data-testid="wrapup-open-lesson"
                    onClick={() => onStartTask(next.open!.id)}
                  >
                    Open: {next.open.title}
                  </button>
                )}
                <button
                  className="btn"
                  type="button"
                  data-testid="wrapup-start-anyway"
                  onClick={() => onStartTask(next.taskId)}
                >
                  Start anyway
                </button>
              </div>
            </div>
          ) : (
            <div className="stack">
              {next.unlocked !== undefined && (
                <p data-testid="wrapup-unlocked-line">{unlockedLine(next.unlocked)}</p>
              )}
              <div className="row">
                <button
                  className="btn btn-primary"
                  type="button"
                  data-testid="wrapup-next-task"
                  onClick={() => onStartTask(next.taskId)}
                >
                  Start next task: {next.title}
                </button>
              </div>
            </div>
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
  providerReady,
  tutor,
  onSelectTask,
  onRefresh,
  onOpenTutor,
  onTutorChanged,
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
  const pick = pickNextTask(
    data.state.topics,
    data.derived.progress.topics,
    topic?.id ?? null,
    activeTaskId,
  );
  const next = nextAction(pick, data.state.topics, data.derived.graphs);

  const topicProjection = topic !== null ? data.derived.progress.topics[topic.id] : undefined;
  const topicGraph = topic !== null ? data.derived.graphs[topic.id] : undefined;
  const statusText = unprovenStatus(
    (topicProjection?.unproven ?? []).map((id) => topicGraph?.skills[id]?.name ?? id),
  );

  const activeOwner =
    activeTaskId !== null
      ? data.state.topics.find((item) => item.queue.some((task) => task.id === activeTaskId))
      : undefined;
  const activeGraph = activeOwner !== undefined ? data.derived.graphs[activeOwner.id] : undefined;
  const activeReadiness =
    activeOwner !== undefined && activeTaskId !== null
      ? data.derived.progress.topics[activeOwner.id]?.tasks[activeTaskId]
      : undefined;
  const ownerUnproven =
    activeOwner !== undefined ? (data.derived.progress.topics[activeOwner.id]?.unproven ?? []) : [];
  const lessonUnproven = Object.entries(activeGraph?.skill_tasks ?? {})
    .filter(([, ids]) => activeTaskId !== null && ids.includes(activeTaskId))
    .map(([id]) => id)
    .filter((id) => ownerUnproven.includes(id))
    .map((id) => activeGraph?.skills[id]?.name ?? id);
  const needSkill = activeReadiness !== undefined && !activeReadiness.ready
    ? activeReadiness.needs[0]
    : undefined;
  const needName = needSkill !== undefined ? (activeGraph?.skills[needSkill]?.name ?? needSkill) : "";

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

  const moveOn = useCallback(() => {
    if (pick !== null) {
      startUnitTask(pick.task.id);
    } else {
      setMode("wrapup");
    }
  }, [pick, startUnitTask]);

  return (
    <div className="stack">
      {tutor !== null && tutor.status_line !== "" && (
        <p className="tutor-status" data-testid="tutor-status-line">
          {tutor.suggested !== null || tutor.retire !== null ? (
            <button className="tutor-status-link" type="button" onClick={onOpenTutor}>
              {tutor.status_line}
              <span aria-hidden="true"> →</span>
            </button>
          ) : (
            tutor.status_line
          )}
        </p>
      )}

      {gradingNotices(data.grading).map((notice) => (
        <div className="stack" key={notice.key} data-testid={`grading-notice-${notice.key}`}>
          <p className="unproven-status">{notice.text}</p>
          <Details lines={notice.lines} testId={`grading-${notice.key}-details`} />
        </div>
      ))}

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

      {statusText !== "" && (
        <p className="unproven-status" data-testid="unproven-status">
          {statusText}
        </p>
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

      {mode === "unit" && needSkill !== undefined && (
        <p className="lesson-not-ready" data-testid="lesson-not-ready">
          {notReadyLine(needName)}
        </p>
      )}

      {mode === "unit" && activeUnit?.unlocked !== undefined && (
        <p className="unlocked-line" data-testid="lesson-unlocked">
          {unlockedLine(activeUnit.unlocked)}
        </p>
      )}

      {mode === "unit" && activeUnit?.held !== undefined && (
        <div className="card" data-testid="lesson-held">
          <div className="card-body stack">
            <p className="pill pill-error">
              This lesson didn&apos;t pass its checks. Ask your tutor to fix it.
            </p>
            <Details lines={activeUnit.held.problems} testId="lesson-held-details" />
          </div>
        </div>
      )}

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
        ) : activeUnit?.held !== undefined ? null : unitError !== null ? (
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
              next={next}
              unproven={lessonUnproven}
              onStartTask={startUnitTask}
              onMoveOn={moveOn}
              providerReady={providerReady}
            />
          ) : (
            <LegacyRunner
              key={`legacy-${unit.task}`}
              response={unit}
              startAtAnswer={unit.task === answerTaskId}
              onRefresh={onRefresh}
              next={next}
              unproven={lessonUnproven}
              onStartTask={startUnitTask}
              onMoveOn={moveOn}
              providerReady={providerReady}
            />
          )
        ) : null)}

      {mode === "wrapup" && tutor !== null && tutor.suggested !== null && (
        <TutorSuggestedCard rule={tutor.suggested} onChanged={onTutorChanged} />
      )}

      {mode === "wrapup" && tutor !== null && tutor.suggested === null && tutor.retire !== null && (
        <TutorRetireCard rule={tutor.retire} onChanged={onTutorChanged} />
      )}

      {mode === "wrapup" && <WrapupMode data={data} onStartTask={startUnitTask} />}
    </div>
  );
}
