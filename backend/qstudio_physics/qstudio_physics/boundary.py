"""Flow boundary conditions for the D2Q9 solver.

* **Periodic**: the streaming step wraps around every axis (``numpy.roll``), so an
  axis with no other boundary on its edges is periodic.
* **No-slip wall: half-way bounce-back** [L1 §1 and §4: the wall sits half-way
  between the last fluid node and the first solid node; recommended there for
  stationary walls]. A population that streams from a fluid node into a solid
  node returns, reversed, to the node it left, in the same step:
  ``f_ī(x, t+1) = f_i*(x, t)`` where ``x + e_i`` is solid and ``f*`` is post-collision.
* **Velocity inlet and moving wall: Zou–He** [L1 eqs. (14)–(18)]. Written there for
  a bottom node (inward normal +y), after streaming:
  ``ρ = [f₀ + f₁ + f₃ + 2(f₄ + f₇ + f₈)]/(1 − u_y)`` (17),
  ``f₂ = f₄ + (2/3)ρu_y``, ``f₅ = f₇ − ½(f₁ − f₃) + ½ρu_x + (1/6)ρu_y``,
  ``f₆ = f₈ + ½(f₁ − f₃) − ½ρu_x + (1/6)ρu_y`` (18).
* **Pressure (density) boundary: Zou–He** [L1 eqs. (19)–(23)]. Written there for a
  left inlet (inward normal +x) with ``u_y = 0``:
  ``u_x = 1 − [f₀ + f₂ + f₄ + 2(f₃ + f₆ + f₇)]/ρ_in`` (22),
  ``f₁ = f₃ + (2/3)ρ_in u_x``, ``f₅ = f₇ − ½(f₂ − f₄) + (1/6)ρ_in u_x``,
  ``f₈ = f₆ + ½(f₂ − f₄) + (1/6)ρ_in u_x`` (23).

Both Zou–He conditions are applied here in one side-independent form (derived: it is
eqs. (17)–(18) and (22)–(23) with the inward normal ``n`` and the momentum ``j``):

* the known sums ``S₀ = Σ_{e·n=0} f`` and ``S₋ = Σ_{e·n<0} f``;
* velocity given: ``ρ = (S₀ + 2S₋)/(1 − u·n)`` and ``j = ρu``;
* density given (tangential velocity 0): ``u·n = 1 − (S₀ + 2S₋)/ρ`` and ``j = ρ(u·n)n``;
* the normal unknown: ``f_n = f_{−n} + (2/3) j·n``;
* each diagonal unknown ``e = n + t``: ``f_e = f_{−e} + (1/6) j·n + ½ j·t − ½(f_t − f_{−t})``.

For the incompressible d2q9i model, ``j`` is the flow velocity itself [L1 eq. (11)], so
the mass balance of eqs. (14) and (16) gives ``ρ = S₀ + 2S₋ + j·n`` (velocity given) and
``j·n = ρ − S₀ − 2S₋`` (density given) instead (derived). A unit test checks that the
general form reproduces eqs. (17)–(18) and (22)–(23) literally on their own sides.
[L1] applies the collision to boundary nodes as well, as the solver does.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Final, Literal

import numpy as np
from numpy.typing import NDArray

from .lattice import OPP, Array, E

Side = Literal["left", "right", "bottom", "top"]

#: Inward normal of each side of the domain (x to the right, y up).
NORMALS: Final[dict[str, tuple[int, int]]] = {"left": (1, 0), "right": (-1, 0), "bottom": (0, 1), "top": (0, -1)}

Index = tuple[NDArray[np.intp], NDArray[np.intp], NDArray[np.intp]]
#: A diagonal unknown: its index, the opposite, the tangential populations +t and −t, and t.
Diagonal = tuple[int, int, int, int, tuple[int, int]]


def _direction(ex: int, ey: int) -> int:
    return int(np.flatnonzero((E[:, 0] == ex) & (E[:, 1] == ey))[0])


@dataclass(frozen=True)
class SideStencil:
    """Which populations a side knows after streaming, and which Zou–He must supply."""

    normal: tuple[int, int]
    parallel: tuple[int, ...]  # e·n = 0 (includes the rest population)
    outgoing: tuple[int, ...]  # e·n < 0: arrived from inside the domain
    normal_in: int  # e = n
    diagonals: tuple[Diagonal, ...]  # (e, −e, +t, −t, t): the unknown e = n + t

    @classmethod
    def of(cls, side: str) -> SideStencil:
        nx, ny = NORMALS[side]
        dot = E[:, 0] * nx + E[:, 1] * ny
        diagonals: list[Diagonal] = []
        for i in np.flatnonzero(dot > 0):
            tx, ty = int(E[i, 0]) - nx, int(E[i, 1]) - ny
            if (tx, ty) == (0, 0):
                continue
            diagonals.append((int(i), int(OPP[i]), _direction(tx, ty), _direction(-tx, -ty), (tx, ty)))
        return cls(
            normal=(nx, ny),
            parallel=tuple(int(i) for i in np.flatnonzero(dot == 0)),
            outgoing=tuple(int(i) for i in np.flatnonzero(dot < 0)),
            normal_in=_direction(nx, ny),
            diagonals=tuple(diagonals),
        )


@dataclass
class ZouHe:
    """A Zou–He velocity or pressure condition on a set of nodes of one side [L1 eqs. (17)–(18), (22)–(23)].

    ``kind == "velocity"``: ``ux``/``uy`` give the imposed velocity per node (a moving
    wall is a velocity condition with a tangential velocity). ``kind == "pressure"``:
    ``rho`` gives the imposed density (``p = c_s² ρ`` [L1]) with zero tangential velocity.
    """

    side: Side
    index: Index
    kind: Literal["velocity", "pressure"]
    ux: Array | None = None
    uy: Array | None = None
    rho: Array | None = None
    incompressible: bool = False
    stencil: SideStencil = field(init=False)

    def __post_init__(self) -> None:
        if self.side not in NORMALS:
            raise ValueError(f"unknown side {self.side!r}; use left, right, bottom or top")
        self.stencil = SideStencil.of(self.side)
        n = len(self.index[0])
        if self.kind == "velocity":
            if self.ux is None or self.uy is None:
                raise ValueError("a velocity boundary needs ux and uy")
            self.ux = np.broadcast_to(np.asarray(self.ux, dtype=np.float64), (n,)).copy()
            self.uy = np.broadcast_to(np.asarray(self.uy, dtype=np.float64), (n,)).copy()
        elif self.kind == "pressure":
            if self.rho is None:
                raise ValueError("a pressure boundary needs rho")
            self.rho = np.broadcast_to(np.asarray(self.rho, dtype=np.float64), (n,)).copy()
        else:
            raise ValueError(f"unknown Zou-He kind {self.kind!r}")

    def apply(self, f: Array, scale: float = 1.0) -> None:
        """Overwrite the unknown populations of this boundary's nodes in ``f`` (after streaming).

        ``scale`` multiplies an imposed velocity (the start-up ramp of ``FlowSolver``); 1 otherwise."""
        st = self.stencil
        k, j, i = self.index
        fs = f[:, k, j, i]  # (9, n)
        nx, ny = st.normal
        s0 = fs[list(st.parallel)].sum(axis=0)
        sm = fs[list(st.outgoing)].sum(axis=0)
        if self.kind == "velocity":
            assert self.ux is not None and self.uy is not None
            ux, uy = (self.ux, self.uy) if scale == 1.0 else (self.ux * scale, self.uy * scale)
            un = ux * nx + uy * ny
            if self.incompressible:
                jx, jy = ux, uy
            else:
                rho = (s0 + 2.0 * sm) / (1.0 - un)  # [L1 eq. (17)]
                jx, jy = rho * ux, rho * uy
        else:
            assert self.rho is not None
            if self.incompressible:
                jn = self.rho - s0 - 2.0 * sm
            else:
                jn = self.rho * (1.0 - (s0 + 2.0 * sm) / self.rho)  # ρ u·n, [L1 eq. (22)]
            jx, jy = jn * nx, jn * ny
        jn_ = jx * nx + jy * ny
        f[st.normal_in, k, j, i] = fs[OPP[st.normal_in]] + (2.0 / 3.0) * jn_  # [L1 eqs. (18), (23)]
        for e, o, p, m, (tx, ty) in st.diagonals:
            jt = jx * tx + jy * ty
            f[e, k, j, i] = fs[o] + jn_ / 6.0 + 0.5 * jt - 0.5 * (fs[p] - fs[m])  # [L1 eqs. (18), (23)]


class HalfwayBounceBack:
    """Half-way bounce-back on every fluid node next to a solid node [L1 §1, §4]."""

    def __init__(self, solid: NDArray[np.bool_]) -> None:
        self.solid = solid
        fluid = ~solid
        #: masks[i]: fluid nodes whose neighbour x + e_i is solid (periodic wrap, like streaming).
        self.masks: list[NDArray[np.bool_]] = []
        for i in range(9):
            ex, ey = int(E[i, 0]), int(E[i, 1])
            neighbour_solid = np.roll(solid, shift=(-ey, -ex), axis=(-2, -1))
            self.masks.append(fluid & neighbour_solid)

    @property
    def active(self) -> bool:
        return bool(self.solid.any())

    def apply(self, f: Array, f_post: Array) -> None:
        """``f_ī(x) = f_i*(x)`` where ``x + e_i`` is solid; ``f`` is after streaming."""
        for i in range(1, 9):
            mask = self.masks[i]
            if mask.any():
                f[OPP[i]][mask] = f_post[i][mask]


def stream(f_post: Array) -> Array:
    """Streaming ``f_i(x + e_i, t + 1) = f_i*(x, t)`` [L1 eq. (1)], periodic on every axis."""
    out = np.empty_like(f_post)
    for i in range(9):
        out[i] = np.roll(f_post[i], shift=(int(E[i, 1]), int(E[i, 0])), axis=(-2, -1))
    return out
