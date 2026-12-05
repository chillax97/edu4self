import { renderToString } from "katex";
import { useEffect, useMemo, useState } from "react";
import type { ReactElement } from "react";
import { evalFormulaDetail } from "../checks";
import type { FormulaParam } from "../types";

export interface FormulaExplorerProps {
  formula: string;
  params: FormulaParam[];
  unit?: string;
  caption?: string;
}

function seedValues(params: FormulaParam[]): Record<string, number> {
  const values: Record<string, number> = {};
  for (const param of params) values[param.name] = param.value;
  return values;
}

function formatResult(value: number | null): string {
  if (value === null || !Number.isFinite(value)) return "—";
  const size = Math.abs(value);
  if (size !== 0 && (size >= 1e7 || size < 1e-4)) return value.toExponential(3);
  return String(Number(value.toPrecision(6)));
}

function signatureOf(params: FormulaParam[]): string {
  return params
    .map((param) => `${param.name}:${param.min}:${param.max}:${param.step}:${param.value}`)
    .join("|");
}

export function FormulaExplorer({ formula, params, unit, caption }: FormulaExplorerProps): ReactElement {
  const [values, setValues] = useState<Record<string, number>>(() => seedValues(params));
  const signature = signatureOf(params);

  useEffect(() => {
    setValues(seedValues(params));
  }, [signature]);

  const evaluation = useMemo(() => evalFormulaDetail(formula, values), [formula, values]);
  const formulaHtml = useMemo(
    () => renderToString(formula, { throwOnError: false, displayMode: true, output: "html" }),
    [formula],
  );

  const update = (name: string, raw: string): void => {
    const parsed = Number(raw);
    if (!Number.isFinite(parsed)) return;
    setValues((previous) => ({ ...previous, [name]: parsed }));
  };

  return (
    <div className="calculator stack" style={{ gap: "var(--space-3)" }}>
      <div>
        <div className="step-kicker">Formula</div>
        <div className="step-body" dangerouslySetInnerHTML={{ __html: formulaHtml }} />
      </div>
      {params.map((param) => {
        const current = values[param.name] ?? param.value;
        return (
          <div className="field" key={param.name}>
            <div className="row">
              <span className="field-label">{param.label}</span>
              <span className="spacer" />
              <span className="pill">{formatResult(current)}</span>
            </div>
            <input
              type="range"
              min={param.min}
              max={param.max}
              step={param.step}
              value={current}
              aria-label={param.label}
              onChange={(event) => update(param.name, event.target.value)}
              style={{ width: "100%", accentColor: "var(--cobalt)" }}
            />
          </div>
        );
      })}
      <div>
        <div className="step-kicker">Result</div>
        <div className="timer-display" style={{ margin: 0 }} aria-live="polite">
          {formatResult(evaluation.value)}
          {unit !== undefined && unit.length > 0 ? (
            <span className="muted" style={{ fontSize: "var(--text-base)" }}> {unit}</span>
          ) : null}
        </div>
        {evaluation.error !== null ? (
          <div
            className="muted"
            data-testid="formula-error"
            style={{ fontSize: "var(--text-sm)", marginTop: "var(--space-1)" }}
          >
            {evaluation.error}
          </div>
        ) : null}
      </div>
      {caption !== undefined && caption.length > 0 ? (
        <p className="muted" style={{ margin: 0 }}>{caption}</p>
      ) : null}
    </div>
  );
}
