"""Backend-independent recording logic.

The backends (``sys.monitoring`` on 3.12+, ``sys.settrace`` before) call
``on_start`` / ``on_line`` / ``on_return`` / ``on_unwind`` with the code
object and frame of project code. The recorder keeps a per-thread stack of
active calls, snapshots arguments, locals that changed after each line,
return values and exceptions, and hands rows to the ``TraceWriter``.

A line step stores the locals changed *by* that line, so the UI can say
"after line 12: x = ...".
"""

from __future__ import annotations

import itertools
import os
import threading
import time
import types
from dataclasses import dataclass, field
from pathlib import Path

from ..analyzer.structure import EXCLUDED_DIRS, Project, module_id_for, norm_path
from ..store.sqlite import TraceWriter
from ..values import Serializer, fingerprint

_OWN_DIR = norm_path(Path(__file__).resolve().parents[1])

_MISSING = object()
# module-level names that are definitions, not data
_MODULE_NOISE = (types.ModuleType, types.FunctionType, type)

CO_VARARGS = 0x04
CO_VARKEYWORDS = 0x08


@dataclass
class TraceLimits:
    max_calls: int = 200_000            # recorded calls per run
    max_steps_per_call: int = 2_000     # recorded line steps per call
    max_line_hits: int = 50             # recorded executions of one line per call
    max_depth: int = 400                # recursion depth that is still recorded
    record_lines: bool = True           # line steps + locals diffs
    include: list[str] = field(default_factory=list)   # extra paths to trace
    exclude: list[str] = field(default_factory=list)   # paths/globs not to trace


@dataclass
class CodeInfo:
    node_id: str
    qualname: str
    file: str  # relative posix
    arg_names: tuple[str, ...]
    is_module: bool


class _Active:
    __slots__ = (
        "args",
        "call_id",
        "code",
        "depth",
        "fps",
        "frame",
        "info",
        "kind",
        "last_line",
        "last_seq",
        "line_hits",
        "n_steps",
        "parent_id",
        "seq_start",
        "stale",
        "steps",
        "t_start",
        "truncated",
    )

    def __init__(self):
        self.steps: list = []
        self.fps: dict = {}
        self.line_hits: dict[int, int] = {}
        self.n_steps = 0
        self.truncated = False
        self.last_line = None
        self.last_seq = None
        self.stale = False  # fingerprints outdated after unrecorded (throttled) lines


class Recorder:
    def __init__(self, root: str | os.PathLike, writer: TraceWriter, project: Project | None = None,
                 limits: TraceLimits | None = None, serializer: Serializer | None = None):
        self.root = Path(root).resolve()
        self.root_norm = norm_path(self.root)
        self.writer = writer
        self.project = project
        self.limits = limits or TraceLimits()
        self.ser = serializer or Serializer()
        # keyed by identity: code objects compare *equal* across files when name,
        # bytecode and lines match, which would mix up identical functions in
        # different modules. The code object is kept so its id stays unique.
        self._codes: dict[int, tuple[types.CodeType, CodeInfo | None]] = {}
        self._tls = threading.local()
        self._prim_ids: dict[tuple, int] = {}  # small immutable value -> value id
        self._stacks: list[tuple[threading.Thread, list]] = []  # every thread's call stack
        self._seq = itertools.count(1)
        self._t0 = time.perf_counter()
        self.n_calls = 0
        self.n_skipped = 0
        self.saturated = False
        self.n_skipped_depth = 0  # calls deeper than max_depth
        self._include = [norm_path(p) for p in self.limits.include]
        self._exclude = [norm_path(p) for p in self.limits.exclude]

    # -- filtering --------------------------------------------------------------
    def info(self, code: types.CodeType) -> CodeInfo | None:
        hit = self._codes.get(id(code))
        if hit is not None and hit[0] is code:
            return hit[1]
        info = self._make_info(code)
        self._codes[id(code)] = (code, info)
        return info

    def _make_info(self, code: types.CodeType) -> CodeInfo | None:
        name = code.co_name
        if name.startswith("<") and name not in ("<module>", "<lambda>"):
            return None  # comprehensions, genexprs: their effects show in the enclosing frame
        fn = code.co_filename
        if not fn or fn.startswith("<"):
            return None
        path = norm_path(fn)
        if path.startswith(_OWN_DIR + os.sep):
            return None
        in_root = path.startswith(self.root_norm + os.sep)
        inside = in_root or any(path.startswith(p + os.sep) or path == p for p in self._include)
        if not inside:
            return None
        if any(path.startswith(p + os.sep) or path == p for p in self._exclude):
            return None
        # ids and paths come from the real file name: normcase lowercases on Windows,
        # which would not match the ids of the static analysis
        real = Path(os.path.abspath(fn)).resolve()
        if in_root:
            try:
                real.relative_to(self.root)
            except ValueError:  # symlink pointing out of the root
                real = Path(os.path.abspath(fn))
        rel_parts = real.relative_to(self.root).parts if in_root else ()
        if any(part in EXCLUDED_DIRS or part.startswith(".") for part in rel_parts[:-1]):
            return None
        qual = getattr(code, "co_qualname", name)
        node_id = None
        # Module code is identified by its name: a def on line 1 shares the
        # (file, first line) key with the module itself.
        if self.project is not None and name != "<module>":
            node_id = self.project.lookup_code(fn, code.co_firstlineno)
        if in_root:
            mod_id = module_id_for(real, self.root)
            rel = real.relative_to(self.root).as_posix()
        else:
            mod_id = real.stem
            rel = real.as_posix()
        if node_id is None:
            node_id = mod_id if name == "<module>" else f"{mod_id}:{qual}"
        n = code.co_argcount + code.co_kwonlyargcount
        if code.co_flags & CO_VARARGS:
            n += 1
        if code.co_flags & CO_VARKEYWORDS:
            n += 1
        return CodeInfo(node_id=node_id, qualname=qual if name != "<module>" else "<module>",
                        file=rel, arg_names=tuple(code.co_varnames[:n]), is_module=name == "<module>")

    # -- per-thread state ---------------------------------------------------------
    def _stack(self) -> list[_Active]:
        st = getattr(self._tls, "stack", None)
        if st is None:
            st = self._tls.stack = []
            self._tls.busy = False
            self._stacks.append((threading.current_thread(), st))
        return st

    def busy(self) -> bool:
        return getattr(self._tls, "busy", False)

    def _snap(self, value) -> int:
        # Immutable small values (n=3, flags, short strings) repeat endlessly in
        # call-heavy code: remember their value id instead of serialising and
        # hashing them again.
        t = type(value)
        key = None
        if value is None or t is bool or (t is int and -2**62 < value < 2**62):
            key = (t, value)
        elif t is float:
            key = (t, repr(value))  # repr keeps -0.0 and nan apart from 0.0
        elif t is str and len(value) <= 100:
            key = (t, value)
        if key is not None:
            vid = self._prim_ids.get(key)
            if vid is not None:
                return vid
        self._tls.busy = True
        try:
            vid = self.writer.add_snapshot(self.ser.snapshot(value))
        finally:
            self._tls.busy = False
        if key is not None and len(self._prim_ids) < 100_000:
            self._prim_ids[key] = vid
        return vid

    def _fps(self, frame, info: CodeInfo) -> dict:
        out = {}
        is_module = info.is_module
        tls = self._tls
        tls.busy = True
        try:
            for name, value in list(frame.f_locals.items()):
                if (name[:2] == "__" and name[-2:] == "__") or (is_module and isinstance(value, _MODULE_NOISE)):
                    continue
                out[name] = fingerprint(value)
        finally:
            tls.busy = False
        return out

    def _diff(self, act: _Active, frame, snapshot: bool) -> list:
        """Locals that changed since the last check, as [[name, value_id]].

        Runs after every recorded line, so the loop is kept tight.
        """
        is_module = act.info.is_module
        fps = act.fps
        changed = []
        tls = self._tls
        tls.busy = True
        try:
            items = list(frame.f_locals.items())
            current = set()
            for name, value in items:
                if (name[:2] == "__" and name[-2:] == "__") or (is_module and isinstance(value, _MODULE_NOISE)):
                    continue
                current.add(name)
                fp = fingerprint(value)
                if fps.get(name, _MISSING) != fp:
                    fps[name] = fp
                    changed.append((name, value))
            removed = [n for n in fps if n not in current] if len(fps) > len(current) else []
        finally:
            tls.busy = False
        for name in removed:  # del x
            del fps[name]
        if not snapshot:
            return []
        changes = [[name, self._snap(value)] for name, value in changed]
        changes += [[name, None] for name in removed]
        return changes
    # -- events -------------------------------------------------------------------
    def on_start(self, code, frame, kind: str = "call") -> bool:
        """Returns False when this code object is never traced (caller may disable)."""
        info = self.info(code)
        if info is None:
            return False
        if self.busy():
            return True
        stack = self._stack()
        if self.saturated:
            self.n_skipped += 1
            return True
        if len(stack) >= self.limits.max_depth:
            self.n_skipped += 1
            self.n_skipped_depth += 1
            return True
        if self.n_calls >= self.limits.max_calls:
            self.saturated = True
            self.n_skipped += 1
            return True
        self.n_calls += 1
        act = _Active()
        act.call_id = self.writer.new_call_id()
        act.code = code
        act.frame = frame
        act.info = info
        act.kind = kind
        parent = stack[-1] if stack else None
        act.parent_id = parent.call_id if parent else None
        act.depth = len(stack)
        act.seq_start = next(self._seq)
        act.t_start = time.perf_counter() - self._t0
        args = []
        if kind == "call":
            self._tls.busy = True
            try:
                f_locals = frame.f_locals
                values = [(n, f_locals[n]) for n in info.arg_names if n in f_locals]
            finally:
                self._tls.busy = False
            for name, value in values:
                args.append([name, self._snap(value)])
        act.args = args
        act.fps = self._fps(frame, info)
        stack.append(act)
        return True

    def on_line(self, code, frame, line: int) -> bool:
        if self.busy():
            return True
        stack = getattr(self._tls, "stack", None)
        if not stack or stack[-1].frame is not frame:
            return self.info(code) is not None
        act = stack[-1]
        if not self.limits.record_lines:
            return True
        throttled = act.n_steps >= self.limits.max_steps_per_call
        hits = act.line_hits.get(line, 0) + 1
        act.line_hits[line] = hits
        if hits > self.limits.max_line_hits:
            throttled = True
        if act.last_line is not None:
            # attribute what the previous (recorded) line changed
            act.steps.append((act.last_line, act.last_seq, self._diff(act, frame, snapshot=True)))
            act.n_steps += 1
        elif act.stale and not throttled:
            # back from unrecorded lines: take a fresh baseline instead of having
            # compared all locals after every one of them
            act.fps = self._fps(frame, act.info)
            act.stale = False
        if throttled:
            act.truncated = True
            act.stale = True
            act.last_line = None
        else:
            act.last_line = line
            act.last_seq = next(self._seq)
        return True

    def _finish(self, act: _Active, frame, *, kind: str, value=None) -> None:
        if self.limits.record_lines and act.last_line is not None:
            changes = self._diff(act, frame, snapshot=True)
            act.steps.append((act.last_line, act.last_seq, changes))
            act.n_steps += 1
        row = {
            "id": act.call_id, "parent_id": act.parent_id, "node_id": act.info.node_id,
            "qualname": act.info.qualname, "file": act.info.file, "line": act.code.co_firstlineno,
            "depth": act.depth, "thread": threading.current_thread().name, "kind": act.kind,
            "seq_start": act.seq_start, "seq_end": next(self._seq), "t_start": act.t_start,
            "t_end": time.perf_counter() - self._t0, "args": act.args, "n_steps": act.n_steps,
            "truncated": act.truncated,
        }
        if kind == "return":
            row["ret"] = self._snap(value)
        elif kind == "yield":
            row["ret"] = self._snap(value)
            row["yielded"] = 1
        elif kind == "unwind":
            row["exc"] = self._snap(value)
        self.writer.add_call(row)
        if act.steps:
            self.writer.add_steps(act.call_id, act.steps, row["seq_end"])

    def _pop(self, frame) -> _Active | None:
        stack = getattr(self._tls, "stack", None)
        if not stack:
            return None
        if stack[-1].frame is frame:
            return stack.pop()
        # Missed events (e.g. tracing started mid-call): unwind to the frame.
        for i in range(len(stack) - 1, -1, -1):
            if stack[i].frame is frame:
                while len(stack) > i + 1:
                    orphan = stack.pop()
                    orphan.truncated = True
                    self._finish(orphan, orphan.frame, kind="lost")
                return stack.pop()
        return None

    def on_return(self, code, frame, value, kind: str = "return") -> None:
        if self.busy():
            return
        act = self._pop(frame)
        if act is not None:
            self._finish(act, frame, kind=kind, value=value)

    def on_unwind(self, code, frame, exc) -> None:
        if self.busy():
            return
        act = self._pop(frame)
        if act is not None:
            self._finish(act, frame, kind="unwind", value=exc)

    def close_open_calls(self) -> None:
        """Write calls that never returned: the program exited inside them, or
        they run on threads (e.g. daemons) still going when recording stops.
        Without this their recorded child calls would point to missing parents.
        Call after the event source has stopped."""
        me = threading.current_thread()
        for thread, stack in self._stacks:
            while stack:
                act = stack.pop()
                act.truncated = True
                if thread is not me:
                    act.last_line = None  # its frame may still be running: don't read its locals
                self._finish(act, act.frame, kind="lost")

    def stats(self) -> dict:
        return {"calls": self.n_calls, "skipped_calls": self.n_skipped, "saturated": self.saturated,
                "skipped_depth": self.n_skipped_depth, "max_depth": self.limits.max_depth,
                "max_calls": self.limits.max_calls,
                "traced_code_objects": sum(1 for _, v in self._codes.values() if v is not None)}

