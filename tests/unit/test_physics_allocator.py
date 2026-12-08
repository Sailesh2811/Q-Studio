"""Phase 2.0 M9: the sim worker's glibc heap settings (qstudio_physics.allocator)."""

from __future__ import annotations

import subprocess
import sys

import pytest

from qstudio_physics import allocator


def test_tune_allocator_is_idempotent_and_reports_a_bool() -> None:
    first = allocator.tune_allocator()
    assert isinstance(first, bool)
    assert allocator.tune_allocator() is first


@pytest.mark.skipif(not sys.platform.startswith("linux"), reason="glibc only")
def test_tune_allocator_applies_on_glibc_and_keeps_the_solver_exact() -> None:
    # A fresh process: the settings are process-wide. The solver's result must not depend on them.
    code = (
        "import hashlib,sys,platform\n"
        "from qstudio_physics.allocator import tune_allocator\n"
        "ok = tune_allocator() if sys.argv[1] == '1' else None\n"
        "from qstudio_physics.solver import FlowSolver, Grid\n"
        "from qstudio_physics.collision import make_collision\n"
        "import numpy as np\n"
        "u = (np.full((1, 16, 16), 0.01), np.zeros((1, 16, 16)))\n"
        "s = FlowSolver(Grid(16, 16, 1), make_collision('regularized', 0.8), u0=u)\n"
        "s.step(50)\n"
        "print(ok, platform.libc_ver()[0], hashlib.sha256(s.f.tobytes()).hexdigest())\n"
    )
    tuned = subprocess.run([sys.executable, "-c", code, "1"], capture_output=True, text=True, check=True).stdout.split()
    plain = subprocess.run([sys.executable, "-c", code, "0"], capture_output=True, text=True, check=True).stdout.split()
    if tuned[1] == "glibc":
        assert tuned[0] == "True"
    assert tuned[2] == plain[2]
