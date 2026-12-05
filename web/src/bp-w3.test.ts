import { createElement } from "react";
import { renderToStaticMarkup } from "react-dom/server";
import { describe, expect, it } from "vitest";
import { safeEvalFormula } from "./checks";
import { FormulaExplorer } from "./components/FormulaExplorer";

const TEMPLATE_FORMULA = "R(t) = R0 * exp(-t / tau)";

function renderExplorer(formula: string): string {
  return renderToStaticMarkup(createElement(FormulaExplorer, { formula, params: [] }));
}

describe("W3 formula explorer", () => {
  it("W3-1 evaluates the right-hand side of LHS = expression and still evaluates a bare expression", () => {
    expect(safeEvalFormula("2 + 3 * 4", {})).toBe(14);
    expect(safeEvalFormula("speed = distance / time", { distance: 120, time: 4 })).toBe(30);
    expect(safeEvalFormula("R(t) = 7", {})).toBe(7);
    expect(safeEvalFormula("y = x * 2", { x: 3 })).toBe(6);
    expect(safeEvalFormula("x = 5", { x: 99 })).toBe(5);
  });

  it("W3-2 supports the listed functions, the constants pi and e, and unary minus inside calls", () => {
    expect(safeEvalFormula("exp(0)", {})).toBe(1);
    expect(safeEvalFormula("exp(1)", {})).toBeCloseTo(Math.E);
    expect(safeEvalFormula("log(10)", {})).toBeCloseTo(1);
    expect(safeEvalFormula("log(100)", {})).toBeCloseTo(2);
    expect(safeEvalFormula("ln(e)", {})).toBeCloseTo(1);
    expect(safeEvalFormula("log10(1000)", {})).toBeCloseTo(3);
    expect(safeEvalFormula("log2(8)", {})).toBeCloseTo(3);
    expect(safeEvalFormula("sqrt(9)", {})).toBeCloseTo(3);
    expect(safeEvalFormula("abs(-2)", {})).toBe(2);
    expect(safeEvalFormula("min(3, 1, 2)", {})).toBe(1);
    expect(safeEvalFormula("max(3, 1, 2)", {})).toBe(3);
    expect(safeEvalFormula("pow(2, 10)", {})).toBe(1024);
    expect(safeEvalFormula("floor(2.7)", {})).toBe(2);
    expect(safeEvalFormula("ceil(2.1)", {})).toBe(3);
    expect(safeEvalFormula("round(2.6)", {})).toBe(3);
    expect(safeEvalFormula("sin(0)", {})).toBe(0);
    expect(safeEvalFormula("cos(0)", {})).toBe(1);
    expect(safeEvalFormula("tan(0)", {})).toBe(0);
    expect(safeEvalFormula("pi", {})).toBeCloseTo(Math.PI);
    expect(safeEvalFormula("e", {})).toBeCloseTo(Math.E);
    expect(safeEvalFormula("exp(-t / tau)", { t: 1, tau: 2 })).toBeCloseTo(Math.exp(-0.5));
  });

  it("W3-3 still refuses eval, Function and other injected code", () => {
    expect(safeEvalFormula("eval('2 + 2')", {})).toBeNull();
    expect(safeEvalFormula("Function('return 2')()", {})).toBeNull();
    expect(safeEvalFormula("constructor", {})).toBeNull();
    expect(safeEvalFormula("globalThis", {})).toBeNull();
    expect(safeEvalFormula("Math.sqrt(4)", {})).toBeNull();
  });

  it("W3-4 shows an em dash and a short reason under it when the formula cannot be evaluated", () => {
    const html = renderExplorer("foo + 1");
    expect(html).toContain("—");
    expect(html).toContain('data-testid="formula-error"');
    expect(html).toContain("Unknown name: foo");
  });

  it("W3-5 evaluates the starter formula to 0.3679 with R0=1, t=1, tau=1", () => {
    const value = safeEvalFormula(TEMPLATE_FORMULA, { R0: 1, t: 1, tau: 1 });
    expect(value).not.toBeNull();
    expect((value as number).toFixed(4)).toBe("0.3679");
  });
});
