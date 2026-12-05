import { useCallback, useEffect, useRef, useState } from "react";
import type { ReactElement } from "react";
import { postBlock } from "../api";
import { kindColor } from "../today";
import { TodayCard } from "./TodayCard";
import type { BlockSubmission, ConfigData, FocusBlock, KeepsakeShelf } from "../types";

export interface FocusTimerProps {
  config: ConfigData;
  blocks: FocusBlock[];
  keepsakes: KeepsakeShelf;
  activeTaskId: string | null;
  onBlockSaved: () => void;
}

interface TimerSnapshot {
  blockStartedAt: number;
  startedAt: number;
  minutes: number;
  elapsedMs: number;
  paused: boolean;
  kind: string;
  task: string | null;
  waterDrunk: number;
}
const STORAGE_KEY = "edu.v2.timer";
function isRecord(value: unknown): value is Record<string, unknown> {
  return typeof value === "object" && value !== null && !Array.isArray(value);
}

function readStoredTimer(): TimerSnapshot | null {
  try {
    const raw = window.localStorage.getItem(STORAGE_KEY);
    if (raw === null) return null;
    const parsed: unknown = JSON.parse(raw);
    if (!isRecord(parsed)) return null;
    const { blockStartedAt, startedAt, minutes, elapsedMs, paused, kind, task, waterDrunk } = parsed;
    if (
      typeof blockStartedAt !== "number" || !Number.isFinite(blockStartedAt) ||
      typeof startedAt !== "number" || !Number.isFinite(startedAt) ||
      typeof minutes !== "number" || !Number.isFinite(minutes) || minutes < 1 ||
      typeof elapsedMs !== "number" || !Number.isFinite(elapsedMs) || elapsedMs < 0 ||
      typeof waterDrunk !== "number" || !Number.isFinite(waterDrunk) ||
      typeof paused !== "boolean" || typeof kind !== "string" || kind.length === 0 ||
      (task !== null && typeof task !== "string")
    ) return null;
    return { blockStartedAt, startedAt, minutes, elapsedMs, paused, kind, task, waterDrunk: Math.max(0, Math.floor(waterDrunk)) };
  } catch {
    return null;
  }
}
function storeTimer(timer: TimerSnapshot | null): void {
  try {
    if (timer === null) window.localStorage.removeItem(STORAGE_KEY);
    else window.localStorage.setItem(STORAGE_KEY, JSON.stringify(timer));
  } catch {
    return;
  }
}
function formatClock(ms: number): string {
  const total = Math.max(0, Math.ceil(ms / 1000));
  return `${String(Math.floor(total / 60)).padStart(2, "0")}:${String(total % 60).padStart(2, "0")}`;
}

function keepsakeName(id: string): string {
  const die = /^die-(\d+)$/.exec(id);
  if (die !== null) return `Die ${die[1]}`;
  if (id.startsWith("day-")) return "a focus day";
  if (id.startsWith("week-")) return "a full week";
  return id;
}

export function FocusTimer({ config, blocks, keepsakes, activeTaskId, onBlockSaved }: FocusTimerProps): ReactElement {
  const presets = config.blocks.presets.length > 0 ? config.blocks.presets : [25, 50];
  const kinds = config.blocks.kinds;
  const fallbackKind = kinds[0]?.id ?? "lessons";
  const [timer, setTimer] = useState<TimerSnapshot | null>(() => readStoredTimer());
  const [now, setNow] = useState<number>(() => Date.now());
  const [open, setOpen] = useState(false);
  const [preset, setPreset] = useState<number>(() => presets[0] ?? 25);
  const [kind, setKind] = useState<string>(() => fallbackKind);
  const [saving, setSaving] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [waterToast, setWaterToast] = useState(false);
  const [blockToast, setBlockToast] = useState<string | null>(null);
  const rootRef = useRef<HTMLDivElement | null>(null);
  const savingRef = useRef(false);
  const completedRef = useRef(false);
  const servedRef = useRef<number | null>(null);

  useEffect(() => storeTimer(timer), [timer]);
  useEffect(() => {
    if (timer === null || timer.paused) return;
    const id = window.setInterval(() => setNow(Date.now()), 1000);
    return () => window.clearInterval(id);
  }, [timer]);
  useEffect(() => {
    if (!open) return;
    const closeOutside = (event: MouseEvent): void => {
      const root = rootRef.current;
      if (root !== null && event.target instanceof Node && !root.contains(event.target)) setOpen(false);
    };
    const closeOnEscape = (event: KeyboardEvent): void => {
      if (event.key === "Escape") setOpen(false);
    };
    document.addEventListener("mousedown", closeOutside);
    document.addEventListener("keydown", closeOnEscape);
    return () => {
      document.removeEventListener("mousedown", closeOutside);
      document.removeEventListener("keydown", closeOnEscape);
    };
  }, [open]);

  const remainingMs =
    timer === null
      ? 0
      : Math.max(
          0,
          timer.minutes * 60_000 -
            timer.elapsedMs -
            (timer.paused ? 0 : Math.max(0, now - timer.startedAt)),
        );
  const elapsedMs = timer === null ? 0 : Math.max(0, timer.minutes * 60_000 - remainingMs);
  const every = config.water.every;
  const waterServed = timer === null || every <= 0 ? 0 : Math.min(50, Math.floor(elapsedMs / (every * 60_000)));
  const waterDrunk = timer === null ? 0 : Math.min(timer.waterDrunk, waterServed);
  const currentKind = timer?.kind ?? kind;
  const kindLabel = kinds.find((item) => item.id === currentKind)?.label ?? currentKind;

  useEffect(() => {
    if (timer === null || timer.paused) {
      servedRef.current = null;
      return;
    }
    if (servedRef.current === null) {
      servedRef.current = waterServed;
      return;
    }
    if (waterServed > servedRef.current) {
      servedRef.current = waterServed;
      setWaterToast(true);
    }
  }, [timer, waterServed]);
  useEffect(() => {
    if (!waterToast) return;
    const id = window.setTimeout(() => setWaterToast(false), 20_000);
    return () => window.clearTimeout(id);
  }, [waterToast]);
  useEffect(() => {
    if (blockToast === null) return;
    const id = window.setTimeout(() => setBlockToast(null), 20_000);
    return () => window.clearTimeout(id);
  }, [blockToast]);

  const commit = useCallback(
    async (snapshot: TimerSnapshot, totalMs: number): Promise<void> => {
      if (savingRef.current) return;
      savingRef.current = true;
      setSaving(true);
      setError(null);
      const minutes = Math.min(240, Math.max(1, Math.ceil(totalMs / 60_000)));
      const block = kinds.some((item) => item.id === snapshot.kind) ? snapshot.kind : fallbackKind;
      const waterEvery = config.water.every;
      const served = waterEvery > 0 ? Math.min(50, Math.floor(totalMs / (waterEvery * 60_000))) : 0;
      const task = snapshot.task !== null && /^[A-Za-z0-9._-]{1,80}$/.test(snapshot.task) ? snapshot.task : undefined;
      const submission: BlockSubmission = { block, minutes, started: new Date(snapshot.blockStartedAt).toISOString(), task };
      if (waterEvery > 0) {
        submission.water_served = served;
        submission.water_drunk = Math.min(snapshot.waterDrunk, served);
      }
      try {
        const response = await postBlock(submission);
        const label = kinds.find((item) => item.id === block)?.label ?? block;
        const newKeepsakes = Array.isArray(response.keepsakes) ? response.keepsakes : [];
        setBlockToast(`Block saved: ${minutes} min of ${label}.${newKeepsakes.map((id) => ` New: ${keepsakeName(id)}.`).join("")}`);
        setTimer(null);
        completedRef.current = false;
        onBlockSaved();
      } catch (caught) {
        setError(caught instanceof Error ? caught.message : "Could not save this block.");
      } finally {
        savingRef.current = false;
        setSaving(false);
      }
    },
    [config.water.every, fallbackKind, kinds, onBlockSaved],
  );

  useEffect(() => {
    if (timer === null || timer.paused || saving || remainingMs > 0 || completedRef.current) return;
    completedRef.current = true;
    void commit(timer, timer.minutes * 60_000);
  }, [commit, remainingMs, saving, timer]);
  const start = (): void => {
    const stamp = Date.now();
    completedRef.current = false;
    setError(null);
    setNow(stamp);
    setTimer({ blockStartedAt: stamp, startedAt: stamp, minutes: Math.min(240, Math.max(1, Math.round(preset))), elapsedMs: 0, paused: false, kind, task: activeTaskId, waterDrunk: 0 });
  };
  const pause = (): void => {
    const stamp = Date.now();
    setNow(stamp);
    setTimer((previous) => previous === null ? previous : { ...previous, elapsedMs: previous.elapsedMs + Math.max(0, stamp - previous.startedAt), paused: true });
  };
  const resume = (): void => {
    const stamp = Date.now();
    setNow(stamp);
    setTimer((previous) => (previous === null ? previous : { ...previous, startedAt: stamp, paused: false }));
  };
  const reset = (): void => {
    completedRef.current = false;
    setError(null);
    setTimer(null);
  };
  const drink = (): void => {
    if (timer === null || waterDrunk >= waterServed) return;
    setTimer({ ...timer, waterDrunk: waterDrunk + 1 });
  };
  const finishEarly = (): void => {
    if (timer !== null) void commit(timer, timer.minutes * 60_000 - remainingMs);
  };
  const chooseKind = (id: string): void => {
    setKind(id);
    const chosen = kinds.find((item) => item.id === id);
    if (chosen?.minutes !== undefined) setPreset(chosen.minutes);
  };

  return (
    <div className="timer" ref={rootRef}>
      <button type="button" className="timer-pill" data-testid="focus-timer-btn" data-running={timer !== null && !timer.paused ? "true" : "false"} aria-expanded={open} onClick={() => setOpen((value) => !value)}>
        {timer === null ? "Focus" : formatClock(remainingMs)}
      </button>
      <div className="timer-toasts">
        {waterToast ? (
          <button type="button" className="timer-toast" data-testid="water-toast" onClick={() => setWaterToast(false)}>
            Water break: drink a glass.
          </button>
        ) : null}
        {blockToast !== null ? (
          <button type="button" className="timer-toast" data-testid="block-toast" onClick={() => setBlockToast(null)}>
            {blockToast}
          </button>
        ) : null}
      </div>
      {open ? (
        <div className="timer-popover" data-testid="focus-popover">
          {timer === null ? (
            <>
              <div className="step-kicker">Start a focus block</div>
              <div className="timer-presets">
                {presets.map((minutes) => (
                  <button key={minutes} type="button" className={`btn btn-sm${preset === minutes ? " btn-primary" : ""}`} onClick={() => setPreset(minutes)}>{minutes}m</button>
                ))}
              </div>
              {kinds.length === 0 ? (
                <p className="muted" style={{ marginTop: 0 }}>
                  Add a block kind in Settings to start.
                </p>
              ) : (
                <>
                  <label className="field" style={{ marginBottom: "var(--space-3)" }}>
                    <span className="field-label">Block</span>
                    <div className="kind-picker">
                      <span className="kind-swatch" data-testid="timer-kind-swatch" style={{ background: kindColor(kinds, kind) }} />
                      <select className="select" value={kind} onChange={(event) => chooseKind(event.target.value)}>
                        {kinds.map((item) => (
                          <option key={item.id} value={item.id}>{item.label}</option>
                        ))}
                      </select>
                    </div>
                  </label>
                  {every > 0 ? (
                    <p className="muted" style={{ fontSize: "var(--text-xs)", marginTop: 0 }}>
                      Water reminder every {every} min.
                    </p>
                  ) : null}
                  <button type="button" className="btn btn-primary" data-testid="focus-start" style={{ width: "100%" }} onClick={start}>
                    Start
                  </button>
                </>
              )}
            </>
          ) : (
            <>
              <div className="timer-display">{formatClock(remainingMs)}</div>
              <div className="row" style={{ marginBottom: "var(--space-3)" }}>
                <span className="pill">{kindLabel}</span>
                <span className="spacer" />
                <span className="muted" style={{ fontSize: "var(--text-xs)" }}>
                  {timer.paused ? "Paused" : `${timer.minutes} min`}
                </span>
              </div>
              {every > 0 ? (
                <div className="row" style={{ marginBottom: "var(--space-3)" }}>
                  <span className="field-label">Water</span>
                  <span className="pill">{waterDrunk} / {waterServed}</span>
                  <span className="spacer" />
                  <button type="button" className="btn btn-sm" onClick={drink} disabled={waterDrunk >= waterServed}>
                    Drank
                  </button>
                </div>
              ) : null}
              <div className="timer-actions">
                <button type="button" className="btn btn-sm" onClick={timer.paused ? resume : pause}>
                  {timer.paused ? "Resume" : "Pause"}
                </button>
                <button type="button" className="btn btn-sm" onClick={reset}>Reset</button>
              </div>
              <button type="button" className="btn btn-success" data-testid="focus-finish" style={{ width: "100%" }} onClick={finishEarly} disabled={saving}>
                {saving ? "Saving…" : "Finish & save"}
              </button>
            </>
          )}
          {error !== null ? (
            <p className="pill pill-error" style={{ marginTop: "var(--space-3)", display: "flex" }}>{error}</p>
          ) : null}
          <TodayCard config={config} blocks={blocks} keepsakes={keepsakes} />
        </div>
      ) : null}
    </div>
  );
}
