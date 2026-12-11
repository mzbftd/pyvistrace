"""Run a script or module under the tracer and store the recording."""

from __future__ import annotations

import os
import runpy
import sys
import traceback
from pathlib import Path

from ..values import Limits
from .recorder import TraceLimits
from .session import Session, default_db, report, serve_hint

__all__ = ["default_db", "run"]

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
        if script.is_dir() and not (script / "__main__.py").exists():
            raise FileNotFoundError(
                f"{target} is a folder without __main__.py: give the script to run, "
                f"e.g. pyvistrace run {Path(target) / 'main.py'}")
        # a folder (with __main__.py) is itself the place to start looking
        root = Path(root).resolve() if root else _guess_root(script / "__main__.py" if script.is_dir() else script)
    argv = [target, *args]
    session = Session(root, db, argv, limits=limits, value_limits=value_limits, backend=backend)
    db_path = session.db_path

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
        print(f"[pyvistrace] tracing {target} (root: {root}, backend: {session.backend.name})", file=sys.stderr)
    session.start()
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
        summary = session.stop(status, error, exit_code)
        sys.argv = saved_argv
        if saved_path0 is not None and sys.path and sys.path[0] == path_entry:
            sys.path[0] = saved_path0
        # forget the project's own modules so a later run in this process sees
        # fresh code; libraries stay loaded (numpy and other C extensions
        # cannot be imported twice in one process, which `run --serve` needs)
        root_s = os.path.normcase(str(Path(root).resolve())) + os.sep
        for name in [m for m in sys.modules if m not in saved_modules]:
            origin = getattr(sys.modules.get(name), "__file__", None) or ""
            if name == "__main__" or os.path.normcase(os.path.abspath(origin)).startswith(root_s):
                del sys.modules[name]
    if not quiet:
        report(summary, db is not None)
        if error and status == "error":
            print(error, file=sys.stderr)
        print(f"[pyvistrace] view it with: {serve_hint(Path(root), db_path, db is not None)}", file=sys.stderr)
    return summary


def _guess_root(script: Path) -> Path:
    """Nearest ancestor with project markers, else the script's directory."""
    markers = ("pyproject.toml", "setup.py", "setup.cfg", ".git", "requirements.txt")
    d = script.parent
    for candidate in [d, *d.parents]:
        if any((candidate / m).exists() for m in markers):
            return candidate
    return d
