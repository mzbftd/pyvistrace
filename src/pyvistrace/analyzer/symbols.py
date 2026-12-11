"""Where the names used in a function, class or module are defined.

For the hover help in the UI ("go to definition" in an editor): every name and
dotted name (``x``, ``self.step``, ``np.random.default_rng``) that occurs in the
node's code is mapped to what it refers to. Static and best effort, like the
call graph: parameters, local variables, variables of enclosing functions,
functions/classes/methods of the project, imports, module variables, attributes
set on ``self`` and builtins.
"""
from __future__ import annotations

import ast
import builtins
from typing import TYPE_CHECKING

from .callgraph import _dotted, _local_types, _scope_nodes

if TYPE_CHECKING:
    from .callgraph import _Resolver
    from .structure import Project

_FUNC = (ast.FunctionDef, ast.AsyncFunctionDef)


def _first_line(doc: str | None) -> str | None:
    if not doc:
        return None
    line = doc.strip().splitlines()[0].strip()
    return line[:200] or None


def _target_names(t: ast.AST):
    """Names bound by an assignment target (``a``, ``a, (b, *c)``)."""
    if isinstance(t, ast.Name):
        yield t.id
    elif isinstance(t, (ast.Tuple, ast.List)):
        for e in t.elts:
            yield from _target_names(e)
    elif isinstance(t, ast.Starred):
        yield from _target_names(t.value)


def _bindings(body: list[ast.stmt]) -> tuple[dict[str, list[int]], dict[str, tuple[str, int]], set[str]]:
    """Names bound in a scope body (not in nested defs): name -> lines,
    names bound by local imports -> (dotted target, line), and names declared
    global/nonlocal."""
    assigned: dict[str, list[int]] = {}
    imported: dict[str, tuple[str, int]] = {}
    declared: set[str] = set()

    def add(name: str, line: int):
        lines = assigned.setdefault(name, [])
        if line not in lines:
            lines.append(line)

    for node in _scope_nodes(body):
        if isinstance(node, ast.Assign):
            for t in node.targets:
                for n in _target_names(t):
                    add(n, node.lineno)
        elif isinstance(node, (ast.AugAssign, ast.AnnAssign, ast.For, ast.AsyncFor)):
            for n in _target_names(node.target):
                add(n, node.lineno)
        elif isinstance(node, (ast.With, ast.AsyncWith)):
            for item in node.items:
                if item.optional_vars is not None:
                    for n in _target_names(item.optional_vars):
                        add(n, node.lineno)
        elif isinstance(node, ast.ExceptHandler) and node.name:
            add(node.name, node.lineno)
        elif isinstance(node, ast.NamedExpr):
            add(node.target.id, node.lineno)
        elif isinstance(node, ast.Import):
            for a in node.names:
                imported[a.asname or a.name.split(".")[0]] = (a.name if a.asname else a.name.split(".")[0], node.lineno)
        elif isinstance(node, ast.ImportFrom):
            for a in node.names:
                if a.name != "*":
                    mod = "." * node.level + (node.module or "")
                    imported[a.asname or a.name] = (f"{mod}.{a.name}" if mod else a.name, node.lineno)
        elif isinstance(node, (ast.Global, ast.Nonlocal)):
            declared.update(node.names)
    # match-case captures
    for node in _scope_nodes(body):
        if isinstance(node, ast.MatchAs) and node.name or isinstance(node, ast.MatchStar) and node.name:
            add(node.name, getattr(node, "lineno", 0))
    for lines in assigned.values():
        lines.sort()
    return assigned, imported, declared


def _params(fn: ast.FunctionDef | ast.AsyncFunctionDef | ast.Lambda) -> dict[str, dict]:
    a = fn.args
    out: dict[str, dict] = {}
    positional = [*a.posonlyargs, *a.args]
    defaults = [None] * (len(positional) - len(a.defaults)) + list(a.defaults)
    pairs = [*zip(positional, defaults), *zip(a.kwonlyargs, a.kw_defaults)]
    if a.vararg:
        pairs.append((a.vararg, None))
    if a.kwarg:
        pairs.append((a.kwarg, None))
    for arg, default in pairs:
        info: dict = {"kind": "param", "line": arg.lineno}
        if arg.annotation is not None:
            info["annotation"] = ast.unparse(arg.annotation)
        if default is not None:
            info["default"] = ast.unparse(default)
        if arg is a.vararg:
            info["star"] = "*"
        elif arg is a.kwarg:
            info["star"] = "**"
        out[arg.arg] = info
    return out


def _class_attributes(cls_def: ast.ClassDef) -> dict[str, list[list]]:
    """Attributes assigned as ``self.x = ...`` in the methods of a class:
    name -> [[method name, line], ...]."""
    out: dict[str, list[list]] = {}
    for item in cls_def.body:
        if not isinstance(item, _FUNC) or not item.args.args:
            continue
        me = item.args.args[0].arg  # self (or whatever it is called)
        for node in ast.walk(item):
            targets: list[ast.AST] = []
            if isinstance(node, ast.Assign):
                targets = node.targets
            elif isinstance(node, (ast.AugAssign, ast.AnnAssign)):
                targets = [node.target]
            for t in targets:
                for sub in ast.walk(t):
                    if (isinstance(sub, ast.Attribute) and isinstance(sub.value, ast.Name)
                            and sub.value.id == me):
                        places = out.setdefault(sub.attr, [])
                        if [item.name, node.lineno] not in places:
                            places.append([item.name, node.lineno])
    # class-level assignments are attributes too
    for item in cls_def.body:
        if isinstance(item, (ast.Assign, ast.AnnAssign)):
            for t in (item.targets if isinstance(item, ast.Assign) else [item.target]):
                for n in _target_names(t):
                    out.setdefault(n, []).insert(0, ["<class body>", item.lineno])
    return out


class _Symbols:
    def __init__(self, project: Project, r: _Resolver, node_id: str):
        self.p, self.r = project, r
        self.node_id = node_id
        self.mod_id = project.module_of(node_id)
        tree = project.trees[self.mod_id]
        # scope node id -> (body, def node), for this module
        self.scopes = {sid: (body, d) for sid, body, _sc, d in r.scopes.get(self.mod_id, [])}
        self.module_vars, _, _ = _bindings(tree.body)
        self._class_attr_cache: dict[str, dict[str, list[list]]] = {}
        self._local_type_cache: dict[str, dict[str, str]] = {}
        self._binding_cache: dict[str, tuple] = {}

    def bindings(self, scope_id: str, body: list[ast.stmt]):
        if scope_id not in self._binding_cache:
            self._binding_cache[scope_id] = _bindings(body)
        return self._binding_cache[scope_id]

    # -- project definitions -------------------------------------------------
    def def_info(self, target: str) -> dict:
        n = self.p.nodes[target]
        kind = n.kind
        if kind == "function" and n.parent and self.p.nodes[n.parent].kind == "class":
            kind = "method"
        info = {"kind": kind, "target": target, "name": n.qualname or n.name}
        for key in ("file", "lineno", "signature"):
            val = getattr(n, key)
            if val is not None:
                info["line" if key == "lineno" else key] = val
        doc = _first_line(n.doc)
        if doc:
            info["doc"] = doc
        return info

    def class_attributes(self, cls_id: str) -> dict[str, list[list]]:
        if cls_id not in self._class_attr_cache:
            entry = next((d for sid, _b, _s, d in self.r.scopes.get(cls_id.split(":", 1)[0], []) if sid == cls_id),
                         None)
            self._class_attr_cache[cls_id] = _class_attributes(entry) if isinstance(entry, ast.ClassDef) else {}
        return self._class_attr_cache[cls_id]

    def member_info(self, cls_id: str, rest: list[str]) -> dict | None:
        """``obj.a.b`` where ``obj`` is an instance of ``cls_id``."""
        target = self.r.member(cls_id, rest[0])
        if target:
            if len(rest) == 1:
                return self.def_info(target)
            nested = self.r._walk_members(target, rest[1:])
            return self.def_info(nested) if nested else None
        if len(rest) == 1:
            # an attribute set on self in this class or a project base class
            seen: set[str] = set()
            todo = [cls_id]
            while todo:
                cid = todo.pop()
                if cid in seen:
                    continue
                seen.add(cid)
                places = self.class_attributes(cid).get(rest[0])
                if places:
                    owner = self.p.nodes[cid]
                    return {"kind": "attribute", "name": f"{owner.qualname or owner.name}.{rest[0]}",
                            "class": cid, "places": places, "file": owner.file}
                for base in self.r.bases.get(cid, []):
                    bid = self.r.resolve_name(cid.split(":", 1)[0], base, None)
                    if bid and self.p.nodes.get(bid) and self.p.nodes[bid].kind == "class":
                        todo.append(bid)
        return None

    def local_types(self, scope_id: str) -> dict[str, str]:
        if scope_id not in self._local_type_cache:
            body, d = self.scopes.get(scope_id, (None, None))
            self._local_type_cache[scope_id] = (
                _local_types(self.r, self.mod_id, scope_id, d, body) if body is not None else {})
        return self._local_type_cache[scope_id]

    # -- names ---------------------------------------------------------------
    def enclosing_functions(self, scope_id: str) -> list[str]:
        """scope_id and the functions around it, innermost first."""
        out = []
        sid: str | None = scope_id
        while sid and self.p.nodes.get(sid) and self.p.nodes[sid].kind in ("function", "lambda"):
            out.append(sid)
            sid = self.p.nodes[sid].parent
        return out

    def enclosing_class(self, scope_id: str) -> str | None:
        n = self.p.nodes.get(scope_id)
        if n and n.kind == "function" and n.parent and self.p.nodes[n.parent].kind == "class":
            return n.parent
        return None

    def name_info(self, name: str, scope_id: str) -> dict | None:
        funcs = self.enclosing_functions(scope_id)
        for depth, fid in enumerate(funcs):
            body, d = self.scopes.get(fid, (None, None))
            if not isinstance(d, _FUNC):
                continue
            assigned, imported, declared = self.bindings(fid, body)
            where = None if depth == 0 else (self.p.nodes[fid].qualname or self.p.nodes[fid].name)
            if name in declared:
                break  # global/nonlocal: look further out
            params = _params(d)
            if name in params:
                info = dict(params[name])
                if where:
                    info["kind"], info["scope"] = "closure", where
                return info
            if name in imported:
                return self.import_info(*imported[name])
            if name in assigned:
                info = {"kind": "local", "lines": assigned[name]}
                if where:
                    info["kind"], info["scope"] = "closure", where
                cls = self.local_types(fid).get(name)
                if cls:
                    info["type"] = self.p.nodes[cls].qualname or self.p.nodes[cls].name
                    info["type_target"] = cls
                return info
            # a nested def or class of this function
            for c in self.p.nodes[fid].children:
                if self.p.nodes[c].name == name:
                    return self.def_info(c)
        target = self.r.top.get(self.mod_id, {}).get(name)
        if target:
            return self.def_info(target)
        imp = self.r.imports.get(self.mod_id, {}).get(name)
        if imp:
            line = next((n.lineno for n in ast.walk(self.p.trees[self.mod_id])
                         if isinstance(n, (ast.Import, ast.ImportFrom))
                         and any((a.asname or a.name.split(".")[0]) == name for a in n.names)), None)
            return self.import_info(imp, line)
        if name in self.module_vars:
            return {"kind": "global", "lines": self.module_vars[name], "file": self.p.nodes[self.mod_id].file}
        if hasattr(builtins, name):
            obj = getattr(builtins, name)
            info = {"kind": "builtin", "name": name}
            doc = _first_line(getattr(obj, "__doc__", None)) if callable(obj) or isinstance(obj, type) else None
            if doc:
                info["doc"] = doc
            return info
        return None

    def import_info(self, dotted: str, line: int | None) -> dict:
        target = self.r.resolve_dotted(dotted.lstrip("."))
        if target:
            info = self.def_info(target)
            info["via_import"] = line
            return info
        info: dict = {"kind": "import", "name": dotted}
        if line:
            info["line"] = line
        return info

    def dotted_info(self, dotted: str, scope_id: str) -> dict | None:
        head, *rest = dotted.split(".")
        if not rest:
            return self.name_info(head, scope_id)
        cls = self.enclosing_class(scope_id)
        if cls and head in ("self", "cls"):
            return self.member_info(cls, rest)
        for fid in self.enclosing_functions(scope_id):
            t = self.local_types(fid).get(head)
            if t:
                return self.member_info(t, rest)
        target = self.r.resolve_name(self.mod_id, dotted, scope_id)
        if target:
            return self.def_info(target)
        imp = self.r.imports.get(self.mod_id, {}).get(head)
        if imp:
            return {"kind": "import", "name": ".".join([imp, *rest])}
        return None


def symbols_for(project: Project, node_id: str) -> dict:
    """Definitions of the names used in the node's code:
    ``{"symbols": {dotted: info}, "by_line": {line: {dotted: info}}}``.
    ``symbols`` holds what a name means in the node's own scope; ``by_line``
    the lines inside nested functions where it means something else (the
    source of a module shows all of its functions)."""
    r = getattr(project, "resolver", None)
    n = project.nodes.get(node_id)
    empty = {"symbols": {}, "by_line": {}}
    if r is None or n is None or n.kind not in ("function", "lambda", "class", "module"):
        return empty
    mod_id = project.module_of(node_id)
    tree = project.trees.get(mod_id)
    if tree is None:
        return empty
    if n.kind == "module":
        roots: list[ast.AST] = [tree]
    else:
        roots = [d for sid, _b, _s, d in r.scopes.get(mod_id, []) if sid == node_id and d is not None]
        if not roots:  # lambdas have no scope entry: use the statement they are in
            roots = [x for x in ast.walk(tree) if isinstance(x, ast.stmt)
                     and n.lineno and n.end_lineno and n.lineno <= x.lineno <= n.end_lineno][:1]
    s = _Symbols(project, r, node_id)

    # functions inside the node, to find the scope of a line
    inner = []
    stack = [node_id]
    while stack:
        for c in project.nodes[stack.pop()].children:
            cn = project.nodes[c]
            if cn.kind in ("function", "lambda", "class"):
                stack.append(c)
                if cn.kind != "class" and cn.lineno and cn.end_lineno:
                    inner.append((cn.end_lineno - cn.lineno, cn.lineno, cn.end_lineno, c))
    inner.sort()  # smallest first: the innermost function containing a line

    def scope_at(line: int) -> str:
        return next((c for _size, a, b, c in inner if a <= line <= b), node_id)

    memo: dict[tuple[str, str], dict | None] = {}

    def info_for(key: str, scope: str) -> dict | None:
        if (key, scope) not in memo:
            try:
                memo[key, scope] = s.dotted_info(key, scope)
            except (KeyError, RecursionError, ValueError):  # half-resolved names
                memo[key, scope] = None
        return memo[key, scope]

    symbols: dict[str, dict] = {}
    by_line: dict[int, dict[str, dict]] = {}
    for root in roots:
        for node in ast.walk(root):
            if isinstance(node, ast.Attribute):
                dotted = _dotted(node)
            elif isinstance(node, ast.Name):
                dotted = node.id
            else:
                continue
            if not dotted:
                continue
            line = node.lineno
            scope = scope_at(line)
            parts = dotted.split(".")
            # every prefix is shown too (hovering `np` in `np.zeros`)
            for i in range(1, len(parts) + 1):
                key = ".".join(parts[:i])
                info = info_for(key, scope)
                if info is None:
                    continue
                if scope == node_id or info == info_for(key, node_id):
                    symbols[key] = info  # means the same throughout the node
                else:
                    by_line.setdefault(line, {})[key] = info
    # the parameters of a function are names too, even if unused
    if n.kind in ("function", "lambda"):
        for d in roots:
            if isinstance(d, _FUNC):
                for name, info in _params(d).items():
                    symbols.setdefault(name, info)
    return {"symbols": symbols, "by_line": by_line}