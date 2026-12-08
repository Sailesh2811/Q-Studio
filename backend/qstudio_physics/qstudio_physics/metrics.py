"""Metrics of stored fields (Phase 2.0 M4): what ``field_metrics`` computes from a solver's ``field_ref``.

The case path of ``field_metrics`` (``cases.py``) runs a benchmark case itself, on one grid or three,
because its metrics need the solver's own state (exact boundary-link fluxes, two consecutive steps).
The **fields path** reads one stored set of final fields instead, so nothing is re-run:

* ``fields``: per field, the minimum, maximum, mean and standard deviation over the fluid cells,
  with the field's unit;
* ``probes`` (optional): field values at named nodes ``{"name", "i", "j"}`` (cell indices);
* ``lines`` (optional): a field along one grid row (``{"field", "axis": "x", "j"}``) or column
  (``{"field", "axis": "y", "i"}``), with node positions in metres.
* 3D runs (Phase 2.1): probes and lines also take the layer ``k`` (default: the middle layer ``nz // 2``).

All of it is single-grid, so no value carries an uncertainty (``method`` none); a grid-convergence
estimate needs the case path with ``estimate: gci-3grid``.
"""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any, Final

import numpy as np
from numpy.typing import NDArray

from .errors import ScenarioError

FIELD_METRICS_KIND: Final = "qstudio.field-metrics/v1"
MAX_PROBES: Final = 256
MAX_LINES: Final = 16


def _index(value: Any, path: str, hi: int) -> int:
    if isinstance(value, bool) or not isinstance(value, int) or not 0 <= value < hi:
        raise ScenarioError(path, f"expected a cell index from 0 to {hi - 1}, got {value!r}")
    return value


def _field(name: Any, path: str, fields: Mapping[str, Any]) -> str:
    if name not in fields:
        raise ScenarioError(path, f"unknown field {name!r}", f"use one of {', '.join(fields)}")
    return str(name)


def check_requests(probes: Any, lines: Any, nx: int | None = None, ny: int | None = None, fields: Mapping[str, Any] | None = None, nz: int | None = None) -> None:
    """Shape checks on the ``probes`` and ``lines`` parameters (and the indices, once the grid is known)."""
    if probes is not None:
        if not isinstance(probes, list) or len(probes) > MAX_PROBES:
            raise ScenarioError("probes", f"expected a list of at most {MAX_PROBES} probes {{name, i, j}}")
        for k, p in enumerate(probes):
            if not isinstance(p, dict) or set(p) - {"name", "i", "j", "k"} or "i" not in p or "j" not in p:
                raise ScenarioError(f"probes[{k}]", "expected {name?, i, j} (3D: also k)")
            if nx is not None and ny is not None:
                _index(p["i"], f"probes[{k}].i", nx)
                _index(p["j"], f"probes[{k}].j", ny)
            if "k" in p and nz is not None:
                _index(p["k"], f"probes[{k}].k", nz)
    if lines is not None:
        if not isinstance(lines, list) or len(lines) > MAX_LINES:
            raise ScenarioError("lines", f"expected a list of at most {MAX_LINES} lines {{field, axis, i | j}}")
        for k, ln in enumerate(lines):
            if not isinstance(ln, dict) or ln.get("axis") not in ("x", "y"):
                raise ScenarioError(f"lines[{k}]", "expected {field, axis: 'x' (with row j) or 'y' (with column i)}")
            key = "j" if ln["axis"] == "x" else "i"
            if set(ln) - {"field", "axis", key, "k"} or key not in ln or "field" not in ln:
                raise ScenarioError(f"lines[{k}]", f"axis {ln['axis']!r} takes {{field, axis, {key}}}")
            if fields is not None:
                _field(ln["field"], f"lines[{k}].field", fields)
            if nx is not None and ny is not None:
                _index(ln[key], f"lines[{k}].{key}", ny if key == "j" else nx)
            if "k" in ln and nz is not None:
                _index(ln["k"], f"lines[{k}].k", nz)


def from_fields(final: Mapping[str, NDArray[Any]], manifest: Mapping[str, Any], *, manifest_sha256: str | None = None, probes: Any = None, lines: Any = None) -> dict[str, Any]:
    """The metrics record of one stored field set (``final`` as read by ``frames.read_final``)."""
    g = manifest["grid"]
    nx, ny, dx = int(g["nx"]), int(g["ny"]), float(g["dx"]["value"])
    nz = int(g.get("nz", 1))
    units = {f["name"]: f["unit"] for f in manifest["fields"]}
    names = [f["name"] for f in manifest["fields"]]
    check_requests(probes, lines, nx, ny, {n: None for n in names}, nz)
    fluid = ~np.asarray(final["solid"], dtype=bool)
    stats: dict[str, Any] = {}
    for n in names:
        v = np.asarray(final[n], dtype=np.float64)[fluid]
        stats[n] = {
            "unit": units[n],
            "min": {"value": float(v.min()), "unit": units[n]},
            "max": {"value": float(v.max()), "unit": units[n]},
            "mean": {"value": float(v.mean()), "unit": units[n]},
            "std": {"value": float(v.std()), "unit": units[n]},
        }
    out: dict[str, Any] = {
        "kind": FIELD_METRICS_KIND,
        "source": {"manifest_sha256": manifest_sha256, "scenario_sha256": manifest.get("scenario_sha256"), "solver": manifest.get("solver"), "step": manifest["time"]["final_step"], "module": manifest.get("module")},
        "grid": {"nx": nx, "ny": ny, "dx": {"value": dx, "unit": "m"}, "fluid_cells": int(fluid.sum()), **({"nz": nz} if nz > 1 else {})},
        "fields": stats,
        "estimate": {"method": "none", "note": "one stored grid: no discretization uncertainty (use the case path with estimate gci-3grid for one)"},
    }
    if nz > 1:
        # 3D: probes and lines read layer k (default the middle one).
        return _probes_lines_3d(out, final, probes, lines, units, names, nx, ny, nz, dx) if (probes or lines) else out
    if probes:
        out["probes"] = [
            {
                "name": str(p.get("name") or f"({p['i']}, {p['j']})"),
                "i": p["i"],
                "j": p["j"],
                "x": {"value": p["i"] * dx, "unit": "m"},
                "y": {"value": p["j"] * dx, "unit": "m"},
                "solid": bool(final["solid"][p["j"], p["i"]]),
                "values": {n: {"value": float(final[n][p["j"], p["i"]]), "unit": units[n]} for n in names},
            }
            for p in probes
        ]
    if lines:
        prof = []
        for ln in lines:
            name = ln["field"]
            arr = np.asarray(final[name], dtype=np.float64)
            if ln["axis"] == "x":
                vals, solid, pos = arr[ln["j"], :], final["solid"][ln["j"], :], np.arange(nx) * dx
            else:
                vals, solid, pos = arr[:, ln["i"]], final["solid"][:, ln["i"]], np.arange(ny) * dx
            prof.append({**ln, "unit": units[name], "positions": {"values": pos.tolist(), "unit": "m"}, "values": vals.tolist(), "solid": [bool(s) for s in solid]})
        out["lines"] = prof
    return out


def _probes_lines_3d(out: dict[str, Any], final: Mapping[str, Any], probes: Any, lines: Any, units: Mapping[str, Any], names: list[str], nx: int, ny: int, nz: int, dx: float) -> dict[str, Any]:
    vol = {k: np.asarray(v) for k, v in final.items()}
    if probes:
        out["probes"] = []
    for p in probes or []:
        k = int(p.get("k", nz // 2))
        out["probes"].append(
            {
                "name": str(p.get("name") or f"({p['i']}, {p['j']}, {k})"),
                "i": p["i"],
                "j": p["j"],
                "k": k,
                "x": {"value": p["i"] * dx, "unit": "m"},
                "y": {"value": p["j"] * dx, "unit": "m"},
                "z": {"value": k * dx, "unit": "m"},
                "solid": bool(vol["solid"][k, p["j"], p["i"]]),
                "values": {n: {"value": float(vol[n][k, p["j"], p["i"]]), "unit": units[n]} for n in names},
            }
        )
    if lines:
        prof = []
        for ln in lines:
            k = int(ln.get("k", nz // 2))
            arr = vol[ln["field"]].astype(np.float64)
            if ln["axis"] == "x":
                vals, solid, pos = arr[k, ln["j"], :], vol["solid"][k, ln["j"], :], np.arange(nx) * dx
            else:
                vals, solid, pos = arr[k, :, ln["i"]], vol["solid"][k, :, ln["i"]], np.arange(ny) * dx
            prof.append({**ln, "k": k, "unit": units[ln["field"]], "positions": {"values": pos.tolist(), "unit": "m"}, "values": vals.tolist(), "solid": [bool(x) for x in solid]})
        out["lines"] = prof
    return out
