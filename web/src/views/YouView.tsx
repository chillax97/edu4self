import { useEffect, useState } from "react";
import { getProfile, postProfileDispute } from "../api";
import { evidenceFor, profileSections, updatedLine } from "../profile";
import type { Profile, ProfileEvidence, ProfileLine } from "../types";

const POLL_MS = 4000;

function errorText(err: unknown): string {
  return err instanceof Error ? err.message : "Something went wrong.";
}

function ProfileLineRow({
  line,
  evidence,
  evidenceLabel,
}: {
  line: ProfileLine;
  evidence: Record<string, ProfileEvidence>;
  evidenceLabel: string;
}) {
  const [open, setOpen] = useState(false);
  const [disputing, setDisputing] = useState(false);
  const [note, setNote] = useState("");
  const [busy, setBusy] = useState(false);
  const [sent, setSent] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const items = evidenceFor(line, evidence);

  async function sendDispute() {
    const trimmed = note.trim();
    if (trimmed.length === 0) return;
    setBusy(true);
    setError(null);
    try {
      await postProfileDispute(line.id, trimmed);
      setDisputing(false);
      setNote("");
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
      {sent && (
        <p className="muted" data-testid="profile-dispute-sent">
          Sent. Your profile updates in a moment.
        </p>
      )}
    </div>
  );
}

export function YouView() {
  const [profile, setProfile] = useState<Profile | null>(null);
  const [evidence, setEvidence] = useState<Record<string, ProfileEvidence>>({});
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
      {!loaded ? (
        error === null && <p className="muted">Loading…</p>
      ) : profile === null ? (
        <div className="card">
          <div className="card-body muted" data-testid="profile-empty">
            Your profile starts after your first graded lesson or a new topic's first questions.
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
                    />
                  ))
                )}
              </div>
            </section>
          ))}
        </>
      )}
    </div>
  );
}
