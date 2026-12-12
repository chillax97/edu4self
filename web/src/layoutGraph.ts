import type { GraphData, GraphSkill, QueueTask, SkillProgress, TaskStatus } from "./types";

export type SkillVisualState = "done" | "covered" | "due" | "ready" | "locked";

export interface DagNode {
  id: string;
  x: number;
  y: number;
  width: number;
  height: number;
  layer: number;
  state: SkillVisualState;
  skill: GraphSkill;
  progress: SkillProgress | null;
}

export interface DagEdge {
  from: string;
  to: string;
  path: string;
  active: boolean;
}

export interface DagLayout {
  width: number;
  height: number;
  nodes: DagNode[];
  edges: DagEdge[];
}

export const NODE_WIDTH = 220;
export const NODE_HEIGHT = 72;
export const NODE_GAP = 28;
export const LAYER_GAP = 76;
export const PADDING = 24;

const NO_COVERED_SKILLS: ReadonlySet<string> = new Set();

export function layoutSkillDag(
  graph: GraphData,
  skillsProgress: Record<string, SkillProgress>,
  recallDueIds: ReadonlySet<string>,
  todayIso: string = new Date().toISOString().slice(0, 10),
  coveredSkillIds: ReadonlySet<string> = NO_COVERED_SKILLS,
): DagLayout {
  const ids = Object.keys(graph.skills).filter((id) => {
    const skill = graph.skills[id];
    return skill !== undefined && !skill.retired;
  });
  if (ids.length === 0) return { width: 0, height: 0, nodes: [], edges: [] };

  const layers = new Map<string, number>();
  const visiting = new Set<string>();

  const layerOf = (id: string): number => {
    const cached = layers.get(id);
    if (cached !== undefined) return cached;
    if (visiting.has(id)) return 0;
    const skill = graph.skills[id];
    if (skill === undefined || skill.retired) return 0;
    visiting.add(id);
    let layer = 0;
    for (const required of skill.requires) {
      if (required === id) continue;
      const parent = graph.skills[required];
      if (parent === undefined || parent.retired) continue;
      layer = Math.max(layer, layerOf(required) + 1);
    }
    visiting.delete(id);
    layers.set(id, layer);
    return layer;
  };

  for (const id of ids) layerOf(id);

  const progressFor = (id: string): SkillProgress | null => skillsProgress[id] ?? null;
  const isDue = (id: string): boolean => {
    if (recallDueIds.has(id)) return true;
    const progress = progressFor(id);
    return progress !== null && progress.due !== null && progress.due <= todayIso;
  };
  const isDone = (id: string): boolean => {
    const progress = progressFor(id);
    return progress !== null && (progress.level >= 2 || progress.skipped);
  };
  const isCovered = (id: string): boolean => coveredSkillIds.has(id);
  const satisfies = (id: string): boolean => isDue(id) || isDone(id) || isCovered(id);
  const classify = (id: string): SkillVisualState => {
    if (isDue(id)) return "due";
    if (isDone(id)) return "done";
    if (isCovered(id)) return "covered";
    const skill = graph.skills[id];
    if (skill === undefined) return "locked";
    const open = skill.requires.some((required) => {
      if (required === id) return false;
      const parent = graph.skills[required];
      if (parent === undefined || parent.retired) return false;
      return !satisfies(required);
    });
    return open ? "locked" : "ready";
  };

  const columns = new Map<number, string[]>();
  for (const id of ids) {
    const layer = layerOf(id);
    const row = columns.get(layer);
    if (row === undefined) {
      columns.set(layer, [id]);
    } else {
      row.push(id);
    }
  }

  const layerKeys = [...columns.keys()].sort((a, b) => a - b);
  const firstLayer = layerKeys[0] ?? 0;
  const lastLayer = layerKeys[layerKeys.length - 1] ?? 0;
  const bandCount = lastLayer - firstLayer + 1;
  let maxColumns = 0;
  for (const row of columns.values()) {
    if (row.length > maxColumns) maxColumns = row.length;
  }

  const width = maxColumns * NODE_WIDTH + Math.max(0, maxColumns - 1) * NODE_GAP + PADDING * 2;
  const height =
    bandCount * NODE_HEIGHT + Math.max(0, bandCount - 1) * LAYER_GAP + PADDING * 2;

  const nodes: DagNode[] = [];
  for (const layerKey of layerKeys) {
    const row = columns.get(layerKey) ?? [];
    const band = layerKey - firstLayer;
    const rowWidth = row.length * NODE_WIDTH + Math.max(0, row.length - 1) * NODE_GAP;
    const startX = (width - rowWidth) / 2;
    const y = PADDING + band * (NODE_HEIGHT + LAYER_GAP);
    row.forEach((id, index) => {
      const skill = graph.skills[id];
      if (skill === undefined) return;
      nodes.push({
        id,
        x: startX + index * (NODE_WIDTH + NODE_GAP),
        y,
        width: NODE_WIDTH,
        height: NODE_HEIGHT,
        layer: band,
        state: classify(id),
        skill,
        progress: progressFor(id),
      });
    });
  }

  const byId = new Map<string, DagNode>();
  for (const node of nodes) byId.set(node.id, node);

  const edges: DagEdge[] = [];
  for (const node of nodes) {
    for (const required of node.skill.requires) {
      if (required === node.id) continue;
      const from = byId.get(required);
      if (from === undefined) continue;
      const x1 = from.x + from.width / 2;
      const y1 = from.y + from.height;
      const x2 = node.x + node.width / 2;
      const y2 = node.y;
      const bend = Math.max(18, Math.abs(y2 - y1) / 2);
      edges.push({
        from: required,
        to: node.id,
        path: `M ${x1} ${y1} C ${x1} ${y1 + bend}, ${x2} ${y2 - bend}, ${x2} ${y2}`,
        active: from.state === "done" || from.state === "due" || from.state === "covered",
      });
    }
  }

  return { width, height, nodes, edges };
}

export type SkillAction =
  | {
      kind: "open-task";
      taskId: string;
      taskTitle: string;
      taskStatus: TaskStatus;
      verb: "Open" | "Check from memory" | "Review";
    }
  | { kind: "write-unit"; skillId: string; skillName: string }
  | { kind: "locked"; blockers: string[] };

export function resolveSkillAction(params: {
  skill: GraphSkill;
  state: SkillVisualState;
  linkedTaskIds: readonly string[];
  queue: readonly QueueTask[];
  graph: GraphData;
}): SkillAction {
  const linked = new Set(params.linkedTaskIds);
  const linkedTasks = params.queue.filter((task) => linked.has(task.id));
  const todo = linkedTasks.find((task) => task.status === "todo" && task.held === undefined);
  const done = linkedTasks.find((task) => task.status === "done");
  if (params.state === "locked" && todo === undefined && done === undefined) {
    const blockers = params.skill.requires.map(
      (required) => params.graph.skills[required]?.name ?? required,
    );
    return { kind: "locked", blockers };
  }
  if (todo !== undefined) {
    return {
      kind: "open-task",
      taskId: todo.id,
      taskTitle: todo.title,
      taskStatus: "todo",
      verb: "Open",
    };
  }
  if (params.state === "covered" && done !== undefined) {
    return {
      kind: "open-task",
      taskId: done.id,
      taskTitle: done.title,
      taskStatus: "done",
      verb: "Check from memory",
    };
  }
  if (done !== undefined) {
    return {
      kind: "open-task",
      taskId: done.id,
      taskTitle: done.title,
      taskStatus: "done",
      verb: "Review",
    };
  }
  return { kind: "write-unit", skillId: params.skill.id, skillName: params.skill.name };
}
