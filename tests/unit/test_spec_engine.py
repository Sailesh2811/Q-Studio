"""Phase 2.3 M2: the Scientific Specification Engine (PLAN.md §3): packs, derivation, locks, approvals."""

from __future__ import annotations

import copy
import json

import pytest

from conftest import ROOT
from qstudio_middleware.spec import PACKS, SpecError, check_change, derive, diff, lock_check, pauli_hash, spec_hash, validate

UCCSD = json.loads((ROOT / "templates" / "workflows" / "vqe-h2-uccsd.qstudio.json").read_text())["graph"]


def test_a_draft_is_derived_deterministically_from_the_workflow() -> None:
    a, b = derive(UCCSD), derive(copy.deepcopy(UCCSD))
    assert a == b and spec_hash(a) == spec_hash(b)
    assert a["pack"] == "chemistry" and a["system"]["qubits"] == 4 and a["system"]["electrons"] == 2
    assert a["system"]["hamiltonian_hash"].startswith("pauli:")
    assert set(a["locked"]) == {"system.qubits", "system.electrons", "system.hamiltonian_hash", "symmetries.particle_number", "symmetries.spin_z"}
    assert lock_check(a, UCCSD) == []


@pytest.mark.parametrize("name,pack", [("qaoa-maxcut", "optimization"), ("trotter-evolution", "hamiltonian"), ("vqe-zz-x-field", "hamiltonian")])
def test_every_pack_derives_from_its_templates(name: str, pack: str) -> None:
    graph = json.loads((ROOT / "templates" / "workflows" / f"{name}.qstudio.json").read_text())["graph"]
    doc = derive(graph)
    assert doc["pack"] == pack and doc["locked"] and lock_check(doc, graph) == []


def test_the_hamiltonian_hash_ignores_order_but_not_meaning() -> None:
    h = [[0.5, "ZZ"], [-0.2, "XI"], [0.1, "IX"]]
    assert pauli_hash(h) == pauli_hash(list(reversed(h))) == pauli_hash([[0.25, "ZZ"], [0.25, "ZZ"], [-0.2, "XI"], [0.1, "IX"]])
    assert pauli_hash(h) != pauli_hash([[-0.5, "ZZ"], [-0.2, "XI"], [0.1, "IX"]])  # a sign
    assert pauli_hash(h) != pauli_hash([[0.5, "ZZ"], [0.1, "XI"], [-0.2, "IX"]])  # coefficients swapped


def test_a_locked_field_mismatch_names_node_field_expected_and_actual() -> None:
    spec = derive(UCCSD)
    graph = copy.deepcopy(UCCSD)
    next(n for n in graph["nodes"] if n["id"] == "ans")["params"]["electrons"] = 1
    items = lock_check(spec, graph)
    assert items == [{**items[0], "check": "spec_lock", "status": "error", "node": "ans", "field": "system.electrons", "expected": 2, "actual": 1}]


def test_an_unlocked_mismatch_is_a_warning() -> None:
    spec = derive(UCCSD)
    spec["locked"].remove("system.electrons")
    graph = copy.deepcopy(UCCSD)
    next(n for n in graph["nodes"] if n["id"] == "ans")["params"]["electrons"] = 1
    assert [i["status"] for i in lock_check(spec, graph)] == ["warning"]


def test_validation_refuses_unknown_fields_wrong_types_and_bad_locks() -> None:
    good = derive(UCCSD)
    for mutate in (
        lambda d: d.update(pack="alchemy"),
        lambda d: d["system"].update(colour="red"),
        lambda d: d["system"].update(electrons="two"),
        lambda d: d["locked"].append("system.basis"),  # no value to lock
        lambda d: d.update(extra=1),
    ):
        bad = copy.deepcopy(good)
        mutate(bad)
        with pytest.raises(SpecError):
            validate(bad)


def test_locked_fields_change_only_with_a_persons_approval() -> None:
    old = derive(UCCSD)
    new = copy.deepcopy(old)
    new["system"]["electrons"] = 4
    for actor in ("automation",):
        with pytest.raises(SpecError, match="read-only"):
            check_change(old, new, actor=actor, approved=True)
    with pytest.raises(SpecError, match="approval"):
        check_change(old, new, actor="user", approved=False)
    assert check_change(old, new, actor="user", approved=True) == ["system.electrons"]
    unlocked = copy.deepcopy(old)
    unlocked["locked"].remove("system.qubits")
    with pytest.raises(SpecError, match="read-only"):
        check_change(old, unlocked, actor="automation", approved=True)
    # an unlocked field may change without approval, by anyone allowed to edit
    free = copy.deepcopy(old)
    free["system"]["basis"] = "sto-3g"
    assert check_change(old, free, actor="automation", approved=False) == []
    with pytest.raises(SpecError, match="only a person"):
        check_change(None, old, actor="automation", approved=True)


def test_diff_lists_every_changed_field() -> None:
    old = derive(UCCSD)
    new = copy.deepcopy(old)
    new["system"]["electrons"] = 4
    new["tolerances"] = {"energy_abs": 0.0016}
    assert [d["field"] for d in diff(old, new)] == ["system.electrons", "tolerances.energy_abs"]


def test_every_pack_field_has_a_known_type() -> None:
    for pack in PACKS.values():
        for f in (*pack.fields, *pack.tolerances):
            assert f.type in ("int", "number", "bool", "str", "list", "dict"), f
