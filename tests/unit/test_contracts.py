"""The frozen-contract checks (scripts/contracts.py): the classifier and the accept-a-break flow."""

from __future__ import annotations

import copy
import importlib.util
import json
import shutil
import sys
from pathlib import Path
from typing import Any

import pytest

from conftest import ROOT

_spec = importlib.util.spec_from_file_location("contracts", ROOT / "scripts" / "contracts.py")
assert _spec and _spec.loader
contracts = importlib.util.module_from_spec(_spec)
sys.modules["contracts"] = contracts
_spec.loader.exec_module(contracts)


def _api(**over: Any) -> dict[str, Any]:
    doc: dict[str, Any] = {
        "openapi": "3.1.0",
        "paths": {
            "/v1/things": {
                "post": {
                    "requestBody": {"required": True, "content": {"application/json": {"schema": {"$ref": "#/components/schemas/ThingIn"}}}},
                    "responses": {"200": {"content": {"application/json": {"schema": {"$ref": "#/components/schemas/Thing"}}}}, "422": {}},
                },
                "get": {
                    "parameters": [{"in": "query", "name": "limit", "required": False, "schema": {"type": "integer", "maximum": 500}}],
                    "responses": {"200": {}},
                },
            }
        },
        "components": {
            "schemas": {
                "ThingIn": {"type": "object", "required": ["name"], "properties": {"name": {"type": "string"}, "kind": {"enum": ["a", "b"]}}},
                "Thing": {"type": "object", "required": ["id", "name"], "properties": {"id": {"type": "string"}, "name": {"type": "string"}, "state": {"enum": ["new"]}}},
            }
        },
    }
    for path, value in over.items():
        node = doc
        keys = path.split("__")
        for k in keys[:-1]:
            node = node[k]
        if value is None:
            del node[keys[-1]]
        else:
            node[keys[-1]] = value
    return doc


def _breaking(old: Any, new: Any, fn: Any = None, name: str = "x") -> list[str]:
    fn = fn or contracts.classify_openapi
    return [c.id for c in fn(name, old, new) if c.breaking]


def _additive(old: Any, new: Any, fn: Any = None) -> list[str]:
    fn = fn or contracts.classify_openapi
    return [c.id for c in fn("x", old, new) if not c.breaking]


def test_identical_documents_have_no_change() -> None:
    assert contracts.classify_openapi("x", _api(), _api()) == []


@pytest.mark.parametrize(
    ("change", "expect"),
    [
        ({"paths__/v1/things": None}, "/v1/things: path removed"),
        ({"paths__/v1/things__get": None}, "GET /v1/things: operation removed"),
        ({"paths__/v1/things__post__responses__422": None}, "POST /v1/things -> 422: response status removed"),
        ({"components__schemas__ThingIn__properties__kind": None}, "POST /v1/things body.kind: field removed"),
        ({"components__schemas__ThingIn__properties__size": {"type": "integer"}, "components__schemas__ThingIn__required": ["name", "size"]}, "POST /v1/things body.size: new required field"),
        ({"components__schemas__ThingIn__properties__kind": {"enum": ["a"]}}, "POST /v1/things body.kind: enum values removed: ['\"b\"']"),
        ({"components__schemas__ThingIn__properties__name": {"type": "integer"}}, "POST /v1/things body.name: type narrowed: ['string'] no longer accepted"),
        ({"components__schemas__Thing__properties__name": None}, "POST /v1/things -> 200.name: field removed"),
        ({"components__schemas__Thing__required": ["id"]}, "POST /v1/things -> 200.name: field no longer always present"),
        ({"paths__/v1/things__get__parameters": [{"in": "query", "name": "limit", "required": True, "schema": {"type": "integer"}}]}, "GET /v1/things query parameter limit: parameter became required"),
        ({"paths__/v1/things__get__parameters": [{"in": "query", "name": "limit", "schema": {"type": "integer", "maximum": 100}}]}, "GET /v1/things query parameter limit: maximum lowered to 100 (was 500)"),
        ({"paths__/v1/things__get__security": [{"bearer": []}]}, "GET /v1/things: authentication now required"),
    ],
)
def test_breaking_changes_are_flagged(change: dict[str, Any], expect: str) -> None:
    assert expect in _breaking(_api(), _api(**change))


@pytest.mark.parametrize(
    "change",
    [
        {"paths__/v1/other": {"get": {"responses": {"200": {}}}}},
        {"components__schemas__ThingIn__properties__note": {"type": "string"}},
        {"components__schemas__Thing__properties__extra": {"type": "string"}},
        {"components__schemas__Thing__properties__state": {"enum": ["new", "old"]}},
        {"components__schemas__ThingIn__properties__kind": {"enum": ["a", "b", "c"]}},
        {"paths__/v1/things__post__responses__404": {}},
        {"paths__/v1/things__get__parameters": [{"in": "query", "name": "limit", "schema": {"type": "integer", "maximum": 1000}}]},
    ],
)
def test_additive_changes_are_not_breaking(change: dict[str, Any]) -> None:
    old, new = _api(), _api(**change)
    assert _breaking(old, new) == []
    assert _additive(old, new)


def test_a_renamed_component_with_the_same_shape_is_no_change() -> None:
    new = _api()
    new["components"]["schemas"]["ThingInput"] = new["components"]["schemas"].pop("ThingIn")
    new["paths"]["/v1/things"]["post"]["requestBody"]["content"]["application/json"]["schema"]["$ref"] = "#/components/schemas/ThingInput"
    assert _breaking(_api(), new) == []


def test_recursive_schemas_terminate() -> None:
    old = _api()
    old["components"]["schemas"]["Thing"]["properties"]["children"] = {"type": "array", "items": {"$ref": "#/components/schemas/Thing"}}
    new = copy.deepcopy(old)
    del new["components"]["schemas"]["Thing"]["properties"]["state"]
    assert "POST /v1/things -> 200.state: field removed" in _breaking(old, new)


def test_migrations_are_append_only() -> None:
    old = {"core": ["a", "b"], "storage": ["c"]}
    assert _breaking(old, {"core": ["a", "b", "x"], "storage": ["c"]}, contracts.classify_migrations) == []
    assert _breaking(old, {"core": ["a", "B"], "storage": ["c"]}, contracts.classify_migrations) == ["core step 2: released migration step edited (steps are append-only)"]
    assert _breaking(old, {"core": ["a"], "storage": ["c"]}, contracts.classify_migrations) == ["core step 2: migration step removed"]
    assert _breaking(old, {"core": ["a", "b"]}, contracts.classify_migrations) == ["storage: migration namespace removed"]


def test_released_schema_files_are_immutable() -> None:
    old = {"graph-v0.3.json": "h1"}
    assert _breaking(old, {"graph-v0.3.json": "h2"}, contracts.classify_hashes)
    assert _breaking(old, {"graph-v0.3.json": "h1", "graph-v0.4.json": "h3"}, contracts.classify_hashes) == []


def test_database_classifier() -> None:
    col = {"type": "TEXT", "notnull": False, "default": None, "pk": False}
    old = {"runs": {"columns": {"id": {**col, "pk": True}, "name": col}, "indexes": {"runs_by_name": {"unique": False, "columns": ["name"]}}}}
    dropped = copy.deepcopy(old)
    del dropped["runs"]["columns"]["name"]
    assert _breaking(old, dropped, contracts.classify_db) == ["runs.name: column dropped"]
    added = copy.deepcopy(old)
    added["runs"]["columns"]["note"] = col
    added["other"] = {"columns": {"id": col}, "indexes": {}}
    assert _breaking(old, added, contracts.classify_db) == []
    strict = copy.deepcopy(old)
    strict["runs"]["columns"]["owner"] = {**col, "notnull": True}
    assert _breaking(old, strict, contracts.classify_db) == ["runs.owner: NOT NULL column without a default added (old code cannot insert)"]
    assert _breaking(old, {}, contracts.classify_db) == ["runs: table dropped"]


def test_cli_classifier() -> None:
    opt = {"kind": "option", "opts": ["--name"], "type": "text", "required": False, "default": None, "is_flag": False, "multiple": False, "nargs": 1, "choices": []}
    old = {"qstudio deploy": {"params": {"name": opt}, "extra_args": False}}
    assert _breaking(old, {}, contracts.classify_cli) == ["qstudio deploy: command removed"]
    assert _breaking(old, {"qstudio deploy": {"params": {}, "extra_args": False}}, contracts.classify_cli) == ["qstudio deploy name: option removed"]
    renamed = {"qstudio deploy": {"params": {"name": {**opt, "opts": ["--title"]}}, "extra_args": False}}
    assert _breaking(old, renamed, contracts.classify_cli) == ["qstudio deploy name: option spelling removed: ['--name']"]
    default = {"qstudio deploy": {"params": {"name": {**opt, "default": "x"}}, "extra_args": False}}
    assert _breaking(old, default, contracts.classify_cli) == ["qstudio deploy name: default changed None -> 'x'"]
    more = {"qstudio deploy": {"params": {"name": {**opt, "opts": ["--name", "-n"]}, "dry_run": {**opt, "opts": ["--dry-run"]}}, "extra_args": False}, "qstudio new": {"params": {}, "extra_args": False}}
    assert _breaking(old, more, contracts.classify_cli) == []


def test_node_manifest_classifier() -> None:
    m = {"kind": "algorithm", "node_type": "algorithm", "engine": "quantum", "unitary": False,
         "inputs": [{"name": "oracle", "kind": "Oracle", "arity": "n", "slot": True}], "outputs": [{"name": "counts", "kind": "Counts"}],
         "params": {"type": "object", "properties": {"n": {"type": "integer", "minimum": 1, "maximum": 30}}}}
    old = {"grover": m}
    assert _breaking(old, {}, contracts.classify_manifests) == ["grover: node type removed"]
    retyped = copy.deepcopy(old)
    retyped["grover"]["outputs"][0]["kind"] = "Values"
    assert _breaking(old, retyped, contracts.classify_manifests) == ["grover output counts: port kind changed 'Counts' -> 'Values'"]
    narrowed = copy.deepcopy(old)
    narrowed["grover"]["params"]["properties"]["n"]["maximum"] = 20
    assert _breaking(old, narrowed, contracts.classify_manifests) == ["grover params.n: maximum lowered to 20 (was 30)"]
    wider = copy.deepcopy(old)
    wider["grover"]["params"]["properties"]["n"]["maximum"] = 40
    wider["grover"]["params"]["properties"]["t"] = {"type": "integer", "default": 4}
    wider["grover"]["outputs"].append({"name": "estimate", "kind": "Values"})
    assert _breaking(old, wider, contracts.classify_manifests) == []


def test_port_compat_classifier() -> None:
    old = {"edge_kinds": ["dataflow"], "families": {"Counts": "classical", "Values": "result"},
           "matrix": {"Counts": {"Counts": {"ok": True, "edge": "dataflow"}, "Values": {"ok": False}}}}
    closed = copy.deepcopy(old)
    closed["matrix"]["Counts"]["Counts"] = {"ok": False}
    assert _breaking(old, closed, contracts.classify_port_compat) == ["Counts -> Counts: connection no longer allowed"]
    opened = copy.deepcopy(old)
    opened["matrix"]["Counts"]["Values"] = {"ok": True, "edge": "dataflow"}
    assert _breaking(old, opened, contracts.classify_port_compat) == []


# -- the check/update flow with accepted breaks ------------------------------------------------------------


def _flow(tmp_path: Path, value: list[str]) -> Any:
    holder = {"value": value}
    contract = contracts.Contract("routes", "routes.json", lambda: holder["value"], contracts.classify_routes)
    snaps = tmp_path / "contracts"

    def run(*argv: str) -> int:
        return int(contracts.run(list(argv), snapshots=snaps, contracts=[contract]))

    return holder, snaps, run


def test_a_deliberate_break_fails_until_an_accepted_entry_has_a_reason(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    holder, snaps, run = _flow(tmp_path, ["GET /a", "GET /b"])
    assert run("check") == 1  # no snapshot yet
    assert run("update") == 0 and run("check") == 0
    holder["value"] = ["GET /a", "GET /b", "GET /c"]  # additive: stale until updated, never refused
    assert run("check") == 1
    assert run("update") == 0 and run("check") == 0
    holder["value"] = ["GET /a", "GET /c"]  # the deliberate break
    capsys.readouterr()
    assert run("check") == 1
    assert "[BREAKING] routes: GET /b: route removed" in capsys.readouterr().out
    assert run("update") == 1  # refused
    assert "GET /b" in json.loads((snaps / "routes.json").read_text())
    # An entry without a reason accepts nothing (and is itself an error).
    (snaps / "accepted-breaks.yaml").write_text("accepted:\n  - contract: routes\n    change: 'GET /b: route removed'\n    reviewer: someone\n    release: 0.10.0\n")
    capsys.readouterr()
    assert run("check") == 1
    assert "missing reason" in capsys.readouterr().out
    (snaps / "accepted-breaks.yaml").write_text(
        "accepted:\n  - contract: routes\n    change: 'GET /b: route removed'\n    reason: replaced by GET /c (announced in 0.9)\n    reviewer: someone\n    release: 0.10.0\n"
    )
    capsys.readouterr()
    assert run("check") == 1  # accepted, but the snapshot is still the old one
    assert "ACCEPTED" in capsys.readouterr().out
    assert run("update") == 0 and run("check") == 0


def test_against_a_git_ref_catches_a_hand_edited_snapshot(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]) -> None:
    holder, snaps, run = _flow(tmp_path, ["GET /a"])
    assert run("update") == 0
    # The snapshot at the ref still had GET /b; the committed one (and the code) dropped it by hand.
    monkeypatch.setattr(contracts, "git_show", lambda ref, rel: json.dumps(["GET /a", "GET /b"]))
    capsys.readouterr()
    assert run("check", "--against", "base") == 1
    assert "since base" in capsys.readouterr().out


def test_the_committed_accepted_breaks_file_is_complete() -> None:
    _, problems = contracts.load_accepted()
    assert problems == []


def test_every_contract_has_a_committed_snapshot() -> None:
    for c in contracts.CONTRACTS:
        assert (ROOT / "contracts" / c.file).is_file(), c.name


# -- the database: forward-safe on a copy of the previous release's data -------------------------------------


def test_upgrading_the_previous_release_gives_exactly_the_frozen_schema(tmp_path: Path) -> None:
    """The c74b312 store (tests/fixtures/db, test_migrations_upgrade.py) migrated to head equals a fresh database at head."""
    db = tmp_path / "previous.db"
    shutil.copy(ROOT / "tests" / "fixtures" / "db" / "c74b312.sqlite", db)
    contracts.migrated_sqlite(str(db))
    frozen = json.loads((ROOT / "contracts" / "db-schema.sqlite.json").read_text())
    got = contracts.sqlite_schema_of(str(db))
    assert [str(c) for c in contracts.classify_db("db-sqlite", frozen, got)] == []
    assert contracts.dump(got) == contracts.dump(frozen)


def test_migration_hashes_match_the_code() -> None:
    """Steps are append-only: an edited step fails here (and in CI's contracts step) before it reaches a database."""
    frozen = json.loads((ROOT / "contracts" / "migrations.json").read_text())
    current = contracts.produce_migrations()
    assert [str(c) for c in contracts.classify_migrations("migrations", frozen, current) if c.breaking] == []
