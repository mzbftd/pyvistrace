"""Recording inside a process started by ``pyvistrace exec``.

The process's own program runs normally; recording starts before it and
ends at interpreter exit (``atexit``), with uncaught exceptions noted via
``sys.excepthook``.
"""

from __future__ import annotations

import atexit
import os
import sys
import traceback

from .session import Session, limits_from_dict, report


def start_recording(cfg: dict, claim: str) -> None:
    limits, value_limits = limits_from_dict(cfg.get("limits", {}))
    argv = list(getattr(sys, "orig_argv", None) or sys.argv)
    session = Session(cfg["root"], cfg["db"], argv, limits=limits, value_limits=value_limits,
                      backend=cfg.get("backend"))
    state = {"status": "ok", "error": None, "exit_code": 0}

    previous_hook = sys.excepthook

    def excepthook(exc_type, exc, tb):
        if issubclass(exc_type, KeyboardInterrupt):
            state.update(status="interrupted", error="KeyboardInterrupt", exit_code=130)
        else:
            state.update(status="error", exit_code=1,
                         error="".join(traceback.format_exception(exc_type, exc, tb, limit=30)))
        previous_hook(exc_type, exc, tb)

    sys.excepthook = excepthook

    def finish():
        try:
            summary = session.stop(state["status"], state["error"], state["exit_code"])
            if not cfg.get("quiet"):
                report(summary, True)
        finally:
            try:
                os.remove(claim)
            except OSError:
                pass

    # registered first, so it runs last: the program's own atexit handlers
    # are still recorded
    atexit.register(finish)
    session.start()
