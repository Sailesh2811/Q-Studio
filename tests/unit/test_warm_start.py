"""Phase 2.1 M6: VQE and QAOA take optional starting parameters (``initial_params``), a warm start that can be
taken from a simulator run. Without it nothing changes; a wrong length is refused, not padded or guessed."""

from __future__ import annotations

import json
from typing import Any

import pytest

from qstudio_exec import RunConfig, run_graph


def _vqe(params: dict[str, Any]) -> dict[str, Any]:
    g = json.loads(open("templates/workflows/vqe-h2.qstudio.json").read())["graph"]
    g["nodes"][0]["params"].update(params)
    return g


def _energy(out: dict[str, Any]) -> dict[str, Any]:
    return next(r["value"] for r in out["results"] if r["port"] == "energy")


def test_a_warm_start_from_converged_parameters_needs_few_evaluations() -> None:
    cfg = RunConfig(backends=["menos"], conditions={"menos": {"seed": 7}})
    cold = run_graph(_vqe({"max_iters": 200}), cfg)
    params = next(r["value"] for r in cold["results"] if r["port"] == "params")["values"]
    warm = run_graph(_vqe({"max_iters": 200, "initial_params": params}), cfg)
    e_cold, e_warm = _energy(cold), _energy(warm)
    # Measured on MENOS (seed 7): 62 evaluations warm against 132 cold. COBYLA re-explores its initial trust region
    # even from the optimum, so the saving is about half, not more.
    assert e_warm["evaluations"] < e_cold["evaluations"] * 0.6
    assert e_warm["value"] == pytest.approx(e_cold["value"], abs=1e-4)


def test_a_wrong_length_is_refused() -> None:
    with pytest.raises(Exception, match="initial_params has 2 values; the ansatz has 6 parameters"):
        run_graph(_vqe({"initial_params": [0.1, 0.2]}), RunConfig(backends=["menos"]))
