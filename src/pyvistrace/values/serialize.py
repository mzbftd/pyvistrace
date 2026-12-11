"""Turn live Python objects into JSON-able snapshots.

A snapshot is a dict with at least ``kind``, ``type`` and ``repr``. Kinds:

none, bool, int, float, complex, str, bytes, sequence, mapping, set,
object, ndarray, tensor, nn_module, dataframe, series, image, exception,
function, class, module, other

Binary payloads (PNG previews, raw array data) are collected in
``Snapshot.blobs`` and referenced from the dict as ``{"$blob": i}``; the
store swaps these for persistent blob ids.

Snapshots never call properties and guard every ``repr`` call, so taking one
should not change the traced program's behaviour.
"""

from __future__ import annotations

import dataclasses
import itertools
import reprlib
import sys
import threading
import traceback
import types
from dataclasses import dataclass, field


@dataclass
class Limits:
    max_items: int = 30            # elements shown per container
    max_depth: int = 3             # nesting depth of inline children
    max_str: int = 2000            # characters kept of a string
    max_repr: int = 200            # characters of the one-line repr
    max_array_bytes: int = 16 * 2**20  # raw array data stored for slicing
    max_snapshot_bytes: int = 64 * 2**20  # raw array data per snapshot (e.g. a list of images)
    small_array: int = 64          # arrays this size or smaller also keep their values inline
    max_attrs: int = 40


@dataclass
class Snapshot:
    data: dict
    blobs: list[tuple[str, bytes]] = field(default_factory=list)  # (mime, bytes)


_short = reprlib.Repr()
_short.maxstring = 80
_short.maxother = 80
_short.maxlist = 8
_short.maxdict = 6
_short.maxtuple = 8
_short.maxset = 8


def _type_name(t: type) -> str:
    mod = getattr(t, "__module__", "") or ""
    name = getattr(t, "__qualname__", t.__name__)
    return name if mod == "builtins" else f"{mod}.{name}"


def safe_repr(obj, limit: int = 200) -> str:
    try:
        if type(obj).__repr__ is object.__repr__:
            text = f"<{_type_name(type(obj))} object>"
        else:
            text = _short.repr(obj)
    except Exception as exc:  # repr itself failed
        text = f"<{_type_name(type(obj))}: repr failed ({type(exc).__name__})>"
    text = text.replace("\n", " ")
    return text if len(text) <= limit else text[: limit - 3] + "..."


def _module_loaded(name: str):
    return sys.modules.get(name)


def _looks_bgr(arr) -> bool:
    """A HxWx3/4 uint8 array in a program that uses OpenCV is almost always BGR(A)."""
    return ("cv2" in sys.modules and arr.dtype.name == "uint8" and arr.ndim == 3
            and arr.shape[-1] in (3, 4) and arr.shape[0] > 4 and arr.shape[1] > 4)


class Serializer:
    def __init__(self, limits: Limits | None = None):
        self.limits = limits or Limits()
        # remaining raw-array bytes of the snapshot in progress; per thread, as
        # the tracer snapshots from several threads with one serializer
        self._tl = threading.local()

    # public ----------------------------------------------------------------
    def snapshot(self, obj) -> Snapshot:
        self._tl.raw_budget = self.limits.max_snapshot_bytes
        blobs: list[tuple[str, bytes]] = []
        data = self._value(obj, 0, blobs, set())
        return Snapshot(data, blobs)

    # dispatch -------------------------------------------------------------
    def _value(self, obj, depth: int, blobs, seen: set[int]) -> dict:
        try:
            return self._dispatch(obj, depth, blobs, seen)
        except Exception as exc:  # never let a snapshot break the program
            return {"kind": "other", "type": _type_name(type(obj)),
                    "repr": safe_repr(obj), "error": f"{type(exc).__name__}: {exc}"}

    def _dispatch(self, obj, depth, blobs, seen) -> dict:
        L = self.limits
        t = type(obj)
        tname = _type_name(t)
        if obj is None:
            return {"kind": "none", "type": "None", "repr": "None"}
        if t is bool:
            return {"kind": "bool", "type": "bool", "repr": repr(obj)}
        if t is int:
            r = repr(obj) if obj.bit_length() < 4000 else f"<int with {obj.bit_length()} bits>"
            return {"kind": "int", "type": "int", "repr": r[: L.max_repr]}
        if t is float:
            return {"kind": "float", "type": "float", "repr": repr(obj)}
        if t is complex:
            return {"kind": "complex", "type": "complex", "repr": repr(obj)}
        if isinstance(obj, str):
            text = obj if len(obj) <= L.max_str else obj[: L.max_str]
            return {"kind": "str", "type": tname, "repr": safe_repr(obj, L.max_repr),
                    "len": len(obj), "value": text, "truncated": len(obj) > L.max_str}
        if isinstance(obj, (bytes, bytearray, memoryview)):
            b = bytes(obj[:64]) if not isinstance(obj, memoryview) else obj.tobytes()[:64]
            return {"kind": "bytes", "type": tname, "repr": safe_repr(obj, L.max_repr),
                    "len": len(obj), "hex": b.hex(" ")}

        # third-party types, checked without importing anything
        mod = t.__module__ or ""
        np = _module_loaded("numpy")
        if np is not None and isinstance(obj, np.ndarray):
            return self._ndarray(obj, depth, blobs, tname)
        if np is not None and isinstance(obj, np.generic):
            # numpy 2 reprs scalars as "np.float64(3.0)"; the type is shown anyway
            try:
                text = str(obj.item()) if obj.dtype.kind in "biufc" else safe_repr(obj)
            except Exception:
                text = safe_repr(obj)
            kind = "float" if obj.dtype.kind == "f" else "int" if obj.dtype.kind in "iu" else \
                "bool" if obj.dtype.kind == "b" else "other"
            return {"kind": kind, "type": tname, "repr": text[: L.max_repr], "dtype": str(obj.dtype)}
        torch = _module_loaded("torch")
        if torch is not None:
            if isinstance(obj, torch.Tensor):
                return self._tensor(obj, depth, blobs, tname)
            if isinstance(obj, torch.nn.Module):
                return self._nn_module(obj, tname)
        if mod.startswith("pandas"):
            pd = _module_loaded("pandas")
            if pd is not None and isinstance(obj, pd.DataFrame):
                return self._dataframe(obj, tname)
            if pd is not None and isinstance(obj, pd.Series):
                return self._series(obj, depth, blobs, tname)
        if mod.startswith("PIL"):
            pil = _module_loaded("PIL.Image")
            if pil is not None and isinstance(obj, pil.Image):
                return self._pil(obj, blobs, tname)

        if isinstance(obj, BaseException):
            return self._exception(obj, tname)
        if isinstance(obj, (types.FunctionType, types.BuiltinFunctionType, types.MethodType,
                            types.BuiltinMethodType)):
            q = getattr(obj, "__qualname__", getattr(obj, "__name__", "?"))
            return {"kind": "function", "type": tname, "repr": f"<function {q}>",
                    "qualname": q, "module": getattr(obj, "__module__", None)}
        if isinstance(obj, type):
            return {"kind": "class", "type": "type", "repr": f"<class {_type_name(obj)}>",
                    "qualname": _type_name(obj)}
        if isinstance(obj, types.ModuleType):
            return {"kind": "module", "type": "module", "repr": f"<module {obj.__name__}>"}

        if id(obj) in seen:
            return {"kind": "other", "type": tname, "repr": safe_repr(obj), "cycle": True}

        if t is range:
            return {"kind": "other", "type": "range", "repr": repr(obj), "len": len(obj)}
        if isinstance(obj, (list, tuple)) or _is_sequence_like(obj):
            return self._sequence(obj, depth, blobs, seen, tname)
        if isinstance(obj, dict) or _is_mapping_like(obj):
            return self._mapping(obj, depth, blobs, seen, tname)
        if isinstance(obj, (set, frozenset)):
            return self._set(obj, depth, blobs, seen, tname)
        return self._object(obj, depth, blobs, seen, tname)

    # containers -----------------------------------------------------------
    def _children(self, items, depth, blobs, seen):
        seen = seen | {id(items)}
        return [self._value(x, depth + 1, blobs, seen) if depth < self.limits.max_depth
                else _leaf(x) for x in items]

    def _sequence(self, obj, depth, blobs, seen, tname):
        L = self.limits
        n = len(obj)
        items = list(obj[: L.max_items]) if isinstance(obj, (list, tuple)) else list(
            itertools.islice(iter(obj), L.max_items))
        d = {"kind": "sequence", "type": tname, "repr": safe_repr(obj, L.max_repr), "len": n,
             "items": self._children(items, depth, blobs, seen | {id(obj)}),
             "truncated": n > L.max_items}
        fields = getattr(type(obj), "_fields", None)  # namedtuple; looked up on the class only
        if isinstance(fields, tuple) and not dataclasses.is_dataclass(obj):
            d["fields"] = list(fields)
        return d

    def _mapping(self, obj, depth, blobs, seen, tname):
        L = self.limits
        n = len(obj)
        entries = []
        for i, (k, v) in enumerate(obj.items()):
            if i >= L.max_items:
                break
            val = self._value(v, depth + 1, blobs, seen | {id(obj)}) if depth < L.max_depth else _leaf(v)
            entries.append([safe_repr(k, 120), val])
        return {"kind": "mapping", "type": tname, "repr": safe_repr(obj, L.max_repr), "len": n,
                "entries": entries, "truncated": n > L.max_items}

    def _set(self, obj, depth, blobs, seen, tname):
        L = self.limits
        items = []
        for i, v in enumerate(obj):
            if i >= L.max_items:
                break
            items.append(v)
        return {"kind": "set", "type": tname, "repr": safe_repr(obj, L.max_repr), "len": len(obj),
                "items": self._children(items, depth, blobs, seen | {id(obj)}),
                "truncated": len(obj) > L.max_items}

    def _object(self, obj, depth, blobs, seen, tname):
        L = self.limits
        attrs: list[tuple[str, object]] = []
        if dataclasses.is_dataclass(obj) and not isinstance(obj, type):
            for f in dataclasses.fields(obj):
                try:
                    attrs.append((f.name, object.__getattribute__(obj, f.name)))
                except AttributeError:
                    pass
        else:
            d = None
            try:
                d = object.__getattribute__(obj, "__dict__")
            except (AttributeError, TypeError):
                pass
            if isinstance(d, dict):
                attrs.extend((k, v) for k, v in d.items() if not (k.startswith("__") and k.endswith("__")))
            for klass in type(obj).__mro__:
                for slot in getattr(klass, "__slots__", ()) or ():
                    if isinstance(slot, str) and slot not in ("__dict__", "__weakref__"):
                        try:
                            attrs.append((slot, object.__getattribute__(obj, slot)))
                        except AttributeError:
                            pass
        total = len(attrs)
        attrs = attrs[: L.max_attrs]
        seen2 = seen | {id(obj)}
        out_attrs = []
        for k, v in attrs:
            val = self._value(v, depth + 1, blobs, seen2) if depth < L.max_depth else _leaf(v)
            out_attrs.append([k, val])
        if type(obj).__repr__ is object.__repr__ and attrs:
            # no custom repr: "Account(owner='ada', _balance=10)" says more than "<Account object>"
            parts = ", ".join(f"{k}={val['repr']}" for k, val in out_attrs[:6])
            text = f"{type(obj).__name__}({parts}{', …' if len(out_attrs) > 6 else ''})"
            short = text if len(text) <= L.max_repr else text[: L.max_repr - 1] + "…"
        else:
            short = safe_repr(obj, L.max_repr)
        return {"kind": "object", "type": tname, "repr": short,
                "attrs": out_attrs, "truncated": total > L.max_attrs}

    # arrays -----------------------------------------------------------------
    def _ndarray(self, arr, depth, blobs, tname, extra: dict | None = None) -> dict:
        from . import arrays as A
        L = self.limits
        d = {"kind": "ndarray", "type": tname, "shape": list(arr.shape), "dtype": str(arr.dtype),
             "size": int(arr.size), "nbytes": int(arr.nbytes)}
        d["repr"] = f"{arr.dtype}[{', '.join(map(str, arr.shape))}]" if arr.ndim else safe_repr(arr)
        if extra:
            d.update(extra)
        if A.is_numeric(arr):
            d["stats"] = A.stats(arr)
            h = A.histogram(arr)
            if h:
                d["hist"] = h
            s = A.series(arr)
            if s:
                d["series"] = s
            if arr.size <= L.small_array:
                d["values"] = _tolist(arr)
            # keep only one level of images for nested arrays to bound size
            if depth <= 1:
                # previews (thumbnails) share one colour scale so they compare at a glance;
                # the full viewer re-renders with automatic/diverging scales on demand
                rendered = A.render(arr, cmap="viridis", bgr=_looks_bgr(arr))
                if rendered is not None:
                    png, w, h_, info = rendered
                    blobs.append(("image/png", png))
                    d["image"] = {"$blob": len(blobs) - 1, "width": w, "height": h_, **info}
            # raw data (for slicing) only near the top: arrays deep inside objects,
            # e.g. a cache on self, would otherwise be copied on every method call
            if (depth <= 1 and arr.ndim >= 1 and arr.nbytes <= L.max_array_bytes
                    and arr.nbytes <= getattr(self._tl, "raw_budget", L.max_snapshot_bytes)):
                self._tl.raw_budget = getattr(self._tl, "raw_budget", L.max_snapshot_bytes) - arr.nbytes
                blobs.append(("application/x-npy+zlib", A.encode_npy(arr)))
                d["data"] = {"$blob": len(blobs) - 1}
        elif arr.dtype.kind in "OUS":
            flat = arr.reshape(-1)[: L.max_items]
            d["items"] = [_leaf(x) for x in flat]
            d["truncated"] = arr.size > L.max_items
        return d

    def _tensor(self, t, depth, blobs, tname) -> dict:
        extra = {"device": str(t.device), "requires_grad": bool(t.requires_grad),
                 "torch_dtype": str(t.dtype).replace("torch.", "")}
        if t.grad_fn is not None:
            extra["grad_fn"] = type(t.grad_fn).__name__
        if getattr(t, "is_sparse", False):
            return {"kind": "tensor", "type": tname, "repr": f"sparse tensor {list(t.shape)}",
                    "shape": list(t.shape), **extra}
        np = _module_loaded("numpy")
        try:
            x = t.detach()
            torch = _module_loaded("torch")
            if x.dtype.is_floating_point and x.dtype not in (torch.float32, torch.float64):
                x = x.float()
            x = x.cpu()
        except Exception as exc:
            return {"kind": "tensor", "type": tname, "repr": f"tensor{list(t.shape)}",
                    "shape": list(t.shape), "error": str(exc), **extra}
        if np is None:
            try:
                import numpy as np  # noqa: F401  # torch without numpy loaded yet
            except ImportError:
                vals = x.reshape(-1)[: self.limits.max_items].tolist()
                return {"kind": "tensor", "type": tname, "repr": f"tensor{list(t.shape)}",
                        "shape": list(t.shape), "values": vals, **extra}
        arr = x.numpy()
        d = self._ndarray(arr, depth, blobs, tname, extra)
        d["kind"] = "tensor"
        d["dtype"] = extra["torch_dtype"]
        d["repr"] = f"tensor {extra['torch_dtype']}[{', '.join(map(str, t.shape))}]" + (
            f" @{t.device}" if t.device.type != "cpu" else "")
        # .grad of a non-leaf tensor triggers a UserWarning in the traced program
        if depth == 0 and t.is_leaf and t.grad is not None:
            from . import arrays as A
            g = t.grad.detach().float().cpu().numpy()
            d["grad"] = {"stats": A.stats(g), "shape": list(g.shape)}
        return d

    def _nn_module(self, m, tname) -> dict:
        params = []
        total = 0
        try:
            for name, p in list(m.named_parameters())[:200]:
                n = int(p.numel())
                total += n
                entry = {"name": name, "shape": list(p.shape),
                         "dtype": str(p.dtype).replace("torch.", ""),
                         "requires_grad": bool(p.requires_grad), "numel": n}
                # norms make training visible: they move with every optimizer step
                try:
                    entry["norm"] = float(p.detach().float().norm())
                    if p.grad is not None:
                        entry["grad_norm"] = float(p.grad.detach().float().norm())
                except Exception:
                    pass
                params.append(entry)
            children = [[n, type(c).__name__] for n, c in list(m.named_children())[:100]]
        except Exception:
            children = []
        try:
            r = repr(m)
        except Exception:
            r = f"<{tname}>"
        return {"kind": "nn_module", "type": tname, "repr": f"{type(m).__name__}({total:,} params)",
                "params": params, "param_count": total, "children": children,
                "training": bool(getattr(m, "training", False)), "text": r[:6000]}

    def _dataframe(self, df, tname) -> dict:
        n_rows = 30
        head = df.head(n_rows)
        cols = [str(c) for c in df.columns[:60]]
        rows = []
        for idx, row in head.iloc[:, :60].iterrows():
            rows.append([safe_repr(idx, 40)] + [safe_repr(v, 60) for v in row.tolist()])
        return {"kind": "dataframe", "type": tname, "repr": f"DataFrame {df.shape[0]}×{df.shape[1]}",
                "shape": list(df.shape), "columns": cols,
                "dtypes": [str(t) for t in df.dtypes.iloc[:60]], "rows": rows,
                "truncated": df.shape[0] > n_rows or df.shape[1] > 60}

    def _series(self, s, depth, blobs, tname) -> dict:
        try:
            arr = s.to_numpy()
        except Exception:
            arr = None
        d = {"kind": "series", "type": tname, "repr": f"Series {s.name!s} len={len(s)} {s.dtype}",
             "len": len(s), "dtype": str(s.dtype), "name": str(s.name),
             "head": [[safe_repr(i, 40), safe_repr(v, 60)] for i, v in list(s.head(30).items())]}
        np = _module_loaded("numpy")
        if arr is not None and np is not None and arr.dtype.kind in "biuf":
            from . import arrays as A
            d["stats"] = A.stats(arr)
            h = A.histogram(arr)
            if h:
                d["hist"] = h
            ser = A.series(arr)
            if ser:
                d["series"] = ser
        return d

    def _pil(self, img, blobs, tname) -> dict:
        import io
        thumb = img.copy()
        thumb.thumbnail((512, 512))
        if thumb.mode not in ("RGB", "RGBA", "L"):
            thumb = thumb.convert("RGBA")
        buf = io.BytesIO()
        thumb.save(buf, format="PNG")
        blobs.append(("image/png", buf.getvalue()))
        return {"kind": "image", "type": tname, "repr": f"Image {img.mode} {img.size[0]}×{img.size[1]}",
                "mode": img.mode, "size": list(img.size),
                "image": {"$blob": len(blobs) - 1, "width": thumb.size[0], "height": thumb.size[1],
                          "mode": "rgb"}}

    def _exception(self, exc, tname) -> dict:
        tb = []
        try:
            for fs in traceback.extract_tb(exc.__traceback__)[-12:]:
                tb.append({"file": fs.filename, "line": fs.lineno, "name": fs.name, "code": fs.line})
        except Exception:
            pass
        msg = ""
        try:
            msg = str(exc)[:2000]
        except Exception:
            pass
        return {"kind": "exception", "type": tname, "repr": f"{type(exc).__name__}: {msg}"[:200],
                "message": msg, "traceback": tb}


def _is_sequence_like(obj) -> bool:
    try:
        from collections.abc import Sequence
        return isinstance(obj, Sequence) and not isinstance(obj, (str, bytes))
    except Exception:
        return False


def _is_mapping_like(obj) -> bool:
    try:
        from collections.abc import Mapping
        return isinstance(obj, Mapping)
    except Exception:
        return False


def _leaf(obj) -> dict:
    """A shallow entry: type and short repr only."""
    t = type(obj)
    d = {"kind": "leaf", "type": _type_name(t), "repr": safe_repr(obj, 120)}
    # only look where arrays keep it: on the class. Asking the instance would
    # create attributes on objects like unittest.mock.Mock.
    if hasattr(type(obj), "shape"):
        try:
            shape = obj.shape
        except Exception:
            shape = None
        if isinstance(shape, tuple):
            d["shape"] = list(shape)
    return d


def _tolist(arr):
    try:
        out = arr.tolist()
    except Exception:
        return None
    return _clean_floats(out)


def _clean_floats(x):
    if isinstance(x, float):
        return x if x == x and x not in (float("inf"), float("-inf")) else repr(x)
    if isinstance(x, complex):
        return repr(x)
    if isinstance(x, list):
        return [_clean_floats(v) for v in x]
    return x


# -- change detection -----------------------------------------------------------

_SLOTS_CACHE: dict[type, tuple[str, ...]] = {}


def _slot_names(t: type) -> tuple[str, ...]:
    names = _SLOTS_CACHE.get(t)
    if names is None:
        found = []
        for klass in t.__mro__:
            slots = klass.__dict__.get("__slots__", ())
            if isinstance(slots, str):
                slots = (slots,)
            found += [s for s in slots if isinstance(s, str) and s not in ("__dict__", "__weakref__")]
        names = _SLOTS_CACHE[t] = tuple(found)
    return names


def fingerprint(obj, depth: int = 1):
    """Cheap token that changes when ``obj`` is rebound or (usually) mutated.

    Containers and object attributes are looked at ``depth`` levels deep, so
    ``self.items[k] = v`` changes the fingerprint of ``self``.
    """
    t = type(obj)
    if obj is None or t in (bool, int, float, complex):
        return (t, obj)
    if t is str or t is bytes:
        return (t, len(obj), hash(obj))
    oid = id(obj)
    sub = (lambda v: fingerprint(v, depth - 1)) if depth > 0 else id
    if t in (list, tuple):
        return (oid, t, len(obj), tuple(map(sub, obj[:16])), tuple(map(id, obj[-4:])))
    if t is dict:
        items = []
        for i, (k, v) in enumerate(obj.items()):
            if i >= 16:
                break
            items.append((id(k), sub(v)))
        return (oid, t, len(obj), tuple(items))
    if t in (set, frozenset):
        return (oid, t, len(obj))
    np = _module_loaded("numpy")
    if np is not None and t is np.ndarray:
        return (oid, obj.shape, obj.dtype.str, _array_checksum(obj, np, full=depth >= 1))
    torch = _module_loaded("torch")
    if torch is not None and isinstance(obj, torch.Tensor):
        try:
            return (oid, tuple(obj.shape), obj._version)
        except Exception:
            return (oid,)
    if torch is not None and isinstance(obj, torch.nn.Module):
        # optimizer.step() updates weights in place, deep inside the module:
        # the parameters' version counters move with every in-place update
        try:
            params = list(obj.parameters())
            return (oid, obj.training, len(params), sum(p._version for p in params),
                    sum(p.grad._version if p.grad is not None else -1 for p in params))
        except Exception:
            return (oid,)
    if (t.__module__ or "").startswith("pandas"):
        fp = _pandas_fingerprint(obj, np)
        if fp is not None:
            return (oid, fp)
    if depth < 0:
        return (oid,)
    attrs = []
    try:
        d = object.__getattribute__(obj, "__dict__")
    except (AttributeError, TypeError):
        d = None
    if isinstance(d, dict):
        attrs = [(k, sub(v)) for k, v in list(d.items())[:24]]
    for name in _slot_names(t)[:24]:
        try:
            attrs.append((name, sub(object.__getattribute__(obj, name))))
        except AttributeError:
            attrs.append((name, None))  # slot not set yet
    return (oid, t, tuple(attrs))

def _pandas_fingerprint(obj, np):
    """Shape, labels and data checksums: catches added columns and in-place edits,
    which sit too deep inside a DataFrame for the generic attribute check."""
    pd = _module_loaded("pandas")
    if pd is None or np is None:
        return None
    try:
        if isinstance(obj, pd.DataFrame):
            cols = tuple(map(str, obj.columns[:64]))
            sums = tuple(_array_checksum(np.asarray(b.values), np, full=False) for b in obj._mgr.blocks[:32])
            return ("df", obj.shape, cols, sums)
        if isinstance(obj, pd.Series):
            vals = obj.to_numpy()
            return ("s", len(obj), str(obj.dtype), _array_checksum(vals, np, full=False)
                    if vals.dtype.kind != "O" else tuple(map(id, vals[:16])))
    except Exception:
        return None
    return None


def _array_checksum(arr, np, full: bool = True) -> int:
    import zlib
    try:
        if full and arr.nbytes <= 4 * 2**20:
            buf = np.ascontiguousarray(arr).view(np.uint8) if arr.dtype.kind != "O" else None
            return zlib.crc32(buf.tobytes()) if buf is not None else id(arr)
        flat = arr.reshape(-1)
        step = max(1, flat.size // (65536 if full else 4096))
        return zlib.crc32(np.ascontiguousarray(flat[::step]).tobytes())
    except Exception:
        return 0
