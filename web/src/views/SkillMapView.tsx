import { useMemo, useState } from "react";
import { postInbox } from "../api";
import { layoutSkillDag } from "../layoutGraph";
import type { DagNode } from "../layoutGraph";
import type {
  AuthorStart,
  GraphData,
  SkillProgress,
  StatePayload,
  TaskStatus,
  Topic,
} from "../types";

export interface SkillMapViewProps {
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

function statusPill(status: TaskStatus): string {
  switch (status) {
    case "done":
      return "pill-done";
    case "todo":
      return "pill-active";
    case "locked":
      return "pill-locked";
    default:
      return "";
  }
}

function regionName(graph: GraphData, code: string): string {
  const region = graph.regions.find((item) => item.code === code);
  return region !== undefined ? region.name : code;
}

function truncate(text: string, max: number): string {
  return text.length > max ? `${text.slice(0, max - 1)}…` : text;
}

function masteryBadge(node: DagNode): string {
  if (node.progress !== null && node.progress.skipped) return "Skipped";
  if (node.state === "due") return "Due";
  if (node.progress !== null) return `L${Math.max(0, Math.min(4, node.progress.level))}`;
  if (node.state === "ready") return "Ready";
  return "L0";
}

function Legend() {
  return (
    <div className="legend">
      {(["done", "due", "ready", "locked"] as const).map((state) => (
        <span key={state} className="legend-item">
          <span className="legend-swatch" data-state={state} />
          {state}
        </span>
      ))}
    </div>
  );
}

function LinkedMap({
  data,
  topic,
  graph,
  onSelectTask,
  onRefresh,
}: {
  data: StatePayload;
  topic: Topic;
  graph: GraphData;
  onSelectTask: (taskId: string) => void;
  onRefresh: () => void;
}) {
  const [selectedId, setSelectedId] = useState<string | null>(null);
  const [skipBusy, setSkipBusy] = useState(false);
  const [skipError, setSkipError] = useState<string | null>(null);

  const layout = useMemo(() => {
    const skills: Record<string, SkillProgress> = data.derived.progress.topics[topic.id]?.skills ?? {};
    const due = new Set(
      data.derived.progress.recall_due
        .filter((row) => row.topic === topic.id)
        .map((row) => row.skill),
    );
    return layoutSkillDag(graph, skills, due);
  }, [data, graph, topic.id]);

  const nodes = layout.nodes;
  const selectedNode =
    nodes.find((node) => node.id === selectedId) ??
    nodes.find((node) => node.state === "due") ??
    nodes.find((node) => node.state === "ready") ??
    nodes[0] ??
    null;

  const counts = useMemo(
    () => ({
      done: nodes.filter((node) => node.state === "done").length,
      ready: nodes.filter((node) => node.state === "ready").length,
      due: nodes.filter((node) => node.state === "due").length,
      total: nodes.length,
    }),
    [nodes],
  );

  const practiceTask = useMemo(() => {
    if (selectedNode === null) return null;
    const projection = data.derived.progress.topics[topic.id];
    if (projection !== undefined) {
      const needed = Object.keys(projection.tasks).find((taskId) =>
        projection.tasks[taskId]?.needs.includes(selectedNode.id),
      );
      if (needed !== undefined) {
        const found = topic.queue.find((task) => task.id === needed);
        if (found !== undefined) return found;
      }
    }
    const direct = topic.queue.find(
      (task) => task.id === selectedNode.id || task.unit === selectedNode.id,
    );
    if (direct !== undefined) return direct;
    const name = selectedNode.skill.name.toLowerCase();
    const byName = topic.queue.find((task) => task.title.toLowerCase().includes(name));
    if (byName !== undefined) return byName;
    return topic.queue.find((task) => task.status === "todo") ?? topic.queue[0] ?? null;
  }, [data, topic, selectedNode]);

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
  const prerequisites =
    selectedNode === null
      ? []
      : selectedNode.skill.requires.map((required) => {
          const skill = graph.skills[required];
          return skill !== undefined ? skill.name : required;
        });
  const unlocks =
    selectedNode === null
      ? []
      : nodes
          .filter((node) => node.skill.requires.includes(selectedNode.id))
          .map((node) => node.skill.name);
  const width = Math.max(layout.width, 1);
  const height = Math.max(layout.height, 1);

  return (
    <div className="skill-map">
      <div className="skill-map-main">
        <div className="card">
          <div className="card-body stack">
            <div className="row">
              <span className="pill pill-done">{counts.done} proven</span>
              <span className="pill pill-ready">{counts.ready} ready</span>
              <span className="pill pill-due">{counts.due} due</span>
              <span className="pill">{counts.total} total</span>
            </div>
            <Legend />
          </div>
        </div>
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
            {layout.edges.map((edge) => (
              <path
                key={`${edge.from}-${edge.to}`}
                className="dag-edge"
                data-active={edge.active ? "true" : "false"}
                d={edge.path}
              />
            ))}
            {nodes.map((node) => (
              <g
                key={node.id}
                className="dag-node"
                data-state={node.state}
                data-testid={`skill-node-${node.id}`}
                role="button"
                tabIndex={0}
                aria-label={node.skill.name}
                onClick={() => setSelectedId(node.id)}
                onKeyDown={(event) => {
                  if (event.key === "Enter" || event.key === " ") {
                    event.preventDefault();
                    setSelectedId(node.id);
                  }
                }}
              >
                <rect x={node.x} y={node.y} width={node.width} height={node.height} rx={10} />
                <text className="dag-node-title" x={node.x + 14} y={node.y + 28}>
                  {truncate(node.skill.name, 26)}
                </text>
                <text className="dag-node-meta" x={node.x + 14} y={node.y + 50}>
                  {truncate(regionName(graph, node.skill.region), 24)}
                </text>
                <text
                  className="dag-node-meta"
                  x={node.x + node.width - 14}
                  y={node.y + 28}
                  textAnchor="end"
                >
                  {masteryBadge(node)}
                </text>
              </g>
            ))}
          </svg>
        </div>
      </div>
      <aside className="skill-inspector" data-testid="skill-inspector">
        {selectedNode === null ? (
          <p className="muted">Select a skill to inspect it.</p>
        ) : (
          <div className="stack">
            <span className="step-kicker">{regionName(graph, selectedNode.skill.region)}</span>
            <h2>{selectedNode.skill.name}</h2>
            <p className="muted">{selectedNode.skill.can}</p>
            <div className="inspector-section">
              <div className="row">
                <span className="pill">Level {progress?.level ?? 0} / 4</span>
                <span className="pill">
                  Estimate {Math.round((progress?.estimate ?? 0) * 100)}%
                </span>
              </div>
              <span className="muted">
                Stability {Math.round(progress?.stability_days ?? 0)} days · Due{" "}
                {progress?.due ?? "not scheduled"}
              </span>
              <span className="muted">
                {progress === null
                  ? "No attempts yet"
                  : `${progress.met} met · ${progress.missed} missed`}
              </span>
            </div>
            <div className="inspector-section">
              <span className="field-label">Prerequisites</span>
              {prerequisites.length === 0 ? (
                <span className="muted">None</span>
              ) : (
                <div className="row">
                  {prerequisites.map((name) => (
                    <span key={name} className="pill">
                      {name}
                    </span>
                  ))}
                </div>
              )}
            </div>
            <div className="inspector-section">
              <span className="field-label">Unlocks</span>
              {unlocks.length === 0 ? (
                <span className="muted">Nothing directly</span>
              ) : (
                <div className="row">
                  {unlocks.map((name) => (
                    <span key={name} className="pill">
                      {name}
                    </span>
                  ))}
                </div>
              )}
            </div>
            <div className="row">
              <button
                className="btn btn-primary"
                type="button"
                disabled={practiceTask === null}
                onClick={() => {
                  if (practiceTask !== null) onSelectTask(practiceTask.id);
                }}
              >
                Practice
              </button>
              <button
                className="btn btn-sm"
                type="button"
                disabled={skipBusy}
                onClick={() => void skipSkill()}
              >
                {skipBusy ? "Skipping…" : "Skip"}
              </button>
            </div>
            {skipError !== null && <p className="pill pill-error">{skipError}</p>}
          </div>
        )}
      </aside>
    </div>
  );
}

function UnlinkedMap({
  topic,
  onSelectTask,
  onOpenAuthor,
}: {
  topic: Topic;
  onSelectTask: (taskId: string) => void;
  onOpenAuthor: (kind: AuthorStart["kind"], text?: string) => void;
}) {
  const total = topic.queue.length;
  const done = topic.queue.filter((task) => task.status === "done").length;
  const percent = total > 0 ? Math.round((done / total) * 100) : 0;
  return (
    <div className="card" data-testid="unlinked-journey">
      <div className="card-header">
        <div>
          <span className="card-title">{topic.title}</span>
          {topic.tagline !== undefined && <div className="muted">{topic.tagline}</div>}
        </div>
        <button
          className="btn btn-primary"
          type="button"
          data-testid="build-skill-map-btn"
          onClick={() => onOpenAuthor("chat", `Build the skill map (graph.json) for topic ${topic.id}.`)}
        >
          Build skill map
        </button>
      </div>
      <div className="card-body stack">
        <div className="progress-bar">
          <div className="progress-bar-fill" style={{ width: `${percent}%` }} />
        </div>
        <span className="muted">
          {done} of {total} tasks done
        </span>
        {total === 0 ? (
          <p className="muted">This topic has no tasks yet.</p>
        ) : (
          <div className="queue-list">
            {topic.queue.map((task) => (
              <div key={task.id} className="queue-item" data-status={task.status}>
                <span className={`pill ${statusPill(task.status)}`}>{task.status}</span>
                <div className="queue-item-body">
                  <div className="queue-item-title">{task.title}</div>
                  <div className="queue-item-meta">
                    {task.kind}
                    {task.effort !== undefined ? ` · ${task.effort}` : ""}
                  </div>
                </div>
                <button
                  className="btn btn-sm"
                  type="button"
                  onClick={() => onSelectTask(task.id)}
                >
                  {task.status === "todo" ? "Start" : "Open"}
                </button>
              </div>
            ))}
          </div>
        )}
        <p className="muted">
          This topic is not mapped yet, so the journey is the queue itself. Build a skill map to
          unlock the milestone tree.
        </p>
      </div>
    </div>
  );
}

export function SkillMapView({
  data,
  activeTopicId,
  onSelectTopic,
  onSelectTask,
  onRefresh,
  onOpenAuthor,
}: SkillMapViewProps) {
  const topics = data.state.topics;
  const selected = topics.find((topic) => topic.id === activeTopicId) ?? topics[0] ?? null;
  const graph = selected !== null ? data.derived.graphs[selected.id] : undefined;

  return (
    <div className="stack">
      <div className="page-header">
        <div>
          <h1>Skill map</h1>
          <p className="page-subtitle">Proven skills, what is ready, and what comes next.</p>
        </div>
      </div>
      {topics.length === 0 ? (
        <div className="card">
          <div className="card-body muted">No topics yet. Create one from the Topics view.</div>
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
          {selected !== null &&
            (graph !== undefined ? (
              <LinkedMap
                key={selected.id}
                data={data}
                topic={selected}
                graph={graph}
                onSelectTask={onSelectTask}
                onRefresh={onRefresh}
              />
            ) : (
              <UnlinkedMap
                key={selected.id}
                topic={selected}
                onSelectTask={onSelectTask}
                onOpenAuthor={onOpenAuthor}
              />
            ))}
        </>
      )}
    </div>
  );
}
