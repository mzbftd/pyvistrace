from fastapi.testclient import TestClient

from pyvistrace.server import create_app
from pyvistrace.tracer import run


def test_chains_follow_the_entering_call(sample_project, tmp_path):
    db = tmp_path / "trace.db"
    run(str(sample_project / "main.py"), [], root=sample_project, db=db, quiet=True)
    c = TestClient(create_app(sample_project, db))

    data = c.get("/api/runs/1/flows", params={"focus": "pkg.geometry"}).json()
    edges = {(e["source"], e["target"], e["chain"]): e for e in data["edges"]}
    by_pair = {}
    for (s, t, ch) in edges:
        by_pair.setdefault((s, t), set()).add(ch)

    # main() enters the view at total_area; the Circle.area calls it makes share its chain
    (entry_chain,) = by_pair[("main", "pkg.geometry:total_area")]
    assert by_pair[("pkg.geometry:total_area", "pkg.geometry:Circle")] == {entry_chain}
    # Circle construction comes in from pkg.util: a different chain
    (ctor_chain,) = by_pair[("pkg.util", "pkg.geometry:Circle")]
    assert ctor_chain != entry_chain
    # chains are numbered in execution order: construction happens first
    assert ctor_chain < entry_chain
    chain = data["chains"][entry_chain]
    assert (chain["source"], chain["target"]) == ("main", "pkg.geometry:total_area")

    e = edges[("pkg.geometry:total_area", "pkg.geometry:Circle", entry_chain)]
    assert e["count"] == 3
    calls = c.get("/api/calls", params={"ids": ",".join(map(str, e["call_ids"]))}).json()
    assert [x["node_id"] for x in calls] == ["pkg.geometry:Circle.area"] * 3


def test_chains_split_at_the_first_visible_edge(tmp_path):
    """run() is itself inside the view and called from invisible module code.
    What it causes through a() and through b() must still be two chains."""
    from conftest import write_project

    proj = write_project(tmp_path / "p", {"main.py": """
        def helper(x):
            return x + 1

        def a():
            return helper(1)

        def b():
            return helper(2)

        def run():
            return a() + b()

        run()
    """})
    db = tmp_path / "t.db"
    run(str(proj / "main.py"), [], root=proj, db=db, quiet=True)
    c = TestClient(create_app(proj, db))
    data = c.get("/api/runs/1/flows", params={"focus": "main"}).json()
    chain = {(e["source"], e["target"]): e["chain"] for e in data["edges"]}
    assert chain[("main:a", "main:helper")] == chain[("main:run", "main:a")]
    assert chain[("main:b", "main:helper")] == chain[("main:run", "main:b")]
    assert chain[("main:run", "main:a")] != chain[("main:run", "main:b")]
    assert len(data["chains"]) == 2

def test_generator_resumes_are_not_counted_as_calls(tmp_path):
    from conftest import write_project

    proj = write_project(tmp_path / "g", {"main.py": """
        def gen():
            for i in range(3):
                yield i

        def main():
            return list(gen())

        main()
    """})
    db = tmp_path / "t.db"
    run(str(proj / "main.py"), [], root=proj, db=db, quiet=True)
    c = TestClient(create_app(proj, db))
    data = c.get("/api/runs/1/flows", params={"focus": "main"}).json()
    (edge,) = [e for e in data["edges"] if (e["source"], e["target"]) == ("main:main", "main:gen")]
    assert edge["count"] == 1
