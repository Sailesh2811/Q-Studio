"""The ``lbm_flow`` classical node (Phase 2.0 M1): end to end through the runner, under the classical contract."""

from __future__ import annotations

import json
from typing import Any

import pytest

from physicskit import cavity_scenario, channel_scenario, species_channel_scenario, thermal_cavity_scenario
from qstudio import Graph
from qstudio.nodes import CLASSES
from qstudio_build.types import BuildError
from qstudio_exec import RunError
from qstudio_nodes import ClassicalContext, default_registry
from qstudio_physics import load_limits, run_flow, run_species, run_thermal_flow
from qstudio_physics.errors import GuardRefused

LbmFlow = CLASSES["lbm_flow"]
LbmThermalFlow = CLASSES["lbm_thermal_flow"]
LbmSpecies = CLASSES["lbm_species"]


def _run(scenario: dict[str, Any]) -> dict[str, Any]:
    g = Graph("flow")
    g.add(LbmFlow(scenario=scenario), "flow")
    stage: dict[str, Any] = g.run(backend="menos")["stages"][-1]
    return stage


def test_lbm_flow_runs_end_to_end_with_small_outputs() -> None:
    stage = _run(channel_scenario())
    assert stage["engine"] == "classical" and stage["contract"]["deterministic"] is True
    metrics = stage["outputs"]["flow.metrics"]
    assert metrics["reynolds"] == {"value": pytest.approx(10.0), "unit": None}
    assert metrics["max_speed"]["unit"] == "m/s" and metrics["max_speed"]["value"] > 0
    assert "uncertainty" not in json.dumps(metrics)  # declared method "none": not estimated in M1
    diag = stage["outputs"]["flow.diagnostics"]
    assert diag["steps"] == 400 and diag["nan_detected"] is False
    assert {g["name"] for g in diag["guards"]} >= {"mach", "tau_margin", "stability_re_n", "grid_cells", "steps"}
    assert {r["symbol"] for r in diag["mapping"]["rows"]} >= {"dx", "dt", "tau", "Ma"}
    fields = stage["outputs"]["flow.fields"]
    assert fields["kind"] == "qstudio.field-summary/v1" and fields["artifact_id"] is None
    assert set(fields["fields"]) == {"ux", "uy", "speed", "rho", "p_gauge"}
    assert len(fields["sha256"]) == 64 and fields["solver"]["collision"] == "regularized"
    # Nothing large crosses the boundary (1 MB): the three records are a few kB.
    assert stage["boundary"]["diagnostics"]["bytes"] < 50_000
    assert sum(part["bytes"] for part in stage["boundary"].values()) < 100_000


def test_the_same_scenario_gives_identical_fields() -> None:
    a = run_flow(channel_scenario(), limits=load_limits())
    b = run_flow(channel_scenario(), limits=load_limits())
    assert a["fields"]["sha256"] == b["fields"]["sha256"]
    assert a == b  # no wall time or other run-to-run noise in the outputs


def test_a_closed_cavity_with_a_moving_lid_conserves_mass() -> None:
    out = run_flow(cavity_scenario(16), limits=load_limits())
    diag = out["diagnostics"]
    # Measured 1.1e-5 after 300 steps: the Zou–He lid is not exactly mass-conserving (bounce-back alone is: test_physics_flow).
    assert diag["mass_residual"] < 1e-4 and diag["mass_flux_in"] == pytest.approx(0, abs=1e-12)
    assert out["metrics"]["max_speed"]["value"] == pytest.approx(1.0, rel=0.05)  # the lid speed, 1 m/s


def test_a_guard_refusal_fails_the_build_with_reason_and_fix() -> None:
    impl = default_registry().get("lbm_flow")
    msgs = impl.validate_params({"scenario": channel_scenario(u_lattice=0.25)})
    assert msgs and "mach" in msgs[0] and "Fix:" in msgs[0]
    assert impl.validate_params({}) == []
    g = Graph("flow")
    g.add(LbmFlow(scenario=channel_scenario(u_lattice=0.25)), "flow")
    with pytest.raises(BuildError, match="lbm_flow: mach: Ma = 0.433"):
        g.run(backend="menos")


def test_the_scenario_input_wins_over_the_parameter() -> None:
    impl = default_registry().get("lbm_flow")
    out = impl.run_classical(ClassicalContext(node_id="f", params={"scenario": channel_scenario(u_lattice=0.25)}, inputs={"scenario": channel_scenario()}))
    assert set(out) == {"metrics", "diagnostics", "fields", "field_ref"}
    # Outside a runner there is no field store: the reference says so instead of naming files.
    assert out["field_ref"] == {"kind": "qstudio.field-ref/v1", "stored": False, "reason": "no field store: this node ran outside a runner"}
    with pytest.raises(GuardRefused):
        impl.run_classical(ClassicalContext(node_id="f", params={"scenario": channel_scenario(u_lattice=0.25)}, inputs={}))
    with pytest.raises(ValueError, match="needs a scenario"):
        impl.run_classical(ClassicalContext(node_id="f", params={}, inputs={}))


def test_an_undeclared_uncertainty_on_metrics_fails_the_run(monkeypatch: pytest.MonkeyPatch) -> None:
    """The metrics port declares method 'none': a value that carries an estimate breaks the contract."""
    impl = default_registry().get("lbm_flow")
    real = type(impl).run_classical

    def with_estimate(self: Any, ctx: ClassicalContext) -> dict[str, Any]:
        out: dict[str, Any] = real(self, ctx)
        out["metrics"]["max_speed"]["uncertainty"] = {"u": 0.1, "method": "gci-2grid", "grids": [16, 32]}
        return out

    monkeypatch.setattr(type(impl), "run_classical", with_estimate)
    with pytest.raises(RunError, match="classical contract: .*method 'none'"):
        _run(channel_scenario())


# -- M2: lbm_thermal_flow and lbm_species ------------------------------------------------------


def _run_node(cls: Any, scenario: dict[str, Any], name: str) -> dict[str, Any]:
    g = Graph(name)
    g.add(cls(scenario=scenario), name)
    stage: dict[str, Any] = g.run(backend="menos")["stages"][-1]
    return stage


def test_lbm_thermal_flow_runs_end_to_end_with_small_outputs() -> None:
    stage = _run_node(LbmThermalFlow, thermal_cavity_scenario(), "heat")
    assert stage["engine"] == "classical" and stage["contract"]["deterministic"] is True
    metrics = stage["outputs"]["heat.metrics"]
    nus = {n["type"]: n for n in metrics["nusselt"]}
    assert set(nus) == {"heater", "cooler"} and nus["heater"]["faces"] == 16
    assert nus["heater"]["value"] > 0 > nus["cooler"]["value"]  # heat enters at the heater and leaves at the cooler
    assert metrics["rayleigh"]["value"] == pytest.approx(1000) and metrics["physical_time"] is None  # no viscosity given
    diag = stage["outputs"]["heat.diagnostics"]
    assert diag["scalar"]["name"] == "T" and diag["scalar"]["balance_residual"] < 1e-12
    assert {g["name"] for g in diag["guards"]} >= {"stability_ra_n", "tau_g_margin", "rayleigh_supported", "mach"}
    assert {r["symbol"] for r in diag["mapping"]["rows"]} >= {"Ra", "Pr", "tau", "tau_g", "g_beta_dT_lat"}
    fields = stage["outputs"]["heat.fields"]
    assert fields["fields"]["T"]["unit"] == "K" and 293.1 < fields["fields"]["T"]["min"] <= fields["fields"]["T"]["max"] < 303.2
    assert fields["solver"]["module"] == "thermal_flow" and len(fields["sha256"]) == 64
    assert sum(part["bytes"] for part in stage["boundary"].values()) < 100_000


def test_lbm_species_runs_end_to_end_and_balances_the_species() -> None:
    stage = _run_node(LbmSpecies, species_channel_scenario(), "mix")
    metrics = stage["outputs"]["mix.metrics"]
    assert metrics["damkohler"]["value"] == pytest.approx(0.5) and metrics["schmidt"]["value"] == pytest.approx(1.0)
    assert metrics["peclet"]["value"] == pytest.approx(10.0)  # Re · Sc
    flows = {f["block"]: f for f in metrics["species_flows"]}
    assert flows[2]["net_inflow"]["value"] > 0  # the reactant half of the inlet
    diag = stage["outputs"]["mix.diagnostics"]
    assert diag["scalar"]["name"] == "c" and diag["scalar"]["balance_residual"] < 1e-12 and diag["scalar"]["source"] < 0
    assert {g["name"] for g in diag["guards"]} >= {"cell_peclet", "reaction_rate", "tau_g_margin", "stability_re_n"}
    assert stage["outputs"]["mix.fields"]["fields"]["c"]["unit"] == "mol/m**3"


def test_the_m2_nodes_are_deterministic() -> None:
    assert run_thermal_flow(thermal_cavity_scenario(), limits=load_limits()) == run_thermal_flow(thermal_cavity_scenario(), limits=load_limits())
    assert run_species(species_channel_scenario(), limits=load_limits()) == run_species(species_channel_scenario(), limits=load_limits())


def test_m2_guard_refusals_fail_the_build() -> None:
    reg = default_registry()
    msgs = reg.get("lbm_thermal_flow").validate_params({"scenario": thermal_cavity_scenario(Ra=1e7)})
    assert msgs and "rayleigh_supported" in msgs[0] and "Fix:" in msgs[0]
    msgs = reg.get("lbm_species").validate_params({"scenario": species_channel_scenario(Da=400.0)})
    assert msgs and "reaction_rate" in msgs[0]
    g = Graph("heat")
    g.add(LbmThermalFlow(scenario=thermal_cavity_scenario(Ra=1e7)), "heat")
    with pytest.raises(BuildError, match="lbm_thermal_flow: rayleigh_supported"):
        g.run(backend="menos")
    with pytest.raises(ValueError, match="lbm_species needs a scenario"):
        reg.get("lbm_species").run_classical(ClassicalContext(node_id="s", params={}, inputs={}))


# -- M3: field_metrics and benchmark_compare ------------------------------------------------------

FieldMetrics = CLASSES["field_metrics"]
BenchmarkCompare = CLASSES["benchmark_compare"]


def test_field_metrics_with_three_grids_carries_gci_uncertainties_through_the_contract() -> None:
    """The smallest legal three-grid study (32, 16, 8), short runs: the metrics port declares gci-3grid, so the
    runner checks every estimate against the contract."""
    g = Graph("p2")
    g.add(FieldMetrics(case={"case": "heated_cavity", "n": 32, "Ra": 1000, "estimate": "gci-3grid", "max_steps": 3000}), "metrics")
    stage: dict[str, Any] = g.run(backend="menos")["stages"][-1]
    m = stage["outputs"]["metrics.metrics"]
    assert stage["contract"]["deterministic"] is True and m["case"]["estimate"] == "gci-3grid"
    assert [r["n"] for r in m["grids"]] == [32, 16, 8]
    assert [r["mapping"]["inputs"]["U_b_lat"] for r in m["grids"]] == [0.025, 0.05, 0.1]  # diffusive scaling
    assert set(m["metrics"]) >= {"Nu_bar", "Nu_0", "u_max", "w_max"}
    est = [v["uncertainty"] for v in m["metrics"].values() if "uncertainty" in v]
    assert est and all(u["method"] == "gci-3grid" and u["grids"] == [32, 16, 8] for u in est)
    assert sum(part["bytes"] for part in stage["boundary"].values()) < 100_000


def test_benchmark_compare_reads_the_metrics_and_names_its_reference() -> None:
    g = Graph("p1")
    fm = g.add(FieldMetrics(case={"case": "lid_driven_cavity", "n": 16, "Re": 100, "max_steps": 2000}), "metrics")
    bc = g.add(BenchmarkCompare(reference="marchi2009"), "compare")
    g.connect(fm.metrics, bc.metrics)
    out = {k: v for s in g.run(backend="menos")["stages"] for k, v in (s.get("outputs") or {}).items()}
    c = out["compare.comparison"]
    assert c["reference"]["source"] == "B3" and c["compared"] == 39
    # One grid: no estimate, so nothing can pass and the status says why.
    assert c["verification_status"] == "experimental" and c["passed"] == 0
    assert all("no grid-convergence estimate" in r for r in c["reasons"])


def test_m3_node_parameters_are_validated_at_build_time() -> None:
    reg = default_registry()
    assert "multiple of" in reg.get("field_metrics").validate_params({"case": {"case": "lid_driven_cavity", "n": 30, "Re": 100}})[0]
    assert "mach" in reg.get("field_metrics").validate_params({"case": {"case": "lid_driven_cavity", "n": 32, "Re": 100, "u_lattice": 0.25}})[0]
    assert "unknown reference" in reg.get("benchmark_compare").validate_params({"reference": "ghia1982"})[0]
    assert reg.get("benchmark_compare").validate_params({"reference": "marchi2009", "order_band": [2.5, 1.5]})
    with pytest.raises(ValueError, match="needs a case"):
        reg.get("field_metrics").run_classical(ClassicalContext(node_id="m", params={}, inputs={}))


@pytest.mark.parametrize("node", ["lbm_flow", "lbm_thermal_flow", "lbm_species"])
def test_a_solver_without_a_scenario_fails_the_build_not_the_run(node: str) -> None:
    """fix/template-frames: a bare solver passed the Build Factory and failed only when it ran. The parameter or a
    connected input satisfies it (validate_params sees only params, so the build asks ``missing_inputs``)."""
    impl = default_registry().get(node)
    assert impl.missing_inputs({}, set()) and "needs a scenario" in impl.missing_inputs({}, set())[0]
    assert impl.missing_inputs({}, {"scenario"}) == [] and impl.missing_inputs({"scenario": channel_scenario()}, set()) == []
    g = Graph("bare")
    g.add(CLASSES[node](), "sim")
    with pytest.raises(BuildError, match=f"{node} needs a scenario"):
        g.run(backend="menos")


def test_field_metrics_without_a_case_or_fields_fails_the_build() -> None:
    impl = default_registry().get("field_metrics")
    assert impl.missing_inputs({}, set()) and impl.missing_inputs({}, {"fields"}) == [] and impl.missing_inputs({}, {"case"}) == []
    g = Graph("bare")
    g.add(CLASSES["field_metrics"](), "m")
    with pytest.raises(BuildError, match="field_metrics needs a case"):
        g.run(backend="menos")
