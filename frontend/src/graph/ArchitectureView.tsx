import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import {
  Background, BaseEdge, Controls, EdgeLabelRenderer, Handle, MarkerType, MiniMap, Position, ReactFlow,
  type Edge, type EdgeProps, type Node, type NodeProps,
} from "@xyflow/react";
import { api, type FlowChain, type PNode, type Project, type Overview } from "../api";
import { useApp } from "../state";
import { useAsync } from "../hooks";
import { KIND_ICON, KIND_LABEL, ancestry, displayName, fmtDuration, isFlowKind, resolveNode } from "../format";
import { layout, textWidth } from "./layout";
import { ResetLayoutButton, useManualLayout } from "./manualLayout";

/**
 * Chain colours. Only three hues stay distinguishable for every pair on a
 * graph, also with colour-vision deficiencies (validated all-pairs on the dark
 * surface). Later chains are grey; every runtime edge also carries its chain
 * letter, and hovering highlights a whole chain.
 */
const CHAIN_COLORS = ["#338ced", "#e76624", "#00a888"];
const CHAIN_OTHER = "#a3abb8";
const STATIC = "#6b7280";

export const chainColor = (i: number) => CHAIN_COLORS[i] ?? CHAIN_OTHER;
export const chainLetter = (i: number) => (i < 26 ? String.fromCharCode(65 + i) : `${i + 1}`);

interface ItemData extends Record<string, unknown> {
  node: PNode;
  ghost: boolean;
  calls: number;
  time: number | null;
  errors: number;
  childCount: number;
  dim: boolean;
  selected: boolean;
}

function ItemNode({ data }: NodeProps<Node<ItemData>>) {
  const n = data.node;
  const sub =
    n.kind === "function" || n.kind === "lambda"
      ? (n.signature ?? "()").replace(/\s+/g, " ")
      : `${KIND_LABEL[n.kind]}${data.childCount ? ` · ${data.childCount} items` : ""}`;
  return (
    <div
      className={`arch-node kind-${n.kind}${data.ghost ? " ghost" : ""}${data.dim ? " dim" : ""}${data.selected ? " selected" : ""}`}
      title={`${n.id}${n.doc ? `\n\n${n.doc}` : ""}`}
    >
      <Handle type="target" position={Position.Left} />
      <div className="arch-node-head">
        <span className="kind-icon">{KIND_ICON[n.kind]}</span>
        <span className="arch-name">{displayName(n)}</span>
      </div>
      <div className="arch-sub">{sub}</div>
      {data.calls > 0 && (
        <div className="arch-badges">
          <span className="badge">{data.calls.toLocaleString()} calls</span>
          {data.time !== null && <span className="badge">{fmtDuration(data.time)}</span>}
          {data.errors > 0 && <span className="badge err">⚠ {data.errors} raised</span>}
        </div>
      )}
      <Handle type="source" position={Position.Right} />
    </div>
  );
}

interface FlowEdgeData extends Record<string, unknown> {
  color: string;
  width: number;
  offset: number;
  label: string | null;
  dashed: boolean;
  dim: boolean;
  emphasis: boolean;
}

/** Bezier edge bowed sideways by `offset`, so parallel chains stay apart. */
function FlowEdgeView({ id, sourceX, sourceY, targetX, targetY, data, markerEnd }: EdgeProps<Edge<FlowEdgeData>>) {
  const d = data!;
  const dx = Math.max(40, Math.abs(targetX - sourceX) / 2);
  const o = d.offset * 1.4;
  const path = `M${sourceX},${sourceY} C${sourceX + dx},${sourceY + o} ${targetX - dx},${targetY + o} ${targetX},${targetY}`;
  const lx = (sourceX + targetX) / 2;
  const ly = (sourceY + targetY) / 2 + 0.75 * o;
  return (
    <>
      <BaseEdge
        id={id}
        path={path}
        markerEnd={markerEnd}
        interactionWidth={16}
        style={{
          stroke: d.color,
          // constant width: arrowheads scale with the stroke and would jump on hover
          strokeWidth: d.width,
          filter: d.emphasis ? `drop-shadow(0 0 3px ${d.color})` : undefined,
          strokeDasharray: d.dashed ? "5 4" : undefined,
          opacity: d.dim ? 0.12 : 1,
          transition: "opacity 120ms",
        }}
      />
      {d.label && (
        <EdgeLabelRenderer>
          <div
            className={`flow-label${d.dim ? " dim" : ""}`}
            style={{ transform: `translate(-50%, -50%) translate(${lx}px, ${ly}px)`, borderColor: d.color }}
          >
            {d.label}
          </div>
        </EdgeLabelRenderer>
      )}
    </>
  );
}

const nodeTypes = { item: ItemNode };
const edgeTypes = { flow: FlowEdgeView };

/**
 * Which item represents a node at this zoom level: inside the focus it is the
 * focus' child on the path to the node; outside it is the child of the lowest
 * common ancestor (shown as a dashed "ghost").
 */
function representative(project: Project, focusAnc: string[], id: string): string | null {
  const nid = resolveNode(project, id);
  if (!nid) return null;
  const anc = ancestry(project, nid);
  let i = 0;
  while (i < anc.length && i < focusAnc.length && anc[i] === focusAnc[i]) i++;
  return anc[i] ?? null;
}

function descendantsStats(project: Project, id: string, overview: Overview | null) {
  let calls = 0, time = 0, errors = 0, hasTime = false;
  const stack = [id];
  while (stack.length) {
    const cur = stack.pop()!;
    const s = overview?.node_stats[cur];
    if (s && project.nodes[cur]?.kind !== "module" && project.nodes[cur]?.kind !== "class") {
      calls += s.calls;
      errors += s.errors;
      if (project.nodes[cur]?.kind === "function" && s.total_time !== null) {
        time += s.total_time;
        hasTime = true;
      }
    }
    stack.push(...(project.nodes[cur]?.children ?? []));
  }
  return { calls, time: hasTime ? time : null, errors };
}

interface ViewEdge {
  source: string;
  target: string;
  chain: number | null; // null = static only
  count: number;
  pairs: [string, string][];
  callIds: number[];
}

function ChainLegend({ chains, project, active, pinned, onHover, onPin }: {
  chains: FlowChain[]; project: Project; active: number | null; pinned: number | null;
  onHover: (i: number | null) => void; onPin: (i: number) => void;
}) {
  const [expanded, setExpanded] = useState(false);
  if (chains.length < 2) return null;
  const shown = expanded ? chains : chains.slice(0, 8);
  const name = (id: string | null) => (id ? displayName(project.nodes[id]) : "program start");
  return (
    <div className="chain-legend" onMouseLeave={() => onHover(null)}>
      <div className="chain-legend-title">Call chains <span className="muted">(hover or click)</span></div>
      {shown.map((c) => (
        <div
          key={c.index}
          className={`chain-row${active === c.index ? " on" : ""}${active !== null && active !== c.index ? " off" : ""}${pinned === c.index ? " pinned" : ""}`}
          onMouseEnter={() => onHover(c.index)}
          onClick={() => onPin(c.index)}
          title={`${c.calls.toLocaleString()} calls in this chain`}
        >
          <span className="chain-swatch" style={{ background: chainColor(c.index) }} />
          <b>{chainLetter(c.index)}</b>
          <span className="chain-name">{name(c.source)} → {name(c.target)}</span>
        </div>
      ))}
      {chains.length > 8 && (
        <button className="link" onClick={() => setExpanded(!expanded)}>
          {expanded ? "less" : `+${chains.length - 8} more`}
        </button>
      )}
    </div>
  );
}

export function ArchitectureView() {
  const { project, focus, overview, runId, setFocus, select, selection, used } = useApp();
  const [positions, setPositions] = useState<Record<string, { x: number; y: number }> | null>(null);
  const [sizes, setSizes] = useState<Record<string, { width: number; height: number }>>({});
  const [hoverChain, setHoverChainNow] = useState<number | null>(null);
  // The hovered chain follows the pointer over all edge hit areas under it, not
  // just the topmost one: where the hit areas of two chains overlap, the chain
  // already shown stays until the pointer leaves it, so small movements do not
  // flip between them. Clearing waits a moment to ride over tiny gaps.
  const leaveTimer = useRef<number | null>(null);
  const presentSince = useRef(new Map<number, number>());
  const moveCount = useRef(0);
  const hoverChainsAt = useCallback((x: number, y: number) => {
    const chains: number[] = [];
    for (const el of document.elementsFromPoint(x, y)) {
      if (!el.classList.contains("react-flow__edge-interaction")) continue;
      const m = /(?:^|\s)chain-(\d+)(?:\s|$)/.exec(el.parentElement?.getAttribute("class") ?? "");
      if (m) chains.push(Number(m[1]));
    }
    if (leaveTimer.current !== null) {
      window.clearTimeout(leaveTimer.current);
      leaveTimer.current = null;
    }
    // since which pointer move each chain has been under the pointer without a break
    const since = new Map<number, number>();
    const step = ++moveCount.current;
    for (const c of chains) since.set(c, presentSince.current.get(c) ?? step);
    presentSince.current = since;
    if (chains.length === 0) {
      leaveTimer.current = window.setTimeout(() => setHoverChainNow(null), 120);
    } else {
      // keep the shown chain; when it is left, take the one that has been under the
      // pointer longest, so where several chains fan out we settle instead of cycling
      const steadiest = chains.reduce((a, c) => (since.get(c)! < since.get(a)! ? c : a));
      setHoverChainNow((cur) => (cur !== null && chains.includes(cur) ? cur : steadiest));
    }
  }, []);
  const hoverLegend = useCallback((chain: number | null) => {
    if (leaveTimer.current !== null) {
      window.clearTimeout(leaveTimer.current);
      leaveTimer.current = null;
    }
    setHoverChainNow(chain);
  }, []);
  const [pinnedChain, setPinnedChain] = useState<number | null>(null);
  const { data: flows } = useAsync(() => (runId !== null && focus ? api.flows(runId, focus) : null), [runId, focus]);
  const manual = useManualLayout(project && focus ? `arch|${project.root}|${focus}` : null);

  useEffect(() => {
    setPinnedChain(null);
    setHoverChainNow(null);
  }, [focus, runId]);

  const model = useMemo(() => {
    if (!project || !focus) return null;
    const focusNode = project.nodes[focus];
    const focusAnc = ancestry(project, focus);
    // with "only code this run used", what the run did not touch is left out
    const items = new Set(focusNode.children.filter((c) => project.nodes[c]?.kind !== "lambda" && (!used || used.has(c))));
    const ghosts = new Set<string>();
    const edges: ViewEdge[] = [];
    const runtimePairs = new Set<string>();
    for (const e of flows?.edges ?? []) {
      for (const id of [e.source, e.target]) if (!items.has(id) && project.nodes[id]) ghosts.add(id);
      runtimePairs.add(`${e.source}→${e.target}`);
      edges.push({ source: e.source, target: e.target, chain: e.chain, count: e.count, pairs: e.pairs, callIds: e.call_ids });
    }
    // static edges only where nothing was observed at runtime
    const statics = new Map<string, ViewEdge>();
    for (const e of project.call_edges) {
      const rs = representative(project, focusAnc, e.source);
      const rt = representative(project, focusAnc, e.target);
      if (!rs || !rt || rs === rt || rs === focus || rt === focus) continue;
      if (used && (!used.has(rs) || !used.has(rt))) continue;
      if (!items.has(rs) && !items.has(rt)) continue;
      const key = `${rs}→${rt}`;
      if (runtimePairs.has(key)) continue;
      if (!items.has(rs)) ghosts.add(rs);
      if (!items.has(rt)) ghosts.add(rt);
      let s = statics.get(key);
      if (!s) statics.set(key, (s = { source: rs, target: rt, chain: null, count: 0, pairs: [], callIds: [] }));
      s.pairs.push([e.source, e.target]);
    }
    edges.push(...statics.values());
    return { items: [...items], ghosts: [...ghosts], edges, chains: flows?.chains ?? [] };
  }, [project, focus, flows, used]);

  useEffect(() => {
    if (!model || !project) return;
    let cancelled = false;
    setPositions(null);
    const ids = [...model.items, ...model.ghosts];
    const lnodes = ids.map((id) => {
      const n = project.nodes[id];
      const sub = (n.signature ?? "").length;
      const width = Math.min(320, Math.max(180, textWidth(displayName(n), 8.4) + 60, Math.min(sub, 40) * 6.6 + 24));
      const lines = Math.ceil((sub * 6.6) / (width - 24)) || 1;
      return { id, width, height: 58 + 14 * Math.min(3, lines) };
    });
    setSizes(Object.fromEntries(lnodes.map((n) => [n.id, { width: n.width, height: n.height }])));
    const unique = new Map<string, { source: string; target: string }>();
    for (const e of model.edges) unique.set(`${e.source}→${e.target}`, e);
    layout(lnodes, [...unique.values()].map((e, i) => ({ id: `e${i}`, ...e })), "RIGHT")
      .then((p) => !cancelled && setPositions(p))
      .catch(() => !cancelled && setPositions({}));
    return () => {
      cancelled = true;
    };
  }, [model, project]);

  const shownIds = useMemo(() => new Set(model ? [...model.items, ...model.ghosts] : []), [model]);
  // Selecting the node that was just opened must not grey out its children:
  // only dim when the selected node is visible in this graph.
  const selectedId = selection?.type === "node" && shownIds.has(selection.id) ? selection.id : null;
  // a clicked edge stays highlighted while the inspector shows its calls
  const selEdge = selection?.type === "edge" && shownIds.has(selection.from) && shownIds.has(selection.to) ? selection : null;
  const selFrom = selEdge?.from ?? null, selTo = selEdge?.to ?? null;
  const activeChain = pinnedChain ?? hoverChain ?? selEdge?.chain ?? null;
  const isSelEdge = (e: { source: string; target: string }) => e.source === selFrom && e.target === selTo;

  const highlight = useMemo(() => {
    if (!model) return null;
    if (activeChain !== null) {
      const s = new Set<string>();
      for (const e of model.edges) if (e.chain === activeChain) { s.add(e.source); s.add(e.target); }
      return s;
    }
    if (selFrom && selTo) return new Set([selFrom, selTo]);
    if (selectedId) {
      const s = new Set([selectedId]);
      for (const e of model.edges) {
        if (e.source === selectedId) s.add(e.target);
        if (e.target === selectedId) s.add(e.source);
      }
      return s;
    }
    return null;
  }, [model, activeChain, selectedId, selFrom, selTo]);

  if (!project || !focus || !model) return null;
  if (!positions) return <div className="center-msg">Laying out…</div>;
  if (model.items.length === 0) {
    return <div className="center-msg">Nothing inside {displayName(project.nodes[focus])}.</div>;
  }

  const nodes: Node<ItemData>[] = [...model.items, ...model.ghosts].map((id) => {
    const st = descendantsStats(project, id, overview);
    return {
      id,
      type: "item",
      position: manual.place(id, positions[id]),
      // sizes from the layout, so the minimap can draw boxes before measuring
      initialWidth: sizes[id]?.width,
      initialHeight: sizes[id]?.height,
      data: {
        node: project.nodes[id],
        ghost: model.ghosts.includes(id),
        calls: st.calls,
        time: st.time,
        errors: st.errors,
        childCount: project.nodes[id].children.filter((c) => project.nodes[c]?.kind !== "lambda").length,
        dim: highlight !== null && !highlight.has(id),
        selected: id === selectedId,
      },
    };
  });

  // spread parallel edges between the same two nodes
  const groups = new Map<string, number[]>();
  model.edges.forEach((e, i) => {
    const k = [e.source, e.target].sort().join("↔");
    groups.set(k, [...(groups.get(k) ?? []), i]);
  });
  const maxCount = Math.max(1, ...model.edges.map((e) => e.count));
  const edges: Edge<FlowEdgeData>[] = model.edges.map((e, i) => {
    const k = [e.source, e.target].sort().join("↔");
    const group = groups.get(k)!;
    const pos = group.indexOf(i);
    const offset = (pos - (group.length - 1) / 2) * 14;
    const runtime = e.chain !== null;
    const color = runtime ? chainColor(e.chain!) : STATIC;
    let dim = false;
    if (activeChain !== null) dim = e.chain !== activeChain;
    else if (selFrom) dim = !isSelEdge(e);
    else if (selectedId) dim = e.source !== selectedId && e.target !== selectedId;
    return {
      id: `e${i}`,
      type: "flow",
      source: e.source,
      target: e.target,
      data: {
        color,
        width: runtime ? 1.6 + 2.6 * Math.log1p(e.count) / Math.log1p(maxCount) : 1.2,
        offset,
        label: runtime ? `${chainLetter(e.chain!)} · ${e.count.toLocaleString()}×` : null,
        dashed: !runtime,
        dim,
        emphasis: activeChain !== null ? e.chain === activeChain : isSelEdge(e),
        edge: e,
      },
      markerEnd: { type: MarkerType.ArrowClosed, color, width: 16, height: 16 },
      className: runtime ? `chain-${e.chain}` : undefined,
    };
  });

  return (
    <div
      className="arch-wrap"
      onPointerMove={(ev) => {
        // the legend sets the hovered chain itself
        if (!(ev.target as Element).closest(".chain-legend")) hoverChainsAt(ev.clientX, ev.clientY);
      }}
      onPointerLeave={() => hoverLegend(null)}
    >
      <ReactFlow
        key={focus}
        nodes={nodes}
        edges={edges}
        nodeTypes={nodeTypes}
        edgeTypes={edgeTypes}
        fitView
        fitViewOptions={{ padding: 0.15, maxZoom: 1.2 }}
        minZoom={0.05}
        nodesConnectable={false}
        onNodesChange={manual.onNodesChange}
        onNodeDragStop={manual.onNodeDragStop}
        onNodeClick={(_, n) => select({ type: "node", id: n.id })}
        onNodeDoubleClick={(_, n) => {
          const pn = project.nodes[n.id];
          if (pn.children.length || isFlowKind(pn.kind)) setFocus(n.id);
        }}

        onEdgeClick={(_, e) => {
          const ve = (e.data as unknown as { edge: ViewEdge }).edge;
          select({
            type: "edge",
            pairs: ve.pairs,
            from: ve.source,
            to: ve.target,
            callIds: ve.chain !== null ? ve.callIds : undefined,
            chain: ve.chain ?? undefined,
          });
        }}
        onPaneClick={() => {
          select(null);
          setPinnedChain(null);
        }}
        proOptions={{ hideAttribution: true }}
      >
        <Background color="#2a2e36" gap={22} />
        <Controls showInteractive={false} />
        <ResetLayoutButton visible={manual.hasManual} reset={manual.reset} />
        <MiniMap
          pannable
          zoomable
          nodeColor={(n) => ((n.data as ItemData).ghost ? "#4b5260" : "#7d8796")}
          nodeBorderRadius={4}
          bgColor="#16181d"
          maskColor="rgba(15,17,21,0.55)"
        />
      </ReactFlow>
      <ChainLegend
        chains={model.chains}
        project={project}
        active={activeChain}
        pinned={pinnedChain}
        onHover={hoverLegend}
        onPin={(i) => setPinnedChain((p) => (p === i ? null : i))}
      />
    </div>
  );
}
