"""The solver version: it enters every cache key, so changing the numerics must change it."""

from __future__ import annotations

from typing import Final

#: Bump on any change that can alter a computed field.
SOLVER_VERSION: Final = "qstudio-physics/lbm-d2q9-d2q5/0.4.0"

#: The 3D solvers (D3Q19 flow, D3Q7 scalar; ``solver3d.py``). A separate string, so adding 3D changes no 2D
#: cache key or scenario hash (the 2D numerics are untouched; ``tests/unit/test_physics_3d.py``).
SOLVER_VERSION_3D: Final = "qstudio-physics/lbm-d3q19-d3q7/0.1.0"
