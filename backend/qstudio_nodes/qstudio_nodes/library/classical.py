"""The reference classical node (Phase 1.6): bitstrings → integers, under the classical contract."""

from __future__ import annotations

from typing import Any

import numpy as np

from ..base import ClassicalContext, NodeImpl


class BitstringToInt(NodeImpl):
    """Decode a Counts distribution into integers (most likely first) and their probabilities."""

    def run_classical(self, ctx: ClassicalContext) -> dict[str, Any]:
        counts = ctx.inputs.get("counts")
        if not isinstance(counts, dict) or not counts:
            raise ValueError("bitstring_to_int needs measured counts on its 'counts' input")
        signed = bool(ctx.params.get("signed", False))
        total = sum(int(c) for c in counts.values())
        ranked = sorted(counts.items(), key=lambda kv: (-int(kv[1]), kv[0]))

        def decode(bits: str) -> int:
            b = bits.replace(" ", "")
            v = int(b, 2)
            return v - (1 << len(b)) if signed and b[0] == "1" else v

        integers = np.array([decode(b) for b, _ in ranked], dtype=np.int64)
        probabilities = np.array([int(c) / total for _, c in ranked], dtype=np.float64)
        return {"values": {"most_likely": int(integers[0]), "integers": integers, "probabilities": probabilities}}
