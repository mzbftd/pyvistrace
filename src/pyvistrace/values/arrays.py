"""NumPy array summaries and rendering to PNG.

Imported only when numpy is already loaded by the traced program (or by the
server when it needs to render a stored array).
"""

from __future__ import annotations

import io
import zlib

import numpy as np

from .png import colormap_lut, encode_png

MAX_SIDE = 512          # longest side of a rendered image
MAX_GRID_TILES = 64     # channel grid: number of tiles
STATS_SAMPLE = 2_000_000


def is_numeric(arr: np.ndarray) -> bool:
    return arr.dtype.kind in "biufc"


def _as_real(arr: np.ndarray) -> np.ndarray:
    if arr.dtype.kind == "c":
        return np.abs(arr)
    if arr.dtype.kind == "b":
        return arr.astype(np.uint8)
    return arr


def _sample(arr: np.ndarray, n: int) -> np.ndarray:
    flat = arr.reshape(-1)
    if flat.size <= n:
        return flat
    step = int(np.ceil(flat.size / n))
    return flat[::step]


def stats(arr: np.ndarray) -> dict:
    if arr.size == 0 or not is_numeric(arr):
        return {}
    data = _as_real(_sample(arr, STATS_SAMPLE)).astype(np.float64, copy=False)
    finite = np.isfinite(data)
    n_nan = int(np.isnan(data).sum())
    n_inf = int(np.isinf(data).sum())
    vals = data[finite]
    out: dict = {"nan": n_nan, "inf": n_inf, "sampled": bool(arr.size > STATS_SAMPLE)}
    if vals.size:
        out.update(min=float(vals.min()), max=float(vals.max()),
                   mean=float(vals.mean()), std=float(vals.std()))
        if arr.dtype.kind in "iub" or vals.size < 5_000_000:
            out["zeros"] = int((vals == 0).sum())
    return out


def histogram(arr: np.ndarray, bins: int = 32) -> dict | None:
    if arr.size == 0 or not is_numeric(arr):
        return None
    data = _as_real(_sample(arr, STATS_SAMPLE)).astype(np.float64, copy=False)
    data = data[np.isfinite(data)]
    if data.size == 0:
        return None
    lo, hi = float(data.min()), float(data.max())
    if lo == hi:
        return {"edges": [lo, hi], "counts": [int(data.size)]}
    counts, edges = np.histogram(data, bins=bins, range=(lo, hi))
    return {"edges": [float(e) for e in edges], "counts": [int(c) for c in counts]}


def series(arr: np.ndarray, n: int = 1000) -> dict | None:
    """Downsampled 1-D values for a line plot (min/max per bucket keeps peaks)."""
    if arr.ndim != 1 or arr.size == 0 or not is_numeric(arr):
        return None
    data = _as_real(arr).astype(np.float64, copy=False)
    if data.size <= n:
        return {"x_step": 1, "values": [_num(v) for v in data]}
    buckets = n // 2
    step = int(np.ceil(data.size / buckets))
    pad = (-data.size) % step
    padded = np.concatenate([data, np.full(pad, np.nan)]) if pad else data
    chunks = padded.reshape(-1, step)
    with np.errstate(all="ignore"):
        lo, hi = np.nanmin(chunks, axis=1), np.nanmax(chunks, axis=1)
    vals = np.empty(lo.size * 2)
    vals[0::2], vals[1::2] = lo, hi
    return {"x_step": step / 2, "values": [_num(v) for v in vals]}


def _num(v) -> float | None:
    v = float(v)
    return v if np.isfinite(v) else None


def encode_npy(arr: np.ndarray) -> bytes:
    buf = io.BytesIO()
    np.save(buf, np.ascontiguousarray(arr), allow_pickle=False)
    return zlib.compress(buf.getvalue(), 3)


def decode_npy(data: bytes) -> np.ndarray:
    return np.load(io.BytesIO(zlib.decompress(data)), allow_pickle=False)


# -- rendering ------------------------------------------------------------------

def _downsample_2d(a: np.ndarray, max_side: int = MAX_SIDE) -> np.ndarray:
    h, w = a.shape[:2]
    step = int(np.ceil(max(h, w) / max_side)) if max(h, w) > max_side else 1
    return a[::step, ::step] if step > 1 else a


def _norm(a: np.ndarray, lo: float, hi: float) -> np.ndarray:
    a = a.astype(np.float64, copy=False)
    if hi <= lo:
        out = np.full(a.shape, 0.5)
    else:
        out = (a - lo) / (hi - lo)
    out = np.nan_to_num(out, nan=0.0, posinf=1.0, neginf=0.0)
    return np.clip(out, 0.0, 1.0)


def auto_cmap(lo: float, hi: float) -> str:
    """Diverging (centred on 0) only when both signs carry weight, e.g. weights
    or gradients; data that dips slightly below 0 (noise) stays sequential."""
    if lo < 0 < hi and min(-lo, hi) >= 0.2 * max(-lo, hi):
        return "diverging"
    return "viridis"


def _range(a: np.ndarray, cmap: str) -> tuple[float, float]:
    finite = a[np.isfinite(a)] if a.dtype.kind == "f" else a
    if finite.size == 0:
        return 0.0, 1.0
    lo, hi = float(finite.min()), float(finite.max())
    if cmap == "diverging":
        m = max(abs(lo), abs(hi)) or 1.0
        return -m, m
    return lo, hi


def heatmap_png(a2d: np.ndarray, cmap: str = "auto") -> tuple[bytes, int, int, dict]:
    a = _downsample_2d(_as_real(a2d))
    lo0, hi0 = _range(a.astype(np.float64, copy=False), "viridis")
    if cmap == "auto":
        cmap = auto_cmap(lo0, hi0)
    lo, hi = _range(a.astype(np.float64, copy=False), cmap)
    idx = (_norm(a, lo, hi) * 255).astype(np.uint8)
    lut = np.frombuffer(colormap_lut(cmap), dtype=np.uint8).reshape(256, 3)
    rgb = lut[idx]
    h, w = idx.shape
    return encode_png(w, h, rgb.tobytes(), 3), w, h, {"cmap": cmap, "vmin": lo, "vmax": hi}


def rgb_png(a: np.ndarray) -> tuple[bytes, int, int, dict]:
    """HxWx3 or HxWx4. Floats are assumed in [0,1] (else min-max scaled)."""
    a = _downsample_2d(_as_real(a))
    ch = a.shape[2]
    if a.dtype == np.uint8:
        img = a
        scale = "uint8"
    else:
        f = a.astype(np.float64, copy=False)
        lo, hi = float(np.nanmin(f)), float(np.nanmax(f))
        if lo >= 0 and hi <= 1:
            img = (np.nan_to_num(f) * 255).round().astype(np.uint8)
            scale = "0..1"
        elif lo >= 0 and hi <= 255 and a.dtype.kind in "iu":
            img = f.astype(np.uint8)
            scale = "0..255"
        else:
            img = (_norm(f, lo, hi) * 255).astype(np.uint8)
            scale = f"min-max ({lo:.3g}..{hi:.3g})"
    img = np.ascontiguousarray(img)
    h, w = img.shape[:2]
    return encode_png(w, h, img.tobytes(), ch), w, h, {"scale": scale}


def grid_png(a3d: np.ndarray, cmap: str = "auto") -> tuple[bytes, int, int, dict]:
    """Tiles of a[i] for the first MAX_GRID_TILES slices along axis 0,
    sharing one color scale."""
    n = min(a3d.shape[0], MAX_GRID_TILES)
    tiles = _as_real(a3d[:n]).astype(np.float64, copy=False)
    cols = int(np.ceil(np.sqrt(n)))
    rows = int(np.ceil(n / cols))
    th, tw = tiles.shape[1], tiles.shape[2]
    # keep the whole grid within MAX_SIDE*2
    budget = MAX_SIDE * 2
    step = max(1, int(np.ceil(max(th * rows, tw * cols) / budget)))
    tiles = tiles[:, ::step, ::step]
    th, tw = tiles.shape[1], tiles.shape[2]
    lo0, hi0 = _range(tiles, "viridis")
    if cmap == "auto":
        cmap = auto_cmap(lo0, hi0)
    lo, hi = _range(tiles, cmap)
    gap = 1 if min(th, tw) >= 4 else 0
    H, W = rows * th + (rows - 1) * gap, cols * tw + (cols - 1) * gap
    canvas = np.full((H, W, 3), 40, dtype=np.uint8)
    lut = np.frombuffer(colormap_lut(cmap), dtype=np.uint8).reshape(256, 3)
    for i in range(n):
        r, c = divmod(i, cols)
        y, x = r * (th + gap), c * (tw + gap)
        canvas[y:y + th, x:x + tw] = lut[(_norm(tiles[i], lo, hi) * 255).astype(np.uint8)]
    meta = {"cmap": cmap, "vmin": lo, "vmax": hi, "tiles": n, "cols": cols,
            "tile_w": tw, "tile_h": th, "gap": gap}
    return encode_png(W, H, canvas.tobytes(), 3), W, H, meta


def default_view(arr: np.ndarray) -> tuple[str, np.ndarray, str] | None:
    """Pick how to show an array: (mode, data, description)."""
    if not is_numeric(arr) or arr.size == 0 or arr.ndim < 2:
        return None
    a = arr
    prefix = []
    while a.ndim > 3:
        prefix.append("0")
        a = a[0]
    desc = f"[{', '.join(prefix)}{', ' if prefix else ''}...]" if prefix else ""
    if a.ndim == 2:
        if min(a.shape) == 1 and max(a.shape) > 1:
            return None  # a row/column vector reads better as a line
        return "heatmap", a, desc
    # 3-D
    if a.shape[-1] in (3, 4) and a.shape[0] > 4 and a.shape[1] > 4:
        return "rgb", a, desc
    if a.shape[0] in (3, 4) and a.shape[1] > 4 and a.shape[2] > 4:
        return "rgb", np.moveaxis(a, 0, -1), desc + " (CHW→HWC)"
    if a.shape[0] == 1:
        return "heatmap", a[0], desc + "[0]"
    return "grid", a, desc


def _bgr_to_rgb(a: np.ndarray) -> np.ndarray:
    """Swap the first and third channel (OpenCV stores colour images as BGR/BGRA)."""
    return a[..., [2, 1, 0, 3][: a.shape[-1]]]


def render(arr: np.ndarray, mode: str | None = None, cmap: str = "auto", bgr: bool = False):
    """Returns (png bytes, width, height, info) or None.

    ``bgr``: the channels of an RGB view are in OpenCV order and get swapped."""
    if mode is None:
        view = default_view(arr)
        if view is None:
            return None
        mode, data, desc = view
    else:
        data, desc = arr, ""
    if mode == "heatmap":
        png, w, h, info = heatmap_png(data, cmap)
    elif mode == "rgb":
        png, w, h, info = rgb_png(_bgr_to_rgb(data) if bgr else data)
        if bgr:
            info["channel_order"] = "bgr"
    else:
        png, w, h, info = grid_png(data, cmap)
    info.update(mode=mode, view=desc)
    return png, w, h, info


def parse_selection(sel: str, ndim: int) -> tuple:
    """``"0,:,:"`` -> (0, slice(None), slice(None)). Missing trailing dims are ':'."""
    parts = [p.strip() for p in sel.split(",")] if sel else []
    out = []
    for p in parts[:ndim]:
        out.append(slice(None) if p in (":", "") else int(p))
    while len(out) < ndim:
        out.append(slice(None))
    return tuple(out)


def render_selection(arr: np.ndarray, sel: str, mode: str = "auto", cmap: str = "auto",
                     channel_axis: int | None = None, bgr: bool = False):
    idx = parse_selection(sel, arr.ndim)
    sub = arr[idx]
    if sub.ndim == 1:
        sub = sub[None, :]
    if sub.ndim == 2:
        return render(sub, "heatmap", cmap)
    if sub.ndim == 3:
        if mode == "rgb":
            if channel_axis is not None and channel_axis != sub.ndim - 1:
                sub = np.moveaxis(sub, channel_axis, -1)
            if sub.shape[-1] in (3, 4):
                return render(sub, "rgb", bgr=bgr)
        return render(sub, "grid", cmap)
    raise ValueError(f"selection leaves {sub.ndim} dimensions; keep at most 3")
