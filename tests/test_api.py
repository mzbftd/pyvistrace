import json

import pytest
from fastapi.testclient import TestClient

from pyvistrace.server import create_app
from pyvistrace.tracer import run


@pytest.fixture
def client(sample_project, tmp_path):
    db = tmp_path / "trace.db"
    run(str(sample_project / "main.py"), [], root=sample_project, db=db, quiet=True)
    return TestClient(create_app(sample_project, db))


def test_project_and_node(client):
    data = client.get("/api/project").json()
    assert "pkg.geometry:Circle" in data["nodes"]
    node = client.get("/api/node", params={"id": "pkg.geometry:total_area", "run": 1}).json()
    assert node["cfg"]["nodes"]
    assert node["source"]["lines"][0].startswith("@decorate")
    assert node["line_hits"]


def test_runs_calls_values(client):
    runs = client.get("/api/runs").json()
    assert runs[0]["status"] == "ok"
    run_id = runs[0]["id"]
    ov = client.get(f"/api/runs/{run_id}/overview").json()
    assert ov["node_stats"]["pkg.util:make.<locals>.inner"]["calls"] == 3
    roots = client.get(f"/api/runs/{run_id}/calls", params={"root": True}).json()["items"]
    assert roots[0]["node_id"] == "main"
    calls = client.get(f"/api/runs/{run_id}/calls", params={"node": "pkg.util:make"}).json()["items"]
    call = client.get(f"/api/calls/{calls[0]['id']}").json()
    assert call["path"][-1]["node_id"] == "main:main"
    value = client.get(f"/api/values/{call['ret']['id']}").json()
    assert value["kind"] == "sequence" and value["len"] == 3
    steps = client.get(f"/api/calls/{calls[0]['id']}/steps").json()
    assert steps["steps"]


def test_edge_calls(client):
    calls = client.get("/api/runs/1/edge",
                       params={"source": "pkg.geometry:total_area", "target": "pkg.geometry:Circle.area"}).json()
    assert len(calls) == 3
    assert all(c["ret"]["kind"] == "float" for c in calls)


def test_array_render(tmp_path):
    pytest.importorskip("numpy")
    from conftest import write_project
    proj = write_project(tmp_path / "arr", {"main.py": """
        import numpy as np

        def make():
            return np.arange(2 * 3 * 8 * 8, dtype=float).reshape(2, 3, 8, 8)

        make()
    """})
    db = tmp_path / "t.db"
    run(str(proj / "main.py"), [], root=proj, db=db, quiet=True)
    c = TestClient(create_app(proj, db))
    (call,) = c.get("/api/runs/1/calls", params={"node": "main:make"}).json()["items"]
    vid = call["ret"]["id"]
    v = c.get(f"/api/values/{vid}").json()
    assert v["shape"] == [2, 3, 8, 8]
    img = c.get(f"/api/blobs/{v['image']['blob']}")
    assert img.headers["content-type"] == "image/png"
    # blob ids repeat when a recording is replaced: revalidate by content, never "immutable"
    assert img.headers["cache-control"] == "no-cache"
    again = c.get(f"/api/blobs/{v['image']['blob']}", headers={"If-None-Match": img.headers["etag"]})
    assert again.status_code == 304
    page = c.get("/")
    if page.headers.get("content-type", "").startswith("text/html") and "pyvistrace</title>" in page.text:
        assert page.headers["cache-control"] == "no-cache"
    data_blob = v["data"]["blob"]
    r_bgr = c.get(f"/api/arrays/{data_blob}/render",
                  params={"sel": "1,:,:,:", "mode": "rgb", "channel_axis": 0, "bgr": "true"})
    assert r_bgr.status_code == 200
    assert json.loads(r_bgr.headers["X-Render-Info"])["channel_order"] == "bgr"
    r = c.get(f"/api/arrays/{data_blob}/render", params={"sel": "1,:,:,:", "mode": "rgb", "channel_axis": 0})
    assert r.status_code == 200 and r.content[:4] == b"\x89PNG"
    cells = c.get(f"/api/arrays/{data_blob}/cells", params={"sel": "0,0,:,:"}).json()
    assert cells["shape"] == [8, 8] and cells["values"][9] == 9.0


def test_value_uses_follow_data_between_calls(tmp_path):
    pytest.importorskip("numpy")
    from conftest import write_project
    proj = write_project(tmp_path / "flow", {"main.py": """
        import numpy as np

        def make():
            return np.arange(12.0).reshape(3, 4)

        def consume(a):
            b = a * 2
            return b.sum()

        consume(make())
    """})
    db = tmp_path / "t.db"
    run(str(proj / "main.py"), [], root=proj, db=db, quiet=True)
    c = TestClient(create_app(proj, db))
    (mk,) = c.get("/api/runs/1/calls", params={"node": "main:make"}).json()["items"]
    uses = c.get(f"/api/values/{mk['ret']['id']}/uses", params={"run": 1}).json()["items"]
    roles = [(u["node_id"], u["role"], u["name"]) for u in uses]
    # returned by make(), then passed into consume() as `a`
    assert ("main:make", "ret", None) in roles
    assert ("main:consume", "arg", "a") in roles
    # in the order the value appeared: returned first, then passed on
    assert roles.index(("main:make", "ret", None)) < roles.index(("main:consume", "arg", "a"))
    # trivial values are not indexed
    (cons,) = c.get("/api/runs/1/calls", params={"node": "main:consume"}).json()["items"]
    assert c.get(f"/api/values/{cons['ret']['id']}/uses", params={"run": 1}).json()["items"] == []


def test_search_calls_by_argument_and_result(client):
    found = client.get("/api/runs/1/calls", params={"node": "pkg.geometry:Circle.__init__", "q": "r=2"}).json()
    assert found["total"] == 1 and found["items"][0]["args"][1]["value"]["repr"] == "2"
    by_exc = client.get("/api/runs/1/calls", params={"q": "negative"}).json()
    assert [c["node_id"] for c in by_exc["items"]] == ["pkg.util:risky"]
    none = client.get("/api/runs/1/calls", params={"node": "pkg.util:make", "q": "zzz_no_match"}).json()
    assert none["total"] == 0 and none["items"] == []
    # LIKE wildcards in the query are taken literally
    assert client.get("/api/runs/1/calls", params={"q": "%"}).json()["total"] == 0
