/**
 * Hover help for names in code, as in an editor: where a variable, function,
 * class or attribute is defined, its signature and doc, and, while stepping
 * through a call, the variable's current value.
 *
 * Works by event delegation: wrap any part of the page that shows highlighted
 * code (`data-sym` on name tokens, see highlight.tsx). The line a token is on
 * comes from the nearest `data-line` (source line) or `data-lines="a-b"`
 * (a statement box).
 */
import { useCallback, useEffect, useRef, useState, type ReactNode } from "react";
import { createPortal } from "react-dom";
import { api, type SymbolInfo, type ValueSummary } from "../api";

const KIND_LABEL: Record<SymbolInfo["kind"], string> = {
  param: "parameter",
  local: "local variable",
  closure: "variable of an enclosing function",
  function: "function",
  method: "method",
  class: "class",
  module: "module",
  attribute: "attribute",
  import: "imported",
  global: "module variable",
  builtin: "builtin",
};

export interface SymbolSource {
  symbols?: Record<string, SymbolInfo>;
  by_line?: Record<string, Record<string, SymbolInfo>>;
}

/** What `sym` means on one of `lines` (the first that overrides it), else in the node's scope. */
export function lookupSymbol(src: SymbolSource, sym: string, lines: number[]): SymbolInfo | undefined {
  for (const l of lines) {
    const hit = src.by_line?.[String(l)]?.[sym];
    if (hit) return hit;
  }
  return src.symbols?.[sym];
}

function linesOf(el: Element): number[] {
  const one = el.closest("[data-line]")?.getAttribute("data-line");
  if (one) return [Number(one)];
  const range = el.closest("[data-lines]")?.getAttribute("data-lines");
  if (range) {
    const [a, b] = range.split("-").map(Number);
    return Array.from({ length: Math.max(0, b - a) + 1 }, (_, i) => a + i);
  }
  return [];
}

function lineList(lines: number[]): string {
  return lines.length === 1 ? `line ${lines[0]}` : `lines ${lines.join(", ")}`;
}

function Body({ sym, info, value, onOpen }: {
  sym: string; info: SymbolInfo; value?: { step: string; v: ValueSummary };
  onOpen: (id: string) => void;
}) {
  const name = info.name ?? sym;
  let head: ReactNode = <code>{name}</code>;
  const details: ReactNode[] = [];
  switch (info.kind) {
    case "param":
      head = (
        <code>
          {info.star ?? ""}{sym}
          {info.annotation && <span className="muted">: {info.annotation}</span>}
          {info.default && <span className="muted"> = {info.default}</span>}
        </code>
      );
      if (info.line) details.push(`line ${info.line}`);
      break;
    case "local":
    case "closure":
    case "global":
      if (info.scope) details.push(`in ${info.scope}`);
      if (info.lines?.length) details.push(`assigned in ${lineList(info.lines)}`);
      if (info.kind === "global" && info.file) details.push(info.file);
      break;
    case "function":
    case "method":
    case "class":
    case "module":
      head = (
        <code>
          {info.kind === "class" ? "class " : info.kind === "module" ? "module " : "def "}
          {name}
          {info.signature && <span className="muted">{info.signature}</span>}
        </code>
      );
      if (info.file) details.push(`${info.file}${info.line ? `:${info.line}` : ""}`);
      if (info.via_import) details.push(`imported in line ${info.via_import}`);
      break;
    case "attribute":
      if (info.places?.length)
        details.push("set in " + info.places.map(([m, l]) => `${m} (line ${l})`).join(", "));
      break;
    case "import":
      if (info.line) details.push(`import in line ${info.line}`);
      else details.push("from an imported module");
      break;
  }
  return (
    <>
      <div className="sym-head">
        <span className={`sym-kind k-${info.kind}`}>{KIND_LABEL[info.kind]}</span>
        {head}
      </div>
      {info.type && (
        <div className="sym-line">
          type{" "}
          {info.type_target ? (
            <a onClick={() => onOpen(info.type_target!)}>{info.type}</a>
          ) : (
            <code>{info.type}</code>
          )}
        </div>
      )}
      {details.length > 0 && <div className="sym-line muted">{details.join(" · ")}</div>}
      {info.doc && <div className="sym-doc">{info.doc}</div>}
      {value && (
        <div className="sym-value">
          <span className="muted">{value.step}</span>
          <div className="sym-value-row">
            {value.v.thumb ? <img src={api.blobUrl(value.v.thumb)} alt="" /> : null}
            <span className="vtype">{value.v.type}</span>
            <code>{value.v.repr.length > 240 ? value.v.repr.slice(0, 239) + "…" : value.v.repr}</code>
          </div>
        </div>
      )}
      {(info.target || info.class) && (
        <div className="sym-actions">
          <a onClick={() => onOpen((info.target ?? info.class)!)}>
            open {info.target ? KIND_LABEL[info.kind] : "class"} →
          </a>
        </div>
      )}
    </>
  );
}

export function SymbolHover({ source, valueOf, onOpen, children, className }: {
  source: SymbolSource;
  /** current value of a plain name while stepping, if known */
  valueOf?: (name: string) => { step: string; v: ValueSummary } | undefined;
  onOpen: (id: string) => void;
  children: ReactNode;
  className?: string;
}) {
  const [tip, setTip] = useState<{ sym: string; info: SymbolInfo; x: number; y: number; above: boolean } | null>(null);
  const hideTimer = useRef<number | null>(null);
  const shownFor = useRef<Element | null>(null);

  const cancelHide = () => {
    if (hideTimer.current !== null) {
      window.clearTimeout(hideTimer.current);
      hideTimer.current = null;
    }
  };
  const hideSoon = useCallback(() => {
    if (hideTimer.current !== null) window.clearTimeout(hideTimer.current);
    // time to move the pointer into the tooltip (to click "open")
    hideTimer.current = window.setTimeout(() => {
      setTip(null);
      shownFor.current = null;
    }, 220);
  }, []);
  useEffect(() => () => cancelHide(), []);

  const onOver = (e: React.MouseEvent) => {
    const el = (e.target as Element).closest?.("[data-sym]");
    if (!el) return;
    if (el === shownFor.current) {
      cancelHide();
      return;
    }
    const sym = el.getAttribute("data-sym")!;
    const info = lookupSymbol(source, sym, linesOf(el));
    if (!info) return;
    cancelHide();
    shownFor.current = el;
    const r = el.getBoundingClientRect();
    const above = r.bottom > window.innerHeight * 0.6;
    setTip({ sym, info, x: Math.min(r.left, window.innerWidth - 480), y: above ? r.top - 6 : r.bottom + 6, above });
  };
  const onOut = (e: React.MouseEvent) => {
    const el = (e.target as Element).closest?.("[data-sym]");
    if (el && el === shownFor.current) hideSoon();
  };

  // values are those of the recorded call: only for names of its own scope
  const plain = tip && !tip.sym.includes(".") && ["param", "local"].includes(tip.info.kind)
    && tip.info === source.symbols?.[tip.sym];
  const value = plain && valueOf ? valueOf(tip!.sym) : undefined;
  return (
    <div className={className} onMouseOver={onOver} onMouseOut={onOut}>
      {children}
      {tip &&
        createPortal(
          <div
            className="sym-tip"
            style={{ left: Math.max(4, tip.x), top: tip.y, transform: tip.above ? "translateY(-100%)" : undefined }}
            onMouseEnter={cancelHide}
            onMouseLeave={hideSoon}
          >
            <Body
              sym={tip.sym}
              info={tip.info}
              value={value}
              onOpen={(id) => {
                setTip(null);
                shownFor.current = null;
                onOpen(id);
              }}
            />
          </div>,
          document.body,
        )}
    </div>
  );
}
