import { useCallback, useEffect, useRef, useState } from "react";
import type { ReactElement } from "react";
import { useDrawer } from "./useDrawer";
import { getAuthor, postAuthor, resetAuthor, stopAuthor } from "../api";
import { useElapsed } from "../hooks/useElapsed";
import type { AuthorEvent, AuthorStart, AuthorState } from "../types";
export interface AuthorDrawerProps {
  open: boolean;
  initialKind?: AuthorStart["kind"];
  initialText?: string;
  onClose: () => void;
  onDone: () => void;
  onBusyChange?: (busy: boolean) => void;
}
interface QuickAction {
  label: string;
  kind: AuthorStart["kind"];
  text: string;
}
const QUICK_ACTIONS: readonly QuickAction[] = [
  { label: "New topic", kind: "topic", text: "Start a new topic. Ask me what I need to know first." },
  { label: "Write next unit", kind: "chat", text: "Write the next unit for my active task." },
  { label: "Build skill map", kind: "chat", text: "Build a skill map for my current topic." },
  { label: "Chat", kind: "chat", text: "" },
];
function messageFrom(error: unknown): string {
  return error instanceof Error ? error.message : "Something went wrong.";
}
function mergeEvents(previous: AuthorEvent[], incoming: AuthorEvent[]): AuthorEvent[] {
  const seen = new Set(previous.map((event) => event.n));
  const merged = previous.slice();
  for (const event of incoming) {
    if (seen.has(event.n)) continue;
    seen.add(event.n);
    merged.push(event);
  }
  return merged;
}
export function AuthorDrawer({
  open,
  initialKind,
  initialText,
  onClose,
  onDone,
  onBusyChange,
}: AuthorDrawerProps): ReactElement | null {
  const drawer = useDrawer(open, onClose);
  const [author, setAuthor] = useState<AuthorState | null>(null);
  const [events, setEvents] = useState<AuthorEvent[]>([]);
  const [kind, setKind] = useState<AuthorStart["kind"]>(initialKind ?? "chat");
  const [text, setText] = useState(initialText ?? "");
  const [error, setError] = useState<string | null>(null);
  const [pollError, setPollError] = useState<string | null>(null);
  const [sending, setSending] = useState(false);
  const [stopping, setStopping] = useState(false);
  const [resetting, setResetting] = useState(false);
  const [localStartedAt, setLocalStartedAt] = useState<number | null>(null);
  const [wasOpen, setWasOpen] = useState(open);
  const sinceRef = useRef(0);
  const busyRef = useRef<boolean | null>(null);
  const inFlightRef = useRef(false);
  const logRef = useRef<HTMLDivElement | null>(null);
  const onDoneRef = useRef(onDone);
  const onBusyChangeRef = useRef(onBusyChange);
  useEffect(() => {
    onDoneRef.current = onDone;
    onBusyChangeRef.current = onBusyChange;
  }, [onDone, onBusyChange]);
  const refresh = useCallback(async (full: boolean): Promise<void> => {
    if (inFlightRef.current) return;
    inFlightRef.current = true;
    try {
      const state = await getAuthor(full ? 0 : sinceRef.current);
      sinceRef.current = state.next;
      setEvents((previous) => (full ? state.events : mergeEvents(previous, state.events)));
      setAuthor(state);
      setPollError(null);
      if (state.busy) {
        if (typeof state.started !== "number" || state.started <= 0) {
          setLocalStartedAt((current) => current ?? Date.now());
        }
      } else {
        setLocalStartedAt(null);
      }
      const previous = busyRef.current;
      busyRef.current = state.busy;
      if (previous !== state.busy) onBusyChangeRef.current?.(state.busy);
      if (previous === true && !state.busy) onDoneRef.current();
    } catch (caught) {
      setPollError(messageFrom(caught));
    } finally {
      inFlightRef.current = false;
    }
  }, []);
  if (open !== wasOpen) {
    setWasOpen(open);
    if (open) {
      sinceRef.current = 0;
      busyRef.current = null;
      setEvents([]);
      setAuthor(null);
      setError(null);
      setPollError(null);
      setLocalStartedAt(null);
      setKind(initialKind ?? "chat");
      setText(initialText ?? "");
    }
  }
  useEffect(() => {
    if (!open) return;
    void refresh(true);
  }, [open, refresh]);
  const polling = (author?.busy ?? false) || sending;
  useEffect(() => {
    if (!open || !polling) return;
    const id = window.setInterval(() => { void refresh(false); }, 1000);
    return () => window.clearInterval(id);
  }, [open, polling, refresh]);
  useEffect(() => {
    if (logRef.current !== null) logRef.current.scrollTop = logRef.current.scrollHeight;
  }, [events]);
  const busy = author?.busy ?? false;
  const startedAtMs = busy
    ? author !== null && typeof author.started === "number" && author.started > 0
      ? author.started * 1000
      : localStartedAt
    : null;
  const elapsed = useElapsed(startedAtMs);
  if (!drawer.mounted) return null;
  const unavailable = author !== null && (!author.available || author.problem !== null);
  const run = async (): Promise<void> => {
    const trimmed = text.trim();
    if (trimmed.length === 0 && kind !== "grade" && kind !== "first") {
      setError("Write what you would like the author to do first.");
      return;
    }
    setSending(true);
    setError(null);
    setLocalStartedAt(Date.now());
    try {
      await postAuthor({ kind, text: trimmed.length > 0 ? trimmed : undefined });
      busyRef.current = true;
      onBusyChangeRef.current?.(true);
      setAuthor((previous) => (previous === null ? previous : { ...previous, busy: true }));
      setText("");
      await refresh(false);
    } catch (caught) {
      setLocalStartedAt(null);
      setError(messageFrom(caught));
    } finally {
      setSending(false);
    }
  };
  const stop = async (): Promise<void> => {
    if (stopping) return;
    setStopping(true);
    setError(null);
    try {
      await stopAuthor();
      await refresh(false);
    } catch (caught) {
      setError(messageFrom(caught));
    } finally {
      setStopping(false);
    }
  };
  const reset = async (): Promise<void> => {
    if (resetting) return;
    setResetting(true);
    setError(null);
    try {
      await resetAuthor();
      sinceRef.current = 0;
      busyRef.current = false;
      setEvents([]);
      setText("");
      setLocalStartedAt(null);
      onBusyChangeRef.current?.(false);
      await refresh(true);
    } catch (caught) {
      setError(messageFrom(caught));
    } finally {
      setResetting(false);
    }
  };

  return (
    <>
      <button type="button" className="drawer-backdrop" data-state={drawer.state} aria-label="Close" onClick={onClose} />
      <aside ref={drawer.ref} tabIndex={-1} className="drawer" data-state={drawer.state} data-testid="author-drawer" aria-label="Author">
        <header className="drawer-header">
          <h2 className="card-title">Author</h2>
          <button type="button" className="btn btn-ghost btn-sm" onClick={onClose}>
            Close
          </button>
        </header>
        <div className="drawer-body">
          <div className="row">
            {QUICK_ACTIONS.map((action) => (
              <button
                key={action.label}
                type="button"
                className="choice"
                data-selected={kind === action.kind && text === action.text}
                onClick={() => {
                  setKind(action.kind);
                  setText(action.text);
                }}
              >
                {action.label}
              </button>
            ))}
          </div>
          {author === null ? (
            <p className="muted">Checking the author…</p>
          ) : (
            <div className="row">
              <span
                className={`pill ${
                  author.busy ? "pill-ready" : unavailable ? "pill-warning" : "pill-done"
                }`}
              >
                {author.busy
                  ? `Running ${author.kind ?? ""}`.trim()
                  : unavailable
                    ? `Not available${author.problem !== null ? ` · ${author.problem}` : ""}`
                    : "Ready"}
              </span>
              <span className="pill">{kind}</span>
              {author.logged_in === false ? <span className="pill pill-warning">Not signed in</span> : null}
            </div>
          )}
          <label className="field">
            <span className="field-label">What should the author do?</span>
            <textarea
              className="textarea"
              data-testid="author-text"
              value={text}
              placeholder="Describe the topic, unit, or question…"
              onChange={(event) => setText(event.target.value)}
            />
          </label>
          {error !== null ? (
            <p className="pill pill-error" style={{ display: "flex" }} role="alert">
              {error}
            </p>
          ) : null}
          {pollError !== null ? (
            <p className="pill pill-warning" style={{ display: "flex" }}>
              {pollError}
            </p>
          ) : null}
          <div className="author-log" ref={logRef} data-testid="author-events">
            {events.length === 0 ? (
              <span className="muted">Nothing yet. Pick a quick action and run.</span>
            ) : (
              events.map((event) => (
                <div
                  key={event.n}
                  className="author-event"
                  data-kind={event.kind}
                  style={{ whiteSpace: "pre-wrap" }}
                >
                  {event.text}
                </div>
              ))
            )}
          </div>
        </div>
        <footer className="drawer-footer">
          {busy && elapsed >= 10 && (
            <span className="muted author-wait" data-testid="author-elapsed">
              Working on your lesson<span aria-hidden="true"> ({elapsed}s)</span>...
            </span>
          )}
          <button
            type="button"
            className="btn"
            onClick={() => void stop()}
            disabled={!busy || stopping || resetting}
          >
            {stopping ? "Stopping…" : "Stop"}
          </button>
          <button
            type="button"
            className="btn"
            onClick={() => void reset()}
            disabled={stopping || resetting || sending}
          >
            {resetting ? "Resetting…" : "Reset"}
          </button>
          <button
            type="button"
            className="btn btn-primary"
            data-testid="author-run"
            onClick={() => void run()}
            disabled={busy || sending || stopping || resetting || unavailable}
          >
            {sending ? "Starting…" : "Run"}
          </button>
        </footer>
      </aside>
    </>
  );
}
