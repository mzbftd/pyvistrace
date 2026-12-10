import { useEffect, useRef, useState } from "react";
import { AppProvider, useApp } from "./state";
import { ArchitectureView } from "./graph/ArchitectureView";
import { FunctionView } from "./graph/FunctionView";
import { Sidebar } from "./panels/Sidebar";
import { Inspector } from "./panels/Inspector";
import { CallPanel } from "./panels/CallPanel";
import { KIND_ICON, ancestry, displayName, showsCode } from "./format";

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
  const [sideW, setSideW] = useState(260);
  const [inspW, setInspW] = useState(420);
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
