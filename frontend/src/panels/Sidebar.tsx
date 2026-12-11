import { useEffect, useMemo, useRef, useState } from "react";
import { useApp } from "../state";
import { KIND_ICON, ancestry, displayName, isFlowKind } from "../format";

function TreeItem({ id, depth, open, toggle, filter }: {
  id: string; depth: number; open: Set<string>; toggle: (id: string) => void; filter: Set<string> | null;
}) {
  const { project, focus, setFocus, select, overview, used } = useApp();
  const n = project!.nodes[id];
  const rowRef = useRef<HTMLDivElement | null>(null);
  // keep the open node in view when it was opened from the graph or a link
  // (hooks stay above the early return below)
  useEffect(() => {
    if (focus === id) rowRef.current?.scrollIntoView({ block: "nearest" });
  }, [focus, id]);
  if (filter && !filter.has(id)) return null;
  if (used && !used.has(id)) return null;
  const kids = n.children.filter((c) => project!.nodes[c]?.kind !== "lambda" && (!used || used.has(c)));
  const isOpen = open.has(id) || (filter !== null && kids.length > 0);
  const calls = overview?.node_stats[id]?.calls;
  return (
    <>
      <div
        ref={rowRef}
        className={`tree-item${focus === id ? " focus" : ""}`}
        style={{ paddingLeft: 6 + depth * 14 }}
        onClick={() => {
          select({ type: "node", id });
          if (kids.length || isFlowKind(n.kind)) setFocus(id);
          if (kids.length && !open.has(id)) toggle(id);
        }}
        title={n.id}
      >
        <span
          className="caret"
          onClick={(e) => {
            e.stopPropagation();
            if (kids.length) toggle(id);
          }}
        >
          {kids.length ? (isOpen ? "▾" : "▸") : " "}
        </span>
        <span className={`kind-icon k-${n.kind}`}>{KIND_ICON[n.kind]}</span>
        <span className="tree-name">{displayName(n)}</span>
        {calls ? <span className="tree-count">{calls.toLocaleString()}</span> : null}
      </div>
      {isOpen && kids.map((c) => <TreeItem key={c} id={c} depth={depth + 1} open={open} toggle={toggle} filter={filter} />)}
    </>
  );
}

export function Sidebar() {
  const { project, focus, runId, usedOnly, setUsedOnly } = useApp();
  const [query, setQuery] = useState("");
  const [open, setOpen] = useState<Set<string>>(() => new Set());
  const toggle = (id: string) =>
    setOpen((s) => {
      const n = new Set(s);
      if (n.has(id)) n.delete(id);
      else n.add(id);
      return n;
    });

  // keep the focused node's ancestors expanded
  const openWithFocus = useMemo(() => {
    if (!project || !focus) return open;
    const s = new Set(open);
    for (const a of ancestry(project, focus).slice(0, -1)) s.add(a);
    s.add(project.root_id);
    return s;
  }, [open, project, focus]);

  const filter = useMemo(() => {
    if (!project || !query.trim()) return null;
    const q = query.trim().toLowerCase();
    const keep = new Set<string>();
    for (const [id, n] of Object.entries(project.nodes)) {
      if (n.kind === "lambda") continue;
      if (n.name.toLowerCase().includes(q) || (n.qualname ?? "").toLowerCase().includes(q)) {
        for (const a of ancestry(project, id)) keep.add(a);
      }
    }
    return keep;
  }, [project, query]);

  if (!project) return null;
  return (
    <div className="sidebar">
      <input className="search" placeholder="Search functions, classes…" value={query} onChange={(e) => setQuery(e.target.value)} />
      {runId !== null && (
        <label className="used-toggle" title="hide the code the selected run did not run">
          <input type="checkbox" checked={usedOnly} onChange={(e) => setUsedOnly(e.target.checked)} /> only code this run used
        </label>
      )}
      <div className="tree">
        <TreeItem id={project.root_id} depth={0} open={openWithFocus} toggle={toggle} filter={filter} />
      </div>
    </div>
  );
}
