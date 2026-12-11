"""Static structure of a project: packages, modules, classes, functions.

Every node gets a stable id so that runtime trace events can be mapped onto it:

* directory:  ``dir:<relative/posix/path>``  (the project root is ``dir:.``)
* module:     ``<dotted relative path>``     e.g. ``src.pkg.mod``
* class/func: ``<module id>:<qualname>``    e.g. ``src.pkg.mod:Model.forward``

Qualnames follow Python's ``__qualname__`` rules (``outer.<locals>.inner``),
so they match ``code.co_qualname`` at runtime.
"""

from __future__ import annotations

import ast
import os
from collections.abc import Iterator
from dataclasses import dataclass, field
from pathlib import Path

EXCLUDED_DIRS = {
    "__pycache__", "node_modules", "site-packages", "build", "dist",
    "venv", "env", ".venv", ".env", ".git", ".hg", ".tox", ".nox",
    ".mypy_cache", ".pytest_cache", ".ruff_cache", ".pyvistrace", ".pygraph",
}


@dataclass
class Node:
    id: str
    kind: str  # directory | module | class | function
    name: str
    parent: str | None
    file: str | None = None  # relative posix path
    lineno: int | None = None
    end_lineno: int | None = None
    start_lineno: int | None = None  # first decorator line, if decorated
    qualname: str | None = None
    module: str | None = None  # importable module name (best effort)
    children: list[str] = field(default_factory=list)
    signature: str | None = None
    doc: str | None = None
    decorators: list[str] = field(default_factory=list)
    is_async: bool = False

    def to_dict(self) -> dict:
        d = {
            "id": self.id, "kind": self.kind, "name": self.name, "parent": self.parent,
            "children": self.children,
        }
        for key in ("file", "lineno", "end_lineno", "start_lineno", "qualname", "module", "signature", "doc"):
            val = getattr(self, key)
            if val is not None:
                d[key] = val
        if self.decorators:
            d["decorators"] = self.decorators
        if self.is_async:
            d["is_async"] = True
        return d


@dataclass
class Project:
    root: Path
    nodes: dict[str, Node]
    # (abs path normcase, first line) -> node id. Used to map code objects.
    code_index: dict[tuple[str, int], str]
    # module id -> parsed tree; kept to build CFGs and call graphs lazily
    trees: dict[str, ast.Module]
    sources: dict[str, str]
    errors: dict[str, str]
    call_edges: list[dict] = field(default_factory=list)
    # name resolution built with the call graph, reused for the hover help
    resolver: object | None = field(default=None, repr=False)

    @property
    def root_id(self) -> str:
        return "dir:."

    def to_dict(self) -> dict:
        return {
            "root": str(self.root),
            "root_id": self.root_id,
            "nodes": {k: v.to_dict() for k, v in self.nodes.items()},
            "call_edges": self.call_edges,
            "errors": self.errors,
        }

    def module_of(self, node_id: str) -> str:
        return node_id.split(":", 1)[0]

    def lookup_code(self, filename: str, firstlineno: int) -> str | None:
        return self.code_index.get((norm_path(filename), firstlineno))

    def abs_file(self, node_id: str) -> Path | None:
        node = self.nodes.get(node_id)
        if node is None or node.file is None:
            return None
        return self.root / node.file


def norm_path(p: str | os.PathLike) -> str:
    return os.path.normcase(os.path.abspath(str(p)))


def iter_python_files(root: Path) -> Iterator[Path]:
    for dirpath, dirnames, filenames in os.walk(root):
        dirnames[:] = sorted(
            d for d in dirnames
            if d not in EXCLUDED_DIRS and not d.startswith(".") and not d.endswith(".egg-info")
        )
        for fn in sorted(filenames):
            if fn.endswith(".py"):
                yield Path(dirpath) / fn


def importable_module_name(path: Path, root: Path) -> str:
    """Walk up while the directory is a package to find the import name."""
    parts = [] if path.name == "__init__.py" else [path.stem]
    d = path.parent
    while (d / "__init__.py").exists() and d != d.parent:
        parts.insert(0, d.name)
        if d == root:
            break
        d = d.parent
    return ".".join(parts) if parts else path.parent.name


def module_id_for(path: Path, root: Path) -> str:
    rel = path.relative_to(root).with_suffix("")
    parts = list(rel.parts)
    if parts and parts[-1] == "__init__":
        parts[-1] = "__init__"
    return ".".join(parts)


def _first_line(node: ast.AST) -> int:
    lines = [node.lineno]
    for dec in getattr(node, "decorator_list", []) or []:
        lines.append(dec.lineno)
    return min(lines)


def _signature(fn: ast.FunctionDef | ast.AsyncFunctionDef) -> str:
    try:
        args = ast.unparse(fn.args)
    except Exception:  # pragma: no cover - defensive
        args = "..."
    ret = ""
    if fn.returns is not None:
        try:
            ret = " -> " + ast.unparse(fn.returns)
        except Exception:  # pragma: no cover
            pass
    return f"({args}){ret}"


class _Collector(ast.NodeVisitor):
    def __init__(self, project: Project, module_node: Node, abs_file: str):
        self.p = project
        self.module = module_node
        self.abs_file = abs_file
        self.stack: list[tuple[Node, str]] = []  # (node, qualname prefix)

    def _prefix(self) -> str:
        return self.stack[-1][1] if self.stack else ""

    def _parent(self) -> Node:
        return self.stack[-1][0] if self.stack else self.module

    def _add(self, ast_node, kind: str) -> Node:
        prefix = self._prefix()
        qual = f"{prefix}{ast_node.name}"
        node_id = f"{self.module.id}:{qual}"
        if node_id in self.p.nodes:  # redefinition, e.g. inside if/else
            node_id = f"{node_id}@{ast_node.lineno}"
        parent = self._parent()
        n = Node(
            id=node_id, kind=kind, name=ast_node.name, parent=parent.id,
            file=self.module.file, lineno=ast_node.lineno,
            end_lineno=getattr(ast_node, "end_lineno", ast_node.lineno),
            qualname=qual, module=self.module.module,
            doc=(ast.get_docstring(ast_node) or None),
            decorators=[_safe_unparse(d) for d in ast_node.decorator_list],
            is_async=isinstance(ast_node, ast.AsyncFunctionDef),
        )
        if kind == "function":
            n.signature = _signature(ast_node)
        if _first_line(ast_node) != ast_node.lineno:
            n.start_lineno = _first_line(ast_node)
        if n.doc and len(n.doc) > 400:
            n.doc = n.doc[:400] + "..."
        self.p.nodes[node_id] = n
        parent.children.append(node_id)
        self.p.code_index[(self.abs_file, _first_line(ast_node))] = node_id
        self.p.code_index.setdefault((self.abs_file, ast_node.lineno), node_id)
        return n

    def visit_ClassDef(self, node: ast.ClassDef):
        n = self._add(node, "class")
        self.stack.append((n, f"{n.qualname}."))
        self.generic_visit(node)
        self.stack.pop()

    def _visit_func(self, node):
        n = self._add(node, "function")
        self.stack.append((n, f"{n.qualname}.<locals>."))
        self.generic_visit(node)
        self.stack.pop()

    visit_FunctionDef = _visit_func
    visit_AsyncFunctionDef = _visit_func

    def visit_Lambda(self, node: ast.Lambda):
        # Lambdas are mapped at runtime by (file, line); give them a node so
        # their calls show up, but keep them out of the tree to avoid noise.
        prefix = self._prefix()
        qual = f"{prefix}<lambda>"
        node_id = f"{self.module.id}:{qual}@{node.lineno}"
        if node_id not in self.p.nodes:
            parent = self._parent()
            self.p.nodes[node_id] = Node(
                id=node_id, kind="lambda", name="<lambda>", parent=parent.id,
                file=self.module.file, lineno=node.lineno,
                end_lineno=getattr(node, "end_lineno", node.lineno),
                qualname=qual, module=self.module.module,
                signature=f"({_safe_unparse(node.args)})",
            )
            self.p.code_index.setdefault((self.abs_file, node.lineno), node_id)
        self.generic_visit(node)


def _safe_unparse(node) -> str:
    try:
        return ast.unparse(node)
    except Exception:  # pragma: no cover
        return "?"


def _ensure_dir(project: Project, rel_dir: Path) -> Node:
    key = rel_dir.as_posix() if str(rel_dir) not in ("", ".") else "."
    node_id = f"dir:{key}"
    if node_id in project.nodes:
        return project.nodes[node_id]
    if key == ".":
        node = Node(id=node_id, kind="directory", name=project.root.name or str(project.root),
                    parent=None, file=".")
    else:
        parent = _ensure_dir(project, rel_dir.parent)
        node = Node(id=node_id, kind="directory", name=rel_dir.name, parent=parent.id, file=key)
        parent.children.append(node_id)
    project.nodes[node_id] = node
    return node


def analyze_project(root: str | os.PathLike, files: list[Path] | None = None) -> Project:
    root = Path(root).resolve()
    project = Project(root=root, nodes={}, code_index={}, trees={}, sources={}, errors={})
    _ensure_dir(project, Path("."))

    paths = files if files is not None else list(iter_python_files(root))
    for path in paths:
        path = path.resolve()
        rel = path.relative_to(root)
        dir_node = _ensure_dir(project, rel.parent)
        mod_id = module_id_for(path, root)
        try:
            source = path.read_text(encoding="utf-8")
        except UnicodeDecodeError:
            source = path.read_text(encoding="latin-1")
        mod = Node(
            id=mod_id, kind="module", name=path.stem if path.name != "__init__.py" else "__init__",
            parent=dir_node.id, file=rel.as_posix(), lineno=1,
            end_lineno=source.count("\n") + 1,
            module=importable_module_name(path, root), qualname="<module>",
        )
        project.nodes[mod_id] = mod
        dir_node.children.append(mod_id)
        project.sources[mod_id] = source
        abs_file = norm_path(path)
        try:
            tree = ast.parse(source, filename=str(path))
        except SyntaxError as exc:
            project.errors[mod_id] = f"SyntaxError: {exc}"
            continue
        mod.doc = ast.get_docstring(tree)
        if mod.doc and len(mod.doc) > 400:
            mod.doc = mod.doc[:400] + "..."
        project.trees[mod_id] = tree
        _Collector(project, mod, abs_file).visit(tree)

    _prune_empty_dirs(project)

    from .callgraph import build_call_edges
    project.call_edges = build_call_edges(project)
    return project


def _prune_empty_dirs(project: Project) -> None:
    def has_content(node_id: str) -> bool:
        node = project.nodes[node_id]
        if node.kind != "directory":
            return True
        node.children = [c for c in node.children if has_content(c)]
        return bool(node.children) or node.parent is None

    has_content(project.root_id)
    reachable: set[str] = set()
    stack = [project.root_id]
    while stack:
        nid = stack.pop()
        reachable.add(nid)
        stack.extend(project.nodes[nid].children)
    for nid in [n for n, v in project.nodes.items() if v.kind == "directory" and n not in reachable]:
        del project.nodes[nid]
