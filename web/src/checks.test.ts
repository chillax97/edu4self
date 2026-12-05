import { describe, expect, it } from "vitest";
import { checkFaded, evalCalcExpr, evalFormulaDetail, safeEvalFormula } from "./checks";
import {
  LAYER_GAP,
  NODE_GAP,
  NODE_HEIGHT,
  NODE_WIDTH,
  PADDING,
  layoutSkillDag,
  resolveSkillAction,
} from "./layoutGraph";
import type { DagLayout, DagNode } from "./layoutGraph";
import type {
  FadedCheck,
  GraphData,
  GraphSkill,
  QueueTask,
  SkillProgress,
  TaskStatus,
} from "./types";

function progress(overrides: Partial<SkillProgress> = {}): SkillProgress {
  return {
    name: "Skill",
    region: "A",
    level: 0,
    estimate: 0,
    p_learned: 0,
    stability_days: 0,
    met: 0,
    missed: 0,
    first_met: null,
    last_met: null,
    last_tried: null,
    due: null,
    skipped: false,
    ...overrides,
  };
}

function skill(id: string, requires: string[] = [], retired = false): GraphSkill {
  return { id, name: `Skill ${id}`, can: `Can ${id}`, region: "A", requires, retired };
}

function graph(skills: GraphSkill[]): GraphData {
  const map: Record<string, GraphSkill> = {};
  for (const item of skills) map[item.id] = item;
  return { regions: [{ code: "A", name: "Region A" }], skills: map };
}

function node(layout: DagLayout, id: string): DagNode {
  const found = layout.nodes.find((item) => item.id === id);
  if (found === undefined) throw new Error(`missing node ${id}`);
  return found;
}

function task(id: string, status: TaskStatus, title = `Task ${id}`): QueueTask {
  return { id, kind: "lesson", status, title };
}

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

describe("layoutSkillDag", () => {
  const today = "2026-11-29";

  it("lays out a small three-skill tree top to bottom", () => {
    const g = graph([skill("root"), skill("a", ["root"]), skill("b", ["root"])]);
    const layout = layoutSkillDag(g, { root: progress({ level: 2 }) }, new Set(), today);

    expect(layout.nodes).toHaveLength(3);
    expect(layout.edges).toHaveLength(2);
    expect(layout.width).toBe(NODE_WIDTH * 2 + NODE_GAP + PADDING * 2);
    expect(layout.height).toBe(NODE_HEIGHT * 2 + LAYER_GAP + PADDING * 2);

    expect(node(layout, "root").layer).toBe(0);
    expect(node(layout, "a").layer).toBe(1);
    expect(node(layout, "b").layer).toBe(1);
    expect(node(layout, "root").state).toBe("done");
    expect(node(layout, "a").state).toBe("ready");
    expect(node(layout, "b").state).toBe("ready");
    expect(node(layout, "root").skill.can).toBe("Can root");
    expect(node(layout, "root").progress?.level).toBe(2);
    expect(node(layout, "a").progress).toBeNull();
  });

  it("centers layers horizontally and spaces layers vertically", () => {
    const g = graph([skill("root"), skill("a", ["root"]), skill("b", ["root"])]);
    const layout = layoutSkillDag(g, {}, new Set(), today);

    const root = node(layout, "root");
    const a = node(layout, "a");
    const b = node(layout, "b");
    expect(root.x).toBe((layout.width - NODE_WIDTH) / 2);
    expect(root.y).toBe(PADDING);
    expect(a.x).toBe(PADDING);
    expect(b.x).toBe(PADDING + NODE_WIDTH + NODE_GAP);
    expect(a.y).toBe(PADDING + NODE_HEIGHT + LAYER_GAP);
    expect(b.y).toBe(a.y);
  });

  it("draws active bezier edges from a satisfied prerequisite", () => {
    const g = graph([skill("root"), skill("a", ["root"])]);
    const layout = layoutSkillDag(g, { root: progress({ level: 2 }) }, new Set(), today);
    const edge = layout.edges[0];
    expect(edge?.from).toBe("root");
    expect(edge?.to).toBe("a");
    expect(edge?.active).toBe(true);
    expect(edge?.path).toMatch(/^M .+ .+ C .+ .+, .+ .+, .+ .+$/);
    expect(edge?.path.startsWith(`M ${node(layout, "root").x + NODE_WIDTH / 2} `)).toBe(true);
  });

  it("marks an unsatisfied prerequisite edge inactive", () => {
    const g = graph([skill("root"), skill("a", ["root"])]);
    const layout = layoutSkillDag(g, {}, new Set(), today);
    expect(layout.edges[0]?.active).toBe(false);
  });

  it("marks skills due from recallDueIds or a past due date", () => {
    const g = graph([skill("root"), skill("a", ["root"]), skill("b", ["root"])]);
    const dueBySet = layoutSkillDag(g, {}, new Set(["root"]), today);
    expect(node(dueBySet, "root").state).toBe("due");
    expect(node(dueBySet, "a").state).toBe("ready");

    const dueByDate = layoutSkillDag(g, { root: progress({ level: 2, due: "2026-11-01" }) }, new Set(), today);
    expect(node(dueByDate, "root").state).toBe("due");

    const dueToday = layoutSkillDag(g, { root: progress({ due: today }) }, new Set(), today);
    expect(node(dueToday, "root").state).toBe("due");
  });

  it("does not mark a future due date", () => {
    const g = graph([skill("root"), skill("a", ["root"])]);
    const layout = layoutSkillDag(
      g,
      { root: progress({ level: 2, due: "2026-12-05" }) },
      new Set(),
      today,
    );
    expect(node(layout, "root").state).toBe("done");
  });

  it("treats skipped or level 2+ skills as done", () => {
    const g = graph([skill("root"), skill("a", ["root"])]);
    const skipped = layoutSkillDag(g, { root: progress({ skipped: true }) }, new Set(), today);
    expect(node(skipped, "root").state).toBe("done");
    expect(node(skipped, "a").state).toBe("ready");

    const leveled = layoutSkillDag(g, { root: progress({ level: 3 }) }, new Set(), today);
    expect(node(leveled, "root").state).toBe("done");
  });

  it("locks skills whose prerequisites are not satisfied", () => {
    const g = graph([skill("root"), skill("a", ["root"]), skill("deep", ["a"])]);
    const layout = layoutSkillDag(g, {}, new Set(), today);
    expect(node(layout, "root").state).toBe("ready");
    expect(node(layout, "a").state).toBe("locked");
    expect(node(layout, "deep").state).toBe("locked");
    expect(node(layout, "deep").layer).toBe(2);
  });

  it("moves a skill from locked to ready as its prerequisite is done", () => {
    const g = graph([skill("root"), skill("a", ["root"])]);
    const locked = layoutSkillDag(g, { root: progress({ level: 1 }) }, new Set(), today);
    expect(node(locked, "a").state).toBe("locked");
    const ready = layoutSkillDag(g, { root: progress({ level: 2 }) }, new Set(), today);
    expect(node(ready, "a").state).toBe("ready");
  });

  it("ignores retired skills and retired prerequisites", () => {
    const g = graph([skill("old", [], true), skill("a", ["old"])]);
    const layout = layoutSkillDag(g, {}, new Set(), today);
    expect(layout.nodes).toHaveLength(1);
    expect(layout.nodes[0]?.id).toBe("a");
    expect(layout.nodes[0]?.layer).toBe(0);
    expect(layout.nodes[0]?.state).toBe("ready");
    expect(layout.edges).toHaveLength(0);
  });

  it("ignores prerequisites missing from the graph", () => {
    const g = graph([skill("a", ["ghost"])]);
    const layout = layoutSkillDag(g, {}, new Set(), today);
    expect(node(layout, "a").layer).toBe(0);
    expect(node(layout, "a").state).toBe("ready");
    expect(layout.edges).toHaveLength(0);
  });

  it("handles an empty graph", () => {
    expect(layoutSkillDag({ regions: [], skills: {} }, {}, new Set(), today)).toEqual({
      width: 0,
      height: 0,
      nodes: [],
      edges: [],
    });
  });

  it("survives a two-skill cycle", () => {
    const g = graph([skill("a", ["b"]), skill("b", ["a"])]);
    const layout = layoutSkillDag(g, { a: progress({ level: 2 }) }, new Set(), today);
    expect(layout.nodes).toHaveLength(2);
    expect(layout.edges).toHaveLength(2);
    expect(Number.isInteger(node(layout, "a").layer)).toBe(true);
    expect(Number.isInteger(node(layout, "b").layer)).toBe(true);
    expect(node(layout, "a").layer).not.toBe(node(layout, "b").layer);
    expect(node(layout, "a").state).toBe("done");
    expect(node(layout, "b").state).toBe("ready");
  });

  it("survives a three-skill cycle", () => {
    const g = graph([skill("a", ["c"]), skill("b", ["a"]), skill("c", ["b"])]);
    const layout = layoutSkillDag(g, {}, new Set(), today);
    expect(layout.nodes).toHaveLength(3);
    expect(layout.edges).toHaveLength(3);
    for (const item of layout.nodes) {
      expect(item.layer).toBeGreaterThanOrEqual(0);
      expect(item.layer).toBeLessThan(3);
    }
  });

  it("ignores a self prerequisite", () => {
    const g = graph([skill("self", ["self"])]);
    const layout = layoutSkillDag(g, {}, new Set(), today);
    expect(layout.nodes).toHaveLength(1);
    expect(layout.nodes[0]?.layer).toBe(0);
    expect(layout.edges).toHaveLength(0);
  });

  it("lays out an eighteen-skill three-region graph", () => {
    const codes = ["a", "b", "c"];
    const skills: GraphSkill[] = [];
    for (const code of codes) {
      for (let index = 0; index < 6; index += 1) {
        const id = `${code}-${index}`;
        const requires = index === 0 ? [] : [`${code}-${index - 1}`];
        skills.push(skill(id, requires));
      }
    }
    const map: Record<string, GraphSkill> = {};
    for (const item of skills) map[item.id] = item;
    const g: GraphData = {
      regions: codes.map((code) => ({ code, name: `Region ${code}` })),
      skills: map,
    };
    const progressMap: Record<string, SkillProgress> = {};
    for (let index = 0; index < 3; index += 1) {
      progressMap[`a-${index}`] = progress({ level: 2 });
    }

    const layout = layoutSkillDag(g, progressMap, new Set(), today);
    expect(layout.nodes).toHaveLength(18);
    expect(layout.edges).toHaveLength(15);
    expect(layout.width).toBe(NODE_WIDTH * 3 + NODE_GAP * 2 + PADDING * 2);
    expect(layout.height).toBe(NODE_HEIGHT * 6 + LAYER_GAP * 5 + PADDING * 2);

    const states = { done: 0, covered: 0, due: 0, ready: 0, locked: 0 };
    for (const item of layout.nodes) {
      states[item.state] += 1;
      expect(item.x).toBeGreaterThanOrEqual(0);
      expect(item.y).toBeGreaterThanOrEqual(0);
      expect(item.x + item.width).toBeLessThanOrEqual(layout.width);
      expect(item.y + item.height).toBeLessThanOrEqual(layout.height);
    }
    expect(states.done).toBe(3);
    expect(states.covered).toBe(0);
    expect(states.ready).toBe(3);
    expect(states.locked).toBe(12);
    expect(states.due).toBe(0);
    expect(node(layout, "a-0").layer).toBe(0);
    expect(node(layout, "a-5").layer).toBe(5);
    expect(node(layout, "b-5").layer).toBe(5);
    expect(node(layout, "c-5").layer).toBe(5);
  });
});

describe("layoutSkillDag covered state", () => {
  const today = "2026-11-29";

  it("marks covered skills and satisfies their direct dependents", () => {
    const g = graph([skill("root"), skill("a", ["root"]), skill("b", ["a"])]);
    const layout = layoutSkillDag(g, {}, new Set(), today, new Set(["root"]));

    expect(node(layout, "root").state).toBe("covered");
    expect(node(layout, "a").state).toBe("ready");
    expect(node(layout, "b").state).toBe("locked");
    expect(layout.edges[0]?.active).toBe(true);
    expect(layout.edges[1]?.active).toBe(false);
  });

  it("keeps a covered chain satisfied downstream", () => {
    const g = graph([skill("root"), skill("a", ["root"]), skill("b", ["a"])]);
    const layout = layoutSkillDag(g, {}, new Set(), today, new Set(["root", "a"]));

    expect(node(layout, "root").state).toBe("covered");
    expect(node(layout, "a").state).toBe("covered");
    expect(node(layout, "b").state).toBe("ready");
    expect(layout.edges[1]?.active).toBe(true);
  });

  it("gives due and done precedence over covered", () => {
    const g = graph([skill("root"), skill("a", ["root"])]);
    const due = layoutSkillDag(g, {}, new Set(["root"]), today, new Set(["root"]));
    expect(node(due, "root").state).toBe("due");

    const done = layoutSkillDag(
      g,
      { root: progress({ level: 2 }) },
      new Set(),
      today,
      new Set(["root"]),
    );
    expect(node(done, "root").state).toBe("done");
  });

  it("defaults to an empty covered set", () => {
    const g = graph([skill("root"), skill("a", ["root"])]);
    const layout = layoutSkillDag(g, {}, new Set(), today);
    expect(node(layout, "root").state).toBe("ready");
    expect(node(layout, "a").state).toBe("locked");
  });
});

describe("resolveSkillAction", () => {
  const g = graph([skill("root"), skill("a", ["root"]), skill("x", ["ghost", "root"])]);

  it("opens a linked todo task", () => {
    const queue = [task("t1", "todo", "Read the shapes lesson")];
    expect(
      resolveSkillAction({
        skill: skill("a"),
        state: "ready",
        linkedTaskIds: ["t1"],
        queue,
        graph: g,
      }),
    ).toEqual({
      kind: "open-task",
      taskId: "t1",
      taskTitle: "Read the shapes lesson",
      taskStatus: "todo",
      verb: "Open",
    });
  });

  it("asks to verify cold when covered with a linked done task", () => {
    const queue = [task("t1", "done", "Cold checkpoint")];
    expect(
      resolveSkillAction({
        skill: skill("a"),
        state: "covered",
        linkedTaskIds: ["t1"],
        queue,
        graph: g,
      }),
    ).toEqual({
      kind: "open-task",
      taskId: "t1",
      taskTitle: "Cold checkpoint",
      taskStatus: "done",
      verb: "Check from memory",
    });
  });

  it("asks to review a done skill with a linked done task", () => {
    const queue = [task("t1", "done", "Probe 0001")];
    expect(
      resolveSkillAction({
        skill: skill("a"),
        state: "done",
        linkedTaskIds: ["t1"],
        queue,
        graph: g,
      }),
    ).toEqual({
      kind: "open-task",
      taskId: "t1",
      taskTitle: "Probe 0001",
      taskStatus: "done",
      verb: "Review",
    });
  });

  it("never falls back to an unrelated todo task", () => {
    const queue = [task("other", "todo", "Unrelated task")];
    expect(
      resolveSkillAction({
        skill: skill("a"),
        state: "ready",
        linkedTaskIds: [],
        queue,
        graph: g,
      }),
    ).toEqual({ kind: "write-unit", skillId: "a", skillName: "Skill a" });

    expect(
      resolveSkillAction({
        skill: skill("a"),
        state: "ready",
        linkedTaskIds: ["missing"],
        queue,
        graph: g,
      }),
    ).toEqual({ kind: "write-unit", skillId: "a", skillName: "Skill a" });
  });

  it("names blockers when locked with no linked todo or done task", () => {
    const queue = [task("other", "todo", "Unrelated task")];
    expect(
      resolveSkillAction({
        skill: skill("x", ["ghost", "root"]),
        state: "locked",
        linkedTaskIds: [],
        queue,
        graph: g,
      }),
    ).toEqual({ kind: "locked", blockers: ["ghost", "Skill root"] });
  });

  it("opens a linked todo task even when locked", () => {
    const queue = [task("t1", "todo", "Unlock the gate")];
    expect(
      resolveSkillAction({
        skill: skill("x", ["root"]),
        state: "locked",
        linkedTaskIds: ["t1"],
        queue,
        graph: g,
      }),
    ).toEqual({
      kind: "open-task",
      taskId: "t1",
      taskTitle: "Unlock the gate",
      taskStatus: "todo",
      verb: "Open",
    });
  });

  it("prefers a linked todo over a linked done task", () => {
    const queue = [task("done-task", "done", "Finished"), task("todo-task", "todo", "Next")];
    expect(
      resolveSkillAction({
        skill: skill("a"),
        state: "covered",
        linkedTaskIds: ["done-task", "todo-task"],
        queue,
        graph: g,
      }),
    ).toEqual({
      kind: "open-task",
      taskId: "todo-task",
      taskTitle: "Next",
      taskStatus: "todo",
      verb: "Open",
    });
  });
});
