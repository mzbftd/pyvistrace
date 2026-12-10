import { useEffect, useRef, useState } from "react";
import { AppProvider, useApp } from "./state";
import { ArchitectureView } from "./graph/ArchitectureView";
import { FunctionView } from "./graph/FunctionView";
import { Sidebar } from "./panels/Sidebar";
import { Inspector } from "./panels/Inspector";
import { CallPanel } from "./panels/CallPanel";
import { KIND_ICON, ancestry, displayName, showsCode } from "./format";

function HelpButton() {
  const [open, setOpen] = useState(false);
  useEffect(() => {
    if (!open) return;
    const close = (e: KeyboardEvent) => e.key === "Escape" && setOpen(false);
    window.addEventListener("keydown", close);
    return () => window.removeEventListener("keydown", close);
  }, [open]);
  return (
    <>
      <button onClick={() => setOpen(!open)} title="how to use pygraph" className={open ? "on" : ""}>?</button>
      {open && (
        <div className="help" onClick={() => setOpen(false)}>
          <div className="help-box" onClick={(e) => e.stopPropagation()}>
            <h3>Using pygraph</h3>
            <dl>
              <dt>Double-click a box</dt><dd>open it: package → module → class → function</dd>
              <dt>Click a box</dt><dd>details, callers and callees on the right</dd>
              <dt>Click an arrow</dt><dd>every call along it, with arguments in and return value out</dd>
              <dt>Arrow colours</dt><dd>call chains: everything one incoming call caused in this view; hover the legend to highlight</dd>
              <dt>Drag boxes</dt><dd>arrange the view yourself; "Auto layout" restores it</dd>
              <dt>Click a recorded call (bottom)</dt><dd>step through it line by line with ← / → or the slider</dd>
              <dt>Click a source line</dt><dd>jump to its next execution</dd>
              <dt>Search above the calls</dt><dd>find calls by value: <code>7</code>, <code>n=7</code>, <code>ValueError</code></dd>
              <dt>Expand a value</dt><dd>arrays and tensors as images, objects as trees; below it, where the same value appears elsewhere</dd>
              <dt>history (on a local)</dt><dd>every value the variable had during the call</dd>
              <dt>Modules</dt><dd>"Code flow" steps through the module's top-level code</dd>
            </dl>
            <div className="muted">Record again with <code>pygraph run</code>; the page offers new runs by itself. Esc closes this.</div>
          </div>
        </div>
      )}
    </>
  );
}

function TopBar() {
  const { project, focus, setFocus, runs, runId, setRunId, reload, select } = useApp();
  const crumbs = project && focus ? ancestry(project, focus) : [];
  const run = runs.find((r) => r.id === runId);
  const newest = runs[0];
  const newer = newest && runId !== null && newest.id > runId && newest.status !== "running" ? newest : null;
  return (
    <header className="topbar">
      <span className="logo">pygraph</span>
      <nav className="crumbs">
        {crumbs.map((id, i) => {
          const n = project!.nodes[id];
          return (
            <span key={id}>
              {i > 0 && <span className="sep">›</span>}
              <button
                className={i === crumbs.length - 1 ? "crumb current" : "crumb"}
                onClick={() => {
                  setFocus(id);
                  select({ type: "node", id });
                }}
              >
                {KIND_ICON[n.kind]} {displayName(n)}
              </button>
            </span>
          );
        })}
      </nav>
      <div className="run-select">
        {runs.length > 0 ? (
          <>
            <select value={runId ?? ""} onChange={(e) => setRunId(Number(e.target.value))}>
              {runs.map((r) => (
                <option key={r.id} value={r.id}>
                  run {r.id}: {r.argv[0]?.split(/[\\/]/).pop()} · {new Date(r.started * 1000).toLocaleString()} · {r.n_calls.toLocaleString()} calls
                </option>
              ))}
            </select>
            {run && run.status !== "ok" && (
              <span className={`badge ${run.status === "error" ? "err" : ""}`} title={run.error ?? ""}>
                {run.status}
              </span>
            )}
            {run && Number(run.stats?.skipped_calls ?? 0) > 0 ? (
              <span
                className="badge"
                title={[
                  run.stats.skipped_depth ? `${run.stats.skipped_depth} calls nested deeper than ${run.stats.max_depth} (--max-depth)` : "",
                  run.stats.saturated ? `limit of ${run.stats.max_calls} calls reached (--max-calls)` : "",
                ].filter(Boolean).join("; ")}
              >
                {Number(run.stats.skipped_calls).toLocaleString()} calls not recorded
              </span>
            ) : null}
          </>
        ) : (
          <span className="muted">no recording</span>
        )}
        {newer && (
          <button
            className="primary new-run"
            onClick={() => {
              setRunId(newer.id);
              reload(); // the code may have changed too
            }}
            title={newer.argv.join(" ")}
          >
            New run {newer.id}: show
          </button>
        )}
        <button onClick={reload} title="reload project and runs">⟳</button>
        <HelpButton />
      </div>
    </header>
  );
}

/** Drag handle that resizes a neighbouring panel. */
function Splitter({ onDrag, vertical }: { onDrag: (delta: number) => void; vertical?: boolean }) {
  const last = useRef<number | null>(null);
  useEffect(() => {
    const move = (e: MouseEvent) => {
      if (last.current === null) return;
      const p = vertical ? e.clientY : e.clientX;
      onDrag(p - last.current);
      last.current = p;
    };
    const up = () => {
      last.current = null;
      document.body.classList.remove("dragging");
    };
    window.addEventListener("mousemove", move);
    window.addEventListener("mouseup", up);
    return () => {
      window.removeEventListener("mousemove", move);
      window.removeEventListener("mouseup", up);
    };
  }, [onDrag, vertical]);
  return (
    <div
      className={vertical ? "splitter-h" : "splitter-v"}
      onMouseDown={(e) => {
        last.current = vertical ? e.clientY : e.clientX;
        document.body.classList.add("dragging");
      }}
    />
  );
}

/** Structure / code-flow switch for modules that have both. */
function ModuleViewToggle() {
  const { project, focus, codeView, setCodeView } = useApp();
  const n = project && focus ? project.nodes[focus] : null;
  if (!n || n.kind !== "module" || !n.children.some((c) => project!.nodes[c]?.kind !== "lambda")) return null;
  return (
    <div className="view-toggle">
      <button className={!codeView ? "on" : ""} onClick={() => setCodeView(false)} title="functions and classes of this module">
        Structure
      </button>
      <button className={codeView ? "on" : ""} onClick={() => setCodeView(true)} title="the module's top-level code, step by step">
        Code flow
      </button>
    </div>
  );
}

function Main() {
  const { project, error, focus, codeView } = useApp();
  // tab title: what is open, and in which project
  useEffect(() => {
    if (!project || !focus) return;
    const root = project.nodes[project.root_id];
    const n = project.nodes[focus];
    const here = n && focus !== project.root_id ? `${displayName(n)} · ` : "";
    document.title = `${here}${root?.name ?? "project"} · pygraph`;
  }, [project, focus]);
  // start sizes follow the window, so laptops keep room for the graph
  const [sideW, setSideW] = useState(() => Math.round(Math.min(260, Math.max(180, window.innerWidth * 0.15))));
  const [inspW, setInspW] = useState(() => Math.round(Math.min(440, Math.max(300, window.innerWidth * 0.27))));
  const [bottomH, setBottomH] = useState(220);
  if (error)
    return (
      <div className="center-msg error">
        Cannot reach the pygraph server: {error}
      </div>
    );
  if (!project || !focus) return <div className="center-msg">Loading project…</div>;
  return (
    <div className="app">
      <TopBar />
      <div className="workspace">
        <aside style={{ width: sideW }}>
          <Sidebar />
        </aside>
        <Splitter onDrag={(d) => setSideW((w) => Math.min(600, Math.max(160, w + d)))} />
        <main className="center">
          <div className="canvas">
            {showsCode(project, focus, codeView) ? <FunctionView key={focus} /> : <ArchitectureView />}
            <ModuleViewToggle />
          </div>
          <Splitter vertical onDrag={(d) => setBottomH((h) => Math.min(600, Math.max(80, h - d)))} />
          <div className="bottom" style={{ height: bottomH }}>
            <CallPanel />
          </div>
        </main>
        <Splitter onDrag={(d) => setInspW((w) => Math.min(900, Math.max(260, w - d)))} />
        <aside className="right" style={{ width: inspW }}>
          <Inspector />
        </aside>
      </div>
    </div>
  );
}

export default function App() {
  return (
    <AppProvider>
      <Main />
    </AppProvider>
  );
}
