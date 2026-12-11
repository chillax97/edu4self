import { renderToString } from "katex";
import { Fragment } from "react";
import type { ReactElement, ReactNode } from "react";
export interface MarkdownProps {
  text: string;
  className?: string;
  blockExtras?: (index: number) => ReactNode;
}
function renderMath(expression: string, display: boolean, key: string): ReactElement | null {
  const trimmed = expression.trim();
  if (trimmed.length === 0) return null;
  const html = renderToString(trimmed, { throwOnError: false, displayMode: display, output: "html" });
  return <span key={key} dangerouslySetInnerHTML={{ __html: html }} />;
}
function parseInline(text: string, prefix: string): ReactNode[] {
  const nodes: ReactNode[] = [];
  let buffer = "";
  let index = 0;
  let counter = 0;
  const flush = (): void => {
    if (buffer.length > 0) {
      nodes.push(buffer);
      buffer = "";
    }
  };
  const push = (node: ReactNode): void => {
    flush();
    nodes.push(node);
    counter += 1;
  };
  while (index < text.length) {
    const ch = text[index] ?? "";
    if (ch === "`") {
      const end = text.indexOf("`", index + 1);
      if (end > index + 1) {
        push(<code key={`${prefix}-code-${counter}`}>{text.slice(index + 1, end)}</code>);
        index = end + 1;
        continue;
      }
    }
    if (ch === "$") {
      const display = text[index + 1] === "$";
      const marker = display ? "$$" : "$";
      const start = index + marker.length;
      const end = text.indexOf(marker, start);
      if (end > start) {
        const math = renderMath(text.slice(start, end), display, `${prefix}-math-${counter}`);
        if (math !== null) {
          push(math);
          index = end + marker.length;
          continue;
        }
      }
    }
    if (ch === "*" && text[index + 1] === "*") {
      const end = text.indexOf("**", index + 2);
      if (end > index + 2) {
        const inner = text.slice(index + 2, end);
        push(<strong key={`${prefix}-strong-${counter}`}>{parseInline(inner, `${prefix}-s${counter}`)}</strong>);
        index = end + 2;
        continue;
      }
    }
    if (ch === "*") {
      const end = text.indexOf("*", index + 1);
      if (end > index + 1) {
        const inner = text.slice(index + 1, end);
        push(<em key={`${prefix}-em-${counter}`}>{parseInline(inner, `${prefix}-e${counter}`)}</em>);
        index = end + 1;
        continue;
      }
    }
    buffer += ch;
    index += 1;
  }
  flush();
  return nodes;
}

function splitRow(line: string): string[] {
  let row = line.trim();
  if (row.startsWith("|")) row = row.slice(1);
  if (row.endsWith("|")) row = row.slice(0, -1);
  return row.split("|").map((cell) => cell.trim());
}

function isDivider(line: string): boolean {
  const cells = splitRow(line);
  return cells.length > 0 && cells.every((cell) => /^:?-{3,}:?$/.test(cell));
}

function isBlockStart(lines: string[], index: number): boolean {
  const line = (lines[index] ?? "").trim();
  if (line.length === 0) return true;
  if (line.startsWith("```")) return true;
  if (/^#{1,3}\s+/.test(line)) return true;
  if (/^[-*+]\s+/.test(line)) return true;
  if (/^\d+\.\s+/.test(line)) return true;
  if (line.startsWith("$$")) return true;
  const next = lines[index + 1];
  return line.includes("|") && next !== undefined && isDivider(next);
}

function renderBlocks(text: string): ReactElement[] {
  const lines = text.replace(/\r\n?/g, "\n").split("\n");
  const blocks: ReactElement[] = [];
  let index = 0;
  while (index < lines.length) {
    const raw = lines[index] ?? "";
    const line = raw.trim();
    if (line.length === 0) {
      index += 1;
      continue;
    }
    if (line.startsWith("```")) {
      const language = line.slice(3).trim();
      const body: string[] = [];
      index += 1;
      while (index < lines.length && !(lines[index] ?? "").trim().startsWith("```")) {
        body.push(lines[index] ?? "");
        index += 1;
      }
      if (index < lines.length) index += 1;
      blocks.push(
        <pre key={`block-${index}-${blocks.length}`} data-block-index={blocks.length}>
          <code className={language.length > 0 ? `language-${language}` : undefined}>{body.join("\n")}</code>
        </pre>,
      );
      continue;
    }
    const heading = /^(#{1,3})\s+(.*)$/.exec(line);
    if (heading !== null) {
      const level = (heading[1] ?? "#").length;
      const content = heading[2] ?? "";
      const Tag = level === 1 ? "h1" : level === 2 ? "h2" : "h3";
      blocks.push(
        <Tag key={`block-${index}-${blocks.length}`} data-block-index={blocks.length}>
          {parseInline(content, `h${index}`)}
        </Tag>,
      );
      index += 1;
      continue;
    }
    if (/^[-*+]\s+/.test(line)) {
      const items: string[] = [];
      while (index < lines.length) {
        const match = /^[-*+]\s+(.*)$/.exec((lines[index] ?? "").trim());
        if (match === null) break;
        items.push(match[1] ?? "");
        index += 1;
      }
      blocks.push(
        <ul key={`block-${index}-${blocks.length}`} data-block-index={blocks.length}>
          {items.map((item, itemIndex) => (
            <li key={`item-${itemIndex}`}>{parseInline(item, `ul-${index}-${itemIndex}`)}</li>
          ))}
        </ul>,
      );
      continue;
    }
    if (/^\d+\.\s+/.test(line)) {
      const items: string[] = [];
      while (index < lines.length) {
        const match = /^\d+\.\s+(.*)$/.exec((lines[index] ?? "").trim());
        if (match === null) break;
        items.push(match[1] ?? "");
        index += 1;
      }
      blocks.push(
        <ol key={`block-${index}-${blocks.length}`} data-block-index={blocks.length}>
          {items.map((item, itemIndex) => (
            <li key={`item-${itemIndex}`}>{parseInline(item, `ol-${index}-${itemIndex}`)}</li>
          ))}
        </ol>,
      );
      continue;
    }
    if (line.startsWith("$$")) {
      let expression = line.slice(2);
      let closed = expression.endsWith("$$");
      if (closed) expression = expression.slice(0, -2);
      index += 1;
      if (!closed) {
        const body: string[] = [expression];
        while (index < lines.length) {
          const current = lines[index] ?? "";
          const end = current.indexOf("$$");
          if (end >= 0) {
            body.push(current.slice(0, end));
            index += 1;
            break;
          }
          body.push(current);
          index += 1;
        }
        expression = body.join("\n");
      }
      const math = renderMath(expression, true, `block-${index}-${blocks.length}`);
      if (math !== null) {
        blocks.push(
          <div key={`block-${index}-${blocks.length}`} data-block-index={blocks.length}>
            {math}
          </div>,
        );
      }
      continue;
    }
    const next = lines[index + 1];
    if (line.includes("|") && next !== undefined && isDivider(next)) {
      const header = splitRow(line);
      index += 2;
      const rows: string[][] = [];
      while (index < lines.length) {
        const current = (lines[index] ?? "").trim();
        if (current.length === 0 || !current.includes("|")) break;
        rows.push(splitRow(current));
        index += 1;
      }
      blocks.push(
        <table key={`block-${index}-${blocks.length}`} data-block-index={blocks.length} className="calibration-table">
          <thead>
            <tr>
              {header.map((cell, cellIndex) => (
                <th key={`head-${cellIndex}`}>{parseInline(cell, `th-${index}-${cellIndex}`)}</th>
              ))}
            </tr>
          </thead>
          <tbody>
            {rows.map((row, rowIndex) => (
              <tr key={`row-${rowIndex}`}>
                {header.map((_, cellIndex) => (
                  <td key={`cell-${cellIndex}`}>
                    {parseInline(row[cellIndex] ?? "", `td-${index}-${rowIndex}-${cellIndex}`)}
                  </td>
                ))}
              </tr>
            ))}
          </tbody>
        </table>,
      );
      continue;
    }
    const paragraph: string[] = [];
    while (index < lines.length) {
      const current = (lines[index] ?? "").trim();
      if (current.length === 0) break;
      if (paragraph.length > 0 && isBlockStart(lines, index)) break;
      paragraph.push(current);
      index += 1;
    }
    blocks.push(
      <p key={`block-${index}-${blocks.length}`} data-block-index={blocks.length}>
        {parseInline(paragraph.join(" "), `p-${index}`)}
      </p>,
    );
  }
  return blocks;
}

export function Markdown({ text, className, blockExtras }: MarkdownProps): ReactElement {
  const blocks = renderBlocks(text);
  return (
    <div className={className ?? "step-body"}>
      {blockExtras === undefined
        ? blocks
        : blocks.map((block, index) => (
            <Fragment key={block.key ?? `block-${index}`}>
              {block}
              {blockExtras(index)}
            </Fragment>
          ))}
    </div>
  );
}
