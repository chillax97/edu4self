import type { FadedCheck } from "./types";

const MAX_EXPRESSION_LENGTH = 4096;

function isDigit(ch: string): boolean {
  return ch.length === 1 && ch >= "0" && ch <= "9";
}

function isLetter(ch: string): boolean {
  return ch.length === 1 && ((ch >= "a" && ch <= "z") || (ch >= "A" && ch <= "Z"));
}

export interface FormulaResult {
  value: number | null;
  error: string | null;
}

class FormulaParser {
  private index = 0;
  private failed = false;
  private error: string | null = null;
  private readonly text: string;
  private readonly vars: Record<string, number>;

  constructor(text: string, vars: Record<string, number>) {
    this.text = text;
    this.vars = vars;
  }

  parse(): FormulaResult {
    const value = this.expression();
    if (value === null || this.failed) {
      return { value: null, error: this.error ?? "Syntax error" };
    }
    this.skipSpace();
    if (this.index !== this.text.length) {
      return { value: null, error: "Unexpected input" };
    }
    if (!Number.isFinite(value)) {
      return { value: null, error: "Result is not a finite number" };
    }
    return { value, error: null };
  }

  private fail(reason = "Syntax error"): null {
    this.failed = true;
    if (this.error === null) this.error = reason;
    return null;
  }

  private at(offset = 0): string {
    return this.text[this.index + offset] ?? "";
  }

  private skipSpace(): void {
    for (;;) {
      const ch = this.at();
      if (ch === " " || ch === "\t" || ch === "\n" || ch === "\r") {
        this.index += 1;
      } else {
        return;
      }
    }
  }

  private peek(): string {
    this.skipSpace();
    return this.at();
  }

  private expression(): number | null {
    let left = this.term();
    if (left === null) return null;
    for (;;) {
      const op = this.peek();
      if (op !== "+" && op !== "-") return left;
      this.index += 1;
      const right = this.term();
      if (right === null) return this.fail();
      left = op === "+" ? left + right : left - right;
    }
  }

  private term(): number | null {
    let left = this.unary();
    if (left === null) return null;
    for (;;) {
      const op = this.peek();
      if (op !== "*" && op !== "/") return left;
      this.index += 1;
      const right = this.unary();
      if (right === null) return this.fail();
      if (op === "/" && right === 0) return this.fail("Division by zero");
      left = op === "*" ? left * right : left / right;
    }
  }

  private unary(): number | null {
    const ch = this.peek();
    if (ch !== "+" && ch !== "-") return this.power();
    this.index += 1;
    const value = this.unary();
    if (value === null) return null;
    return ch === "-" ? -value : value;
  }

  private power(): number | null {
    const base = this.primary();
    if (base === null) return null;
    if (this.peek() !== "^") return base;
    this.index += 1;
    const exponent = this.unary();
    if (exponent === null) return null;
    const value = Math.pow(base, exponent);
    return Number.isFinite(value) ? value : this.fail();
  }

  private primary(): number | null {
    const ch = this.peek();
    if (ch === "(") {
      this.index += 1;
      const value = this.expression();
      if (value === null) return null;
      if (this.peek() !== ")") return this.fail();
      this.index += 1;
      return value;
    }
    if (isDigit(ch)) return this.number();
    if (ch === "." && isDigit(this.at(1))) return this.number();
    if (isLetter(ch) || ch === "_") return this.identifier();
    return this.fail();
  }

  private number(): number | null {
    this.skipSpace();
    const start = this.index;
    let seenDigit = false;
    while (isDigit(this.at())) {
      this.index += 1;
      seenDigit = true;
    }
    if (this.at() === ".") {
      this.index += 1;
      while (isDigit(this.at())) {
        this.index += 1;
        seenDigit = true;
      }
    }
    if (!seenDigit) return this.fail();
    if (this.at() === "e" || this.at() === "E") {
      const save = this.index;
      this.index += 1;
      if (this.at() === "+" || this.at() === "-") this.index += 1;
      if (!isDigit(this.at())) {
        this.index = save;
      } else {
        while (isDigit(this.at())) this.index += 1;
      }
    }
    const value = Number(this.text.slice(start, this.index));
    return Number.isFinite(value) ? value : this.fail("Number is out of range");
  }

  private identifier(): number | null {
    const start = this.index;
    while (isLetter(this.at()) || isDigit(this.at()) || this.at() === "_") this.index += 1;
    const name = this.text.slice(start, this.index);
    if (this.peek() === "(") {
      this.index += 1;
      return this.call(name);
    }
    const value = this.vars[name];
    if (typeof value === "number" && Number.isFinite(value)) return value;
    if (name === "pi") return Math.PI;
    if (name === "e") return Math.E;
    return this.fail(`Unknown name: ${name}`);
  }

  private call(name: string): number | null {
    const args: number[] = [];
    if (this.peek() === ")") {
      this.index += 1;
      return this.apply(name, args);
    }
    for (;;) {
      const value = this.expression();
      if (value === null) return null;
      args.push(value);
      const ch = this.peek();
      if (ch === ",") {
        this.index += 1;
        continue;
      }
      if (ch === ")") {
        this.index += 1;
        return this.apply(name, args);
      }
      return this.fail();
    }
  }

  private apply(name: string, args: number[]): number | null {
    const one = (fn: (value: number) => number): number | null => {
      if (args.length !== 1) return this.fail(`Wrong number of arguments: ${name}`);
      const arg = args[0];
      if (arg === undefined) return this.fail(`Wrong number of arguments: ${name}`);
      const value = fn(arg);
      return Number.isFinite(value) ? value : this.fail("Result is not a finite number");
    };
    switch (name) {
      case "exp":
        return one(Math.exp);
      case "log":
        return one(Math.log10);
      case "ln":
        return one(Math.log);
      case "log2":
        return one(Math.log2);
      case "log10":
        return one(Math.log10);
      case "sqrt":
        return one(Math.sqrt);
      case "abs":
        return one(Math.abs);
      case "round":
        return one(Math.round);
      case "floor":
        return one(Math.floor);
      case "ceil":
        return one(Math.ceil);
      case "sin":
        return one(Math.sin);
      case "cos":
        return one(Math.cos);
      case "tan":
        return one(Math.tan);
      case "pow": {
        if (args.length !== 2) return this.fail(`Wrong number of arguments: ${name}`);
        const base = args[0];
        const exponent = args[1];
        if (base === undefined || exponent === undefined) return this.fail(`Wrong number of arguments: ${name}`);
        const value = Math.pow(base, exponent);
        return Number.isFinite(value) ? value : this.fail("Result is not a finite number");
      }
      case "min": {
        if (args.length === 0) return this.fail(`Wrong number of arguments: ${name}`);
        const value = Math.min(...args);
        return Number.isFinite(value) ? value : this.fail("Result is not a finite number");
      }
      case "max": {
        if (args.length === 0) return this.fail(`Wrong number of arguments: ${name}`);
        const value = Math.max(...args);
        return Number.isFinite(value) ? value : this.fail("Result is not a finite number");
      }
      default:
        return this.fail(`Unknown function: ${name}`);
    }
  }
}

function rightHandSide(expr: string): string {
  const index = expr.indexOf("=");
  if (index === -1) return expr;
  return expr.slice(index + 1).trim();
}

export function evalFormulaDetail(expr: string, vars: Record<string, number>): FormulaResult {
  if (expr.length > MAX_EXPRESSION_LENGTH) return { value: null, error: "Formula is too long" };
  const body = rightHandSide(expr);
  if (body.trim().length === 0) return { value: null, error: "Missing expression" };
  return new FormulaParser(body, vars).parse();
}

export function safeEvalFormula(expr: string, vars: Record<string, number>): number | null {
  return evalFormulaDetail(expr, vars).value;
}

function parseNumeric(raw: string): number | null {
  const text = raw.trim();
  if (text.length === 0) return null;
  const value = Number(text);
  return Number.isFinite(value) ? value : null;
}

function normalizeText(value: string): string {
  return value.toLowerCase().replace(/\s+/g, " ").trim();
}

function formatNumber(value: number): string {
  return String(Number(value.toPrecision(12)));
}

export function checkFaded(
  check: FadedCheck,
  rawInput: string | number,
): { ok: boolean; detail: string } {
  switch (check.type) {
    case "mcq": {
      const index = typeof rawInput === "number" ? rawInput : parseNumeric(rawInput);
      if (index === null || !Number.isInteger(index) || index < 0 || index >= check.options.length) {
        return { ok: false, detail: "Choose one of the options." };
      }
      const ok = index === check.answer;
      return {
        ok,
        detail: ok
          ? `Correct — option ${check.answer + 1}.`
          : `Not yet — the answer is option ${check.answer + 1}.`,
      };
    }
    case "number": {
      const got = typeof rawInput === "number" ? rawInput : parseNumeric(rawInput);
      if (got === null || !Number.isFinite(got)) {
        return { ok: false, detail: "Enter a number." };
      }
      const tolerance = Math.abs(check.tolerance ?? 0);
      const ok = Math.abs(got - check.value) <= tolerance;
      const expected =
        tolerance > 0
          ? `${formatNumber(check.value)} ± ${formatNumber(tolerance)}`
          : formatNumber(check.value);
      return {
        ok,
        detail: ok
          ? `Correct — ${formatNumber(got)}.`
          : `Not yet — expected ${expected}, got ${formatNumber(got)}.`,
      };
    }
    case "short-text": {
      const answer = normalizeText(String(rawInput));
      const ok = answer.length > 0 && check.accept.some((item) => normalizeText(item) === answer);
      return {
        ok,
        detail: ok ? "Correct." : `Not yet — try: ${check.accept[0] ?? ""}`,
      };
    }
    default: {
      const exhaustive: never = check;
      return { ok: false, detail: `Unknown check: ${String(exhaustive)}` };
    }
  }
}

export function evalCalcExpr(expr: string): string | null {
  const value = safeEvalFormula(expr, {});
  if (value === null) return null;
  return formatNumber(value);
}
