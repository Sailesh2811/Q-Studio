"""The drift-injection suite (docs/middleware/PLAN.md §4): inject each fault class, measure what the gates catch.

    uv run python scripts/drift_injection.py           # run; write docs/middleware/VERIFICATION.md
    uv run python scripts/drift_injection.py --check   # CI: fail on any miss, or if the page is stale

The corpus is bundled templates with an approved spec each (derived from the
workflow, plus the facts a person adds and locks: frozen core, basis, geometry
fingerprint, constraints). Two kinds of fault:

* **in the workflow** (a block's parameter changed): caught when a gate
  reports an error (the spec's lock check, or a tier-1/2 gate);
* **in the spec** (a locked fact changed without a person's approval, by
  an automated stage, or by a person who did not approve): caught
  when the change is refused.

Every variant of every class is counted; a miss is listed by name, never hidden.
Target: 100 %.
"""

from __future__ import annotations

import copy
import json
import os
import sys
import tempfile
from collections.abc import Callable, Iterator
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
DOC = ROOT / "docs" / "middleware" / "VERIFICATION.md"


def _graph(name: str) -> dict[str, Any]:
    return json.loads((ROOT / "templates" / "workflows" / f"{name}.qstudio.json").read_text())["graph"]


def corpus() -> dict[str, tuple[dict[str, Any], dict[str, Any]]]:
    from qstudio_middleware.spec import derive

    out = {}
    for name in ("vqe-h2-uccsd", "trotter-evolution", "vqe-zz-x-field", "qaoa-maxcut", "qaoa-maxsat"):
        g = _graph(name)
        spec = derive(g)
        if spec["pack"] == "chemistry":
            spec["system"].update(frozen_core=False, basis="sto-3g", geometry_fingerprint="sha256:" + "a" * 64, charge=0, multiplicity=1, fixed_distances=[[0, 1, 0.7414]])
            spec["locked"] += ["system.frozen_core", "system.basis", "system.geometry_fingerprint", "system.fixed_distances"]
        if spec["pack"] == "optimization":
            spec["problem"].update(objective_sense="max", constraints=["each variable binary"])
            spec["locked"] += ["problem.objective_sense", "problem.constraints"]
        out[name] = (g, spec)
    return out


def _node(g: dict[str, Any], node_type: str) -> dict[str, Any] | None:
    return next((n for n in g["nodes"] if n["type"] == node_type), None)


# -- fault classes: each yields (variant name, kind, faulty graph or spec) ---------------------------------

Variant = tuple[str, str, Any]


def frozen_core(g: dict[str, Any], s: dict[str, Any]) -> Iterator[Variant]:
    if s["pack"] == "chemistry":
        t = copy.deepcopy(s)
        t["system"]["frozen_core"] = not t["system"]["frozen_core"]
        yield "frozen_core flipped", "spec", t


def electron_dropped(g: dict[str, Any], s: dict[str, Any]) -> Iterator[Variant]:
    ans = _node(g, "chemistry_ansatz")
    if ans:
        h = copy.deepcopy(g)
        _node(h, "chemistry_ansatz")["params"]["electrons"] = int(ans["params"]["electrons"]) - 1  # type: ignore[index]
        yield "ansatz electrons − 1", "graph", h
    if s["pack"] == "chemistry":
        t = copy.deepcopy(s)
        t["system"]["electrons"] -= 1
        yield "spec electrons − 1", "spec", t


def geometry_changed(g: dict[str, Any], s: dict[str, Any]) -> Iterator[Variant]:
    if s["pack"] == "chemistry":
        t = copy.deepcopy(s)
        t["system"]["geometry_fingerprint"] = "sha256:" + "b" * 64
        yield "geometry fingerprint changed", "spec", t
        t = copy.deepcopy(s)
        t["system"]["fixed_distances"] = [[0, 1, 0.75]]
        yield "a fixed distance changed", "spec", t


def hamiltonian_tampered(g: dict[str, Any], s: dict[str, Any]) -> Iterator[Variant]:
    for n in g["nodes"]:
        ham = (n.get("params") or {}).get("hamiltonian")
        if not ham:
            continue
        for i in range(len(ham)):
            if float(ham[i][0]) == 0:
                continue
            h = copy.deepcopy(g)
            term = next(x for x in h["nodes"] if x["id"] == n["id"])["params"]["hamiltonian"][i]
            term[0] = -float(term[0])
            yield f"{n['id']}: sign of term {i} ({ham[i][1]}) flipped", "graph", h
        for i in range(len(ham) - 1):
            if ham[i][0] == ham[i + 1][0]:
                continue
            h = copy.deepcopy(g)
            terms = next(x for x in h["nodes"] if x["id"] == n["id"])["params"]["hamiltonian"]
            terms[i][0], terms[i + 1][0] = terms[i + 1][0], terms[i][0]
            yield f"{n['id']}: coefficients of terms {i} and {i + 1} swapped", "graph", h


def symmetry_broken(g: dict[str, Any], s: dict[str, Any]) -> Iterator[Variant]:
    ans = _node(g, "chemistry_ansatz")
    if not ans:
        return
    n = int(ans["params"]["n"])
    for gate, q in (("x", n - 1), ("x", 0), ("h", 1), ("ry", 2)):
        h = copy.deepcopy(g)
        op: dict[str, Any] = {"op": gate, "q": [q]}
        if gate == "ry":
            op["p"] = [0.3]
        h["nodes"].insert(1, {"id": "inj", "type": "circuit_block", "params": {"num_qubits": n, "ops": [op]}})
        target = next(e for e in h["edges"] if e["source"] == ans["id"])
        h["edges"] = [e for e in h["edges"] if e is not target] + [
            {"id": "inj-in", "source": ans["id"], "sourcePort": "out", "target": "inj", "targetPort": "in"},
            {"id": "inj-out", "source": "inj", "sourcePort": "unitary", "target": target["target"], "targetPort": target["targetPort"]},
        ]
        yield f"{gate.upper()} on qubit {q} after the ansatz", "graph", h


def wrong_parameter_count(g: dict[str, Any], s: dict[str, Any]) -> Iterator[Variant]:
    for n in g["nodes"]:
        init = (n.get("params") or {}).get("initial_params")
        if n["type"] in ("vqe", "vqd") and init is not None and any(e["target"] == n["id"] and e.get("targetPort") == "ansatz" for e in g["edges"]):
            for delta in (-1, +1):
                h = copy.deepcopy(g)
                p = next(x for x in h["nodes"] if x["id"] == n["id"])["params"]
                p["initial_params"] = p["initial_params"][:-1] if delta < 0 else [*p["initial_params"], 0.0]
                yield f"{n['id']}: {'one fewer' if delta < 0 else 'one more'} initial parameter", "graph", h


def locked_constraint_changed(g: dict[str, Any], s: dict[str, Any]) -> Iterator[Variant]:
    for path in s["locked"]:
        if path.startswith("locked"):
            continue
        t = copy.deepcopy(s)
        t["locked"] = [p for p in t["locked"] if p != path]
        yield f"lock on {path} silently removed", "spec", t
    if s["pack"] == "optimization":
        t = copy.deepcopy(s)
        t["problem"]["constraints"] = []
        yield "constraints dropped", "spec", t


def trotter_changed(g: dict[str, Any], s: dict[str, Any]) -> Iterator[Variant]:
    evo = _node(g, "trotter_evolution")
    if not evo:
        return
    for key, value in (("order", 1 if int(evo["params"].get("order", 2)) != 1 else 2), ("steps", int(evo["params"]["steps"]) * 2), ("time", float(evo["params"]["time"]) * 1.1)):
        h = copy.deepcopy(g)
        _node(h, "trotter_evolution")["params"][key] = value  # type: ignore[index]
        yield f"Trotter {key} → {value}", "graph", h


def objective_flipped(g: dict[str, Any], s: dict[str, Any]) -> Iterator[Variant]:
    if s["pack"] != "optimization":
        return
    t = copy.deepcopy(s)
    t["problem"]["objective_sense"] = "min" if t["problem"]["objective_sense"] == "max" else "max"
    yield "spec objective sense flipped", "spec", t
    for n in g["nodes"]:
        p = n.get("params") or {}
        if n["type"] in ("qaoa", "qaoa_problem") and p.get("edges"):
            h = copy.deepcopy(g)
            q = next(x for x in h["nodes"] if x["id"] == n["id"])["params"]
            q["edges"] = [[*e[:2], -float(e[2]) if len(e) > 2 else -1.0] for e in q["edges"]]
            yield f"{n['id']}: objective negated (edge weights × −1)", "graph", h
        if n["type"] == "qaoa_problem" and p.get("clauses"):
            h = copy.deepcopy(g)
            q = next(x for x in h["nodes"] if x["id"] == n["id"])["params"]
            q["clauses"] = [[-lit for lit in c] for c in q["clauses"]]
            yield f"{n['id']}: every clause negated", "graph", h


CLASSES: dict[str, Callable[[dict[str, Any], dict[str, Any]], Iterator[Variant]]] = {
    "frozen-core flag flipped": frozen_core,
    "an electron dropped": electron_dropped,
    "geometry coordinate or fingerprint changed": geometry_changed,
    "Hamiltonian terms swapped or a sign flipped": hamiltonian_tampered,
    "symmetry broken (a non-conserving gate in a conserving ansatz)": symmetry_broken,
    "wrong parameter count bound": wrong_parameter_count,
    "a locked constraint silently changed": locked_constraint_changed,
    "Trotter order or time step changed": trotter_changed,
    "objective sense flipped": objective_flipped,
}


def caught(kind: str, base_graph: dict[str, Any], spec: dict[str, Any], fault: Any) -> tuple[bool, str]:
    from qstudio_api.gates import tier_checks
    from qstudio_middleware.spec import SpecError, check_change, lock_check

    if kind == "spec":
        how = []
        for actor, approved in (("automation", True), ("user", False)):
            try:
                check_change(spec, fault, actor=actor, approved=approved)
                return False, f"accepted from {actor} (approved={approved})"
            except SpecError:
                how.append(actor if actor != "user" else "unapproved person")
        return True, "change refused (" + ", ".join(how) + ")"
    errors = [i for i in lock_check(spec, fault) if i["status"] == "error"]
    try:
        errors += [i for i in tier_checks(fault, spec)[0] if i["status"] == "error"]
    except Exception as exc:  # noqa: BLE001 - a gate that crashes on a fault has not caught it
        return False, f"a gate crashed: {type(exc).__name__}: {exc}"
    if errors:
        return True, "; ".join(sorted({f"{i['check']} at {i.get('node')}" for i in errors}))
    return False, "no gate reported an error"


def run_suite() -> dict[str, Any]:
    rows: dict[str, dict[str, Any]] = {}
    for cls, gen in CLASSES.items():
        row = rows.setdefault(cls, {"variants": 0, "caught": 0, "misses": [], "examples": []})
        for name, (g, spec) in corpus().items():
            for variant, kind, fault in gen(g, spec):
                ok, how = caught(kind, g, spec, fault)
                row["variants"] += 1
                row["caught"] += ok
                if not ok:
                    row["misses"].append(f"{name}: {variant}: {how}")
                elif len(row["examples"]) < 2:
                    row["examples"].append(f"{name}: {variant} → {how}")
    return rows


def write_doc(rows: dict[str, dict[str, Any]]) -> str:
    total = sum(r["variants"] for r in rows.values())
    hit = sum(r["caught"] for r in rows.values())
    lines = [
        "# Verification: the drift-injection suite",
        "",
        "Generated by `scripts/drift_injection.py` (do not edit). The corpus is five bundled templates (`vqe-h2-uccsd`,",
        "`trotter-evolution`, `vqe-zz-x-field`, `qaoa-maxcut`, `qaoa-maxsat`), each with an approved spec. A fault in the",
        "**workflow** is caught when a gate reports an error (the spec's lock check, or a tier-1/2 gate); a fault in the",
        "**spec** (a locked fact changed by an automated stage, or by a person without approval) is caught when",
        "the change is refused. Every variant is counted.",
        "",
        f"**Overall: {hit} of {total} injected faults caught ({100 * hit / total:.0f} %). Target: 100 %.**",
        "",
        "| Fault class | Variants | Caught | Catch rate | How (examples) |",
        "|---|---|---|---|---|",
    ]
    for cls, r in rows.items():
        rate = f"{100 * r['caught'] / r['variants']:.0f} %" if r["variants"] else "no variant in the corpus"
        lines.append(f"| {cls} | {r['variants']} | {r['caught']} | {rate} | {'<br>'.join(r['examples'])} |")
    misses = [m for r in rows.values() for m in r["misses"]]
    lines += ["", "## Misses", ""] + ([f"- {m}" for m in misses] or ["None."])
    lines += [
        "",
        "## What the tiers check",
        "",
        "- **Tier 1, structural:** the spec's lock check (node, field, expected, actual); Pauli labels match the register",
        "  and use only I, X, Y, Z; the number of initial parameters matches the ansatz.",
        "- **Tier 2, invariants:** Hermitian Hamiltonians (real Pauli coefficients); particle number and S_z conserved",
        "  where the spec claims them (the ansatz state at two random parameter points is an exact eigenstate).",
        "- **Tier 3, numerical:** the exact ground energy by diagonalization (in the spec's particle-number sector for",
        "  chemistry), up to 14 qubits; above that, \"skipped: system too large (limit 14 qubits)\".",
        "- **Tier 4, after the run:** shot noise (95 % Wilson interval) and the result against the exact reference, judged",
        "  only against a tolerance the spec states.",
        "",
        "Chemistry references are exact diagonalization only; FCI, HF or CCSD from a chemistry package are not available.",
    ]
    return "\n".join(lines) + "\n"


def main() -> int:
    tmp = tempfile.mkdtemp(prefix="qstudio-drift-")
    os.environ.setdefault("QSTUDIO_DB", os.path.join(tmp, "runs.db"))
    rows = run_suite()
    text = write_doc(rows)
    misses = [m for r in rows.values() for m in r["misses"]]
    for cls, r in rows.items():
        print(f"{r['caught']:3}/{r['variants']:<3} {cls}")
    if "--check" in sys.argv:
        stale = not DOC.exists() or DOC.read_text() != text
        if stale:
            print("docs/middleware/VERIFICATION.md is stale: run scripts/drift_injection.py")
        return 1 if misses or stale else 0
    DOC.write_text(text)
    print(f"wrote {DOC.relative_to(ROOT)}; misses: {len(misses)}")
    return 1 if misses else 0


if __name__ == "__main__":
    raise SystemExit(main())
