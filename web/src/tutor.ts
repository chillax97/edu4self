import type { TutorAppliesTo, TutorReplay } from "./types";

const MONTHS = ["Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"];

const COUNT_WORDS = [
  "Zero",
  "Once",
  "Twice",
  "Three",
  "Four",
  "Five",
  "Six",
  "Seven",
  "Eight",
  "Nine",
  "Ten",
  "Eleven",
  "Twelve",
];

export function timesWord(count: number): string {
  if (count === 1) return "Once";
  if (count === 2) return "Twice";
  const word = COUNT_WORDS[count];
  return word === undefined ? `${count} times` : `${word} times`;
}

const PATTERN_CLAIMS: Record<string, string> = {
  "grading:dispute_won": "you disputed a grade and the regrade agreed with you",
  "grading:right_idea_other_words": "you had the right idea in other words and it didn't count",
  "hints:giveaway_caught": "a hint gave away the answer and was thrown out",
};

export function caseLead(pattern: string, count: number): string {
  const claim = PATTERN_CLAIMS[pattern] ?? "your tutor made the same mistake";
  return `${timesWord(count)}, ${claim}.`;
}

const APPLIES_LABELS: Record<TutorAppliesTo, string> = {
  grading: "Grading",
  hints: "Hints",
  lessons: "Lessons",
  exams: "Exams",
};

export function appliesToLabel(appliesTo: TutorAppliesTo): string {
  return APPLIES_LABELS[appliesTo] ?? appliesTo;
}

const SUGGESTED_TITLES: Record<TutorAppliesTo, string> = {
  grading: "Your tutor suggests a change to how it grades",
  hints: "Your tutor suggests a change to how it gives hints",
  lessons: "Your tutor suggests a change to how it writes lessons",
  exams: "Your tutor suggests a change to how it writes exams",
};

export function suggestedTitle(appliesTo: TutorAppliesTo): string {
  return SUGGESTED_TITLES[appliesTo] ?? "Your tutor suggests a change";
}

export function caseToggleLabel(count: number): string {
  return count === 1 ? "See the 1 case" : `See the ${count} cases`;
}

export function replayLine(replay: TutorReplay | null, pattern: string): string | null {
  if (replay === null) return null;
  const fixed = replay.fixed;
  const kept = replay.held_kept;
  const source =
    pattern === "grading:dispute_won"
      ? `${fixed} disputed ${fixed === 1 ? "answer now passes" : "answers now pass"}`
      : `${fixed} ${fixed === 1 ? "answer marked wrong now passes" : "answers marked wrong now pass"}`;
  const others = `${kept} other ${kept === 1 ? "answer kept its grade" : "answers kept their grades"}`;
  return `Tested on your past answers: the ${source}, and ${others}.`;
}

function dayLine(value: string | null): string | null {
  if (value === null) return null;
  const match = /^(\d{4})-(\d{2})-(\d{2})/.exec(value);
  if (match === null) return null;
  const month = MONTHS[Number(match[2]) - 1];
  if (month === undefined) return null;
  return `${Number(match[3])} ${month} ${Number(match[1])}`;
}

export function startedLine(value: string | null): string {
  const day = dayLine(value);
  return day === null ? "Started recently." : `Started ${day}.`;
}

export function seenLine(count: number, since: string | null): string {
  const day = dayLine(since);
  if (count === 0) return day === null ? "Not seen again yet" : `Not seen again since ${day}`;
  const times = count === 1 ? "1 time" : `${count} times`;
  return day === null ? `Seen again ${times} since it started` : `Seen again ${times} since ${day}`;
}

export function retireLine(seen: number, since: string | null): string {
  const day = dayLine(since);
  const times = seen === 1 ? "1 time" : `${seen} times`;
  return day === null
    ? `This rule didn't stop the mistake. It came back ${times}.`
    : `This rule didn't stop the mistake. It came back ${times} since ${day}.`;
}
