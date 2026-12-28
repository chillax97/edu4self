import type { DisputeState } from "./types";

function countText(n: number): string {
  return n === 1 ? "1 question" : `${n} questions`;
}

function joinLabels(labels: string[]): string {
  if (labels.length <= 1) return labels.join("");
  if (labels.length === 2) return `${labels[0]} and ${labels[1]}`;
  return `${labels.slice(0, -1).join(", ")} and ${labels[labels.length - 1]}`;
}

function questionLabels(up: string[], down: string[], task: string | null): string[] | null {
  if (typeof task !== "string" || task.length === 0) return null;
  const ids = [...up, ...down];
  if (ids.length === 0) return null;
  const prefix = `${task}#`;
  const numbers: string[] = [];
  for (const id of ids) {
    if (typeof id !== "string" || !id.startsWith(prefix)) return null;
    const rest = id.slice(prefix.length);
    if (!/^\d+$/.test(rest)) return null;
    numbers.push(rest);
  }
  if (new Set(numbers).size !== numbers.length) return null;
  return numbers.map((n) => `Q${n}`);
}

export function disputeLine(
  state: DisputeState,
  task: string | null,
  up?: string[],
  down?: string[],
): string | null {
  const ups = Array.isArray(up) && up.length > 0 ? up : null;
  const downs = Array.isArray(down) && down.length > 0 ? down : null;
  if (state === "running") return "Regrading your answer...";
  if (state === "failed") {
    return "The regrade didn't finish. Your tutor will look at it in the next session.";
  }
  if (state === "answered") return null;
  if (state === "stands") return "Regraded: the grade stands.";
  if (state === "won") {
    if (!ups) return "Regraded: you were right.";
    const labels = questionLabels(ups, [], task);
    if (labels !== null) {
      return `Regraded: you were right about ${joinLabels(labels)}.`;
    }
    return `Regraded: you were right (${countText(ups.length)} went up).`;
  }
  if (state === "mixed") {
    if (!ups || !downs) return "Regraded: mixed.";
    const labels = questionLabels(ups, downs, task);
    if (labels !== null) {
      const upLabels = labels.slice(0, ups.length);
      const downLabels = labels.slice(ups.length);
      return `Regraded: ${joinLabels(upLabels)} went up and ${joinLabels(downLabels)} went down.`;
    }
    return `Regraded: ${countText(ups.length)} went up and ${countText(downs.length)} went down.`;
  }
  if (state === "lowered") {
    if (!downs) return "Regraded: the grade went down.";
    const labels = questionLabels([], downs, task);
    if (labels !== null) return `Regraded: ${joinLabels(labels)} went down.`;
    return `Regraded: ${countText(downs.length)} went down.`;
  }
  return null;
}
