"""Variational loops (Phase 1.6 M3): one worker, transpile once, live iterations, pause/resume/cancel, caps."""

from __future__ import annotations

import json
from typing import Any

import numpy as np
import pytest

from conftest import ROOT
from qstudio_api.jobs import LocalJobs
from qstudio_api.objects import LocalObjectStore
from qstudio_api.runs import RunService, worker_kind
from qstudio_api.store import SqliteStore
from qstudio_build import get_build_factory
from qstudio_exec import RunConfig, run_graph
from qstudio_nodes.library.optimizers import METHODS, optimize

H2 = json.loads((ROOT / "templates/workflows/vqe-h2.qstudio.json").read_text())["graph"]
#: Exact ground-state energy of this H₂ Hamiltonian (diagonalised below).
H2_TERMS = H2["nodes"][0]["params"]["hamiltonian"]


def h2(**params: Any) -> dict[str, Any]:
    g = json.loads(json.dumps(H2))
    g["nodes"][0]["params"].update(params)
    return g


def exact_ground() -> float:
    from qiskit.quantum_info import SparsePauliOp

    op = SparsePauliOp.from_list([(label, coeff) for coeff, label in H2_TERMS])
    return float(np.linalg.eigvalsh(op.to_matrix()).min())


class PausingJobs(LocalJobs):
    """In-process jobs that pause (or cancel) a loop at its ``at``-th iteration.

    The loop asks ``paused()`` once per iteration, so the request lands on an
    exact iteration however fast the loop runs (iteration *events* are throttled).
    """

    def __init__(self, at: int, action: str = "pause") -> None:
        super().__init__(workers=1)
        self.at, self.action, self.armed, self.asked = at, action, True, 0

    def paused(self, run_id: str) -> bool:
        self.asked += 1
        if self.armed and self.asked >= self.at:
            self.armed = False
            (self.pause if self.action == "pause" else self.cancel)(run_id)
        return super().paused(run_id)


def service(tmp_path: Any, jobs: LocalJobs) -> RunService:
    tmp_path.mkdir(parents=True, exist_ok=True)
    runs = RunService(SqliteStore(str(tmp_path / "runs.db")), jobs, LocalObjectStore(str(tmp_path / "objects")))
    return runs


def energy(rec: dict[str, Any]) -> dict[str, Any]:
    return rec["result"]["stages"][0]["outputs"]["vqe.energy"]


def test_vqe_h2_reaches_the_ground_state_on_menos_in_one_stage() -> None:
    events: list[dict[str, Any]] = []
    res = run_graph(h2(max_iters=200), RunConfig(backends=["menos"]), emit=events.append)
    out = res["stages"][0]["outputs"]["vqe.energy"]
    assert out["value"] == pytest.approx(exact_ground(), abs=1e-3)
    its = [e for e in events if e["type"] == "iteration"]
    assert its[0]["i"] == 1 and its[-1]["final"] and its[-1]["i"] == out["iterations"]
    assert all(a["i"] <= b["i"] for a, b in zip(its, its[1:], strict=False))
    assert {"value", "best", "param_norm", "elapsed_ms", "max_iters"} <= set(its[0])


def test_the_ansatz_is_compiled_once_per_loop(monkeypatch: pytest.MonkeyPatch) -> None:
    import qstudio_exec.runner as runner

    calls = {"n": 0}
    real = runner.lower_assembled

    def counting(*a: Any, **k: Any) -> Any:
        calls["n"] += 1
        return real(*a, **k)

    monkeypatch.setattr(runner, "lower_assembled", counting)
    res = run_graph(h2(max_iters=40), RunConfig(backends=["menos"]))
    assert res["stages"][0]["outputs"]["vqe.energy"]["evaluations"] >= 40
    assert calls["n"] == 1  # 40+ evaluations, one transpile: every iteration only binds


@pytest.mark.parametrize("method", METHODS)
def test_every_optimizer_finds_the_h2_ground_state(method: str) -> None:
    extra = {"learning_rate": 0.2} if method == "adam" else {}
    # SPSA is stochastic (two probes per step): it gets more steps and a looser bound.
    iters, tol = (600, 5e-2) if method == "spsa" else (200, 2e-2)
    res = run_graph(h2(optimizer=method, max_iters=iters, **extra), RunConfig(backends=["menos"]))
    assert energy({"result": res})["value"] == pytest.approx(exact_ground(), abs=tol), method


def test_pause_then_resume_continues_exactly(tmp_path: Any) -> None:
    graph = h2(optimizer="spsa", max_iters=60)
    ir = get_build_factory().build(graph)
    # Uninterrupted reference.
    ref = service(tmp_path / "a", LocalJobs(workers=1))
    ref_rec = ref.wait(ref.start(ir, RunConfig(backends=["menos"]), graph=graph, use_cache=False))
    # Paused at iteration 20, then resumed.
    runs = service(tmp_path / "b", PausingJobs(at=20))
    run_id = runs.start(ir, RunConfig(backends=["menos"]), graph=graph, use_cache=False)
    paused = runs.wait(run_id)
    assert paused["status"] == "paused" and paused["checkpoint"]["s0"]["it"] == 20
    assert any(e["type"] == "paused" for e in paused["events"])
    assert runs.resume(run_id) == "queued"
    done = runs.wait(run_id)
    assert done["status"] == "succeeded" and done["checkpoint"] is None
    first_after = next(e for e in done["events"] if e["type"] == "iteration" and e["i"] > 20)
    assert first_after["i"] == 21  # continued, not restarted
    # SPSA resumes exactly: same parameters and value as the run that never stopped.
    assert energy(done)["iterations"] == energy(ref_rec)["iterations"] == 60
    assert energy(done)["value"] == pytest.approx(energy(ref_rec)["value"], abs=1e-12)
    assert done["result"]["stages"][0]["outputs"]["vqe.params"]["values"] == pytest.approx(ref_rec["result"]["stages"][0]["outputs"]["vqe.params"]["values"], abs=1e-12)


def test_a_cancelled_loop_keeps_its_checkpoint_and_can_resume(tmp_path: Any) -> None:
    graph = h2(optimizer="adam", max_iters=40, learning_rate=0.2)
    runs = service(tmp_path, PausingJobs(at=12, action="cancel"))
    run_id = runs.start(get_build_factory().build(graph), RunConfig(backends=["menos"]), graph=graph, use_cache=False)
    cancelled = runs.wait(run_id)
    assert cancelled["status"] == "cancelled" and cancelled["checkpoint"]["s0"]["it"] >= 12
    runs.resume(run_id)
    done = runs.wait(run_id)
    assert done["status"] == "succeeded" and energy(done)["iterations"] == 40


def test_cobyla_restarts_from_the_best_point_and_says_so(tmp_path: Any) -> None:
    graph = h2(optimizer="cobyla", max_iters=80)
    runs = service(tmp_path, PausingJobs(at=15))
    run_id = runs.start(get_build_factory().build(graph), RunConfig(backends=["menos"]), graph=graph, use_cache=False)
    runs.wait(run_id)
    runs.resume(run_id)
    done = runs.wait(run_id)
    assert done["status"] == "succeeded" and energy(done)["restarted_from_checkpoint"] is True
    assert len(energy(done)["history"]) == energy(done)["iterations"] > 15  # history kept across the restart


def test_resume_needs_a_checkpoint(tmp_path: Any) -> None:
    graph = h2(max_iters=5)
    runs = service(tmp_path, LocalJobs(workers=1))
    run_id = runs.start(get_build_factory().build(graph), RunConfig(backends=["menos"]), graph=graph, use_cache=False)
    runs.wait(run_id)
    from qstudio_exec import RunError

    with pytest.raises(RunError, match="no checkpoint"):
        runs.resume(run_id)


def test_time_and_battery_caps_stop_the_loop_with_the_reason() -> None:
    # SPSA never stops early on its own, so only a cap can end these loops.
    res = run_graph(h2(optimizer="spsa", max_iters=5000, time_cap_s=0.3), RunConfig(backends=["menos"]))
    assert energy({"result": res})["stopped"] == "time_cap"
    cfg = RunConfig(backends=["menos"], sim_battery_rate=1.0)  # 1 battery per second: the cap bites fast
    res = run_graph(h2(optimizer="spsa", max_iters=5000, battery_cap=0.2), cfg)
    out = energy({"result": res})
    assert out["stopped"] == "battery_cap" and out["iterations"] < 5000


def test_loops_go_to_their_own_worker_pool() -> None:
    factory = get_build_factory()
    assert worker_kind(RunConfig(backends=["menos"]), factory.build(h2())) == "loop"
    grover = json.loads((ROOT / "tests/fixtures/graphs/grover_builtin.json").read_text())
    assert worker_kind(RunConfig(backends=["menos"]), factory.build(grover)) == "sim"


def test_a_checkpointed_optimizer_is_deterministic() -> None:
    f = lambda x: float(np.sum((x - 0.3) ** 2))  # noqa: E731
    a = optimize(f, np.zeros(3), method="spsa", maxiter=50, seed=3)
    b = optimize(f, np.zeros(3), method="spsa", maxiter=50, seed=3)
    assert a.x == b.x and a.history == b.history


def test_hardware_loops_run_in_one_session_and_transpile_once(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("QSTUDIO_IBM_FAKE_BACKEND", "FakeManilaV2")
    import qiskit

    import qstudio_exec.ibm as ibm

    transpiles = {"n": 0}
    real = ibm.compile_circuit

    def counting(*a: Any, **k: Any) -> Any:
        transpiles["n"] += 1
        return real(*a, **k)

    sessions = {"n": 0}
    real_session = ibm.IBMRuntime.loop_session

    def counted_session(self: Any) -> Any:
        sessions["n"] += 1
        return real_session(self)

    monkeypatch.setattr(ibm, "compile_circuit", counting)
    monkeypatch.setattr(ibm.IBMRuntime, "loop_session", counted_session)
    res = run_graph(h2(max_iters=6), RunConfig(backends=["ibm_runtime"], conditions={"ibm_runtime": {"shots": 256}}))
    out = energy({"result": res})
    assert out["iterations"] == 6 and sessions["n"] == 1
    # One transpile per measurement basis (II is skipped), however many iterations ran.
    assert transpiles["n"] <= 4, transpiles
    assert qiskit.__version__ == "2.5.2"
