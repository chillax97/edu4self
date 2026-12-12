import { useEffect, useState } from "react";
import { getProfile, postProfileDispute, postProfileNote } from "../api";
import { evidenceFor, profileSections, profileStatusLine, updatedLine } from "../profile";
import type { Profile, ProfileEvidence, ProfileLine, ProfileStatus } from "../types";

const POLL_MS = 4000;

function errorText(err: unknown): string {
  return err instanceof Error ? err.message : "Something went wrong.";
}

function ProfileLineRow({
  line,
  evidence,
  evidenceLabel,
  status,
}: {
  line: ProfileLine;
  evidence: Record<string, ProfileEvidence>;
  evidenceLabel: string;
  status: ProfileStatus | null;
}) {
  const [open, setOpen] = useState(false);
  const [disputing, setDisputing] = useState(false);
  const [note, setNote] = useState("");
  const [busy, setBusy] = useState(false);
  const [sent, setSent] = useState(false);
  const [sentAt, setSentAt] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);
  const items = evidenceFor(line, evidence);
  const waiting = status !== null && status.ts !== sentAt;

  async function sendDispute() {
    const trimmed = note.trim();
    if (trimmed.length === 0) return;
    setBusy(true);
    setError(null);
    try {
      await postProfileDispute(line.id, trimmed);
      setDisputing(false);
      setNote("");
      setSentAt(status === null ? null : status.ts);
      setSent(true);
    } catch (err) {
      setError(errorText(err));
    } finally {
      setBusy(false);
    }
  }

  return (
    <div className="profile-line" data-testid="profile-line">
      <p className="profile-line-text">{line.text}</p>
      <div className="row">
        {items.length > 0 && (
          <button
            className="btn btn-sm btn-ghost"
            type="button"
            aria-expanded={open}
            onClick={() => setOpen((value) => !value)}
          >
            {evidenceLabel}
          </button>
        )}
        {!sent && !disputing && (
          <button className="btn btn-sm" type="button" onClick={() => setDisputing(true)}>
            Dispute
          </button>
        )}
      </div>
      {open && (
        <div className="stack profile-evidence" data-testid="profile-evidence">
          {items.map((item, index) => (
            <div key={`${line.id}-${index}`}>
              <p className="profile-evidence-question">{item.question}</p>
              <blockquote className="profile-evidence-quote">“{item.quote}”</blockquote>
            </div>
          ))}
        </div>
      )}
      {disputing && (
        <div className="stack profile-dispute">
          <label className="field">
            <span className="field-label">What's wrong with this?</span>
            <input
              className="text-input"
              type="text"
              value={note}
              onChange={(event) => setNote(event.target.value)}
            />
          </label>
          <div className="row">
            <button
              className="btn btn-primary btn-sm"
              type="button"
              disabled={busy || note.trim().length === 0}
              onClick={() => void sendDispute()}
            >
              {busy ? "Sending…" : "Send"}
            </button>
            <button
              className="btn btn-sm btn-ghost"
              type="button"
              onClick={() => {
                setDisputing(false);
                setNote("");
                setError(null);
              }}
            >
              Cancel
            </button>
          </div>
          {error !== null && <p className="pill pill-error">{error}</p>}
        </div>
      )}
      {sent && !waiting && (
        <p className="muted" data-testid="profile-dispute-sent">
          Sent. Your profile updates in a moment.
        </p>
      )}
    </div>
  );
}

function NoteForm({ status }: { status: ProfileStatus | null }) {
  const [note, setNote] = useState("");
  const [busy, setBusy] = useState(false);
  const [sent, setSent] = useState(false);
  const [sentAt, setSentAt] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);
  const waiting = status !== null && status.ts !== sentAt;

  async function sendNote() {
    const trimmed = note.trim();
    if (trimmed.length === 0) return;
    setBusy(true);
    setError(null);
    try {
      await postProfileNote(trimmed);
      setNote("");
      setSentAt(status === null ? null : status.ts);
      setSent(true);
    } catch (err) {
      setError(errorText(err));
    } finally {
      setBusy(false);
    }
  }

  return (
    <div className="stack profile-note" data-testid="profile-note">
      <label className="field">
        <span className="field-label">Add a note for your tutor</span>
        <textarea
          className="textarea"
          value={note}
          placeholder="What you already know, a goal, your time, or how you like to learn"
          onChange={(event) => {
            setNote(event.target.value);
            setSent(false);
            setError(null);
          }}
        />
      </label>
      <div className="row">
        <button
          className="btn btn-primary btn-sm"
          type="button"
          disabled={busy || note.trim().length === 0}
          onClick={() => void sendNote()}
        >
          Add
        </button>
      </div>
      {error !== null && <p className="pill pill-error">{error}</p>}
      {sent && !waiting && (
        <p className="muted" data-testid="profile-note-sent">
          Added. Your profile updates in a moment.
        </p>
      )}
    </div>
  );
}

export function YouView() {
  const [profile, setProfile] = useState<Profile | null>(null);
  const [evidence, setEvidence] = useState<Record<string, ProfileEvidence>>({});
  const [status, setStatus] = useState<ProfileStatus | null>(null);
  const [loaded, setLoaded] = useState(false);
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    let live = true;
    const load = async () => {
      try {
        const payload = await getProfile();
        if (!live) return;
        setProfile(payload.profile);
        setEvidence(payload.evidence ?? {});
        setStatus(payload.status ?? null);
        setError(null);
        setLoaded(true);
      } catch (err) {
        if (!live) return;
        setError(errorText(err));
      }
    };
    void load();
    const timer = window.setInterval(() => {
      void load();
    }, POLL_MS);
    return () => {
      live = false;
      window.clearInterval(timer);
    };
  }, []);

  return (
    <div className="you-view" data-testid="you-view">
      <div className="page-header">
        <div>
          <h1>You</h1>
        </div>
      </div>
      {error !== null && <p className="pill pill-error">{error}</p>}
      {profileStatusLine(status) !== null && (
        <p className="muted" data-testid="profile-status">
          {profileStatusLine(status)}
        </p>
      )}
      {!loaded ? (
        error === null && <p className="muted">Loading…</p>
      ) : profile === null ? (
        <div className="card">
          <div className="card-body stack">
            <div className="muted" data-testid="profile-empty">
              Your profile starts after your first graded lesson, a new topic's first questions, or a note you add
              below.
            </div>
            <NoteForm status={status} />
          </div>
        </div>
      ) : (
        <>
          <p className="muted profile-updated" data-testid="profile-updated">
            {updatedLine(profile.updated)}
          </p>
          {profileSections(profile).map((section) => (
            <section className="card" key={section.title} data-testid="profile-section">
              <div className="card-header">
                <h2 className="card-title">{section.title}</h2>
              </div>
              <div className="card-body stack">
                {section.lines.length === 0 ? (
                  <p className="muted">Nothing yet.</p>
                ) : (
                  section.lines.map((line) => (
                    <ProfileLineRow
                      key={line.id}
                      line={line}
                      evidence={evidence}
                      evidenceLabel={section.evidenceLabel}
                      status={status}
                    />
                  ))
                )}
                {section.title === "You said" && <NoteForm status={status} />}
              </div>
            </section>
          ))}
        </>
      )}
    </div>
  );
}
