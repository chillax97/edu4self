import { useState } from "react";
import { postTutorDecide, postTutorRemove } from "../api";
import {
  appliesToLabel,
  caseLead,
  caseToggleLabel,
  replayLine,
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
  const testedOn = replayLine(rule.replay);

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
