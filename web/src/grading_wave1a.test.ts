import { describe, expect, it } from "vitest";
import { ApiError } from "./api";
import { GRADE_FAILED_TEXT, gradeFailure } from "./grading";

describe("gradeFailure for wave 1A", () => {
  it("keeps a short 503 server message and its reasons", () => {
    const failure = gradeFailure(
      new ApiError(503, "The model is busy right now. Try again in a minute.", ["raw provider detail"]),
    );
    expect(failure.text).toBe("The model is busy right now. Try again in a minute.");
    expect(failure.reasons).toEqual(["raw provider detail"]);
  });

  it("uses the server message for a 503 and adds the saved suffix", () => {
    const failure = gradeFailure(
      new ApiError(503, "Couldn't reach the grading model. Try again in a minute.", ["CLI stderr line"]),
      true,
    );
    expect(failure.text).toBe(
      "Couldn't reach the grading model. Try again in a minute. Your answer is saved.",
    );
    expect(failure.reasons).toEqual(["CLI stderr line"]);
  });

  it("keeps the plain line for a 422 and still adds the saved suffix when asked", () => {
    const failure = gradeFailure(new ApiError(422, "grade rejected", ["teach must be a string"]), true);
    expect(failure.text).toBe(GRADE_FAILED_TEXT + " Your answer is saved.");
    expect(failure.reasons).toEqual(["teach must be a string"]);
  });

  it("falls back to the plain line when a 503 has no usable server message", () => {
    expect(gradeFailure(new ApiError(503, "Request failed (503).", ["raw"]), false)).toEqual({
      text: GRADE_FAILED_TEXT,
      reasons: ["raw"],
    });
    expect(gradeFailure(new ApiError(503, "   ", ["raw"]), true).text).toBe(
      GRADE_FAILED_TEXT + " Your answer is saved.",
    );
  });

  it("keeps the plain line and no reasons for network errors", () => {
    const failure = gradeFailure(new ApiError(0, "The server could not be reached."), true);
    expect(failure.text).toBe(GRADE_FAILED_TEXT + " Your answer is saved.");
    expect(failure.reasons).toEqual([]);
  });
});
