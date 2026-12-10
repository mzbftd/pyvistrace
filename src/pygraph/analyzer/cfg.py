"""Statement-level control flow graph for one function (or module body).

Each statement becomes a node. Compound statements (if/for/while/try/with/
match) get a header node whose body statements hang off labelled edges.
Edges are labelled ``True``/``False`` for branches, ``loop`` for back edges,
``break``, ``continue``, ``except ...``, ``return`` and ``raise``.
"""

from __future__ import annotations

import ast
from dataclasses import dataclass, field

Pred = tuple[str, str | None]  # (node id, edge label)


@dataclass
class _Loop:
    header: str
    breaks: list[Pred] = field(default_factory=list)


class _Builder:
    def __init__(self, source_lines: list[str]):
        self.lines = source_lines
        self.nodes: list[dict] = []
        self.edges: list[dict] = []
        self.loops: list[_Loop] = []
        self.finally_stack: list[str] = []
        self._n = 0
        self.add_node("entry", "entry", None, None, "start")
        self.add_node("exit", "exit", None, None, "end")

    # -- helpers -----------------------------------------------------------
    def add_node(self, node_id, kind, lineno, end_lineno, label, **extra) -> str:
        n = {"id": node_id, "kind": kind, "label": label}
        if lineno is not None:
            n["lineno"] = lineno
            n["end_lineno"] = end_lineno or lineno
        n.update(extra)
        self.nodes.append(n)
        return node_id

    def new(self, stmt: ast.AST, kind: str, label: str | None = None, **extra) -> str:
        self._n += 1
        nid = f"s{self._n}"
        if label is None:
            label = self.text(stmt)
        return self.add_node(nid, kind, stmt.lineno, getattr(stmt, "end_lineno", stmt.lineno),
                             label, **extra)

    def text(self, stmt: ast.AST, header_only: bool = False) -> str:
        start = stmt.lineno - 1
        end = getattr(stmt, "end_lineno", stmt.lineno)
        if header_only:
            body = getattr(stmt, "body", None)
            if body:
                end = max(stmt.lineno, body[0].lineno - 1)
        chunk = "\n".join(self.lines[start:end]).strip()
        if len(chunk) > 240:
            chunk = chunk[:237] + "..."
        return chunk

    def connect(self, preds: list[Pred], target: str) -> None:
        for src, label in preds:
            self.edges.append({"source": src, "target": target, "label": label})

    # -- statements ----------------------------------------------------------
    def block(self, stmts: list[ast.stmt], preds: list[Pred]) -> list[Pred]:
        for stmt in stmts:
            preds = self.stmt(stmt, preds)
        return preds

    def stmt(self, s: ast.stmt, preds: list[Pred]) -> list[Pred]:
        method = getattr(self, f"s_{type(s).__name__}", None)
        if method is not None:
            return method(s, preds)
        nid = self.new(s, _kind_of(s))
        self.connect(preds, nid)
        return [(nid, None)]

    def _leave(self, nid: str, label: str) -> None:
        """Leave the function: through the innermost enclosing finally, if any."""
        if self.finally_stack:
            self.finally_stack[-1].append((nid, label))
        else:
            self.connect([(nid, label)], "exit")

    def s_Return(self, s, preds):
        nid = self.new(s, "return")
        self.connect(preds, nid)
        self._leave(nid, "return")
        return []

    def s_Raise(self, s, preds):
        nid = self.new(s, "raise")
        self.connect(preds, nid)
        self._leave(nid, "raise")
        return []

    def s_Break(self, s, preds):
        nid = self.new(s, "jump")
        self.connect(preds, nid)
        if self.loops:
            self.loops[-1].breaks.append((nid, "break"))
        return []

    def s_Continue(self, s, preds):
        nid = self.new(s, "jump")
        self.connect(preds, nid)
        if self.loops:
            self.connect([(nid, "continue")], self.loops[-1].header)
        return []

    def s_If(self, s, preds):
        h = self.new(s, "branch", "if " + _safe(s.test) + ":")
        self.connect(preds, h)
        out = self.block(s.body, [(h, "True")])
        if s.orelse:
            out += self.block(s.orelse, [(h, "False")])
        else:
            out.append((h, "False"))
        return out

    def _loop(self, s, preds, header_label, enter_label, exit_label):
        h = self.new(s, "loop", header_label)
        self.connect(preds, h)
        loop = _Loop(h)
        self.loops.append(loop)
        body_out = self.block(s.body, [(h, enter_label)])
        self.connect([(p, "loop" if lbl is None else lbl) for p, lbl in body_out], h)
        self.loops.pop()
        out = self.block(s.orelse, [(h, exit_label)]) if s.orelse else [(h, exit_label)]
        return out + loop.breaks

    def s_For(self, s, preds):
        label = f"for {_safe(s.target)} in {_safe(s.iter)}:"
        return self._loop(s, preds, label, "next", "done")

    def s_AsyncFor(self, s, preds):
        label = f"async for {_safe(s.target)} in {_safe(s.iter)}:"
        return self._loop(s, preds, label, "next", "done")

    def s_While(self, s, preds):
        return self._loop(s, preds, f"while {_safe(s.test)}:", "True", "False")

    def s_With(self, s, preds):
        h = self.new(s, "with", self.text(s, header_only=True))
        self.connect(preds, h)
        return self.block(s.body, [(h, None)])

    s_AsyncWith = s_With

    def s_Try(self, s, preds):
        h = self.new(s, "try", "try:")
        self.connect(preds, h)
        if s.finalbody:
            self.finally_stack.append([])  # returns/raises inside go through finally
        body_out = self.block(s.body, [(h, None)])
        outs = self.block(s.orelse, body_out) if s.orelse else body_out
        for handler in s.handlers:
            label = "except" + (f" {_safe(handler.type)}" if handler.type is not None else "")
            if handler.name:
                label += f" as {handler.name}"
            hn = self.new(handler, "except", label + ":")
            self.connect([(h, "exception")], hn)
            outs = outs + self.block(handler.body, [(hn, None)])
        if s.finalbody:
            leaving = self.finally_stack.pop()
            first = s.finalbody[0]
            fin = self.add_node(f"f{first.lineno}_{len(self.nodes)}", "finally",
                                first.lineno, first.lineno, "finally:")
            self.connect(outs, fin)
            self.connect(leaving, fin)
            fin_out = self.block(s.finalbody, [(fin, None)])
            # after finally, a pending return/raise continues leaving the function
            for label in sorted({lbl for _, lbl in leaving}):
                for src, _ in fin_out:
                    self._leave(src, label)
            return fin_out if outs else []
        return outs

    s_TryStar = s_Try

    def s_Match(self, s, preds):
        h = self.new(s, "branch", f"match {_safe(s.subject)}:")
        self.connect(preds, h)
        out: list[Pred] = []
        has_default = False
        for case in s.cases:
            pat = _safe(case.pattern)
            if pat == "_":
                has_default = True
            guard = f" if {_safe(case.guard)}" if case.guard is not None else ""
            cn = self.add_node(f"c{case.pattern.lineno}_{len(self.nodes)}", "case",
                               case.pattern.lineno, case.pattern.lineno, f"case {pat}{guard}:")
            self.connect([(h, None)], cn)
            out += self.block(case.body, [(cn, None)])
        if not has_default:
            out.append((h, "no match"))
        return out

    def s_FunctionDef(self, s, preds):
        nid = self.new(s, "def", self.text(s, header_only=True).splitlines()[-1])
        self.connect(preds, nid)
        return [(nid, None)]

    s_AsyncFunctionDef = s_FunctionDef

    def s_ClassDef(self, s, preds):
        nid = self.new(s, "def", f"class {s.name}")
        self.connect(preds, nid)
        return [(nid, None)]


def _kind_of(s: ast.stmt) -> str:
    if isinstance(s, (ast.Assign, ast.AugAssign, ast.AnnAssign)):
        return "assign"
    if isinstance(s, (ast.Import, ast.ImportFrom)):
        return "import"
    if isinstance(s, ast.Expr):
        if isinstance(s.value, ast.Constant) and isinstance(s.value.value, str):
            return "doc"
        return "expr"
    return "stmt"


def _safe(node) -> str:
    try:
        text = ast.unparse(node)
    except Exception:  # pragma: no cover
        return "?"
    return text if len(text) <= 120 else text[:117] + "..."


def find_definition(tree: ast.Module, name: str | None, lineno: int | None):
    """Find the def/class/lambda with this name starting at ``lineno``.

    ``name`` of None or ``<module>`` returns the module itself.
    """
    if name in (None, "", "<module>") or lineno is None:
        return tree
    for node in ast.walk(tree):
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
            if node.name == name and node.lineno == lineno:
                return node
        elif isinstance(node, ast.Lambda) and name == "<lambda>" and node.lineno == lineno:
            return node
    return None

def build_cfg(tree: ast.Module, source: str, name: str | None = None,
              lineno: int | None = None) -> dict | None:
    target = find_definition(tree, name, lineno)
    if target is None:
        return None
    b = _Builder(source.splitlines())
    if isinstance(target, ast.Lambda):
        nid = b.add_node("s1", "return", target.lineno, getattr(target, "end_lineno", target.lineno),
                         _safe(target.body))
        b.connect([("entry", None)], nid)
        b.connect([(nid, "return")], "exit")
    else:
        body = target.body
        # Skip the docstring: it never shows up as an executed line.
        if (body and isinstance(body[0], ast.Expr) and isinstance(body[0].value, ast.Constant)
                and isinstance(body[0].value.value, str)):
            body = body[1:]
        out = b.block(body, [("entry", None)])
        b.connect(out, "exit")
    return {
        "nodes": b.nodes,
        "edges": b.edges,
        "lineno": getattr(target, "lineno", 1),
        "end_lineno": getattr(target, "end_lineno", len(b.lines)),
    }
