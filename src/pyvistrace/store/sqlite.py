"""SQLite storage for recorded runs.

Tables
------
runs    one row per ``pyvistrace run``
calls   one row per function invocation (or generator resume)
steps   executed lines inside a call, with the locals that changed
values  deduplicated value snapshots (JSON), shared across runs
blobs   deduplicated binary payloads (PNG previews, raw array data)
"""

from __future__ import annotations

import hashlib
import json
import sqlite3
import threading
import time
from pathlib import Path

from ..values.serialize import Snapshot

SCHEMA = """
PRAGMA journal_mode=WAL;
CREATE TABLE IF NOT EXISTS runs (
    id INTEGER PRIMARY KEY, started REAL, ended REAL, argv TEXT, cwd TEXT, root TEXT,
    python TEXT, backend TEXT, status TEXT, error TEXT, stats TEXT
);
CREATE TABLE IF NOT EXISTS calls (
    id INTEGER PRIMARY KEY, run_id INTEGER, parent_id INTEGER, node_id TEXT, qualname TEXT,
    file TEXT, line INTEGER, depth INTEGER, thread TEXT, kind TEXT,
    seq_start INTEGER, seq_end INTEGER, t_start REAL, t_end REAL,
    args TEXT, ret INTEGER, exc INTEGER, yielded INTEGER, n_steps INTEGER, truncated INTEGER
);
CREATE INDEX IF NOT EXISTS calls_run_node ON calls(run_id, node_id);
CREATE INDEX IF NOT EXISTS calls_parent ON calls(parent_id);
CREATE INDEX IF NOT EXISTS calls_run_seq ON calls(run_id, seq_start);
CREATE TABLE IF NOT EXISTS steps (
    call_id INTEGER, idx INTEGER, line INTEGER, seq INTEGER, changes TEXT,
    PRIMARY KEY (call_id, idx)
) WITHOUT ROWID;
CREATE TABLE IF NOT EXISTS "values" (
    id INTEGER PRIMARY KEY, hash TEXT UNIQUE, kind TEXT, type TEXT, repr TEXT, data TEXT
);
CREATE TABLE IF NOT EXISTS blobs (
    id INTEGER PRIMARY KEY, hash TEXT UNIQUE, mime TEXT, data BLOB
);
-- where a (non-trivial) value occurs: role arg / ret / exc / local (step = step index);
-- seq orders occurrences in time (call start for args, call end for results)
CREATE TABLE IF NOT EXISTS uses (
    value_id INTEGER, run_id INTEGER, call_id INTEGER, role TEXT, name TEXT, step INTEGER, seq INTEGER
);
CREATE INDEX IF NOT EXISTS uses_value ON uses(value_id, run_id);
"""

# values too common or too small to be worth tracing through the program
TRIVIAL_KINDS = {"none", "bool", "int", "float", "complex", "str", "bytes", "leaf", "function", "class", "module"}


def ensure_dir(directory: Path) -> None:
    """Create a pyvistrace data folder that git ignores: traces can be large and
    contain any value the program handled (tokens, personal data)."""
    directory.mkdir(parents=True, exist_ok=True)
    ignore = directory / ".gitignore"
    if directory.name in (".pyvistrace", ".pygraph") and not ignore.exists():
        try:
            ignore.write_text("# created by pyvistrace: recordings stay out of version control\n*\n", encoding="utf-8")
        except OSError:
            pass


def connect(path: str | Path) -> sqlite3.Connection:
    ensure_dir(Path(path).parent)
    conn = sqlite3.connect(str(path), check_same_thread=False)
    conn.executescript(SCHEMA)
    return conn


class TraceWriter:
    """Buffered writer used by the tracer. Thread-safe."""

    FLUSH_ROWS = 2000

    def __init__(self, path: str | Path):
        self.conn = connect(path)
        self.lock = threading.RLock()
        self._value_ids: dict[str, int] = {}
        self._blob_ids: dict[str, int] = {}
        self._calls: list[tuple] = []
        self._steps: list[tuple] = []
        self._values: list[tuple] = []
        self._blobs: list[tuple] = []
        self._uses: list[tuple] = []
        self._trivial: set[int] = set()  # value ids of TRIVIAL_KINDS
        cur = self.conn.cursor()
        self._next_value = (cur.execute('SELECT MAX(id) FROM "values"').fetchone()[0] or 0) + 1
        self._next_blob = (cur.execute("SELECT MAX(id) FROM blobs").fetchone()[0] or 0) + 1
        self._next_call = (cur.execute("SELECT MAX(id) FROM calls").fetchone()[0] or 0) + 1
        self.run_id: int | None = None

    # ids --------------------------------------------------------------------
    def new_call_id(self) -> int:
        with self.lock:
            cid = self._next_call
            self._next_call += 1
            return cid

    # runs -------------------------------------------------------------------
    def begin_run(self, argv, cwd, root, python, backend) -> int:
        with self.lock:
            cur = self.conn.execute(
                "INSERT INTO runs (started, argv, cwd, root, python, backend, status) "
                "VALUES (?, ?, ?, ?, ?, ?, 'running')",
                (time.time(), json.dumps(list(argv)), str(cwd), str(root), python, backend))
            self.conn.commit()
            self.run_id = cur.lastrowid
            return self.run_id

    def end_run(self, status: str, error: str | None, stats: dict) -> None:
        with self.lock:
            self.flush()
            self.conn.execute("UPDATE runs SET ended=?, status=?, error=?, stats=? WHERE id=?",
                              (time.time(), status, error, json.dumps(stats), self.run_id))
            self.conn.commit()

    # values -----------------------------------------------------------------
    def add_snapshot(self, snap: Snapshot) -> int:
        with self.lock:
            blob_ids = []
            blob_hashes = []
            for mime, data in snap.blobs:
                h = hashlib.sha1(data).hexdigest()
                bid = self._blob_ids.get(h)
                if bid is None:
                    row = self.conn.execute("SELECT id FROM blobs WHERE hash=?", (h,)).fetchone()
                    if row:
                        bid = row[0]
                    else:
                        bid = self._next_blob
                        self._next_blob += 1
                        self._blobs.append((bid, h, mime, data))
                    self._blob_ids[h] = bid
                blob_ids.append(bid)
                blob_hashes.append(h)
            hashed = json.dumps(_swap_blobs(snap.data, blob_hashes), sort_keys=True, default=str)
            h = hashlib.sha1(hashed.encode()).hexdigest()
            vid = self._value_ids.get(h)
            if vid is not None:
                return vid
            row = self.conn.execute('SELECT id, kind FROM "values" WHERE hash=?', (h,)).fetchone()
            if row:
                self._value_ids[h] = row[0]
                if row[1] in TRIVIAL_KINDS:
                    self._trivial.add(row[0])
                return row[0]
            vid = self._next_value
            self._next_value += 1
            data = _swap_blobs(snap.data, blob_ids, key="blob")
            self._values.append((vid, h, data.get("kind"), data.get("type"), data.get("repr"),
                                 json.dumps(data, default=str)))
            self._value_ids[h] = vid
            if data.get("kind") in TRIVIAL_KINDS:
                self._trivial.add(vid)
            self._maybe_flush()
            return vid

    # calls / steps ------------------------------------------------------------
    def add_call(self, row: dict) -> None:
        with self.lock:
            self._calls.append((
                row["id"], self.run_id, row.get("parent_id"), row.get("node_id"), row.get("qualname"),
                row.get("file"), row.get("line"), row.get("depth"), row.get("thread"), row.get("kind", "call"),
                row.get("seq_start"), row.get("seq_end"), row.get("t_start"), row.get("t_end"),
                json.dumps(row.get("args") or []), row.get("ret"), row.get("exc"),
                row.get("yielded"), row.get("n_steps", 0), int(bool(row.get("truncated")))))
            cid, rid, trivial = row["id"], self.run_id, self._trivial
            for name, vid in row.get("args") or []:
                if vid is not None and vid not in trivial:
                    self._uses.append((vid, rid, cid, "arg", name, None, row.get("seq_start")))
            for role in ("ret", "exc"):
                vid = row.get(role)
                if vid is not None and vid not in trivial:
                    self._uses.append((vid, rid, cid, role, None, None, row.get("seq_end")))
            self._maybe_flush()

    def add_steps(self, call_id: int, steps: list[tuple[int, int, list]], end_seq: int | None = None) -> None:
        """steps: (line, seq, changes [[name, value_id], ...]); end_seq: the call's end."""
        with self.lock:
            trivial = self._trivial
            for idx, (line, seq, changes) in enumerate(steps):
                self._steps.append((call_id, idx, line, seq, json.dumps(changes) if changes else None))
                # a line's changes exist once it has run: when the next step starts
                done = steps[idx + 1][1] if idx + 1 < len(steps) else (end_seq if end_seq is not None else seq)
                for name, vid in changes or ():
                    if vid is not None and vid not in trivial:
                        self._uses.append((vid, self.run_id, call_id, "local", name, idx, done))
            self._maybe_flush()

    def _maybe_flush(self) -> None:
        if (len(self._calls) + len(self._steps) + len(self._values) + len(self._uses)) >= self.FLUSH_ROWS \
                or len(self._blobs) >= 50:
            self.flush()

    def flush(self) -> None:
        with self.lock:
            c = self.conn
            if self._blobs:
                c.executemany("INSERT OR IGNORE INTO blobs VALUES (?,?,?,?)", self._blobs)
                self._blobs.clear()
            if self._values:
                c.executemany('INSERT OR IGNORE INTO "values" VALUES (?,?,?,?,?,?)', self._values)
                self._values.clear()
            if self._calls:
                c.executemany("INSERT OR REPLACE INTO calls VALUES "
                              "(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)", self._calls)
                self._calls.clear()
            if self._steps:
                c.executemany("INSERT OR REPLACE INTO steps VALUES (?,?,?,?,?)", self._steps)
                self._steps.clear()
            if self._uses:
                c.executemany("INSERT INTO uses VALUES (?,?,?,?,?,?,?)", self._uses)
                self._uses.clear()
            c.commit()

    def close(self) -> None:
        self.flush()
        self.conn.close()


def _swap_blobs(data, replacements, key: str = "$blob"):
    """Replace ``{"$blob": i}`` markers with ``{key: replacements[i]}``."""
    if isinstance(data, dict):
        if "$blob" in data and isinstance(data["$blob"], int):
            out = {k: v for k, v in data.items() if k != "$blob"}
            out[key] = replacements[data["$blob"]]
            return out
        return {k: _swap_blobs(v, replacements, key) for k, v in data.items()}
    if isinstance(data, list):
        return [_swap_blobs(v, replacements, key) for v in data]
    return data


def _collect_blob_ids(data, out: set[int]) -> None:
    if isinstance(data, dict):
        b = data.get("blob")
        if isinstance(b, int):
            out.add(b)
        for v in data.values():
            _collect_blob_ids(v, out)
    elif isinstance(data, list):
        for v in data:
            _collect_blob_ids(v, out)


class TraceStore:
    """Read side, used by the web server."""

    def __init__(self, path: str | Path):
        self.path = Path(path)
        self.conn = connect(path)
        self.conn.row_factory = sqlite3.Row
        self.lock = threading.Lock()

    def _all(self, sql, args=()):
        with self.lock:
            return [dict(r) for r in self.conn.execute(sql, args).fetchall()]

    def _one(self, sql, args=()):
        with self.lock:
            r = self.conn.execute(sql, args).fetchone()
            return dict(r) if r else None

    # runs -------------------------------------------------------------------
    def runs(self) -> list[dict]:
        rows = self._all("SELECT r.*, (SELECT COUNT(*) FROM calls c WHERE c.run_id=r.id) AS n_calls "
                         "FROM runs r ORDER BY r.id DESC")
        for r in rows:
            r["argv"] = json.loads(r["argv"] or "[]")
            r["stats"] = json.loads(r["stats"] or "{}")
        return rows

    def delete_runs(self, run_ids: list[int]) -> dict:
        """Delete runs and every value/blob no remaining run refers to."""
        with self.lock:
            c = self.conn
            for rid in run_ids:
                c.execute("DELETE FROM steps WHERE call_id IN (SELECT id FROM calls WHERE run_id=?)", (rid,))
                c.execute("DELETE FROM calls WHERE run_id=?", (rid,))
                c.execute("DELETE FROM uses WHERE run_id=?", (rid,))
                c.execute("DELETE FROM runs WHERE id=?", (rid,))
            # values still referenced by calls (args/ret/exc) or steps (changes)
            used: set[int] = set()
            for args, ret, exc in c.execute("SELECT args, ret, exc FROM calls"):
                used.update(v for _, v in json.loads(args or "[]") if v is not None)
                used.update(v for v in (ret, exc) if v is not None)
            for (changes,) in c.execute("SELECT changes FROM steps WHERE changes IS NOT NULL"):
                used.update(v for _, v in json.loads(changes) if v is not None)
            all_values = [r[0] for r in c.execute('SELECT id FROM "values"')]
            dead_values = [v for v in all_values if v not in used]
            for i in range(0, len(dead_values), 500):
                chunk = dead_values[i:i + 500]
                c.execute(f'DELETE FROM "values" WHERE id IN ({",".join("?" * len(chunk))})', chunk)
            # blobs still referenced from value data ({"blob": id} anywhere inside)
            used_blobs: set[int] = set()
            for (data,) in c.execute('SELECT data FROM "values"'):
                _collect_blob_ids(json.loads(data), used_blobs)
            all_blobs = [r[0] for r in c.execute("SELECT id FROM blobs")]
            dead_blobs = [b for b in all_blobs if b not in used_blobs]
            for i in range(0, len(dead_blobs), 500):
                chunk = dead_blobs[i:i + 500]
                c.execute(f"DELETE FROM blobs WHERE id IN ({','.join('?' * len(chunk))})", chunk)
            c.commit()
            c.execute("VACUUM")
            return {"runs": len(run_ids), "values": len(dead_values), "blobs": len(dead_blobs)}

    def latest_run(self) -> int | None:
        r = self._one("SELECT MAX(id) AS id FROM runs")
        return r["id"] if r else None

    # aggregates -------------------------------------------------------------
    def node_stats(self, run_id: int) -> dict[str, dict]:
        rows = self._all(
            "SELECT node_id, COUNT(*) AS calls, SUM(t_end - t_start) AS total_time, "
            "SUM(CASE WHEN exc IS NOT NULL THEN 1 ELSE 0 END) AS errors "
            "FROM calls WHERE run_id=? AND kind='call' GROUP BY node_id", (run_id,))
        return {r.pop("node_id"): r for r in rows}

    def runtime_edges(self, run_id: int) -> list[dict]:
        return self._all(
            "SELECT p.node_id AS source, c.node_id AS target, COUNT(*) AS count "
            "FROM calls c JOIN calls p ON c.parent_id = p.id "
            "WHERE c.run_id=? AND c.kind='call' GROUP BY p.node_id, c.node_id", (run_id,))

    def line_hits(self, run_id: int, node_id: str) -> dict[int, int]:
        rows = self._all(
            "SELECT s.line AS line, COUNT(*) AS hits FROM steps s JOIN calls c ON s.call_id=c.id "
            "WHERE c.run_id=? AND c.node_id=? GROUP BY s.line", (run_id, node_id))
        return {r["line"]: r["hits"] for r in rows}

    # calls ------------------------------------------------------------------
    @staticmethod
    def _search_clause(search: str) -> tuple[str, list]:
        """Calls whose arguments ("name=repr"), return value or exception
        contain the text."""
        pat = "%" + search.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_") + "%"
        sql = (" AND (EXISTS (SELECT 1 FROM \"values\" v WHERE v.id IN (calls.ret, calls.exc)"
               " AND v.repr LIKE ? ESCAPE '\\')"
               " OR EXISTS (SELECT 1 FROM json_each(calls.args) j"
               " JOIN \"values\" v ON v.id = json_extract(j.value, '$[1]')"
               " WHERE json_extract(j.value, '$[0]') || '=' || v.repr LIKE ? ESCAPE '\\'))")
        return sql, [pat, pat]

    def calls(self, run_id: int, node_id: str | None = None, parent_id: int | None = None,
              root_only: bool = False, limit: int = 200, offset: int = 0, search: str | None = None) -> list[dict]:
        sql = "SELECT * FROM calls WHERE run_id=?"
        args: list = [run_id]
        if node_id is not None:
            sql += " AND node_id=?"
            args.append(node_id)
        if parent_id is not None:
            sql += " AND parent_id=?"
            args.append(parent_id)
        elif root_only:
            sql += " AND parent_id IS NULL"
        if search:
            clause, extra = self._search_clause(search)
            sql += clause
            args += extra
        sql += " ORDER BY seq_start LIMIT ? OFFSET ?"
        args += [limit, offset]
        rows = self._all(sql, args)
        return self._decorate(rows)

    def count_calls(self, run_id: int, node_id: str | None = None, search: str | None = None) -> int:
        sql, args = "SELECT COUNT(*) AS n FROM calls WHERE run_id=?", [run_id]
        if node_id is not None:
            sql += " AND node_id=?"
            args.append(node_id)
        if search:
            clause, extra = self._search_clause(search)
            sql += clause
            args += extra
        r = self._one(sql, args)
        return r["n"] if r else 0

    def call_rows(self, run_id: int) -> list[tuple[int, int | None, str, int, str]]:
        """(id, parent_id, node_id, seq_start, kind) of every call, in execution order."""
        with self.lock:
            return self.conn.execute(
                "SELECT id, parent_id, node_id, seq_start, kind FROM calls WHERE run_id=? ORDER BY seq_start",
                (run_id,)).fetchall()

    def calls_by_ids(self, ids: list[int]) -> list[dict]:
        rows: list[dict] = []
        for i in range(0, len(ids), 500):
            chunk = ids[i:i + 500]
            q = ",".join("?" * len(chunk))
            rows += self._all(f"SELECT * FROM calls WHERE id IN ({q})", chunk)
        rows.sort(key=lambda r: r["seq_start"])
        return self._decorate(rows)

    def calls_between(self, run_id: int, source: str, target: str, limit: int = 200) -> list[dict]:
        rows = self._all(
            "SELECT c.* FROM calls c JOIN calls p ON c.parent_id=p.id "
            "WHERE c.run_id=? AND p.node_id=? AND c.node_id=? ORDER BY c.seq_start LIMIT ?",
            (run_id, source, target, limit))
        return self._decorate(rows)

    def call(self, call_id: int) -> dict | None:
        row = self._one("SELECT * FROM calls WHERE id=?", (call_id,))
        if not row:
            return None
        row = self._decorate([row])[0]
        row["n_children"] = self._one("SELECT COUNT(*) AS n FROM calls WHERE parent_id=?", (call_id,))["n"]
        # path from the root for breadcrumbs
        path = []
        pid = row["parent_id"]
        while pid is not None and len(path) < 200:
            p = self._one("SELECT id, parent_id, node_id, qualname FROM calls WHERE id=?", (pid,))
            if not p:
                break
            path.insert(0, {"id": p["id"], "node_id": p["node_id"], "qualname": p["qualname"]})
            pid = p["parent_id"]
        row["path"] = path
        return row

    def steps(self, call_id: int) -> list[dict]:
        rows = self._all("SELECT idx, line, seq, changes FROM steps WHERE call_id=? ORDER BY idx", (call_id,))
        ids = set()
        for r in rows:
            r["changes"] = json.loads(r["changes"]) if r["changes"] else []
            ids.update(v for _, v in r["changes"])
        summaries = self.value_summaries(ids)
        for r in rows:
            r["changes"] = [{"name": n, "value": summaries.get(v)} for n, v in r["changes"]]
        # child calls are anchored to steps by sequence numbers
        children = self._all("SELECT id, node_id, qualname, seq_start, ret, exc FROM calls "
                             "WHERE parent_id=? ORDER BY seq_start", (call_id,))
        return {"steps": rows, "children": children}

    def _decorate(self, rows: list[dict]) -> list[dict]:
        ids: set[int] = set()
        for r in rows:
            r["args"] = json.loads(r["args"] or "[]")
            ids.update(v for _, v in r["args"] if v is not None)
            for k in ("ret", "exc"):
                if r.get(k) is not None:
                    ids.add(r[k])
        summaries = self.value_summaries(ids)
        for r in rows:
            r["args"] = [{"name": n, "value": summaries.get(v)} for n, v in r["args"]]
            r["ret"] = summaries.get(r["ret"]) if r.get("ret") is not None else None
            r["exc"] = summaries.get(r["exc"]) if r.get("exc") is not None else None
            r["duration"] = (r["t_end"] - r["t_start"]) if r.get("t_end") is not None else None
        return rows

    # values -----------------------------------------------------------------
    def value_summaries(self, ids) -> dict[int, dict]:
        ids = [i for i in ids if i is not None]
        out: dict[int, dict] = {}
        for i in range(0, len(ids), 500):
            chunk = ids[i:i + 500]
            q = ",".join("?" * len(chunk))
            for r in self._all(f'SELECT id, kind, type, repr, data FROM "values" WHERE id IN ({q})', chunk):
                data = json.loads(r["data"])
                s = {"id": r["id"], "kind": r["kind"], "type": r["type"], "repr": r["repr"]}
                for k in ("shape", "dtype", "len", "device"):
                    if k in data:
                        s[k] = data[k]
                if "image" in data:
                    s["thumb"] = data["image"].get("blob")
                out[r["id"]] = s
        return out

    def value(self, value_id: int) -> dict | None:
        r = self._one('SELECT id, data FROM "values" WHERE id=?', (value_id,))
        if not r:
            return None
        d = json.loads(r["data"])
        d["id"] = r["id"]
        return d

    def value_uses(self, value_id: int, run_id: int, limit: int = 100) -> dict:
        """Calls in which this value occurs, in execution order."""
        rows = self._all(
            "SELECT u.call_id, u.role, u.name, u.step, c.node_id, c.qualname, c.seq_start, c.file "
            "FROM uses u JOIN calls c ON c.id = u.call_id WHERE u.value_id=? AND u.run_id=? "
            "ORDER BY u.seq LIMIT ?", (value_id, run_id, limit + 1))
        return {"items": rows[:limit], "truncated": len(rows) > limit}

    def blob(self, blob_id: int) -> tuple[str, bytes] | None:
        r = self._one("SELECT mime, data FROM blobs WHERE id=?", (blob_id,))
        return (r["mime"], r["data"]) if r else None
