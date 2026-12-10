import { useEffect, useMemo, useState } from "react";
import {
  Background, Controls, Handle, MarkerType, MiniMap, Position, ReactFlow,
  type Edge, type Node, type NodeProps,
} from "@xyflow/react";
import type { PNode, Project, Overview } from "../api";
import { useApp } from "../state";
import { KIND_ICON, KIND_LABEL, ancestry, displayName, fmtDuration, isFlowKind, resolveNode } from "../format";
import { layout, textWidth } from "./layout";

const RUNTIME = "#338ced";
const STATIC = "#6b7280";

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
      title={n.doc ?? n.id}
    >
      <Handle type="target" position={Position.Left} />
      <div className="arch-node-head">
        <span className="kind-icon">{KIND_ICON[n.kind]}</span>
        <span className="arch-name">{displayName(n)}</span>
      </div>
      <div className="arch-sub">{sub.length > 48 ? sub.slice(0, 47) + "…" : sub}</div>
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

const nodeTypes = { item: ItemNode };

interface Lifted {
  source: string;
  target: string;
  count: number;
  isStatic: boolean;
  pairs: Map<string, [string, string]>;
}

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

export function ArchitectureView() {
  const { project, focus, overview, setFocus, select, selection } = useApp();
  const [positions, setPositions] = useState<Record<string, { x: number; y: number }> | null>(null);

  const model = useMemo(() => {
    if (!project || !focus) return null;
    const focusNode = project.nodes[focus];
    const focusAnc = ancestry(project, focus);
    const items = new Set(focusNode.children.filter((c) => project.nodes[c]?.kind !== "lambda"));
    const lifted = new Map<string, Lifted>();
    const ghosts = new Set<string>();
    const add = (s: string, t: string, count: number, isStatic: boolean) => {
      const rs = representative(project, focusAnc, s);
      const rt = representative(project, focusAnc, t);
      if (!rs || !rt || rs === rt) return;
      const sIn = items.has(rs), tIn = items.has(rt);
      if (!sIn && !tIn) return;
      if (rs === focus || rt === focus) return;
      if (!sIn) ghosts.add(rs);
      if (!tIn) ghosts.add(rt);
      const key = `${rs}→${rt}`;
      let e = lifted.get(key);
      if (!e) {
        e = { source: rs, target: rt, count: 0, isStatic: false, pairs: new Map() };
        lifted.set(key, e);
      }
      e.count += count;
      e.isStatic ||= isStatic;
      e.pairs.set(`${s}→${t}`, [s, t]);
    };
    for (const e of project.call_edges) add(e.source, e.target, 0, true);
    for (const e of overview?.edges ?? []) add(e.source, e.target, e.count ?? 0, false);
    return { items: [...items], ghosts: [...ghosts], edges: [...lifted.values()] };
  }, [project, focus, overview]);

  useEffect(() => {
    if (!model || !project) return;
    let cancelled = false;
    setPositions(null);
    const ids = [...model.items, ...model.ghosts];
    const lnodes = ids.map((id) => {
      const n = project.nodes[id];
      const sub = n.signature ?? "";
      return { id, width: Math.min(340, Math.max(170, textWidth(displayName(n), 8.4) + 60, textWidth(sub, 6.6) + 24)), height: 74 };
    });
    layout(lnodes, model.edges.map((e, i) => ({ id: `e${i}`, source: e.source, target: e.target })), "RIGHT")
      .then((p) => !cancelled && setPositions(p))
      .catch(() => !cancelled && setPositions({}));
    return () => {
      cancelled = true;
    };
  }, [model, project]);

  const selectedId = selection?.type === "node" ? selection.id : null;
  const connected = useMemo(() => {
    if (!selectedId || !model) return null;
    const s = new Set([selectedId]);
    for (const e of model.edges) {
      if (e.source === selectedId) s.add(e.target);
      if (e.target === selectedId) s.add(e.source);
    }
    return s;
  }, [selectedId, model]);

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
      position: positions[id] ?? { x: 0, y: 0 },
      data: {
        node: project.nodes[id],
        ghost: model.ghosts.includes(id),
        calls: st.calls,
        time: st.time,
        errors: st.errors,
        childCount: project.nodes[id].children.filter((c) => project.nodes[c]?.kind !== "lambda").length,
        dim: connected !== null && !connected.has(id),
        selected: id === selectedId,
      },
    };
  });
  const maxCount = Math.max(1, ...model.edges.map((e) => e.count));
  const edges: Edge[] = model.edges.map((e, i) => {
    const runtime = e.count > 0;
    const dim = connected !== null && !(connected.has(e.source) && connected.has(e.target) && (e.source === selectedId || e.target === selectedId));
    const color = runtime ? RUNTIME : STATIC;
    return {
      id: `e${i}`,
      source: e.source,
      target: e.target,
      label: runtime ? `${e.count.toLocaleString()}×` : undefined,
      data: { pairs: [...e.pairs.values()] },
      style: {
        stroke: color,
        strokeWidth: runtime ? 1.5 + 3 * Math.log1p(e.count) / Math.log1p(maxCount) : 1.2,
        strokeDasharray: runtime ? undefined : "5 4",
        opacity: dim ? 0.15 : 1,
      },
      labelStyle: { fill: "#d1d5db", fontSize: 11 },
      labelBgStyle: { fill: "#1f2228" },
      markerEnd: { type: MarkerType.ArrowClosed, color, width: 16, height: 16 },
      interactionWidth: 18,
    };
  });

  return (
    <ReactFlow
      key={focus}
      nodes={nodes}
      edges={edges}
      nodeTypes={nodeTypes}
      fitView
      fitViewOptions={{ padding: 0.15, maxZoom: 1.2 }}
      minZoom={0.05}
      nodesConnectable={false}
      onNodeClick={(_, n) => select({ type: "node", id: n.id })}
      onNodeDoubleClick={(_, n) => {
        const pn = project.nodes[n.id];
        if (pn.children.length || isFlowKind(pn.kind)) setFocus(n.id);
      }}
      onEdgeClick={(_, e) =>
        select({
          type: "edge",
          pairs: (e.data as { pairs: [string, string][] }).pairs,
          from: e.source,
          to: e.target,
        })
      }
      onPaneClick={() => select(null)}
      proOptions={{ hideAttribution: true }}
    >
      <Background color="#2a2e36" gap={22} />
      <Controls showInteractive={false} />
      <MiniMap
        pannable
        zoomable
        nodeColor={(n) => ((n.data as ItemData).ghost ? "#4b5260" : "#7d8796")}
        nodeBorderRadius={4}
        bgColor="#16181d"
        maskColor="rgba(15,17,21,0.55)"
      />
    </ReactFlow>
  );
}
