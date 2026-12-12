import { useState } from "react";
import { postGrade, postInbox } from "../api";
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

  function questionTopic(question: RecallQuestion): string {
    if (question.topic !== undefined) return question.topic;
    const owner = data.state.topics.find(
      (item) =>
        data.derived.graphs[item.id] !== undefined &&
        item.queue.some((task) => task.id === question.from),
    );
    return owner?.id ?? topic?.id ?? data.state.topics[0]?.id ?? "general";
  }

  async function submitRecall() {
    if (questions.length === 0) return;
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
    const submitted: Array<{ topic: string; ids: string[]; fields: Record<string, string> }> = [];
    for (const groupTopic of order) {
      const group = byTopic.get(groupTopic);
      if (group === undefined) continue;
      if (Object.values(group.fields).some((value) => value.trim().length > 0)) {
        submitted.push({ topic: groupTopic, ids: group.ids, fields: group.fields });
      }
    }
    if (submitted.length === 0) {
      setError(plainFailure("Answer at least one question."));
      return;
    }
    setGrading(true);
    setError(null);
    setGrades([]);
    try {
      const nextGrades: GradeRecord[] = [];
      for (const group of submitted) {
        const receipt = await postInbox({
          topic: group.topic,
          task: "recall",
          kind: "recall",
          title: "Warm-up Recall",
          fields: group.fields,
          recall: group.ids,
        });
        const response = await postGrade(receipt.id);
        if (response.ok === false) {
          setError(plainFailure(response.message));
          onRefresh();
          return;
        }
        if (response.grade.type === "grade") {
          nextGrades.push(response.grade);
        }
      }
      setGrades(nextGrades);
      for (const group of submitted) {
        for (const id of group.ids) clearDraft(recallDraftKey(id));
      }
      onRefresh();
    } catch (err) {
      setError(gradeFailure(err));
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

  return (
    <div className="card">
      <div className="card-header">
        <span className="card-title">Warm-up Recall</span>
        <span className="pill pill-due">{questions.length} due</span>
      </div>
      <div className="card-body answer-form">
        {questions.length === 0 && missing.length === 0 ? (
          <p className="muted">Nothing is due for recall right now.</p>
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
        {questions.length > 0 && (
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
        {grades.map((grade) => (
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
