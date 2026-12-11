"""One recording: set up writer, recorder and backend, start, stop.

Used by ``pyvistrace run`` (in-process) and by the bootstrap that
``pyvistrace exec`` injects into Python processes started by other programs.
Only needs the standard library, so it also loads in an interpreter that
does not have pyvistrace's web dependencies.
"""

from __future__ import annotations

import os
import sys
from dataclasses import asdict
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


class Session:
    def __init__(self, root: str | os.PathLike, db: str | os.PathLike | None, argv: list[str], *,
                 limits: TraceLimits | None = None, value_limits: Limits | None = None,
                 backend: str | None = None):
        self.root = Path(root).resolve()
        self.db_path = Path(db) if db else default_db(self.root)
        self.project = analyze_project(self.root)
        self.writer = TraceWriter(self.db_path)
        self.recorder = Recorder(self.root, self.writer, self.project, limits, Serializer(value_limits))
        self.backend = make_backend(self.recorder, backend)
        self.run_id = self.writer.begin_run(argv, os.getcwd(), self.root, sys.version.split()[0],
                                            self.backend.name)

    def start(self) -> None:
        self.backend.start()

    def stop(self, status: str, error: str | None, exit_code: int) -> dict:
        self.backend.stop()
        self.recorder.close_open_calls()
        stats = self.recorder.stats()
        self.writer.end_run(status, error, stats)
        self.writer.close()
        return {"run_id": self.run_id, "status": status, "error": error, "exit_code": exit_code,
                "db": str(self.db_path), "root": str(self.root), **stats}


def limits_to_dict(limits: TraceLimits | None, value_limits: Limits | None) -> dict:
    return {"limits": asdict(limits or TraceLimits()), "value_limits": asdict(value_limits or Limits())}


def limits_from_dict(d: dict) -> tuple[TraceLimits, Limits]:
    return TraceLimits(**d.get("limits", {})), Limits(**d.get("value_limits", {}))


def serve_hint(root: Path, db_path: Path, db_given: bool) -> str:
    try:
        shown = root.relative_to(Path.cwd().resolve())
    except ValueError:
        shown = root
    shown_s = str(shown)
    if shown_s == ".":
        cmd = "pyvistrace serve"
    else:
        cmd = f"pyvistrace serve \"{shown_s}\"" if " " in shown_s else f"pyvistrace serve {shown_s}"
    if db_given:
        cmd += f" --db \"{db_path}\""
    # open on the code the recording used, not the whole project
    return cmd + " --used"


def report(summary: dict, db_given: bool) -> None:
    """The lines `run` and `exec` print after a recording."""
    stats = summary
    print(f"[pyvistrace] run {summary['run_id']}: {summary['status']}, {stats['calls']} calls recorded"
          f" -> {summary['db']}", file=sys.stderr)
    if stats.get("skipped_calls"):
        why = []
        if stats.get("skipped_depth"):
            why.append(f"{stats['skipped_depth']} deeper than --max-depth {stats['max_depth']}")
        if stats.get("saturated"):
            why.append(f"limit of {stats['max_calls']} calls (--max-calls) reached")
        print(f"[pyvistrace] {stats['skipped_calls']} calls not recorded: {'; '.join(why)}", file=sys.stderr)
