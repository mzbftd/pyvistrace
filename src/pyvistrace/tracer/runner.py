"""Run a script or module under the tracer and store the recording."""

from __future__ import annotations

import os
import runpy
import sys
import traceback
from pathlib import Path

from ..analyzer.structure import analyze_project
from ..store.sqlite import TraceWriter
from ..values import Limits, Serializer
from .backends import make_backend
from .recorder import Recorder, TraceLimits


def default_db(root: str | os.PathLike) -> Path:
    base = Path(root).resolve()
    db = base / ".pyvistrace" / "trace.db"
    legacy = base / ".pygraph" / "trace.db"  # recordings from before the rename
    if not db.exists() and legacy.exists():
        return legacy
    return db


def run(target: str, args: list[str], *, root: str | os.PathLike | None = None, module: bool = False,
        db: str | os.PathLike | None = None, limits: TraceLimits | None = None,
        value_limits: Limits | None = None, backend: str | None = None, quiet: bool = False) -> dict:
    """Trace ``target`` (a script path, or a module name if ``module``).

    Returns a summary dict with run id, status and counters.
    """
    if module:
        root = Path(root or os.getcwd()).resolve()
    else:
        script = Path(target).resolve()
        if not script.exists():
            raise FileNotFoundError(target)
        root = Path(root).resolve() if root else _guess_root(script)
    db_path = Path(db) if db else default_db(root)

    project = analyze_project(root)
    writer = TraceWriter(db_path)
    recorder = Recorder(root, writer, project, limits, Serializer(value_limits))
    be = make_backend(recorder, backend)
    argv = [target, *args]
    run_id = writer.begin_run(argv, os.getcwd(), root, sys.version.split()[0], be.name)

    saved_argv = sys.argv[:]
    saved_modules = set(sys.modules)
    sys.argv = list(argv)
    # like plain python: sys.path[0] is the script's folder (or the current
    # folder for -m) and replaces pyvistrace's own entry instead of adding to it
    path_entry = os.getcwd() if module else str(Path(target).resolve().parent)
    saved_path0 = sys.path[0] if sys.path else None
    if sys.path:
        sys.path[0] = path_entry
    else:
        sys.path.append(path_entry)

    status, error, exit_code = "ok", None, 0
    if not quiet:
        print(f"[pyvistrace] tracing {target} (root: {root}, backend: {be.name})", file=sys.stderr)
    be.start()
    try:
        if module:
            runpy.run_module(target, run_name="__main__", alter_sys=True)
        else:
            runpy.run_path(str(Path(target).resolve()), run_name="__main__")
    except SystemExit as exc:
        code = exc.code
        if code not in (None, 0):
            status, error = "exit", f"SystemExit({code!r})"
            # same exit status Python itself would give
            exit_code = code if isinstance(code, int) else 1
            if not isinstance(code, int) and not quiet:
                print(code, file=sys.stderr)
    except KeyboardInterrupt:
        status, error, exit_code = "interrupted", "KeyboardInterrupt", 130
    except BaseException:
        status, error, exit_code = "error", traceback.format_exc(limit=30), 1
    finally:
        be.stop()
        recorder.close_open_calls()
        sys.argv = saved_argv
        if saved_path0 is not None and sys.path and sys.path[0] == path_entry:
            sys.path[0] = saved_path0
        # forget modules the program imported so a later run re-imports them
        for name in [m for m in sys.modules if m not in saved_modules]:
            del sys.modules[name]
    stats = recorder.stats()
    writer.end_run(status, error, stats)
    writer.close()
    summary = {"run_id": run_id, "status": status, "error": error, "exit_code": exit_code,
               "db": str(db_path), "root": str(root), **stats}
    if not quiet:
        print(f"[pyvistrace] run {run_id}: {status}, {stats['calls']} calls recorded -> {db_path}",
              file=sys.stderr)
        if stats["skipped_calls"]:
            why = []
            if stats["skipped_depth"]:
                why.append(f"{stats['skipped_depth']} deeper than --max-depth {stats['max_depth']}")
            if stats["saturated"]:
                why.append(f"limit of {stats['max_calls']} calls (--max-calls) reached")
            print(f"[pyvistrace] {stats['skipped_calls']} calls not recorded: {'; '.join(why)}", file=sys.stderr)
        if error and status == "error":
            print(error, file=sys.stderr)
        try:
            shown = Path(root).relative_to(Path.cwd().resolve())
        except ValueError:
            shown = Path(root)
        shown_s = str(shown)
        if shown_s == ".":
            serve_cmd = "pyvistrace serve"
        else:
            serve_cmd = f"pyvistrace serve \"{shown_s}\"" if " " in shown_s else f"pyvistrace serve {shown_s}"
        if db is not None:
            serve_cmd += f" --db \"{db_path}\""
        print(f"[pyvistrace] view it with: {serve_cmd}", file=sys.stderr)
    return summary


def _guess_root(script: Path) -> Path:
    """Nearest ancestor with project markers, else the script's directory."""
    markers = ("pyproject.toml", "setup.py", "setup.cfg", ".git", "requirements.txt")
    d = script.parent
    for candidate in [d, *d.parents]:
        if any((candidate / m).exists() for m in markers):
            return candidate
    return d
