import pytest

torch = pytest.importorskip("torch")

from pyvistrace.values import Serializer, fingerprint  # noqa: E402


def test_tensor_snapshot_image_and_meta():
    t = torch.rand(3, 24, 24, requires_grad=True)
    y = t * 2
    s = Serializer().snapshot(y)
    d = s.data
    assert d["kind"] == "tensor"
    assert d["shape"] == [3, 24, 24]
    assert d["dtype"] == "float32"
    assert d["grad_fn"] == "MulBackward0"
    assert d["image"]["mode"] == "rgb"
    assert "data" in d


def test_half_precision_and_grad_stats():
    w = torch.nn.Parameter(torch.randn(8, 8, dtype=torch.float16).float())
    (w ** 2).sum().backward()
    d = Serializer().snapshot(w).data
    assert d["requires_grad"] is True
    assert "grad" in d and d["grad"]["shape"] == [8, 8]
    h = Serializer().snapshot(torch.ones(4, 4, dtype=torch.bfloat16)).data
    assert h["dtype"] == "bfloat16" and h["stats"]["max"] == 1.0


def test_nn_module_summary():
    m = torch.nn.Sequential(torch.nn.Linear(4, 3), torch.nn.ReLU(), torch.nn.Linear(3, 1))
    d = Serializer().snapshot(m).data
    assert d["kind"] == "nn_module"
    assert d["param_count"] == 4 * 3 + 3 + 3 + 1
    assert [p["name"] for p in d["params"]][:2] == ["0.weight", "0.bias"]
    assert d["params"][0]["norm"] > 0 and "grad_norm" not in d["params"][0]


def test_inplace_tensor_change_is_detected():
    t = torch.zeros(5)
    before = fingerprint(t)
    t.add_(1)
    assert fingerprint(t) != before


def test_trace_forward_through_nn_call(tmp_path):
    from conftest import write_project
    from pyvistrace.store import TraceStore
    from pyvistrace.tracer import run

    proj = write_project(tmp_path / "tproj", {"main.py": """
        import torch
        from torch import nn

        class Net(nn.Module):
            def __init__(self):
                super().__init__()
                self.fc = nn.Linear(4, 2)

            def forward(self, x):
                h = self.fc(x)
                return h.relu()

        def main():
            net = Net()
            return net(torch.ones(3, 4))

        main()
    """})
    db = tmp_path / "t.db"
    summary = run(str(proj / "main.py"), [], root=proj, db=db, quiet=True)
    assert summary["status"] == "ok", summary["error"]
    store = TraceStore(db)
    (fwd,) = store.calls(summary["run_id"], node_id="main:Net.forward")
    assert fwd["args"][1]["value"]["shape"] == [3, 4]
    assert fwd["ret"]["kind"] == "tensor" and fwd["ret"]["shape"] == [3, 2]
    # forward is reached through torch's Module.__call__ but still hangs under main()
    edges = {(e["source"], e["target"]) for e in store.runtime_edges(summary["run_id"])}
    assert ("main:main", "main:Net.forward") in edges


def test_module_fingerprint_moves_with_optimizer_steps():
    from pyvistrace.values import fingerprint
    m = torch.nn.Linear(3, 2)
    opt = torch.optim.SGD(m.parameters(), lr=0.1)
    before = fingerprint(m)
    m(torch.ones(1, 3)).sum().backward()
    after_backward = fingerprint(m)
    assert after_backward != before      # gradients appeared
    opt.step()
    assert fingerprint(m) != after_backward  # weights updated in place
    m.eval()
    assert fingerprint(m) != fingerprint(m.train())  # mode switch
