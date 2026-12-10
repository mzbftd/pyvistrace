import socket

from pygraph import cli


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
