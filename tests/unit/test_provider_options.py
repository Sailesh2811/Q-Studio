"""The recipe's provider options reach the hardware sampler (docs/middleware/ERROR_CONTROL.md).

S5 in ``observe`` records what it would pass; promoted, it sets ``provider_options``
on the run's conditions and the IBM sampler receives them. A fake IBM device stands
in for hardware (local mode: no network, no credentials).
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import pytest
from qiskit import QuantumCircuit

from qstudio_exec.base import ConditionSet

ROOT = Path(__file__).resolve().parents[2]
GHZ = json.loads((ROOT / "templates" / "workflows" / "ghz-state.qstudio.json").read_text())["graph"]
DD = {"dynamical_decoupling": {"enable": True, "sequence_type": "XX"}}


def test_unset_provider_options_keep_the_conditions_json() -> None:
    assert "provider_options" not in ConditionSet().to_json()
    assert ConditionSet(provider_options=DD).to_json()["provider_options"] == DD


def test_sampler_options_refuse_unknown_groups_and_leave_dd_off_dynamic_circuits() -> None:
    from qstudio_exec.ibm import IBMRuntime

    plain = QuantumCircuit(1, 1)
    plain.measure(0, 0)
    assert IBMRuntime.sampler_options(ConditionSet(), [plain]) == (None, [])
    assert IBMRuntime.sampler_options(ConditionSet(provider_options=DD), [plain]) == (DD, [])
    with pytest.raises(ValueError, match="resilience is not a Sampler option group"):
        IBMRuntime.sampler_options(ConditionSet(provider_options={"resilience": {}}), [plain])
    dynamic = QuantumCircuit(1, 1)
    dynamic.measure(0, 0)
    with dynamic.if_test((dynamic.clbits[0], 1)):
        dynamic.x(0)
    opts, notes = IBMRuntime.sampler_options(ConditionSet(provider_options=DD), [dynamic])
    assert opts == {"dynamical_decoupling": {"enable": False, "sequence_type": "XX"}}
    assert notes and "control flow" in notes[0]
    assert DD["dynamical_decoupling"]["enable"] is True  # the run's conditions are not changed


def test_the_hardware_sampler_receives_the_options(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("QSTUDIO_IBM_FAKE_BACKEND", "FakeManilaV2")
    from qiskit_ibm_runtime import executor_sampler

    from qstudio_exec.runner import RunConfig, run_graph

    seen: list[Any] = []
    real = executor_sampler.Sampler

    class Spy(real):  # type: ignore[misc, valid-type]
        def __init__(self, *a: Any, **k: Any) -> None:
            seen.append(k.get("options"))
            super().__init__(*a, **k)

    monkeypatch.setattr(executor_sampler, "Sampler", Spy)
    run_graph(GHZ, RunConfig(backends=["ibm_runtime"], conditions={"ibm_runtime": {"shots": 128}}))
    run_graph(GHZ, RunConfig(backends=["ibm_runtime"], conditions={"ibm_runtime": {"shots": 128, "provider_options": DD}}))
    assert seen == [None, DD]


class _Policy:
    def __init__(self, mode: str) -> None:
        self._mode = mode

    def mode(self, stage_id: str) -> str:
        return self._mode


def _s5(mode: str, conditions: dict[str, Any]) -> tuple[Any, Any]:
    from qstudio_api.run_stages import SuppressStage
    from qstudio_exec.runner import RunConfig
    from qstudio_middleware.stage import RunContext

    config = RunConfig(backends=["ibm_runtime"], conditions=conditions)
    ctx = RunContext(kind="checked", org_id="o", hardware=True, values={"ir": None, "config": config})
    return SuppressStage().run(ctx, _Policy(mode)), config


@pytest.fixture
def fake_device(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("QSTUDIO_IBM_FAKE_BACKEND", "FakeManilaV2")


def test_recipe_asks_for_dd_on_hardware_only(fake_device: None) -> None:
    from qstudio_api.control_host import provider_options, recipe

    assert provider_options("ibm_runtime") == DD
    assert provider_options("aer_calibrated") == {} and provider_options("aer_shots") == {}
    dd = next(t for t in recipe("ibm_runtime")["techniques"] if t["technique"] == "dynamical_decoupling")
    assert "passed to the hardware sampler" in dd["happens"]


def test_s5_in_observe_records_and_passes_nothing(fake_device: None) -> None:
    request = {"ibm_runtime": {"shots": 100}}
    result, config = _s5("observe", request)
    item = next(i for i in result.items if i["check"] == "provider_options")
    assert item["provider_options"] == DD and "nothing is passed" in item["message"]
    assert config.conditions == {"ibm_runtime": {"shots": 100}}


@pytest.mark.parametrize("mode", ["warn", "enforce"])
def test_s5_promoted_sets_the_options_on_a_copy(fake_device: None, mode: str) -> None:
    request = {"ibm_runtime": {"shots": 100}}
    result, config = _s5(mode, request)
    assert config.conditions == {"ibm_runtime": {"shots": 100, "provider_options": DD}}
    assert request == {"ibm_runtime": {"shots": 100}}  # the request itself is unchanged
    assert any(i["check"] == "provider_options" and i["message"].startswith("Passed") for i in result.items)


def test_s5_keeps_the_users_own_options(fake_device: None) -> None:
    own = {"twirling": {"enable_gates": True}}
    result, config = _s5("enforce", {"ibm_runtime": {"provider_options": own}})
    assert config.conditions["ibm_runtime"]["provider_options"] == own
    assert any(i["check"] == "provider_options" and i["provider_options"] == own for i in result.items)


def test_calibrated_expectations_measure_only_the_observables_qubits() -> None:
    """A device-wide compile (127 qubits) measured on every qubit made the simulator hold the whole device."""
    import time
    from types import SimpleNamespace

    from qstudio_compile import CompileOptions, compile_circuit
    from qstudio_exec.aer import AerCalibrated
    from qstudio_exec.estimation import basis_circuit

    qc = QuantumCircuit(3)
    qc.x(0)
    qc.x(1)
    rotated = basis_circuit(qc, "IZX", support_only=True)
    assert [rotated.find_bit(i.qubits[0]).index for i in rotated.data if i.operation.name == "measure"] == [0, 1]
    assert len(basis_circuit(qc, "IZX").cregs[0]) == 3

    backend = AerCalibrated()
    bell = QuantumCircuit(2)
    bell.h(0)
    bell.cx(0, 1)
    native = compile_circuit(bell, backend.compile_options(backend.requirements())).circuit
    assert native.num_qubits > 100  # widened to the whole device
    t0 = time.time()
    zz, xx = backend.expectation(SimpleNamespace(native=native), ["ZZ", "XX"], {}, backend.requirements())
    assert zz > 0.8 and xx > 0.8
    assert time.time() - t0 < 60
