import sys

import pytest

from pyvistrace.store import TraceStore
from pyvistrace.tracer import run

BACKENDS = ["settrace"] + (["monitoring"] if hasattr(sys, "monitoring") else [])


@pytest.fixture(params=BACKENDS)
def traced(request, sample_project, tmp_path):
    db = tmp_path / "trace.db"
    summary = run(str(sample_project / "main.py"), [], root=sample_project, db=db,
                  backend=request.param, quiet=True)
    assert summary["status"] == "ok", summary["error"]
    return TraceStore(db), summary["run_id"]


def _calls(store, run_id, node):
    return store.calls(run_id, node_id=node)


def test_calls_and_arguments(traced):
    store, run_id = traced
    (main,) = _calls(store, run_id, "main:main")
    assert main["ret"]["kind"] == "sequence"
    make = _calls(store, run_id, "pkg.util:make")[0]
    assert make["args"][0]["name"] == "n"
    assert make["args"][0]["value"]["repr"] == "3"
    assert make["parent_id"] == main["id"]
    inners = _calls(store, run_id, "pkg.util:make.<locals>.inner")
    assert len(inners) == 3
    inits = _calls(store, run_id, "pkg.geometry:Circle.__init__")
    assert [c["args"][1]["value"]["repr"] for c in inits] == ["1", "2", "3"]


def test_exception_recorded(traced):
    store, run_id = traced
    (risky,) = _calls(store, run_id, "pkg.util:risky")
    assert risky["ret"] is None
    assert risky["exc"]["kind"] == "exception"
    assert "negative" in risky["exc"]["repr"]


def test_generator_yields(traced):
    store, run_id = traced
    gens = _calls(store, run_id, "pkg.util:gen")
    yielded = [c["ret"]["repr"] for c in gens if c.get("yielded")]
    assert yielded == ["0", "1", "4"]
    # first segment is the call, each later one a resumption of the same generator
    assert [c["kind"] for c in gens] == ["call", "resume", "resume", "resume"]
    assert gens[-1]["ret"]["repr"] == "None" and not gens[-1].get("yielded")


def test_line_steps_and_locals(traced):
    store, run_id = traced
    (call,) = _calls(store, run_id, "pkg.geometry:total_area")
    data = store.steps(call["id"])
    steps = data["steps"]
    assert steps, "line steps recorded"
    changed = [(c["name"], c["value"]["repr"]) for s in steps for c in s["changes"] if c["value"]]
    assert ("total", "0") in changed
    assert any(name == "s" for name, _ in changed)
    # three child calls to Circle.area, anchored by sequence numbers
    assert len(data["children"]) == 3


def test_runtime_edges(traced):
    store, run_id = traced
    edges = {(e["source"], e["target"]): e["count"] for e in store.runtime_edges(run_id)}
    assert edges[("pkg.geometry:total_area", "pkg.geometry:Circle.area")] == 3


def test_node_ids_keep_file_name_case(tmp_path):
    """Module ids from the tracer must match the static ids, also on Windows
    where paths are compared case-insensitively."""
    from conftest import write_project

    proj = write_project(tmp_path / "Proj", {
        "MyPkg/__init__.py": "",
        "MyPkg/Helpers.py": "def Work(x):\n    return x * 2\n",
        "Main.py": "from MyPkg.Helpers import Work\n\ndef Go():\n    return Work(3)\n\nGo()\n",
    })
    db = tmp_path / "t.db"
    run(str(proj / "Main.py"), [], root=proj, db=db, quiet=True)
    ids = {r[2] for r in TraceStore(db).call_rows(1)}
    assert ids == {"Main", "MyPkg.__init__", "MyPkg.Helpers", "Main:Go", "MyPkg.Helpers:Work"}


@pytest.mark.parametrize("backend", BACKENDS)
def test_daemon_thread_calls_keep_their_parent_and_exit_code(tmp_path, backend):
    """A daemon thread still running at exit: its open call must be written so
    the calls it made are not orphaned; the program's exit code is kept."""
    from conftest import write_project

    from pyvistrace import cli

    proj = write_project(tmp_path / "d", {"main.py": """
        import sys, threading, time

        def tick(i):
            return i

        def background():
            i = 0
            while True:
                tick(i)
                i += 1
                time.sleep(0.005)

        threading.Thread(target=background, daemon=True).start()
        time.sleep(0.1)
        sys.exit(3)
    """})
    db = tmp_path / "t.db"
    assert cli.main(["run", "--root", str(proj), "--db", str(db), "--backend", backend, str(proj / "main.py")]) == 3
    rows = TraceStore(db).call_rows(1)
    ids = {r[0] for r in rows}
    assert [r for r in rows if r[1] is not None and r[1] not in ids] == []
    assert any(r[2] == "main:background" for r in rows)


def test_identical_functions_in_different_files_keep_their_own_node(tmp_path):
    """Code objects of identical functions compare equal across files."""
    from conftest import write_project

    body = "def get(x):\n    return x\n"
    proj = write_project(tmp_path / "same", {
        "a.py": body,
        "b.py": body,
        "main.py": "import a, b\na.get(1)\nb.get(2)\n",
    })
    db = tmp_path / "t.db"
    run(str(proj / "main.py"), [], root=proj, db=db, quiet=True)
    nodes = [r[2] for r in TraceStore(db).call_rows(1) if r[2].endswith(":get")]
    assert nodes == ["a:get", "b:get"]


def test_script_sees_sys_path_like_plain_python(tmp_path, monkeypatch):
    """sys.path[0] is the script's folder, replacing (not adding to) the entry
    the launcher had, so modules next to the caller's cwd are not importable."""
    from conftest import write_project
    proj = write_project(tmp_path / "p", {"main.py": """
        import sys
        print("PATH0", sys.path[0])
        try:
            import only_in_cwd
            print("IMPORTED")
        except ImportError:
            print("NOT_IMPORTED")
    """})
    elsewhere = tmp_path / "cwd"
    elsewhere.mkdir()
    (elsewhere / "only_in_cwd.py").write_text("X = 1\n", encoding="utf-8")
    monkeypatch.chdir(elsewhere)
    monkeypatch.setattr("sys.path", [str(elsewhere)] + [p for p in __import__("sys").path[1:]])
    import contextlib
    import io
    out = io.StringIO()
    with contextlib.redirect_stdout(out):
        run(str(proj / "main.py"), [], root=proj, db=tmp_path / "t.db", quiet=True)
    text = out.getvalue()
    assert f"PATH0 {proj.resolve()}" in text
    assert "NOT_IMPORTED" in text


def test_run_module_mode(tmp_path, monkeypatch):
    from conftest import write_project
    proj = write_project(tmp_path / "m", {
        "tool/__init__.py": "",
        "tool/core.py": "def double(x):\n    return 2 * x\n",
        "tool/__main__.py": "import sys\nfrom .core import double\nRESULT = double(int(sys.argv[1]))\n",
    })
    monkeypatch.chdir(proj)
    db = tmp_path / "t.db"
    summary = run("tool", ["21"], module=True, db=db, quiet=True)
    assert summary["status"] == "ok", summary["error"]
    (call,) = TraceStore(db).calls(summary["run_id"], node_id="tool.core:double")
    assert call["args"][0]["value"]["repr"] == "21" and call["ret"]["repr"] == "42"


def test_pyvistrace_folder_is_git_ignored(sample_project):
    run(str(sample_project / "main.py"), [], root=sample_project, quiet=True)
    ignore = sample_project / ".pyvistrace" / ".gitignore"
    assert ignore.read_text(encoding="utf-8").strip().endswith("*")


def test_run_then_render_arrays_in_the_same_process(tmp_path):
    """run --serve: after the traced program imported numpy, the server in the
    same process must still render arrays. Needs a fresh process, as numpy is
    already loaded in the test process."""
    pytest.importorskip("numpy")
    import subprocess
    import sys as _sys
    import textwrap

    from conftest import write_project

    proj = write_project(tmp_path / "np", {"requirements.txt": "", "main.py": """
        import numpy as np

        def make():
            return np.linspace(0, 1, 64).reshape(8, 8)

        make()
    """})
    check = tmp_path / "check.py"
    check.write_text(textwrap.dedent(f"""
        from pyvistrace.tracer import run
        from pyvistrace.server import create_app
        from fastapi.testclient import TestClient
        db = {str(tmp_path / 't.db')!r}
        run({str(proj / 'main.py')!r}, [], db=db, quiet=True)
        c = TestClient(create_app({str(proj)!r}, db))
        call = c.get('/api/runs/1/calls', params={{'node': 'main:make'}}).json()['items'][0]
        v = c.get('/api/values/%d' % call['ret']['id']).json()
        r = c.get('/api/arrays/%d/render' % v['data']['blob'])
        print('STATUS', r.status_code)
    """), encoding="utf-8")
    out = subprocess.run([_sys.executable, str(check)], capture_output=True, text=True, timeout=120,
                         check=False)  # the assertion below shows stderr on failure
    assert "STATUS 200" in out.stdout, out.stderr[-2000:]
