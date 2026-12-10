import ELK from "elkjs/lib/elk.bundled.js";
import type { ElkNode } from "elkjs/lib/elk-api";

const elk = new ELK();

export interface LayoutNode {
  id: string;
  width: number;
  height: number;
}
export interface LayoutEdge {
  id: string;
  source: string;
  target: string;
}

export async function layout(
  nodes: LayoutNode[],
  edges: LayoutEdge[],
  direction: "RIGHT" | "DOWN",
  opts: Record<string, string> = {},
): Promise<Record<string, { x: number; y: number }>> {
  const real = edges.filter((e) => e.source !== e.target);
  const linked = new Set(real.flatMap((e) => [e.source, e.target]));
  const connected = nodes.filter((n) => linked.has(n.id));
  // Nodes without any edge: ELK would string them out in one long row, which
  // makes "fit view" shrink everything. They go into a grid below instead.
  const isolated = nodes.filter((n) => !linked.has(n.id));
  const out: Record<string, { x: number; y: number }> = {};
  let bottom = 0;
  let right = 0;
  if (connected.length) {
    const res = await elk.layout({
      id: "root",
      layoutOptions: {
        "elk.algorithm": "layered",
        "elk.direction": direction,
        "elk.layered.spacing.nodeNodeBetweenLayers": direction === "DOWN" ? "34" : "140",
        "elk.spacing.nodeNode": direction === "DOWN" ? "26" : "28",
        "elk.layered.nodePlacement.strategy": "BRANDES_KOEPF",
        "elk.layered.crossingMinimization.strategy": "LAYER_SWEEP",
        "elk.edgeRouting": "SPLINES",
        "elk.separateConnectedComponents": "true",
        "elk.spacing.componentComponent": "60",
        ...opts,
      },
      children: connected.map((n) => ({ id: n.id, width: n.width, height: n.height })),
      edges: real.map((e) => ({ id: e.id, sources: [e.source], targets: [e.target] })),
    });
    for (const c of res.children ?? []) {
      out[c.id] = { x: c.x ?? 0, y: c.y ?? 0 };
      bottom = Math.max(bottom, (c.y ?? 0) + (c.height ?? 0));
      right = Math.max(right, (c.x ?? 0) + (c.width ?? 0));
    }
  }
  if (isolated.length) {
    const gap = 24;
    const cellW = Math.max(...isolated.map((n) => n.width)) + gap;
    const cellH = Math.max(...isolated.map((n) => n.height)) + gap;
    // about as wide as the connected part, and never a single long row
    const byRatio = Math.ceil(Math.sqrt((isolated.length * cellH * 1.6) / cellW));
    const cols = Math.max(1, Math.min(isolated.length, Math.max(byRatio, Math.floor(right / cellW))));
    const top = connected.length ? bottom + 80 : 0;
    isolated.forEach((n, i) => {
      out[n.id] = { x: (i % cols) * cellW, y: top + Math.floor(i / cols) * cellH };
    });
  }
  return out;
}
export interface RoutedEdge extends LayoutEdge {
  label?: string | null;
}

export interface Route {
  points: { x: number; y: number }[];
  label?: { x: number; y: number; width: number; height: number };
}

export const LABEL_H = 15;
export const labelWidth = (text: string) => Math.ceil(text.length * 6.3) + 10;

/**
 * Layered top-down layout for control-flow graphs, with ELK's orthogonal
 * edge routes and label positions. Nodes are kept in the given order: edges
 * that go against it (loop back edges) become feedback edges routed around
 * the side instead of turning the drawing upside down.
 */
export async function layoutFlow(
  nodes: (LayoutNode & { first?: boolean; last?: boolean })[],
  edges: RoutedEdge[],
): Promise<{ nodes: Record<string, { x: number; y: number }>; routes: Record<string, Route> }> {
  const constraint = (n: { first?: boolean; last?: boolean }): Record<string, string> =>
    n.first
      ? { "elk.layered.layering.layerConstraint": "FIRST" }
      : n.last
        ? { "elk.layered.layering.layerConstraint": "LAST" }
        : {};
  const graph: ElkNode = {
    id: "root",
    layoutOptions: {
      "elk.algorithm": "layered",
      "elk.direction": "DOWN",
      "elk.edgeRouting": "ORTHOGONAL",
      "elk.layered.considerModelOrder.strategy": "NODES_AND_EDGES",
      "elk.layered.cycleBreaking.strategy": "MODEL_ORDER",
      "elk.layered.feedbackEdges": "true",
      "elk.layered.nodePlacement.strategy": "NETWORK_SIMPLEX",
      "elk.layered.spacing.nodeNodeBetweenLayers": "30",
      "elk.layered.spacing.edgeNodeBetweenLayers": "16",
      "elk.layered.spacing.edgeEdgeBetweenLayers": "10",
      "elk.spacing.nodeNode": "30",
      "elk.spacing.edgeNode": "16",
      "elk.spacing.edgeEdge": "10",
      "elk.spacing.edgeLabel": "4",
      "elk.edgeLabels.placement": "CENTER",
      "elk.layered.edgeLabels.sideSelection": "SMART_DOWN",
      "elk.layered.mergeEdges": "false",
    },
    children: nodes.map((n) => ({
      id: n.id,
      width: n.width,
      height: n.height,
      layoutOptions: constraint(n),
    })),
    edges: edges.map((e) => ({
      id: e.id,
      sources: [e.source],
      targets: [e.target],
      labels: e.label ? [{ id: `${e.id}_l`, text: e.label, width: labelWidth(e.label), height: LABEL_H }] : [],
    })),
  };
  const res = await elk.layout(graph);
  const out: Record<string, { x: number; y: number }> = {};
  for (const c of res.children ?? []) out[c.id] = { x: c.x ?? 0, y: c.y ?? 0 };
  const routes: Record<string, Route> = {};
  for (const e of (res.edges ?? []) as {
    id: string;
    sections?: { startPoint: { x: number; y: number }; endPoint: { x: number; y: number }; bendPoints?: { x: number; y: number }[] }[];
    labels?: { x?: number; y?: number; width?: number; height?: number }[];
  }[]) {
    const s = e.sections?.[0];
    if (!s) continue;
    const l = e.labels?.[0];
    routes[e.id] = {
      points: [s.startPoint, ...(s.bendPoints ?? []), s.endPoint],
      label: l && l.x !== undefined ? { x: l.x, y: l.y ?? 0, width: l.width ?? 0, height: l.height ?? LABEL_H } : undefined,
    };
  }
  return { nodes: out, routes };
}

/** Rough text width for monospace/UI fonts, to size nodes before layout. */
export function textWidth(text: string, charPx = 7.4): number {
  return Math.ceil(text.length * charPx);
}
