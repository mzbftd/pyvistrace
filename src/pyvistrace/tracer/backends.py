"""Event sources feeding the Recorder.

* ``MonitoringBackend`` uses ``sys.monitoring`` (PEP 669, Python 3.12+). Code
  outside the project is disabled per code location after its first event,
  so library code runs at nearly full speed.
* ``SettraceBackend`` uses ``sys.settrace``/``threading.settrace`` for 3.10
  and 3.11.
"""

from __future__ import annotations

import dis
import sys
import threading

from .recorder import Recorder


class MonitoringBackend:
    name = "sys.monitoring"

    def __init__(self, recorder: Recorder):
        self.r = recorder
        self.tool_id: int | None = None

    def start(self) -> None:
        mon = sys.monitoring
        for tool in (mon.DEBUGGER_ID, mon.PROFILER_ID, 3, 4, 5):
            if mon.get_tool(tool) is None:
                mon.use_tool_id(tool, "pyvistrace")
                self.tool_id = tool
                break
        else:
            raise RuntimeError("no free sys.monitoring tool id")
        E = mon.events
        DISABLE = mon.DISABLE
        r = self.r
        getframe = sys._getframe

        def py_start(code, offset):
            if not r.on_start(code, getframe(1), "call"):
                return DISABLE

        def py_resume(code, offset):
            if not r.on_start(code, getframe(1), "resume"):
                return DISABLE

        def py_throw(code, offset, exc):
            r.on_start(code, getframe(1), "resume")

        def py_return(code, offset, value):
            if r.info(code) is None:
                return DISABLE
            r.on_return(code, getframe(1), value, "return")

        def py_yield(code, offset, value):
            if r.info(code) is None:
                return DISABLE
            r.on_return(code, getframe(1), value, "yield")

        def py_unwind(code, offset, exc):
            if r.info(code) is not None:
                r.on_unwind(code, getframe(1), exc)

        def line(code, lineno):
            if not r.on_line(code, getframe(1), lineno):
                return DISABLE

        t = self.tool_id
        mon.register_callback(t, E.PY_START, py_start)
        mon.register_callback(t, E.PY_RESUME, py_resume)
        mon.register_callback(t, E.PY_THROW, py_throw)
        mon.register_callback(t, E.PY_RETURN, py_return)
        mon.register_callback(t, E.PY_YIELD, py_yield)
        mon.register_callback(t, E.PY_UNWIND, py_unwind)
        events = E.PY_START | E.PY_RESUME | E.PY_THROW | E.PY_RETURN | E.PY_YIELD | E.PY_UNWIND
        if r.limits.record_lines:
            mon.register_callback(t, E.LINE, line)
            events |= E.LINE
        mon.set_events(t, events)

    def stop(self) -> None:
        if self.tool_id is None:
            return
        mon = sys.monitoring
        mon.set_events(self.tool_id, 0)
        for ev in (mon.events.PY_START, mon.events.PY_RESUME, mon.events.PY_THROW,
                   mon.events.PY_RETURN, mon.events.PY_YIELD, mon.events.PY_UNWIND,
                   mon.events.LINE):
            mon.register_callback(self.tool_id, ev, None)
        mon.free_tool_id(self.tool_id)
        mon.restart_events()
        self.tool_id = None


_RETURN_OPS = {dis.opmap[n] for n in ("RETURN_VALUE", "RETURN_CONST") if n in dis.opmap}
CO_GENERATOR_LIKE = 0x20 | 0x80 | 0x200  # generator, coroutine, async generator


class SettraceBackend:
    name = "sys.settrace"

    def __init__(self, recorder: Recorder):
        self.r = recorder
        self._prev = None
        # ids of generator/coroutine frames that have yielded and not finished
        self._suspended: set[int] = set()
        # other threads keep their trace function after stop(); this switches them off
        self.active = False

    def _tracer(self, frame, event, arg):
        r = self.r
        if event != "call" or not self.active:
            return None
        code = frame.f_code
        if r.info(code) is None:
            return None  # no local tracing for this frame
        gen_like = bool(code.co_flags & CO_GENERATOR_LIKE)
        resumed = gen_like and id(frame) in self._suspended
        r.on_start(code, frame, "resume" if resumed else "call")
        pending = {"exc": None}
        suspended = self._suspended

        def local(frame, event, arg):
            if not self.active:
                return None
            if event == "line":
                pending["exc"] = None  # a caught exception does not end the frame
                r.on_line(code, frame, frame.f_lineno)
            elif event == "exception":
                pending["exc"] = arg[1]
            elif event == "return":
                # f_lasti points at YIELD_VALUE up to 3.12 and 3.14, at the following
                # RESUME on 3.13; return opcodes are stable, so test for those.
                op = code.co_code[frame.f_lasti] if 0 <= frame.f_lasti < len(code.co_code) else None
                if arg is None and pending["exc"] is not None and op not in _RETURN_OPS:
                    suspended.discard(id(frame))
                    r.on_unwind(code, frame, pending["exc"])
                elif gen_like and op not in _RETURN_OPS:
                    suspended.add(id(frame))
                    r.on_return(code, frame, arg, "yield")
                else:
                    suspended.discard(id(frame))
                    r.on_return(code, frame, arg, "return")
            return local

        return local

    def start(self) -> None:
        self.active = True
        self._prev = sys.gettrace()
        threading.settrace(self._tracer)
        sys.settrace(self._tracer)

    def stop(self) -> None:
        self.active = False
        sys.settrace(self._prev)
        threading.settrace(None)  # type: ignore[arg-type]


def make_backend(recorder: Recorder, prefer: str | None = None):
    if prefer == "settrace" or not hasattr(sys, "monitoring"):
        return SettraceBackend(recorder)
    return MonitoringBackend(recorder)
