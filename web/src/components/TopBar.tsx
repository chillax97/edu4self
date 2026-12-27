import { useEffect, useRef, useState } from "react";
import type { ReactElement } from "react";
import { getAuthor } from "../api";
import type { ConfigData, FocusBlock, KeepsakeShelf, NavTab } from "../types";
import { weekDays } from "../today";
import { useElapsed } from "../hooks/useElapsed";
import { FocusTimer } from "./FocusTimer";

export interface TopBarProps {
  tab: NavTab;
  onTabChange: (tab: NavTab) => void;
  config: ConfigData;
  blocks: FocusBlock[];
  keepsakes: KeepsakeShelf;
  activeTaskId: string | null;
  learnerName: string;
  hasTopics: boolean;
  today: string;
  authorBusy: boolean;
  authorDrawerOpen?: boolean;
  onOpenAuthor: () => void;
  onOpenSettings: () => void;
  onBlockSaved: () => void;
}

const TABS: ReadonlyArray<{ id: NavTab; label: string; testId: string }> = [
  { id: "session", label: "Today", testId: "nav-today" },
  { id: "topics", label: "Topics", testId: "nav-topics" },
  { id: "history", label: "Progress", testId: "nav-progress" },
];

export function TopBar({
  tab,
  onTabChange,
  config,
  blocks,
  keepsakes,
  activeTaskId,
  learnerName,
  hasTopics,
  today,
  authorBusy,
  authorDrawerOpen = false,
  onOpenAuthor,
  onOpenSettings,
  onBlockSaved,
}: TopBarProps): ReactElement {
  const [authorRunning, setAuthorRunning] = useState(authorBusy);
  const [authorStarted, setAuthorStarted] = useState<number | null>(null);
  const [localStart, setLocalStart] = useState<number | null>(null);
  const sinceRef = useRef(0);
  const elapsed = useElapsed(
    authorRunning
      ? authorStarted !== null
        ? authorStarted * 1000
        : localStart
      : null,
  );

  useEffect(() => {
    if (authorBusy) {
      setAuthorRunning(true);
      setLocalStart((current) => current ?? Date.now());
    } else {
      setLocalStart(null);
    }
  }, [authorBusy]);

  useEffect(() => {
    if (!authorRunning) return;
    setLocalStart((current) => (authorStarted === null ? current ?? Date.now() : current));
  }, [authorRunning, authorStarted]);

  useEffect(() => {
    let live = true;
    const tick = async (): Promise<void> => {
      try {
        const state = await getAuthor(sinceRef.current);
        if (!live) return;
        sinceRef.current = state.next;
        setAuthorRunning(state.busy);
        if (state.busy && typeof state.started === "number" && state.started > 0) {
          setAuthorStarted(state.started);
        } else if (!state.busy) {
          setAuthorStarted(null);
          setLocalStart(null);
        }
      } catch {
        return;
      }
    };
    void tick();
    const id = authorRunning
      ? window.setInterval(() => {
          void tick();
        }, 1000)
      : undefined;
    return () => {
      live = false;
      if (id !== undefined) window.clearInterval(id);
    };
  }, [authorRunning]);

  return (
    <header className="topbar">
      <span className="brand">
        <span className="brand-mark">e4</span>
        edu4self
        {learnerName !== "" && (
          <span
            className="muted"
            data-testid="learner-name"
            style={{ fontFamily: "var(--font-sans)", fontSize: "var(--text-sm)", fontWeight: 400 }}
          >
            {" · "}
            {learnerName}
          </span>
        )}
      </span>
      <nav className="nav-tabs" role="tablist" aria-label="Views">
        {TABS.map((item) => (
          <button
            key={item.id}
            type="button"
            role="tab"
            className="nav-tab"
            aria-selected={tab === item.id}
            data-testid={item.testId}
            onClick={() => onTabChange(item.id)}
          >
            {item.label}
          </button>
        ))}
      </nav>
      <div className="topbar-actions">
        <FocusTimer config={config} blocks={blocks} keepsakes={keepsakes} activeTaskId={activeTaskId} onBlockSaved={onBlockSaved} />
        {hasTopics && (
          <span className="pill" data-testid="week-cadence">
            {weekDays(blocks, today).filter(Boolean).length} of {config.goals.week_days} days
          </span>
        )}
        {!authorDrawerOpen && authorRunning && elapsed >= 10 && (
          <span className="muted author-wait" data-testid="author-elapsed">
            Working on your lesson<span aria-hidden="true"> ({elapsed}s)</span>
          </span>
        )}
        <button
          type="button"
          className={`btn btn-sm${authorRunning ? " btn-primary" : ""}`}
          data-testid="author-btn"
          aria-busy={authorRunning}
          onClick={onOpenAuthor}
        >
          {authorRunning ? "Tutor working…" : "Ask tutor"}
        </button>
        <button type="button" className="btn btn-sm" data-testid="settings-btn" onClick={onOpenSettings}>
          Settings
        </button>
      </div>
    </header>
  );
}
