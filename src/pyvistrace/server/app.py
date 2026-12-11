"""HTTP API and static frontend."""

from __future__ import annotations

import hashlib
import math
import threading
from pathlib import Path

from fastapi import FastAPI, HTTPException, Query, Request
from fastapi.middleware.gzip import GZipMiddleware
from fastapi.responses import FileResponse, HTMLResponse, Response
from fastapi.staticfiles import StaticFiles

from .. import __version__
from ..analyzer.cfg import build_cfg
from ..analyzer.structure import Project, analyze_project
from ..analyzer.symbols import symbols_for
from ..store.sqlite import TraceStore
from .flows import compute_flows

STATIC_DIR = Path(__file__).resolve().parents[1] / "web" / "static"


class State:
    def __init__(self, root: Path, db: Path):
        self.root = root
        self.db = db
        self._project: Project | None = None
        self._store: TraceStore | None = None
        self._lock = threading.Lock()
        self.array_cache: dict = {}
        self.flow_cache: dict = {}  # (run, focus) -> flows

    @property
    def project(self) -> Project:
        with self._lock:
            if self._project is None:
                self._project = analyze_project(self.root)
            return self._project

    def refresh(self) -> None:
        with self._lock:
            self._project = None

    @property
    def store(self) -> TraceStore | None:
        if self._store is None and self.db.exists():
            self._store = TraceStore(self.db)
        return self._store


def create_app(root: str | Path, db: str | Path) -> FastAPI:
    state = State(Path(root).resolve(), Path(db).resolve())
    app = FastAPI(title="pyvistrace", version=__version__)
    app.state.pyvistrace = state
    # the project structure of a big code base is several MB of JSON
    app.add_middleware(GZipMiddleware, minimum_size=2048)

    def store_or_404() -> TraceStore:
        s = state.store
        if s is None:
            raise HTTPException(404, "no recording yet: run `pyvistrace run <script.py>` first")
        return s

    # -- structure -------------------------------------------------------------
    @app.get("/api/info")
    def info():
        return {"version": __version__, "root": str(state.root), "db": str(state.db),
                "has_trace": state.db.exists()}

    @app.get("/api/project")
    def project(refresh: bool = False):
        if refresh:
            state.refresh()
            state.flow_cache.clear()
        return state.project.to_dict()

    @app.get("/api/node")
    def node(id: str, run: int | None = None):
        p = state.project
        n = p.nodes.get(id)
        if n is None:
            raise HTTPException(404, f"unknown node {id}")
        out = n.to_dict()
        mod_id = p.module_of(id) if n.kind != "directory" else None
        if mod_id and mod_id in p.sources:
            src = p.sources[mod_id]
            lines = src.splitlines()
            start, end = (n.start_lineno or n.lineno or 1), (n.end_lineno or len(lines))
            if n.kind == "module":
                start, end = 1, len(lines)
            out["source"] = {"start": start, "lines": lines[start - 1:end]}
            tree = p.trees.get(mod_id)
            if tree is not None and n.kind in ("function", "module", "lambda", "class"):
                name = None if n.kind == "module" else n.name
                cfg = build_cfg(tree, src, name, None if n.kind == "module" else n.lineno)
                if cfg is not None:
                    out["cfg"] = cfg
                # where the names used here are defined (hover help)
                out.update(symbols_for(p, id))
        if run is not None and state.store is not None:
            out["line_hits"] = state.store.line_hits(run, id)
        return out

    # -- runs ------------------------------------------------------------------
    @app.get("/api/runs")
    def runs():
        s = state.store
        return s.runs() if s else []

    @app.get("/api/runs/{run_id}/overview")
    def overview(run_id: int):
        s = store_or_404()
        return {"node_stats": s.node_stats(run_id), "edges": s.runtime_edges(run_id),
                "total_calls": s.count_calls(run_id)}

    @app.get("/api/runs/{run_id}/calls")
    def calls(run_id: int, node: str | None = None, parent: int | None = None, root: bool = False,
              limit: int = Query(200, le=5000), offset: int = 0, q: str | None = None):
        s = store_or_404()
        items = s.calls(run_id, node_id=node, parent_id=parent, root_only=root, limit=limit, offset=offset,
                        search=q or None)
        total = s.count_calls(run_id, node, q or None) if parent is None and not root else None
        return {"items": items, "total": total}

    @app.get("/api/runs/{run_id}/edge")
    def edge(run_id: int, source: str, target: str, limit: int = Query(200, le=5000)):
        return store_or_404().calls_between(run_id, source, target, limit)

    @app.get("/api/runs/{run_id}/flows")
    def flows(run_id: int, focus: str):
        """Runtime edges between the children of `focus`, grouped into call chains."""
        if focus not in state.project.nodes:
            raise HTTPException(404, f"unknown node {focus}")
        key = (run_id, focus)
        cached = state.flow_cache.get(key)
        if cached is None:
            cached = compute_flows(state.project, store_or_404().call_rows(run_id), focus)
            state.flow_cache[key] = cached
            while len(state.flow_cache) > 64:
                state.flow_cache.pop(next(iter(state.flow_cache)))
        return cached

    @app.get("/api/calls")
    def calls_by_ids(ids: str):
        try:
            id_list = [int(x) for x in ids.split(",") if x.strip()][:1000]
        except ValueError:
            raise HTTPException(400, "ids must be comma separated integers") from None
        return store_or_404().calls_by_ids(id_list)

    @app.get("/api/calls/{call_id}")
    def call(call_id: int):
        c = store_or_404().call(call_id)
        if c is None:
            raise HTTPException(404, "unknown call")
        return c

    @app.get("/api/calls/{call_id}/steps")
    def steps(call_id: int):
        return store_or_404().steps(call_id)

    # -- values ------------------------------------------------------------------
    @app.get("/api/values/{value_id}")
    def value(value_id: int):
        v = store_or_404().value(value_id)
        if v is None:
            raise HTTPException(404, "unknown value")
        return v

    @app.get("/api/values/{value_id}/uses")
    def value_uses(value_id: int, run: int, limit: int = Query(100, le=1000)):
        """Where this value (same content) occurs in a run: arguments, return
        values, exceptions and locals of calls. Shows data moving between calls."""
        return store_or_404().value_uses(value_id, run, limit)

    def load_array(blob_id: int):
        """Decoded arrays are cached; slicing a big tensor repeatedly stays fast."""
        try:
            from ..values import arrays as A
        except ImportError:
            raise HTTPException(501, "numpy is required to render arrays") from None
        arr = state.array_cache.get(blob_id)
        if arr is None:
            b = store_or_404().blob(blob_id)
            if b is None or b[0] != "application/x-npy+zlib":
                raise HTTPException(404, "no array data under this id")
            arr = A.decode_npy(b[1])
            state.array_cache[blob_id] = arr
            while len(state.array_cache) > 16:
                state.array_cache.pop(next(iter(state.array_cache)))
        return A, arr

    @app.get("/api/arrays/{blob_id}/render")
    def render(blob_id: int, sel: str = "", mode: str = "auto", cmap: str = "auto",
               channel_axis: int | None = None, bgr: bool = False):
        A, arr = load_array(blob_id)
        try:
            result = A.render_selection(arr, sel, mode, cmap, channel_axis, bgr)
            sub = arr[A.parse_selection(sel, arr.ndim)]
        except (ValueError, IndexError, TypeError) as exc:
            raise HTTPException(400, str(exc)) from None
        if result is None:
            raise HTTPException(400, "nothing to render")
        png, w, h, info_ = result
        headers = {"X-Render-Info": _header_json({**info_, "width": w, "height": h,
                                                  "shape": list(sub.shape)}),
                   "Access-Control-Expose-Headers": "X-Render-Info"}
        return Response(png, media_type="image/png", headers=headers)

    @app.get("/api/arrays/{blob_id}/cells")
    def cells(blob_id: int, sel: str = "", max_cells: int = Query(65536, le=262144)):
        """Raw numbers of a <=2-D selection, for hover read-outs and tables."""
        A, arr = load_array(blob_id)
        try:
            sub = arr[A.parse_selection(sel, arr.ndim)]
        except (ValueError, IndexError, TypeError) as exc:
            raise HTTPException(400, str(exc)) from None
        if sub.ndim > 2:
            raise HTTPException(400, "select at most 2 dimensions")
        if sub.dtype.kind == "c":
            sub = abs(sub)
        flat = sub.reshape(-1)[:max_cells]
        return {"shape": list(sub.shape), "values": [_num(x) for x in flat.tolist()],
                "truncated": sub.size > max_cells}

    @app.get("/api/blobs/{blob_id}")
    def blob(blob_id: int, request: Request):
        b = store_or_404().blob(blob_id)
        if b is None:
            raise HTTPException(404, "unknown blob")
        mime, data = b
        if mime != "image/png":
            raise HTTPException(415, "not an image")
        # ids restart when a recording is replaced, so the id alone must not be cached
        # forever: revalidate by content
        etag = '"' + hashlib.sha1(data).hexdigest() + '"'
        headers = {"Cache-Control": "no-cache", "ETag": etag}
        if request.headers.get("if-none-match") == etag:
            return Response(status_code=304, headers=headers)
        return Response(data, media_type=mime, headers=headers)

    # -- frontend ------------------------------------------------------------------
    index = STATIC_DIR / "index.html"
    if index.exists():
        assets = STATIC_DIR / "assets"
        if assets.exists():
            app.mount("/assets", StaticFiles(directory=assets), name="assets")

        @app.get("/{path:path}", include_in_schema=False)
        def spa(path: str):
            f = (STATIC_DIR / path).resolve()
            if path and f.is_file() and STATIC_DIR in f.parents:
                return FileResponse(f)
            # always revalidate the page, so an updated install loads its new assets
            return FileResponse(index, headers={"Cache-Control": "no-cache"})
    else:
        @app.get("/", include_in_schema=False)
        def missing_frontend():
            return HTMLResponse(
                "<h1>pyvistrace</h1><p>The web UI is not built. Run <code>npm install && npm run build</code> "
                "in <code>frontend/</code>, or use the API under <a href='/docs'>/docs</a>.</p>")

    return app


def _num(x):
    if isinstance(x, float) and not math.isfinite(x):
        return repr(x)
    if isinstance(x, complex):
        return repr(x)
    return x


def _header_json(d: dict) -> str:
    import json
    return json.dumps(d, default=str)
