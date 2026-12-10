"""Snapshots of pandas and PIL values (skipped when not installed)."""

import struct

import pytest

from pyvistrace.values import Serializer


def snap(obj):
    return Serializer().snapshot(obj)


def test_dataframe():
    pd = pytest.importorskip("pandas")
    df = pd.DataFrame({"a": range(50), "b": [f"x{i}" for i in range(50)], "c": [0.5] * 50})
    d = snap(df).data
    assert d["kind"] == "dataframe"
    assert d["shape"] == [50, 3]
    assert d["columns"] == ["a", "b", "c"]
    assert d["dtypes"][0].startswith("int")
    assert len(d["rows"]) == 30 and d["truncated"]
    assert d["rows"][0][:3] == ["0", "0", "'x0'"]


def test_series_with_stats():
    pd = pytest.importorskip("pandas")
    pytest.importorskip("numpy")
    s = pd.Series([1.0, 2.0, None, 4.0], name="vals")
    d = snap(s).data
    assert d["kind"] == "series" and d["len"] == 4 and d["name"] == "vals"
    assert d["stats"]["nan"] == 1 and d["stats"]["max"] == 4.0
    assert d["head"][0] == ["0", "1.0"]


def test_series_of_strings_has_no_stats():
    pd = pytest.importorskip("pandas")
    d = snap(pd.Series(["a", "b"])).data
    assert d["kind"] == "series" and "stats" not in d


def test_pil_image_thumbnail():
    Image = pytest.importorskip("PIL.Image")
    img = Image.new("RGB", (800, 400), (10, 200, 30))
    s = snap(img)
    d = s.data
    assert d["kind"] == "image" and d["size"] == [800, 400]
    mime, png = s.blobs[d["image"]["$blob"]]
    assert mime == "image/png"
    w, h = struct.unpack(">II", png[16:24])
    assert (w, h) == (512, 256)  # thumbnail keeps the aspect ratio


def test_pil_palette_image_is_converted():
    Image = pytest.importorskip("PIL.Image")
    img = Image.new("P", (10, 10))
    d = snap(img).data
    assert d["kind"] == "image" and d["mode"] == "P"


def test_fingerprint_sees_dataframe_changes():
    pd = pytest.importorskip("pandas")
    from pyvistrace.values import fingerprint
    df = pd.DataFrame({"a": [1.0, 2.0], "b": [3.0, 4.0]})
    before = fingerprint(df)
    df["c"] = df["a"] * 2          # new column
    after_col = fingerprint(df)
    assert after_col != before
    df.loc[0, "a"] = 99.0          # in-place edit
    assert fingerprint(df) != after_col
    s = pd.Series([1, 2, 3])
    before = fingerprint(s)
    s.iloc[1] = 7
    assert fingerprint(s) != before
