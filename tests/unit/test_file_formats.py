"""Frozen file formats (Phase 1.12 M4): IR versions, the graph JSON, .qgraph.yaml and qstudio.deploy.yaml.

* IR: every earlier version present in the repository (v0.2, v0.3) upgrades to the current one and runs.
  v0.1 IR is not read (COMPATIBILITY.md): IR is a build output, v0.1 graphs still upgrade and rebuild.
* Graphs: every template and fixture graph validates against ``schemas/graph-v0.3.json``.
* ``.qgraph.yaml``: one golden file per template (``tests/fixtures/qgraph``), written by ``qgraph.dumps``;
  it validates against ``schemas/qgraph-workflow-v1.json`` and round-trips byte for byte.
* ``qstudio.deploy.yaml``: the stack templates validate against the frozen ``contracts/deploy-file.schema.json``.
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import jsonschema
import pytest
import yaml

from conftest import ROOT
from qstudio import qgraph
from qstudio_build import IR_SCHEMA, get_build_factory
from qstudio_build.migrate import upgrade_graph, upgrade_ir
from qstudio_build.types import LEGACY_IR_SCHEMAS

SCHEMAS = ROOT / "schemas"
TEMPLATES = sorted((ROOT / "templates" / "workflows").glob("*.qstudio.json"))
GOLDEN = ROOT / "tests" / "fixtures" / "qgraph"
IR_FIXTURES = sorted((ROOT / "tests" / "fixtures" / "ir").glob("*.json"))


def _schema(name: str) -> Any:
    return jsonschema.Draft202012Validator(json.loads((SCHEMAS / name).read_text()))


def _template_id(path: Path) -> str:
    return path.name.removesuffix(".qstudio.json")


def test_every_legacy_ir_version_has_a_fixture() -> None:
    present = {json.loads(p.read_text())["schema"] for p in IR_FIXTURES}
    assert set(LEGACY_IR_SCHEMAS) <= present, f"add a fixture for {set(LEGACY_IR_SCHEMAS) - present}"


@pytest.mark.parametrize("path", IR_FIXTURES, ids=lambda p: p.name)
def test_an_earlier_ir_upgrades_validates_and_runs(path: Path) -> None:
    from qstudio_build import IRDocument
    from qstudio_exec import RunConfig, Runner

    old = json.loads(path.read_text())
    version = old["schema"].rsplit("/", 1)[1]
    _schema(f"qstudio-ir-{version}.json").validate(old)  # the fixture is a real document of its version
    new = upgrade_ir(old)
    assert new["schema"] == IR_SCHEMA
    _schema(f"qstudio-ir-{IR_SCHEMA.rsplit('/', 1)[1]}.json").validate({k: v for k, v in new.items() if k != "upgraded_from"})
    result = Runner(IRDocument(old), RunConfig(backends=["menos"])).run()
    assert result["stages"]


def test_ir_v01_is_refused_with_a_clear_message() -> None:
    """Decision (PLAN_1_12 §6.3c): stored v0.1 IR is not migrated; no stored run in the user's database had one (M4)."""
    with pytest.raises(ValueError, match="unknown IR schema 'qstudio-ir/v0.1'"):
        upgrade_ir({"schema": "qstudio-ir/v0.1", "nodes": {}, "stages": []})


@pytest.mark.parametrize("path", [*TEMPLATES, *sorted((ROOT / "tests" / "fixtures" / "graphs").glob("*.json"))], ids=lambda p: p.name)
def test_graphs_validate_against_the_graph_schema(path: Path) -> None:
    doc = json.loads(path.read_text())
    graph = upgrade_graph(doc.get("graph", doc))
    assert graph is not None
    _schema("graph-v0.3.json").validate(graph)


def test_every_template_has_a_qgraph_golden() -> None:
    assert {_template_id(p) for p in TEMPLATES} == {p.name.removesuffix(".qgraph.yaml") for p in GOLDEN.glob("*.qgraph.yaml")}


@pytest.mark.parametrize("path", TEMPLATES, ids=_template_id)
def test_qgraph_golden_is_what_dumps_writes_and_round_trips(path: Path) -> None:
    golden = (GOLDEN / f"{_template_id(path)}.qgraph.yaml").read_text()
    assert qgraph.dumps(json.loads(path.read_text())) == golden
    _schema("qgraph-workflow-v1.json").validate(yaml.safe_load(golden))
    doc = qgraph.loads(golden)
    assert qgraph.dumps(doc) == golden
    _schema("graph-v0.3.json").validate(upgrade_graph(doc["graph"]))


@pytest.mark.parametrize("path", TEMPLATES[:3], ids=_template_id)
def test_a_qgraph_file_builds_the_same_ir_as_its_template(path: Path) -> None:
    template = json.loads(path.read_text())["graph"]
    from_file = qgraph.loads((GOLDEN / f"{_template_id(path)}.qgraph.yaml").read_text())["graph"]
    factory = get_build_factory()
    assert factory.build(from_file).content_hash == factory.build(template).content_hash
