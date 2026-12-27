import { useCallback, useEffect, useMemo, useState } from "react";
import { getUnit } from "../api";
import { Details } from "../components/Details";
import { LessonFrame } from "../components/LessonFrame";
import { readDraft, writeDraft } from "../drafts";
import { gradingNotices } from "../grading";
import { minutesOn } from "../today";
import { ProduceForm, hintsFor, labelsFor } from "../components/ProduceForm";
import { RecallMode } from "../components/RecallMode";
import {
  nextAction,
  openLessonForSkill,
  pickNextTask,
  unlockedLine,
  unprovenStatus,
} from "../readiness";
import type { NextAction } from "../readiness";
import type {
  AuthorStart,
  GraphData,
  QueueTask,
  RecallQuestion,
  SkillProgress,
  StatePayload,
  Topic,
  TopicProjection,
  TutorResponse,
  UnitResponse,
} from "../types";

export interface SessionViewProps {
  data: StatePayload;
  activeTopicId: string | null;
  activeTaskId: string | null;
  answerTaskId?: string | null;
  recallQuestionId?: string | null;
  providerReady: boolean | null;
  tutor: TutorResponse | null;
  onSelectTask: (taskId: string) => void;
  onRefresh: () => void;
  onOpenTutor: () => void;
  onCheckProviders: () => void | Promise<void>;
  onOpenProgress: () => void;
  onOpenTopics: () => void;
  onOpenAuthor: (kind: AuthorStart["kind"], text?: string) => void;
}

export type SessionMode = "auto" | "recall" | "lesson";

let lastSessionMode: SessionMode = "auto";

export function resetSessionMode(mode: SessionMode): void {
  lastSessionMode = mode;
}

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

interface WarmupSnapshot {
  ids: string[];
  byId: Record<string, RecallQuestion>;
}

function buildSnapshot(questions: RecallQuestion[], focusId: string | null): WarmupSnapshot {
  const ordered = [...questions];
  if (focusId !== null) {
    const index = ordered.findIndex((question) => question.id === focusId);
    if (index > 0) {
      const [focused] = ordered.splice(index, 1);
      if (focused !== undefined) ordered.unshift(focused);
    }
  }
  const ids: string[] = [];
  const byId: Record<string, RecallQuestion> = {};
  for (const question of ordered) {
    if (Object.prototype.hasOwnProperty.call(byId, question.id)) continue;
    byId[question.id] = question;
    ids.push(question.id);
  }
  return { ids, byId };
}

function NoModelNotice({ onCheck }: { onCheck: () => void | Promise<void> }) {
  return (
    <section className="card no-model-notice" data-testid="no-model-notice">
      <div className="card-body stack">
        <p>
          <strong>Tutor paused.</strong> Sign in to your model to keep going.
        </p>
        <p className="muted">
          edu4self needs a model to grade answers and write lessons. No model is signed in on this
          computer yet. Your lesson and saved answers are still here.
        </p>
        <div className="row">
          <button className="btn" type="button" onClick={() => void onCheck()}>
            Check again
          </button>
        </div>
      </div>
    </section>
  );
}

function LessonState({
  response,
  onRefresh,
  next,
  unproven,
  onStartTask,
  onMoveOn,
  onEngage,
  providerReady,
  startAtAnswer = false,
}: {
  response: UnitResponse;
  onRefresh: () => void;
  next?: NextAction | null;
  unproven?: string[];
  onStartTask?: (taskId: string) => void;
  onMoveOn?: () => void;
  onEngage: (taskId: string) => void;
  providerReady: boolean;
  startAtAnswer?: boolean;
}) {
  useEffect(() => {
    onEngage(response.task);
  }, [onEngage, response.task]);
  const [stage, setStage] = useState<"lesson" | "answer">(startAtAnswer ? "answer" : "lesson");
  const [answerMounted, setAnswerMounted] = useState(startAtAnswer);
  const openAnswer = useCallback(() => {
    setAnswerMounted(true);
    setStage("answer");
  }, []);
  const embeddable =
    (response.content_type === "html" || response.content_type === "markdown") &&
    response.embed_href !== null;

  return (
    <div className="stack lesson-state" data-testid="today-lesson">
      <div className="segmented" role="tablist" aria-label="Lesson steps">
        <button
          type="button"
          role="tab"
          className="seg-btn"
          aria-selected={stage === "lesson"}
          data-testid="stage-lesson"
          onClick={() => setStage("lesson")}
        >
          1. Lesson
        </button>
        <button
          type="button"
          role="tab"
          className="seg-btn"
          aria-selected={stage === "answer"}
          data-testid="stage-answer"
          onClick={openAnswer}
        >
          2. Answer from memory
        </button>
      </div>
      <div hidden={stage !== "lesson"} data-testid="lesson-panel">
        <div className="card">
          <div className="card-header">
            <div>
              <span className="step-kicker">
                {response.kind}
                {response.effort.length > 0 ? ` · ${response.effort}` : ""}
              </span>
              {!embeddable && <h2 className="card-title">{response.title}</h2>}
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
                onClick={openAnswer}
              >
                Close lesson and answer from memory
              </button>
            </div>
          </div>
        </div>
      </div>
      {answerMounted && (
        <div hidden={stage !== "answer"} data-testid="answer-panel">
          <ProduceForm
            topic={response.topic}
            task={response.task}
            kind={response.kind}
            title={response.title}
            intro={response.submit?.intro}
            labels={labelsFor(response.submit)}
            hints={hintsFor(response.submit)}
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
        </div>
      )}
    </div>
  );
}

function HeldLessonCard({
  task,
  nextReady,
  onFix,
  onNextReady,
}: {
  task: QueueTask;
  nextReady: QueueTask | null;
  onFix: () => void;
  onNextReady: () => void;
}) {
  const problems = task.held?.problems ?? [];
  return (
    <div className="card" data-testid="held-lesson-card">
      <div className="card-body stack">
        <span className="step-kicker">Lesson held</span>
        <h2 className="card-title">{task.title}</h2>
        <p className="muted">
          This lesson didn&apos;t pass its checks. Ask your tutor to fix it. You can study it after the
          fix.
        </p>
        <details data-testid="held-details">
          <summary>Why it was held</summary>
          <div className="skill-details-body">
            {problems.length > 0 ? (
              problems.map((line, index) => (
                <span className="muted" key={index}>
                  {line}
                </span>
              ))
            ) : (
              <span className="muted">This lesson didn&apos;t pass its checks.</span>
            )}
          </div>
        </details>
        <div className="row">
          <button className="btn btn-primary" type="button" data-testid="held-fix-btn" onClick={onFix}>
            Ask tutor to fix this lesson
          </button>
          {nextReady !== null && (
            <button className="btn" type="button" data-testid="held-next-btn" onClick={onNextReady}>
              Next ready lesson
            </button>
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
  recallQuestionId = null,
  providerReady,
  tutor,
  onSelectTask,
  onRefresh,
  onOpenTutor,
  onCheckProviders,
  onOpenProgress,
  onOpenTopics,
  onOpenAuthor,
}: SessionViewProps) {
  const initialMode: SessionMode = answerTaskId !== null ? "lesson" : lastSessionMode;
  const [mode, setMode] = useState<SessionMode>(initialMode);
  useEffect(() => {
    lastSessionMode = mode;
  }, [mode]);
  const [unit, setUnit] = useState<UnitResponse | null>(null);
  const [unitLoading, setUnitLoading] = useState(false);
  const [unitError, setUnitError] = useState<string | null>(null);
  const [hiddenCoach, setHiddenCoach] = useState<string | null>(() => readDraft(COACH_HIDDEN_KEY));
  const [warmupDismissed, setWarmupDismissed] = useState(false);
  const [forceDone, setForceDone] = useState(false);
  const [engagedTaskId, setEngagedTaskId] = useState<string | null>(null);

  const topics = data.state.topics;
  const recallQuestions = data.derived.recall.questions;
  const recallMissing = data.derived.recall.missing ?? [];

  const [warmupSnapshot, setWarmupSnapshot] = useState<WarmupSnapshot | null>(() => {
    if (answerTaskId !== null || initialMode === "lesson") return null;
    if (initialMode === "recall" || recallQuestions.length > 0 || recallMissing.length > 0) {
      return buildSnapshot(recallQuestions, recallQuestionId);
    }
    return null;
  });

  useEffect(() => {
    if (warmupDismissed || mode === "lesson" || warmupSnapshot !== null) return;
    if (mode === "recall" || recallQuestions.length > 0 || recallMissing.length > 0) {
      setWarmupSnapshot(buildSnapshot(recallQuestions, recallQuestionId));
    }
  }, [mode, warmupDismissed, warmupSnapshot, recallQuestions, recallMissing, recallQuestionId]);

  const topic = useMemo((): Topic | null => {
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

  const activeTask = useMemo((): QueueTask | null => {
    if (activeTaskId === null) return null;
    for (const item of topics) {
      const found = item.queue.find((task) => task.id === activeTaskId);
      if (found !== undefined) return found;
    }
    return null;
  }, [topics, activeTaskId]);

  const autoPick = useMemo(() => {
    if (activeTaskId !== null) return null;
    return pickNextTask(topics, data.derived.progress.topics, topic?.id ?? null);
  }, [activeTaskId, topics, data.derived.progress.topics, topic?.id]);

  const effectiveTask = useMemo((): QueueTask | null => {
    if (activeTask !== null) return activeTask;
    if (activeTaskId === null) {
      const ordered =
        topic !== null ? [topic, ...topics.filter((item) => item.id !== topic.id)] : topics;
      for (const item of ordered) {
        const held = item.queue.find((task) => task.held !== undefined && task.status !== "done");
        if (held !== undefined) return held;
      }
    }
    if (autoPick === null) return null;
    for (const item of topics) {
      const found = item.queue.find((task) => task.id === autoPick.task.id);
      if (found !== undefined) return found;
    }
    return null;
  }, [activeTask, activeTaskId, autoPick, topics, topic]);

  const effectiveOwner = useMemo(() => {
    if (effectiveTask === null) return undefined;
    return topics.find((item) => item.queue.some((task) => task.id === effectiveTask.id));
  }, [effectiveTask, topics]);

  const effectiveProjection =
    effectiveOwner !== undefined ? data.derived.progress.topics[effectiveOwner.id] : undefined;
  const effectiveReadiness =
    effectiveTask !== null && effectiveProjection !== undefined
      ? effectiveProjection.tasks[effectiveTask.id]
      : undefined;

  const heldTask = useMemo((): QueueTask | null => {
    if (activeTask !== null && activeTask.held !== undefined) return activeTask;
    if (topic !== null) {
      const inTopic = topic.queue.find((task) => task.held !== undefined);
      if (inTopic !== undefined) return inTopic;
    }
    for (const item of topics) {
      const found = item.queue.find((task) => task.held !== undefined);
      if (found !== undefined) return found;
    }
    return null;
  }, [activeTask, topic, topics]);

  const heldOwner = useMemo(() => {
    if (heldTask === null) return undefined;
    return topics.find((item) => item.queue.some((task) => task.id === heldTask.id));
  }, [heldTask, topics]);

  const heldNextPick =
    heldTask !== null
      ? pickNextTask(
          topics,
          data.derived.progress.topics,
          heldOwner?.id ?? topic?.id ?? null,
          heldTask.id,
        )
      : null;
  const heldNextReady =
    heldNextPick !== null && heldNextPick.kind === "ready" ? heldNextPick.task : null;

  const activeTaskHeld = activeTask?.held !== undefined;

  useEffect(() => {
    if (activeTaskId === null || activeTaskHeld) {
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
  }, [activeTaskId, activeTaskHeld]);

  const nextPick = pickNextTask(
    data.state.topics,
    data.derived.progress.topics,
    topic?.id ?? null,
    effectiveTask?.id ?? activeTaskId,
  );
  const next = nextAction(nextPick, data.state.topics, data.derived.graphs);

  const topicProjection: TopicProjection | undefined =
    topic !== null ? data.derived.progress.topics[topic.id] : undefined;
  const topicGraph: GraphData | undefined = topic !== null ? data.derived.graphs[topic.id] : undefined;
  const statusText = unprovenStatus(
    (topicProjection?.unproven ?? []).map((id) => topicGraph?.skills[id]?.name ?? id),
  );

  const ownerGraph: GraphData | undefined =
    effectiveOwner !== undefined ? data.derived.graphs[effectiveOwner.id] : undefined;
  const ownerUnproven =
    effectiveOwner !== undefined
      ? (data.derived.progress.topics[effectiveOwner.id]?.unproven ?? [])
      : [];
  const lessonUnproven = Object.entries(ownerGraph?.skill_tasks ?? {})
    .filter(([, ids]) => effectiveTask !== null && ids.includes(effectiveTask.id))
    .map(([id]) => id)
    .filter((id) => ownerUnproven.includes(id))
    .map((id) => ownerGraph?.skills[id]?.name ?? id);
  const needs = effectiveReadiness !== undefined && !effectiveReadiness.ready ? effectiveReadiness.needs : [];
  const needNames = needs.map((id) => ownerGraph?.skills[id]?.name ?? id);
  const notReadyText =
    needNames.length === 1
      ? `This lesson builds on ${needNames[0]}, which isn't checked from memory yet.`
      : needNames.length > 1
        ? `This lesson builds on ${needNames.join(", ")}, which isn't checked from memory yet.`
        : "";
  const repairTask =
    needs.length > 0 && effectiveTask !== null
      ? openLessonForSkill(
          data.state.topics,
          data.derived.graphs,
          needs[0] ?? "",
          effectiveOwner?.id ?? topic?.id ?? null,
        )
      : null;
  const usableRepair =
    repairTask !== null && effectiveTask !== null && repairTask.id !== effectiveTask.id
      ? repairTask
      : null;

  const todayKey = localDate();
  const minutes = minutesOn(data.blocks, todayKey);
  const goalMinutes = data.config.goals.day_minutes;
  const topicSkills = topicProjection?.skills ?? {};
  const graphSkills = topicGraph?.skills;
  const activeSkillIds =
    graphSkills !== undefined
      ? Object.keys(graphSkills).filter((id) => graphSkills[id]?.retired !== true)
      : Object.keys(topicSkills);
  const totalSkills = activeSkillIds.length;
  const canDoCount = activeSkillIds.filter((id) => {
    const progress: SkillProgress | undefined = topicSkills[id];
    return progress !== undefined && progress.level >= 2 && !progress.skipped;
  }).length;
  const dueCount = recallQuestions.length + recallMissing.length;

  const comebackDays =
    data.derived.recall.comeback && typeof data.derived.recall.days_away === "number"
      ? data.derived.recall.days_away
      : null;

  const coach = data.state.coach;
  const coachShown =
    coach !== undefined &&
    (coach.date === todayKey || coach.date === localDate(-1)) &&
    coach.date !== hiddenCoach;

  const warmupActive =
    !warmupDismissed && (mode === "recall" || (mode !== "lesson" && warmupSnapshot !== null));
  const lessonEngaged =
    effectiveTask !== null && effectiveTask.held === undefined && engagedTaskId === effectiveTask.id;

  const taskQueue = topic?.queue ?? [];
  let stateKind:
    | "empty-vault"
    | "warmup"
    | "lesson"
    | "waiting"
    | "held"
    | "empty-queue"
    | "all-done";
  if (topics.length === 0) {
    stateKind = "empty-vault";
  } else if (forceDone) {
    stateKind = "all-done";
  } else if (mode === "lesson" && activeTask !== null && activeTask.held !== undefined) {
    stateKind = "held";
  } else if (mode === "lesson" && effectiveTask !== null && effectiveTask.held === undefined) {
    stateKind = effectiveReadiness !== undefined && !effectiveReadiness.ready ? "waiting" : "lesson";
  } else if (lessonEngaged) {
    stateKind = effectiveReadiness !== undefined && !effectiveReadiness.ready ? "waiting" : "lesson";
  } else if (warmupActive) {
    stateKind = "warmup";
  } else if (effectiveTask !== null && effectiveTask.held === undefined) {
    stateKind = effectiveReadiness !== undefined && !effectiveReadiness.ready ? "waiting" : "lesson";
  } else if (heldTask !== null) {
    stateKind = "held";
  } else if (taskQueue.length === 0) {
    stateKind = "empty-queue";
  } else {
    stateKind = "all-done";
  }

  const warmupQuestions =
    warmupSnapshot !== null
      ? warmupSnapshot.ids
          .map((id) => warmupSnapshot.byId[id])
          .filter((question): question is RecallQuestion => question !== undefined)
      : warmupActive
        ? recallQuestions
        : [];

  const startLesson = useCallback(
    (taskId: string) => {
      resetSessionMode("lesson");
      setMode("lesson");
      onSelectTask(taskId);
    },
    [onSelectTask],
  );

  const engageLesson = useCallback((taskId: string) => {
    setEngagedTaskId((current) => (current === taskId ? current : taskId));
  }, []);

  const startWarmup = useCallback(() => {
    resetSessionMode("recall");
    setWarmupDismissed(false);
    setWarmupSnapshot(buildSnapshot(recallQuestions, recallQuestionId));
    setMode("recall");
  }, [recallQuestions, recallQuestionId]);

  const finishWarmup = useCallback(() => {
    setWarmupDismissed(true);
    setWarmupSnapshot(null);
    setMode((current) => (current === "recall" ? "auto" : current));
  }, []);

  const moveOn = useCallback(() => {
    if (nextPick !== null) {
      startLesson(nextPick.task.id);
    } else {
      setForceDone(true);
    }
  }, [nextPick, startLesson]);

  const openAuthorForTask = useCallback(
    (task: QueueTask) => {
      const problem = task.held?.problems[0];
      const detail = problem !== undefined && problem.trim().length > 0 ? ` ${problem}` : "";
      onOpenAuthor("chat", `Fix the held lesson ${task.id} (${task.title}).${detail}`);
    },
    [onOpenAuthor],
  );

  const currentUnit =
    unit !== null && activeTaskId !== null && unit.task === activeTaskId ? unit : null;

  const activeUnchecked =
    activeTask !== null && activeTask.held === undefined
      ? (activeTask.unchecked?.notes ?? effectiveReadiness?.unchecked)
      : undefined;

  return (
    <div className="stack today-view">
      {providerReady === false && <NoModelNotice onCheck={onCheckProviders} />}

      {tutor !== null && (tutor.suggested !== null || tutor.retire !== null) && tutor.status_line !== "" && (
        <p className="tutor-status" data-testid="tutor-status-line">
          <button className="tutor-status-link" type="button" onClick={onOpenTutor}>
            {tutor.status_line}
            <span aria-hidden="true"> →</span>
          </button>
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

      {topics.length > 0 && topic !== null && (
        <header className="today-status-strip" data-testid="today-status-strip">
          <div className="today-strip-text">
            <h1 className="session-topic" data-testid="session-topic">
              {topic.title}
            </h1>
            <span className="today-strip-sep" aria-hidden="true">
              ·
            </span>
            <span className="today-strip-item">
              {canDoCount} of {totalSkills} skills you can do now
            </span>
            {dueCount > 0 && (
              <>
                <span className="today-strip-sep" aria-hidden="true">
                  ·
                </span>
                <span className="today-strip-item">{dueCount} fading soon</span>
              </>
            )}
            <span className="today-strip-sep" aria-hidden="true">
              ·
            </span>
            <span className="today-strip-item">
              {minutes} of {goalMinutes} focus minutes today
            </span>
          </div>
          <button
            className="btn btn-sm btn-ghost"
            type="button"
            data-testid="today-this-week"
            onClick={onOpenProgress}
          >
            This week
          </button>
        </header>
      )}

      {statusText !== "" && (
        <p className="unproven-status" data-testid="unproven-status">
          {statusText}
        </p>
      )}

      {activeTask !== null && activeTask.unlocked !== undefined && stateKind === "lesson" && (
        <p className="unlocked-line" data-testid="lesson-unlocked">
          {unlockedLine(activeTask.unlocked)}
        </p>
      )}

      {activeUnchecked !== undefined && stateKind !== "empty-vault" && (
        <div className="stack" data-testid="lesson-unchecked">
          <p className="muted">This lesson hasn&apos;t been checked yet.</p>
          <Details lines={activeUnchecked} testId="lesson-unchecked-details" />
        </div>
      )}

      {stateKind === "empty-vault" && (
        <section className="card" data-testid="today-empty-vault">
          <div className="card-body stack">
            <span className="step-kicker">Welcome</span>
            <h2 className="card-title">Pick one subject to learn with proof</h2>
            <p className="muted">Your study files stay on this computer. Answers are sent only to your chosen model provider to grade.</p>
            <div className="row">
              <button
                className="btn btn-primary"
                type="button"
                data-testid="start-new-topic"
                onClick={() =>
                  onOpenAuthor("chat", "Start a new topic. Ask me what I need to know first.")
                }
              >
                Start a new topic
              </button>
            </div>
          </div>
        </section>
      )}

      {stateKind === "warmup" && (
        <>
          {comebackDays !== null && (
            <p className="recall-comeback" data-testid="recall-comeback">
              Welcome back. You were away {comebackDays} days, so start with a few questions from
              memory.
            </p>
          )}
          <RecallMode
            data={data}
            topic={topic}
            questions={warmupQuestions}
            missing={recallMissing}
            onRefresh={onRefresh}
            onDone={finishWarmup}
          />
        </>
      )}

      {stateKind === "waiting" && effectiveTask !== null && (
        <section className="card" data-testid="waiting-lesson-card">
          <div className="card-body stack">
            <span className="step-kicker">Next lesson</span>
            <h2 className="card-title">{effectiveTask.title}</h2>
            <p className="lesson-not-ready" data-testid="lesson-not-ready">
              {notReadyText}
            </p>
            <p className="muted">Practice the skill with a warm-up, or open the ready repair lesson.</p>
            <div className="row">
              <button
                className="btn"
                type="button"
                data-testid="waiting-warmup-btn"
                onClick={startWarmup}
              >
                Start warm-up
              </button>
              {usableRepair !== null && (
                <button
                  className="btn btn-primary"
                  type="button"
                  data-testid="waiting-open-lesson"
                  onClick={() => startLesson(usableRepair.id)}
                >
                  Open: {usableRepair.title}
                </button>
              )}
            </div>
          </div>
        </section>
      )}

      {stateKind === "held" && heldTask !== null && (
        <HeldLessonCard
          task={heldTask}
          nextReady={heldNextReady}
          onFix={() => openAuthorForTask(heldTask)}
          onNextReady={() => {
            if (heldNextReady !== null) startLesson(heldNextReady.id);
          }}
        />
      )}

      {stateKind === "empty-queue" && topic !== null && (
        <section className="card" data-testid="today-empty-queue">
          <div className="card-body stack">
            <span className="step-kicker">No lessons yet</span>
            <h2 className="card-title">{topic.title}</h2>
            <p className="muted">
              This topic doesn&apos;t have any lessons yet. Ask your tutor to write the first one.
            </p>
            <div className="row">
              <button
                className="btn btn-primary"
                type="button"
                data-testid="empty-queue-ask"
                onClick={() =>
                  onOpenAuthor("chat", `Write my next lesson for ${topic.title}.`)
                }
              >
                Ask tutor for your next lesson
              </button>
            </div>
          </div>
        </section>
      )}

      {stateKind === "all-done" && (
        <section className="card" data-testid="today-all-done">
          <div className="card-body stack">
            <span className="step-kicker">All done</span>
            <h2 className="card-title">You&apos;re caught up</h2>
            <p className="muted">Every lesson in this topic is done. Nice work.</p>
            <div className="row">
              <button
                className="btn"
                type="button"
                data-testid="all-done-topics"
                onClick={onOpenTopics}
              >
                Topics
              </button>
              <button
                className="btn"
                type="button"
                data-testid="all-done-progress"
                onClick={onOpenProgress}
              >
                Progress
              </button>
            </div>
          </div>
        </section>
      )}

      {stateKind === "lesson" &&
        (unitLoading || (currentUnit === null && unitError === null) ? (
          <div className="card">
            <div className="card-body muted">Loading your lesson…</div>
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
        ) : currentUnit !== null ? (
          <LessonState
            key={`legacy-${currentUnit.task}`}
            response={currentUnit}
            startAtAnswer={currentUnit.task === answerTaskId}
            onRefresh={onRefresh}
            next={next}
            unproven={lessonUnproven}
            onStartTask={startLesson}
            onMoveOn={moveOn}
            onEngage={engageLesson}
            providerReady={providerReady === true}
          />
        ) : null)}
    </div>
  );
}
