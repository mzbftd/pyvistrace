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
