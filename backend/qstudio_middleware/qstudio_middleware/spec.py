"""The Scientific Specification Engine, S0 (docs/middleware/PLAN.md §3).

A **spec** is a versioned, content-hashed JSON document attached to a
workflow: what the computation is *about* (electrons, a Hamiltonian, a
problem instance, an evolution time…), which of those facts are **locked**,
and the tolerances the results must meet.

* **Packs** (chemistry, optimization, hamiltonian, multiphysics) are data:
  their fields, types and which node parameters each field comes from
  (``SPEC_FIELDS``). No system is hard-coded.
* **derive(graph)** builds a draft spec deterministically from the workflow,
  for a person to review and approve; it is never typed from scratch.
* **lock_check(spec, graph)** compares every locked field with what the
  graph actually says, naming the node, field, expected and actual value.
* **check_change(old, new, actor, approved)**: changing a locked field (or
  unlocking one) needs explicit approval by a person; automated stages are
  refused, whatever they send.

Pure: no server, no store. The API keeps versions immutable (``specs.py``).
"""

from __future__ import annotations

import copy
import hashlib
import json
import math
from collections.abc import Callable
from dataclasses import dataclass
from typing import Any

SPEC_SCHEMA = "qstudio-spec/v1"
ACTORS = ("user", "automation")


class SpecError(ValueError):
    """A spec is not valid, or a change to it is refused."""


# -- canonical values ------------------------------------------------------------------------------


def _canon(value: Any) -> str:
    return json.dumps(value, sort_keys=True, separators=(",", ":"), default=str)


def sha(value: Any) -> str:
    return hashlib.sha256(_canon(value).encode()).hexdigest()


def _num(x: Any) -> float:
    if isinstance(x, (list, tuple)) and len(x) == 2:  # [re, im]
        return complex(float(x[0]), float(x[1]))  # type: ignore[return-value]
    if isinstance(x, dict) and "re" in x:
        return complex(float(x["re"]), float(x.get("im", 0)))  # type: ignore[return-value]
    return float(x)


def pauli_terms(hamiltonian: Any) -> dict[str, complex]:
    """A Pauli-sum Hamiltonian as {label: coefficient}, duplicate labels summed (``[[coef, "ZZ"], …]``)."""
    out: dict[str, complex] = {}
    for term in hamiltonian or []:
        coef, label = (term[0], term[1]) if not isinstance(term[0], str) else (term[1], term[0])
        label = str(label).upper()
        out[label] = out.get(label, 0) + complex(_num(coef))
    return out


def _round(x: float) -> float:
    return 0.0 if x == 0 else float(f"{x:.12g}")


def pauli_hash(hamiltonian: Any) -> str:
    """Order-independent: reordering terms never changes it; any coefficient, sign or label change does."""
    terms = pauli_terms(hamiltonian)
    canon = sorted((label, _round(c.real), _round(c.imag)) for label, c in terms.items() if abs(c) > 1e-15)
    return "pauli:" + sha(canon)[:32]


def json_hash(value: Any) -> str:
    return "json:" + sha(value)[:32]


def qaoa_instance_hash(params: dict[str, Any]) -> str:
    keys = ("problem", "n", "edges", "clauses", "distances", "qubo", "offset", "cost", "penalty")
    return "instance:" + sha({k: params.get(k) for k in keys})[:32]


def graph_instance_hash(params: dict[str, Any]) -> str:
    edges = sorted(sorted(int(v) for v in e[:2]) + [float(e[2]) if len(e) > 2 else 1.0] for e in params.get("edges") or [])
    return "instance:" + sha({"n": params.get("n"), "edges": edges, "weights": params.get("weights")})[:32]


TRANSFORMS: dict[str, Callable[[dict[str, Any], str | None], Any]] = {
    "param": lambda p, name: p.get(name or ""),
    "pauli_hash": lambda p, name: pauli_hash(p.get(name or "hamiltonian")) if p.get(name or "hamiltonian") is not None else None,
    "json_hash": lambda p, name: json_hash(p.get(name or "")) if p.get(name or "") is not None else None,
    "qaoa_instance_hash": lambda p, name: qaoa_instance_hash(p),
    "graph_instance_hash": lambda p, name: graph_instance_hash(p),
}


# -- packs -----------------------------------------------------------------------------------------


@dataclass(frozen=True)
class Field:
    path: str
    type: str  # int | number | bool | str | list | dict
    help: str
    lockable: bool = True


@dataclass(frozen=True)
class Pack:
    name: str
    version: str
    fields: tuple[Field, ...]
    #: Node types whose presence selects this pack (first match wins, in PACK order).
    selects: tuple[str, ...]
    tolerances: tuple[Field, ...] = ()

    def field(self, path: str) -> Field | None:
        return next((f for f in (*self.fields, *self.tolerances) if f.path == path), None)


PACKS: dict[str, Pack] = {
    "chemistry": Pack(
        "chemistry", "1.0",
        (
            Field("system.qubits", "int", "spin orbitals = qubits (Jordan–Wigner)"),
            Field("system.electrons", "int", "total active electrons"),
            Field("system.charge", "int", "molecular charge"),
            Field("system.multiplicity", "int", "spin multiplicity 2S+1"),
            Field("system.frozen_core", "bool", "whether core orbitals are frozen"),
            Field("system.basis", "str", "basis set name"),
            Field("system.geometry_fingerprint", "str", "sha256 of the canonical coordinates"),
            Field("system.active_space.orbitals", "int", "active spatial orbitals"),
            Field("system.active_space.electrons", "int", "active electrons"),
            Field("system.hamiltonian_hash", "str", "hash of the qubit Hamiltonian (order-independent)"),
            Field("system.fixed_distances", "list", "fixed-distance constraints [[atom_i, atom_j, Å]]"),
            Field("symmetries.particle_number", "bool", "the ansatz conserves particle number"),
            Field("symmetries.spin_z", "number", "the conserved S_z (0 for a singlet)"),
        ),
        ("chemistry_ansatz", "adapt_vqe"),
        (Field("tolerances.energy_abs", "number", "|E − E_ref| allowed (Hartree)", lockable=True),),
    ),
    "optimization": Pack(
        "optimization", "1.0",
        (
            Field("problem.kind", "str", "maxcut, maxsat, tsp, qubo, …"),
            Field("problem.instance_hash", "str", "hash of the instance (graph, clauses, QUBO, costs)"),
            Field("problem.objective_sense", "str", "min or max"),
            Field("problem.constraints", "list", "named constraints"),
        ),
        ("qaoa_problem", "qaoa", "qaoa_qubo", "qubo_builder", "durr_hoyer_minimum"),
        (Field("tolerances.approximation_ratio", "number", "the approximation ratio the result must reach"),),
    ),
    "hamiltonian": Pack(
        "hamiltonian", "1.0",
        (
            Field("system.qubits", "int", "qubits"),
            Field("system.hamiltonian_hash", "str", "hash of the Hamiltonian (order-independent)"),
            Field("system.lattice", "str", "lattice description"),
            Field("evolution.time", "number", "total evolution time"),
            Field("evolution.steps", "int", "Trotter steps (time step = time / steps)"),
            Field("evolution.order", "int", "Trotter–Suzuki order"),
            Field("observables", "list", "observables and what they are compared with"),
        ),
        ("trotter_evolution", "qdrift_evolution", "commuting_evolution", "hamiltonian_phase_estimation", "vqe", "vqd", "adiabatic_evolution"),
        (Field("tolerances.observable_abs", "number", "|⟨O⟩ − reference| allowed"),),
    ),
    "multiphysics": Pack(
        "multiphysics", "1.0",
        (
            Field("scenario.hash", "str", "hash of the scenario (grid, boundaries, sources)"),
            Field("scenario.dimensionless", "dict", "Reynolds, Rayleigh, Prandtl… numbers"),
            Field("scenario.boundary_conditions", "list", "boundary conditions"),
            Field("scenario.grid", "list", "grid size"),
            Field("convergence", "dict", "convergence criteria"),
        ),
        ("lbm_flow", "lbm_thermal_flow", "lbm_species"),
    ),
}

#: Which node parameters each spec field comes from, per node type (the "spec_fields" map).
SPEC_FIELDS: dict[str, dict[str, tuple[str, str | None]]] = {
    "chemistry_ansatz": {"system.qubits": ("param", "n"), "system.electrons": ("param", "electrons")},
    "adapt_vqe": {"system.qubits": ("param", "n"), "system.electrons": ("param", "electrons"), "system.hamiltonian_hash": ("pauli_hash", "hamiltonian")},
    "vqe": {"system.qubits": ("param", "n"), "system.hamiltonian_hash": ("pauli_hash", "hamiltonian")},
    "vqd": {"system.qubits": ("param", "n"), "system.hamiltonian_hash": ("pauli_hash", "hamiltonian")},
    "trotter_evolution": {"system.qubits": ("param", "n"), "system.hamiltonian_hash": ("pauli_hash", "hamiltonian"), "evolution.time": ("param", "time"), "evolution.steps": ("param", "steps"), "evolution.order": ("param", "order")},
    "qdrift_evolution": {"system.qubits": ("param", "n"), "system.hamiltonian_hash": ("pauli_hash", "hamiltonian"), "evolution.time": ("param", "time")},
    "commuting_evolution": {"system.qubits": ("param", "n"), "system.hamiltonian_hash": ("pauli_hash", "hamiltonian"), "evolution.time": ("param", "time")},
    "qaoa_problem": {"problem.kind": ("param", "problem"), "problem.instance_hash": ("qaoa_instance_hash", None)},
    "qaoa": {"problem.instance_hash": ("graph_instance_hash", None)},
    "lbm_flow": {"scenario.hash": ("json_hash", "scenario")},
    "lbm_thermal_flow": {"scenario.hash": ("json_hash", "scenario")},
    "lbm_species": {"scenario.hash": ("json_hash", "scenario")},
}

#: Fields a pack derives as locked by default in a draft (the facts that define the system).
DEFAULT_LOCKED: dict[str, tuple[str, ...]] = {
    "chemistry": ("system.qubits", "system.electrons", "system.hamiltonian_hash", "symmetries.particle_number", "symmetries.spin_z"),
    "optimization": ("problem.kind", "problem.instance_hash"),
    "hamiltonian": ("system.qubits", "system.hamiltonian_hash", "evolution.time", "evolution.steps", "evolution.order"),
    "multiphysics": ("scenario.hash",),
}


# -- paths -----------------------------------------------------------------------------------------


def get_path(doc: dict[str, Any], path: str) -> Any:
    cur: Any = doc
    for part in path.split("."):
        if not isinstance(cur, dict) or part not in cur:
            return None
        cur = cur[part]
    return cur


def set_path(doc: dict[str, Any], path: str, value: Any) -> None:
    parts = path.split(".")
    cur = doc
    for part in parts[:-1]:
        cur = cur.setdefault(part, {})
    cur[parts[-1]] = value


def flatten(doc: Any, prefix: str = "") -> dict[str, Any]:
    if isinstance(doc, dict) and doc:
        out: dict[str, Any] = {}
        for k, v in doc.items():
            out.update(flatten(v, f"{prefix}.{k}" if prefix else str(k)))
        return out
    return {prefix: doc}


# -- validation ------------------------------------------------------------------------------------

_TYPES: dict[str, Callable[[Any], bool]] = {
    "int": lambda v: isinstance(v, int) and not isinstance(v, bool),
    "number": lambda v: isinstance(v, (int, float)) and not isinstance(v, bool) and math.isfinite(v),
    "bool": lambda v: isinstance(v, bool),
    "str": lambda v: isinstance(v, str),
    "list": lambda v: isinstance(v, list),
    "dict": lambda v: isinstance(v, dict),
}
_SECTIONS = ("schema", "pack", "pack_version", "system", "problem", "evolution", "observables", "scenario", "convergence", "symmetries", "locked", "tolerances", "methods", "references", "backend_constraints", "acceptance")


def validate(doc: dict[str, Any]) -> Pack:
    """Every field is known to its pack and has its type; every locked path exists and is lockable."""
    if not isinstance(doc, dict):
        raise SpecError("a spec is a JSON object")
    pack = PACKS.get(str(doc.get("pack")))
    if pack is None:
        raise SpecError(f"unknown pack {doc.get('pack')!r}; packs are {', '.join(PACKS)}")
    if str(doc.get("pack_version")) != pack.version:
        raise SpecError(f"pack {pack.name} is version {pack.version}, not {doc.get('pack_version')!r}")
    unknown = sorted(set(doc) - set(_SECTIONS))
    if unknown:
        raise SpecError(f"unknown section(s) {', '.join(unknown)}")
    open_sections = ("locked", "methods", "references", "backend_constraints", "acceptance", "schema", "pack", "pack_version")
    for path, value in flatten({k: v for k, v in doc.items() if k not in open_sections}).items():
        if value is None or value == {} or path == "":
            continue
        f = pack.field(path)
        if f is None:
            # dict- and list-typed fields flatten further: accept any path under a declared dict field.
            parent = next((x for x in pack.fields if x.type == "dict" and path.startswith(x.path + ".")), None)
            if parent is None:
                raise SpecError(f"{path}: not a field of the {pack.name} pack")
            continue
        if not _TYPES[f.type](value):
            raise SpecError(f"{path}: expected {f.type}, got {type(value).__name__} {value!r}")
    locked = doc.get("locked") or []
    if not isinstance(locked, list) or not all(isinstance(p, str) for p in locked):
        raise SpecError("locked is a list of field paths")
    for p in locked:
        f = pack.field(p)
        if f is None or not f.lockable:
            raise SpecError(f"locked: {p} is not a lockable field of the {pack.name} pack")
        if get_path(doc, p) is None:
            raise SpecError(f"locked: {p} has no value to lock")
    return pack


def spec_hash(doc: dict[str, Any]) -> str:
    return "spec:" + sha(doc)[:40]


# -- derivation from a workflow ----------------------------------------------------------------------


def _nodes(graph: dict[str, Any]) -> list[dict[str, Any]]:
    return [n for n in graph.get("nodes") or [] if n.get("type")]


def node_values(node: dict[str, Any]) -> dict[str, Any]:
    """What one node says about each spec field it is bound to."""
    rules = SPEC_FIELDS.get(str(node.get("type")), {})
    params = node.get("params") or {}
    out = {}
    for field_path, (transform, name) in rules.items():
        value = TRANSFORMS[transform](params, name)
        if value is not None:
            out[field_path] = value
    return out


def pack_for(graph: dict[str, Any]) -> Pack | None:
    types = {n["type"] for n in _nodes(graph)}
    for pack in PACKS.values():
        if types & set(pack.selects):
            return pack
    return None


def derive(graph: dict[str, Any]) -> dict[str, Any]:
    """A draft spec from the workflow, deterministic: the same graph always gives the same draft.
    Values that disagree between nodes are left out and listed under ``methods.derivation.conflicts``."""
    pack = pack_for(graph)
    if pack is None:
        raise SpecError("no pack applies: the workflow has no chemistry, optimization, Hamiltonian or multiphysics block")
    doc: dict[str, Any] = {"schema": SPEC_SCHEMA, "pack": pack.name, "pack_version": pack.version}
    seen: dict[str, tuple[Any, str]] = {}
    conflicts = []
    for node in sorted(_nodes(graph), key=lambda n: str(n.get("id"))):
        for path, value in node_values(node).items():
            if pack.field(path) is None:
                continue
            if path in seen and seen[path][0] != value:
                conflicts.append({"field": path, "nodes": [seen[path][1], str(node["id"])], "values": [seen[path][0], value]})
                continue
            seen.setdefault(path, (value, str(node["id"])))
    bad = {c["field"] for c in conflicts}
    for path, (value, _) in seen.items():
        if path not in bad:
            set_path(doc, path, value)
    if pack.name == "chemistry" and any(n["type"] == "chemistry_ansatz" for n in _nodes(graph)):
        set_path(doc, "symmetries.particle_number", True)
        set_path(doc, "symmetries.spin_z", 0.0)
    doc["locked"] = [p for p in DEFAULT_LOCKED[pack.name] if get_path(doc, p) is not None]
    doc["methods"] = {"derivation": {"from": "workflow", "conflicts": conflicts}} if conflicts else {"derivation": {"from": "workflow"}}
    validate(doc)
    return doc


# -- locks -----------------------------------------------------------------------------------------


def lock_check(doc: dict[str, Any], graph: dict[str, Any]) -> list[dict[str, Any]]:
    """Every node bound to a spec field must agree with the spec: locked → error, unlocked → warning."""
    pack = validate(doc)
    locked = set(doc.get("locked") or [])
    items = []
    for node in _nodes(graph):
        for path, actual in node_values(node).items():
            if pack.field(path) is None:
                continue
            expected = get_path(doc, path)
            if expected is None or expected == actual:
                continue
            is_locked = path in locked
            items.append({
                "check": "spec_lock" if is_locked else "spec_mismatch",
                "tier": 1,
                "status": "error" if is_locked else "warning",
                "node": str(node["id"]),
                "field": path,
                "expected": expected,
                "actual": actual,
                "message": f"{node['id']}: {path} is {actual!r} but the spec {'locks' if is_locked else 'says'} {expected!r}"
                + (" (a locked field: change the spec with approval, or fix the block)" if is_locked else ""),
                "fix": {"action": "show_node"},
            })
    return items


# -- changes -----------------------------------------------------------------------------------------


def diff(old: dict[str, Any], new: dict[str, Any]) -> list[dict[str, Any]]:
    a, b = flatten(old), flatten(new)
    out = []
    for path in sorted(set(a) | set(b)):
        if a.get(path) != b.get(path):
            out.append({"field": path, "old": a.get(path), "new": b.get(path)})
    return out


def locked_changes(old: dict[str, Any], new: dict[str, Any]) -> list[str]:
    """Locked fields whose value changed, plus any field unlocked (removing a lock is a locked change)."""
    was = set(old.get("locked") or [])
    out = sorted(p for p in was if get_path(old, p) != get_path(new, p))
    out += sorted(f"locked:{p}" for p in was - set(new.get("locked") or []))
    if old.get("pack") != new.get("pack"):
        out.append("pack")
    return out


def check_change(old: dict[str, Any] | None, new: dict[str, Any], *, actor: str, approved: bool) -> list[str]:
    """Raise unless the change is allowed; returns the locked changes it makes (approved by a person)."""
    if actor not in ACTORS:
        raise SpecError(f"unknown actor {actor!r}")
    validate(new)
    if old is None:
        if actor != "user":
            raise SpecError("only a person creates a spec; automated stages may only draft one")
        return []
    changes = locked_changes(old, new)
    if changes and actor != "user":
        raise SpecError(f"refused: {actor} cannot change locked fields ({', '.join(changes)}); automated stages are read-only on them")
    if changes and not approved:
        raise SpecError(f"changing locked fields needs explicit approval: {', '.join(changes)}")
    return changes


def copy_spec(doc: dict[str, Any]) -> dict[str, Any]:
    return copy.deepcopy(doc)
