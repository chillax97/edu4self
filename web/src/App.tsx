import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import { getStamp, getState } from "./api";
import { AuthorDrawer } from "./components/AuthorDrawer";
import { SettingsDrawer } from "./components/SettingsDrawer";
import { TopBar } from "./components/TopBar";
import { HistoryView } from "./views/HistoryView";
import { SessionView } from "./views/SessionView";
import { SkillMapView } from "./views/SkillMapView";
import { TopicsView } from "./views/TopicsView";
import type { AuthorStart, FocusBlock, NavTab, StatePayload } from "./types";

const WEEKDAY_KEYS = ["sun", "mon", "tue", "wed", "thu", "fri", "sat"] as const;

function errorText(err: unknown): string {
  return err instanceof Error ? err.message : "Something went wrong.";
}

function shiftDay(iso: string, delta: number): string {
  const parts = iso.split("-");
  const year = Number(parts[0] ?? "0");
  const month = Number(parts[1] ?? "1");
  const day = Number(parts[2] ?? "1");
  const date = new Date(Date.UTC(year, month - 1, day));
  date.setUTCDate(date.getUTCDate() + delta);
  return date.toISOString().slice(0, 10);
}

function weekdayKey(iso: string): string {
  const parts = iso.split("-");
  const year = Number(parts[0] ?? "0");
  const month = Number(parts[1] ?? "1");
  const day = Number(parts[2] ?? "1");
  const date = new Date(Date.UTC(year, month - 1, day));
  return WEEKDAY_KEYS[date.getUTCDay()] ?? "";
}

function computeStreak(blocks: FocusBlock[], restDays: string[], today: string): number {
  const active = new Set<string>();
  for (const block of blocks) {
    const stamp = block.ts ?? block.started ?? "";
    const key = stamp.slice(0, 10);
    if (key.length === 10) active.add(key);
  }
  const rest = new Set(restDays.map((day) => day.toLowerCase()));
  let count = 0;
  let cursor = today;
  for (let step = 0; step < 400; step += 1) {
    const present = active.has(cursor);
    const isRest = rest.has(weekdayKey(cursor));
    if (present) {
      count += 1;
    } else if (!isRest) {
      break;
    }
    cursor = shiftDay(cursor, -1);
  }
  return count;
}

export function App() {
  const [data, setData] = useState<StatePayload | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [tab, setTab] = useState<NavTab>("session");
  const [topicId, setTopicId] = useState<string | null>(null);
  const [taskId, setTaskId] = useState<string | null>(null);
  const [settingsOpen, setSettingsOpen] = useState(false);
  const [authorOpen, setAuthorOpen] = useState(false);
  const [authorKind, setAuthorKind] = useState<AuthorStart["kind"]>("chat");
  const [authorText, setAuthorText] = useState("");
  const [authorBusy, setAuthorBusy] = useState(false);
  const stampRef = useRef<string | null>(null);
  const requestRef = useRef(0);

  const refresh = useCallback(async () => {
    const sequence = requestRef.current + 1;
    requestRef.current = sequence;
    try {
      const next = await getState();
      if (requestRef.current !== sequence) return;
      setData(next);
      setError(next.error ?? null);
    } catch (err) {
      if (requestRef.current === sequence) setError(errorText(err));
    }
  }, []);

  useEffect(() => {
    void refresh();
  }, [refresh]);

  useEffect(() => {
    let live = true;
    const tick = async () => {
      try {
        const stamp = await getStamp();
        if (!live) return;
        if (stampRef.current === null) {
          stampRef.current = stamp;
          return;
        }
        if (stamp !== stampRef.current) {
          stampRef.current = stamp;
          await refresh();
        }
      } catch {
        return;
      }
    };
    void tick();
    const timer = window.setInterval(() => {
      void tick();
    }, 2000);
    return () => {
      live = false;
      window.clearInterval(timer);
    };
  }, [refresh]);

  useEffect(() => {
    if (data === null) {
      setTopicId(null);
      setTaskId(null);
      return;
    }
    const topics = data.state.topics;
    setTopicId((current) => {
      if (current !== null && topics.some((topic) => topic.id === current)) return current;
      const withTodo = topics.find((topic) => topic.queue.some((task) => task.status === "todo"));
      return (withTodo ?? topics[0] ?? null)?.id ?? null;
    });
  }, [data]);

  useEffect(() => {
    if (data === null) {
      setTaskId(null);
      return;
    }
    const topics = data.state.topics;
    setTaskId((current) => {
      if (current !== null && topics.some((topic) => topic.queue.some((task) => task.id === current))) {
        return current;
      }
      const preferred = topicId !== null ? topics.find((topic) => topic.id === topicId) : undefined;
      const own = preferred?.queue.find((task) => task.status === "todo");
      if (own !== undefined) return own.id;
      for (const topic of topics) {
        const queued = topic.queue.find((task) => task.status === "todo");
        if (queued !== undefined) return queued.id;
      }
      return preferred?.queue[0]?.id ?? topics[0]?.queue[0]?.id ?? null;
    });
  }, [data, topicId]);

  const today =
    data !== null && data.server.now.length >= 10
      ? data.server.now.slice(0, 10)
      : new Date().toISOString().slice(0, 10);
  const streakDays = useMemo(
    () => (data === null ? 0 : computeStreak(data.blocks, data.config.streak.rest_days, today)),
    [data, today],
  );

  const openTask = useCallback(
    (id: string) => {
      setTaskId(id);
      const owner = data?.state.topics.find((topic) => topic.queue.some((task) => task.id === id));
      if (owner !== undefined) setTopicId(owner.id);
      setTab("session");
    },
    [data],
  );

  const openAuthor = useCallback((kind: AuthorStart["kind"], text?: string) => {
    setAuthorKind(kind);
    setAuthorText(text ?? "");
    setAuthorOpen(true);
  }, []);

  const handleRefresh = useCallback(() => {
    void refresh();
  }, [refresh]);

  const handleAuthor = useCallback(() => {
    openAuthor("chat");
  }, [openAuthor]);

  if (data === null) {
    return (
      <div className="app">
        <main className="page">
          <div className="card">
            <div className="card-body muted">{error ?? "Loading edu4self…"}</div>
          </div>
        </main>
      </div>
    );
  }

  return (
    <div className="app">
      <TopBar
        tab={tab}
        onTabChange={setTab}
        config={data.config}
        activeTaskId={taskId}
        learnerName={data.config.name || data.state.learner || ""}
        streakDays={streakDays}
        keepsakes={data.keepsakes.items}
        authorBusy={authorBusy}
        onOpenAuthor={handleAuthor}
        onOpenSettings={() => setSettingsOpen(true)}
        onBlockSaved={handleRefresh}
      />
      <main className="page">
        {error !== null && (
          <div className="card">
            <div className="card-body">
              <p className="pill pill-error">{error}</p>
            </div>
          </div>
        )}
        {tab === "session" && (
          <SessionView
            data={data}
            activeTopicId={topicId}
            activeTaskId={taskId}
            onSelectTask={openTask}
            onRefresh={handleRefresh}
          />
        )}
        {tab === "map" && (
          <SkillMapView
            data={data}
            activeTopicId={topicId}
            onSelectTopic={setTopicId}
            onSelectTask={openTask}
            onRefresh={handleRefresh}
            onOpenAuthor={openAuthor}
          />
        )}
        {tab === "topics" && (
          <TopicsView
            data={data}
            activeTopicId={topicId}
            onSelectTopic={setTopicId}
            onSelectTask={openTask}
            onOpenAuthor={openAuthor}
          />
        )}
        {tab === "history" && (
          <HistoryView data={data} streakDays={streakDays} onRefresh={handleRefresh} />
        )}
      </main>
      <SettingsDrawer
        open={settingsOpen}
        onClose={() => setSettingsOpen(false)}
        onSaved={handleRefresh}
      />
      <AuthorDrawer
        open={authorOpen}
        initialKind={authorKind}
        initialText={authorText}
        onClose={() => setAuthorOpen(false)}
        onDone={handleRefresh}
        onBusyChange={setAuthorBusy}
      />
    </div>
  );
}

export default App;
