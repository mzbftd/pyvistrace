"""Loaded by Python at start-up in processes launched by ``pyvistrace exec``.

``pyvistrace exec`` puts this folder on PYTHONPATH and its settings into the
PYVISTRACE_EXEC environment variable. Each Python process that starts then
records itself, so programs started indirectly (batch files, shell scripts,
test runners, launchers) are traced too.

Rules for this file: never break the program (all errors are reported and
swallowed), and run any sitecustomize the environment already had.
"""

import os
import sys


def _start():
    cfg_text = os.environ.get("PYVISTRACE_EXEC")
    if not cfg_text:
        return
    import json

    cfg = json.loads(cfg_text)
    # One process at a time records; parallel ones (workers, pools) skip, the
    # next process started after this one ends records as a new run.
    claim = cfg["db"] + ".claim"
    try:
        fd = os.open(claim, os.O_CREAT | os.O_EXCL | os.O_WRONLY)
    except FileExistsError:
        return
    os.write(fd, str(os.getpid()).encode())
    os.close(fd)
    try:
        # import pyvistrace from where `exec` runs it, without leaving that
        # folder on sys.path for the program itself
        sys.path.insert(0, cfg["pkg_parent"])
        try:
            from pyvistrace.tracer.boot import start_recording
        finally:
            if sys.path and sys.path[0] == cfg["pkg_parent"]:
                del sys.path[0]
        start_recording(cfg, claim)
    except Exception as exc:
        try:
            os.remove(claim)
        except OSError:
            pass
        print(f"[pyvistrace] not recording this process ({type(exc).__name__}: {exc})", file=sys.stderr)


def _chain_original_sitecustomize():
    """Run the sitecustomize module this one shadows, if there is one."""
    import importlib.machinery
    import importlib.util

    here = os.path.dirname(os.path.abspath(__file__))
    paths = [p for p in sys.path if os.path.abspath(p or os.curdir) != here]
    spec = importlib.machinery.PathFinder.find_spec("sitecustomize", paths)
    if spec is None or spec.loader is None:
        return
    module = importlib.util.module_from_spec(spec)
    sys.modules["sitecustomize"] = module
    spec.loader.exec_module(module)


try:
    _start()
except Exception as _exc:  # pragma: no cover - last line of defence
    print(f"[pyvistrace] start-up hook failed: {_exc}", file=sys.stderr)
_chain_original_sitecustomize()
