"""Runtime call edges of one view, grouped into call chains.

A view shows the children of a focus node ("items"); nodes outside the
focus are lifted to the child of the lowest common ancestor ("ghosts").

A *chain* starts where a call enters the view: a call whose caller is not
one of the items (it comes from a ghost, from an ancestor of the focus, or
it is the first call of the program). Every call that the entering call
causes inside the view, directly or through other items, belongs to the same
chain. Chains are identified by their entry edge (caller item -> callee item),
so repeated entries along the same edge (e.g. a loop in the caller) form one
chain.
"""

from __future__ import annotations

from ..analyzer.structure import Project


class _Lifter:
    def __init__(self, project: Project, focus: str):
        self.p = project
        self.focus_anc = self._ancestry(focus)
        node = project.nodes[focus]
        self.items = {c for c in node.children if project.nodes[c].kind != "lambda"}
        self._rep: dict[str, str | None] = {}

    def _ancestry(self, node_id: str) -> list[str]:
        out = []
        cur = node_id
        while cur is not None and cur in self.p.nodes:
            out.append(cur)
            cur = self.p.nodes[cur].parent
        out.reverse()
        return out

    def _resolve(self, node_id: str) -> str | None:
        if node_id in self.p.nodes:
            return node_id
        mod = node_id.split(":", 1)[0]
        return mod if mod in self.p.nodes else None

    def rep(self, node_id: str) -> str | None:
        """The item (or ghost) representing a node at this zoom level."""
        try:
            return self._rep[node_id]
        except KeyError:
            pass
        nid = self._resolve(node_id)
        out = None
        if nid is not None:
            anc = self._ancestry(nid)
            i = 0
            while i < len(anc) and i < len(self.focus_anc) and anc[i] == self.focus_anc[i]:
                i += 1
            out = anc[i] if i < len(anc) else None
        self._rep[node_id] = out
        return out


MAX_CALL_IDS = 200  # per edge, for the inspector


def compute_flows(project: Project, rows, focus: str) -> dict:
    """rows: (call id, parent id, node id, seq_start, kind) of one run.

    Generator/coroutine resumptions (kind "resume") are not counted as calls,
    but stay in the parent chain so calls made while resumed are attributed.
    """
    lift = _Lifter(project, focus)
    items = lift.items
    calls = {r[0]: (r[1], r[2], r[3]) for r in rows}
    kinds = {r[0]: (r[4] if len(r) > 4 else "call") for r in rows}

    def visible(cid: int) -> bool:
        """Is the edge caller -> cid drawn in this view?"""
        parent = calls[cid][0]
        if parent is None or parent not in calls:
            return False
        rs, rt = lift.rep(calls[parent][1]), lift.rep(calls[cid][1])
        return rs is not None and rt is not None and rs != rt and (rs in items or rt in items)

    root_memo: dict[int, int | None] = {}

    def root_of(cid: int) -> int | None:
        """Topmost call with a visible incoming edge on the way up from `cid`,
        climbing only through callers that are items of the view."""
        path = []
        cur = cid
        while cur not in root_memo:
            path.append(cur)
            parent = calls[cur][0]
            if parent is None or parent not in calls or lift.rep(calls[parent][1]) not in items:
                break
            cur = parent
        up = root_memo.get(cur) if cur in root_memo else None
        for c in reversed(path):  # from the top down
            if up is None and visible(c):
                up = c
            root_memo[c] = up
        return root_memo[cid]

    chains: dict[tuple, dict] = {}
    edges: dict[tuple, dict] = {}
    for cid, (parent, node, seq) in calls.items():
        if parent is None or parent not in calls or kinds[cid] != "call":
            continue
        pnode = calls[parent][1]
        rs, rt = lift.rep(pnode), lift.rep(node)
        if rs is None or rt is None or rs == rt or (rs not in items and rt not in items):
            continue
        r = root_of(cid)
        rparent = calls[r][0]
        entry_src = lift.rep(calls[rparent][1]) if rparent is not None and rparent in calls else None
        entry_tgt = lift.rep(calls[r][1])
        ckey = (entry_src, entry_tgt)
        ch = chains.get(ckey)
        if ch is None:
            ch = chains[ckey] = {"source": entry_src, "target": entry_tgt, "first_seq": seq, "calls": 0}
        ch["first_seq"] = min(ch["first_seq"], seq)
        ch["calls"] += 1
        ekey = (rs, rt, ckey)
        e = edges.get(ekey)
        if e is None:
            e = edges[ekey] = {"source": rs, "target": rt, "chain": ckey, "count": 0, "pairs": set(),
                               "call_ids": [], "first_seq": seq}
        e["count"] += 1
        e["first_seq"] = min(e["first_seq"], seq)
        e["pairs"].add((pnode, node))
        if len(e["call_ids"]) < MAX_CALL_IDS:
            e["call_ids"].append(cid)

    ordered = sorted(chains.items(), key=lambda kv: kv[1]["first_seq"])
    index = {key: i for i, (key, _) in enumerate(ordered)}
    out_chains = [{"index": i, "source": c["source"], "target": c["target"], "calls": c["calls"]}
                  for i, (_, c) in enumerate(ordered)]
    out_edges = []
    for e in sorted(edges.values(), key=lambda e: e["first_seq"]):
        out_edges.append({"source": e["source"], "target": e["target"], "chain": index[e["chain"]],
                          "count": e["count"], "pairs": sorted(e["pairs"]),
                          "call_ids": sorted(e["call_ids"])})
    return {"chains": out_chains, "edges": out_edges}
