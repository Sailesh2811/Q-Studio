"""Run a scenario end to end and summarise it for a stage boundary.

The outputs are small by design (the boundary limit is 1 MB): metrics, diagnostics and a
**field summary** — per-field statistics plus the SHA-256 of the raw final fields. With a field
store (M4), the run also records frames and its final fields (``frames.py``) and returns a
**field reference** (``field_ref``) naming the stored files; arrays never cross the boundary.
"""

from __future__ import annotations

import hashlib
from collections.abc import Callable
from typing import Any

import numpy as np

from .coupling import CoupledSolver
from .diagnostics import Diagnostics, speed
from .errors import Diverged
from .frames import FieldInfo, FieldStore, FrameRecorder, FrameSettings, unstored_ref
from .lattice import CS2, Array
from .limits import Limits
from .scenario import FlowScenario, ThermalScenario, parse_flow, parse_species, parse_thermal
from .solver import FlowSolver
from .version import SOLVER_VERSION, SOLVER_VERSION_3D

FIELD_SUMMARY_KIND = "qstudio.field-summary/v1"
#: ``on_frame(frames_kept, step, t_physical)``: told after each frame is recorded (the runner's ``frame`` events).
OnFrame = Callable[[int, int, float | None], None]
_STORED = "stored: the field_ref output names the frames and final fields in the artifact store"
_NOT_STORED = "not stored: this run had no field store; these are statistics of the final fields"


def fields_sha256(fields: dict[str, Array]) -> str:
    """SHA-256 over the named float64 fields in name order (their raw little-endian bytes)."""
    h = hashlib.sha256()
    for name in sorted(fields):
        h.update(name.encode())
        h.update(np.ascontiguousarray(fields[name], dtype="<f8").tobytes())
    return h.hexdigest()


def _stats(values: Array, unit: str | None) -> dict[str, Any]:
    return {"unit": unit, "min": float(values.min()), "max": float(values.max()), "mean": float(values.mean()), "std": float(values.std())}


def _f(a: Any, nz: int) -> Any:
    """A recorded field: the single layer ``(ny, nx)`` in 2D, the whole ``(nz, ny, nx)`` volume in 3D."""
    return a[0] if nz == 1 else a


def _speed_of(solver: Any) -> Array:
    """|u| on every node: two components in 2D, three in 3D."""
    if hasattr(solver, "macroscopic3"):
        _, u = solver.macroscopic3()
        out: Array = np.sqrt(u[0] * u[0] + u[1] * u[1] + u[2] * u[2])
        return out
    _, ux, uy = solver.macroscopic()
    return speed(ux, uy)


def field_summary(scn: FlowScenario, solver: FlowSolver, stored: bool = False) -> dict[str, Any]:
    f = solver.fields()
    if scn.nz > 1:
        return _field_summary_3d(scn, solver, f, stored)
    fluid = solver.fluid
    scale = scn.mapping.velocity_to_physical(1.0)
    ux, uy = f["ux"][fluid] * scale, f["uy"][fluid] * scale
    return {
        "kind": FIELD_SUMMARY_KIND,
        "artifact_id": None,
        "storage": _STORED if stored else _NOT_STORED,
        "grid": {"nx": scn.nx, "ny": scn.ny, "nz": scn.nz, "dx": {"value": scn.mapping.dx, "unit": "m"}, "fluid_cells": int(fluid.sum())},
        "dtype": "float64",
        "step": solver.t,
        "time": {"value": solver.t * scn.mapping.dt, "unit": "s"},
        "fields": {
            "ux": _stats(ux, "m/s"),
            "uy": _stats(uy, "m/s"),
            "speed": _stats(np.sqrt(ux * ux + uy * uy), "m/s"),
            "rho": _stats(f["rho"][fluid], "lattice"),
            # p = c_s² ρ [L1]; the gauge pressure relative to the outlet's reference density.
            "p_gauge": _stats(CS2 * (f["rho"][fluid] - 1.0), "lattice"),
        },
        "sha256": fields_sha256(f),
        "solver": {"name": solver.name, "version": SOLVER_VERSION, "collision": scn.collision, "equilibrium": "d2q9i" if scn.incompressible else "d2q9"},
        "scenario_sha256": scn.sha256,
    }


def _field_summary_3d(scn: FlowScenario, solver: Any, f: dict[str, Array], stored: bool) -> dict[str, Any]:
    fluid = solver.fluid
    scale = scn.mapping.velocity_to_physical(1.0)
    u = [f[c][fluid] * scale for c in ("ux", "uy", "uz")]
    return {
        "kind": FIELD_SUMMARY_KIND,
        "artifact_id": None,
        "storage": _STORED if stored else _NOT_STORED,
        "grid": {"nx": scn.nx, "ny": scn.ny, "nz": scn.nz, "dx": {"value": scn.mapping.dx, "unit": "m"}, "fluid_cells": int(fluid.sum())},
        "dtype": "float64",
        "step": solver.t,
        "time": {"value": solver.t * scn.mapping.dt, "unit": "s"},
        "fields": {
            "ux": _stats(u[0], "m/s"),
            "uy": _stats(u[1], "m/s"),
            "uz": _stats(u[2], "m/s"),
            "speed": _stats(np.sqrt(u[0] * u[0] + u[1] * u[1] + u[2] * u[2]), "m/s"),
            "rho": _stats(f["rho"][fluid], "lattice"),
            "p_gauge": _stats(CS2 * (f["rho"][fluid] - 1.0), "lattice"),
        },
        "sha256": fields_sha256(f),
        "solver": {"name": solver.name, "version": SOLVER_VERSION_3D, "collision": scn.collision, "equilibrium": "d3q19"},
        "scenario_sha256": scn.sha256,
    }


# -- frames (M4) ----------------------------------------------------------------------------------


def _velocity_infos(unit: str, nz: int = 1) -> list[FieldInfo]:
    if nz > 1:
        return [FieldInfo("ux", unit, "velocity, x component"), FieldInfo("uy", unit, "velocity, y component"), FieldInfo("uz", unit, "velocity, z component"), FieldInfo("rho", "lattice", "lattice density (p = c_s² ρ [L11])")]
    return [FieldInfo("ux", unit, "velocity, x component"), FieldInfo("uy", unit, "velocity, y component"), FieldInfo("rho", "lattice", "lattice density (p = c_s² ρ [L1])")]


def _velocity_values(solver: Any, vscale: float, nz: int) -> dict[str, Array]:
    if nz > 1:
        rho, u = solver.macroscopic3()
        return {"ux": u[0] * vscale, "uy": u[1] * vscale, "uz": u[2] * vscale, "rho": rho}
    rho, ux, uy = solver.macroscopic()
    return {"ux": ux[0] * vscale, "uy": uy[0] * vscale, "rho": rho[0]}


def flow_frame_fields(scn: FlowScenario, solver: FlowSolver) -> tuple[list[FieldInfo], Callable[[], dict[str, Array]]]:
    """The recorded fields of a flow run, in physical units, as ``(ny, nx)`` float64 arrays."""
    scale = scn.mapping.velocity_to_physical(1.0)
    nz = scn.nz

    def extract() -> dict[str, Array]:
        return _velocity_values(solver, scale, nz)

    return _velocity_infos("m/s", nz), extract


def coupled_frame_fields(scn: ThermalScenario | FlowScenario, cs: CoupledSolver) -> tuple[list[FieldInfo], Callable[[], dict[str, Array]]]:
    """Flow plus the scalar: T in K or the dimensionless θ (thermal), c in mol/m³ (species).

    Units are only what the scenario gave: a thermal run without a physical viscosity reports
    velocities as ``u L/κ`` (unit ``kappa/L``), and one without physical temperatures (theta
    blocks, no T_ref and ΔT) reports ``theta`` with no unit, never kelvin."""
    if isinstance(scn, ThermalScenario):
        dt = scn.mapping.dt
        tm = scn.mapping
        vscale, vunit = (tm.dx / dt, "m/s") if dt is not None else (tm.l_lattice / tm.kappa_lattice, "kappa/L")
        scalar_info, to_scalar = thermal_scalar(scn)
        nz = scn.nz
        infos = [*_velocity_infos(vunit, nz), scalar_info]

        def extract() -> dict[str, Array]:
            return {**_velocity_values(cs.flow, vscale, nz), scalar_info.name: to_scalar(_f(cs.scalar.phi(), nz))}

        return infos, extract
    vs = scn.mapping.velocity_to_physical(1.0)
    c_ref = scn.c_ref
    infos = [*_velocity_infos("m/s"), FieldInfo("c", "mol/m**3", "species concentration")]

    def extract_species() -> dict[str, Array]:
        rho, ux, uy = cs.flow.macroscopic()
        return {"ux": ux[0] * vs, "uy": uy[0] * vs, "rho": rho[0], "c": cs.scalar.phi()[0] * c_ref}

    return infos, extract_species


def thermal_scalar(scn: ThermalScenario) -> tuple[FieldInfo, Callable[[Array], Array]]:
    """The stored temperature field: ``T`` in K (physical temperatures given) or ``theta`` (dimensionless)."""
    if scn.physical:
        return FieldInfo("T", "K", "temperature, T = T_ref + θ ΔT"), scn.temperature
    return FieldInfo("theta", None, "dimensionless temperature θ = (T − T_ref)/ΔT (no physical temperatures given)"), lambda phi: phi


def _recorder(scn: FlowScenario | ThermalScenario, limits: Limits, fluid: Any, infos: list[FieldInfo], dt: float | None, on_frame: OnFrame | None) -> FrameRecorder:
    target = limits.default_frames if scn.frames is None else scn.frames
    if scn.nz > 1:
        from .guards import frames_3d

        target = frames_3d(scn.frames, scn.nx * scn.ny * scn.nz, limits)
    settings = FrameSettings(
        target=target,
        every=limits.frame_every if scn.frame_every is None else scn.frame_every,
        raw_every=limits.raw_every,
    )
    return FrameRecorder(nx=scn.nx, ny=scn.ny, fields=infos, settings=settings, dt_physical=dt, fluid=_f(fluid, scn.nz), on_frame=on_frame, nz=scn.nz)


def _record(
    solver: Any,
    scn: FlowScenario | ThermalScenario,
    rec: FrameRecorder | None,
    extract: Callable[[], dict[str, Array]],
    report: Any,
    *,
    store: FieldStore | None = None,
    solid: Any = None,
    solver_info: dict[str, Any] | None = None,
) -> Diagnostics:
    """Run with frames: step 0, every interval, the last step. On NaN/Inf the frames written before the stop are
    stored (with ``store``) and named on the error's ``partial_outputs``; on any other failure they are dropped."""
    hook = None
    if rec is not None:
        rec.capture(solver.t, extract())

        def hook(t: int) -> None:
            if rec.wants(t):
                rec.capture(t, extract())

    try:
        diag: Diagnostics = solver.run(scn.max_steps, check_every=scn.check_every, steady_tolerance=scn.steady_tolerance, on_step=hook)
        if rec is not None:
            rec.capture_last(solver.t, extract())
        return diag
    except Diverged as exc:
        exc.report["guards"] = [g.to_json() for g in scn.guards]
        exc.report["mapping"] = report.to_json()
        if rec is not None:
            if store is None:
                rec.close()
            else:
                exc.partial_outputs = {"field_ref": _store_diverged(rec, scn, exc, solid, solver_info or {}, store)}
                exc.report["frames"] = exc.partial_outputs["field_ref"].get("frames", 0)
        raise
    except BaseException:
        if rec is not None:
            rec.close()
        raise


def _store_diverged(rec: FrameRecorder, scn: FlowScenario | ThermalScenario, exc: Diverged, solid: Any, solver_info: dict[str, Any], store: FieldStore) -> dict[str, Any]:
    """Store the frames kept before a NaN/Inf stop; the field reference, or an unstored one saying why not."""
    diverged = {"step": int(exc.step), "field": str(exc.field), "cell": [int(c) for c in exc.cell], "message": str(exc)}
    try:
        stored = rec.finish_diverged(solid=_f(solid, scn.nz), meta={"dx": scn.mapping.dx, "module": scn.module, "solver": solver_info, "scenario_sha256": scn.sha256}, diverged=diverged)
        if stored is None:
            return {**unstored_ref("the run diverged before any finite frame was kept"), "diverged": diverged}
        return stored.store(store)
    except Exception as err:  # never hide the divergence behind a storage error
        rec.close()
        return {**unstored_ref(f"the frames before the divergence were not stored: {err}"), "diverged": diverged}


def _store(rec: FrameRecorder, scn: FlowScenario | ThermalScenario, extract: Callable[[], dict[str, Array]], step: int, solid: Any, converged: bool, solver_info: dict[str, Any], store: FieldStore) -> dict[str, Any]:
    stored = rec.finish(final=extract(), final_step=step, solid=_f(solid, scn.nz), converged=converged, meta={"dx": scn.mapping.dx, "module": scn.module, "solver": solver_info, "scenario_sha256": scn.sha256})
    return stored.store(store)


def run_flow(record: Any, *, limits: Limits, store: FieldStore | None = None, on_frame: OnFrame | None = None) -> dict[str, Any]:
    """Validate (guards first), run and summarise; raises the typed errors of ``errors.py``.

    With ``store``, frames and the final fields are stored and ``field_ref`` names them."""
    scn = parse_flow(record, limits=limits)
    solver = scn.solver()
    infos, extract = flow_frame_fields(scn, solver)
    rec = _recorder(scn, limits, solver.fluid, infos, scn.mapping.dt, on_frame) if store is not None else None
    info = {"name": solver.name, "version": SOLVER_VERSION, "collision": scn.collision, "equilibrium": "d2q9i" if scn.incompressible else "d2q9"}
    if scn.nz > 1:
        info = {"name": solver.name, "version": SOLVER_VERSION_3D, "collision": scn.collision, "equilibrium": "d3q19"}
    diag = _record(solver, scn, rec, extract, scn.mapping, store=store, solid=solver.solid, solver_info=info)
    out = summarise(scn, solver, diag, stored=store is not None)
    if rec is not None and store is not None:
        out["field_ref"] = _store(rec, scn, extract, solver.t, solver.solid, diag.converged, info, store)
    return out


def summarise(scn: FlowScenario, solver: FlowSolver, diag: Diagnostics, stored: bool = False) -> dict[str, Any]:
    """The three node outputs. Wall time and MLUPS are left out: they would make the outputs non-deterministic."""
    peak = float(_speed_of(solver)[solver.fluid].max(initial=0.0))
    m = scn.mapping
    metrics = {
        "max_speed": {"value": m.velocity_to_physical(peak), "unit": "m/s"},
        "max_mach": {"value": diag.max_mach, "unit": None},
        "reynolds": {"value": m.reynolds, "unit": None},
        "physical_time": {"value": solver.t * m.dt, "unit": "s"},
        "steps": {"value": solver.t, "unit": None},
    }
    diagnostics = {
        **diag.to_json(timing=False),
        "verification": {"stable": True, "conserved": diag.mass_residual < 1e-10 if not solver.boundaries else None, "converged": diag.converged},
        "guards": [g.to_json() for g in scn.guards],
        "mapping": m.to_json(),
    }
    return {"metrics": metrics, "diagnostics": diagnostics, "fields": field_summary(scn, solver, stored)}


# -- M2: thermal flow and species ------------------------------------------------------------


def _block_links(cs: CoupledSolver) -> dict[int, int]:
    """Number of boundary links (cell faces) of each Dirichlet or open block."""
    counts: dict[int, int] = {}
    for _, _, _, _, blk in cs.scalar.links:
        for b in blk[blk >= 0]:
            counts[int(b)] = counts.get(int(b), 0) + 1
    for e in cs.scalar.edges:
        if e.block >= 0:
            counts[e.block] = counts.get(e.block, 0) + sum(len(sel[0]) for _, sel, _ in e.links)
    return counts


def run_thermal_flow(record: Any, *, limits: Limits, store: FieldStore | None = None, on_frame: OnFrame | None = None) -> dict[str, Any]:
    """Validate (guards first), run and summarise a ``thermal_flow`` scenario (frames as ``run_flow``)."""
    scn = parse_thermal(record, limits=limits)
    cs = scn.coupled()
    infos, extract = coupled_frame_fields(scn, cs)
    rec = _recorder(scn, limits, cs.flow.fluid, infos, scn.mapping.dt, on_frame) if store is not None else None
    diag = _record(cs, scn, rec, extract, scn.mapping, store=store, solid=cs.flow.solid, solver_info=_coupled_info(scn, cs))
    m = scn.mapping
    fluid = cs.flow.fluid
    sp = _speed_of(cs.flow)[fluid]
    to_kappa = m.l_lattice / m.kappa_lattice  # u L / κ, the velocity unit of [B2]
    sd = diag.scalar
    assert sd is not None
    links = _block_links(cs)
    nusselt = []
    for b, flux in sorted(sd.block_inflow.items()):
        blk = scn.blocks[b]
        # Nu = q L / (κ ΔT) averaged over the block's faces (θ spans 0…1, so ΔT = 1); derived from [B2]'s Q = uθ − ∂θ/∂x.
        nu = flux / m.kappa_lattice * m.l_lattice / links[b]
        value = {"theta": blk.value} if blk.dimensionless else {"temperature": {"value": blk.value, "unit": "K"}}
        nusselt.append({"block": b, "type": blk.type, **value, "faces": links[b], "value": nu, "unit": None})
    dt = m.dt
    metrics: dict[str, Any] = {
        "nusselt": nusselt,
        "max_speed": {"value": float(sp.max(initial=0.0)) * to_kappa, "unit": "kappa/L"},
        "max_speed_si": {"value": float(sp.max(initial=0.0)) * m.dx / dt, "unit": "m/s"} if dt is not None else None,
        "max_mach": {"value": diag.max_mach, "unit": None},
        "rayleigh": {"value": m.rayleigh, "unit": None},
        "prandtl": {"value": m.prandtl, "unit": None},
        "fourier_time": {"value": cs.t * m.kappa_lattice / m.l_lattice**2, "unit": None},
        "physical_time": {"value": cs.t * dt, "unit": "s"} if dt is not None else None,
        "steps": {"value": cs.t, "unit": None},
    }
    scalar_info, to_scalar = thermal_scalar(scn)
    temp = to_scalar(cs.scalar.phi()[fluid])
    fields = _coupled_summary(scn, cs, {scalar_info.name: _stats(temp, scalar_info.unit), "speed": _stats(sp * to_kappa, "kappa/L"), "rho": _stats(cs.flow.fields()["rho"][fluid], "lattice")}, store is not None)
    diagnostics = {
        **diag.to_json(timing=False),
        "verification": {"stable": True, "conserved": sd.balance_residual < 1e-10, "converged": diag.converged},
        "guards": [g.to_json() for g in scn.guards],
        "mapping": m.to_json(),
    }
    out = {"metrics": metrics, "diagnostics": diagnostics, "fields": fields}
    if rec is not None and store is not None:
        out["field_ref"] = _store(rec, scn, extract, cs.t, cs.flow.solid, diag.converged, fields["solver"], store)
    return out


def run_species(record: Any, *, limits: Limits, store: FieldStore | None = None, on_frame: OnFrame | None = None) -> dict[str, Any]:
    """Validate (guards first), run and summarise a ``species`` scenario (frames as ``run_flow``)."""
    scn = parse_species(record, limits=limits)
    cs = scn.coupled()
    sp_map = scn.species
    assert sp_map is not None
    infos, extract = coupled_frame_fields(scn, cs)
    rec = _recorder(scn, limits, cs.flow.fluid, infos, scn.mapping.dt, on_frame) if store is not None else None
    diag = _record(cs, scn, rec, extract, sp_map, store=store, solid=cs.flow.solid, solver_info=_coupled_info(scn, cs))
    m = scn.mapping
    sd = diag.scalar
    assert sd is not None
    fluid = cs.flow.fluid
    _, ux, uy = cs.flow.macroscopic()
    # Species flow through each block per unit time (mol/s per metre of depth): lattice flux × c_ref δx² / δt.
    to_si_flux = scn.c_ref * m.dx * m.dx / m.dt
    flows = []
    inflow = outflow = 0.0
    for b, flux in sorted(sd.block_inflow.items()):
        blk = scn.blocks[b]
        flows.append({"block": b, "type": blk.type, "net_inflow": {"value": flux * to_si_flux, "unit": "mol/(s*m)"}})
        if blk.type in ("inlet", "emitter"):
            inflow += flux
        elif blk.type == "outlet":
            outflow += -flux
    metrics: dict[str, Any] = {
        "species_flows": flows,
        # X = 1 − ṅ_out/ṅ_in (PROBLEMS.md P3, derived from [T2]'s molar-flow conversion), from the exact boundary fluxes.
        "conversion": {"value": 1.0 - outflow / inflow, "unit": None} if inflow > 0 and diag.converged else None,
        "reaction_rate_total": {"value": -sd.source / max(diag.steps, 1) * to_si_flux if diag.steps else 0.0, "unit": "mol/(s*m)"},
        "max_speed": {"value": m.velocity_to_physical(float(speed(ux, uy)[fluid].max(initial=0.0))), "unit": "m/s"},
        "max_mach": {"value": diag.max_mach, "unit": None},
        "reynolds": {"value": m.reynolds, "unit": None},
        "schmidt": {"value": sp_map.schmidt, "unit": None},
        "peclet": {"value": sp_map.peclet, "unit": None},
        "damkohler": {"value": sp_map.damkohler, "unit": None},
        "physical_time": {"value": cs.t * m.dt, "unit": "s"},
        "steps": {"value": cs.t, "unit": None},
    }
    scale = m.velocity_to_physical(1.0)
    conc = cs.scalar.phi()[fluid] * scn.c_ref
    fields = _coupled_summary(scn, cs, {"c": _stats(conc, "mol/m**3"), "ux": _stats(ux[fluid] * scale, "m/s"), "uy": _stats(uy[fluid] * scale, "m/s"), "rho": _stats(cs.flow.fields()["rho"][fluid], "lattice")}, store is not None)
    diagnostics = {
        **diag.to_json(timing=False),
        "verification": {"stable": True, "conserved": sd.balance_residual < 1e-10, "converged": diag.converged},
        "guards": [g.to_json() for g in scn.guards],
        "mapping": sp_map.to_json(),
    }
    out = {"metrics": metrics, "diagnostics": diagnostics, "fields": fields}
    if rec is not None and store is not None:
        out["field_ref"] = _store(rec, scn, extract, cs.t, cs.flow.solid, diag.converged, fields["solver"], store)
    return out


def _coupled_info(scn: ThermalScenario | FlowScenario, cs: CoupledSolver) -> dict[str, Any]:
    return {"name": f"{cs.flow.name}+{cs.scalar.name}", "version": SOLVER_VERSION if scn.nz == 1 else SOLVER_VERSION_3D, "collision": scn.collision, "module": scn.module}


def _coupled_summary(scn: ThermalScenario | FlowScenario, cs: CoupledSolver, stats: dict[str, Any], stored: bool = False) -> dict[str, Any]:
    dx = scn.mapping.dx
    return {
        "kind": FIELD_SUMMARY_KIND,
        "artifact_id": None,
        "storage": _STORED if stored else _NOT_STORED,
        "grid": {"nx": scn.nx, "ny": scn.ny, "nz": scn.nz, "dx": {"value": dx, "unit": "m"}, "fluid_cells": int(cs.flow.fluid.sum())},
        "dtype": "float64",
        "step": cs.t,
        "fields": stats,
        "sha256": fields_sha256(cs.fields()),
        "solver": _coupled_info(scn, cs),
        "scenario_sha256": scn.sha256,
    }


# -- a benchmark case's finest grid (field_metrics' case path) ------------------------------------


def run_with_frames(solver: FlowSolver | CoupledSolver, scn: FlowScenario | ThermalScenario, *, limits: Limits, store: FieldStore, on_frame: OnFrame | None = None, report: Any = None) -> tuple[Diagnostics, dict[str, Any]]:
    """Run an already built solver as the solver nodes do (same run arguments, frames read in ``on_step``, which
    never changes the state) and store its frames and final fields; returns the diagnostics and the ``field_ref``.

    ``cases.run_level`` uses it for the finest grid of a case, so a benchmark case can be watched like a solver
    node's run. A NaN/Inf stop raises ``Diverged`` with the frames before it on ``partial_outputs``, as there."""
    if hasattr(solver, "flow") and hasattr(solver, "scalar"):  # CoupledSolver, or CoupledSolver3D (nz > 1)
        infos, extract = coupled_frame_fields(scn, solver)
        fluid, solid, info = solver.flow.fluid, solver.flow.solid, _coupled_info(scn, solver)
    else:
        infos, extract = flow_frame_fields(scn, solver)
        fluid, solid = solver.fluid, solver.solid
        info = {"name": solver.name, "version": SOLVER_VERSION, "collision": scn.collision, "equilibrium": "d2q9i" if scn.incompressible else "d2q9"}
        if scn.nz > 1:
            info = {"name": solver.name, "version": SOLVER_VERSION_3D, "collision": scn.collision, "equilibrium": "d3q19"}
    rec = _recorder(scn, limits, fluid, infos, scn.mapping.dt, on_frame)
    diag = _record(solver, scn, rec, extract, scn.mapping if report is None else report, store=store, solid=solid, solver_info=info)
    return diag, _store(rec, scn, extract, solver.t, solid, diag.converged, info, store)
