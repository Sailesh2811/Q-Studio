"""Grid-convergence estimates (PLAN.md §8, PROBLEMS.md "Tolerance policy").

The formulas are those of the NASA NPARC page [V2] (SOURCES.md V2), for three grids with a
constant refinement ratio ``r`` (``f₁`` the finest):

* observed order ``p = ln[(f₃ − f₂)/(f₂ − f₁)] / ln r``;
* Richardson estimate ``f_ext = f₁ + (f₁ − f₂)/(r^p − 1)``;
* ``GCI₁₂ = F_s |ε₁₂| / (r^p − 1)`` with ``ε₁₂ = (f₂ − f₁)/f₁`` and ``F_s = 1.25`` (three grids);
* the asymptotic-range ratio ``GCI₂₃ / (r^p GCI₁₂)``, close to 1 in the asymptotic range. With p taken from the
  same three values this ratio is identically ``f₁/f₂`` (derived), so it carries no extra information here; it is
  reported for completeness, and the asymptotic-range test is the order band (``verification.ORDER_BAND``).

The absolute uncertainty carried by a value is ``U = GCI₁₂·|f₁| = F_s |f₂ − f₁| / (r^p − 1)``
(derived: the same quantity without the division by ``f₁``, so it stays defined where ``f₁`` is 0,
e.g. a velocity profile crossing zero). The tolerance policy compares ``|f₁ − f_ref|`` with
``U + e_ref |f_ref|``.

When the three values do not converge monotonically (``(f₃ − f₂)/(f₂ − f₁) ≤ 0``) or the
differences vanish, ``p`` is undefined: the estimate says so (``p = None``, ``reason``) and no
uncertainty is claimed.
"""

from __future__ import annotations

import math
from dataclasses import dataclass
from typing import Any

#: Safety factor for three or more grids [V2].
FS_THREE_GRID = 1.25


@dataclass(frozen=True)
class GridEstimate:
    """A three-grid estimate for one quantity: ``values`` and ``grids`` are fine → coarse."""

    values: tuple[float, float, float]
    grids: tuple[int, int, int]
    r: float
    p: float | None
    extrapolated: float | None
    u: float | None  # absolute uncertainty of the fine value, U = F_s |f2 - f1| / (r^p - 1)
    gci_fine: float | None  # relative, GCI_12
    asymptotic_ratio: float | None
    reason: str | None = None

    def uncertainty(self) -> dict[str, Any] | None:
        """The contract's run-time estimate ``{"u", "method", "grids", "p", "Fs"}`` (CLASSICAL_CONTRACT.md), or None."""
        if self.u is None or self.p is None:
            return None
        return {"u": self.u, "method": "gci-3grid", "grids": list(self.grids), "p": self.p, "Fs": FS_THREE_GRID}

    def to_json(self) -> dict[str, Any]:
        return {
            "values": list(self.values),
            "grids": list(self.grids),
            "r": self.r,
            "p": self.p,
            "extrapolated": self.extrapolated,
            "u": self.u,
            "gci_fine": self.gci_fine,
            "asymptotic_ratio": self.asymptotic_ratio,
            "reason": self.reason,
        }


def three_grid(f1: float, f2: float, f3: float, *, grids: tuple[int, int, int], r: float = 2.0, fs: float = FS_THREE_GRID) -> GridEstimate:
    """The [V2] three-grid estimate; ``f1`` is the finest grid's value."""
    vals = (float(f1), float(f2), float(f3))
    d12, d23 = f2 - f1, f3 - f2
    if d12 == 0.0 and d23 == 0.0:
        return GridEstimate(vals, grids, r, None, f1, 0.0, 0.0, None, "the three values are equal")
    if d12 == 0.0 or d23 / d12 <= 0.0:
        return GridEstimate(vals, grids, r, None, None, None, None, None, "not monotone: (f3 - f2)/(f2 - f1) <= 0, so the observed order is undefined")
    p = math.log(d23 / d12) / math.log(r)
    if p <= 0.0:
        return GridEstimate(vals, grids, r, p, None, None, None, None, f"diverging: observed order {p:.3g} <= 0")
    rp = r**p
    ext = f1 + (f1 - f2) / (rp - 1.0)
    u = fs * abs(d12) / (rp - 1.0)
    gci12 = u / abs(f1) if f1 != 0.0 else None
    gci23 = fs * abs(d23 / f2) / (rp - 1.0) if f2 != 0.0 else None
    ratio = gci23 / (rp * gci12) if gci12 and gci23 is not None else None
    return GridEstimate(vals, grids, r, p, ext, u, gci12, ratio)


def observed_orders(errors: list[float], r: float = 2.0) -> list[float | None]:
    """``p = ln(e_coarse/e_fine)/ln r`` between successive grids (errors listed coarse → fine)."""
    out: list[float | None] = []
    for a, b in zip(errors, errors[1:], strict=False):
        out.append(math.log(a / b) / math.log(r) if a > 0 and b > 0 else None)
    return out
