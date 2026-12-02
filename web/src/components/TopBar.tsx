import type { ReactElement } from "react";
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
  { id: "map", label: "Skill Map" },
  { id: "topics", label: "Topics" },
  { id: "history", label: "History" },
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
          title={`${streakDays} day streak · best ${bestStreak}`}
        >
          <span aria-hidden="true">🔥</span>
          {streakDays}
          <span aria-hidden="true">🏆</span>
          {bestStreak}
        </span>
        <button
          type="button"
          className={`btn btn-sm${authorBusy ? " btn-primary" : ""}`}
          data-testid="author-btn"
          aria-busy={authorBusy}
          onClick={onOpenAuthor}
        >
          {authorBusy ? "Authoring…" : "Author"}
        </button>
        <button type="button" className="btn btn-sm" data-testid="settings-btn" onClick={onOpenSettings}>
          Settings
        </button>
      </div>
    </header>
  );
}
