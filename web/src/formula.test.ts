import { createElement } from "react";
import { renderToStaticMarkup } from "react-dom/server";
import { describe, expect, it } from "vitest";
import { checkFaded, evalCalcExpr, evalFormulaDetail, safeEvalFormula } from "./checks";
import { FormulaExplorer } from "./components/FormulaExplorer";
import type { FadedCheck } from "./types";

describe("safeEvalFormula", () => {
  it("respects operator precedence", () => {
    expect(safeEvalFormula("2 + 3 * 4", {})).toBe(14);
    expect(safeEvalFormula("(2 + 3) * 4", {})).toBe(20);
    expect(safeEvalFormula("2 + 3 * 4 - 6 / 3", {})).toBe(12);
    expect(safeEvalFormula("((2))", {})).toBe(2);
  });

  it("evaluates powers right to left", () => {
    expect(safeEvalFormula("2^3^2", {})).toBe(512);
    expect(safeEvalFormula("2^0.5", {})).toBeCloseTo(Math.SQRT2);
  });

  it("handles unary signs", () => {
    expect(safeEvalFormula("-3^2", {})).toBe(-9);
    expect(safeEvalFormula("(-3)^2", {})).toBe(9);
    expect(safeEvalFormula("2^-2", {})).toBe(0.25);
    expect(safeEvalFormula("+-+4", {})).toBe(-4);
    expect(safeEvalFormula("2 * -3", {})).toBe(-6);
  });

  it("parses decimals and scientific notation", () => {
    expect(safeEvalFormula(".5 * 2", {})).toBe(1);
    expect(safeEvalFormula("5.", {})).toBe(5);
    expect(safeEvalFormula("1e3 + 1", {})).toBe(1001);
    expect(safeEvalFormula("2.5e-1", {})).toBe(0.25);
    expect(safeEvalFormula(" \n 2 + 3 \t", {})).toBe(5);
  });

  it("reads variables from the map", () => {
    expect(safeEvalFormula("x * y + 2", { x: 3, y: 4 })).toBe(14);
    expect(safeEvalFormula("rate * hours", { rate: 1.5, hours: 2 })).toBe(3);
  });

  it("rejects unknown or non-finite variables", () => {
    expect(safeEvalFormula("unknown + 1", {})).toBeNull();
    expect(safeEvalFormula("xy", { x: 2 })).toBeNull();
    expect(safeEvalFormula("bad", { bad: Number.NaN })).toBeNull();
    expect(safeEvalFormula("inf", { inf: Number.POSITIVE_INFINITY })).toBeNull();
  });

  it("calls safe functions", () => {
    expect(safeEvalFormula("sqrt(16)", {})).toBe(4);
    expect(safeEvalFormula("abs(-5)", {})).toBe(5);
    expect(safeEvalFormula("log2(8)", {})).toBe(3);
    expect(safeEvalFormula("log10(1000)", {})).toBe(3);
    expect(safeEvalFormula("log(100)", {})).toBeCloseTo(2);
    expect(safeEvalFormula("ln(1)", {})).toBe(0);
    expect(safeEvalFormula("min(3, 1, 2)", {})).toBe(1);
    expect(safeEvalFormula("max(3, 1, 2)", {})).toBe(3);
    expect(safeEvalFormula("round(2.5)", {})).toBe(3);
    expect(safeEvalFormula("floor(2.9)", {})).toBe(2);
    expect(safeEvalFormula("ceil(2.1)", {})).toBe(3);
    expect(safeEvalFormula("floor(-1.2)", {})).toBe(-2);
    expect(safeEvalFormula("ceil(-1.2)", {})).toBe(-1);
  });

  it("nests function calls", () => {
    expect(safeEvalFormula("max(min(3, 5), sqrt(16))", {})).toBe(4);
    expect(safeEvalFormula("round(sqrt(abs(-2)))", {})).toBe(1);
  });

  it("rejects bad arity and unknown functions", () => {
    expect(safeEvalFormula("sqrt(4, 9)", {})).toBeNull();
    expect(safeEvalFormula("min()", {})).toBeNull();
    expect(safeEvalFormula("pow(2)", {})).toBeNull();
    expect(safeEvalFormula("pow(2, 3, 4)", {})).toBeNull();
    expect(safeEvalFormula("eval(1)", {})).toBeNull();
    expect(safeEvalFormula("Function(1)", {})).toBeNull();
  });

  it("returns null on division by zero", () => {
    expect(safeEvalFormula("1/0", {})).toBeNull();
    expect(safeEvalFormula("5/(2-2)", {})).toBeNull();
    expect(safeEvalFormula("0/0", {})).toBeNull();
  });

  it("returns null on non-finite results", () => {
    expect(safeEvalFormula("sqrt(-1)", {})).toBeNull();
    expect(safeEvalFormula("log2(0)", {})).toBeNull();
    expect(safeEvalFormula("10^10000", {})).toBeNull();
    expect(safeEvalFormula("1e400", {})).toBeNull();
  });

  it("returns null on syntax errors", () => {
    expect(safeEvalFormula("", {})).toBeNull();
    expect(safeEvalFormula("   ", {})).toBeNull();
    expect(safeEvalFormula("2 +", {})).toBeNull();
    expect(safeEvalFormula("(2 + 3", {})).toBeNull();
    expect(safeEvalFormula("2)", {})).toBeNull();
    expect(safeEvalFormula("2 3", {})).toBeNull();
    expect(safeEvalFormula("2 * * 3", {})).toBeNull();
    expect(safeEvalFormula("sqrt 4", {})).toBeNull();
    expect(safeEvalFormula("1e", {})).toBeNull();
  });

  it("never executes injected code", () => {
    expect(safeEvalFormula("globalThis", {})).toBeNull();
    expect(safeEvalFormula("constructor", {})).toBeNull();
    expect(safeEvalFormula("process", {})).toBeNull();
    expect(safeEvalFormula("1; alert(1)", {})).toBeNull();
    expect(safeEvalFormula("`1`", {})).toBeNull();
    expect(safeEvalFormula("x => x", {})).toBeNull();
    expect(safeEvalFormula("Math.sqrt(4)", {})).toBeNull();
    expect(safeEvalFormula("Function('return 1')()", {})).toBeNull();
  });
});

describe("safeEvalFormula equations", () => {
  it("evaluates the right-hand side of an equation", () => {
    expect(safeEvalFormula("y = 2 + 3 * 4", {})).toBe(14);
    expect(safeEvalFormula(" value = x + 1 ", { x: 2 })).toBe(3);
    expect(safeEvalFormula("R(t) = R0 * exp(-t / tau)", { R0: 2, t: 1, tau: 1 })).toBeCloseTo(
      2 * Math.exp(-1),
    );
  });

  it("still evaluates a formula without an equals sign", () => {
    expect(safeEvalFormula("2 + 3 * 4", {})).toBe(14);
    expect(safeEvalFormula("x * y", { x: 3, y: 4 })).toBe(12);
  });

  it("rejects an equation with an empty right-hand side", () => {
    expect(safeEvalFormula("x =", {})).toBeNull();
    expect(safeEvalFormula("x =   ", {})).toBeNull();
  });
});

describe("safeEvalFormula function set", () => {
  it("supports every named function", () => {
    expect(safeEvalFormula("exp(0)", {})).toBe(1);
    expect(safeEvalFormula("exp(1)", {})).toBeCloseTo(Math.E);
    expect(safeEvalFormula("log(100)", {})).toBeCloseTo(2);
    expect(safeEvalFormula("ln(100)", {})).toBeCloseTo(Math.log(100));
    expect(safeEvalFormula("log10(1000)", {})).toBe(3);
    expect(safeEvalFormula("log2(8)", {})).toBe(3);
    expect(safeEvalFormula("sqrt(9)", {})).toBe(3);
    expect(safeEvalFormula("abs(-4)", {})).toBe(4);
    expect(safeEvalFormula("min(4, 2, 6)", {})).toBe(2);
    expect(safeEvalFormula("max(4, 2, 6)", {})).toBe(6);
    expect(safeEvalFormula("pow(2, 10)", {})).toBe(1024);
    expect(safeEvalFormula("floor(1.9)", {})).toBe(1);
    expect(safeEvalFormula("ceil(1.1)", {})).toBe(2);
    expect(safeEvalFormula("round(1.5)", {})).toBe(2);
    expect(safeEvalFormula("sin(0)", {})).toBe(0);
    expect(safeEvalFormula("cos(0)", {})).toBe(1);
    expect(safeEvalFormula("tan(0)", {})).toBe(0);
  });

  it("knows the constants pi and e", () => {
    expect(safeEvalFormula("pi", {})).toBeCloseTo(Math.PI);
    expect(safeEvalFormula("e", {})).toBeCloseTo(Math.E);
    expect(safeEvalFormula("2 * pi", {})).toBeCloseTo(2 * Math.PI);
    expect(safeEvalFormula("log(10)", {})).toBeCloseTo(1);
  });

  it("allows unary minus inside calls", () => {
    expect(safeEvalFormula("exp(-1)", {})).toBeCloseTo(Math.exp(-1));
    expect(safeEvalFormula("exp(-t / tau)", { t: 1, tau: 2 })).toBeCloseTo(Math.exp(-0.5));
    expect(safeEvalFormula("abs(-2) + sqrt(-(-4))", {})).toBe(4);
  });
});

describe("evalFormulaDetail", () => {
  it("explains why a formula failed", () => {
    expect(evalFormulaDetail("foo + 1", {})).toEqual({ value: null, error: "Unknown name: foo" });
    expect(evalFormulaDetail("bar(1)", {})).toEqual({ value: null, error: "Unknown function: bar" });
    expect(evalFormulaDetail("1/0", {})).toEqual({ value: null, error: "Division by zero" });
  });

  it("returns the value with no error for a valid equation", () => {
    const detail = evalFormulaDetail("R(t) = R0 * exp(-t / tau)", { R0: 1, t: 1, tau: 1 });
    expect(detail.error).toBeNull();
    expect(detail.value).toBeCloseTo(0.3679, 4);
  });
});

describe("lesson formula", () => {
  it("gives 0.3679 for R0=1, t=1, tau=1", () => {
    const value = safeEvalFormula("R(t) = R0 * exp(-t / tau)", { R0: 1, t: 1, tau: 1 });
    expect(value).not.toBeNull();
    expect(Number(value?.toFixed(4))).toBe(0.3679);
  });
});

describe("evalCalcExpr", () => {
  it("formats whole numbers without float noise", () => {
    expect(evalCalcExpr("2 ^ 10")).toBe("1024");
    expect(evalCalcExpr("  6 * 7  ")).toBe("42");
    expect(evalCalcExpr("log10(1000)")).toBe("3");
    expect(evalCalcExpr("-(2 + 3)")).toBe("-5");
  });

  it("rounds tiny floating point noise", () => {
    expect(evalCalcExpr("0.1 + 0.2")).toBe("0.3");
    expect(evalCalcExpr("0.1 * 0.2")).toBe("0.02");
    expect(evalCalcExpr("1.1 - 1")).toBe("0.1");
    expect(evalCalcExpr("0.3 - 0.1")).toBe("0.2");
  });

  it("keeps sensible precision for irrational results", () => {
    expect(evalCalcExpr("1 / 3")).toBe("0.333333333333");
    expect(evalCalcExpr("sqrt(2)")).toBe("1.41421356237");
  });

  it("returns null for invalid expressions", () => {
    expect(evalCalcExpr("1/0")).toBeNull();
    expect(evalCalcExpr("2 +")).toBeNull();
    expect(evalCalcExpr("")).toBeNull();
    expect(evalCalcExpr("sqrt(-1)")).toBeNull();
  });
});

describe("checkFaded", () => {
  const mcq: FadedCheck = {
    type: "mcq",
    options: ["Rereading", "Retrieval practice", "Highlighting"],
    answer: 1,
  };

  it("accepts the right mcq index as string or number", () => {
    expect(checkFaded(mcq, "1").ok).toBe(true);
    expect(checkFaded(mcq, 1).ok).toBe(true);
    expect(checkFaded(mcq, " 1 ").ok).toBe(true);
  });

  it("rejects wrong, out-of-range and malformed mcq input", () => {
    expect(checkFaded(mcq, "0").ok).toBe(false);
    expect(checkFaded(mcq, "2").ok).toBe(false);
    expect(checkFaded(mcq, "3").ok).toBe(false);
    expect(checkFaded(mcq, "-1").ok).toBe(false);
    expect(checkFaded(mcq, "1.5").ok).toBe(false);
    expect(checkFaded(mcq, "retrieval").ok).toBe(false);
    expect(checkFaded(mcq, "").ok).toBe(false);
  });

  it("explains the mcq answer", () => {
    expect(checkFaded(mcq, "1").detail).toContain("option 2");
    expect(checkFaded(mcq, "0").detail).toContain("option 2");
  });

  it("matches an exact number", () => {
    const exact: FadedCheck = { type: "number", value: 42 };
    expect(checkFaded(exact, "42").ok).toBe(true);
    expect(checkFaded(exact, 42).ok).toBe(true);
    expect(checkFaded(exact, "42.0001").ok).toBe(false);
    expect(checkFaded(exact, "-42").ok).toBe(false);
  });

  it("matches a number within tolerance", () => {
    const close: FadedCheck = { type: "number", value: 9.81, tolerance: 0.05 };
    expect(checkFaded(close, "9.81").ok).toBe(true);
    expect(checkFaded(close, "9.85").ok).toBe(true);
    expect(checkFaded(close, "9.77").ok).toBe(true);
    expect(checkFaded(close, "9.9").ok).toBe(false);
    expect(checkFaded(close, "9.7").ok).toBe(false);
  });

  it("rejects empty and non-numeric number input", () => {
    const exact: FadedCheck = { type: "number", value: 5 };
    expect(checkFaded(exact, "").ok).toBe(false);
    expect(checkFaded(exact, "   ").ok).toBe(false);
    expect(checkFaded(exact, "five").ok).toBe(false);
    expect(checkFaded(exact, "5 apples").ok).toBe(false);
    expect(checkFaded(exact, Number.NaN).ok).toBe(false);
    expect(checkFaded(exact, "").detail).toContain("number");
  });

  it("normalizes short text before matching", () => {
    const text: FadedCheck = {
      type: "short-text",
      accept: ["Retrieval practice", "Active recall"],
    };
    expect(checkFaded(text, "retrieval practice").ok).toBe(true);
    expect(checkFaded(text, "  RETRIEVAL   PRACTICE  ").ok).toBe(true);
    expect(checkFaded(text, "Active\nrecall").ok).toBe(true);
    expect(checkFaded(text, "rereading").ok).toBe(false);
    expect(checkFaded(text, "retrieval").ok).toBe(false);
    expect(checkFaded(text, "").ok).toBe(false);
    expect(checkFaded(text, "   ").ok).toBe(false);
  });

  it("always returns a detail message", () => {
    const checks: FadedCheck[] = [
      mcq,
      { type: "number", value: 1 },
      { type: "short-text", accept: ["yes"] },
    ];
    for (const check of checks) {
      expect(checkFaded(check, "nope").detail.length).toBeGreaterThan(0);
    }
  });
});

describe("a formula written as an equation", () => {
  it("evaluates the right-hand side and still evaluates a bare expression", () => {
    expect(safeEvalFormula("2 + 3 * 4", {})).toBe(14);
    expect(safeEvalFormula("speed = distance / time", { distance: 120, time: 4 })).toBe(30);
    expect(safeEvalFormula("R(t) = 7", {})).toBe(7);
    expect(safeEvalFormula("y = x * 2", { x: 3 })).toBe(6);
    expect(safeEvalFormula("x = 5", { x: 99 })).toBe(5);
  });
});

describe("FormulaExplorer", () => {
  it("shows an em dash and a short reason when the formula cannot be evaluated", () => {
    const html = renderToStaticMarkup(createElement(FormulaExplorer, { formula: "foo + 1", params: [] }));
    expect(html).toContain("—");
    expect(html).toContain('data-testid="formula-error"');
    expect(html).toContain("Unknown name: foo");
  });
});
