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



  it("W3-4 shows an em dash and a short reason under it when the formula cannot be evaluated", () => {
    const html = renderExplorer("foo + 1");
    expect(html).toContain("—");
    expect(html).toContain('data-testid="formula-error"');
    expect(html).toContain("Unknown name: foo");
  });

});
