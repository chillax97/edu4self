import { useEffect, useMemo, useRef, useState } from "react";
import { getAttempts, getHints, postInbox } from "../api";
import { Details } from "../components/Details";
import { ExerciseTrace } from "../components/ExerciseTrace";
import { layoutSkillDag, resolveSkillAction } from "../layoutGraph";
import { pickFromQueue, unlockedLine } from "../readiness";
import { useLevelRises } from "../seenLevels";
import type { DagNode, SkillVisualState } from "../layoutGraph";
import type {
  AttemptsResponse,
  AuthorStart,
  Gate,
  GraphData,
  GraphSkill,
  HintsResponse,
  Milestone,
  QueueTask,
  StatePayload,
  TaskReadiness,
  TaskStatus,
  Topic,
} from "../types";

export interface TopicsViewProps {
  data: StatePayload;
  activeTopicId: string | null;
  onSelectTopic: (topicId: string) => void;
  onSelectTask: (taskId: string) => void;
  onRefresh: () => void;
  onOpenAuthor: (kind: AuthorStart["kind"], text?: string) => void;
}

function errorText(err: unknown): string {
  return err instanceof Error ? err.message : "Something went wrong.";
}

function statusPill(status: TaskStatus | Milestone["status"]): string {
  switch (status) {
    case "done":
      return "pill-done";
    case "active":
    case "todo":
      return "pill-active";
    case "locked":
      return "pill-locked";
    default:
      return "";
  }
}

function statusLabel(status: TaskStatus | Milestone["status"]): string {
  switch (status) {
    case "done":
      return "Done";
    case "active":
      return "In progress";
    case "todo":
      return "Ready";
    case "locked":
      return "Locked";
    default:
      return status;
  }
}

function regionName(graph: GraphData, code: string): string {
  const region = graph.regions.find((item) => item.code === code);
  return region !== undefined ? region.name : code;
}

const DAG_TITLE_LEFT = 14;
const DAG_BADGE_ROOM = 70;

function glyphWidth(character: string): number {
  if (character === " ") return 3.4;
  if (/[MW@#%]/.test(character)) return 8.6;
  if (/[A-Z0-9]/.test(character)) return 7.4;
  if (/[a-z]/.test(character)) return 6.3;
  return 5.2;
}

function fitDagTitle(name: string, width: number): { text: string; truncated: boolean; length: number } {
  const available = Math.max(40, width - DAG_TITLE_LEFT - DAG_BADGE_ROOM);
  const characters = [...name];
  const measure = (chars: string[]): number =>
    chars.reduce((sum, character) => sum + glyphWidth(character), 0);
  if (measure(characters) <= available) return { text: name, truncated: false, length: available };
  const kept: string[] = [];
  let used = 0;
  for (const character of characters) {
    if (used + glyphWidth(character) + glyphWidth("…") > available) break;
    kept.push(character);
    used += glyphWidth(character);
  }
  return { text: `${kept.join("").trimEnd()}…`, truncated: true, length: available };
}

function reviewLabel(due: string | null | undefined, todayIso: string): string {
  if (due === null || due === undefined || due === "") return "No review scheduled";
  const match = /^(\d{4})-(\d{2})-(\d{2})/.exec(due);
  if (match === null) return "No review scheduled";
  const date = Date.UTC(Number(match[1]), Number(match[2]) - 1, Number(match[3]));
  const todayMatch = /^(\d{4})-(\d{2})-(\d{2})/.exec(todayIso);
  const today =
    todayMatch === null
      ? Date.now()
      : Date.UTC(Number(todayMatch[1]), Number(todayMatch[2]) - 1, Number(todayMatch[3]));
  const days = Math.round((date - today) / 86400000);
  if (days <= 0) return "Fading soon";
  if (days === 1) return "Check again tomorrow";
  return `Check again in ${days} days`;
}

function skillStateLabel(node: DagNode): string {
  const progress = node.progress;
  if (progress !== null && progress.skipped) return "Skipped";
  switch (node.state) {
    case "done":
      return "You can do this now";
    case "covered":
      return "Done in a lesson, not checked yet";
    case "due":
      return "Fading soon";
    case "ready":
      return progress !== null && progress.met + progress.missed > 0
        ? "In progress"
        : "Ready to learn";
    case "locked":
      return "Locked";
    default:
      return "";
  }
}

function statePillClass(state: SkillVisualState): string {
  switch (state) {
    case "done":
      return "pill-done";
    case "covered":
      return "pill-covered";
    case "due":
      return "pill-due";
    case "ready":
      return "pill-active";
    case "locked":
      return "pill-locked";
    default:
      return "";
  }
}

const LEGEND_STATES: { state: SkillVisualState; label: string }[] = [
  { state: "done", label: "You can do this now" },
  { state: "covered", label: "Done in a lesson, not checked yet" },
  { state: "due", label: "Fading soon" },
  { state: "ready", label: "Ready to learn" },
  { state: "locked", label: "Locked" },
];

function Legend() {
  return (
    <div className="legend">
      {LEGEND_STATES.map((entry) => (
        <span key={entry.state} className="legend-item">
          <span className="legend-swatch" data-state={entry.state} />
          {entry.label}
        </span>
      ))}
    </div>
  );
}

function GateBanner({ gate, nextTask }: { gate: Gate; nextTask: QueueTask | null }) {
  const goal = gate.label ?? "Gate check";
  return (
    <div className="gate-banner" data-testid="gate-banner" data-level={gate.level}>
      <span className="gate-dot" aria-hidden="true" />
      <div className="gate-copy">
        <span className="gate-label">{goal}</span>
        <span className="gate-why">
          {nextTask !== null ? `Next: ${nextTask.title}` : "All tasks are done."}
        </span>
      </div>
    </div>
  );
}

function buildSkillMapPrompt(topic: Topic): string {
  return `Build a skill map (graph.json) for topic "${topic.title}" (${topic.id}). Derive skills from the existing milestones and lessons first, tag the matching files in _system/keys/ with "Skill:" lines so every task that teaches a skill links to it, then run edu4self check.`;
}

function linkSkillsPrompt(topic: Topic, skillCount: number): string {
  return `Link the ${skillCount} skills in the graph for topic "${topic.title}" (${topic.id}) to its lessons. Map each skill from the existing milestones and lessons, add "Skill:" lines to the matching files in _system/keys/, then run edu4self check.`;
}

function writeUnitPrompt(topic: Topic, skill: GraphSkill): string {
  return `Write a lesson unit for the skill "${skill.name}" (${skill.id}) in topic "${topic.title}" (${topic.id}). Teach exactly what its can-do statement promises: ${skill.can}. Link the lesson to the skill and run edu4self check when done.`;
}

function TopicSummary({ topic }: { topic: Topic }) {
  return (
    <div className="topic-summary" data-testid="topic-summary">
      <div className="row">
        <span className="topic-swatch" style={{ background: topic.color }} />
        <h2>{topic.title}</h2>
        {topic.phase !== undefined && <span className="pill">{topic.phase}</span>}
        {topic.block !== undefined && <span className="pill">{topic.block}</span>}
      </div>
      {topic.tagline !== undefined && <p className="muted">{topic.tagline}</p>}
    </div>
  );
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
              {attempts === null ? "No attempts yet" : `${attempts.fails_in_a_row} failed runs in a row`}
            </span>
            {attempts?.stuck === true && <span className="pill pill-warning">Stuck</span>}
            {nextHint !== null && (
              <span className="pill pill-due">Next hint: {nextHint.title}</span>
            )}
          </div>
          <ExerciseTrace attempts={attempts} hints={hints} />
        </div>
      )}
    </div>
  );
}

function resolveContinueTask(
  milestone: Milestone,
  topicId: string,
  queue: QueueTask[],
  readiness: Record<string, TaskReadiness>,
): QueueTask | null {
  let candidate: QueueTask | null = null;
  const currentTaskId = milestone.steps.find((step) => step.current === true)?.task;
  if (currentTaskId !== undefined) {
    candidate =
      queue.find(
        (task) => task.id === currentTaskId && task.status === "todo" && task.held === undefined,
      ) ?? null;
  }
  if (candidate === null) {
    for (const step of milestone.steps) {
      if (step.task === undefined) continue;
      const match = queue.find(
        (task) => task.id === step.task && task.status === "todo" && task.held === undefined,
      );
      if (match !== undefined) {
        candidate = match;
        break;
      }
    }
  }
  if (candidate === null) return null;
  if (readiness[candidate.id]?.ready !== false) return candidate;
  return pickFromQueue(topicId, queue, readiness)?.task ?? candidate;
}

function MilestoneLane({
  milestone,
  topicId,
  queue,
  readiness,
  expanded,
  onToggle,
  onSelectTask,
}: {
  milestone: Milestone;
  topicId: string;
  queue: QueueTask[];
  readiness: Record<string, TaskReadiness>;
  expanded: boolean;
  onToggle: (milestoneId: string) => void;
  onSelectTask: (taskId: string) => void;
}) {
  const done = milestone.steps.filter((step) => step.done === true).length;
  const total = milestone.steps.length;
  const continueTask = resolveContinueTask(milestone, topicId, queue, readiness);
  const stepsId = `milestone-steps-${milestone.id}`;
  return (
    <article
      className="milestone-lane"
      data-testid={`milestone-lane-${milestone.id}`}
      data-status={milestone.status}
    >
      <div className="milestone-lane-head">
        <span className="milestone-code">{milestone.id}</span>
        <div className="milestone-lane-main">
          <div className="milestone-lane-title">
            <h3 className="milestone-title">{milestone.title}</h3>
            <span className={`pill ${statusPill(milestone.status)}`}>{statusLabel(milestone.status)}</span>
            {milestone.estimate !== undefined && (
              <span className="pill milestone-estimate">{milestone.estimate}</span>
            )}
          </div>
          <p className="milestone-goal">{milestone.goal}</p>
        </div>
        <div className="milestone-lane-side">
          {total === 0 ? (
            <span className="muted milestone-empty" data-testid="milestone-empty">
              Tasks not written yet
            </span>
          ) : (
            <>
              <span className="milestone-count">
                {done}/{total} tasks
              </span>
              {milestone.status === "active" && continueTask !== null && (
                <button
                  className="btn btn-primary btn-sm"
                  type="button"
                  onClick={() => onSelectTask(continueTask.id)}
                >
                  Continue
                </button>
              )}
              <button
                className="btn btn-sm"
                type="button"
                aria-expanded={expanded}
                aria-controls={stepsId}
                onClick={() => onToggle(milestone.id)}
              >
                {expanded ? "Hide steps" : "Show steps"}
              </button>
            </>
          )}
        </div>
      </div>
      {expanded && total > 0 && (
        <div className="milestone-steps" id={stepsId}>
          <ol className="milestone-step-list">
            {milestone.steps.map((step, index) => {
              const state = step.done === true ? "done" : step.current === true ? "current" : "upcoming";
              return (
                <li
                  className="milestone-step"
                  data-state={state}
                  key={`${milestone.id}-${index}`}
                >
                  <span className="milestone-step-icon" aria-hidden="true">
                    {state === "done" ? "✓" : state === "current" ? "●" : "○"}
                  </span>
                  <span className="milestone-step-title">{step.title}</span>
                  {state === "current" && (
                    <span className="pill pill-active milestone-here">You are here</span>
                  )}
                </li>
              );
            })}
          </ol>
        </div>
      )}
    </article>
  );
}

function MilestonePath({
  topic,
  readiness,
  onSelectTask,
}: {
  topic: Topic;
  readiness: Record<string, TaskReadiness>;
  onSelectTask: (taskId: string) => void;
}) {
  const [expanded, setExpanded] = useState<Record<string, boolean>>(() => {
    const initial: Record<string, boolean> = {};
    for (const milestone of topic.milestones) {
      initial[milestone.id] = milestone.status === "active";
    }
    return initial;
  });

  const doneMilestones = topic.milestones.filter((milestone) => milestone.status === "done").length;
  const totalTasks = topic.queue.length;
  const doneTasks = topic.queue.filter((task) => task.status === "done").length;
  const percent = totalTasks > 0 ? Math.round((doneTasks / totalTasks) * 100) : 0;

  const toggle = (milestoneId: string) => {
    setExpanded((current) => ({ ...current, [milestoneId]: !(current[milestoneId] ?? false) }));
  };

  return (
    <section className="milestone-path" data-testid="milestone-path">
      <div className="card journey-progress">
        <div className="card-body stack">
          <span className="step-kicker">Journey progress</span>
          <p className="journey-progress-line" data-testid="journey-progress">
            {topic.milestones.length > 0
              ? `${doneMilestones} of ${topic.milestones.length} milestones done · ${doneTasks} of ${totalTasks} tasks done`
              : `${doneTasks} of ${totalTasks} tasks done`}
          </p>
          <div
            className="progress-bar"
            role="progressbar"
            aria-valuemin={0}
            aria-valuemax={Math.max(totalTasks, 1)}
            aria-valuenow={doneTasks}
            aria-label="Tasks done"
          >
            <div className="progress-bar-fill" style={{ width: `${percent}%` }} />
          </div>
        </div>
      </div>
      {topic.milestones.length > 0 && (
        <div className="milestone-lanes">
          {topic.milestones.map((milestone) => (
            <MilestoneLane
              key={milestone.id}
              milestone={milestone}
              topicId={topic.id}
              queue={topic.queue}
              readiness={readiness}
              expanded={expanded[milestone.id] ?? false}
              onToggle={toggle}
              onSelectTask={onSelectTask}
            />
          ))}
        </div>
      )}
    </section>
  );
}

function TaskQueue({
  topic,
  onSelectTask,
}: {
  topic: Topic;
  onSelectTask: (taskId: string) => void;
}) {
  const totalTasks = topic.queue.length;
  const doneTasks = topic.queue.filter((task) => task.status === "done").length;
  return (
    <section className="card" data-testid="task-queue">
      <div className="card-header">
        <span className="card-title">Tasks</span>
        <span className="muted">
          {doneTasks}/{totalTasks} done
        </span>
      </div>
      <div className="queue-list">
        {topic.queue.length === 0 ? (
          <div className="card-body muted">No tasks in this queue yet.</div>
        ) : (
          topic.queue.map((task) => (
            <div
              key={task.id}
              className="queue-item"
              data-status={task.status}
              data-held={task.held !== undefined ? "true" : undefined}
            >
              <span className={`pill ${statusPill(task.status)}`}>{statusLabel(task.status)}</span>
              <div className="queue-item-body stack">
                <div className="queue-item-title">{task.title}</div>
                {task.status === "locked" && task.unlock !== undefined && (
                  <p className="muted" data-testid="task-locked-reason">
                    {task.unlock}
                  </p>
                )}
                {task.unlocked !== undefined && (
                  <p className="muted" data-testid="task-unlocked-reason">
                    {unlockedLine(task.unlocked)}
                  </p>
                )}
                {task.held !== undefined && (
                  <div className="stack" data-testid="task-held-reason">
                    <p className="muted">
                      This lesson didn&apos;t pass its checks. Ask your tutor to fix it.
                    </p>
                    <Details lines={task.held.problems} testId="task-held-details" />
                  </div>
                )}
                {task.held === undefined && task.unchecked !== undefined && (
                  <div className="stack" data-testid="task-unchecked-reason">
                    <p className="muted">This lesson hasn&apos;t been checked yet.</p>
                    <Details lines={task.unchecked.notes} testId="task-unchecked-details" />
                  </div>
                )}
                <div className="queue-item-meta">
                  {task.kind}
                  {task.effort !== undefined ? ` · ${task.effort}` : ""}
                </div>
                {task.exercise !== undefined && <ExercisePreview task={task.id} />}
              </div>
              <div className="row">
                {task.held !== undefined && (
                  <button
                    className="btn btn-sm"
                    type="button"
                    data-testid="task-held-open"
                    onClick={() => onSelectTask(task.id)}
                  >
                    Fix lesson
                  </button>
                )}
                <button
                  className="btn btn-sm"
                  type="button"
                  disabled={task.status === "locked" || task.held !== undefined}
                  onClick={() => onSelectTask(task.id)}
                >
                  {task.status === "todo" ? "Start" : "Open"}
                </button>
              </div>
            </div>
          ))
        )}
      </div>
    </section>
  );
}

function BuildSkillMapCard({
  topic,
  onOpenAuthor,
}: {
  topic: Topic;
  onOpenAuthor: (kind: AuthorStart["kind"], text?: string) => void;
}) {
  return (
    <div className="card" data-testid="build-skill-map">
      <div className="card-body build-skill-card">
        <div className="build-skill-copy">
          <span className="card-title">Build a skill map</span>
          <p className="muted">
            Turn the milestones and lessons you already have into measured skills. The tutor derives
            skills from your milestones, tags the existing lessons, and runs the checks.
          </p>
        </div>
        <button
          className="btn btn-primary"
          type="button"
          data-testid="build-skill-map-btn"
          onClick={() => onOpenAuthor("chat", buildSkillMapPrompt(topic))}
        >
          Build skill map
        </button>
      </div>
    </div>
  );
}

function UnlinkedGraphNotice({
  topic,
  graph,
  onOpenAuthor,
}: {
  topic: Topic;
  graph: GraphData;
  onOpenAuthor: (kind: AuthorStart["kind"], text?: string) => void;
}) {
  const skillCount = Object.values(graph.skills).filter((skill) => !skill.retired).length;
  return (
    <div className="card unlinked-graph-notice" data-testid="unlinked-graph-notice">
      <div className="card-body build-skill-card">
        <div className="build-skill-copy">
          <span className="card-title">
            Skill map exists ({skillCount} skills) but isn&apos;t linked to your lessons yet.
          </span>
          <p className="muted">
            The milestone path above shows real progress. Link the skills so the measurement layer
            can track what you have actually learned.
          </p>
        </div>
        <button
          className="btn btn-primary"
          type="button"
          data-testid="link-skills-btn"
          onClick={() => onOpenAuthor("chat", linkSkillsPrompt(topic, skillCount))}
        >
          Link skills to lessons
        </button>
      </div>
    </div>
  );
}

function SkillSection({
  data,
  topic,
  graph,
  coveredSkillIds,
  onSelectTask,
  onRefresh,
  onOpenAuthor,
}: {
  data: StatePayload;
  topic: Topic;
  graph: GraphData;
  coveredSkillIds: ReadonlySet<string>;
  onSelectTask: (taskId: string) => void;
  onRefresh: () => void;
  onOpenAuthor: (kind: AuthorStart["kind"], text?: string) => void;
}) {
  const [selectedId, setSelectedId] = useState<string | null>(null);
  const inspectorRef = useRef<HTMLElement | null>(null);
  const [skipBusy, setSkipBusy] = useState(false);
  const [skipError, setSkipError] = useState<string | null>(null);
  const skillLevels = useMemo(() => {
    const skills = data.derived.progress.topics[topic.id]?.skills ?? {};
    const levels: Record<string, number> = {};
    for (const [id, entry] of Object.entries(skills)) levels[id] = entry.level;
    return levels;
  }, [data, topic.id]);
  const risen = useLevelRises(topic.id, skillLevels);

  const todayIso =
    data.server.now.length >= 10 ? data.server.now.slice(0, 10) : new Date().toISOString().slice(0, 10);

  const layout = useMemo(() => {
    const skills = data.derived.progress.topics[topic.id]?.skills ?? {};
    const due = new Set(
      data.derived.progress.recall_due
        .filter((row) => row.topic === topic.id)
        .map((row) => row.skill),
    );
    return layoutSkillDag(graph, skills, due, todayIso, coveredSkillIds);
  }, [data, graph, topic.id, todayIso, coveredSkillIds]);

  const nodes = layout.nodes;
  const [showConnections, setShowConnections] = useState(nodes.length <= 8);
  const selectedNode =
    nodes.find((node) => node.id === selectedId) ??
    nodes.find((node) => node.state === "due") ??
    nodes.find((node) => node.state === "ready") ??
    nodes.find((node) => node.state === "covered") ??
    nodes[0] ??
    null;
  const focusId = selectedNode?.id ?? null;

  const counts = useMemo(() => {
    let canDo = 0;
    let covered = 0;
    let ready = 0;
    let inProgress = 0;
    let due = 0;
    let skipped = 0;
    let locked = 0;
    for (const node of nodes) {
      const progress = node.progress;
      if (progress !== null && progress.skipped) {
        skipped += 1;
        continue;
      }
      switch (node.state) {
        case "done":
          canDo += 1;
          break;
        case "covered":
          covered += 1;
          break;
        case "due":
          due += 1;
          break;
        case "ready":
          if (progress !== null && progress.met + progress.missed > 0) inProgress += 1;
          else ready += 1;
          break;
        case "locked":
          locked += 1;
          break;
      }
    }
    return { canDo, covered, ready, inProgress, due, skipped, locked, total: nodes.length };
  }, [nodes]);

  const groups = useMemo(() => {
    const grouped = new Map<string, DagNode[]>();
    for (const node of nodes) {
      const existing = grouped.get(node.skill.region);
      if (existing === undefined) {
        grouped.set(node.skill.region, [node]);
      } else {
        existing.push(node);
      }
    }
    const ordered = graph.regions
      .map((region) => region.code)
      .filter((code) => grouped.has(code));
    const extra = [...grouped.keys()].filter((code) => !ordered.includes(code));
    return [...ordered, ...extra].map((code) => ({
      code,
      name: regionName(graph, code),
      nodes: grouped.get(code) ?? [],
    }));
  }, [nodes, graph]);

  const projection = data.derived.progress.topics[topic.id];
  const skipReferenced =
    selectedNode !== null &&
    projection !== undefined &&
    Object.values(projection.tasks).some((task) => task.needs.includes(selectedNode.id));

  const prerequisites = selectedNode === null ? [] : selectedNode.skill.requires;
  const unlocks =
    selectedNode === null
      ? []
      : nodes.filter((node) => node.skill.requires.includes(selectedNode.id)).map((node) => node.id);

  const action =
    selectedNode === null
      ? null
      : resolveSkillAction({
          skill: selectedNode.skill,
          state: selectedNode.state,
          linkedTaskIds: graph.skill_tasks?.[selectedNode.id] ?? [],
          queue: topic.queue,
          graph,
        });

  async function skipSkill() {
    if (selectedNode === null) return;
    setSkipBusy(true);
    setSkipError(null);
    try {
      await postInbox({
        topic: topic.id,
        task: "skip",
        kind: "skip",
        skill: selectedNode.id,
      });
      onRefresh();
    } catch (err) {
      setSkipError(errorText(err));
    } finally {
      setSkipBusy(false);
    }
  }

  const progress = selectedNode?.progress ?? null;
  const width = Math.max(layout.width, 1);
  const height = Math.max(layout.height, 1);

  return (
    <section className="skill-map" data-testid="skill-section">
      <div className="skill-map-main">
        <div className="card">
          <div className="card-body stack">
            <div className="row">
              <span className="pill pill-done">{counts.canDo} you can do this now</span>
              <span className="pill pill-covered">{counts.covered} done in a lesson</span>
              <span className="pill pill-ready">{counts.ready} ready to learn</span>
              {counts.inProgress > 0 && (
                <span className="pill pill-ready">{counts.inProgress} in progress</span>
              )}
              <span className="pill pill-due">{counts.due} fading soon</span>
              {counts.skipped > 0 && <span className="pill">{counts.skipped} skipped</span>}
              {counts.locked > 0 && (
                <span className="pill pill-locked">{counts.locked} locked</span>
              )}
              <span className="pill">{counts.total} total</span>
            </div>
            <Legend />
          </div>
        </div>
        <div className="skill-regions">
          {groups.map((group) => (
            <div className="skill-region" key={group.code}>
              <span className="skill-region-name">{group.name}</span>
              <div className="skill-chip-row">
                {group.nodes.map((node) => (
                  <button
                    key={node.id}
                    className="skill-chip"
                    type="button"
                    data-state={node.state}
                    data-selected={focusId === node.id}
                    data-testid={`skill-chip-${node.id}`}
                    data-level-rose={risen.has(node.id) ? "true" : undefined}
                    title={
                      node.state === "covered"
                        ? "Done in a lesson, not checked yet."
                        : undefined
                    }
                    onClick={() => setSelectedId(node.id)}
                  >
                    <span className="skill-chip-dot" aria-hidden="true" />
                    <span className="skill-chip-name">{node.skill.name}</span>
                    <span className="skill-chip-state">{skillStateLabel(node)}</span>
                  </button>
                ))}
              </div>
            </div>
          ))}
        </div>
      </div>
      <aside className="skill-inspector" ref={inspectorRef} data-testid="skill-inspector">
        {selectedNode === null ? (
          <p className="muted">Select a skill to inspect it.</p>
        ) : (
          <div className="stack">
            <span className="step-kicker">{regionName(graph, selectedNode.skill.region)}</span>
            <h2>{selectedNode.skill.name}</h2>
            <p className="muted">{selectedNode.skill.can}</p>
            <div className="inspector-section">
              {selectedNode.state === "covered" && (
                <span className="covered-badge">Done in a lesson, not checked yet</span>
              )}
              <div className="row">
                <span className={`pill ${statePillClass(selectedNode.state)}`}>
                  {skillStateLabel(selectedNode)}
                </span>
                <span className="pill">
                  Level {Math.max(0, Math.min(4, progress?.level ?? 0))} of 4
                </span>
                <span className="muted">{reviewLabel(progress?.due, todayIso)}</span>
              </div>
              <details className="skill-details" data-testid="skill-details">
                <summary>Details</summary>
                <div className="skill-details-body">
                  <span className="muted">
                    Estimate {Math.round((progress?.estimate ?? 0) * 100)}%
                  </span>
                  <span className="muted">
                    Stability {Math.round(progress?.stability_days ?? 0)} days
                  </span>
                  <span className="muted">
                    {progress === null
                      ? "No attempts yet"
                      : `${progress.met} met · ${progress.missed} missed`}
                  </span>
                </div>
              </details>
            </div>
            <div className="inspector-section">
              <span className="field-label">Prerequisites</span>
              {prerequisites.length === 0 ? (
                <span className="muted">None</span>
              ) : (
                <div className="row">
                  {prerequisites.map((required) => {
                    const name = graph.skills[required]?.name ?? required;
                    const target = nodes.find((node) => node.id === required);
                    return target === undefined ? (
                      <span key={required} className="pill">
                        {name}
                      </span>
                    ) : (
                      <button
                        key={required}
                        className="pill link-pill"
                        type="button"
                        onClick={() => setSelectedId(required)}
                      >
                        {name}
                      </button>
                    );
                  })}
                </div>
              )}
            </div>
            <div className="inspector-section">
              <span className="field-label">Unlocks</span>
              {unlocks.length === 0 ? (
                <span className="muted">Nothing directly</span>
              ) : (
                <div className="row">
                  {unlocks.map((id) => {
                    const name = graph.skills[id]?.name ?? id;
                    return (
                      <button
                        key={id}
                        className="pill link-pill"
                        type="button"
                        onClick={() => setSelectedId(id)}
                      >
                        {name}
                      </button>
                    );
                  })}
                </div>
              )}
            </div>
            <div className="inspector-section">
              <span className="field-label">Next step</span>
              {action !== null && action.kind === "open-task" && (
                <button
                  className="btn btn-primary"
                  type="button"
                  data-testid="skill-action-open"
                  onClick={() => onSelectTask(action.taskId)}
                >
                  {action.verb}: {action.taskTitle}
                </button>
              )}
              {action !== null && action.kind === "write-unit" && (
                <button
                  className="btn btn-primary"
                  type="button"
                  data-testid="write-skill-unit-btn"
                  onClick={() => onOpenAuthor("chat", writeUnitPrompt(topic, selectedNode.skill))}
                >
                  Write lesson for this skill
                </button>
              )}
              {action !== null && action.kind === "locked" && (
                <p className="muted skill-locked-note">
                  Finish first: {action.blockers.join(", ")}
                </p>
              )}
            </div>
            {skipReferenced && (
              <div className="row">
                <button
                  className="btn btn-sm"
                  type="button"
                  disabled={skipBusy}
                  onClick={() => void skipSkill()}
                >
                  {skipBusy ? "Skipping…" : "Skip"}
                </button>
              </div>
            )}
            {skipError !== null && <p className="pill pill-error">{skipError}</p>}
          </div>
        )}
      </aside>
      <div className="skill-connections">
        <div className="row skill-connections-head">
          <button
            className="btn btn-sm"
            type="button"
            data-testid="toggle-all-connections"
            aria-expanded={showConnections}
            onClick={() => setShowConnections((current) => !current)}
          >
            {showConnections ? "Hide all connections" : "Show all connections"}
          </button>
          <span className="muted skill-connections-count">{nodes.length} skills in this graph</span>
        </div>
        {showConnections && (
          <div className="skill-map-canvas">
            {nodes.length === 0 ? (
              <p className="muted">This graph has no active skills yet.</p>
            ) : null}
            <svg
              className="skill-dag"
              data-testid="skill-dag"
              viewBox={`0 0 ${width} ${height}`}
              width={width}
              height={height}
              role="img"
              aria-label={`Skill map for ${topic.title}`}
            >
              {layout.edges.map((edge) => {
                const related =
                  focusId !== null && (edge.from === focusId || edge.to === focusId);
                return (
                  <path
                    key={`${edge.from}-${edge.to}`}
                    className="dag-edge"
                    data-active={edge.active ? "true" : "false"}
                    data-related={related ? "true" : "false"}
                    data-dimmed={focusId !== null && !related ? "true" : "false"}
                    d={edge.path}
                  />
                );
              })}
              {nodes.map((node) => {
                const label = fitDagTitle(node.skill.name, node.width);
                const titleAttribute = { title: node.skill.name };
                return (
                  <g
                    key={node.id}
                    className="dag-node"
                    data-state={node.state}
                    data-selected={focusId === node.id}
                    data-testid={`skill-node-${node.id}`}
                    role="button"
                    tabIndex={0}
                    aria-label={node.skill.name}
                    {...titleAttribute}
                    onClick={() => {
                      setSelectedId(node.id);
                      inspectorRef.current?.scrollIntoView({
                        block: "nearest",
                        behavior: "auto",
                      });
                    }}
                    onKeyDown={(event) => {
                      if (event.key === "Enter" || event.key === " ") {
                        event.preventDefault();
                        setSelectedId(node.id);
                        inspectorRef.current?.scrollIntoView({
                          block: "nearest",
                          behavior: "auto",
                        });
                      }
                    }}
                  >
                    <rect x={node.x} y={node.y} width={node.width} height={node.height} rx={10} />
                    <text
                      className="dag-node-title"
                      x={node.x + DAG_TITLE_LEFT}
                      y={node.y + 28}
                      {...titleAttribute}
                    >
                      {label.text}
                    </text>
                    <text className="dag-node-meta" x={node.x + 14} y={node.y + 50}>
                      {skillStateLabel(node)}
                    </text>
                  </g>
                );
              })}
            </svg>
          </div>
        )}
      </div>
    </section>
  );
}

function TopicOverview({
  data,
  topic,
  graph,
  onSelectTask,
  onRefresh,
  onOpenAuthor,
}: {
  data: StatePayload;
  topic: Topic;
  graph: GraphData | undefined;
  onSelectTask: (taskId: string) => void;
  onRefresh: () => void;
  onOpenAuthor: (kind: AuthorStart["kind"], text?: string) => void;
}) {
  const coveredSkillIds = useMemo(() => {
    const covered = new Set<string>();
    if (graph === undefined) return covered;
    const doneTaskIds = new Set(
      topic.queue.filter((task) => task.status === "done").map((task) => task.id),
    );
    for (const [skillId, taskIds] of Object.entries(graph.skill_tasks ?? {})) {
      if (taskIds.some((taskId) => doneTaskIds.has(taskId))) covered.add(skillId);
    }
    return covered;
  }, [graph, topic.queue]);

  return (
    <div className="topic-overview">
      <TopicSummary topic={topic} />
      {topic.gate !== undefined && (
        <GateBanner
          gate={topic.gate}
          nextTask={
            topic.queue.find((task) => task.status === "todo" && task.held === undefined) ?? null
          }
        />
      )}
      <MilestonePath
        topic={topic}
        readiness={data.derived.progress.topics[topic.id]?.tasks ?? {}}
        onSelectTask={onSelectTask}
      />
      <TaskQueue topic={topic} onSelectTask={onSelectTask} />
      {graph !== undefined && (graph.linked_task_count ?? 0) > 0 && (
        <h2 className="topic-section-title">Skills</h2>
      )}
      {graph !== undefined && (graph.linked_task_count ?? 0) > 0 ? (
        <SkillSection
          data={data}
          topic={topic}
          graph={graph}
          coveredSkillIds={coveredSkillIds}
          onSelectTask={onSelectTask}
          onRefresh={onRefresh}
          onOpenAuthor={onOpenAuthor}
        />
      ) : graph !== undefined && topic.queue.length > 0 ? (
        <UnlinkedGraphNotice topic={topic} graph={graph} onOpenAuthor={onOpenAuthor} />
      ) : graph === undefined ? (
        <BuildSkillMapCard topic={topic} onOpenAuthor={onOpenAuthor} />
      ) : null}
    </div>
  );
}

export function TopicsView({
  data,
  activeTopicId,
  onSelectTopic,
  onSelectTask,
  onRefresh,
  onOpenAuthor,
}: TopicsViewProps) {
  const topics = data.state.topics;
  const selected = topics.find((topic) => topic.id === activeTopicId) ?? topics[0] ?? null;
  const graph = selected !== null ? data.derived.graphs[selected.id] : undefined;

  return (
    <div className="topics-view" data-testid="topics-view">
      <div className="page-header">
        <div>
          <h1>Topics</h1>
          <p className="page-subtitle">Where you are, what&apos;s done, and what&apos;s ahead.</p>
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
          {selected !== null && (
            <TopicOverview
              key={selected.id}
              data={data}
              topic={selected}
              graph={graph}
              onSelectTask={onSelectTask}
              onRefresh={onRefresh}
              onOpenAuthor={onOpenAuthor}
            />
          )}
        </>
      )}
    </div>
  );
}
