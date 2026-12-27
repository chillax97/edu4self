import type { RecallQuestion, StatePayload, WeeklySummary } from "./types";

function plural(count: number, one: string, many: string): string {
  return count === 1 ? one : many;
}

export function weeklyLine(weekly: WeeklySummary): string {
  const proved = weekly.proved;
  const needsLook = weekly.needs_look;
  const graded = weekly.graded;
  const focusMinutes = weekly.focus_minutes;
  if (graded === 0 && focusMinutes === 0) return "";
  if (proved > 0 && needsLook > 0) {
    return `This week: you proved ${proved} ${plural(proved, "skill", "skills")} and ${needsLook} ${plural(needsLook, "needs", "need")} another look.`;
  }
  if (proved > 0) {
    return `This week: you proved ${proved} ${plural(proved, "skill", "skills")}.`;
  }
  if (needsLook > 0) {
    return `This week: ${needsLook} ${plural(needsLook, "skill needs", "skills need")} another look.`;
  }
  if (graded > 0) {
    return `This week: you completed ${graded} ${plural(graded, "check", "checks")}.`;
  }
  return `This week: ${focusMinutes} ${plural(focusMinutes, "focus minute", "focus minutes")} logged.`;
}

export function dueLabel(daysUntilDue: number): string {
  if (daysUntilDue <= 0) return "Fading soon";
  if (daysUntilDue === 1) return "Check again tomorrow";
  return `Check again in ${daysUntilDue} days`;
}

function ownerOf(data: StatePayload, from: string): string | null {
  const owner = data.state.topics.find((item) => item.queue.some((task) => task.id === from));
  return owner?.id ?? null;
}

export function findRecallForSkill(
  data: StatePayload,
  topic: string,
  skill: string,
): RecallQuestion | null {
  for (const question of data.derived.recall.questions) {
    if (question.skill !== skill) continue;
    const questionTopic = question.topic ?? ownerOf(data, question.from);
    if (questionTopic === topic) return question;
  }
  return null;
}
