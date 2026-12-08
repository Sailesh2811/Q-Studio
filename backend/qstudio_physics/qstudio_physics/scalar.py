"""D2Q5 advection–diffusion(–reaction) for a passive scalar: temperature θ or concentration c.

Sources (docs/multiphysics/SOURCES.md):

* **Lattice, equilibrium, diffusivity** [L4 §2.2, eqs. (2.40)–(2.42), (2.51)]: velocities
  (0,0), (±1,0), (0,±1); ``t₀ = 1/3``, ``t_i = 1/6``; ``g_i^eq = φ t_i (1 + c_i·u / c_s²)``;
  ``D = c_s² (τ_g − 1/2)``, ``c_s² = 1/3``. BGK collision with ``ω = 1/τ_g``.
* **Reaction** ``Q = −kφ`` (first order, [T2]) with the second-order source treatment of
  Gruszczyński, Dzikowski & Łaniewski-Wołłk, arXiv:2107.03962v1 (2021) [S1]:
  the populations ``g̃`` are shifted (eq. 9); the collision is eq. (24),
  ``g̃* = (1 − ω)(g̃ − g^eq(φ̃, u)) + g^eq(φ̃ + Q, u)``, with the source moments shaped like the
  equilibrium's (``R = Q Γ(u)``, §2.4); ``φ̃ = Σ g̃`` and, for linear decay, ``φ = 2φ̃/(2 + k)``
  (Table 1); the populations start at ``g^eq(φ₀, u₀) − q/2`` (eq. 12), i.e. ``g^eq(φ₀(1 + k/2), u₀)``
  (derived). With ``k = 0`` everything reduces to the plain BGK scheme of [L4].
* **Dirichlet walls and inlets: anti-bounce-back** [L9 eq. (27), q = 1/2]:
  ``g_ī(x_b, t+1) = −g_i*(x_b, t) + 2 g_i^eq(x_w, u_w)``. The wall value enters as ``φ̃_w``, the
  shifted value that corresponds to ``φ_w`` (``φ̃ = φ − Q/2``, [S1 eq. (13)]; derived). At an
  inlet ``u_w`` is taken as 0 (chosen): only the even part ``t_i φ̃_w`` of the equilibrium is
  imposed, and the advective flux comes from the populations themselves; the A6/inlet tests check it.
* **Adiabatic / zero-flux walls: bounce-back** ``g_ī(x_b, t+1) = g_i*(x_b, t)`` (chosen; test A7
  checks that the total is conserved to round-off).
* **Outflow: zero-gradient copy** of the unknown population from the neighbour inside (chosen,
  PLAN.md §5).

Every boundary link's net inflow ``g_new − g_post`` is accumulated, so the scalar balance
``Σφ̃(t) − Σφ̃(0) = Σ inflow + Σ Q`` is checked exactly (to round-off) by the diagnostics.
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass, field
from typing import Literal

import numpy as np
from numpy.typing import NDArray

from .lattice import E5, OPP5, Q5, W5, Array, scalar_equilibrium
from .solver import Grid

EdgeKind = Literal["dirichlet", "outflow", "adiabatic"]
Index = tuple[NDArray[np.intp], NDArray[np.intp], NDArray[np.intp]]


@dataclass
class ScalarEdge:
    """An open edge condition on nodes of the domain boundary (non-periodic axis).

    ``kind`` is ``dirichlet`` (anti-bounce-back to ``value``), ``outflow`` (zero-gradient copy)
    or ``adiabatic`` (bounce-back). ``block`` labels the flux it reports.
    """

    index: Index
    kind: EdgeKind
    value: float = 0.0
    block: int = -1
    links: list[tuple[int, Index, Index]] = field(default_factory=list)  # (direction, nodes, inner neighbours)


class ScalarSolver:
    """D2Q5 BGK for one scalar on a ``Grid``, with walls, open edges and an optional first-order sink."""

    name = "numpy-d2q5"

    def __init__(
        self,
        grid: Grid,
        tau: float,
        *,
        solid: NDArray[np.bool_] | None = None,
        wall_value: Array | None = None,
        wall_block: NDArray[np.int64] | None = None,
        edges: Sequence[ScalarEdge] = (),
        periodic: tuple[bool, bool] = (True, True),
        decay: float = 0.0,
        phi0: Array | float = 0.0,
        u0: tuple[Array, Array] | None = None,
    ) -> None:
        if tau <= 0.5:
            raise ValueError(f"tau_g must exceed 1/2, got {tau}")
        if decay < 0:
            raise ValueError("the reaction rate k must be >= 0")
        self.grid = grid
        self.tau = tau
        self.omega = 1.0 / tau
        self.decay = decay
        shape = grid.shape
        self.solid = np.zeros(shape, dtype=bool) if solid is None else np.asarray(solid, dtype=bool).reshape(shape)
        self.fluid = ~self.solid
        wv = np.full(shape, np.nan) if wall_value is None else np.asarray(wall_value, dtype=np.float64).reshape(shape)
        wb = np.full(shape, -1, dtype=np.int64) if wall_block is None else np.asarray(wall_block, dtype=np.int64).reshape(shape)
        self.periodic = periodic
        # Wall links: fluid node x, direction i, x + c_i solid, not across a non-periodic edge.
        self.links: list[tuple[int, NDArray[np.bool_], Array, NDArray[np.bool_], NDArray[np.int64]]] = []
        nz, ny, nx = shape
        for i in range(1, Q5):
            cx, cy = int(E5[i, 0]), int(E5[i, 1])
            nb_solid = np.roll(self.solid, shift=(-cy, -cx), axis=(-2, -1))
            mask = self.fluid & nb_solid
            if not periodic[0] and cx != 0:
                mask[..., nx - 1 if cx > 0 else 0] = False
            if not periodic[1] and cy != 0:
                mask[..., ny - 1 if cy > 0 else 0, :] = False
            if not mask.any():
                continue
            val = np.roll(wv, shift=(-cy, -cx), axis=(-2, -1))[mask]
            blk = np.roll(wb, shift=(-cy, -cx), axis=(-2, -1))[mask]
            self.links.append((i, mask, val, np.isfinite(val), blk))
        self.edges = list(edges)
        for e in self.edges:
            k, j, ii = e.index
            for i in range(1, Q5):
                cx, cy = int(E5[i, 0]), int(E5[i, 1])
                # direction i arrives at x from x − c_i: unknown when that lies outside a non-periodic axis
                outside = np.zeros(len(ii), dtype=bool)
                if not periodic[0] and cx != 0:
                    outside |= (ii - cx < 0) | (ii - cx >= nx)
                if not periodic[1] and cy != 0:
                    outside |= (j - cy < 0) | (j - cy >= ny)
                if outside.any():
                    sel = (k[outside], j[outside], ii[outside])
                    inner = (k[outside], j[outside] + cy, ii[outside] + cx)
                    e.links.append((i, sel, inner))
        if u0 is None:
            ux = np.zeros(shape)
            uy = np.zeros(shape)
        else:
            ux = np.broadcast_to(np.asarray(u0[0], dtype=np.float64), shape).copy()
            uy = np.broadcast_to(np.asarray(u0[1], dtype=np.float64), shape).copy()
        phi = np.broadcast_to(np.asarray(phi0, dtype=np.float64), shape).copy()
        phi[self.solid] = 0.0
        # [S1 eq. (12)]: g̃(0) = g^eq(φ₀, u₀) − q(φ₀)/2 = g^eq(φ₀ (1 + k/2), u₀) for Q = −kφ.
        self.g = scalar_equilibrium(phi * (1.0 + 0.5 * decay), ux, uy)
        self.g[:, self.solid] = 0.0
        self.t = 0
        #: Net inflow through all boundary links, summed over every step so far.
        self.inflow_total = 0.0
        #: Total source ΣQ over the fluid nodes, summed over every step so far.
        self.source_total = 0.0
        #: Net inflow per block id over the last step (walls and edges).
        self.last_block_inflow: dict[int, float] = {}

    # -- state ---------------------------------------------------------------------------
    def shifted(self) -> Array:
        """``φ̃ = Σ g̃_i`` [S1 eq. (13)]."""
        g = self.g
        out: Array = g[0] + g[1] + g[2] + g[3] + g[4]
        return out

    def phi(self) -> Array:
        """The scalar ``φ = 2φ̃/(2 + k)`` [S1 Table 1, linear decay]; ``φ̃`` itself when k = 0."""
        s = self.shifted()
        if self.decay == 0.0:
            return s
        out: Array = 2.0 * s / (2.0 + self.decay)
        return out

    def total(self) -> float:
        """``Σ φ̃`` over the fluid nodes: the conserved quantity of the balance."""
        return float(self.shifted()[self.fluid].sum())

    # -- stepping ------------------------------------------------------------------------
    def collide(self, ux: Array, uy: Array) -> Array:
        """[S1 eq. (24)]: ``g̃* = (1 − ω)(g̃ − g^eq(φ̃, u)) + g^eq(φ̃ + Q, u)``, ``Q = −kφ``."""
        s = self.shifted()
        if self.decay == 0.0:
            post: Array = self.g - self.omega * (self.g - scalar_equilibrium(s, ux, uy))
            return post
        q = -self.decay * (2.0 * s / (2.0 + self.decay))
        self.source_total += float(q[self.fluid].sum())
        out: Array = (1.0 - self.omega) * (self.g - scalar_equilibrium(s, ux, uy)) + scalar_equilibrium(s + q, ux, uy)
        return out

    def finish_step(self, g_post: Array) -> None:
        g = np.empty_like(g_post)
        for i in range(Q5):
            g[i] = np.roll(g_post[i], shift=(int(E5[i, 1]), int(E5[i, 0])), axis=(-2, -1))
        shift_w = 1.0 + 0.5 * self.decay  # φ̃_w = φ_w (1 + k/2) [S1 eq. (13)], derived
        per_block: dict[int, float] = {}
        inflow = 0.0
        for i, mask, val, dirichlet, blk in self.links:
            o = int(OPP5[i])
            out_ = g_post[i][mask]
            new = out_.copy()  # bounce-back (adiabatic)
            if dirichlet.any():
                new[dirichlet] = -out_[dirichlet] + 2.0 * W5[i] * val[dirichlet] * shift_w  # [L9 eq. (27)], u_w = 0
            g[o][mask] = new
            net = new - out_
            inflow += float(net.sum())
            if (blk >= 0).any():
                for b, v in zip(*_group(blk, net), strict=True):
                    per_block[b] = per_block.get(b, 0.0) + v
        for e in self.edges:
            for i, sel, inner in e.links:
                o = int(OPP5[i])
                out_ = g_post[o][sel]
                if e.kind == "dirichlet":
                    new = -out_ + 2.0 * W5[o] * e.value * shift_w  # [L9 eq. (27)], u_w = 0 (chosen)
                elif e.kind == "outflow":
                    new = g[i][inner].copy()  # zero-gradient copy (chosen)
                else:
                    new = out_.copy()
                g[i][sel] = new
                net_ = float((new - out_).sum())
                inflow += net_
                if e.block >= 0:
                    per_block[e.block] = per_block.get(e.block, 0.0) + net_
        g[:, self.solid] = 0.0
        self.g = g
        self.inflow_total += inflow
        self.last_block_inflow = per_block
        self.t += 1

    def step(self, ux: Array, uy: Array, n: int = 1) -> None:
        """``n`` steps with a prescribed velocity (zero on solid nodes)."""
        for _ in range(n):
            self.finish_step(self.collide(ux, uy))


def _group(ids: NDArray[np.int64], values: Array) -> tuple[list[int], list[float]]:
    keys = sorted({int(v) for v in ids if v >= 0})
    return keys, [float(values[ids == b].sum()) for b in keys]
