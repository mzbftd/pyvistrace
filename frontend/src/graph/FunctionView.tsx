import { useEffect, useMemo, useRef, useState } from "react";
import {
  Background, Controls, Handle, MarkerType, Position, ReactFlow, useReactFlow, ReactFlowProvider,
  type Edge, type Node, type NodeProps,
} from "@xyflow/react";
import { api, type CfgNode, type NodeDetail, type StepsResponse } from "../api";
import { useApp } from "../state";
import { childrenAtStep, useAsync, useCall, useSteps } from "../hooks";
import { layout, textWidth } from "./layout";
import { ResetLayoutButton, useManualLayout } from "./manualLayout";
import { resolveNode } from "../format";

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
}

function StmtNode({ data }: NodeProps<Node<StmtData>>) {
  const n = data.cfg;
  const terminal = n.kind === "entry" || n.kind === "exit";
  return (
    <div
      className={`stmt kind-${n.kind}${data.active ? " active" : ""}${data.visited ? " visited" : ""}${data.dimmed ? " dimmed" : ""}`}
    >
      <Handle type="target" position={Position.Top} />
      {terminal ? (
        <span className="stmt-terminal">{n.label}</span>
      ) : (
        <>
          <span className="stmt-line">{n.lineno}</span>
          <pre className="stmt-code">{n.label}</pre>
          {data.hits > 0 && <span className="stmt-hits" title="executions in this run">{data.hits}×</span>}
        </>
      )}
      <Handle type="source" position={Position.Bottom} />
    </div>
  );
}

const nodeTypes = { stmt: StmtNode };

function nodeSize(n: CfgNode) {
  if (n.kind === "entry" || n.kind === "exit") return { width: 90, height: 30 };
  const lines = n.label.split("\n").slice(0, 6);
  const w = Math.max(...lines.map((l) => textWidth(l, 7.3))) + 70;
  return { width: Math.min(560, Math.max(120, w)), height: 18 + lines.length * 16 };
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

function CfgGraph({ detail, steps, stepIdx }: { detail: NodeDetail; steps: StepsResponse | null; stepIdx: number }) {
  const [pos, setPos] = useState<Record<string, { x: number; y: number }> | null>(null);
  const { setCenter, getZoom } = useReactFlow();
  const { project } = useApp();
  const manual = useManualLayout(project ? `cfg|${project.root}|${detail.id}` : null);
  const cfg = detail.cfg!;

  useEffect(() => {
    let cancelled = false;
    setPos(null);
    layout(
      cfg.nodes.map((n) => ({ id: n.id, ...nodeSize(n) })),
      cfg.edges.map((e, i) => ({ id: `e${i}`, source: e.source, target: e.target })),
      "DOWN",
    ).then((p) => !cancelled && setPos(p));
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

  // keep the active statement in view while stepping
  const lastCentered = useRef<string | null>(null);
  useEffect(() => {
    if (!pos || !activeId || lastCentered.current === activeId) return;
    lastCentered.current = activeId;
    const p = manual.place(activeId, pos[activeId]);
    const n = cfg.nodes.find((x) => x.id === activeId);
    if (p && n) {
      const sz = nodeSize(n);
      setCenter(p.x + sz.width / 2, p.y + sz.height / 2, { zoom: Math.max(getZoom(), 0.8), duration: 250 });
    }
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [activeId, pos, cfg, setCenter, getZoom]);

  if (!pos) return <div className="center-msg">Laying out…</div>;
  const nodes: Node<StmtData>[] = cfg.nodes.map((n) => ({
    id: n.id,
    type: "stmt",
    position: manual.place(n.id, pos[n.id]),
    data: {
      cfg: n,
      hits: n.lineno !== undefined ? hitsByLine[String(n.lineno)] ?? 0 : 0,
      active: n.id === activeId,
      visited: visited.has(n.id),
      dimmed: steps !== null && !visited.has(n.id) && n.kind !== "entry" && n.kind !== "exit",
    },
  }));
  const edges: Edge[] = cfg.edges.map((e, i) => {
    const color = EDGE_COLOR[e.label ?? ""] ?? "#6b7280";
    const back = e.label === "loop" || e.label === "continue";
    return {
      id: `e${i}`,
      source: e.source,
      target: e.target,
      label: e.label ?? undefined,
      type: "smoothstep",
      style: { stroke: color, strokeWidth: 1.4, strokeDasharray: back || e.label === "raise" ? "5 4" : undefined },
      labelStyle: { fill: "#c9ced6", fontSize: 10.5 },
      labelBgStyle: { fill: "#1f2228" },
      markerEnd: { type: MarkerType.ArrowClosed, color, width: 14, height: 14 },
    };
  });
  return (
    <div className="arch-wrap">
      <ReactFlow
        nodes={nodes}
        edges={edges}
        nodeTypes={nodeTypes}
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

function SourcePane({ detail, steps, stepIdx, onLine }: {
  detail: NodeDetail; steps: StepsResponse | null; stepIdx: number; onLine: (line: number) => void;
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
  useEffect(() => {
    activeRef.current?.scrollIntoView({ block: "nearest" });
  }, [cur?.line]);
  const hits = detail.line_hits ?? {};
  return (
    <div className="source-pane">
      {src.lines.map((text, i) => {
        const ln = src.start + i;
        const active = cur?.line === ln;
        const h = hits[String(ln)];
        const ann = inline.get(ln);
        return (
          <div
            key={ln}
            ref={active ? activeRef : undefined}
            className={`src-line${active ? " active" : ""}${steps && visitedLines.has(ln) ? " visited" : ""}`}
            onClick={() => onLine(ln)}
          >
            <span className="src-hits">{h ? `${h}×` : ""}</span>
            <span className="src-no">{ln}</span>
            <code className="src-text">{text || " "}</code>
            {ann && <span className="src-ann" title={ann}>{ann.length > 90 ? ann.slice(0, 89) + "…" : ann}</span>}
          </div>
        );
      })}
    </div>
  );
}

function StepBar({ steps, stepIdx, setStepIdx }: { steps: StepsResponse; stepIdx: number; setStepIdx: (i: number) => void }) {
  const n = steps.steps.length;
  const cur = steps.steps[stepIdx];
  const { openCall, project } = useApp();
  const kids = childrenAtStep(steps, stepIdx);
  useEffect(() => {
    const onKey = (e: KeyboardEvent) => {
      if ((e.target as HTMLElement)?.tagName === "INPUT" || (e.target as HTMLElement)?.tagName === "SELECT") return;
      if (e.key === "ArrowRight" || e.key === "j") setStepIdx(Math.min(n - 1, stepIdx + 1));
      if (e.key === "ArrowLeft" || e.key === "k") setStepIdx(Math.max(0, stepIdx - 1));
    };
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, [n, stepIdx, setStepIdx]);
  if (!n) return <div className="stepbar muted">No line steps recorded for this call.</div>;
  return (
    <div className="stepbar">
      <button onClick={() => setStepIdx(0)} title="first step">⏮</button>
      <button onClick={() => setStepIdx(Math.max(0, stepIdx - 1))} title="previous step (←)">◀</button>
      <input type="range" min={0} max={n - 1} value={stepIdx} onChange={(e) => setStepIdx(Number(e.target.value))} />
      <button onClick={() => setStepIdx(Math.min(n - 1, stepIdx + 1))} title="next step (→)">▶</button>
      <button onClick={() => setStepIdx(n - 1)} title="last step">⏭</button>
      <span className="step-label">
        step {stepIdx + 1}/{n} · line {cur?.line}
      </span>
      {kids.length > 0 && (
        <span className="step-kids">
          calls:{" "}
          {kids.slice(0, 4).map((k) => (
            <button key={k.id} className="link" onClick={() => project && openCall(k.id, resolveNode(project, k.node_id) ?? k.node_id)}>
              {k.qualname}
            </button>
          ))}
          {kids.length > 4 && <span className="muted"> +{kids.length - 4}</span>}
        </span>
      )}
    </div>
  );
}

export function FunctionView() {
  const { focus, runId, activeCall, stepIdx, setStepIdx } = useApp();
  const { data: detail, error } = useAsync(() => (focus ? api.node(focus, runId) : null), [focus, runId]);
  const call = useCall(activeCall).data;
  const callMatches = call !== null && detail !== null && (call.node_id === detail.id || call.node_id.startsWith(detail.id + "@"));
  const { data: steps } = useSteps(callMatches ? activeCall : null);
  const [showSource, setShowSource] = useState(true);

  if (error) return <div className="center-msg error">{error}</div>;
  if (!detail) return <div className="center-msg">Loading…</div>;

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
        <span className="fv-title">
          <b>{detail.qualname ?? detail.name}</b>
          <span className="muted">{detail.signature}</span>
        </span>
        {steps ? (
          <StepBar steps={steps} stepIdx={stepIdx} setStepIdx={setStepIdx} />
        ) : (
          <span className="muted">Pick a recorded call below to step through it.</span>
        )}
        <label className="toggle">
          <input type="checkbox" checked={showSource} onChange={(e) => setShowSource(e.target.checked)} /> source
        </label>
      </div>
      <div className="fv-body">
        <div className="fv-graph">
          {detail.cfg ? (
            <ReactFlowProvider>
              <CfgGraph detail={detail} steps={steps} stepIdx={stepIdx} />
            </ReactFlowProvider>
          ) : (
            <div className="center-msg">No control flow available.</div>
          )}
        </div>
        {showSource && detail.source && (
          <SourcePane detail={detail} steps={steps} stepIdx={stepIdx} onLine={jumpToLine} />
        )}
      </div>
    </div>
  );
}
