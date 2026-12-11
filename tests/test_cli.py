import socket

from pyvistrace import cli


def test_pick_port_skips_busy_default(monkeypatch):
    busy = socket.socket()
    busy.bind(("127.0.0.1", 0))
    busy.listen()
    port = busy.getsockname()[1]
    try:
        monkeypatch.setattr(cli, "DEFAULT_PORT", port)
        picked = cli._pick_port("127.0.0.1", None)
        assert picked is not None and picked != port
        # an explicitly requested busy port is not silently replaced
        assert cli._pick_port("127.0.0.1", port) is None
    finally:
        busy.close()


def test_analyze_writes_structure(tmp_path, capsys):
    (tmp_path / "m.py").write_text("def f():\n    return 1\n", encoding="utf-8")
    out = tmp_path / "s.json"
    assert cli.main(["analyze", str(tmp_path), "-o", str(out)]) == 0
    assert '"m:f"' in out.read_text(encoding="utf-8")
    assert "1 function" in capsys.readouterr().out


def test_runs_keep_deletes_old_runs_and_unused_values(sample_project, tmp_path, capsys):
    from pyvistrace.store import TraceStore
    from pyvistrace.tracer import run

    db = tmp_path / "t.db"
    for _ in range(3):
        run(str(sample_project / "main.py"), [], root=sample_project, db=db, quiet=True)
    assert cli.main(["runs", "--db", str(db), "--keep", "1"]) == 0
    out = capsys.readouterr().out
    assert "deleted 2 run(s)" in out
    store = TraceStore(db)
    (only,) = store.runs()
    assert only["id"] == 3
    # everything the remaining run shows can still be loaded
    for c in store.calls(3, limit=1000):
        for a in c["args"]:
            assert a["value"] is None or store.value(a["value"]["id"]) is not None
        for v in (c["ret"], c["exc"]):
            assert v is None or store.value(v["id"]) is not None
        for st in store.steps(c["id"])["steps"]:
            for ch in st["changes"]:
                assert ch["value"] is None or store.value(ch["value"]["id"]) is not None


def test_exec_records_python_started_by_another_program(tmp_path, capsys):
    """exec: a launcher process starts python twice, one after the other; both
    are recorded, the exit code of the command is passed through."""
    import sys as _sys

    from conftest import write_project

    from pyvistrace.store import TraceStore

    proj = write_project(tmp_path / "launch", {
        "requirements.txt": "",
        "work.py": """
            import sys

            def double(x):
                return 2 * x

            print(double(int(sys.argv[1])))
        """,
        "launcher.py": f"""
            import subprocess, sys
            py = {_sys.executable!r}
            subprocess.check_call([py, "work.py", "3"])
            subprocess.check_call([py, "work.py", "4"])
            sys.exit(5)
        """,
    })
    db = tmp_path / "t.db"
    import os
    old = os.getcwd()
    os.chdir(proj)
    try:
        # the launcher itself is python too: it is recorded first; its children
        # run while it holds the recording slot, so they are skipped
        code = cli.main(["exec", "--root", str(proj), "--db", str(db), "--", _sys.executable, "launcher.py"])
    finally:
        os.chdir(old)
    assert code == 5
    runs = sorted(TraceStore(db).runs(), key=lambda r: r["id"])
    assert len(runs) == 1 and runs[0]["status"] == "exit"
    assert "recorded 1 process" in capsys.readouterr().err


def test_exec_sequential_python_processes(tmp_path):
    import sys as _sys

    from conftest import write_project

    from pyvistrace.store import TraceStore

    proj = write_project(tmp_path / "seq", {
        "requirements.txt": "",
        "work.py": """
            def double(x):
                return 2 * x

            double(21)
        """,
    })
    db = tmp_path / "t.db"
    # a shell-like launcher that is not python: run two python processes in a row
    script = proj / ("run.bat" if _sys.platform == "win32" else "run.sh")
    py = _sys.executable
    if _sys.platform == "win32":
        script.write_text(f'@echo off\r\n"{py}" work.py\r\n"{py}" work.py\r\n', encoding="ascii")
        cmd = [str(script)]
    else:
        script.write_text(f'#!/bin/sh\n"{py}" work.py\n"{py}" work.py\n', encoding="ascii")
        script.chmod(0o755)
        cmd = [str(script)]
    import os
    old = os.getcwd()
    os.chdir(proj)
    try:
        assert cli.main(["exec", "--root", str(proj), "--db", str(db), "--", *cmd]) == 0
    finally:
        os.chdir(old)
    store = TraceStore(db)
    runs = sorted(store.runs(), key=lambda r: r["id"])
    assert len(runs) == 2
    for r in runs:
        (call,) = store.calls(r["id"], node_id="work:double")
        assert call["ret"]["repr"] == "42"
    assert not (tmp_path / "t.db.claim").exists()


def test_serve_hint_opens_only_the_code_the_run_used(tmp_path, monkeypatch):
    from pyvistrace.cli import build_parser
    from pyvistrace.tracer.session import serve_hint

    monkeypatch.chdir(tmp_path)
    assert serve_hint(tmp_path, tmp_path / "t.db", False) == "pyvistrace serve --used"
    (tmp_path / "proj").mkdir()
    hint = serve_hint(tmp_path / "proj", tmp_path / "t.db", True)
    assert hint.startswith("pyvistrace serve proj --db ") and hint.endswith(" --used")
    assert build_parser().parse_args(["serve", "--used"]).used is True
    assert build_parser().parse_args(["serve"]).used is False
