import { describe, expect, it } from "vitest";
import { parseReadHash } from "./reader";

describe("parseReadHash", () => {
  it("reads the task id out of #read=", () => {
    expect(parseReadHash("#read=hlw-lesson-01")).toBe("hlw-lesson-01");
  });

  it("decodes an escaped task id", () => {
    expect(parseReadHash("#read=lesson%20one")).toBe("lesson one");
  });

  it("returns none for an empty id", () => {
    expect(parseReadHash("#read=")).toBeNull();
  });

  it("returns none when there is no hash", () => {
    expect(parseReadHash("")).toBeNull();
  });

  it("returns none for a bare #read", () => {
    expect(parseReadHash("#read")).toBeNull();
  });

  it("returns none for another hash", () => {
    expect(parseReadHash("#submit=hlw-lesson-01")).toBeNull();
  });

  it("returns none when the id cannot be decoded", () => {
    expect(parseReadHash("#read=%E0%A4%A")).toBeNull();
  });
});
