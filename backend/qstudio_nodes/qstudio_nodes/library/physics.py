"""Physics nodes (Phase 2.0): classical nodes wrapping ``qstudio_physics``.

``lbm_flow`` runs the D2Q9 lattice Boltzmann flow solver on a scenario record (M1);
``lbm_thermal_flow`` adds a D2Q5 temperature with Boussinesq two-way coupling and
``lbm_species`` a D2Q5 species with a first-order sink, one-way coupled (M2). The
guards run at build time (``validate_params``, when the scenario is a parameter) and
again before the solver allocates anything; a refusal names its reason and a fix.
Outputs stay small: metrics, diagnostics and a field summary (no arrays) cross the
stage boundary. M3: ``field_metrics`` runs a benchmark case (on three grids for an
uncertainty) and ``benchmark_compare`` checks its metrics against a published table.
M4: the solvers store frames and their final fields through the runner's field store
and return a ``field_ref`` (``format: ref``); ``field_metrics`` reads one from its
``fields`` input instead of running a case.
"""

from __future__ import annotations

from collections.abc import Callable
from typing import Any

from qstudio_physics import PhysicsError, load_limits, parse_flow, parse_species, parse_thermal, run_flow, run_species, run_thermal_flow
from qstudio_physics.cases import parse_case_within, run_case, run_case_stored
from qstudio_physics.limits import Limits, for_plan
from qstudio_physics.cases import scenario as case_scenario
from qstudio_physics.frames import is_field_ref, read_final, read_manifest, unstored_ref
from qstudio_physics.metrics import check_requests, from_fields
from qstudio_physics.references import REFERENCES, compare
from qstudio_physics.verification import ORDER_BAND

from ..base import ClassicalContext, NodeImpl


def _limits(ctx: ClassicalContext | None = None) -> Limits:
    """The server caps, narrowed by the run's plan perks when the runner passes them (PLAN.md §18)."""
    perks = ctx.sim_limits if ctx is not None else None
    return for_plan(load_limits(), perks, str(perks.get("plan") or "") or None) if perks else load_limits()


class LbmFlow(NodeImpl):
    """2D laminar flow on a scenario: metrics, diagnostics and a field summary."""

    node_id = "lbm_flow"
    _parse: Callable[..., Any] = staticmethod(parse_flow)
    _run: Callable[..., dict[str, Any]] = staticmethod(run_flow)

    def validate_params(self, params: dict[str, Any]) -> list[str]:
        scenario = params.get("scenario")
        if scenario is None:
            return []
        try:
            self._parse(scenario, limits=load_limits())
        except PhysicsError as exc:
            return [str(exc)]
        return []

    def missing_inputs(self, params: dict[str, Any], connected: set[str]) -> list[str]:
        if "scenario" in connected or params.get("scenario") is not None:
            return []
        return [f"{self.node_id} needs a scenario: connect one to its 'scenario' input or set the 'scenario' parameter (a scenario template, e.g. from the Multiphysics templates)"]

    def run_classical(self, ctx: ClassicalContext) -> dict[str, Any]:
        scenario = ctx.inputs.get("scenario")
        if scenario is None:
            scenario = ctx.params.get("scenario")
        if scenario is None:
            raise ValueError(f"{self.node_id} needs a scenario: connect one to its 'scenario' input or set the 'scenario' parameter")
        if ctx.field_store is None:
            out = self._run(scenario, limits=_limits(ctx))
            out["field_ref"] = unstored_ref("no field store: this node ran outside a runner")
            return out
        return self._run(scenario, limits=_limits(ctx), store=ctx.field_store, on_frame=ctx.on_frame)


class LbmThermalFlow(LbmFlow):
    """2D natural convection (flow + temperature, Boussinesq): Nusselt numbers, diagnostics, field summary."""

    node_id = "lbm_thermal_flow"
    _parse = staticmethod(parse_thermal)
    _run = staticmethod(run_thermal_flow)


class LbmSpecies(LbmFlow):
    """2D flow carrying one reacting species (one-way): species flows, conversion, diagnostics, field summary."""

    node_id = "lbm_species"
    _parse = staticmethod(parse_species)
    _run = staticmethod(run_species)


# -- M3: metrics and benchmark comparison -------------------------------------------------------


class FieldMetrics(NodeImpl):
    """Metrics of a solver's stored fields, or benchmark metrics of a parametric case (P1–P3).

    **Fields path (M4):** with a solver's ``field_ref`` on the ``fields`` input, the node reads the
    stored final fields (nothing is re-run) and returns per-field statistics over the fluid cells,
    plus the ``probes`` and ``lines`` asked for (``qstudio_physics.metrics``).

    **Case path (M3):** otherwise it runs the case itself: at ``n`` only (``estimate: none``), or at
    ``n``, ``n/2`` and ``n/4`` (``estimate: gci-3grid``), which gives every metric a ``value ± U``
    (PLAN.md §8). The benchmark metrics need the solver's own state, so this path stays. Inside a runner it
    stores the frames and final fields of the run at ``n`` (the finest grid; the coarser grids of the study are
    not stored) as a solver node does, and ``field_ref`` names them, so the case can be watched. A ``placement``
    input (a pick of ``placement_rank``) sets ``case.active_sites`` of a heater-placement case.
    """

    node_id = "field_metrics"

    def validate_params(self, params: dict[str, Any]) -> list[str]:
        try:
            check_requests(params.get("probes"), params.get("lines"))
        except PhysicsError as exc:
            return [str(exc)]
        case = params.get("case")
        if case is None:
            return []
        try:
            c = parse_case_within(case, load_limits())
            if c.kind == "heater_placement" and not c.active_sites:
                return []  # no heater: not simulated (cases._no_heater)
            for n in c.grids():
                rec = case_scenario(c.at(n))
                {"lid_driven_cavity": parse_flow, "heated_cavity": parse_thermal, "channel_reaction": parse_species, "heater_placement": parse_thermal, "lid_driven_cavity_3d": parse_flow, "heated_cavity_3d": parse_thermal}[c.kind](rec, limits=load_limits())
        except PhysicsError as exc:
            return [str(exc)]
        return []

    def missing_inputs(self, params: dict[str, Any], connected: set[str]) -> list[str]:
        if connected & {"fields", "case"} or params.get("case") is not None:
            return []
        return ["field_metrics needs a case (the 'case' input or parameter) or a solver's stored fields (connect its field_ref output to 'fields')"]

    def run_classical(self, ctx: ClassicalContext) -> dict[str, Any]:
        ref = ctx.inputs.get("fields")
        if ref is not None:
            if not is_field_ref(ref):
                raise ValueError("field_metrics: the 'fields' input takes a solver's field_ref output (qstudio.field-ref/v1)")
            if not ref.get("stored"):
                raise ValueError(f"field_metrics: the connected fields were not stored ({ref.get('reason')}); run the solver in a workflow run")
            if ctx.field_store is None:
                raise ValueError("field_metrics: stored fields can only be read inside a runner (no field store)")
            try:
                manifest = read_manifest(ctx.field_store, ref)
                final = read_final(ctx.field_store, manifest)
            except KeyError as exc:
                raise ValueError(f"field_metrics: the stored fields are gone ({exc}); run the solver again with the stage cache off") from exc
            metrics = from_fields(final, manifest, manifest_sha256=ref["manifest_sha256"], probes=ctx.params.get("probes"), lines=ctx.params.get("lines"))
            # Nothing was simulated here: no field_ref (the connected solver's names the frames).
            return {"metrics": metrics}
        case = ctx.inputs.get("case")
        if case is None:
            case = ctx.params.get("case")
        if case is None:
            raise ValueError("field_metrics needs a case (the 'case' input or parameter) or a solver's stored fields (connect its field_ref output to 'fields')")
        pick = ctx.inputs.get("placement")
        if pick is not None:
            case, why = _with_placement(case, pick)
            if why is not None:  # e.g. QAOA sampled no feasible placement: nothing to simulate, said so
                return {"metrics": {"kind": "qstudio.case-skipped/v1", "simulated": False, "reason": why}, "field_ref": unstored_ref(why)}
        if ctx.field_store is None:
            return {"metrics": run_case(case, limits=_limits(ctx)), "field_ref": unstored_ref("no field store: this node ran outside a runner")}
        metrics, ref = run_case_stored(case, limits=_limits(ctx), store=ctx.field_store, on_frame=ctx.on_frame)
        return {"metrics": metrics, "field_ref": ref if ref is not None else unstored_ref("nothing was simulated: no heater is switched on (θ = 0 everywhere)")}


def _with_placement(case: Any, pick: Any) -> tuple[Any, str | None]:
    """The case with ``active_sites`` from a placement pick (``placement_rank``'s best, qaoa_pick or brute_force_pick),
    or the reason the pick has no sites."""
    if not isinstance(case, dict) or case.get("case") != "heater_placement":
        raise ValueError("field_metrics: the 'placement' input sets the heater sites of a heater_placement case; this case is not one")
    if not isinstance(pick, dict):
        raise ValueError(f"field_metrics: the 'placement' input takes a pick of placement_rank (a record with sites), got {type(pick).__name__}")
    sites = pick.get("sites")
    if sites is None:
        return case, f"the {pick.get('label') or 'connected'} placement has no sites: {pick.get('reason') or 'none was given'}"
    return {**case, "active_sites": sites}, None


class BenchmarkCompare(NodeImpl):
    """Compare case metrics with a published reference table (the tolerance policy of PROBLEMS.md)."""

    node_id = "benchmark_compare"

    def validate_params(self, params: dict[str, Any]) -> list[str]:
        ref = params.get("reference")
        if ref is not None and ref not in REFERENCES:
            return [f"benchmark_compare: unknown reference {ref!r}; use one of {', '.join(REFERENCES)}"]
        band = params.get("order_band")
        if band is not None and not (isinstance(band, list) and len(band) == 2 and all(isinstance(v, int | float) and not isinstance(v, bool) for v in band) and band[0] < band[1]):
            return ["benchmark_compare: order_band must be [low, high] with low < high"]
        return []

    def run_classical(self, ctx: ClassicalContext) -> dict[str, Any]:
        metrics = ctx.inputs.get("metrics")
        if not isinstance(metrics, dict):
            raise ValueError("benchmark_compare needs the metrics record of field_metrics on its 'metrics' input")
        ref = ctx.params.get("reference")
        if ref is None:
            raise ValueError(f"benchmark_compare needs a 'reference' parameter: one of {', '.join(REFERENCES)}")
        band = ctx.params.get("order_band")
        # Default: the band frozen by the M3 studies (qstudio_physics.verification, VERIFICATION.md).
        return {"comparison": compare(metrics, ref, order_band=tuple(band) if band else ORDER_BAND)}
