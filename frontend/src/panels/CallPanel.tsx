import { useEffect, useRef, useState } from "react";
import { api, type Call } from "../api";
import { useApp } from "../state";
import { callLabel, callTag, fmtDuration, resolveNode, showsCode } from "../format";
import { ValueChip } from "../values/ValueView";

const PAGE = 200;

export function CallSummary({ c }: { c: Call }) {
  const args = c.args.filter((a) => a.name !== "self" && a.name !== "cls");
  const tag = callTag(c);
  return (
    <>
      {tag && <span className={`badge tag-${tag}`}>{tag}</span>}
      <span className="call-args">
        ({args.slice(0, 4).map((a, i) => (
          <span key={a.name} className="arg">
            {i > 0 && ", "}
            <span className="vname">{a.name}</span>=<ValueChip v={a.value} />
          </span>
        ))}
        {args.length > 4 && ", …"})
      </span>
      <span className="call-ret">→ {c.exc ? <ValueChip v={c.exc} /> : <ValueChip v={c.ret} />}</span>
    </>
  );
}

function CallsOfNode({ nodeId }: { nodeId: string }) {
  const { runId, activeCall, openCall } = useApp();
  const [items, setItems] = useState<Call[]>([]);
  const [total, setTotal] = useState<number | null>(null);
  const [err, setErr] = useState<string | null>(null);
  const [query, setQuery] = useState("");
  const [q, setQ] = useState(""); // debounced
  const activeCallRef = useRef(activeCall);
  activeCallRef.current = activeCall;

  useEffect(() => {
    const t = setTimeout(() => setQ(query.trim()), 250);
    return () => clearTimeout(t);
  }, [query]);
  useEffect(() => setQuery(""), [nodeId]);

  useEffect(() => {
    let cancelled = false;
    setItems([]);
    setTotal(null);
    if (runId === null) return;
    api.calls(runId, { node: nodeId, limit: PAGE, q: q || undefined }).then((r) => {
      if (cancelled) return;
      setItems(r.items);
      setTotal(r.total);
      // a single recorded call (scripts, main functions): open it right away
      if (!q && r.total === 1 && activeCallRef.current === null) openCall(r.items[0].id, nodeId);
    }).catch((e) => !cancelled && setErr(String(e.message ?? e)));
    return () => {
      cancelled = true;
    };
  }, [runId, nodeId, q, openCall]);

  const more = () =>
    runId !== null &&
    api.calls(runId, { node: nodeId, limit: PAGE, offset: items.length, q: q || undefined }).then((r) => setItems((x) => [...x, ...r.items]));

  if (runId === null) return <div className="muted pad">No recording yet. Run <code>pyvistrace run your_script.py</code> first.</div>;
  if (err) return <div className="error pad">{err}</div>;
  if (total === 0 && !q) return <div className="muted pad">This function was not called in this run.</div>;
  return (
    <div className="call-list">
      <div className="call-list-head">
        <span className="muted">
          {total?.toLocaleString()} {q ? "matching" : "recorded"} calls
        </span>
        <input
          className="search call-search"
          placeholder="find calls: a value, or name=value"
          value={query}
          onChange={(e) => setQuery(e.target.value)}
        />
      </div>
      {items.map((c) => (
        <div key={c.id} className={`call-row${activeCall === c.id ? " active" : ""}${c.exc ? " raised" : ""}`} onClick={() => openCall(c.id, nodeId)}>
          <span className="call-id">#{c.id}</span>
          <CallSummary c={c} />
          <span className="call-meta">{fmtDuration(c.duration)} · {c.n_steps} steps</span>
        </div>
      ))}
      {total !== null && items.length < total && <button onClick={more}>load more</button>}
    </div>
  );
}

function TreeNode({ call, depth }: { call: Call; depth: number }) {
  const { runId, project, openCall, activeCall } = useApp();
  const [open, setOpen] = useState(depth < 1);
  const [kids, setKids] = useState<Call[] | null>(null);
  // every recorded step takes one sequence number; anything beyond that is child calls
  const hasKids = call.seq_end - call.seq_start - 1 > call.n_steps;

  useEffect(() => {
    if (!open || kids !== null || runId === null) return;
    api.calls(runId, { parent: call.id, limit: 500 }).then((r) => setKids(r.items));
  }, [open, kids, runId, call.id]);

  return (
    <div className="tree-node">
      <div
        className={`call-row${activeCall === call.id ? " active" : ""}${call.exc ? " raised" : ""}`}
        style={{ paddingLeft: 6 + depth * 16 }}
        onClick={() => project && openCall(call.id, resolveNode(project, call.node_id) ?? call.node_id)}
      >
        <span
          className="caret"
          onClick={(e) => {
            e.stopPropagation();
            setOpen(!open);
          }}
        >
          {hasKids ? (open ? "▾" : "▸") : " "}
        </span>
        <span className="call-fn">{callLabel(project, call)}</span>
        <CallSummary c={call} />
        <span className="call-meta">{fmtDuration(call.duration)}</span>
      </div>
      {open && kids?.map((k) => <TreeNode key={k.id} call={k} depth={depth + 1} />)}
      {open && kids?.length === 500 && <div className="muted" style={{ paddingLeft: 22 + depth * 16 }}>first 500 child calls shown</div>}
    </div>
  );
}

function CallTree() {
  const { runId } = useApp();
  const [roots, setRoots] = useState<Call[] | null>(null);
  useEffect(() => {
    setRoots(null);
    if (runId === null) return;
    api.calls(runId, { root: true, limit: 500 }).then((r) => setRoots(r.items));
  }, [runId]);
  if (runId === null) return <div className="muted pad">No recording yet. Run <code>pyvistrace run your_script.py</code> first.</div>;
  if (!roots) return <div className="muted pad">loading…</div>;
  return (
    <div className="call-list">
      {roots.map((c) => <TreeNode key={c.id} call={c} depth={0} />)}
    </div>
  );
}

export function CallPanel() {
  const { project, focus, codeView } = useApp();
  const node = project && focus ? project.nodes[focus] : null;
  const [tab, setTab] = useState<"calls" | "tree">("calls");
  // opening a function shows its calls again, not the tree left open before
  useEffect(() => setTab("calls"), [focus]);
  const flow = !!(project && focus && showsCode(project, focus, codeView));
  const active = flow ? tab : "tree";
  return (
    <div className="call-panel">
      <div className="tabs">
        {flow && (
          <button className={active === "calls" ? "on" : ""} onClick={() => setTab("calls")}>
            Calls of {node!.name}
          </button>
        )}
        <button className={active === "tree" ? "on" : ""} onClick={() => setTab("tree")}>
          Call tree
        </button>
      </div>
      {active === "calls" && flow ? <CallsOfNode nodeId={focus!} /> : <CallTree />}
    </div>
  );
}
