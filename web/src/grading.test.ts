import { describe, expect, it } from "vitest";
import { ApiError } from "./api";
import { GRADE_FAILED_TEXT, gradeFailure, gradingNotices, plainFailure } from "./grading";

describe("gradeFailure", () => {
  it("offers one plain line and keeps the reasons behind details", () => {
    const failure = gradeFailure(new ApiError(422, "grade rejected", ["teach must be a string"]));
    expect(failure.text).toBe(GRADE_FAILED_TEXT);
    expect(failure.reasons).toEqual(["teach must be a string"]);
  });

  it("offers the same line for an error with no reasons", () => {
    const failure = gradeFailure(new Error("The server could not be reached."));
    expect(failure.text).toBe(GRADE_FAILED_TEXT);
    expect(failure.reasons).toEqual([]);
  });

  it("uses a plain 503 message and says a saved answer is safe", () => {
    const failure = gradeFailure(
      new ApiError(503, "The model is busy right now. Try again in a minute.", ["raw provider detail"]),
      true,
    );
    expect(failure.text).toBe("The model is busy right now. Try again in a minute. Your answer is saved.");
    expect(failure.reasons).toEqual(["raw provider detail"]);
  });

  it("ignores a generic 503 line and keeps the plain failure line", () => {
    expect(gradeFailure(new ApiError(503, "Request failed (503).")).text).toBe(GRADE_FAILED_TEXT);
    expect(gradeFailure(new ApiError(500, "the model didn't answer")).text).toBe(GRADE_FAILED_TEXT);
  });
});

describe("plainFailure", () => {
  it("keeps its own text and shows no details", () => {
    expect(plainFailure("Write an answer before checking.")).toEqual({
      text: "Write an answer before checking.",
      reasons: [],
    });
  });
});

describe("gradingNotices", () => {
  it("says nothing when no grade is stuck", () => {
    expect(gradingNotices({ rejected: {}, waiting: [] })).toEqual([]);
    expect(gradingNotices(undefined)).toEqual([]);
  });

  it("counts the grades that weren't recorded", () => {
    const notices = gradingNotices({
      rejected: {
        "b.json": ["the grade check did not come back"],
        "a.json": ["not valid JSON"],
      },
      waiting: [],
    });
    expect(notices).toEqual([
      {
        key: "rejected",
        text: "2 grades weren't recorded. Your tutor will look at them.",
        lines: ["a.json: not valid JSON", "b.json: the grade check did not come back"],
      },
    ]);
  });

  it("counts the grades still waiting", () => {
    const notices = gradingNotices({ rejected: {}, waiting: ["b.json", "a.json"] });
    expect(notices).toEqual([
      { key: "waiting", text: "2 grades waiting to be recorded.", lines: ["a.json", "b.json"] },
    ]);
  });

  it("shows both lines when some grades were rejected and others wait", () => {
    const notices = gradingNotices({ rejected: { "a.json": ["not valid JSON"] }, waiting: ["b.json"] });
    expect(notices.map((notice) => notice.text)).toEqual([
      "1 grade wasn't recorded. Your tutor will look at it.",
      "1 grade is waiting to be recorded.",
    ]);
  });
});
