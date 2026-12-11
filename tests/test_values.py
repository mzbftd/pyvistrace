import dataclasses
import struct

import pytest

from pyvistrace.values import Serializer, fingerprint


def snap(obj):
    return Serializer().snapshot(obj)


def test_primitives_and_containers():
    assert snap(None).data["kind"] == "none"
    assert snap(3).data == {"kind": "int", "type": "int", "repr": "3"}
    d = snap({"a": [1, 2], "b": "x"}).data
    assert d["kind"] == "mapping" and d["len"] == 2
    assert d["entries"][0][0] == "'a'"
    assert d["entries"][0][1]["kind"] == "sequence"


def test_large_containers_are_truncated():
    d = snap(list(range(1000))).data
    assert d["len"] == 1000 and d["truncated"] and len(d["items"]) == 30
    d = snap(range(10**12)).data
    assert d["kind"] == "other"


def test_cycles_do_not_recurse():
    a = []
    a.append(a)
    d = snap(a).data
    assert d["items"][0].get("cycle") or d["items"][0]["kind"] == "leaf"


def test_object_attributes_without_calling_properties():
    calls = []

    class Thing:
        def __init__(self):
            self.x = 1

        @property
        def boom(self):
            calls.append(1)
            raise RuntimeError

    d = snap(Thing()).data
    assert d["kind"] == "object"
    assert [a[0] for a in d["attrs"]] == ["x"]
    assert not calls


def test_dataclass_fields():
    @dataclasses.dataclass
    class P:
        x: int
        y: int = 2

    d = snap(P(1)).data
    assert [a[0] for a in d["attrs"]] == ["x", "y"]


def test_bad_repr_is_contained():
    class Bad:
        def __repr__(self):
            raise RuntimeError("nope")

    d = snap(Bad()).data
    assert d["kind"] == "object" and "Bad" in d["repr"]


def test_exception_snapshot():
    try:
        raise KeyError("k")
    except KeyError as exc:
        d = snap(exc).data
    assert d["kind"] == "exception" and d["traceback"]


np = pytest.importorskip("numpy")


def _png_size(png: bytes):
    assert png[:8] == b"\x89PNG\r\n\x1a\n"
    return struct.unpack(">II", png[16:24])


def test_ndarray_heatmap_and_stats():
    arr = np.arange(64 * 48, dtype=np.float32).reshape(64, 48)
    s = snap(arr)
    d = s.data
    assert d["kind"] == "ndarray" and d["shape"] == [64, 48]
    assert d["stats"]["min"] == 0 and d["stats"]["max"] == 64 * 48 - 1
    assert d["image"]["mode"] == "heatmap"
    mime, png = s.blobs[d["image"]["$blob"]]
    assert mime == "image/png" and _png_size(png) == (48, 64)
    assert "data" in d  # raw data for slicing


def test_ndarray_rgb_chw_and_grid():
    chw = np.random.default_rng(0).random((3, 32, 32))
    assert snap(chw).data["image"]["mode"] == "rgb"
    hwc = (np.random.default_rng(0).random((32, 32, 3)) * 255).astype(np.uint8)
    assert snap(hwc).data["image"]["mode"] == "rgb"
    feats = np.random.default_rng(0).normal(size=(16, 8, 8))
    d = snap(feats).data
    assert d["image"]["mode"] == "grid" and d["image"]["tiles"] == 16
    assert d["image"]["cmap"] == "viridis"  # previews share one scale
    from pyvistrace.values import arrays as A
    assert A.render(feats, "grid")[3]["cmap"] == "diverging"  # the viewer picks per data


def test_ndarray_1d_series_and_nan():
    arr = np.sin(np.linspace(0, 10, 5000))
    arr[10] = np.nan
    d = snap(arr).data
    assert "series" in d and "image" not in d
    assert d["stats"]["nan"] == 1


def test_render_selection():
    from pyvistrace.values import arrays as A
    arr = np.random.default_rng(0).random((2, 3, 16, 16))
    _png, w, h, info = A.render_selection(arr, "1,:,:,:", mode="rgb", channel_axis=0)
    assert info["mode"] == "rgb" and (w, h) == (16, 16)
    _png, w, h, info = A.render_selection(arr, "0,2,:,:")
    assert info["mode"] == "heatmap"


def test_opencv_images_are_shown_as_bgr(monkeypatch):
    import sys
    import types

    from pyvistrace.values import arrays as A
    img = np.zeros((8, 8, 3), dtype=np.uint8)
    img[..., 0] = 255  # pure blue in OpenCV's BGR order
    rgb_png = A.render(img[..., ::-1], "rgb")[0]
    assert "channel_order" not in snap(img).data["image"]  # no OpenCV: plain RGB
    monkeypatch.setitem(sys.modules, "cv2", types.ModuleType("cv2"))
    d = snap(img).data
    assert d["image"]["channel_order"] == "bgr"
    assert A.render(img, "rgb", bgr=True)[0] == rgb_png
    assert A.render_selection(img, "", mode="rgb", bgr=True)[0] == rgb_png
    assert "channel_order" not in snap(img.astype(np.float32)).data["image"]
    bgra = np.zeros((8, 8, 4), dtype=np.uint8)
    assert A.render(bgra, "rgb", bgr=True)[3]["channel_order"] == "bgr"


def test_fingerprint_detects_inplace_change():
    arr = np.zeros(10)
    before = fingerprint(arr)
    arr[3] = 1
    assert fingerprint(arr) != before
    lst = [1, 2]
    before = fingerprint(lst)
    lst.append(3)
    assert fingerprint(lst) != before


def test_fingerprint_sees_attribute_and_slot_changes():
    class Slotted:
        __slots__ = ("a", "b")

    s = Slotted()
    before = fingerprint(s)
    s.a = 1
    assert fingerprint(s) != before

    class Box:
        def __init__(self):
            self.items = {}

    box = Box()
    before = fingerprint(box)
    box.items["x"] = 1  # same dict object, mutated one level down
    assert fingerprint(box) != before


def test_auto_colormap_needs_both_signs():
    from pyvistrace.values.arrays import auto_cmap
    assert auto_cmap(-1.0, 1.2) == "diverging"
    assert auto_cmap(-0.08, 1.07) == "viridis"   # noisy image
    assert auto_cmap(0.0, 5.0) == "viridis"


def test_snapshot_does_not_create_attributes_on_mocks():
    from unittest import mock
    m = mock.Mock()
    deep = [[[[m]]]]  # beyond max_depth: shallow "leaf" entry
    snap(deep)
    snap({"m": m})
    snap(m)
    assert m.mock_calls == [] and list(m._mock_children) == []


def test_namedtuple_fields():
    from collections import namedtuple
    P = namedtuple("P", "x y")
    d = snap(P(1, 2)).data
    assert d["fields"] == ["x", "y"]


def test_raw_array_budget_per_snapshot():
    from pyvistrace.values import Limits
    arrays = [np.zeros((512, 512)) + i for i in range(10)]  # 2 MB each
    s = Serializer(Limits(max_snapshot_bytes=5 * 2**20)).snapshot(arrays)
    with_data = [it for it in s.data["items"] if "data" in it]
    assert len(with_data) == 2  # 2 x 2 MB fit into 5 MB, the rest keeps stats only
    assert all("stats" in it for it in s.data["items"])


def test_numpy_scalars_read_like_numbers():
    d = snap(np.float64(3.5)).data
    assert d["repr"] == "3.5" and d["kind"] == "float" and d["type"] == "numpy.float64"
    assert snap(np.int32(7)).data["repr"] == "7"
    assert snap(np.bool_(True)).data["kind"] == "bool"
