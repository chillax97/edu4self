import { describe, expect, it } from "vitest";
import { evidenceFor, profileSections, updatedLine } from "./profile";
import type { Profile, ProfileLine } from "./types";

const knowsLine: ProfileLine = {
  id: "p-1",
  skill_id: "s-1",
  text: "You can explain retrieval strength.",
  evidence_ids: ["obs-1"],
};
const misconceptionLine: ProfileLine = {
  id: "p-2",
  skill_id: null,
  text: "You think rereading is enough.",
  evidence_ids: ["obs-2", "obs-3"],
};
const habitLine: ProfileLine = {
  id: "p-3",
  skill_id: null,
  text: "You answer in the evening.",
  evidence_ids: ["obs-4"],
};

const profile: Profile = {
  updated: "2026-12-11T14:32:00+03:00",
  knows: [knowsLine],
  misconceptions: [misconceptionLine],
  habits: [habitLine],
  resolved: [],
};

describe("profileSections", () => {
  it("puts the three sections in order", () => {
    const sections = profileSections(profile);
    expect(sections.map((section) => section.title)).toEqual([
      "What you know",
      "Misconceptions you still have",
      "Habits",
    ]);
    expect(sections.map((section) => section.lines)).toEqual([
      profile.knows,
      profile.misconceptions,
      profile.habits,
    ]);
  });
});

describe("updatedLine", () => {
  it("says when the profile last changed", () => {
    expect(updatedLine("2026-12-11T14:32:00+03:00")).toBe("Profile updated 11 Dec 2026, 14:32.");
  });

  it("falls back to a plain line when the time is unreadable", () => {
    expect(updatedLine("")).toBe("Profile updated.");
    expect(updatedLine("yesterday")).toBe("Profile updated.");
    expect(updatedLine("2026-13-11T14:32:00")).toBe("Profile updated.");
  });
});

describe("evidenceFor", () => {
  it("keeps the evidence in the line's order and drops ids with no evidence", () => {
    const evidence = {
      "obs-3": { question: "Why?", quote: "it feels easy" },
      "obs-2": { question: "What is rereading for?", quote: "to feel familiar" },
    };
    expect(evidenceFor(misconceptionLine, evidence)).toEqual([
      { question: "What is rereading for?", quote: "to feel familiar" },
      { question: "Why?", quote: "it feels easy" },
    ]);
  });
});
