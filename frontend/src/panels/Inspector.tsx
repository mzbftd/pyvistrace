import { useMemo, useState } from "react";
import { api, type Call, type StepsResponse, type ValueSummary } from "../api";
import { useApp } from "../state";
import { childrenAtStep, localsAt, useAsync, useCall, useSteps } from "../hooks";
import { KIND_ICON, KIND_LABEL, callLabel, displayName, fmtDuration, isFlowKind, resolveNode } from "../format";
import { ValueById, ValueChip, ValueRow } from "../values/ValueView";
import { chainColor, chainLetter } from "../graph/ArchitectureView";
import { LinePlot } from "../values/charts";

function NodeLink({ id }: { id: string }) {
  const { project, setFocus, select } = useApp();
  const n = project?.nodes[id];
  if (!n) return <span className="muted">{id}</span>;
  return (
    <button
      className="link"
      onClick={() => select({ type: "node", id })}
      onDoubleClick={() => setFocus(isFlowKind(n.kind) || n.children.length ? id : n.parent ?? id)}
      title={id}
    >
      {KIND_ICON[n.kind]} {n.qualname && n.kind !== "module" ? n.qualname : displayName(n)}
    </button>
  );
}

function NodeInfo({ id }: { id: string }) {
  const { project, overview, setFocus, focus } = useApp();
  const n = project?.nodes[id];
  const rel = useMemo(() => {
    const callers = new Map<string, number>(), callees = new Map<string, number>();
    if (!project) return { callers, callees };
    for (const e of project.call_edges) {
      if (e.target === id) callers.set(e.source, callers.get(e.source) ?? 0);
      if (e.source === id) callees.set(e.target, callees.get(e.target) ?? 0);
    }
    for (const e of overview?.edges ?? []) {
      if (e.target === id) callers.set(e.source, (callers.get(e.source) ?? 0) + (e.count ?? 0));
      if (e.source === id) callees.set(e.target, (callees.get(e.target) ?? 0) + (e.count ?? 0));
    }
    return { callers, callees };
  }, [project, overview, id]);
  if (!n || !project) return null;
  const st = overview?.node_stats[id];
  const list = (m: Map<string, number>) =>
    [...m.entries()].sort((a, b) => b[1] - a[1]).map(([k, c]) => (
      <div key={k} className="rel-row">
        <NodeLink id={resolveNode(project, k) ?? k} />
        <span className="muted">{c ? `${c.toLocaleString()}×` : "static"}</span>
      </div>
    ));
  return (
    <div className="inspector-section">
      <h3>
        <span className="kind-icon">{KIND_ICON[n.kind]}</span> {n.qualname && n.kind !== "module" ? n.qualname : displayName(n)}
      </h3>
      <div className="muted">
        {KIND_LABEL[n.kind]}
        {n.file && ` · ${n.file}${n.lineno && n.kind !== "module" ? `:${n.lineno}` : ""}`}
        {n.module && n.kind === "module" && ` · import ${n.module}`}
      </div>
      {n.signature && <pre className="code">{n.is_async ? "async " : ""}def {n.name}{n.signature}</pre>}
      {n.decorators?.length ? <div className="muted">decorators: {n.decorators.map((d) => `@${d}`).join(" ")}</div> : null}
      {n.doc && <p className="doc">{n.doc}</p>}
      {project.errors[id] && <div className="error">{project.errors[id]}</div>}
      {st && (
        <div className="stats">
          <div><span>calls</span><b>{st.calls.toLocaleString()}</b></div>
          <div><span>total time</span><b>{fmtDuration(st.total_time)}</b></div>
          <div><span>avg</span><b>{fmtDuration(st.total_time / Math.max(1, st.calls))}</b></div>
          {st.errors > 0 && <div className="warn"><span>raised</span><b>{st.errors}</b></div>}
        </div>
      )}
      {/* only for a box that can be opened and is not what the canvas already shows */}
      {id !== focus && (isFlowKind(n.kind) || n.kind === "module" || n.children.some((c) => project.nodes[c]?.kind !== "lambda")) && (
        <button className="primary" onClick={() => setFocus(id)}>
          {isFlowKind(n.kind) ? "Open control flow" : "Open"}
        </button>
      )}
      {rel.callers.size > 0 && (<><h4>Called by</h4>{list(rel.callers)}</>)}
      {rel.callees.size > 0 && (<><h4>Calls</h4>{list(rel.callees)}</>)}
    </div>
  );
}

function CallHeader({ call }: { call: Call }) {
  const { project, openCall } = useApp();
  return (
    <>
      <div className="call-path">
        {call.path?.map((p) => (
          <span key={p.id}>
            <button className="link" onClick={() => project && openCall(p.id, resolveNode(project, p.node_id) ?? p.node_id)}>
              {callLabel(project, { ...p, file: undefined })}
            </button>
            <span className="muted"> › </span>
          </span>
        ))}
      </div>
      <h3>
        {callLabel(project, call)}
        {call.kind === "resume" && <span className="badge">resume</span>}
        {call.yielded ? <span className="badge">yield</span> : null}
      </h3>
      <div className="muted">
        call #{call.id} · {call.file}:{call.line} · {fmtDuration(call.duration)} · thread {call.thread}
        {call.truncated ? " · steps truncated" : ""}
      </div>
    </>
  );
}

function CallInspector({ id }: { id: number }) {
  const { activeCall, setActiveCall, stepIdx, project, setFocus, focus, openCall } = useApp();
  const { data: call, error } = useCall(id);
  const isActive = activeCall === id;
  const { data: steps } = useSteps(isActive ? id : null);
  if (error) return <div className="error">{error}</div>;
  if (!call || !project) return <div className="muted">loading…</div>;
  const nodeId = resolveNode(project, call.node_id) ?? call.node_id;
  const locals = isActive && steps ? localsAt(call, steps, stepIdx) : [];
  const kids = isActive && steps ? childrenAtStep(steps, stepIdx) : [];
  return (
    <div className="inspector-section">
      <CallHeader call={call} />
      {!isActive && (
        <button
          className="primary"
          onClick={() => {
            if (focus !== nodeId) setFocus(nodeId);
            setActiveCall(id);
          }}
        >
          Step through this call
        </button>
      )}
      {call.kind === "resume" ? (
        <>
          <h4>In: resumed</h4>
          <div className="muted">
            A generator or coroutine continuing where it paused, so there are no arguments. Its locals carry over from
            the previous segment.
          </div>
        </>
      ) : call.qualname === "<module>" ? (
        <>
          <h4>In</h4>
          <div className="muted">Module-level code, run when the module is executed or first imported.</div>
        </>
      ) : (
        <>
          <h4>In: arguments</h4>
          {call.args.length === 0 && <div className="muted">none</div>}
          {call.args.map((a) => <ValueRow key={a.name} name={a.name} v={a.value} />)}
        </>
      )}
      {isActive && steps && (
        <>
          <h4>
            Locals after step {stepIdx + 1}
            {steps.steps[stepIdx] && <span className="muted"> · line {steps.steps[stepIdx].line}</span>}
          </h4>
          {locals.length === 0 && <div className="muted">none</div>}
          {locals.map((l) => (
            <LocalRow key={l.name} name={l.name} value={l.value} changed={l.changedAt === stepIdx} call={call} steps={steps} />
          ))}
          {kids.length > 0 && (
            <>
              <h4>Calls made by this line</h4>
              {kids.map((k) => (
                <div key={k.id} className="rel-row">
                  <button className="link" onClick={() => openCall(k.id, resolveNode(project, k.node_id) ?? k.node_id)}>
                    ƒ {k.qualname}
                  </button>
                  <span className="muted">#{k.id}</span>
                </div>
              ))}
            </>
          )}
        </>
      )}
      {(call.n_children ?? 0) > 0 && <ChildCalls call={call} />}
      {/* the call's result last: in -> what happens -> out */}
      <h4>
        {call.exc?.type === "GeneratorExit"
          ? "Out: closed"
          : call.exc
            ? "Out: raised"
            : call.yielded
              ? "Out: yielded"
              : call.ret
                ? "Out: returned"
                : "Out: unfinished"}
      </h4>
      {call.exc ? (
        <ValueRow name="exception" v={call.exc} defaultOpen={call.exc.type !== "GeneratorExit"} />
      ) : call.ret ? (
        <ValueRow name={call.yielded ? "yielded" : "return"} v={call.ret} />
      ) : (
        <div className="muted">The program ended before this call returned.</div>
      )}
    </div>
  );
}

/** A local variable; its history over the call opens below it. */
function LocalRow({ name, value, changed, call, steps }: {
  name: string; value: ValueSummary | null; changed: boolean; call: Call; steps: StepsResponse;
}) {
  const [show, setShow] = useState(false);
  return (
    <ValueRow
      name={name}
      v={value}
      highlight={changed}
      action={
        <button className={`mini${show ? " on" : ""}`} onClick={() => setShow(!show)} title="all values of this variable during the call">
          history
        </button>
      }
    >
      {show && <VariableHistory name={name} call={call} steps={steps} />}
    </ValueRow>
  );
}

/** Every value a variable had during a call; numbers also as a line. */
function VariableHistory({ name, call, steps }: { name: string; call: Call; steps: StepsResponse }) {
  const { stepIdx, setStepIdx } = useApp();
  const entries: { step: number; line: number | null; value: ValueSummary | null }[] = [];
  const arg = call.args.find((a) => a.name === name);
  if (arg) entries.push({ step: -1, line: null, value: arg.value });
  steps.steps.forEach((s, i) => {
    for (const ch of s.changes) if (ch.name === name) entries.push({ step: i, line: s.line, value: ch.value });
  });
  const numbers = entries.map((e) =>
    e.value && (e.value.kind === "int" || e.value.kind === "float") ? Number(e.value.repr) : NaN,
  );
  const numeric = entries.length > 1 && numbers.every((n) => Number.isFinite(n));
  return (
    <div className="var-history">
      <div className="muted">
        {entries.length} value{entries.length === 1 ? "" : "s"} during this call{call.truncated ? " (recording was limited for long loops)" : ""}
      </div>
      {numeric && <LinePlot values={numbers} xStep={1} title={`${name} at each change`} />}
      <div className="var-history-list">
        {entries.map((e, i) => (
          <div
            key={i}
            className={`var-history-row${e.step === stepIdx ? " on" : ""}`}
            onClick={() => e.step >= 0 && setStepIdx(e.step)}
            title={e.step >= 0 ? "go to this step" : "argument value"}
          >
            <span className="muted">{e.step >= 0 ? `step ${e.step + 1} · line ${e.line}` : "argument"}</span>
            <ValueChip v={e.value} />
          </div>
        ))}
      </div>
    </div>
  );
}

/** Direct child calls of a call, with in → out, each opens on click. */
function ChildCalls({ call }: { call: Call }) {
  const { project, openCall } = useApp();
  const LIMIT = 50;
  const many = (call.n_children ?? 0) > 5;
  const [open, setOpen] = useState(!many); // long lists start folded so "Out" stays in reach
  const { data } = useAsync(() => (open ? api.calls(call.run_id, { parent: call.id, limit: LIMIT }) : null), [call.id, open]);
  if (!project) return null;
  return (
    <>
      <h4 className="foldable" onClick={() => setOpen(!open)}>
        <span className="caret">{open ? "▾" : "▸"}</span> Calls made by this call{" "}
        <span className="muted">({call.n_children?.toLocaleString()})</span>
      </h4>
      {open && !data && <div className="muted">loading…</div>}
      {open &&
        data?.items.map((k) => (
          <div key={k.id} className="edge-call" onClick={() => openCall(k.id, resolveNode(project, k.node_id) ?? k.node_id)}>
            <div className="edge-fn">
              ƒ {callLabel(project, k)} <span className="muted">#{k.id}</span>
            </div>
            <div className="edge-in">
              {k.args.filter((a) => a.name !== "self" && a.name !== "cls").map((a) => (
                <span key={a.name} className="arg"><span className="vname">{a.name}</span>=<ValueChip v={a.value} /></span>
              ))}
            </div>
            <div className="edge-out">
              → {k.exc ? <ValueChip v={k.exc} /> : <ValueChip v={k.ret} />}
            </div>
          </div>
        ))}
      {open && (call.n_children ?? 0) > LIMIT && <div className="muted">first {LIMIT} shown; the call tree below has all</div>}
    </>
  );
}

function EdgeCalls({ source, target }: { source: string; target: string }) {
  const { runId, project, openCall } = useApp();
  const { data, error } = useAsync(() => (runId === null ? null : api.edgeCalls(runId, source, target)), [runId, source, target]);
  if (!project) return null;
  return (
    <div className="edge-pair">
      <div className="edge-pair-head">
        <NodeLink id={resolveNode(project, source) ?? source} /> <span className="muted">→</span>{" "}
        <NodeLink id={resolveNode(project, target) ?? target} />
      </div>
      {error && <div className="error">{error}</div>}
      {data && data.length === 0 && <div className="muted">only a static edge: no calls recorded</div>}
      {data?.map((c) => (
        <div key={c.id} className="edge-call" onClick={() => openCall(c.id, resolveNode(project, c.node_id) ?? c.node_id)}>
          <div className="edge-in">
            {c.args.filter((a) => a.name !== "self").map((a) => (
              <span key={a.name} className="arg"><span className="vname">{a.name}</span>=<ValueChip v={a.value} /></span>
            ))}
          </div>
          <div className="edge-out">
            → {c.exc ? <ValueChip v={c.exc} /> : <ValueChip v={c.ret} />}
          </div>
        </div>
      ))}
    </div>
  );
}

/** The calls of one chain along one edge, grouped by the functions involved. */
function ChainCalls({ callIds }: { callIds: number[] }) {
  const { project, openCall } = useApp();
  const { data, error } = useAsync(() => api.callsByIds(callIds), [callIds.join(",")]);
  if (!project) return null;
  if (error) return <div className="error">{error}</div>;
  if (!data) return <div className="muted">loading…</div>;
  return (
    <div className="edge-pair">
      {data.map((c) => (
        <div key={c.id} className="edge-call" onClick={() => openCall(c.id, resolveNode(project, c.node_id) ?? c.node_id)}>
          <div className="edge-fn">
            ƒ {callLabel(project, c)} <span className="muted">#{c.id}</span>
          </div>
          <div className="edge-in">
            {c.args.filter((a) => a.name !== "self").map((a) => (
              <span key={a.name} className="arg"><span className="vname">{a.name}</span>=<ValueChip v={a.value} /></span>
            ))}
          </div>
          <div className="edge-out">
            → {c.exc ? <ValueChip v={c.exc} /> : <ValueChip v={c.ret} />}
          </div>
        </div>
      ))}
      {callIds.length >= 200 && <div className="muted">first 200 calls shown</div>}
    </div>
  );
}

function EdgeInspector({ pairs, from, to, callIds, chain }: {
  pairs: [string, string][]; from: string; to: string; callIds?: number[]; chain?: number;
}) {
  const { project } = useApp();
  if (!project) return null;
  return (
    <div className="inspector-section">
      <h3>
        {chain !== undefined && (
          <span className="chain-tag" style={{ borderColor: chainColor(chain) }}>
            <span className="chain-swatch" style={{ background: chainColor(chain) }} /> chain {chainLetter(chain)}
          </span>
        )}
        {displayName(project.nodes[from])} → {displayName(project.nodes[to])}
      </h3>
      <div className="muted">
        Data passed along this edge, per call: in (arguments) → out (return value). Click a call to open it.
      </div>
      {callIds ? (
        <ChainCalls callIds={callIds} />
      ) : (
        <>
          <div className="muted">Static edge: found in the code, no calls recorded in this run.</div>
          {pairs.slice(0, 12).map(([s, t]) => <EdgeCalls key={`${s}→${t}`} source={s} target={t} />)}
        </>
      )}
    </div>
  );
}
export function Inspector() {
  const { selection, focus } = useApp();
  let body;
  if (!selection) body = focus ? <NodeInfo id={focus} /> : null;
  else if (selection.type === "node") body = <NodeInfo id={selection.id} />;
  else if (selection.type === "call") body = <CallInspector id={selection.id} />;
  else if (selection.type === "edge") body = (
      <EdgeInspector pairs={selection.pairs} from={selection.from} to={selection.to} callIds={selection.callIds} chain={selection.chain} />
    );
  else
    body = (
      <div className="inspector-section">
        <h3>{selection.title}</h3>
        <ValueById id={selection.value.id} />
      </div>
    );
  return <div className="inspector">{body}</div>;
}
