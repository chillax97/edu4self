import type { GraphData, QueueTask, TaskReadiness, Topic, TopicProjection } from "./types";

export type NextPick =
  | { kind: "ready"; task: QueueTask; topicId: string }
  | { kind: "waiting"; task: QueueTask; topicId: string; needs: string[] };

export interface NextAction {
  taskId: string;
  title: string;
  waiting: { skill: string; skillName: string; needs: string[] } | null;
  open: { id: string; title: string } | null;
  unlocked?: string[];
}

export type ProgressIndex = Record<string, TopicProjection | undefined>;

function preferredFirst(topics: Topic[], preferredTopicId: string | null): Topic[] {
  const preferred = topics.find((topic) => topic.id === preferredTopicId);
  if (preferred === undefined) return topics;
  return [preferred, ...topics.filter((topic) => topic !== preferred)];
}

function readinessOf(
  progress: ProgressIndex,
  topicId: string,
  taskId: string,
): TaskReadiness | undefined {
  return progress[topicId]?.tasks[taskId];
}

function pickOrdered(
  rows: Array<{ topicId: string; task: QueueTask }>,
  readiness: (topicId: string, taskId: string) => TaskReadiness | undefined,
): NextPick | null {
  for (const row of rows) {
    const entry = readiness(row.topicId, row.task.id);
    if (entry === undefined || entry.ready) {
      return { kind: "ready", task: row.task, topicId: row.topicId };
    }
  }
  for (const row of rows) {
    const entry = readiness(row.topicId, row.task.id);
    if (entry !== undefined && !entry.ready) {
      return { kind: "waiting", task: row.task, topicId: row.topicId, needs: entry.needs };
    }
  }
  return null;
}

export function pickFromQueue(
  topicId: string,
  queue: QueueTask[],
  readiness: Record<string, TaskReadiness> | undefined,
  excludeTaskId: string | null = null,
): NextPick | null {
  const rows = queue
    .filter((task) => task.status === "todo" && task.held === undefined && task.id !== excludeTaskId)
    .map((task) => ({ topicId, task }));
  return pickOrdered(rows, (_topicId, taskId) => readiness?.[taskId]);
}

export function pickNextTask(
  topics: Topic[],
  progress: ProgressIndex,
  preferredTopicId: string | null = null,
  excludeTaskId: string | null = null,
): NextPick | null {
  const rows: Array<{ topicId: string; task: QueueTask }> = [];
  for (const topic of preferredFirst(topics, preferredTopicId)) {
    for (const task of topic.queue) {
      if (task.status !== "todo" || task.held !== undefined || task.id === excludeTaskId) continue;
      rows.push({ topicId: topic.id, task });
    }
  }
  return pickOrdered(rows, (topicId, taskId) => readinessOf(progress, topicId, taskId));
}

export function openLessonForSkill(
  topics: Topic[],
  graphs: Record<string, GraphData | undefined>,
  skillId: string,
  preferredTopicId: string | null = null,
): QueueTask | null {
  for (const topic of preferredFirst(topics, preferredTopicId)) {
    const taskIds = graphs[topic.id]?.skill_tasks?.[skillId] ?? [];
    if (taskIds.length === 0) continue;
    for (const task of topic.queue) {
      if (task.status !== "locked" && task.held === undefined && taskIds.includes(task.id)) return task;
    }
  }
  return null;
}

export function nextAction(
  pick: NextPick | null,
  topics: Topic[],
  graphs: Record<string, GraphData | undefined>,
): NextAction | null {
  if (pick === null) return null;
  if (pick.kind === "ready") {
    return {
      taskId: pick.task.id,
      title: pick.task.title,
      waiting: null,
      open: null,
      ...(pick.task.unlocked !== undefined ? { unlocked: pick.task.unlocked } : {}),
    };
  }
  const first = pick.needs[0];
  if (first === undefined) {
    return { taskId: pick.task.id, title: pick.task.title, waiting: null, open: null };
  }
  const graph = graphs[pick.topicId];
  const skillName = graph?.skills[first]?.name ?? first;
  const open = openLessonForSkill(topics, graphs, first, pick.topicId);
  return {
    taskId: pick.task.id,
    title: pick.task.title,
    waiting: { skill: first, skillName, needs: pick.needs },
    open: open === null ? null : { id: open.id, title: open.title },
  };
}

function nameList(names: string[]): string {
  if (names.length <= 3) return names.join(", ");
  return `${names.slice(0, 3).join(", ")} and ${names.length - 3} more`;
}

export function unlockedLine(names: string[]): string {
  return names.length === 0 ? "" : `Unlocked because you proved ${nameList(names)}.`;
}

export function unprovenPrompt(names: string[]): string {
  return names.length === 0 ? "" : `Not checked from memory yet: ${names.join(", ")}.`;
}

export function unprovenStatus(names: string[]): string {
  if (names.length === 0) return "";
  return `Not checked from memory yet: ${nameList(names)}. It comes back in your next warm-up.`;
}

export function waitingLine(title: string, skillName: string): string {
  return `Next: ${title} waits on ${skillName}.`;
}

export function notReadyLine(skillName: string): string {
  return `This lesson builds on ${skillName}, which isn't checked from memory yet.`;
}
