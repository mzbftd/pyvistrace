import { createContext, useCallback, useContext, useEffect, useMemo, useRef, useState, type ReactNode } from "react";
import { api, type Overview, type Project, type Run, type ValueSummary } from "./api";
import { ancestry } from "./format";

export type Selection =
  | { type: "node"; id: string }
  | { type: "call"; id: number }
  | { type: "edge"; pairs: [string, string][]; from: string; to: string; callIds?: number[]; chain?: number }
  | { type: "value"; value: ValueSummary; title: string }
  | null;

interface AppState {
  project: Project | null;
  error: string | null;
  runs: Run[];
  runId: number | null;
  setRunId: (id: number | null) => void;
  overview: Overview | null;
  /** Node shown in the main canvas. */
  focus: string | null;
  setFocus: (id: string) => void;
  selection: Selection;
  select: (s: Selection) => void;
  /** Call whose line steps are shown in the function view. */
  activeCall: number | null;
  setActiveCall: (id: number | null) => void;
  stepIdx: number;
  setStepIdx: (i: number) => void;
  /** For modules: show the module's own code as a flow instead of its contents. */
  codeView: boolean;
  setCodeView: (v: boolean) => void;
  /** Opens a call: focuses its function, selects it and activates its steps. */
  /** Open a call (its function in the canvas, selected) at a step, default the first. */
  openCall: (callId: number, nodeId: string, step?: number) => void;
  reload: () => void;
  /** Show only the code the selected run used (`serve --used`). */
  usedOnly: boolean;
  setUsedOnly: (v: boolean) => void;
  /** Nodes the selected run used, with their ancestors; null when not filtering. */
  used: Set<string> | null;
}

const Ctx = createContext<AppState | null>(null);

export function useApp(): AppState {
  const v = useContext(Ctx);
  if (!v) throw new Error("useApp outside provider");
  return v;
}

/**
 * Where to start: the root, but stepping through folders that hold nothing
 * except one other folder (src/ layouts, a single package) or one module
 * (single-file projects), so the first view shows something to choose from.
 */
function startFocus(p: Project): string {
  let id = p.root_id;
  for (let guard = 0; guard < 20; guard++) {
    const n = p.nodes[id];
    const kids = n.children.filter((c) => p.nodes[c]?.kind !== "lambda");
    if (n.kind !== "directory" || kids.length !== 1) break;
    id = kids[0]; // a lone sub-folder, or a single-file project's module
    if (p.nodes[id].kind !== "directory") break;
  }
  return id;
}

/** Nodes with recorded calls in a run, and everything above them. */
function usedNodes(p: Project, o: Overview): Set<string> {
  const s = new Set<string>();
  for (const [id, st] of Object.entries(o.node_stats)) {
    if (!st.calls || !p.nodes[id]) continue;
    for (const a of ancestry(p, id)) s.add(a);
  }
  return s;
}

/** The deepest node above everything the run used: where its code lives. */
function usedFocus(p: Project, used: Set<string>): string | null {
  let id = p.root_id;
  if (!used.has(id)) return null;
  for (let guard = 0; guard < 50; guard++) {
    const n = p.nodes[id];
    if (n.kind !== "directory") break; // stop at the module: it shows its functions
    const kids = n.children.filter((c) => used.has(c));
    if (kids.length !== 1) break;
    id = kids[0];
  }
  return id;
}

function readHash(): { focus?: string; call?: number; used: boolean } {
  const h = new URLSearchParams(location.hash.slice(1));
  const call = h.get("call");
  return { focus: h.get("focus") ?? undefined, call: call ? Number(call) : undefined, used: h.get("used") === "1" };
}

export function AppProvider({ children }: { children: ReactNode }) {
  const [project, setProject] = useState<Project | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [runs, setRuns] = useState<Run[]>([]);
  const [runId, setRunId] = useState<number | null>(null);
  const [overview, setOverview] = useState<Overview | null>(null);
  const initial = readHash();
  const [focus, setFocusRaw] = useState<string | null>(initial.focus ?? null);
  const [selection, select] = useState<Selection>(initial.call ? { type: "call", id: initial.call } : null);
  const [activeCall, setActiveCall] = useState<number | null>(initial.call ?? null);
  const [stepIdx, setStepIdx] = useState(0);
  // a link to a call shows that call's code, also for module-level calls
  const [codeView, setCodeView] = useState(initial.call !== undefined);
  const [reloadKey, setReloadKey] = useState(0);
  const [usedOnly, setUsedOnly] = useState(initial.used);
  // `serve --used` without a focus: open where the run's code is, once
  const autoFocus = useRef(initial.used && !initial.focus && initial.call === undefined);

  useEffect(() => {
    let cancelled = false;
    Promise.all([api.project(reloadKey > 0), api.runs()])
      .then(([p, r]) => {
        if (cancelled) return;
        setProject(p);
        setRuns(r);
        setRunId((cur) => (cur !== null && r.some((x) => x.id === cur) ? cur : r[0]?.id ?? null));
        setFocusRaw((f) => (f && p.nodes[f] ? f : startFocus(p)));
        setError(null);
      })
      .catch((e) => !cancelled && setError(String(e.message ?? e)));
    return () => {
      cancelled = true;
    };
  }, [reloadKey]);

  // notice runs recorded while the page is open (pyvistrace run in another terminal)
  useEffect(() => {
    const key = (r: Run[]) => r.map((x) => `${x.id}:${x.status}:${x.n_calls}`).join(",");
    const timer = setInterval(() => {
      if (document.hidden) return;
      api
        .runs()
        .then((r) => {
          setRuns((prev) => (key(prev) === key(r) ? prev : r));
          // nothing was shown yet: show the first recording right away
          setRunId((cur) => cur ?? r[0]?.id ?? null);
        })
        .catch(() => {});
    }, 4000);
    return () => clearInterval(timer);
  }, []);

  useEffect(() => {
    setOverview(null);
    if (runId === null) return;
    api.overview(runId).then(setOverview).catch(() => setOverview(null));
  }, [runId]);

  // links and back/forward navigation change the hash
  useEffect(() => {
    const onHash = () => {
      const h = readHash();
      if (h.focus) setFocusRaw(h.focus);
      setActiveCall(h.call ?? null);
      setCodeView(h.call !== undefined);
      setStepIdx(0);
      select(h.call ? { type: "call", id: h.call } : h.focus ? { type: "node", id: h.focus } : null);
    };
    window.addEventListener("hashchange", onHash);
    return () => window.removeEventListener("hashchange", onHash);
  }, []);

  useEffect(() => {
    const h = new URLSearchParams();
    if (focus) h.set("focus", focus);
    if (activeCall !== null) h.set("call", String(activeCall));
    if (usedOnly) h.set("used", "1");
    history.replaceState(null, "", `#${h.toString()}`);
  }, [focus, activeCall, usedOnly]);

  const used = useMemo(
    () => {
      if (!usedOnly || !project || !overview) return null;
      const s = usedNodes(project, overview);
      return s.size ? s : null; // a run without calls: nothing to narrow down to
    },
    [usedOnly, project, overview],
  );
  useEffect(() => {
    if (!autoFocus.current || !project || !used) return;
    autoFocus.current = false;
    const f = usedFocus(project, used);
    if (f) setFocusRaw(f);
  }, [project, used]);

  const setFocus = useCallback((id: string) => {
    setFocusRaw(id);
    setActiveCall(null);
    setStepIdx(0);
    setCodeView(false);
  }, []);

  const openCall = useCallback((callId: number, nodeId: string, step = 0) => {
    setFocusRaw(nodeId);
    setCodeView(true); // a module call means its module-level code
    setActiveCall(callId);
    setStepIdx(step);
    select({ type: "call", id: callId });
  }, []);

  const value = useMemo<AppState>(
    () => ({
      project, error, runs, runId, setRunId, overview, focus, setFocus, selection, select,
      activeCall, setActiveCall, stepIdx, setStepIdx, openCall, codeView, setCodeView,
      reload: () => setReloadKey((k) => k + 1),
      usedOnly, setUsedOnly, used,
    }),
    [project, error, runs, runId, overview, focus, setFocus, selection, activeCall, stepIdx, openCall, codeView, usedOnly, used],
  );
  return <Ctx.Provider value={value}>{children}</Ctx.Provider>;
}
