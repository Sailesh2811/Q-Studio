"""Aer availability (libgomp preload hook) and deterministic circuits through the studio path."""

from __future__ import annotations

import ctypes
import os
import subprocess
import sys
from typing import Any
from unittest import mock

import pytest

import qstudio_gomp_preload as hook
from qstudio_exec import RunConfig, run_graph


def block(ops: list[dict[str, Any]], n: int) -> dict[str, Any]:
    return {
        "nodes": [{"id": "blk", "type": "circuit_block", "params": {"num_qubits": n, "ops": ops}}, {"id": "m", "type": "measure"}],
        "edges": [{"source": "blk", "sourcePort": "out", "target": "m", "targetPort": "in"}],
    }


def test_hook_loaded_at_startup() -> None:
    out = subprocess.run([sys.executable, "-c", "import sys;print('qstudio_gomp_preload' in sys.modules)"], capture_output=True, text=True, check=True)
    assert out.stdout.strip() == "True"


def test_tunable_is_active_in_this_process() -> None:
    # glibc reads tunables from the environment the process started with.
    start_env = open("/proc/self/environ", "rb").read().decode(errors="replace")
    assert f"{hook.TUNABLE}=" in start_env
    # ...and children do not inherit it unless they set it themselves.
    assert hook.TUNABLE not in os.environ.get("GLIBC_TUNABLES", "")


def test_non_python_children_do_not_inherit_the_tunable() -> None:
    out = subprocess.run(["sh", "-c", "echo ${GLIBC_TUNABLES:-unset}"], capture_output=True, text=True, check=True)
    assert out.stdout.strip() == "unset"


def test_reexec_sets_tunable_once(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("GLIBC_TUNABLES", raising=False)
    monkeypatch.delenv("QSTUDIO_NO_TLS_REEXEC", raising=False)
    monkeypatch.delenv(hook.MARK, raising=False)
    with mock.patch.object(os, "execv") as execv:
        assert hook._reexec_with_tunable()
    (exe, argv), _ = execv.call_args
    assert exe == sys.executable and argv[0] == sys.executable
    assert os.environ["GLIBC_TUNABLES"] == f"{hook.TUNABLE}={hook.TLS_BYTES}"
    # In the re-executed process: no second exec, environment restored.
    with mock.patch.object(os, "execv") as again:
        assert hook._reexec_with_tunable()
    again.assert_not_called()
    assert "GLIBC_TUNABLES" not in os.environ and hook.MARK not in os.environ




@pytest.mark.parametrize("platform", ["darwin", "win32"])
def test_hook_is_linux_only(platform: str, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("GLIBC_TUNABLES", raising=False)
    monkeypatch.setattr(sys, "platform", platform)
    with mock.patch.object(os, "execv") as execv, mock.patch.object(ctypes, "CDLL") as cdll:
        hook._main()
    execv.assert_not_called()
    cdll.assert_not_called()




@pytest.mark.slow
@pytest.mark.parametrize("backend", ["aer_statevector", "aer_shots"])
def test_x_gate_is_deterministic(backend: str) -> None:
    run = run_graph(block([{"op": "x", "q": [0]}], 2), RunConfig(backends=[backend], conditions={backend: {"shots": 1000}}))
    assert run["results"][0]["value"] == {"01": 1000}


@pytest.mark.slow
@pytest.mark.parametrize("backend", ["aer_statevector", "aer_shots"])
def test_hadamard_is_balanced(backend: str) -> None:
    run = run_graph(block([{"op": "h", "q": [0]}], 1), RunConfig(backends=[backend], conditions={backend: {"shots": 4000, "seed": 7}}))
    counts = run["results"][0]["value"]
    assert set(counts) == {"0", "1"} and abs(counts["0"] - 2000) < 4 * 32  # 4σ, σ = sqrt(4000)/2


@pytest.mark.slow
def test_block_internal_measurement_reports_counts() -> None:
    g = {"nodes": [{"id": "b", "type": "circuit_block", "params": {"num_qubits": 1, "ops": [{"op": "x", "q": [0]}, {"op": "measure", "q": [0], "c": "c"}]}}], "edges": []}
    run = run_graph(g, RunConfig(backends=["aer_shots"], conditions={"aer_shots": {"shots": 100}}))
    assert run["results"] == [{"stage": "s0", "node": "b", "port": "counts", "kind": "Counts", "value": {"1": 100}}]


@pytest.mark.slow
def test_noise_setting_actually_degrades_results() -> None:
    """Regression: noise used to be a no-op because circuits were compiled into
    gates (mcx/u2/p) the noise model has no errors on."""
    import json

    from conftest import GRAPHS

    graph = json.loads((GRAPHS / "custom_oracle_grover.json").read_text())

    def p_marked(backend: str, noise: str | None) -> float:
        cond: dict[str, Any] = {"shots": 8192, "seed": 5}
        if noise:
            cond["noise"] = noise
        run = run_graph(graph, RunConfig(backends=[backend], conditions={backend: cond}))
        counts = next(r["value"] for r in run["results"] if r["node"] == "m")
        assert max(counts, key=counts.get) == "1011"  # still the peak
        return counts["1011"] / sum(counts.values())

    clean = p_marked("aer_shots", None)
    noisy = p_marked("aer_shots", "depolarizing")
    assert clean > 0.9 and noisy < clean - 0.2
    assert abs(noisy - p_marked("aer_noisy", None)) < 0.05  # same model either way
    assert abs(noisy - p_marked("aer_statevector", "depolarizing")) < 0.06
