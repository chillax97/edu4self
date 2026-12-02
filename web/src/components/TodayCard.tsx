import type { CSSProperties } from "react";
import { FocusTimer } from "./FocusTimer";
import { DIE_TILES, TILE_MIN, dieProgress, kindColor, minutesOn, weekDays } from "../today";
import type { ConfigData, FocusBlock, KeepsakeShelf } from "../types";

export interface TodayCardProps {
  config: ConfigData;
  blocks: FocusBlock[];
  keepsakes: KeepsakeShelf;
  activeTaskId: string | null;
  onBlockSaved: () => void;
}

const WEEKDAYS = ["Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun"];

function localDay(): string {
  const now = new Date();
  const year = now.getFullYear();
  const month = String(now.getMonth() + 1).padStart(2, "0");
  const day = String(now.getDate()).padStart(2, "0");
  return `${year}-${month}-${day}`;
}

function dominant(parts: Record<string, number>): string {
  let best = "";
  let most = -1;
  for (const [id, minutes] of Object.entries(parts)) {
    if (minutes > most) {
      most = minutes;
      best = id;
    }
  }
  return best;
}

function countKind(keepsakes: KeepsakeShelf, kind: "die" | "day" | "week"): number {
  return keepsakes.items.filter((item) => item.kind === kind).length;
}

function plural(count: number, one: string, many: string): string {
  return `${count} ${count === 1 ? one : many}`;
}

export function TodayCard({
  config,
  blocks,
  keepsakes,
  activeTaskId,
  onBlockSaved,
}: TodayCardProps) {
  const today = localDay();
  const goal = config.goals.day_minutes;
  const minutes = minutesOn(blocks, today);
  const percent = goal > 0 ? Math.min(100, (minutes / goal) * 100) : 0;
  const days = weekDays(blocks, today);
  const doneDays = days.filter(Boolean).length;
  const die = dieProgress(blocks);
  const kinds = config.blocks.kinds;
  const labelFor = (id: string): string => kinds.find((kind) => kind.id === id)?.label ?? id;

  return (
    <div className="card" data-testid="today-card">
      <div className="card-header">
        <span className="card-title">Today</span>
      </div>
      <div className="card-body stack">
        <div className="today-timer">
          <FocusTimer config={config} activeTaskId={activeTaskId} onBlockSaved={onBlockSaved} />
        </div>
        <div className="stack" style={{ gap: "var(--space-2)" }}>
          <span data-testid="today-minutes">
            Today {minutes}/{goal} min
          </span>
          <div className="progress-bar">
            <div className="progress-bar-fill" style={{ width: `${percent}%` }} />
          </div>
        </div>
        <div className="row" style={{ gap: "var(--space-3)" }}>
          <span data-testid="today-week">
            Week {doneDays}/{config.goals.week_days} days
          </span>
          <span className="week-dots">
            {days.map((on, index) => (
              <span
                key={WEEKDAYS[index]}
                className="week-dot"
                data-testid="week-dot"
                data-on={on ? "true" : "false"}
                title={WEEKDAYS[index]}
              />
            ))}
          </span>
        </div>
        <div className="stack" style={{ gap: "var(--space-2)" }}>
          <span data-testid="die-label">
            Die #{die.number} · {die.etched}/{DIE_TILES}
          </span>
          <div
            className="die-grid"
            role="img"
            aria-label={`Die ${die.number}, ${die.etched} of ${DIE_TILES} tiles, one per ${TILE_MIN} minutes`}
          >
            {Array.from({ length: DIE_TILES }, (_, index) => {
              const tile = die.tiles[index];
              if (tile === undefined) {
                return (
                  <span key={index} className="die-tile" data-testid="die-tile" data-state="empty" />
                );
              }
              const kindId = dominant(tile.parts);
              const state = tile.minutes === TILE_MIN ? "on" : "part";
              const title = Object.entries(tile.parts)
                .map(([id, part]) => `${labelFor(id)} ${part} min`)
                .join(" + ");
              return (
                <span
                  key={index}
                  className="die-tile"
                  data-testid="die-tile"
                  data-state={state}
                  title={title}
                  style={{ "--c": kindColor(kinds, kindId) } as CSSProperties}
                >
                  <span
                    className="die-fill"
                    style={{ width: `${(tile.minutes / TILE_MIN) * 100}%` }}
                  />
                </span>
              );
            })}
          </div>
        </div>
        <div className="kind-legend" data-testid="kind-legend">
          {kinds.map((kind) => (
            <span key={kind.id} className="kind-legend-item">
              <span className="kind-swatch" style={{ background: kindColor(kinds, kind.id) }} />
              {kind.label}
            </span>
          ))}
        </div>
        <span data-testid="today-won">
          Won: {plural(countKind(keepsakes, "die"), "die", "dice")} ·{" "}
          {plural(countKind(keepsakes, "day"), "day", "days")} ·{" "}
          {plural(countKind(keepsakes, "week"), "week", "weeks")}
        </span>
      </div>
    </div>
  );
}
