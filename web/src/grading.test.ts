import { describe, expect, it } from "vitest";
import { ApiError } from "./api";
import { GRADE_FAILED_TEXT, gradeFailure, plainFailure } from "./grading";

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
});

describe("plainFailure", () => {
  it("keeps its own text and shows no details", () => {
    expect(plainFailure("Write an answer before checking.")).toEqual({
      text: "Write an answer before checking.",
      reasons: [],
    });
  });
});
