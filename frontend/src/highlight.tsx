/**
 * Small Python syntax highlighter: line by line, carrying the state of
 * triple-quoted strings across lines. Good enough for reading code; not a
 * parser.
 */
import type { ReactNode } from "react";

const KEYWORDS = new Set(
  ("False None True and as assert async await break class continue def del elif else except finally for " +
    "from global if import in is lambda nonlocal not or pass raise return try while with yield match case")
    .split(" "),
);
const BUILTINS = new Set(
  ("abs all any bool bytes callable chr dict dir divmod enumerate filter float format frozenset getattr " +
    "hasattr hash id input int isinstance issubclass iter len list map max min next object open ord pow " +
    "print range repr reversed round set setattr slice sorted str sum super tuple type vars zip " +
    "Exception ValueError TypeError KeyError IndexError RuntimeError StopIteration NotImplementedError")
    .split(" "),
);

export type HlState = { tq: string | null }; // open triple quote, if any

const TOKEN = new RegExp(
  [
    String.raw`(?<comment>#.*)`,
    String.raw`(?<tq>[rRbBuUfF]{0,2}("""|'''))`,
    String.raw`(?<str>[rRbBuUfF]{0,2}("(?:[^"\\\n]|\\.)*"?|'(?:[^'\\\n]|\\.)*'?))`,
    String.raw`(?<num>\b(?:0[xXoObB][\da-fA-F_]+|\d[\d_]*(?:\.\d[\d_]*)?(?:[eE][+-]?\d+)?j?)\b)`,
    String.raw`(?<deco>^\s*@[\w.]+)`,
    String.raw`(?<name>[A-Za-z_]\w*)`,
  ].join("|"),
  "g",
);

function span(cls: string, text: string, key: number, sym?: string): ReactNode {
  return (
    <span key={key} className={`hl-${cls}`} data-sym={sym}>
      {text}
    </span>
  );
}

/** Highlight one line; `state` is updated for the next line. */
export function highlightLine(line: string, state: HlState): ReactNode[] {
  const out: ReactNode[] = [];
  let pos = 0;
  let k = 0;
  if (state.tq) {
    const end = line.indexOf(state.tq);
    if (end < 0) return [span("str", line, k++)];
    out.push(span("str", line.slice(0, end + 3), k++));
    pos = end + 3;
    state.tq = null;
  }
  let prevWord = "";
  // the dotted name a name token belongs to (`np.random.rand`), for the hover help
  let lastName: { end: number; sym: string | undefined } | null = null;
  TOKEN.lastIndex = pos;
  let m: RegExpExecArray | null;
  while ((m = TOKEN.exec(line))) {
    if (m.index > pos) out.push(line.slice(pos, m.index));
    const g = m.groups!;
    const text = m[0];
    if (g.comment) out.push(span("comment", text, k++));
    else if (g.tq) {
      const quote = g.tq.slice(-3);
      const end = line.indexOf(quote, m.index + text.length);
      if (end < 0) {
        out.push(span("str", line.slice(m.index), k++));
        state.tq = quote;
        return out;
      }
      out.push(span("str", line.slice(m.index, end + 3), k++));
      TOKEN.lastIndex = end + 3;
      pos = end + 3;
      continue;
    } else if (g.str) out.push(span("str", text, k++));
    else if (g.num) out.push(span("num", text, k++));
    else if (g.deco) out.push(span("deco", text, k++));
    else if (g.name) {
      const before = line.slice(lastName ? lastName.end : 0, m.index);
      let sym: string | undefined = text;
      if (/^\s*\.\s*$/.test(before) && lastName) sym = lastName.sym && `${lastName.sym}.${text}`;
      else if (/\.\s*$/.test(before)) sym = undefined; // attribute of an expression: f().x
      if (prevWord === "def" || prevWord === "class") out.push(span("defname", text, k++, sym));
      else if (KEYWORDS.has(text)) {
        out.push(span("kw", text, k++));
        sym = undefined;
      } else if (text === "self" || text === "cls") out.push(span("self", text, k++, sym));
      else if (BUILTINS.has(text)) out.push(span("builtin", text, k++, sym));
      else out.push(span("id", text, k++, sym));
      lastName = { end: m.index + text.length, sym };
      prevWord = text;
      pos = m.index + text.length;
      continue;
    }
    prevWord = "";
    pos = m.index + text.length;
  }
  if (pos < line.length) out.push(line.slice(pos));
  return out;
}

/** Highlight a block of lines (e.g. a statement in the control-flow graph). */
export function highlightBlock(text: string): ReactNode[] {
  const state: HlState = { tq: null };
  return text.split("\n").flatMap((line, i) => (i === 0 ? highlightLine(line, state) : ["\n", ...highlightLine(line, state)]));
}

/** Highlight all lines of a source file, keeping string state across lines. */
export function highlightLines(lines: string[]): ReactNode[][] {
  const state: HlState = { tq: null };
  return lines.map((line) => highlightLine(line, state));
}
