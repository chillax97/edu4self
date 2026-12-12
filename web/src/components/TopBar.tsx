import { useEffect, useRef, useState } from "react";
import type { ReactElement } from "react";
import { getAuthor } from "../api";
import type { ConfigData, FocusBlock, KeepsakeShelf, NavTab } from "../types";
import { FocusTimer } from "./FocusTimer";

export interface TopBarProps {
  tab: NavTab;
  onTabChange: (tab: NavTab) => void;
  config: ConfigData;
  blocks: FocusBlock[];
  keepsakes: KeepsakeShelf;
  activeTaskId: string | null;
  learnerName: string;
  streakDays: number;
  bestStreak: number;
  authorBusy: boolean;
  onOpenAuthor: () => void;
  onOpenSettings: () => void;
  onBlockSaved: () => void;
}

const TABS: ReadonlyArray<{ id: NavTab; label: string }> = [
  { id: "session", label: "Session" },
  { id: "topics", label: "Topics" },
  { id: "history", label: "History" },
  { id: "you", label: "You" },
  { id: "tutor", label: "Tutor" },
];

export function TopBar({
  tab,
  onTabChange,
  config,
  blocks,
  keepsakes,
  activeTaskId,
  learnerName,
  streakDays,
  bestStreak,
  authorBusy,
  onOpenAuthor,
  onOpenSettings,
  onBlockSaved,
}: TopBarProps): ReactElement {
  const [authorRunning, setAuthorRunning] = useState(authorBusy);
  const sinceRef = useRef(0);

  useEffect(() => {
    if (authorBusy) setAuthorRunning(true);
  }, [authorBusy]);

  useEffect(() => {
    let live = true;
    const tick = async (): Promise<void> => {
      try {
        const state = await getAuthor(sinceRef.current);
        if (!live) return;
        sinceRef.current = state.next;
        setAuthorRunning(state.busy);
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
            data-testid={`nav-${item.id}`}
            onClick={() => onTabChange(item.id)}
          >
            {item.label}
          </button>
        ))}
      </nav>
      <div className="topbar-actions">
        <FocusTimer config={config} blocks={blocks} keepsakes={keepsakes} activeTaskId={activeTaskId} onBlockSaved={onBlockSaved} />
        <span
          className="pill"
          data-testid="streak-pill"
          title={streakDays > 0 ? `${streakDays} day streak · best ${bestStreak}` : `best ${bestStreak}`}
        >
          <span aria-hidden="true">🔥</span>{" "}
          {streakDays > 0 ? `${streakDays}-day streak · best ${bestStreak}` : `best ${bestStreak}`}
        </span>
        <button
          type="button"
          className={`btn btn-sm${authorRunning ? " btn-primary" : ""}`}
          data-testid="author-btn"
          aria-busy={authorRunning}
          onClick={onOpenAuthor}
        >
          {authorRunning ? "Authoring…" : "Author"}
        </button>
        <button type="button" className="btn btn-sm" data-testid="settings-btn" onClick={onOpenSettings}>
          Settings
        </button>
      </div>
    </header>
  );
}
