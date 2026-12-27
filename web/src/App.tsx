import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import { getProviders, getStamp, getState, getTutor } from "./api";
import { AuthorDrawer } from "./components/AuthorDrawer";
import { SettingsDrawer } from "./components/SettingsDrawer";
import type { SettingsSection } from "./components/SettingsDrawer";
import { TopBar } from "./components/TopBar";
import { ProgressView } from "./views/ProgressView";
import { ReaderView } from "./views/ReaderView";
import { SessionView, resetSessionMode } from "./views/SessionView";
import { TopicsView } from "./views/TopicsView";
import { bestStreak, computeStreak } from "./streak";
import { parseReadHash } from "./reader";
import { pickNextTask } from "./readiness";
import type { AuthorStart, NavTab, RecallQuestion, StatePayload, TutorResponse } from "./types";

function errorText(err: unknown): string {
  return err instanceof Error ? err.message : "Something went wrong.";
}

export function App() {
  const [data, setData] = useState<StatePayload | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [tab, setTab] = useState<NavTab>("session");
  const [topicId, setTopicId] = useState<string | null>(null);
  const [taskId, setTaskId] = useState<string | null>(null);
  const [submitTarget, setSubmitTarget] = useState<string | null>(null);
  const [answerTaskId, setAnswerTaskId] = useState<string | null>(null);
  const [recallQuestionId, setRecallQuestionId] = useState<string | null>(null);
  const [readTaskId, setReadTaskId] = useState<string | null>(() => parseReadHash(window.location.hash));
  const [settingsOpen, setSettingsOpen] = useState(false);
  const [settingsSection, setSettingsSection] = useState<SettingsSection>("general");
  const [authorOpen, setAuthorOpen] = useState(false);
  const [authorKind, setAuthorKind] = useState<AuthorStart["kind"]>("chat");
  const [authorText, setAuthorText] = useState("");
  const [authorBusy, setAuthorBusy] = useState(false);
  const [providerReady, setProviderReady] = useState<boolean | null>(null);
  const [tutor, setTutor] = useState<TutorResponse | null>(null);
  const [tutorError, setTutorError] = useState<string | null>(null);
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

  const refreshProviders = useCallback(async () => {
    try {
      const response = await getProviders();
      setProviderReady(response.active !== null);
    } catch {
      setProviderReady(false);
    }
  }, []);

  useEffect(() => {
    void refreshProviders();
  }, [refreshProviders]);

  const refreshTutor = useCallback(async () => {
    try {
      const next = await getTutor();
      setTutor(next);
      setTutorError(null);
    } catch (err) {
      setTutorError(errorText(err));
    }
  }, []);

  useEffect(() => {
    void refreshTutor();
  }, [refreshTutor]);

  useEffect(() => {
    const read = () => {
      if (!window.location.hash.startsWith("#submit=")) return;
      let id = window.location.hash.slice("#submit=".length);
      try {
        id = decodeURIComponent(id);
      } catch {
        return;
      }
      if (id.length === 0) return;
      window.history.replaceState(null, "", window.location.pathname + window.location.search);
      setSubmitTarget(id);
    };
    read();
    window.addEventListener("hashchange", read);
    return () => window.removeEventListener("hashchange", read);
  }, []);

  useEffect(() => {
    const read = () => setReadTaskId(parseReadHash(window.location.hash));
    window.addEventListener("hashchange", read);
    return () => window.removeEventListener("hashchange", read);
  }, []);

  useEffect(() => {
    if (submitTarget === null || data === null) return;
    setSubmitTarget(null);
    const owner = data.state.topics.find((topic) => topic.queue.some((task) => task.id === submitTarget));
    if (owner === undefined) return;
    if (owner.queue.some((task) => task.id === submitTarget && task.held !== undefined)) return;
    resetSessionMode("lesson");
    setRecallQuestionId(null);
    setTopicId(owner.id);
    setTaskId(submitTarget);
    setAnswerTaskId(submitTarget);
    setTab("session");
  }, [submitTarget, data]);

  useEffect(() => {
    if (tab !== "session") setRecallQuestionId(null);
  }, [tab]);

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
          void refreshTutor();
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
  }, [refresh, refreshTutor]);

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
      const ordered =
        topicId !== null
          ? [
              ...topics.filter((topic) => topic.id === topicId),
              ...topics.filter((topic) => topic.id !== topicId),
            ]
          : topics;
      for (const item of ordered) {
        const held = item.queue.find((task) => task.held !== undefined && task.status !== "done");
        if (held !== undefined) return held.id;
      }
      const pick = pickNextTask(topics, data.derived.progress.topics, topicId);
      return pick !== null ? pick.task.id : null;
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
  const bestStreakDays = useMemo(
    () => (data === null ? 0 : bestStreak(data.blocks, data.config.streak.rest_days, today)),
    [data, today],
  );

  const openTask = useCallback(
    (id: string) => {
      resetSessionMode("lesson");
      setRecallQuestionId(null);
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

  const openSettings = useCallback((section: SettingsSection = "general") => {
    setSettingsSection(section);
    setSettingsOpen(true);
  }, []);

  const handleCheckNow = useCallback((question?: RecallQuestion) => {
    resetSessionMode("recall");
    setRecallQuestionId(question?.id ?? null);
    setTab("session");
  }, []);

  const handleRefresh = useCallback(() => {
    void refresh();
  }, [refresh]);

  const handleSettingsSaved = useCallback(() => {
    handleRefresh();
    void refreshProviders();
  }, [handleRefresh, refreshProviders]);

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

  const configError = data.server.config_error?.trim() ?? "";

  if (readTaskId !== null) {
    return <ReaderView data={data} taskId={readTaskId} />;
  }

  return (
    <div className="app">
      <TopBar
        tab={tab}
        onTabChange={setTab}
        config={data.config}
        blocks={data.blocks}
        keepsakes={data.keepsakes}
        activeTaskId={taskId}
        learnerName={data.config.name || data.state.learner || ""}
        hasTopics={data.state.topics.length > 0}
        today={today}
        authorBusy={authorBusy}
        authorDrawerOpen={authorOpen}
        onOpenAuthor={handleAuthor}
        onOpenSettings={() => openSettings("general")}
        onBlockSaved={handleRefresh}
      />
      <main className="page">
        {configError.length > 0 && (
          <div className="card" data-testid="config-error-banner">
            <div className="card-body">
              Your settings file has a problem: {configError}. Using defaults until it's fixed.
            </div>
          </div>
        )}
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
            answerTaskId={answerTaskId}
            recallQuestionId={recallQuestionId}
            providerReady={providerReady}
            tutor={tutor}
            onSelectTask={openTask}
            onRefresh={handleRefresh}
            onOpenTutor={() => openSettings("tutor")}
            onCheckProviders={refreshProviders}
            onOpenProgress={() => setTab("history")}
            onOpenTopics={() => setTab("topics")}
            onOpenAuthor={openAuthor}
          />
        )}
        {tab === "topics" && (
          <TopicsView
            data={data}
            activeTopicId={topicId}
            onSelectTopic={setTopicId}
            onSelectTask={openTask}
            onRefresh={handleRefresh}
            onOpenAuthor={openAuthor}
          />
        )}
        {tab === "history" && (
          <ProgressView
            data={data}
            streakDays={streakDays}
            bestStreak={bestStreakDays}
            onRefresh={handleRefresh}
            onCheckNow={handleCheckNow}
          />
        )}
      </main>
      <SettingsDrawer
        open={settingsOpen}
        initialSection={settingsSection}
        onClose={() => setSettingsOpen(false)}
        onSaved={handleSettingsSaved}
        tutor={tutor}
        tutorError={tutorError}
        onTutorChanged={refreshTutor}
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
