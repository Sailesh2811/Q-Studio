"""Reference values for the benchmarks and the comparison rule of the tolerance policy.

* ``marchi2009``: Marchi, Suero & Araki (2009) [B3], Tables 6 and 7: the lid-driven cavity at
  Re = 100, 400, 1000, each value with its estimated discretization error U (absolute).
* ``de_vahl_davis1983``: de Vahl Davis (1983) [B2], Table V, at Ra = 1e3…1e6, with the relative
  accuracy of Table VII (0.1, 0.2, 0.3 and 1 %).
* ``ku1987`` (3D, Phase 2.1): the lid-driven cube's main vortex centre at Re = 100 of Ku, Hirsh & Taylor [B4], as
  tabulated by [B7] Table 4 (the primary is not retrieved).
* ``tric2000`` (3D): the heated cube's hot-wall mean Nusselt number at Ra = 1e3…1e6 of Tric, Labrosse & Betrouni [B5],
  as tabulated by [B8] Table 1 (and, agreeing, [B7] Table 7).

The tables are the CSV files in ``data/`` (copies of ``docs/multiphysics/data/``; a test keeps them
identical). Nothing is typed in by hand here.

Comparison (PROBLEMS.md, tolerance policy item 3): a quantity passes when
``|f − f_ref| ≤ U_f + e_ref``, where ``U_f`` is our three-grid uncertainty of f (``gci.py``) and
``e_ref`` the reference's own absolute uncertainty. A quantity without an estimate cannot pass.
"""

from __future__ import annotations

import csv
from dataclasses import dataclass
from functools import cache
from pathlib import Path
from typing import Any, Final

DATA = Path(__file__).parent / "data"

REFERENCES: Final = {
    "marchi2009": {
        "case": "lid_driven_cavity",
        "parameter": "Re",
        "values": (100.0, 400.0, 1000.0),
        "source": "B3",
        "citation": "C. H. Marchi, R. Suero, L. K. Araki, J. Braz. Soc. Mech. Sci. Eng. 31(3):186-198 (2009), Tables 6-7",
        "file": "marchi_2009_tables6_7.csv",
    },
    "de_vahl_davis1983": {
        "case": "heated_cavity",
        "parameter": "Ra",
        "values": (1e3, 1e4, 1e5, 1e6),
        "source": "B2",
        "citation": "G. de Vahl Davis, Int. J. Numer. Methods Fluids 3(3):249-264 (1983), Table V (accuracy: Table VII)",
        "file": "de_vahl_davis_1983_table5.csv",
    },
    "ku1987": {
        "case": "lid_driven_cavity_3d",
        "parameter": "Re",
        "values": (100.0,),
        "source": "B4 via B7",
        "citation": "H. C. Ku, R. S. Hirsh, T. D. Taylor, J. Comput. Phys. 70:439-462 (1987), as tabulated by A. R. Rahmati, M. Ashrafizaadeh, J. Appl. Fluid Mech. 2(1):71-96 (2009), Table 4",
        "file": "ku_1987_via_rahmati_2009_table4.csv",
    },
    "tric2000": {
        "case": "heated_cavity_3d",
        "parameter": "Ra",
        "values": (1e3, 1e4, 1e5, 1e6),
        "source": "B5 via B8 (and B7)",
        "citation": "E. Tric, G. Labrosse, M. Betrouni, Int. J. Heat Mass Transfer 43:4043-4056 (2000), as tabulated by C.-A. Wang, H. Sadat, C. Prax, arXiv:1809.02502, Table 1",
        "file": "tric_2000_nusselt.csv",
    },
}

#: [B2] Table VII: estimated error of the bench mark solution, relative.
DVD_ACCURACY: Final = {1e3: 0.001, 1e4: 0.002, 1e5: 0.003, 1e6: 0.01}
#: Our metric name -> (Table V quantity, location column) of [B2].
DVD_QUANTITIES: Final = {
    "Nu_bar": ("Nu_bar", ""),
    "Nu_half": ("Nu_half", ""),
    "Nu_0": ("Nu_0", ""),
    "u_max": ("u_max", ""),
    "y_u_max": ("u_max", "z"),
    "w_max": ("w_max", ""),
    "x_w_max": ("w_max", "x"),
}


@dataclass(frozen=True)
class RefValue:
    value: float
    e_ref: float  # absolute


def _rows(name: str) -> list[list[str]]:
    with (DATA / name).open(encoding="utf-8") as fh:
        return [r for r in csv.reader(line for line in fh if not line.startswith("#"))]


@cache
def marchi2009(re: float) -> dict[str, RefValue]:
    """[B3] Tables 6–7 at Re = 100, 400 or 1000: ``u_centreline@y``, ``v_centreline@x`` and the extrema."""
    rows = _rows(REFERENCES["marchi2009"]["file"])  # type: ignore[arg-type]
    head = rows[0]
    col = head.index(f"Re_{re:g}")
    ucol = head.index(f"U_Re_{re:g}")
    return {r[0]: RefValue(float(r[col]), float(r[ucol])) for r in rows[1:]}


@cache
def de_vahl_davis1983(ra: float) -> dict[str, RefValue]:
    """[B2] Table V at Ra = 1e3…1e6 for our metric names, with Table VII's accuracy as e_ref."""
    rows = _rows(REFERENCES["de_vahl_davis1983"]["file"])  # type: ignore[arg-type]
    head = rows[0]
    col = head.index({1e3: "Ra_1e3", 1e4: "Ra_1e4", 1e5: "Ra_1e5", 1e6: "Ra_1e6"}[ra])
    table = {(r[0], r[1]): r[col] for r in rows[1:]}
    out: dict[str, RefValue] = {}
    for ours, key in DVD_QUANTITIES.items():
        v = float(table[key])
        out[ours] = RefValue(v, DVD_ACCURACY[ra] * abs(v))
    return out


@cache
def table_with_e_ref(reference: str, parameter: float) -> dict[str, RefValue]:
    """A 3D table: one row per quantity, a column per parameter value (``Re_100``, ``Ra_1e4``) and ``e_ref`` (absolute)."""
    spec = REFERENCES[reference]
    rows = _rows(str(spec["file"]))
    head = rows[0]
    label = f"{parameter:g}" if spec["parameter"] == "Re" else {1e3: "1e3", 1e4: "1e4", 1e5: "1e5", 1e6: "1e6"}[parameter]
    col = head.index(f"{spec['parameter']}_{label}")
    e = head.index("e_ref")
    return {r[0]: RefValue(float(r[col]), float(r[e])) for r in rows[1:]}


def lookup(reference: str, parameter: float) -> dict[str, RefValue]:
    if reference in ("ku1987", "tric2000"):
        return table_with_e_ref(reference, parameter)
    if reference == "marchi2009":
        return marchi2009(parameter)
    if reference == "de_vahl_davis1983":
        return de_vahl_davis1983(parameter)
    raise KeyError(reference)


def compare(metrics: dict[str, Any], reference: str, *, order_band: tuple[float, float] | None = None) -> dict[str, Any]:
    """Compare a ``run_case`` metrics record with a reference table (the tolerance policy).

    Each row: ours ± U, the reference ± e_ref, the difference, the tolerance ``U + e_ref``, pass/fail,
    and the observed order. ``verification_status`` is ``verified`` only if every compared quantity
    has an estimate, lies within its tolerance and, when ``order_band`` is given, has an observed
    order inside it (the asymptotic-range condition); otherwise ``experimental`` with the reasons.
    """
    if reference not in REFERENCES:
        raise KeyError(f"unknown reference {reference!r}; use one of {', '.join(REFERENCES)}")
    spec = REFERENCES[reference]
    case = metrics.get("case") or {}
    if case.get("case") != spec["case"]:
        raise ValueError(f"reference {reference} is for the {spec['case']} case, not {case.get('case')!r}")
    param = float(case.get(str(spec["parameter"]), float("nan")))
    if param not in spec["values"]:
        raise ValueError(f"{reference} tabulates {spec['parameter']} = {', '.join(f'{v:g}' for v in spec['values'])}; this case has {param:g}")
    table = lookup(reference, param)
    ours: dict[str, dict[str, Any]] = dict(metrics.get("metrics") or {})
    for prof, entries in (metrics.get("profiles") or {}).items():
        for pt, entry in zip(entries["points"], entries["values"], strict=True):
            ours[f"{prof}@{pt:g}"] = entry
    rows: list[dict[str, Any]] = []
    reasons: list[str] = []
    for name, ref in table.items():
        if name not in ours:
            continue
        entry = ours[name]
        value = float(entry["value"])
        unc = entry.get("uncertainty")
        u = float(unc["u"]) if unc else None
        p = unc.get("p") if unc else None
        diff = value - ref.value
        tol = u + ref.e_ref if u is not None else None
        ok = tol is not None and abs(diff) <= tol
        in_band = None if order_band is None or p is None else order_band[0] <= p <= order_band[1]
        row = {"quantity": name, "value": value, "u": u, "p": p, "reference": ref.value, "e_ref": ref.e_ref, "difference": diff, "tolerance": tol, "passed": ok, "order_in_band": in_band}
        rows.append(row)
        if u is None:
            reasons.append(f"{name}: no grid-convergence estimate (observed order undefined)")
        elif not ok:
            reasons.append(f"{name}: |{value:.6g} - {ref.value:.6g}| = {abs(diff):.3g} exceeds U + e_ref = {tol:.3g}")
        elif in_band is False:
            reasons.append(f"{name}: observed order {p:.3g} outside {order_band[0]:g}…{order_band[1]:g} (not in the asymptotic range)")  # type: ignore[index]
    if not rows:
        reasons.append("no quantity of the metrics matches the reference table")
    return {
        "kind": "qstudio.benchmark-comparison/v1",
        "reference": {"id": reference, "source": spec["source"], "citation": spec["citation"], str(spec["parameter"]): param},
        "rule": "|f - f_ref| <= U + e_ref (U: three-grid GCI of f; e_ref: the reference's stated uncertainty)",
        "rows": rows,
        "passed": sum(1 for r in rows if r["passed"]),
        "compared": len(rows),
        "verification_status": "verified" if rows and not reasons else "experimental",
        "reasons": reasons,
    }
