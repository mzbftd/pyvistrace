"""Command line: pyvistrace analyze | run | serve."""

from __future__ import annotations

import argparse
import json
import sys
import threading
import webbrowser
from pathlib import Path

from . import __version__


def _cmd_analyze(ns) -> int:
    from .analyzer import analyze_project
    root = Path(ns.path).resolve()
    project = analyze_project(root)
    out = Path(ns.output) if ns.output else root / ".pyvistrace" / "structure.json"
    from .store.sqlite import ensure_dir
    ensure_dir(out.parent)
    out.write_text(json.dumps(project.to_dict(), indent=1), encoding="utf-8")
    counts: dict[str, int] = {}
    for n in project.nodes.values():
        counts[n.kind] = counts.get(n.kind, 0) + 1
    summary = ", ".join(f"{v} {k}" for k, v in sorted(counts.items()))
    print(f"{summary}; {len(project.call_edges)} static call edges -> {out}")
    for mod, err in project.errors.items():
        print(f"  warning: {mod}: {err}", file=sys.stderr)
    return 0


def _cmd_run(ns) -> int:
    from .tracer import TraceLimits, run
    from .values import Limits
    limits = TraceLimits(
        max_calls=ns.max_calls, max_steps_per_call=ns.max_steps, max_line_hits=ns.max_line_hits,
        max_depth=ns.max_depth,
        record_lines=not ns.no_lines, include=ns.include or [], exclude=ns.exclude or [],
    )
    vlimits = Limits(max_array_bytes=int(ns.max_array_mb * 2**20))
    summary = run(ns.target, ns.args, root=ns.root, module=ns.module, db=ns.db, limits=limits,
                  value_limits=vlimits, backend=ns.backend)
    if ns.serve:
        serve_ns = argparse.Namespace(path=summary["root"], db=summary["db"], host="127.0.0.1", port=None,
                                      no_browser=False)
        _cmd_serve(serve_ns)
    return summary["exit_code"]


def _cmd_runs(ns) -> int:
    import time
    from .store.sqlite import TraceStore
    from .tracer.runner import default_db
    db = Path(ns.db) if ns.db else default_db(Path(ns.path).resolve())
    if not db.exists():
        print(f"[pyvistrace] no trace database at {db}", file=sys.stderr)
        return 1
    store = TraceStore(db)
    runs = store.runs()  # newest first
    delete: list[int] = []
    if ns.delete:
        known = {r["id"] for r in runs}
        missing = [i for i in ns.delete if i not in known]
        if missing:
            print(f"[pyvistrace] unknown run(s): {missing}", file=sys.stderr)
            return 1
        delete = list(ns.delete)
    elif ns.keep is not None:
        delete = [r["id"] for r in runs[ns.keep:]]
    if delete:
        before = db.stat().st_size
        result = store.delete_runs(delete)
        print(f"deleted {result['runs']} run(s), {result['values']} values, {result['blobs']} blobs; "
              f"{before / 2**20:.1f} MB -> {db.stat().st_size / 2**20:.1f} MB")
        runs = store.runs()
    if not runs:
        print("no runs")
    for r in runs:
        started = time.strftime("%Y-%m-%d %H:%M", time.localtime(r["started"]))
        print(f"{r['id']:>4}  {started}  {r['status']:<11} {r['n_calls']:>8} calls  {' '.join(r['argv'])}")
    return 0


def _hint_other_recordings(root: Path, db: Path) -> None:
    """`pyvistrace run` stores recordings under the project root it detects
    (pyproject.toml, .git, ...), which can be a parent of the folder given to
    serve. Point to a parent's recordings when they are newer than ours."""
    from .store.sqlite import TraceStore

    def newest(path: Path) -> float:
        try:
            runs = TraceStore(path).runs()
        except Exception:
            return 0.0
        return max((r["started"] or 0.0 for r in runs), default=0.0)

    mine = newest(db) if db.exists() else 0.0
    for parent in root.parents:
        from .tracer.runner import default_db
        other = default_db(parent)
        if other.exists() and newest(other) > mine:
            print(f"[pyvistrace] note: newer recordings are in {other}, probably made by `pyvistrace run` from "
                  f"{parent}. To see them: pyvistrace serve \"{parent}\"", file=sys.stderr)
            return


DEFAULT_PORT = 8765


def _port_free(host: str, port: int) -> bool:
    import socket
    with socket.socket(socket.AF_INET6 if ":" in host else socket.AF_INET, socket.SOCK_STREAM) as s:
        try:
            s.bind((host, port))
        except OSError:
            return False
    return True


def _pick_port(host: str, requested: int | None) -> int | None:
    """The requested port, or the first free one from the default on."""
    if requested is not None:
        return requested if _port_free(host, requested) else None
    for port in range(DEFAULT_PORT, DEFAULT_PORT + 50):
        if _port_free(host, port):
            return port
    return None


def _cmd_serve(ns) -> int:
    import uvicorn
    from .server import create_app
    from .tracer.runner import default_db
    root = Path(ns.path).resolve()
    if not root.is_dir():
        print(f"[pyvistrace] not a directory: {root}", file=sys.stderr)
        return 2
    db = Path(ns.db) if ns.db else default_db(root)
    port = _pick_port(ns.host, ns.port)
    if port is None:
        what = f"port {ns.port} is" if ns.port is not None else "no free port found, ports are all"
        print(f"[pyvistrace] {what} in use (another pyvistrace serve still running?). "
              f"Stop it or choose one with --port.", file=sys.stderr)
        return 1
    if ns.port is None and port != DEFAULT_PORT:
        print(f"[pyvistrace] port {DEFAULT_PORT} is in use, using {port}", file=sys.stderr)
    ns.port = port
    if not ns.db:
        _hint_other_recordings(root, db)
    if ns.host not in ("127.0.0.1", "localhost", "::1"):
        print(f"[pyvistrace] WARNING: listening on {ns.host} without any authentication. Everyone who can reach "
              f"this port can read the project's source code and every recorded value (which may include "
              f"secrets). Only do this on a trusted network.", file=sys.stderr)
    app = create_app(root, db)
    url = f"http://{ns.host}:{ns.port}/"
    print(f"[pyvistrace] serving {root} at {url}  (trace db: {db})", file=sys.stderr)
    if not ns.no_browser:
        threading.Timer(1.0, lambda: webbrowser.open(url)).start()
    uvicorn.run(app, host=ns.host, port=ns.port, log_level="warning")
    return 0


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(prog="pyvistrace", description=__doc__)
    p.add_argument("--version", action="version", version=f"pyvistrace {__version__}")
    sub = p.add_subparsers(dest="cmd", required=True)

    a = sub.add_parser("analyze", help="static structure of a project")
    a.add_argument("path", nargs="?", default=".")
    a.add_argument("-o", "--output", help="output JSON (default: <path>/.pyvistrace/structure.json)")
    a.set_defaults(func=_cmd_analyze)

    r = sub.add_parser("run", help="run a script or module and record calls, lines and values")
    r.add_argument("-m", dest="module", action="store_true", help="TARGET is a module name")
    r.add_argument("--root", help="project root (default: nearest folder with pyproject/.git/...)")
    r.add_argument("--db", help="trace database (default: <root>/.pyvistrace/trace.db)")
    r.add_argument("--include", action="append", help="additional path to trace (repeatable)")
    r.add_argument("--exclude", action="append", help="path inside the root not to trace (repeatable)")
    r.add_argument("--max-calls", type=int, default=200_000)
    r.add_argument("--max-depth", type=int, default=400, help="deepest call nesting that is recorded")
    r.add_argument("--max-steps", type=int, default=2_000, help="recorded line steps per call")
    r.add_argument("--max-line-hits", type=int, default=50, help="recorded executions of one line per call")
    r.add_argument("--max-array-mb", type=float, default=16.0, help="raw array data kept for slicing")
    r.add_argument("--no-lines", action="store_true", help="record calls only (faster)")
    r.add_argument("--serve", action="store_true", help="open the web UI on the recording afterwards")
    r.add_argument("--backend", choices=["monitoring", "settrace"], help=argparse.SUPPRESS)
    r.add_argument("target")
    r.add_argument("args", nargs=argparse.REMAINDER)
    r.set_defaults(func=_cmd_run)

    rn = sub.add_parser("runs", help="list recorded runs, delete old ones")
    rn.add_argument("path", nargs="?", default=".")
    rn.add_argument("--db", help="trace database (default: <path>/.pyvistrace/trace.db)")
    g = rn.add_mutually_exclusive_group()
    g.add_argument("--delete", type=int, nargs="+", metavar="ID", help="delete these runs")
    g.add_argument("--keep", type=int, metavar="N", help="keep only the newest N runs")
    rn.set_defaults(func=_cmd_runs)

    s = sub.add_parser("serve", help="open the web UI")
    s.add_argument("path", nargs="?", default=".")
    s.add_argument("--db", help="trace database (default: <path>/.pyvistrace/trace.db)")
    s.add_argument("--host", default="127.0.0.1")
    s.add_argument("--port", type=int, default=None, help=f"default: {DEFAULT_PORT} or the next free one")
    s.add_argument("--no-browser", action="store_true")
    s.set_defaults(func=_cmd_serve)
    return p


def main(argv: list[str] | None = None) -> int:
    # no console re-encoding here: `pyvistrace run` must leave the traced
    # program's stdout/stderr exactly as plain python would set them up
    ns = build_parser().parse_args(argv)
    return ns.func(ns)


if __name__ == "__main__":
    sys.exit(main())
