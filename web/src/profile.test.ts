import { describe, expect, it } from "vitest";
import { evidenceFor, profileSections, profileStatusLine, updatedLine } from "./profile";
import type { Profile, ProfileLine, ProfileStatus } from "./types";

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
const saidLine: ProfileLine = {
  id: "p-4",
  skill_id: null,
  text: "You want to pass the exam by June.",
  evidence_ids: ["obs-5"],
};

const profile: Profile = {
  updated: "2026-12-11T14:32:00+03:00",
  knows: [knowsLine],
  misconceptions: [misconceptionLine],
  habits: [habitLine],
  said: [saidLine],
  resolved: [],
};

describe("profileSections", () => {
  it("puts the four sections in order, You said last", () => {
    const sections = profileSections(profile);
    expect(sections.map((section) => section.title)).toEqual([
      "What you know",
      "Misconceptions you still have",
      "Habits",
      "You said",
    ]);
    expect(sections.map((section) => section.lines)).toEqual([
      profile.knows,
      profile.misconceptions,
      profile.habits,
      profile.said,
    ]);
  });

  it("labels the evidence From your answer, but What you said on the intake lines", () => {
    const labels = Object.fromEntries(
      profileSections(profile).map((section) => [section.title, section.evidenceLabel]),
    );
    expect(labels).toEqual({
      "What you know": "From your answer",
      "Misconceptions you still have": "From your answer",
      Habits: "From your answer",
      "You said": "What you said",
    });
  });

  it("shows an empty You said section when a profile predates it", () => {
    const { said: _said, ...older } = profile;
    const sections = profileSections(older as Profile);
    expect(sections.map((section) => section.title)).toContain("You said");
    expect(sections[3]?.lines).toEqual([]);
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

describe("profileStatusLine", () => {
  const status = (value: Partial<ProfileStatus>): ProfileStatus => ({
    ts: "2026-12-11T14:32:00+03:00",
    running: false,
    ok: true,
    error: null,
    retry: [],
    ...value,
  });

  it("says nothing before the first update and after a successful one", () => {
    expect(profileStatusLine(null)).toBeNull();
    expect(profileStatusLine(status({ ok: true }))).toBeNull();
    expect(profileStatusLine(status({ ok: null }))).toBeNull();
  });

  it("says the profile is updating while it runs", () => {
    expect(profileStatusLine(status({ running: true, ok: null }))).toBe("Updating your profile...");
  });

  it("names the plain error and when it tries again", () => {
    expect(profileStatusLine(status({ ok: false, error: "the model didn't answer" }))).toBe(
      "Your profile didn't update: the model didn't answer. It tries again after your next graded answer.",
    );
  });

  it("still reads plainly when the error is missing", () => {
    expect(profileStatusLine(status({ ok: false, error: null }))).toBe(
      "Your profile didn't update: the model didn't answer. It tries again after your next graded answer.",
    );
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
