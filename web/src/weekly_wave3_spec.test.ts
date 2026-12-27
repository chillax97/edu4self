import { describe, expect, it } from "vitest";
import { dueLabel, findRecallForSkill, weeklyLine } from "./weekly";
import type { RecallQuestion, StatePayload } from "./types";

function week(proved: number, needs_look: number, graded = proved + needs_look, focus_minutes = 0) {
  return { proved, needs_look, graded, focus_minutes };
}

function question(overrides: Partial<RecallQuestion> = {}): RecallQuestion {
  return { id: "q-1", q: "What is retrieval?", from: "task-1", ...overrides };
}

function stateWith(
  questions: RecallQuestion[],
  topics: Array<{ id: string; tasks: string[] }> = [],
): StatePayload {
  return {
    state: {
      topics: topics.map((t) => ({
        id: t.id,
        queue: t.tasks.map((id) => ({ id })),
      })),
    },
    derived: {
      recall: { questions },
    },
  } as unknown as StatePayload;
}

describe("weeklyLine", () => {
  it("returns an empty line for an empty week", () => {
    expect(weeklyLine({ proved: 0, needs_look: 0, graded: 0, focus_minutes: 0 })).toBe("");
  });

  it("mentions 35 focus minutes in a focus-only week", () => {
    const line = weeklyLine({ proved: 0, needs_look: 0, graded: 0, focus_minutes: 35 });
    expect(line.length).toBeGreaterThan(0);
    expect(line).toContain("35");
    expect(line).toMatch(/focus minutes/i);
  });

  it("mentions 1 check in a week with only a failed probe", () => {
    const line = weeklyLine({ proved: 0, needs_look: 0, graded: 1, focus_minutes: 0 });
    expect(line.length).toBeGreaterThan(0);
    expect(line).toContain("1 check");
    expect(line).not.toContain("1 checks");
  });

  it("uses singular and plural grammar for one and two proved skills", () => {
    const one = weeklyLine(week(1, 0));
    const two = weeklyLine(week(2, 0));
    expect(one).toContain("1");
    expect(one).not.toMatch(/\b1\s+(?:skills|checks|looks)\b/i);
    expect(two).toContain("2");
    expect(two).not.toMatch(/\b2\s+(?:skill|check|look)\b/i);
  });

  it("uses singular and plural grammar for one and two skills needing another look", () => {
    const one = weeklyLine(week(0, 1));
    const two = weeklyLine(week(0, 2));
    expect(one).toContain("1");
    expect(one).toMatch(/\bneeds\b/i);
    expect(one).not.toMatch(/\b1\s+(?:skills|checks|looks)\b/i);
    expect(one).not.toMatch(/\b1\s+(?:[a-z]+\s+)?need\b(?!s)/i);
    expect(two).toContain("2");
    expect(two).toMatch(/\bneed\b(?!s)/i);
    expect(two).not.toMatch(/\b2\s+(?:skill|check|look)\b/i);
    expect(two).not.toMatch(/\b2\s+(?:[a-z]+\s+)?needs\b/i);
  });

  it("keeps singular and plural grammar when both counts are present", () => {
    const twoOne = weeklyLine(week(2, 1));
    const oneTwo = weeklyLine(week(1, 2));
    expect(twoOne).toContain("2");
    expect(twoOne).toContain("1");
    expect(twoOne).toMatch(/\bneeds\b/i);
    expect(twoOne).not.toMatch(/\b2\s+(?:skill|check|look)\b/i);
    expect(twoOne).not.toMatch(/\b1\s+(?:skills|checks|looks)\b/i);
    expect(twoOne).not.toMatch(/\b2\s+(?:[a-z]+\s+)?needs\b/i);
    expect(twoOne).not.toMatch(/\b1\s+(?:[a-z]+\s+)?need\b(?!s)/i);
    expect(oneTwo).toContain("1");
    expect(oneTwo).toContain("2");
    expect(oneTwo).toMatch(/\bneed\b(?!s)/i);
    expect(oneTwo).not.toMatch(/\b2\s+(?:skill|check|look)\b/i);
    expect(oneTwo).not.toMatch(/\b1\s+(?:skills|checks|looks)\b/i);
    expect(oneTwo).not.toMatch(/\b2\s+(?:[a-z]+\s+)?needs\b/i);
    expect(oneTwo).not.toMatch(/\b1\s+(?:[a-z]+\s+)?need\b(?!s)/i);
  });
});

describe("dueLabel", () => {
  it("says Fading soon for a skill due today or overdue", () => {
    expect(dueLabel(-2)).toBe("Fading soon");
    expect(dueLabel(0)).toBe("Fading soon");
  });

  it("says Check again tomorrow for a skill due in one day", () => {
    expect(dueLabel(1)).toBe("Check again tomorrow");
  });

  it("says Check again in N days for a later skill", () => {
    expect(dueLabel(4)).toBe("Check again in 4 days");
  });
});

describe("findRecallForSkill", () => {
  it("matches a question whose explicit topic and skill match", () => {
    const q = question({ id: "q-explicit", topic: "alpha", skill: "skill-a", from: "a-1" });
    const found = findRecallForSkill(stateWith([q]), "alpha", "skill-a");
    expect(found).not.toBeNull();
    expect(found?.id).toBe("q-explicit");
  });

  it("falls back to the owner topic of from when topic is absent", () => {
    const q = question({ id: "q-fallback", skill: "skill-a", from: "a-1" });
    const data = stateWith([q], [{ id: "alpha", tasks: ["a-1"] }]);
    const found = findRecallForSkill(data, "alpha", "skill-a");
    expect(found).not.toBeNull();
    expect(found?.id).toBe("q-fallback");
  });

  it("returns null when the skill does not match", () => {
    const q = question({ id: "q-skill", topic: "alpha", skill: "skill-b", from: "a-1" });
    expect(findRecallForSkill(stateWith([q], [{ id: "alpha", tasks: ["a-1"] }]), "alpha", "skill-a")).toBeNull();
  });

  it("returns null when the topic does not match", () => {
    const explicit = question({ id: "q-other-topic", topic: "beta", skill: "skill-a", from: "a-1" });
    expect(findRecallForSkill(stateWith([explicit], [{ id: "alpha", tasks: ["a-1"] }]), "alpha", "skill-a")).toBeNull();
    const fallback = question({ id: "q-other-owner", skill: "skill-a", from: "b-1" });
    const data = stateWith([fallback], [{ id: "beta", tasks: ["b-1"] }]);
    expect(findRecallForSkill(data, "alpha", "skill-a")).toBeNull();
  });
});
