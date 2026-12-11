// Typed access to the pyvistrace HTTP API.

export type NodeKind = "directory" | "module" | "class" | "function" | "lambda";

export interface PNode {
  id: string;
  kind: NodeKind;
  name: string;
  parent: string | null;
  children: string[];
  file?: string;
  lineno?: number;
  end_lineno?: number;
  start_lineno?: number;
  qualname?: string;
  module?: string;
  signature?: string;
  doc?: string;
  decorators?: string[];
  is_async?: boolean;
}

export interface CallEdge {
  source: string;
  target: string;
  lines?: number[];
  kind?: string;
  count?: number;
}

export interface Project {
  root: string;
  root_id: string;
  nodes: Record<string, PNode>;
  call_edges: CallEdge[];
  errors: Record<string, string>;
}

export interface CfgNode {
  id: string;
  kind: string;
  label: string;
  lineno?: number;
  end_lineno?: number;
}

export interface Cfg {
  nodes: CfgNode[];
  edges: { source: string; target: string; label: string | null }[];
  lineno: number;
  end_lineno: number;
}

/** Where a name used in the code is defined (hover help). Fields depend on `kind`. */
export interface SymbolInfo {
  kind: "param" | "local" | "closure" | "function" | "method" | "class" | "module" | "attribute" | "import" | "global" | "builtin";
  name?: string;
  /** project node to open */
  target?: string;
  file?: string;
  line?: number;
  /** lines where a variable is assigned */
  lines?: number[];
  signature?: string;
  doc?: string;
  annotation?: string;
  default?: string;
  star?: string;
  /** enclosing function of a closure variable */
  scope?: string;
  /** class of a local, when evident */
  type?: string;
  type_target?: string;
  /** attribute: [method, line] where it is assigned */
  places?: [string, number][];
  class?: string;
  via_import?: number;
}

export interface NodeDetail extends PNode {
  source?: { start: number; lines: string[] };
  cfg?: Cfg;
  line_hits?: Record<string, number>;
  /** dotted name -> definition, as meant in the node's own scope */
  symbols?: Record<string, SymbolInfo>;
  /** line -> dotted name -> definition, where a nested function means something else */
  by_line?: Record<string, Record<string, SymbolInfo>>;
}

export interface Run {
  id: number;
  started: number;
  ended: number | null;
  argv: string[];
  cwd: string;
  root: string;
  python: string;
  backend: string;
  status: string;
  error: string | null;
  stats: Record<string, unknown>;
  n_calls: number;
}

export interface FlowChain {
  index: number;
  source: string | null;
  target: string;
  calls: number;
}

export interface FlowEdge {
  source: string;
  target: string;
  chain: number;
  count: number;
  pairs: [string, string][];
  call_ids: number[];
}

export interface Flows {
  chains: FlowChain[];
  edges: FlowEdge[];
}

export interface NodeStat {
  calls: number;
  total_time: number;
  errors: number;
}

export interface Overview {
  node_stats: Record<string, NodeStat>;
  edges: CallEdge[];
  total_calls: number;
}

/** Short form of a value, as embedded in calls and steps. */
export interface ValueSummary {
  id: number;
  kind: string;
  type: string;
  repr: string;
  shape?: number[];
  dtype?: string;
  len?: number;
  device?: string;
  thumb?: number;
}

export interface Call {
  id: number;
  run_id: number;
  parent_id: number | null;
  node_id: string;
  qualname: string;
  file: string;
  line: number;
  depth: number;
  thread: string;
  kind: string;
  seq_start: number;
  seq_end: number;
  t_start: number;
  t_end: number;
  duration: number | null;
  args: { name: string; value: ValueSummary | null }[];
  ret: ValueSummary | null;
  exc: ValueSummary | null;
  yielded: number | null;
  n_steps: number;
  truncated: number;
  n_children?: number;
  path?: { id: number; node_id: string; qualname: string }[];
}

export interface Step {
  idx: number;
  line: number;
  seq: number;
  changes: { name: string; value: ValueSummary | null }[];
}

export interface StepsResponse {
  steps: Step[];
  children: { id: number; node_id: string; qualname: string; seq_start: number; ret: number | null; exc: number | null }[];
}

/** Full value snapshot (recursive). Fields depend on `kind`. */
export interface ValueData {
  id?: number;
  kind: string;
  type: string;
  repr: string;
  // fields depend on `kind`; typed loosely on purpose
  [key: string]: any;
}

export interface ValueUse {
  call_id: number;
  role: "arg" | "ret" | "exc" | "local";
  name: string | null;
  step: number | null;
  node_id: string;
  qualname: string;
  seq_start: number;
  file: string;
}

export interface RenderInfo {
  mode: string;
  view?: string;
  cmap?: string;
  vmin?: number;
  vmax?: number;
  width: number;
  height: number;
  shape: number[];
  tiles?: number;
  cols?: number;
  tile_w?: number;
  tile_h?: number;
  gap?: number;
  scale?: string;
}

async function get<T>(url: string): Promise<T> {
  const r = await fetch(url);
  if (!r.ok) {
    let msg = `${r.status} ${r.statusText}`;
    try {
      const body = await r.json();
      if (body?.detail) msg = String(body.detail);
    } catch {
      /* not json */
    }
    throw new Error(msg);
  }
  return r.json() as Promise<T>;
}

const q = (params: Record<string, string | number | boolean | undefined | null>) => {
  const s = new URLSearchParams();
  for (const [k, v] of Object.entries(params)) if (v !== undefined && v !== null) s.set(k, String(v));
  const str = s.toString();
  return str ? `?${str}` : "";
};

const valueCache = new Map<number, Promise<ValueData>>();

export const api = {
  info: () => get<{ version: string; root: string; db: string; has_trace: boolean }>("/api/info"),
  project: (refresh = false) => get<Project>(`/api/project${q({ refresh: refresh || undefined })}`),
  node: (id: string, run?: number | null) => get<NodeDetail>(`/api/node${q({ id, run })}`),
  runs: () => get<Run[]>("/api/runs"),
  overview: (run: number) => get<Overview>(`/api/runs/${run}/overview`),
  calls: (run: number, opts: { node?: string; parent?: number; root?: boolean; limit?: number; offset?: number; q?: string }) =>
    get<{ items: Call[]; total: number | null }>(`/api/runs/${run}/calls${q(opts)}`),
  edgeCalls: (run: number, source: string, target: string) =>
    get<Call[]>(`/api/runs/${run}/edge${q({ source, target })}`),
  flows: (run: number, focus: string) => get<Flows>(`/api/runs/${run}/flows${q({ focus })}`),
  callsByIds: (ids: number[]) => get<Call[]>(`/api/calls${q({ ids: ids.join(",") })}`),
  call: (id: number) => get<Call>(`/api/calls/${id}`),
  steps: (id: number) => get<StepsResponse>(`/api/calls/${id}/steps`),
  value: (id: number) => {
    let p = valueCache.get(id);
    if (!p) {
      p = get<ValueData>(`/api/values/${id}`);
      p.catch(() => valueCache.delete(id));
      valueCache.set(id, p);
    }
    return p;
  },
  valueUses: (id: number, run: number) =>
    get<{ items: ValueUse[]; truncated: boolean }>(`/api/values/${id}/uses${q({ run })}`),
  blobUrl: (id: number) => `/api/blobs/${id}`,
  async render(blob: number, sel: string, mode: string, cmap: string, channelAxis?: number | null, bgr?: boolean) {
    const r = await fetch(`/api/arrays/${blob}/render${q({ sel, mode, cmap, channel_axis: channelAxis, bgr: bgr || undefined })}`);
    if (!r.ok) {
      const body = await r.json().catch(() => null);
      throw new Error(body?.detail ?? `${r.status}`);
    }
    const info = JSON.parse(r.headers.get("X-Render-Info") ?? "{}") as RenderInfo;
    const url = URL.createObjectURL(await r.blob());
    return { url, info };
  },
  cells: (blob: number, sel: string) =>
    get<{ shape: number[]; values: (number | string | boolean)[]; truncated: boolean }>(
      `/api/arrays/${blob}/cells${q({ sel })}`,
    ),
};
