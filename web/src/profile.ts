import type { Profile, ProfileEvidence, ProfileLine, ProfileStatus } from "./types";

const MONTHS = ["Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"];

export interface ProfileSection {
  title: string;
  lines: ProfileLine[];
  evidenceLabel: string;
}

export function profileSections(profile: Profile): ProfileSection[] {
  return [
    { title: "What you know", lines: profile.knows, evidenceLabel: "From your answer" },
    {
      title: "Misconceptions you still have",
      lines: profile.misconceptions,
      evidenceLabel: "From your answer",
    },
    { title: "Habits", lines: profile.habits, evidenceLabel: "From your answer" },
    { title: "You said", lines: profile.said ?? [], evidenceLabel: "What you said" },
  ];
}

export function updatedLine(value: string): string {
  const match = /^(\d{4})-(\d{2})-(\d{2})T(\d{2}):(\d{2})/.exec(value);
  if (match === null) return "Profile updated.";
  const year = Number(match[1]);
  const month = Number(match[2]);
  const day = Number(match[3]);
  const hour = match[4] ?? "";
  const minute = match[5] ?? "";
  const label = MONTHS[month - 1];
  if (label === undefined) return "Profile updated.";
  return `Profile updated ${day} ${label} ${year}, ${hour}:${minute}.`;
}

export function profileStatusLine(status: ProfileStatus | null): string | null {
  if (status === null) return null;
  if (status.running) return "Updating your profile...";
  if (status.ok === false) {
    const error = status.error ?? "the model didn't answer";
    return `Your profile didn't update: ${error}. It tries again after your next graded answer.`;
  }
  return null;
}

export function evidenceFor(
  line: ProfileLine,
  evidence: Record<string, ProfileEvidence>,
): ProfileEvidence[] {
  const out: ProfileEvidence[] = [];
  for (const id of line.evidence_ids) {
    const item = evidence[id];
    if (item !== undefined) out.push(item);
  }
  return out;
}
