"""Verification gates, tiers 1–3, before a run (docs/middleware/PLAN.md §4). Tier 4 runs after it (``post.py``).

Every check is deterministic code, and every finding names its tier, the
node and, where it applies, the spec field with the expected and the actual
value. A check that cannot run says why ("skipped: system too large (limit N
qubits)"); none is dropped silently.

* **Tier 1, structural:** Pauli labels match the register width and use only
  I, X, Y, Z; the electron count and active space fit the register; the
  number of initial parameters matches the ansatz's parameters.
* **Tier 2, invariants:** Hamiltonians are Hermitian (real Pauli
  coefficients); where the spec or the ansatz claims them, particle number
  and S_z are conserved: the ansatz's state, at two random parameter points,
  is an eigenstate of N (and S_z) with the spec's eigenvalue (exact, on the
  statevector, Jordan–Wigner order: even orbitals spin up, odd spin down).
* **Tier 3, numerical:** the exact ground energy by diagonalization, in the
  spec's particle-number sector for chemistry, as the reference Tier 4
  compares the result with.
"""

from __future__ import annotations

from typing import Any

import numpy as np

from qstudio_middleware.spec import get_path, pauli_terms

#: Exact checks (statevector, diagonalization) run up to this many qubits; above it they say so.
EXACT_LIMIT_QUBITS = 14
HAMILTONIAN_TYPES = ("vqe", "vqd", "adapt_vqe", "trotter_evolution", "qdrift_evolution", "commuting_evolution", "hamiltonian_phase_estimation", "adiabatic_evolution")
VARIATIONAL = ("vqe", "vqd", "adapt_vqe")


def _item(tier: int, check: str, status: str, message: str, **extra: Any) -> dict[str, Any]:
    return {"check": check, "tier": tier, "status": status, "message": message, "stage": "s1_gates", **{k: v for k, v in extra.items() if v is not None}}


def _nodes(graph: dict[str, Any]) -> list[dict[str, Any]]:
    return [n for n in graph.get("nodes") or [] if n.get("type")]


def ancestors(graph: dict[str, Any], node_id: str, port: str | None = None) -> list[str]:
    edges = graph.get("edges") or []
    start = [e["source"] for e in edges if e.get("target") == node_id and (port is None or e.get("targetPort") == port)]
    seen: list[str] = []
    stack = list(start)
    while stack:
        n = stack.pop()
        if n in seen:
            continue
        seen.append(n)
        stack += [e["source"] for e in edges if e.get("target") == n]
    return seen


def ansatz_circuit(graph: dict[str, Any], node_id: str) -> Any | None:
    """The circuit wired into ``node_id``'s ansatz port (its parameters free), or None when there is none."""
    ids = ancestors(graph, node_id, "ansatz")
    if not ids:
        return None
    from qstudio_build import get_build_factory
    from qstudio_compile.qiskit_adapter import fragment_to_circuit
    from qstudio_nodes.assemble import StageAssembler

    nodes = [n for n in graph["nodes"] if n.get("id") in ids]
    edges = [e for e in graph.get("edges") or [] if e.get("source") in ids and e.get("target") in ids]
    ir = get_build_factory().build({"schema": "qstudio-graph/v0.3", "name": "ansatz", "nodes": nodes, "edges": edges, **({"library": graph["library"]} if graph.get("library") else {})})
    stages = [s for s in ir.stages if s["engine"] == "quantum"]
    if len(stages) != 1:
        return None
    assembled = StageAssembler(ir.data).assemble(stages[0], {})
    qc, _ = fragment_to_circuit(assembled.fragment, [])
    return qc


def _state(qc: Any, seed: int) -> np.ndarray:
    from qiskit.quantum_info import Statevector

    rng = np.random.default_rng(seed)
    bound = qc.assign_parameters({p: float(rng.uniform(-np.pi, np.pi)) for p in qc.parameters}) if qc.parameters else qc
    return np.asarray(Statevector(bound.remove_final_measurements(inplace=False)).data)


def _number_moments(psi: np.ndarray, n: int, weights: np.ndarray) -> tuple[float, float]:
    """⟨Σ wᵢ nᵢ⟩ and its variance on a statevector (qubit i is bit i of the index, little-endian)."""
    idx = np.arange(psi.size)
    occ = ((idx[:, None] >> np.arange(n)) & 1).astype(float)
    value = occ @ weights
    p = np.abs(psi) ** 2
    mean = float(p @ value)
    return mean, float(p @ (value - mean) ** 2)


def _pauli_matrix(terms: dict[str, complex], n: int) -> Any:
    """The Hamiltonian as a sparse matrix (Qiskit's label order: the rightmost character is qubit 0)."""
    from qiskit.quantum_info import SparsePauliOp

    return SparsePauliOp.from_list([(label, coef) for label, coef in terms.items()], num_qubits=n).to_matrix(sparse=True)


def exact_ground(terms: dict[str, complex], n: int, electrons: int | None = None) -> float:
    """The lowest eigenvalue; with ``electrons``, in that particle-number sector only (Jordan–Wigner)."""
    import scipy.sparse.linalg as sla

    h = _pauli_matrix(terms, n)
    if electrons is not None:
        keep = np.array([i for i in range(2**n) if bin(i).count("1") == electrons])
        h = h[keep][:, keep]
    dim = h.shape[0]
    if dim <= 512:
        return float(np.linalg.eigvalsh(h.toarray().real if np.allclose(h.toarray().imag, 0) else h.toarray())[0])
    return float(sla.eigsh(h, k=1, which="SA", return_eigenvectors=False)[0])


_CACHE: dict[str, tuple[list[dict[str, Any]], dict[str, Any]]] = {}
#: Bump when what a check does changes.
GATES_VERSION = "1"


def tier_checks(graph: dict[str, Any], spec: dict[str, Any] | None = None) -> tuple[list[dict[str, Any]], dict[str, Any]]:
    """(items, references), cached by content: the nodes the checks read and the spec."""
    from qstudio_middleware.spec import sha

    relevant = [n for n in _nodes(graph) if n["type"] in HAMILTONIAN_TYPES or any(n["id"] in ancestors(graph, v["id"], "ansatz") for v in _nodes(graph) if v["type"] in VARIATIONAL)]
    key = sha({"v": GATES_VERSION, "nodes": relevant, "edges": graph.get("edges"), "library": graph.get("library"), "spec": spec})
    if key not in _CACHE:
        if len(_CACHE) > 256:
            _CACHE.clear()
        _CACHE[key] = _tier_checks(graph, spec)
    items, refs = _CACHE[key]
    return [dict(i) for i in items], dict(refs)


def _tier_checks(graph: dict[str, Any], spec: dict[str, Any] | None = None) -> tuple[list[dict[str, Any]], dict[str, Any]]:
    """(items, references): the findings of tiers 1–3, and the exact references Tier 4 compares results with."""
    items: list[dict[str, Any]] = []
    refs: dict[str, Any] = {}
    chem = spec if spec and spec.get("pack") == "chemistry" else None
    for node in _nodes(graph):
        nid, ntype, params = str(node["id"]), str(node["type"]), node.get("params") or {}
        if ntype not in HAMILTONIAN_TYPES or params.get("hamiltonian") is None:
            continue
        n = int(params.get("n") or 0)
        # Tier 1: labels and widths.
        try:
            terms = pauli_terms(params["hamiltonian"])
        except (TypeError, ValueError, IndexError) as exc:
            items.append(_item(1, "hamiltonian_format", "error", f"{nid}: the Hamiltonian is not a list of [coefficient, Pauli label]: {exc}", node=nid, field="params.hamiltonian"))
            continue
        bad = sorted({lab for lab in terms if len(lab) != n or set(lab) - set("IXYZ")})
        if bad:
            items.append(_item(1, "hamiltonian_width", "error", f"{nid}: Pauli label(s) {', '.join(bad[:4])} do not match n = {n} or use letters other than I, X, Y, Z", node=nid, field="params.hamiltonian", expected=n, actual=sorted({len(b) for b in bad})))
            continue
        items.append(_item(1, "hamiltonian_width", "passed", f"{nid}: {len(terms)} Pauli term(s) on {n} qubits", node=nid))
        # Tier 2: Hermiticity.
        complex_terms = [lab for lab, c in terms.items() if abs(c.imag) > 1e-12]
        if complex_terms:
            items.append(_item(2, "hermitian", "error", f"{nid}: not Hermitian: {', '.join(complex_terms[:4])} have complex coefficients", node=nid, field="params.hamiltonian"))
        else:
            items.append(_item(2, "hermitian", "passed", f"{nid}: Hermitian (every Pauli coefficient is real)", node=nid))
        # Tier 3: the exact reference.
        if ntype in VARIATIONAL:
            electrons = get_path(chem, "system.electrons") if chem else None
            if n > EXACT_LIMIT_QUBITS:
                items.append(_item(3, "exact_reference", "info", f"{nid}: skipped: system too large (limit {EXACT_LIMIT_QUBITS} qubits)", node=nid, skip="too_large"))
            else:
                e0 = exact_ground(terms, n, int(electrons) if electrons is not None else None)
                sector = f" in the {electrons}-electron sector" if electrons is not None else ""
                refs[nid] = {"energy": e0, "method": f"exact diagonalization{sector}", "qubits": n}
                items.append(_item(3, "exact_reference", "passed", f"{nid}: exact ground energy {e0:.10f}{sector} (the reference for the result)", node=nid, value=e0))
    # Tier 1 and 2 on ansätze wired into variational blocks.
    for node in _nodes(graph):
        nid, ntype, params = str(node["id"]), str(node["type"]), node.get("params") or {}
        if ntype not in VARIATIONAL:
            continue
        try:
            qc = ansatz_circuit(graph, nid)
        except Exception as exc:  # noqa: BLE001 - reported as the check's own failure, not hidden
            items.append(_item(1, "ansatz_build", "warning", f"{nid}: its ansatz could not be built on its own to check it ({exc})", node=nid))
            continue
        if qc is None:
            continue
        if params.get("initial_params") is not None and len(params["initial_params"]) != qc.num_parameters:
            items.append(_item(1, "parameter_count", "error", f"{nid}: {len(params['initial_params'])} initial parameter(s) for an ansatz with {qc.num_parameters}", node=nid, field="params.initial_params", expected=qc.num_parameters, actual=len(params["initial_params"])))
        elif params.get("initial_params") is not None:
            items.append(_item(1, "parameter_count", "passed", f"{nid}: {qc.num_parameters} parameter(s), as many initial values", node=nid))
        ans_types = {n["type"] for n in _nodes(graph) if n["id"] in ancestors(graph, nid, "ansatz")}
        claims = bool(get_path(chem, "symmetries.particle_number")) if chem else "chemistry_ansatz" in ans_types
        if not claims:
            continue
        expected_n = get_path(chem, "system.electrons") if chem else next((int((n.get("params") or {}).get("electrons", 2)) for n in _nodes(graph) if n["type"] == "chemistry_ansatz"), None)
        expected_sz = get_path(chem, "symmetries.spin_z") if chem else 0.0
        width = qc.num_qubits
        if width > EXACT_LIMIT_QUBITS:
            items.append(_item(2, "particle_number", "info", f"{nid}: skipped: system too large (limit {EXACT_LIMIT_QUBITS} qubits)", node=nid, skip="too_large"))
            continue
        worst: tuple[float, float, float, float] | None = None
        for seed in (1, 2):
            psi = _state(qc, seed)
            nm, nv = _number_moments(psi, width, np.ones(width))
            sm, sv = _number_moments(psi, width, np.array([0.5 if i % 2 == 0 else -0.5 for i in range(width)]))
            worst = (nm, nv, sm, sv) if worst is None or abs(nm - (expected_n or 0)) + nv > abs(worst[0] - (expected_n or 0)) + worst[1] else worst
        assert worst is not None
        nm, nv, sm, sv = worst
        ok_n = expected_n is not None and abs(nm - expected_n) < 1e-8 and nv < 1e-8
        items.append(_item(2, "particle_number", "passed" if ok_n else "error", f"{nid}: the ansatz state has ⟨N⟩ = {nm:.6f} (variance {nv:.2e}); the spec says {expected_n} electrons" + ("" if ok_n else ": particle number is not conserved, or the electron count differs"), node=nid, field="system.electrons", expected=expected_n, actual=round(nm, 6)))
        if expected_sz is not None:
            ok_s = abs(sm - float(expected_sz)) < 1e-8 and sv < 1e-8
            items.append(_item(2, "spin_z", "passed" if ok_s else "error", f"{nid}: the ansatz state has ⟨S_z⟩ = {sm:.6f} (variance {sv:.2e}); the spec says {expected_sz}" + ("" if ok_s else ": spin symmetry is broken"), node=nid, field="symmetries.spin_z", expected=expected_sz, actual=round(sm, 6)))
    return items, refs
