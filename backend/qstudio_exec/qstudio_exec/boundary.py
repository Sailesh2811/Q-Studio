"""Classical values at stage boundaries: checked against the contract, serialized, size-limited.

See docs/CLASSICAL_CONTRACT.md. Formats:

* ``json`` — scalars, small lists and maps (counts);
* ``npy`` — NumPy arrays, as the bytes ``numpy.save`` writes (dtype and shape kept);
* ``arrow`` — tables (``pyarrow.Table``), as an Arrow IPC stream;
* ``ref`` — a dataset Table by reference: its descriptor (dataset version,
  split, preprocessing steps) as JSON; the rows stay in the blob store. Or (Phase 2.0
  M4) a **field reference** (``qstudio.field-ref/v1``, a ``record``): the SHA-256 of
  a run's stored frames manifest and files; the arrays stay in the artifact store.

``encode`` returns the bytes a value takes in its format and ``decode`` reads
them back; the runner encodes every classical output of a contract node,
checks it decodes to the same value, and refuses one larger than the
boundary's ``max_bytes``.

An output port (or a record field) may declare an optional ``uncertainty``
(node-manifest v0.4, Phase 2.0): the kind and method of the error estimate its
values may carry. A value then carries it as
``{"value": x, "uncertainty": {"u": U, "method": ..., "grids": [...], "p": ..., "Fs": ...}}``
(``check_uncertainty``). Ports without the declaration are checked as before.
"""

from __future__ import annotations

import io
import json
from typing import Any

import numpy as np

DTYPES = {"int64": np.int64, "float64": np.float64, "bool": np.bool_}

#: Uncertainty methods (docs/CLASSICAL_CONTRACT.md, "Uncertainty"): a two- or three-grid
#: grid convergence index, or ``none`` (the port declares it never carries an estimate).
UNCERTAINTY_KINDS = ("discretization",)
UNCERTAINTY_METHODS = ("gci-2grid", "gci-3grid", "none")
_GRIDS = {"gci-2grid": 2, "gci-3grid": 3}


class ContractError(ValueError):
    pass


FIELD_REF_KIND = "qstudio.field-ref/v1"


def _descriptor(value: Any) -> dict[str, Any]:
    if hasattr(value, "descriptor"):
        return dict(value.descriptor())
    if isinstance(value, dict) and (value.get("$table") or value.get("kind") == FIELD_REF_KIND):
        return value
    raise ContractError(f"a ref boundary carries a Table descriptor or a field reference, not {type(value).__name__}")


def encode(value: Any, fmt: str) -> bytes:
    if fmt == "ref":
        return json.dumps(_descriptor(value), sort_keys=True, separators=(",", ":"), default=lambda v: v.tolist() if hasattr(v, "tolist") else str(v)).encode()
    if fmt == "json":
        return json.dumps(value, separators=(",", ":"), default=lambda v: v.tolist() if hasattr(v, "tolist") else str(v)).encode()
    if fmt == "npy":
        buf = io.BytesIO()
        np.save(buf, np.asarray(value), allow_pickle=False)
        return buf.getvalue()
    if fmt == "arrow":
        import pyarrow as pa

        table = value if isinstance(value, pa.Table) else pa.table(value)
        sink = pa.BufferOutputStream()
        with pa.ipc.new_stream(sink, table.schema) as writer:
            writer.write_table(table)
        return sink.getvalue().to_pybytes()
    raise ContractError(f"unknown boundary format {fmt!r}; use json, npy, arrow or ref")


def decode(data: bytes, fmt: str) -> Any:
    if fmt in ("json", "ref"):
        return json.loads(data)
    if fmt == "npy":
        return np.load(io.BytesIO(data), allow_pickle=False)
    if fmt == "arrow":
        import pyarrow as pa

        return pa.ipc.open_stream(data).read_all()
    raise ContractError(f"unknown boundary format {fmt!r}")


def check_uncertainty_decl(decl: Any, where: str) -> dict[str, Any]:
    """A port's ``uncertainty`` declaration: ``{kind, method, unit?, observed_order?}``."""
    if not isinstance(decl, dict):
        raise ContractError(f"{where}: uncertainty must be an object, got {type(decl).__name__}")
    extra = set(decl) - {"kind", "method", "unit", "observed_order"}
    if extra:
        raise ContractError(f"{where}: unknown uncertainty fields {sorted(extra)}")
    if decl.get("kind") not in UNCERTAINTY_KINDS:
        raise ContractError(f"{where}: uncertainty kind must be one of {', '.join(UNCERTAINTY_KINDS)}, got {decl.get('kind')!r}")
    if decl.get("method") not in UNCERTAINTY_METHODS:
        raise ContractError(f"{where}: uncertainty method must be one of {', '.join(UNCERTAINTY_METHODS)}, got {decl.get('method')!r}")
    if "observed_order" in decl and not isinstance(decl["observed_order"], bool):
        raise ContractError(f"{where}: uncertainty observed_order must be true or false")
    if "unit" in decl and not isinstance(decl["unit"], str):
        raise ContractError(f"{where}: uncertainty unit must be a string")
    return decl


def _number(x: Any) -> bool:
    return isinstance(x, (int, float, np.integer, np.floating)) and not isinstance(x, (bool, np.bool_)) and bool(np.isfinite(x))


def check_estimate(est: Any, decl: dict[str, Any], where: str) -> None:
    """One value's estimate, ``{"u", "method", "grids", "p"?, "Fs"?}``, against its port's declaration."""
    method = decl["method"]
    if method == "none":
        raise ContractError(f"{where}: carries an uncertainty, but its port declares method 'none'")
    if not isinstance(est, dict):
        raise ContractError(f"{where}: uncertainty must be an object, got {type(est).__name__}")
    extra = set(est) - {"u", "method", "grids", "p", "Fs"}
    if extra:
        raise ContractError(f"{where}: unknown uncertainty fields {sorted(extra)}")
    if not _number(est.get("u")) or est["u"] < 0:
        raise ContractError(f"{where}: uncertainty u must be a finite number >= 0, got {est.get('u')!r}")
    if est.get("method") != method:
        raise ContractError(f"{where}: uncertainty method {est.get('method')!r} differs from the declared {method!r}")
    grids = est.get("grids")
    if not isinstance(grids, list) or len(grids) != _GRIDS[method] or not all(isinstance(g, int) and not isinstance(g, bool) and g > 0 for g in grids):
        raise ContractError(f"{where}: {method} needs grids as a list of {_GRIDS[method]} positive integers, got {grids!r}")
    for key in ("p", "Fs"):
        if key in est and est[key] is not None and not _number(est[key]):
            raise ContractError(f"{where}: uncertainty {key} must be a finite number or null")
    if est.get("Fs") is not None and est["Fs"] <= 0:
        raise ContractError(f"{where}: uncertainty Fs must be positive")


def check_uncertainty(value: Any, decl: Any, where: str) -> None:
    """Every ``{"value": …, "uncertainty": …}`` inside a value (nested records included) against the declaration."""
    d = check_uncertainty_decl(decl, where)
    if isinstance(value, dict):
        if "value" in value and "uncertainty" in value:
            check_estimate(value["uncertainty"], d, where)
            return
        for k, v in value.items():
            check_uncertainty(v, d, f"{where}.{k}")
    elif isinstance(value, list):
        for n, v in enumerate(value):
            check_uncertainty(v, d, f"{where}[{n}]")


def _unwrap(value: Any, spec: dict[str, Any], where: str) -> Any:
    """A scalar port that declares an uncertainty may carry ``{"value": x, "uncertainty": …}``."""
    if "uncertainty" in spec and isinstance(value, dict) and "value" in value and spec.get("dtype") in DTYPES:
        check_uncertainty(value, spec["uncertainty"], where)
        return value["value"]
    return value


def check_value(value: Any, spec: dict[str, Any], where: str) -> None:
    """Does a value match its declared dtype and shape (and its declared uncertainty, if any)?"""
    dtype, shape = spec.get("dtype"), spec.get("shape")
    value = _unwrap(value, spec, where)
    if dtype in DTYPES:
        arr = np.asarray(value)
        if not np.issubdtype(arr.dtype, DTYPES[dtype]):
            raise ContractError(f"{where}: declared {dtype}, got {arr.dtype}")
        if shape is not None:
            if len(arr.shape) != len(shape) or any(d not in (-1, a) for d, a in zip(shape, arr.shape, strict=False)):
                raise ContractError(f"{where}: declared shape {shape}, got {list(arr.shape)}")
    elif dtype == "counts":
        if not isinstance(value, dict) or not all(isinstance(k, str) and isinstance(v, (int, np.integer)) for k, v in value.items()):
            raise ContractError(f"{where}: declared counts (bitstring → count), got {type(value).__name__}")
    elif dtype == "table":
        if not (hasattr(value, "descriptor") or (isinstance(value, dict) and value.get("$table"))):
            raise ContractError(f"{where}: declared a Table, got {type(value).__name__}")
    elif dtype == "record":
        if not isinstance(value, dict):
            raise ContractError(f"{where}: declared a record, got {type(value).__name__}")
        for name, field in (spec.get("fields") or {}).items():
            if name not in value:
                raise ContractError(f"{where}: record field {name!r} missing")
            check_value(value[name], field, f"{where}.{name}")
        if "uncertainty" in spec:
            check_uncertainty(value, spec["uncertainty"], where)


def serialize_output(value: Any, spec: dict[str, Any], max_bytes: int, where: str) -> dict[str, Any]:
    """Each part of an output in its declared format: sizes, and a check that it reads back the same."""
    parts: dict[str, Any] = {}
    items = ((name, value[name], field) for name, field in (spec.get("fields") or {}).items()) if spec.get("dtype") == "record" else [("", value, spec)]
    total = 0
    for name, part, field in items:
        fmt = field.get("format") or spec.get("format") or "json"
        if fmt != "json" and "uncertainty" in field and isinstance(part, dict):
            raise ContractError(f"{where}{'.' + name if name else ''}: a value with an uncertainty crosses as json, not {fmt}")
        data = encode(part, fmt)
        back = decode(data, fmt)
        same = bool(np.array_equal(np.asarray(back), np.asarray(part))) if fmt == "npy" else (back == json.loads(encode(part, "json")) if fmt == "json" else True)
        if not same:
            raise ContractError(f"{where}{'.' + name if name else ''}: does not read back the same from {fmt}")
        parts[name or "value"] = {"format": fmt, "bytes": len(data)}
        total += len(data)
    if total > max_bytes:
        raise ContractError(f"{where}: {total} bytes crosses a boundary limited to {max_bytes}")
    return {"bytes": total, "parts": parts}


def plain(value: Any) -> Any:
    """For the run record: arrays as lists, Tables as their descriptor, everything else as is."""
    if hasattr(value, "descriptor"):
        return value.descriptor()
    if isinstance(value, dict):
        return {k: plain(v) for k, v in value.items()}
    if hasattr(value, "tolist"):
        return value.tolist()
    return value
