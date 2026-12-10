import type { NodeKind, PNode, Project } from "./api";

export function fmtNum(v: number | null | undefined, digits = 4): string {
  if (v === null || v === undefined || Number.isNaN(v)) return "–";
  if (Number.isInteger(v) && Math.abs(v) < 1e12) return v.toLocaleString("en-US");
  const a = Math.abs(v);
  if (a !== 0 && (a < 1e-3 || a >= 1e6)) return v.toExponential(digits - 1);
  return Number(v.toPrecision(digits)).toString();
}

export function fmtDuration(sec: number | null | undefined): string {
  if (sec === null || sec === undefined) return "–";
  if (sec < 1e-3) return `${(sec * 1e6).toFixed(0)} µs`;
  if (sec < 1) return `${(sec * 1e3).toFixed(1)} ms`;
  return `${sec.toFixed(2)} s`;
}

export function fmtBytes(n: number): string {
  if (n < 1024) return `${n} B`;
  if (n < 1024 ** 2) return `${(n / 1024).toFixed(1)} KB`;
  if (n < 1024 ** 3) return `${(n / 1024 ** 2).toFixed(1)} MB`;
  return `${(n / 1024 ** 3).toFixed(2)} GB`;
}

export const KIND_ICON: Record<NodeKind | string, string> = {
  directory: "▣",
  module: "◧",
  class: "◆",
  function: "ƒ",
  lambda: "λ",
};

export const KIND_LABEL: Record<string, string> = {
  directory: "package",
  module: "module",
  class: "class",
  function: "function",
  lambda: "lambda",
};

export function displayName(n: PNode): string {
  if (n.kind === "directory") return n.parent ? n.name + "/" : n.name;
  if (n.kind === "module") return n.file?.split("/").pop() ?? n.name;
  return n.name;
}

/** ids from the root down to `id` (inclusive). */
export function ancestry(project: Project, id: string): string[] {
  const out: string[] = [];
  let cur: string | null = id;
  while (cur && project.nodes[cur]) {
    out.unshift(cur);
    cur = project.nodes[cur].parent;
  }
  return out;
}

/** Closest node that exists for a possibly dynamic runtime node id. */
export function resolveNode(project: Project, id: string): string | null {
  if (project.nodes[id]) return id;
  const mod = id.split(":")[0];
  return project.nodes[mod] ? mod : null;
}

/**
 * Whether the canvas shows a node's own code as a control-flow graph:
 * always for functions; for modules when asked to, or when the module has no
 * functions or classes to show (a plain script).
 */
export function showsCode(project: Project, id: string, codeView: boolean): boolean {
  const n = project.nodes[id];
  if (!n) return false;
  if (isFlowKind(n.kind)) return true;
  if (n.kind !== "module") return false;
  return codeView || !n.children.some((c) => project.nodes[c]?.kind !== "lambda");
}

/** The function-like node a call belongs to (for opening its flow view). */
export function isFlowKind(kind: string | undefined) {
  return kind === "function" || kind === "lambda";
}

/** Human label for a recorded call: module and class bodies get named. */
export function callLabel(project: Project | null, c: { qualname: string; node_id: string; file?: string }): string {
  if (c.qualname === "<module>") return `module ${c.file ?? c.node_id}`;
  const n = project?.nodes[c.node_id];
  if (n?.kind === "class") return `class ${c.qualname} (body)`;
  return c.qualname;
}

/** What kind of segment a recorded call is, beyond a plain call. */
export function callTag(c: { kind: string; yielded?: number | null; exc?: { type: string } | null; ret?: unknown }): string | null {
  if (c.exc?.type === "GeneratorExit") return "closed";
  if (c.kind === "resume") return c.yielded ? "resumed → yield" : "resumed";
  if (c.yielded) return "yield";
  if (c.ret === null && !c.exc) return "unfinished"; // program ended inside the call
  return null;
}

export function shortType(t: string): string {
  const parts = t.split(".");
  return parts.length > 2 ? parts.slice(-1)[0] : t;
}
