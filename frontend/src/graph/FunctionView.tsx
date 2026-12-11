import { useEffect, useMemo, useRef, useState } from "react";
import {
  Background, BaseEdge, Controls, EdgeLabelRenderer, Handle, MarkerType, Position, ReactFlow, useReactFlow, ReactFlowProvider,
  type Edge, type EdgeProps, type Node, type NodeProps,
} from "@xyflow/react";
import { api, type Call, type Cfg, type CfgNode, type NodeDetail, type StepsResponse } from "../api";
import { useApp } from "../state";
import { afterReturn, callerLine, childrenAtStep, useAsync, useCall, useSteps, type Place } from "../hooks";
import { layoutFlow, textWidth, type Route } from "./layout";
import { ResetLayoutButton, useManualLayout } from "./manualLayout";
import { resolveNode } from "../format";
import { Splitter } from "../Splitter";
import { ModuleViewToggle } from "../panels/ModuleViewToggle";
import { highlightBlock, highlightLines } from "../highlight";
import { SymbolHover } from "../panels/SymbolHover";

/** colour of the edge the current step came by */
const LAST_EDGE = "#e76624";

const EDGE_COLOR: Record<string, string> = {
  raise: "#e5484d",
  exception: "#e5484d",
  return: "#9ca3af",
};

interface StmtData extends Record<string, unknown> {
  cfg: CfgNode;
  hits: number;
  active: boolean;
  visited: boolean;
  dimmed: boolean;
  /** the statement whose call we just returned from */
  returnedFrom: boolean;
}

function StmtNode({ data }: NodeProps<Node<StmtData>>) {
  const n = data.cfg;
  const terminal = n.kind === "entry" || n.kind === "exit";
  return (
    <div
      data-lines={n.lineno !== undefined ? `${n.lineno}-${n.end_lineno ?? n.lineno}` : undefined}
      className={`stmt kind-${n.kind}${data.active ? " active" : ""}${data.visited ? " visited" : ""}${data.dimmed ? " dimmed" : ""}${data.returnedFrom ? " returned-from" : ""}`}
      title={n.label}
    >
      <Handle type="target" position={Position.Top} />
      {terminal ? (
        <span className="stmt-terminal">{n.label}</span>
      ) : (
        <>
          <span className="stmt-line">{n.lineno}</span>
          <pre className="stmt-code">{highlightBlock(n.label)}</pre>
          {data.hits > 0 && <span className="stmt-hits" title="executions in this run">{data.hits}×</span>}
        </>
      )}
      <Handle type="source" position={Position.Bottom} />
    </div>
  );
}

interface RoutedData extends Record<string, unknown> {
  route: Route | null; // null when an end was dragged by hand
  color: string;
  dashed: boolean;
  label: string | null;
  dim: boolean;
  hot: boolean;
  /** the edge the current step arrived by */
  last?: boolean;
}

/** Polyline with rounded corners through ELK's bend points. */
function roundedPath(pts: { x: number; y: number }[], r = 8): string {
  let d = `M${pts[0].x},${pts[0].y}`;
  for (let i = 1; i < pts.length - 1; i++) {
    const p0 = pts[i - 1], p = pts[i], p1 = pts[i + 1];
    const d0 = Math.hypot(p.x - p0.x, p.y - p0.y), d1 = Math.hypot(p1.x - p.x, p1.y - p.y);
    const rr = Math.min(r, d0 / 2, d1 / 2);
    const a = { x: p.x + ((p0.x - p.x) / (d0 || 1)) * rr, y: p.y + ((p0.y - p.y) / (d0 || 1)) * rr };
    const b = { x: p.x + ((p1.x - p.x) / (d1 || 1)) * rr, y: p.y + ((p1.y - p.y) / (d1 || 1)) * rr };
    d += ` L${a.x},${a.y} Q${p.x},${p.y} ${b.x},${b.y}`;
  }
  const last = pts[pts.length - 1];
  return d + ` L${last.x},${last.y}`;
}

function RoutedEdge({ id, sourceX, sourceY, targetX, targetY, data, markerEnd }: EdgeProps<Edge<RoutedData>>) {
  const d = data!;
  let path: string, lx: number, ly: number;
  if (d.route) {
    path = roundedPath(d.route.points);
    if (d.route.label) {
      lx = d.route.label.x + d.route.label.width / 2;
      ly = d.route.label.y + d.route.label.height / 2;
    } else {
      const mid = d.route.points[Math.floor(d.route.points.length / 2)];
      lx = mid.x;
      ly = mid.y;
    }
  } else {
    const dy = Math.max(30, Math.abs(targetY - sourceY) / 2);
    path = `M${sourceX},${sourceY} C${sourceX},${sourceY + dy} ${targetX},${targetY - dy} ${targetX},${targetY}`;
    lx = (sourceX + targetX) / 2;
    ly = (sourceY + targetY) / 2;
  }
  return (
    <>
      <BaseEdge
        id={id}
        path={path}
        markerEnd={markerEnd}
        className={d.last ? "edge-last" : undefined}
        style={{
          stroke: d.color,
          strokeWidth: d.last ? 3.2 : d.hot ? 2.2 : 1.4,
          strokeDasharray: d.last ? "8 5" : d.dashed ? "5 4" : undefined,
          opacity: d.dim ? 0.35 : 1,
        }}
      />
      {d.label && (
        <EdgeLabelRenderer>
          <div className={`cfg-label${d.dim ? " dim" : ""}${d.last ? " last" : ""}`} style={{ transform: `translate(-50%, -50%) translate(${lx}px, ${ly}px)`, color: d.color === "#6b7280" ? undefined : d.color }}>
            {d.label}
          </div>
        </EdgeLabelRenderer>
      )}
    </>
  );
}

const nodeTypes = { stmt: StmtNode };
const edgeTypes = { routed: RoutedEdge };

function nodeSize(n: CfgNode) {
  if (n.kind === "entry" || n.kind === "exit") return { width: 90, height: 28 };
  const lines = n.label.split("\n").slice(0, 6);
  const w = Math.max(...lines.map((l) => textWidth(l, 7.3))) + 48;
  return { width: Math.min(560, Math.max(110, w)), height: 14 + lines.length * 16 };
}

function stepNodeId(detail: NodeDetail, line: number | undefined): string | null {
  if (!detail.cfg || line === undefined) return null;
  let best: CfgNode | null = null;
  for (const n of detail.cfg.nodes) {
    if (n.lineno === undefined) continue;
    if (n.lineno === line) return n.id;
    if (n.lineno <= line && (n.end_lineno ?? n.lineno) >= line && !["branch", "loop", "try", "with"].includes(n.kind)) {
      best = n;
    }
  }
  return best?.id ?? null;
}

/**
 * Layout-only edges: when an edge leaves a block header (for/while/if/try/with)
 * and jumps past the end of the block, the target belongs below the whole
 * block, so tie it to the block's last statement. Without this, the code after
 * a loop is drawn next to the loop header.
 */
function hintEdges(cfg: Cfg): { id: string; source: string; target: string }[] {
  const byId = new Map(cfg.nodes.map((n) => [n.id, n]));
  const out: { id: string; source: string; target: string }[] = [];
  const seen = new Set<string>();
  for (const e of cfg.edges) {
    const h = byId.get(e.source), t = byId.get(e.target);
    if (!h || !t || h.lineno === undefined || h.end_lineno === undefined || h.end_lineno <= h.lineno) continue;
    if (!["loop", "branch", "try", "with"].includes(h.kind)) continue;
    if (t.kind !== "exit" && (t.lineno === undefined || t.lineno <= h.end_lineno)) continue;
    let last: CfgNode | null = null;
    for (const n of cfg.nodes) {
      if (n.lineno !== undefined && n.lineno > h.lineno && n.lineno <= h.end_lineno && (!last || n.lineno > last.lineno!)) last = n;
    }
    if (!last || last.id === t.id) continue;
    const key = `${last.id}>${t.id}`;
    if (!seen.has(key)) {
      seen.add(key);
      out.push({ id: `hint${out.length}`, source: last.id, target: t.id });
    }
  }
  return out;
}

/** Statements in source order, start first and end last: ELK keeps this order. */
function ordered(cfg: Cfg): CfgNode[] {
  const rank = (n: CfgNode) => (n.kind === "entry" ? -Infinity : n.kind === "exit" ? Infinity : n.lineno ?? 0);
  return [...cfg.nodes].sort((a, b) => rank(a) - rank(b));
}

function CfgGraph({ detail, steps, stepIdx, returnedFrom }: {
  detail: NodeDetail; steps: StepsResponse | null; stepIdx: number;
  /** line of the statement whose call we just came back from, if we did */
  returnedFrom: number | null;
}) {
  const [lay, setLay] = useState<{ nodes: Record<string, { x: number; y: number }>; routes: Record<string, Route> } | null>(null);
  const { setCenter, getZoom, getViewport } = useReactFlow();
  const boxRef = useRef<HTMLDivElement | null>(null);
  const { project } = useApp();
  const manual = useManualLayout(project ? `cfg|${project.root}|${detail.id}` : null);
  const cfg = detail.cfg!;

  useEffect(() => {
    let cancelled = false;
    setLay(null);
    layoutFlow(
      ordered(cfg).map((n) => ({ id: n.id, ...nodeSize(n), first: n.kind === "entry", last: n.kind === "exit" })),
      [...cfg.edges.map((e, i) => ({ id: `e${i}`, source: e.source, target: e.target, label: e.label })), ...hintEdges(cfg)],
    )
      .then((l) => !cancelled && setLay(l))
      .catch(() => !cancelled && setLay({ nodes: {}, routes: {} }));
    return () => {
      cancelled = true;
    };
  }, [cfg]);

  const hitsByLine = detail.line_hits ?? {};
  const activeId = steps ? stepNodeId(detail, steps.steps[stepIdx]?.line) : null;
  const visited = useMemo(() => {
    const s = new Set<string>();
    if (steps) for (const st of steps.steps) {
      const id = stepNodeId(detail, st.line);
      if (id) s.add(id);
    }
    return s;
  }, [steps, detail]);
  // edges taken during the selected call: consecutive steps in different statements
  const taken = useMemo(() => {
    const s = new Set<string>();
    if (!steps) return s;
    let prev: string | null = "entry";
    for (const st of steps.steps) {
      const id = stepNodeId(detail, st.line);
      if (id && prev && id !== prev) s.add(`${prev}>${id}`);
      if (id) prev = id;
    }
    return s;
  }, [steps, detail]);

  // the edge the current step arrived by: previous step's block -> this one.
  // Coming back out of a call, the calling statement is outlined; the edge runs
  // from it, and there is none when we are back on that same statement.
  const returnedFromId = returnedFrom !== null ? stepNodeId(detail, returnedFrom) : null;
  const lastEdge = useMemo(() => {
    if (!steps || !steps.steps[stepIdx]) return null;
    const cur = stepNodeId(detail, steps.steps[stepIdx].line);
    const prev = returnedFrom !== null
      ? stepNodeId(detail, returnedFrom)
      : stepIdx === 0 ? "entry" : stepNodeId(detail, steps.steps[stepIdx - 1].line);
    return cur && prev && cur !== prev ? `${prev}>${cur}` : null;
  }, [steps, stepIdx, detail, returnedFrom]);

  // keep the active statement in view while stepping
  const lastCentered = useRef<string | null>(null);
  useEffect(() => {
    if (!lay || !activeId || lastCentered.current === activeId) return;
    lastCentered.current = activeId;
    const p = manual.place(activeId, lay.nodes[activeId]);
    const n = cfg.nodes.find((x) => x.id === activeId);
    const box = boxRef.current?.getBoundingClientRect();
    if (p && n && box) {
      const sz = nodeSize(n);
      // pan only when the statement is (partly) out of view; keep the zoom the user chose
      const { x, y, zoom } = getViewport();
      const left = p.x * zoom + x, top = p.y * zoom + y;
      const right = left + sz.width * zoom, bottom = top + sz.height * zoom;
      const margin = 24;
      if (left < margin || top < margin || right > box.width - margin || bottom > box.height - margin) {
        setCenter(p.x + sz.width / 2, p.y + sz.height / 2, { zoom: getZoom(), duration: 250 });
      }
    }
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [activeId, lay, cfg, setCenter, getZoom]);

  if (!lay) return <div className="center-msg">Laying out…</div>;
  const nodes: Node<StmtData>[] = cfg.nodes.map((n) => {
    const sz = nodeSize(n);
    return {
      id: n.id,
      type: "stmt",
      position: manual.place(n.id, lay.nodes[n.id]),
      width: sz.width,
      height: sz.height,
      style: { width: sz.width, height: sz.height },
      data: {
        cfg: n,
        hits: n.lineno !== undefined ? hitsByLine[String(n.lineno)] ?? 0 : 0,
        active: n.id === activeId,
        visited: visited.has(n.id),
        dimmed: steps !== null && !visited.has(n.id) && n.kind !== "entry" && n.kind !== "exit",
        returnedFrom: n.id === returnedFromId,
      },
    };
  });
  const edges: Edge<RoutedData>[] = cfg.edges.map((e, i) => {
    const src = cfg.nodes.find((n) => n.id === e.source);
    const tgt = cfg.nodes.find((n) => n.id === e.target);
    const back = !!(src?.lineno && tgt?.lineno && tgt.lineno <= src.lineno);
    // back edges (loop, continue) stay solid but recede; dashes read as frames
    const color = EDGE_COLOR[e.label ?? ""] ?? (back ? "#4b5260" : "#6b7280");
    const moved = manual.isManual(e.source) || manual.isManual(e.target);
    const hot = taken.has(`${e.source}>${e.target}`);
    const last = lastEdge === `${e.source}>${e.target}`;
    const stroke = last ? LAST_EDGE : hot ? "#7db8f5" : color;
    return {
      id: `e${i}`,
      type: "routed",
      source: e.source,
      target: e.target,
      zIndex: last ? 10 : 0,
      data: {
        route: moved ? null : lay.routes[`e${i}`] ?? null,
        color: stroke,
        dashed: e.label === "raise",
        label: e.label,
        dim: steps !== null && !hot && !last,
        hot,
        last,
      },
      markerEnd: { type: MarkerType.ArrowClosed, color: stroke, width: last ? 18 : 14, height: last ? 18 : 14 },
    };
  });
  edges.sort((a, b) => Number(!!a.data?.last) - Number(!!b.data?.last)); // drawn last = on top
  return (
    <div className="arch-wrap" ref={boxRef}>
      <ReactFlow
        nodes={nodes}
        edges={edges}
        nodeTypes={nodeTypes}
        edgeTypes={edgeTypes}
        fitView
        fitViewOptions={{ padding: 0.1, maxZoom: 1 }}
        minZoom={0.05}
        nodesConnectable={false}
        onNodesChange={manual.onNodesChange}
        onNodeDragStop={manual.onNodeDragStop}
        proOptions={{ hideAttribution: true }}
      >
        <Background color="#2a2e36" gap={22} />
        <Controls showInteractive={false} />
        <ResetLayoutButton visible={manual.hasManual} reset={manual.reset} />
      </ReactFlow>
    </div>
  );
}
function SourcePane({ detail, steps, stepIdx, onLine, widthPct }: {
  detail: NodeDetail; steps: StepsResponse | null; stepIdx: number; onLine: (line: number) => void; widthPct: number;
}) {
  const src = detail.source!;
  const cur = steps?.steps[stepIdx];
  const activeRef = useRef<HTMLDivElement | null>(null);
  // last values assigned on each line, up to the current step
  const inline = useMemo(() => {
    const m = new Map<number, string>();
    if (!steps) return m;
    for (let i = 0; i <= stepIdx && i < steps.steps.length; i++) {
      const s = steps.steps[i];
      if (s.changes.length)
        m.set(s.line, s.changes.map((c) => `${c.name} = ${c.value ? c.value.repr : "<deleted>"}`).join(", "));
    }
    return m;
  }, [steps, stepIdx]);
  const visitedLines = useMemo(() => new Set(steps?.steps.map((s) => s.line) ?? []), [steps]);
  const highlighted = useMemo(() => highlightLines(src.lines), [src.lines]);
  useEffect(() => {
    activeRef.current?.scrollIntoView({ block: "nearest" });
  }, [cur?.line]);
  const hits = detail.line_hits ?? {};
  return (
    <div className="source-pane" style={{ width: `${widthPct}%` }}>
      {src.lines.map((text, i) => {
        const ln = src.start + i;
        const active = cur?.line === ln;
        const h = hits[String(ln)];
        const ann = inline.get(ln);
        return (
          <div
            key={ln}
            ref={active ? activeRef : undefined}
            data-line={ln}
            className={`src-line${active ? " active" : ""}${steps && visitedLines.has(ln) ? " visited" : ""}`}
            onClick={() => onLine(ln)}
          >
            <span className="src-hits">{h ? `${h}×` : ""}</span>
            <span className="src-no">{ln}</span>
            <code className="src-text">{text ? highlighted[i] : " "}</code>
            {ann && <span className="src-ann" title={ann}>{ann.length > 90 ? ann.slice(0, 89) + "…" : ann}</span>}
          </div>
        );
      })}
    </div>
  );
}

/** Where "step out" landed: lets "into" skip calls of that line that already returned. */
let resumePoint: { callId: number; step: number; doneSeq: number; fromLine?: number } = { callId: -1, step: -1, doneSeq: -1 };

function StepBar({ call, steps, stepIdx, setStepIdx, loops }: {
  call: Call; steps: StepsResponse; stepIdx: number; setStepIdx: (i: number) => void;
  /** line ranges of the loops in this function, from the control-flow graph */
  loops: { lineno: number; end_lineno: number }[];
}) {
  const n = steps.steps.length;
  const cur = steps.steps[stepIdx];
  const { openCall, project } = useApp();
  const kids = childrenAtStep(steps, stepIdx);
  // after stepping out of a call back onto the same line, "into" continues
  // with the line's next call, as a debugger would
  const here = resumePoint.callId === call.id && resumePoint.step === stepIdx ? resumePoint.doneSeq : -1;
  const pending = kids.filter((k) => k.seq_start > here);
  // all calls of the line already returned: the recording lets us go in again
  const intoTarget = pending[0] ?? kids[0];
  // the "already returned" mark only holds while we stay on that spot
  useEffect(() => {
    if (resumePoint.callId !== call.id || resumePoint.step !== stepIdx) {
      resumePoint = { callId: -1, step: -1, doneSeq: -1 };
    }
  }, [call.id, stepIdx]);
  const go = (place: Place | null) => {
    if (!place || !project) return;
    resumePoint = { callId: place.callId, step: place.step, doneSeq: place.doneSeq ?? -1, fromLine: place.fromLine };
    openCall(place.callId, resolveNode(project, place.nodeId) ?? place.nodeId, place.step);
  };

  // debugger moves over the recording
  const over = () => {
    if (stepIdx < n - 1) setStepIdx(stepIdx + 1);
    else afterReturn(call).then(go); // past the last line: back in the caller, after the call
  };
  const back = () => {
    if (stepIdx > 0) setStepIdx(stepIdx - 1);
    else callerLine(call).then(go); // before the first line: the line that made this call
  };
  const into = () => {
    const k = intoTarget;
    if (k && project) openCall(k.id, resolveNode(project, k.node_id) ?? k.node_id, 0);
    else over(); // nothing to enter: like a debugger, step over
  };
  const out = () => {
    afterReturn(call).then(go);
  };
  // innermost loop around the current line, and the first step after it
  const line = steps.steps[stepIdx]?.line;
  const loop = line === undefined ? undefined : loops
    .filter((l) => l.lineno <= line && line <= l.end_lineno)
    .sort((a, b) => (a.end_lineno - a.lineno) - (b.end_lineno - b.lineno))[0];
  const loopExit = loop
    ? steps.steps.findIndex((s, i) => i > stepIdx && (s.line < loop.lineno || s.line > loop.end_lineno))
    : -1;
  const untilLoopEnd = () => {
    if (!loop) return;
    if (loopExit >= 0) setStepIdx(loopExit);
    else setStepIdx(n - 1); // the loop runs until the call ends (return/raise inside it)
  };

  const keys = useRef({ over, back, into, out, untilLoopEnd });
  keys.current = { over, back, into, out, untilLoopEnd };
  useEffect(() => {
    const onKey = (e: KeyboardEvent) => {
      const tag = (e.target as HTMLElement)?.tagName;
      if (tag === "INPUT" || tag === "SELECT" || tag === "TEXTAREA") return;
      const k = keys.current;
      let handled = true;
      if (e.key === "F11" && e.shiftKey) k.out();
      else if (e.key === "F11") k.into();
      else if (e.key === "F10" && e.shiftKey) k.back();
      else if (e.key === "F10" || e.key === "ArrowRight" || e.key === "n") k.over();
      else if (e.key === "ArrowLeft" || e.key === "p") k.back();
      else if (e.key === "i") k.into();
      else if (e.key === "o") k.out();
      else if (e.key === "u") k.untilLoopEnd();
      else handled = false;
      if (handled) e.preventDefault();
    };
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, []);

  if (!n) return <div className="stepbar muted">No line steps recorded for this call.</div>;
  const hasCaller = call.parent_id !== null;
  return (
    <div className="stepbar">
      <button onClick={() => setStepIdx(0)} title="first line of this call">⏮</button>
      <button onClick={back} title={"step back (← · p · Shift+F10)" + (stepIdx === 0 && hasCaller ? ": to the calling line" : "")}>◀</button>
      <input type="range" min={0} max={n - 1} value={stepIdx} onChange={(e) => setStepIdx(Number(e.target.value))} />
      <button onClick={over} title={"step over (→ · n · F10)" + (stepIdx === n - 1 && hasCaller ? ": back to the caller" : "")}>▶</button>
      <button onClick={() => setStepIdx(n - 1)} title="last line of this call">⏭</button>
      <span className="dbg-sep" />
      <button onClick={into} disabled={!intoTarget} title={intoTarget ? `step into ${intoTarget.qualname} (i · F11)` : "this line calls nothing recorded"}>
        ⤵ into
      </button>
      <button onClick={out} disabled={!hasCaller} title="step out: to the caller, after this call returns (o · Shift+F11)">
        ⤴ out
      </button>
      <button
        onClick={untilLoopEnd}
        disabled={!loop}
        title={loop ? `to the end of the loop at line ${loop.lineno}: first line after it (u)` : "not inside a loop"}
      >
        ⤓ loop end
      </button>
      <span className="step-label">
        step {stepIdx + 1}/{n} · line {cur?.line}
      </span>
      {/* always rendered at a fixed width, so the buttons never move between steps */}
      <span className="step-kids" title={kids.map((k) => k.qualname).join(", ")}>
        {kids.length > 0 && "calls: "}
        {kids.slice(0, 4).map((k) => (
          <button key={k.id} className="link" onClick={() => project && openCall(k.id, resolveNode(project, k.node_id) ?? k.node_id)}>
            {k.qualname}
          </button>
        ))}
        {kids.length > 4 && <span className="muted"> +{kids.length - 4}</span>}
      </span>
    </div>
  );
}
export function FunctionView() {
  const { focus, runId, activeCall, stepIdx, setStepIdx, setFocus } = useApp();
  const { data: detail, error } = useAsync(() => (focus ? api.node(focus, runId) : null), [focus, runId]);
  const call = useCall(activeCall).data;
  const callMatches = call !== null && detail !== null && (call.node_id === detail.id || call.node_id.startsWith(detail.id + "@"));
  const { data: steps } = useSteps(callMatches ? activeCall : null);
  const [showSource, setShowSource] = useState(true);
  const loopRanges = useMemo(
    () => (detail?.cfg?.nodes ?? [])
      .filter((n) => n.kind === "loop" && n.lineno !== undefined)
      .map((n) => ({ lineno: n.lineno!, end_lineno: n.end_lineno ?? n.lineno! })),
    [detail],
  );
  // share of the width given to the source, dragged with the splitter and remembered
  const [srcPct, setSrcPct] = useState(() => Number(localStorage.getItem("pyvistrace:srcPct")) || 46);
  const bodyRef = useRef<HTMLDivElement | null>(null);
  useEffect(() => {
    localStorage.setItem("pyvistrace:srcPct", String(Math.round(srcPct)));
  }, [srcPct]);
  const dragSource = (dx: number) => {
    const w = bodyRef.current?.clientWidth ?? 1000;
    setSrcPct((p) => Math.min(80, Math.max(15, p - (dx / w) * 100)));
  };

  if (error) return <div className="center-msg error">{error}</div>;
  if (!detail) return <div className="center-msg">Loading…</div>;

  // the value a variable of the recorded call has at the current step
  const valueOf = (name: string) => {
    if (!steps || !call) return undefined;
    for (let i = Math.min(stepIdx, steps.steps.length - 1); i >= 0; i--) {
      const ch = steps.steps[i].changes.find((c) => c.name === name);
      if (ch) return ch.value ? { step: `value after step ${stepIdx + 1} (set in line ${steps.steps[i].line})`, v: ch.value } : undefined;
    }
    const arg = call.args.find((a) => a.name === name);
    return arg?.value ? { step: "argument of this call", v: arg.value } : undefined;
  };

  const jumpToLine = (line: number) => {
    if (!steps) return;
    const n = steps.steps.length;
    for (let k = 1; k <= n; k++) {
      const i = (stepIdx + k) % n;
      if (steps.steps[i].line === line) return setStepIdx(i);
    }
  };

  return (
    <div className="function-view">
      <div className="fv-toolbar">
        <ModuleViewToggle />
        <span className="fv-title">
          {detail.kind === "module" ? (
            <>
              <b>{detail.file?.split("/").pop()}</b>
              <span className="muted">module-level code</span>
            </>
          ) : (
            <>
              <b>{detail.qualname ?? detail.name}</b>
              <span className="muted">{detail.signature}</span>
            </>
          )}
        </span>
        {steps ? (
          <StepBar call={call!} steps={steps} stepIdx={stepIdx} setStepIdx={setStepIdx} loops={loopRanges} />
        ) : (
          <span className="muted">Pick a recorded call below to step through it.</span>
        )}
        <label className="toggle">
          <input type="checkbox" checked={showSource} onChange={(e) => setShowSource(e.target.checked)} /> source
        </label>
      </div>
      <div className="fv-body" ref={bodyRef}>
        <SymbolHover className="sym-scope" source={detail} valueOf={valueOf} onOpen={setFocus}>
        <div className="fv-graph">
          {detail.cfg ? (
            <ReactFlowProvider>
              <CfgGraph
                detail={detail}
                steps={steps}
                stepIdx={stepIdx}
                returnedFrom={
                  steps && call && resumePoint.callId === call.id && resumePoint.step === stepIdx
                    ? resumePoint.fromLine ?? null
                    : null
                }
              />
            </ReactFlowProvider>
          ) : (
            <div className="center-msg">No control flow available.</div>
          )}
        </div>
        {showSource && detail.source && (
          <>
            <Splitter onDrag={dragSource} />
            <SourcePane detail={detail} steps={steps} stepIdx={stepIdx} onLine={jumpToLine} widthPct={srcPct} />
          </>
        )}
        </SymbolHover>
      </div>
    </div>
  );
}
