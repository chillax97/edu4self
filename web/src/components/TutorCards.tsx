import { useState } from "react";
import { postTutorDecide, postTutorRemove, postTutorRetire } from "../api";
import { Details } from "./Details";
import {
  appliesToLabel,
  caseLead,
  caseToggleLabel,
  replayLine,
  retireLine,
  seenLine,
  startedLine,
  suggestedTitle,
} from "../tutor";
import type { TutorCase, TutorDecision, TutorRule } from "../types";

function errorText(err: unknown): string {
  return err instanceof Error ? err.message : "Something went wrong.";
}

function TutorCaseList({ cases }: { cases: TutorCase[] }) {
  return (
    <div className="stack tutor-cases" data-testid="tutor-cases">
      {cases.map((item) => (
        <div key={item.key}>
          <p className="tutor-case-q">{item.q}</p>
          {item.quote !== null && <blockquote className="tutor-case-quote">“{item.quote}”</blockquote>}
        </div>
      ))}
    </div>
  );
}

function CasesToggle({ count, open, onToggle }: { count: number; open: boolean; onToggle: () => void }) {
  return (
    <button
      className="btn btn-sm btn-ghost"
      type="button"
      aria-expanded={open}
      data-testid="tutor-cases-toggle"
      onClick={onToggle}
    >
      {caseToggleLabel(count)} <span aria-hidden="true">{open ? "▾" : "▸"}</span>
    </button>
  );
}

export function TutorSuggestedCard({
  rule,
  onChanged,
}: {
  rule: TutorRule;
  onChanged: () => Promise<void> | void;
}) {
  const [open, setOpen] = useState(false);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const testedOn = replayLine(rule.replay, rule.pattern);

  async function decide(decision: TutorDecision) {
    setBusy(true);
    setError(null);
    try {
      await postTutorDecide(rule.id, decision);
      await onChanged();
    } catch (err) {
      setError(errorText(err));
    } finally {
      setBusy(false);
    }
  }

  return (
    <section className="card tutor-card" data-testid="tutor-suggested">
      <div className="card-header">
        <h2 className="card-title">{suggestedTitle(rule.applies_to)}</h2>
      </div>
      <div className="card-body stack">
        <p className="tutor-claim">{caseLead(rule.pattern, rule.cases.length)}</p>
        <p className="tutor-new-rule">New rule: “{rule.text}”</p>
        {testedOn !== null && (
          <p className="muted tutor-replay" data-testid="tutor-replay">
            {testedOn}
          </p>
        )}
        <div className="row">
          <button
            className="btn btn-primary"
            type="button"
            data-testid="tutor-use"
            disabled={busy}
            onClick={() => void decide("use")}
          >
            Use this rule
          </button>
          <button
            className="btn"
            type="button"
            data-testid="tutor-dismiss"
            disabled={busy}
            onClick={() => void decide("dismiss")}
          >
            No thanks
          </button>
          <CasesToggle count={rule.cases.length} open={open} onToggle={() => setOpen((value) => !value)} />
        </div>
        {open && <TutorCaseList cases={rule.cases} />}
        {error !== null && <p className="pill pill-error">{error}</p>}
      </div>
    </section>
  );
}

export function TutorRetireCard({
  rule,
  onChanged,
}: {
  rule: TutorRule;
  onChanged: () => Promise<void> | void;
}) {
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const retire = rule.retire ?? null;

  async function decide(decision: "remove" | "keep") {
    setBusy(true);
    setError(null);
    try {
      await postTutorRetire(rule.id, decision);
      await onChanged();
    } catch (err) {
      setError(errorText(err));
    } finally {
      setBusy(false);
    }
  }

  if (retire === null) return null;

  return (
    <section className="card tutor-card" data-testid="tutor-retire">
      <div className="card-header">
        <h2 className="card-title">Your tutor suggests removing a rule</h2>
      </div>
      <div className="card-body stack">
        <p className="tutor-claim" data-testid="tutor-retire-line">
          {retireLine(retire.seen, rule.decided_at ?? rule.proposed_at)}
        </p>
        <p className="tutor-new-rule">Rule: “{rule.text}”</p>
        <div className="row">
          <button
            className="btn btn-primary"
            type="button"
            data-testid="tutor-retire-remove"
            disabled={busy}
            onClick={() => void decide("remove")}
          >
            Remove it
          </button>
          <button
            className="btn"
            type="button"
            data-testid="tutor-retire-keep"
            disabled={busy}
            onClick={() => void decide("keep")}
          >
            Keep it
          </button>
        </div>
        {error !== null && <p className="pill pill-error">{error}</p>}
      </div>
    </section>
  );
}

export function TutorNotesCard({ notes }: { notes: string[] }) {
  if (notes.length === 0) return null;
  return (
    <section className="card" data-testid="tutor-notes">
      <div className="card-body stack">
        <p>Your tutor wrote a note for the edu4self maintainers.</p>
        <Details lines={notes} testId="tutor-notes-details" />
      </div>
    </section>
  );
}

export function TutorRuleRow({
  rule,
  onChanged,
}: {
  rule: TutorRule;
  onChanged: () => Promise<void> | void;
}) {
  const [open, setOpen] = useState(false);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);

  async function remove() {
    setBusy(true);
    setError(null);
    try {
      await postTutorRemove(rule.id);
      await onChanged();
    } catch (err) {
      setError(errorText(err));
    } finally {
      setBusy(false);
    }
  }

  return (
    <div className="tutor-rule" data-testid="tutor-rule">
      <p className="tutor-rule-text">{rule.text}</p>
      <div className="row">
        <span className="pill">{appliesToLabel(rule.applies_to)}</span>
        <span className="muted">{startedLine(rule.decided_at ?? rule.proposed_at)}</span>
        {rule.seen_since !== undefined && (
          <span className="muted" data-testid="tutor-seen">
            {seenLine(rule.seen_since, rule.decided_at ?? rule.proposed_at)}
          </span>
        )}
        <CasesToggle count={rule.cases.length} open={open} onToggle={() => setOpen((value) => !value)} />
        <button
          className="btn btn-sm"
          type="button"
          data-testid="tutor-remove"
          disabled={busy}
          onClick={() => void remove()}
        >
          Remove
        </button>
      </div>
      {open && <TutorCaseList cases={rule.cases} />}
      {error !== null && <p className="pill pill-error">{error}</p>}
    </div>
  );
}
