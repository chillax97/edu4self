import { useState } from "react";
import { ApiError, postGrade, postInbox, postWithdraw } from "../api";
import { clearDraft, readDraft, writeDraft } from "../drafts";
import { gradeFailure, plainFailure } from "../grading";
import type { Failure } from "../grading";
import type { GradeRecord, RecallMissing, RecallQuestion, StatePayload, Topic } from "../types";
import { FailureNotice } from "./Details";
import { GradeChecklist, VerdictBanner } from "./GradeChecklist";
import { TeachBlock } from "./TeachBlock";

function errorText(err: unknown): string {
  return err instanceof Error ? err.message : "Something went wrong.";
}

function recallDraftKey(question: string): string {
  return `edu4self.recall.${question}`;
}

interface FrozenGroup {
  topic: string;
  ids: string[];
  fields: Record<string, string>;
  fingerprint: string;
  attemptId?: string;
  grade?: GradeRecord;
}

function groupFingerprint(topic: string, ids: string[], fields: Record<string, string>): string {
  return JSON.stringify({ topic, ids, fields });
}

function groupSaved(group: FrozenGroup): boolean {
  return (
    group.attemptId !== undefined &&
    group.grade === undefined &&
    group.fingerprint === groupFingerprint(group.topic, group.ids, group.fields)
  );
}

function clearGroupDrafts(groups: FrozenGroup[]): void {
  for (const group of groups) {
    for (const id of group.ids) clearDraft(recallDraftKey(id));
  }
}

export function RecallMode({
  data,
  topic,
  onRefresh,
}: {
  data: StatePayload;
  topic: Topic | null;
  onRefresh: () => void;
}) {
  const questions = data.derived.recall.questions;
  const missing = data.derived.recall.missing ?? [];
  const taskTitles = new Map(
    data.state.topics.flatMap((item) => item.queue.map((task) => [task.id, task.title] as const)),
  );
  const [answers, setAnswers] = useState<Record<string, string>>(() => {
    const initial: Record<string, string> = {};
    for (const question of questions) {
      const saved = readDraft(recallDraftKey(question.id));
      if (saved !== null) initial[question.id] = saved;
    }
    return initial;
  });
  const [grading, setGrading] = useState(false);
  const [grades, setGrades] = useState<GradeRecord[]>([]);
  const [error, setError] = useState<Failure | null>(null);
  const [requested, setRequested] = useState<Set<string>>(new Set());
  const [frozenSubmit, setFrozenSubmit] = useState<FrozenGroup[] | null>(null);

  function questionTopic(question: RecallQuestion): string {
    if (question.topic !== undefined) return question.topic;
    const owner = data.state.topics.find(
      (item) =>
        data.derived.graphs[item.id] !== undefined &&
        item.queue.some((task) => task.id === question.from),
    );
    return owner?.id ?? topic?.id ?? data.state.topics[0]?.id ?? "general";
  }

  function buildGroups(): FrozenGroup[] {
    const byTopic = new Map<string, { ids: string[]; fields: Record<string, string> }>();
    const order: string[] = [];
    questions.forEach((question, index) => {
      const groupTopic = questionTopic(question);
      let group = byTopic.get(groupTopic);
      if (group === undefined) {
        group = { ids: [], fields: {} };
        byTopic.set(groupTopic, group);
        order.push(groupTopic);
      }
      const base = question.q.trim().length > 0 ? question.q.trim() : `Recall ${index + 1}`;
      let key = base;
      let suffix = 2;
      while (Object.prototype.hasOwnProperty.call(group.fields, key)) {
        key = `${base} (${suffix})`;
        suffix += 1;
      }
      group.fields[key] = answers[question.id] ?? "";
      group.ids.push(question.id);
    });
    const groups: FrozenGroup[] = [];
    for (const groupTopic of order) {
      const group = byTopic.get(groupTopic);
      if (group === undefined) continue;
      if (Object.values(group.fields).some((value) => value.trim().length > 0)) {
        groups.push({
          topic: groupTopic,
          ids: group.ids,
          fields: group.fields,
          fingerprint: groupFingerprint(groupTopic, group.ids, group.fields),
        });
      }
    }
    return groups;
  }

  function updateFrozenField(groupIndex: number, fieldIndex: number, value: string) {
    if (frozenSubmit === null) return;
    const group = frozenSubmit[groupIndex];
    if (group === undefined) return;
    const key = Object.keys(group.fields)[fieldIndex];
    if (key === undefined) return;
    const id = group.ids[fieldIndex];
    if (id !== undefined) {
      writeDraft(recallDraftKey(id), value);
      setAnswers((current) => ({ ...current, [id]: value }));
    }
    setFrozenSubmit((current) => {
      if (current === null) return current;
      const target = current[groupIndex];
      if (target === undefined) return current;
      const next = current.slice();
      next[groupIndex] = { ...target, fields: { ...target.fields, [key]: value } };
      return next;
    });
  }

  async function submitRecall() {
    let groups: FrozenGroup[];
    if (frozenSubmit !== null) {
      groups = frozenSubmit.map((group) => ({ ...group, fields: { ...group.fields } }));
    } else {
      if (questions.length === 0) return;
      groups = buildGroups();
      if (groups.length === 0) {
        setError(plainFailure("Answer at least one question."));
        return;
      }
    }
    setGrading(true);
    setError(null);
    if (frozenSubmit === null) setGrades([]);
    setFrozenSubmit(groups.map((group) => ({ ...group })));
    try {
      for (const group of groups) {
        if (group.grade !== undefined) continue;
        const current = groupFingerprint(group.topic, group.ids, group.fields);
        const reuse = group.attemptId !== undefined && group.fingerprint === current;
        if (!reuse) {
          if (group.attemptId !== undefined) {
            const previous = group.attemptId;
            try {
              await postWithdraw(previous);
              group.attemptId = undefined;
            } catch (err) {
              if (err instanceof ApiError && err.status === 404) {
                let response: Awaited<ReturnType<typeof postGrade>> | null = null;
                try {
                  response = await postGrade(previous);
                } catch {
                  response = null;
                }
                if (response !== null && response.ok !== false && response.grade.type === "grade") {
                  group.grade = response.grade;
                  group.attemptId = undefined;
                  setFrozenSubmit(groups.map((item) => ({ ...item })));
                  continue;
                }
                group.attemptId = undefined;
              } else {
                throw err;
              }
            }
          }
          const receipt = await postInbox({
            topic: group.topic,
            task: "recall",
            kind: "recall",
            title: "Warm-up Recall",
            fields: group.fields,
            recall: group.ids,
          });
          group.attemptId = receipt.id;
          group.fingerprint = current;
          setFrozenSubmit(groups.map((item) => ({ ...item })));
        }
        const response = await postGrade(group.attemptId as string);
        if (response.ok === false) {
          group.attemptId = undefined;
          setGrades(groups.filter((item) => item.grade !== undefined).map((item) => item.grade as GradeRecord));
          clearGroupDrafts(groups);
          setFrozenSubmit(null);
          setError(plainFailure(response.message));
          onRefresh();
          return;
        }
        if (response.grade.type === "grade") {
          group.grade = response.grade;
          group.attemptId = undefined;
        }
        setFrozenSubmit(groups.map((item) => ({ ...item })));
      }
      const nextGrades = groups
        .filter((group) => group.grade !== undefined)
        .map((group) => group.grade as GradeRecord);
      setGrades(nextGrades);
      if (groups.every((group) => group.grade !== undefined)) {
        clearGroupDrafts(groups);
        setFrozenSubmit(null);
      }
      onRefresh();
    } catch (err) {
      setError(gradeFailure(err, groups.some(groupSaved)));
      setFrozenSubmit(groups.map((group) => ({ ...group })));
      onRefresh();
    } finally {
      setGrading(false);
    }
  }

  async function requestQuestion(item: RecallMissing) {
    try {
      await postInbox({
        topic: item.topic,
        task: "recall",
        kind: "note",
        title: "Recall question needed",
        note: [item.skill, item.name, item.due].join("\n"),
      });
      setRequested((current) => new Set(current).add(`${item.topic}\u0000${item.skill}`));
      onRefresh();
    } catch (err) {
      setError(plainFailure(errorText(err)));
    }
  }

  const shownGrades =
    frozenSubmit !== null
      ? frozenSubmit.filter((group) => group.grade !== undefined).map((group) => group.grade as GradeRecord)
      : grades;
  const dueCount =
    frozenSubmit !== null
      ? frozenSubmit.reduce((total, group) => total + group.ids.length, 0)
      : questions.length;

  return (
    <div className="card">
      <div className="card-header">
        <span className="card-title">Warm-up Recall</span>
        <span className="pill pill-due">{dueCount} due</span>
      </div>
      <div className="card-body answer-form">
        {frozenSubmit === null && questions.length === 0 && missing.length === 0 ? (
          <p className="muted">Nothing is due for recall right now.</p>
        ) : frozenSubmit !== null ? (
          frozenSubmit.map((group, groupIndex) => (
            <div key={`${group.topic}-${groupIndex}`} className="stack">
              {Object.entries(group.fields).map(([label, value], fieldIndex) => (
                <label key={`${label}-${fieldIndex}`} className="field">
                  <span className="field-label">{label}</span>
                  <textarea
                    className="textarea"
                    value={value}
                    onChange={(event) => updateFrozenField(groupIndex, fieldIndex, event.target.value)}
                  />
                </label>
              ))}
            </div>
          ))
        ) : (
          questions.map((question, index) => (
            <label key={question.id} className="field">
              <span className="field-label">
                {index + 1}. {question.q}
              </span>
              <span className="muted">
                From {taskTitles.get(question.from) ?? question.from}
                {question.calculator === true ? " · calculator allowed" : ""}
              </span>
              <textarea
                className="textarea"
                value={answers[question.id] ?? ""}
                onChange={(event) => {
                  const value = event.target.value;
                  writeDraft(recallDraftKey(question.id), value);
                  setAnswers((current) => ({ ...current, [question.id]: value }));
                }}
              />
            </label>
          ))
        )}
        {(frozenSubmit !== null || questions.length > 0) && (
          <div className="row">
            <button
              className="btn btn-primary"
              type="button"
              disabled={grading}
              onClick={() => void submitRecall()}
            >
              {grading ? "Checking against answer key…" : "Check answers"}
            </button>
          </div>
        )}
        {error !== null && <FailureNotice failure={error} testId="recall-failure" />}
        {shownGrades.map((grade) => (
          <div className="stack" data-testid="grade-result" key={grade.id}>
            <VerdictBanner grade={grade} />
            <p>{grade.detail}</p>
            <GradeChecklist grade={grade} />
            <TeachBlock teach={grade.teach} />
          </div>
        ))}
        {missing.length > 0 && (
          <div className="stack" data-testid="recall-missing">
            {missing.map((item) => {
              const itemTopic = data.state.topics.find((entry) => entry.id === item.topic);
              const key = `${item.topic}\u0000${item.skill}`;
              const alreadyPending = data.inbox.pending.some(
                (entry) =>
                  entry.kind === "note" &&
                  entry.task === "recall" &&
                  entry.topic === item.topic &&
                  (entry.note ?? "").includes(item.skill),
              );
              const isRequested = requested.has(key) || alreadyPending;
              return (
                <div className="card" key={key}>
                  <div className="card-body stack">
                    <p>
                      <strong>{item.name}</strong>
                      <span className="muted">
                        {" "}
                        · {itemTopic?.title ?? item.topic} · due {item.due}
                      </span>
                    </p>
                    <p className="muted">
                      This skill is due for recall but has no recall question with an answer key yet.
                    </p>
                    <div className="row">
                      <button
                        className="btn"
                        type="button"
                        data-testid="recall-request-btn"
                        disabled={isRequested}
                        onClick={() => void requestQuestion(item)}
                      >
                        {isRequested ? "Requested" : "Ask tutor to write one"}
                      </button>
                    </div>
                  </div>
                </div>
              );
            })}
          </div>
        )}
      </div>
    </div>
  );
}
