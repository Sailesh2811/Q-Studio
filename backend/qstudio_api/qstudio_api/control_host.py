"""Error control on the server: S5 chooses the recipe, S8 applies readout mitigation (docs/middleware/PLAN.md §7).

The techniques are ``qstudio_middleware.control`` (ours, from the published
methods) and the capability matrix says which apply to which backend class.
What happens in this phase, stated exactly:

* **Error-aware layout** (noisy simulator with a device calibration, hardware):
  evaluated, never silently applied. S5 compares the compile's layout with the
  candidates and records every cost term; the run's compile is unchanged
  (S5 starts in ``observe``).
* **Readout mitigation of distributions** (``aer_calibrated``): after the run,
  on a *copy* of each distribution; the raw counts stay the result. Per-qubit
  confusion matrices come from calibration shots on exactly the physical qubits
  the program measured, sampled at the device's reported readout error (the
  same data the noise model applies), then the matrix-free constrained solve.
  ``aer_noisy`` has no readout error in its model, so there is nothing to mitigate.
* **Dynamical decoupling** (hardware, on by default): "benefit not measured in
  Studio; supported by published literature". Passed to the hardware sampler as
  ``SamplerOptions.dynamical_decoupling`` (``provider_options``) once S5 is
  promoted past ``observe``; in ``observe`` S5 records what it would pass.
  Twirling stays off by default.
* **ZNE, twirling:** off by default. Techniques that need legal review are
  excluded from every recipe.
"""

from __future__ import annotations

import re
from typing import Any

from qstudio_middleware.control.capability import BENEFIT_NOT_MEASURED, defaults_for, get_capability, release_excluded

#: Calibration shots per prepared state (all zeros, all ones) for readout mitigation, metered as shots.
CALIBRATION_SHOTS = 4096
MITIGATION_MAX_QUBITS = 12
_MEASURE = re.compile(r"(\w+)\[(\d+)\]\s*=\s*measure\s+\$(\d+)\s*;")


def backend_class(name: str) -> str:
    from qstudio_exec import get_backend

    b = get_backend(name)
    if b.target().kind == "qpu":
        return "ibm_hardware"
    return "simulator_noisy" if b.requirements().noise else "simulator_ideal"


def recipe(backend: str) -> dict[str, Any]:
    """The recipe for this backend: its class's defaults (legal-review techniques never included), each with what happens."""
    cls = backend_class(backend)
    excluded = set(release_excluded())
    rows = []
    for tech in defaults_for(cls):
        if tech in excluded:
            continue
        cap = get_capability(tech, cls)
        if tech == "error_aware_layout":
            happens = "evaluated before the run (observe): the cost of every candidate layout is recorded; the compile is unchanged"
        elif tech == "readout_mitigation_distributions":
            happens = "applied after the run to a copy of each distribution (the raw counts stay the result)" if backend == "aer_calibrated" else ("not needed: this noise model has no readout error" if cls == "simulator_noisy" else "not applied in this phase (no hardware runs)")
        elif tech == "readout_mitigation_expectations":
            happens = "from the mitigated distribution (expectation values of Z strings)" if backend == "aer_calibrated" else "not applied in this phase"
        elif tech in SAMPLER_TECHNIQUES:
            happens = f"passed to the hardware sampler as provider options: {SAMPLER_TECHNIQUES[tech]}"
        else:
            happens = "not applied in this phase"
        rows.append({"technique": tech, "status": cap.status, "reason": cap.reason, "happens": happens, **({"benefit": cap.benefit_label} if cap.benefit_label else {}), **({"provider_options": list(cap.provider_options)} if cap.provider_options else {})})
    off = [t for t in ("pauli_twirling", "zne") if t not in defaults_for(cls)]
    return {"backend": backend, "class": cls, "techniques": rows, "off_by_default": off, "excluded_pending_legal_review": sorted(excluded), "benefit_label": BENEFIT_NOT_MEASURED}


#: The hardware sampler's options for each technique on by default (``SamplerOptions``; it has no resilience options).
SAMPLER_TECHNIQUES: dict[str, dict[str, Any]] = {
    "dynamical_decoupling": {"dynamical_decoupling": {"enable": True, "sequence_type": "XX"}},
}


def provider_options(backend: str) -> dict[str, Any]:
    """The hardware sampler options the recipe asks for (empty off hardware)."""
    r = recipe(backend)
    if r["class"] != "ibm_hardware":
        return {}
    out: dict[str, Any] = {}
    for t in r["techniques"]:
        out.update(SAMPLER_TECHNIQUES.get(t["technique"], {}))
    return out


def layout_evaluation(ir: Any, backend: str) -> list[dict[str, Any]]:
    """For each circuit stage: the layout cost of each candidate on the device's calibration (observe; nothing applied)."""
    if backend != "aer_calibrated":
        return []
    from qstudio_compile.qiskit_adapter import fragment_to_circuit
    from qstudio_exec import get_backend
    from qstudio_middleware.control.layout import choose_layout
    from qstudio_nodes.assemble import MissingInput, StageAssembler

    from qstudio_exec.runner import stage_bindings

    b = get_backend(backend)
    dev, _ = b._device()
    out = []
    assembler = StageAssembler(ir.data)
    for stage in ir.stages:
        if stage["engine"] != "quantum":
            continue
        try:
            assembled = assembler.assemble(stage, {})
        except MissingInput:
            continue
        qc, _ = fragment_to_circuit(assembled.fragment, sorted(assembled.fragment.cregs))
        bindings = stage_bindings(ir.data, assembled)
        if qc.parameters:
            values = {p: float(bindings[p.vector.name][p.index]) for p in qc.parameters if p.vector.name in bindings}
            if len(values) != len(qc.parameters):
                continue
            qc = qc.assign_parameters(values)
        choice = choose_layout(qc, dev.target)
        out.append({"stage": stage["id"], "node": stage["nodes"][0], "chosen": choice.chosen.name, "table": choice.table()})
    return out


def measured_qubits(qasm3: str) -> dict[str, list[int]]:
    """Register → the physical qubit each of its bits is measured on (from the compiled program)."""
    out: dict[str, dict[int, int]] = {}
    for reg, bit, phys in _MEASURE.findall(qasm3 or ""):
        out.setdefault(reg, {})[int(bit)] = int(phys)
    return {reg: [bits[i] for i in sorted(bits)] for reg, bits in out.items()}


def readout_rehearsal(rec: dict[str, Any], result: dict[str, Any] | None) -> list[dict[str, Any]]:
    """Readout-mitigated copies of a calibrated-simulator run's distributions (the raw counts are untouched)."""
    backends = (rec.get("config") or {}).get("backends") or rec.get("backends") or []
    if not backends or backends[0] != "aer_calibrated" or not result:
        return []
    import numpy as np

    from qstudio_exec import get_backend
    from qstudio_middleware.control.readout import calibration_from_prep_counts, mitigate_counts
    from qstudio_middleware.profiles import from_backend

    dev, _ = get_backend("aer_calibrated")._device()
    profile = _profile(dev, from_backend)
    errors = {q.index: q.readout_error for q in profile.qubits}
    items = []
    stages = {s.get("id"): s for s in result.get("stages") or []}
    for term in result.get("results") or []:
        value = term.get("value")
        if term.get("kind") != "Counts" or not isinstance(value, dict) or not value:
            continue
        art = (stages.get(term.get("stage")) or {}).get("artifact") or {}
        regs = measured_qubits(art.get("qasm3") or "")
        phys = next((q for r, q in regs.items() if r.endswith(f"__{term.get('node')}") or r == f"m__{term.get('node')}"), None) or (next(iter(regs.values())) if len(regs) == 1 else None)
        width = len(next(iter(value)))
        if not phys or len(phys) != width:
            items.append({"check": "readout_mitigation", "tier": 4, "status": "info", "node": term.get("node"), "message": f"{term.get('node')}.{term.get('port')}: not mitigated: the measured physical qubits could not be read from the compiled program"})
            continue
        if width > MITIGATION_MAX_QUBITS:
            items.append({"check": "readout_mitigation", "tier": 4, "status": "info", "node": term.get("node"), "message": f"{term.get('node')}.{term.get('port')}: skipped: system too large (limit {MITIGATION_MAX_QUBITS} qubits)"})
            continue
        if any(errors.get(q) is None for q in phys):
            items.append({"check": "readout_mitigation", "tier": 4, "status": "info", "node": term.get("node"), "message": f"{term.get('node')}.{term.get('port')}: not mitigated: the device reports no readout error for qubit(s) {[q for q in phys if errors.get(q) is None]}"})
            continue
        import hashlib

        # Seeded by the run's IR: the same run gives the same calibration sample (reproducible provenance).
        rng = np.random.default_rng(int(hashlib.sha256(str(rec.get("ir_hash") or "").encode()).hexdigest()[:8], 16))
        # Bit k of a Qiskit bitstring is the rightmost character; qubit order follows the register's bits.
        flips0 = [int(rng.binomial(CALIBRATION_SHOTS, errors[q])) for q in phys]
        flips1 = [int(rng.binomial(CALIBRATION_SHOTS, errors[q])) for q in phys]
        prep0 = [{"0": CALIBRATION_SHOTS - f, "1": f} for f in flips0]
        prep1 = [{"0": f, "1": CALIBRATION_SHOTS - f} for f in flips1]
        cal = calibration_from_prep_counts(prep0, prep1)
        res = mitigate_counts(value, cal, bootstrap=50, seed=1234)
        mitigated = {k: round(float(v), 6) for k, v in sorted(res.probabilities.items(), key=lambda kv: -kv[1])[:16]}
        shots = sum(value.values())
        raw = {k: round(v / shots, 6) for k, v in sorted(value.items(), key=lambda kv: -kv[1])[:16]}
        items.append({
            "check": "readout_mitigation", "tier": 4, "status": "passed" if res.converged else "warning", "node": term.get("node"), "port": term.get("port"),
            "message": f"{term.get('node')}.{term.get('port')}: readout-mitigated copy on physical qubits {phys} ({res.method}, {res.iterations} iterations{'' if res.converged else ', not converged'}); the raw counts stay the result",
            "raw": raw, "mitigated": mitigated, "stddev": {k: round(float(res.stddev.get(k, 0.0)), 6) for k in mitigated} if isinstance(res.stddev, dict) else None,
            "calibration": {"source": f"calibration shots sampled at the reported readout error of {profile.backend} ({profile.calibration_date})", "shots_per_state": CALIBRATION_SHOTS, "qubits": phys},
            "assumptions": list(res.assumptions), "warnings": list(res.warnings),
        })
    return items


_PROFILES: dict[str, Any] = {}


def _profile(dev: Any, from_backend: Any) -> Any:
    if dev.name not in _PROFILES:
        _PROFILES[dev.name] = from_backend(dev)
    return _PROFILES[dev.name]


def bounds_for(ir: Any, backend: str, weights: dict[str, float] | None = None, target: float | None = None) -> list[dict[str, Any]]:
    """S6: per circuit stage, P̂ with its empirical interval and the multi-objective cost terms (§7.2–7.3)."""
    from qstudio_exec import get_backend

    from qstudio_middleware.bounds import cost_terms, estimate, interval, load_calibration, score

    cls = backend_class(backend)
    if cls == "simulator_ideal":
        return [{"check": "predicted_fidelity", "status": "info", "message": f"{backend} is an ideal simulator: P̂ = 1 (no noise)"}]
    if backend != "aer_calibrated":
        return [{"check": "predicted_fidelity", "status": "info", "message": f"{backend}: not available: no device calibration snapshot to predict from"}]
    from qstudio_compile import lower_assembled
    from qstudio_exec.aer import bind
    from qstudio_exec.runner import stage_bindings, stage_options
    from qstudio_middleware.profiles import from_backend
    from qstudio_nodes.assemble import MissingInput, StageAssembler

    b = get_backend(backend)
    dev, _ = b._device()
    profile = _profile(dev, from_backend)
    cal = load_calibration()
    cond = b.requirements()
    out = []
    assembler = StageAssembler(ir.data)
    for stage in ir.stages:
        if stage["engine"] != "quantum":
            continue
        try:
            assembled = assembler.assemble(stage, {})
            bindings = stage_bindings(ir.data, assembled)
            art = lower_assembled(stage["id"], assembled, sdk="qiskit", options=stage_options(b.compile_options(cond), stage))
            native = bind(art.native, bindings)
        except (MissingInput, ValueError):
            out.append({"check": "predicted_fidelity", "status": "info", "node": stage["nodes"][0], "message": f"{stage['id']}: built from an earlier stage's result or bound later; predicted when it runs"})
            continue
        est = estimate(native, profile)
        band = interval(est.p_hat, cal)
        terms = cost_terms(est)
        status = "info"
        msg = f"{stage['id']}: P̂ = {est.p_hat:.4f} (estimated; {est.assumption})"
        if band["low"] is not None:
            msg += f"; P̂ is conservative: on the calibration corpus the exact fidelity lay in [{band['low']:.3f}, {band['high']:.3f}] for this P̂"
        if est.not_available:
            msg += "; not available: " + "; ".join(est.not_available)
        if target is not None and band["high"] is not None and band["high"] < target:
            status = "warning"
            msg += f"; the fidelity target {target} lies above the band"
        out.append({"check": "predicted_fidelity", "status": status, "node": stage["nodes"][0], "message": msg, "estimate": est.to_dict(), "interval": band, "cost_terms": terms, "score": score(terms, weights)})
    return out


# -- S2, S3 ---------------------------------------------------------------------------------------------


def loader_table(graph: dict[str, Any], fidelity_min: float) -> list[dict[str, Any]]:
    """S2: for every amplitude or MPS Data loader, depth vs fidelity of exact amplitude loading and MPS with 1–6
    layers, measured on MENOS (loaders.preview), and the shallowest that meets ``fidelity_min``. Angle loading
    means something else (one ry per value) and is never swapped for another kind."""
    from .loaders import preview

    out = []
    for node in graph.get("nodes") or []:
        if node.get("type") != "data_loader":
            continue
        p = dict(node.get("params") or {})
        kind = p.get("kind", "mps")
        if kind == "angle":
            out.append({"check": "data_loading", "status": "info", "node": node["id"], "message": f"{node['id']}: angle loading (exact by construction; not interchangeable with amplitude loading)"})
            continue
        n = int(p.get("n", 3))
        rows = []
        for option in [{"kind": "amplitude"}, *({"kind": "mps", "layers": k} for k in range(1, min(6, max(1, n - 1)) + 1))]:
            pv = preview({**p, **option})
            rows.append({**option, "depth": pv["depth"], "two_qubit_gates": pv["two_qubit_gates"], "fidelity": pv["fidelity"]})
        ok = [r for r in rows if r["fidelity"] is not None and r["fidelity"] >= fidelity_min]
        best = min(ok, key=lambda r: (r["two_qubit_gates"], r["depth"])) if ok else None
        current = next((r for r in rows if r["kind"] == kind and r.get("layers", p.get("layers", 2)) == (p.get("layers", 2) if kind == "mps" else r.get("layers"))), None)
        msg = f"{node['id']}: {len(rows)} loadings measured on MENOS; "
        msg += (f"the shallowest with fidelity ≥ {fidelity_min} is {best['kind']}" + (f" ({best['layers']} layers)" if best.get("layers") else "") + f": depth {best['depth']}, {best['two_qubit_gates']} two-qubit gates, fidelity {best['fidelity']:.4f}") if best else f"none reaches fidelity {fidelity_min}"
        msg += " (observe: the block is unchanged)"
        out.append({"check": "data_loading", "status": "info", "node": node["id"], "message": msg, "table": rows, "recommended": best, "current": current})
    return out


def compression_plan(spec: dict[str, Any] | None) -> float | None:
    """S3's tolerance: the spec's ``methods.compression.max_infidelity``; compression never runs without one."""
    value = (((spec or {}).get("methods") or {}).get("compression") or {}).get("max_infidelity")
    return float(value) if isinstance(value, (int, float)) and 0 < value < 0.5 else None
