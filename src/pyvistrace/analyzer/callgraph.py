"""Best-effort static call edges between functions of the project.

Resolves plain names, imported names (absolute and relative imports),
``module.func``, ``self.method`` / ``cls.method`` (including project base
classes) and class instantiation (edge to ``__init__`` or the class).
Runtime traces add the edges static analysis cannot see.
"""

from __future__ import annotations

import ast
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from .structure import Project


def _dotted(node: ast.AST) -> str | None:
    parts = []
    while isinstance(node, ast.Attribute):
        parts.append(node.attr)
        node = node.value
    if isinstance(node, ast.Name):
        parts.append(node.id)
        return ".".join(reversed(parts))
    return None


class _Resolver:
    def __init__(self, project: Project):
        self.p = project
        self.by_import_name: dict[str, str] = {}
        for nid, n in project.nodes.items():
            if n.kind == "module" and n.module:
                self.by_import_name.setdefault(n.module, nid)
        # module id -> {top-level name -> node id}
        self.top: dict[str, dict[str, str]] = {}
        # class id -> {member name -> node id}
        self.members: dict[str, dict[str, str]] = {}
        self.bases: dict[str, list[str]] = {}
        for nid, n in project.nodes.items():
            if n.kind == "module":
                self.top[nid] = {project.nodes[c].name: c for c in n.children
                                 if project.nodes[c].kind in ("class", "function")}
            elif n.kind == "class":
                self.members[nid] = {project.nodes[c].name: c for c in n.children}
        # (line, name) -> node id per module, built once (was a scan of all nodes
        # per class and per module: quadratic on big projects)
        defs: dict[str, dict[tuple[int, str], str]] = {}
        for nid, n in project.nodes.items():
            if n.kind in ("function", "class"):
                defs.setdefault(nid.split(":", 1)[0], {})[(n.lineno, n.name)] = nid
        self.imports: dict[str, dict[str, str]] = {}
        # module id -> [(scope node id, body, scope id for name lookup, def node)]
        self.scopes: dict[str, list[tuple[str, list[ast.stmt], str | None, ast.AST | None]]] = {}
        for mod_id, tree in project.trees.items():
            index = defs.get(mod_id, {})
            imports: dict[str, str] = {}
            scopes: list[tuple[str, list[ast.stmt], str | None, ast.AST | None]] = [(mod_id, tree.body, None, None)]
            for node in ast.walk(tree):  # one pass per module
                if isinstance(node, (ast.Import, ast.ImportFrom)):
                    self._add_import(mod_id, node, imports)
                elif isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
                    nid = index.get((node.lineno, node.name))
                    if nid:
                        scopes.append((nid, node.body, nid, node))
                        if isinstance(node, ast.ClassDef):
                            self.bases[nid] = [b for b in (_dotted(x) for x in node.bases) if b]
            self.imports[mod_id] = imports
            self.scopes[mod_id] = scopes

    def _add_import(self, mod_id: str, node: ast.Import | ast.ImportFrom, out: dict[str, str]) -> None:
        """Record alias -> fully qualified dotted import target."""
        if isinstance(node, ast.Import):
            for a in node.names:
                if a.asname:
                    out[a.asname] = a.name
                else:
                    head = a.name.split(".")[0]
                    out[head] = head
            return
        if node.level:
            mod_node = self.p.nodes[mod_id]
            pkg_parts = (mod_node.module or "").split(".")
            if mod_node.file and not mod_node.file.endswith("__init__.py"):
                pkg_parts = pkg_parts[:-1]
            base_parts = pkg_parts[: len(pkg_parts) - (node.level - 1)] if node.level > 1 else pkg_parts
            base = ".".join(p for p in base_parts if p)
            target = f"{base}.{node.module}" if node.module and base else (node.module or base)
        else:
            target = node.module or ""
        for a in node.names:
            if a.name != "*":
                out[a.asname or a.name] = f"{target}.{a.name}" if target else a.name
    def resolve_dotted(self, dotted: str) -> str | None:
        """Resolve ``pkg.mod.Class.method`` style names to a node id."""
        parts = dotted.split(".")
        for i in range(len(parts), 0, -1):
            mod_id = self.by_import_name.get(".".join(parts[:i]))
            if mod_id is None:
                continue
            rest = parts[i:]
            if not rest:
                return mod_id
            return self._resolve_in_module(mod_id, rest)
        return None

    def _resolve_in_module(self, mod_id: str, rest: list[str]) -> str | None:
        target = self.top.get(mod_id, {}).get(rest[0])
        if target is None:
            # re-exported via import inside that module
            imported = self.imports.get(mod_id, {}).get(rest[0])
            if imported:
                return self.resolve_dotted(".".join([imported, *rest[1:]]))
            return None
        for name in rest[1:]:
            target = self.member(target, name)
            if target is None:
                return None
        return target

    def member(self, cls_id: str, name: str, _seen=None) -> str | None:
        found = self.members.get(cls_id, {}).get(name)
        if found:
            return found
        _seen = _seen or set()
        if cls_id in _seen:
            return None
        _seen.add(cls_id)
        mod_id = cls_id.split(":", 1)[0]
        for base in self.bases.get(cls_id, []):
            base_id = self.resolve_name(mod_id, base, None)
            if base_id and self.p.nodes.get(base_id) and self.p.nodes[base_id].kind == "class":
                hit = self.member(base_id, name, _seen)
                if hit:
                    return hit
        return None

    def resolve_name(self, mod_id: str, dotted: str, scope_id: str | None) -> str | None:
        head, *rest = dotted.split(".")
        # nested defs of the enclosing functions, innermost first
        sid = scope_id
        while sid and self.p.nodes.get(sid) and self.p.nodes[sid].kind in ("function", "lambda"):
            node = self.p.nodes[sid]
            for c in node.children:
                if self.p.nodes[c].name == head:
                    return self._walk_members(c, rest)
            sid = node.parent
        local = self.top.get(mod_id, {}).get(head)
        if local:
            return self._walk_members(local, rest)
        imported = self.imports.get(mod_id, {}).get(head)
        if imported:
            return self.resolve_dotted(".".join([imported, *rest]))
        return None

    def _walk_members(self, node_id: str, rest: list[str]) -> str | None:
        for name in rest:
            node_id = self.member(node_id, name)
            if node_id is None:
                return None
        return node_id

    def constructor(self, node_id: str | None) -> str | None:
        if node_id and self.p.nodes[node_id].kind == "class":
            return self.member(node_id, "__init__") or node_id
        return node_id


def _scope_nodes(body: list[ast.stmt]):
    """All nodes of a scope body, not descending into nested defs and lambdas."""
    stack: list[ast.AST] = list(body)
    while stack:
        node = stack.pop()
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef, ast.Lambda)):
            continue
        yield node
        stack.extend(ast.iter_child_nodes(node))


def _local_types(r: _Resolver, mod_id: str, scope_id: str | None, def_node, body) -> dict[str, str]:
    """name -> class id for locals whose class is evident:
    ``x = Cls(...)``, ``x = f(...)`` with ``f`` annotated ``-> Cls``,
    ``x: Cls = ...`` and parameters annotated with a project class."""
    p = r.p

    def as_class(node_id: str | None) -> str | None:
        return node_id if node_id and p.nodes.get(node_id) and p.nodes[node_id].kind == "class" else None

    def from_annotation(ann, in_mod: str, in_scope: str | None) -> str | None:
        if isinstance(ann, ast.Constant) and isinstance(ann.value, str):
            text = ann.value
        else:
            text = _dotted(ann) if ann is not None else None
        return as_class(r.resolve_name(in_mod, text, in_scope)) if text else None

    types: dict[str, str] = {}
    if isinstance(def_node, (ast.FunctionDef, ast.AsyncFunctionDef)):
        a = def_node.args
        for arg in [*a.posonlyargs, *a.args, *a.kwonlyargs]:
            cls = from_annotation(arg.annotation, mod_id, scope_id)
            if cls:
                types[arg.arg] = cls
    for node in _scope_nodes(body):
        if isinstance(node, ast.AnnAssign) and isinstance(node.target, ast.Name):
            cls = from_annotation(node.annotation, mod_id, scope_id)
            if cls:
                types[node.target.id] = cls
        elif (isinstance(node, ast.Assign) and len(node.targets) == 1 and isinstance(node.targets[0], ast.Name)
              and isinstance(node.value, ast.Call)):
            dotted = _dotted(node.value.func)
            callee = r.resolve_name(mod_id, dotted, scope_id) if dotted else None
            if not callee:
                continue
            cls = as_class(callee)
            if cls is None and p.nodes[callee].kind == "function":
                sig = p.nodes[callee].signature or ""
                ret = sig.rsplit("->", 1)[1].strip() if "->" in sig else ""
                if ret.replace(".", "").replace("_", "").isalnum():
                    cls = as_class(r.resolve_name(callee.split(":", 1)[0], ret, None))
            if cls:
                types[node.targets[0].id] = cls
    return types


def _calls_in_scope(body: list[ast.stmt]):
    """Yield Call nodes in a body without descending into nested defs."""
    stack: list[ast.AST] = list(body)
    while stack:
        node = stack.pop()
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
            # decorators and defaults run in the enclosing scope
            stack.extend(node.decorator_list)
            if not isinstance(node, ast.ClassDef):
                stack.extend(node.args.defaults)
                stack.extend(d for d in node.args.kw_defaults if d is not None)
            else:
                stack.extend(node.bases)
            continue
        if isinstance(node, ast.Lambda):
            continue
        if isinstance(node, ast.Call):
            yield node
        stack.extend(ast.iter_child_nodes(node))


def build_call_edges(project: Project) -> list[dict]:
    r = _Resolver(project)
    project.resolver = r
    edges: dict[tuple[str, str], dict] = {}

    def add(src: str, dst: str, line: int):
        key = (src, dst)
        e = edges.get(key)
        if e is None:
            edges[key] = {"source": src, "target": dst, "lines": [line], "kind": "static"}
        elif line not in e["lines"]:
            e["lines"].append(line)

    for mod_id, scopes in r.scopes.items():
        for scope_id, body, scope_node, def_node in scopes:
            scope = project.nodes[scope_id]
            enclosing_class = None
            if scope.kind == "function" and scope.parent and project.nodes[scope.parent].kind == "class":
                enclosing_class = scope.parent
            local_types = _local_types(r, mod_id, scope_node, def_node, body)
            for call in _calls_in_scope(body):
                dotted = _dotted(call.func)
                if not dotted:
                    continue
                target = None
                head = dotted.split(".")[0]
                if enclosing_class and head in ("self", "cls") and "." in dotted:
                    target = r._walk_members(enclosing_class, dotted.split(".")[1:])
                elif head in local_types and "." in dotted:
                    target = r._walk_members(local_types[head], dotted.split(".")[1:])
                elif head == "super" or dotted.startswith("super."):
                    continue
                else:
                    target = r.resolve_name(mod_id, dotted, scope_node)
                target = r.constructor(target)
                if target and project.nodes[target].kind in ("function", "class"):
                    add(scope_id, target, call.lineno)
    return list(edges.values())
