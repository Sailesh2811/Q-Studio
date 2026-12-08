"""Fourier-family nodes: QFT and inverse QFT."""

from __future__ import annotations

from ..base import ExpandContext, NodeImpl
from ..fragment import Fragment
from .primitives import qft


class QFT(NodeImpl):
    inverse = False

    def expand(self, ctx: ExpandContext) -> Fragment:
        n = ctx.widths.get("in") or int(ctx.params["n"])
        return qft(n, inverse=self.inverse, swaps=bool(ctx.params.get("swaps", True)))


class IQFT(QFT):
    inverse = True
