"""The categories an extension is filed under in the Extensions marketplace.

The list is fixed here (one place); the *counts* shown next to each are computed from the extensions the
catalog really holds (``catalog.facets``), never stored.
"""

from __future__ import annotations

CATEGORIES: tuple[str, ...] = (
    "Quantum Computing",
    "Quantum Development",
    "Compiler Engineering",
    "Performance Engineering",
    "Debugging Tools",
    "Quantum Simulation",
    "Quantum Architecture",
    "Quantum Security",
    "Programming Languages",
    "AI Development Tools",
    "Testing Tools",
    "Developer Utilities",
)


def unknown(categories: list[str]) -> list[str]:
    """Categories not in the fixed list (a manifest naming one is reported, not refused)."""
    return [c for c in categories if c not in CATEGORIES]
