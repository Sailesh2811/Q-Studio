"""Phase 2.0 M6: the builder's round-trip fixture is what the Python side writes.

``frontend/src/lib/__tests__/fixtures/scenario-roundtrip.json`` holds scenario records in block form with
the block map ``qstudio_physics.scenario_map.to_map`` writes for them, and the templates. The builder's
vitest reads it (TypeScript ``fromRecord``/``toRecord`` must give the same map); this test regenerates it
and fails when it drifts. Accept a deliberate change with ``QSTUDIO_UPDATE_FIXTURES=1``.
"""

from __future__ import annotations

import json
import os

from conftest import ROOT
from physicskit import cavity_scenario, channel_scenario, species_channel_scenario, thermal_cavity_scenario
from qstudio.qgraph import dumps, loads
from qstudio_physics.builder import TEMPLATES
from qstudio_physics.scenario_map import to_map

FIXTURE = ROOT / "frontend/src/lib/__tests__/fixtures/scenario-roundtrip.json"


def build() -> dict:
    from qstudio_physics.cases import cube_scenario

    blocks = {"cavity": cavity_scenario(12), "channel": channel_scenario(), "species": species_channel_scenario(), "thermal": thermal_cavity_scenario(10)}
    # 3D (Phase 2.1): a lid-driven cube, whose front and back walls stay plain blocks beside the map
    blocks["cube"] = cube_scenario("lid_driven_cavity_3d", 6, {"Re": 100}, {"max_steps": 100})
    out = {"pairs": [{"name": k, "blocks": v, "map": to_map(v)} for k, v in blocks.items()], "templates": {k: t["scenario"] for k, t in TEMPLATES.items()}}
    # what .qgraph.yaml gives back for each template (the loads side of the round trip)
    out["qgraph"] = {k: loads(dumps({"nodes": [{"id": "sim", "type": "lbm_flow", "params": {"scenario": t["scenario"]}}], "edges": []}))["graph"]["nodes"][0]["params"]["scenario"] for k, t in TEMPLATES.items()}
    return out


def test_the_builder_fixture_is_current() -> None:
    text = json.dumps(build(), indent=1, sort_keys=True, ensure_ascii=False) + "\n"
    if os.environ.get("QSTUDIO_UPDATE_FIXTURES") == "1":
        FIXTURE.write_text(text, encoding="utf-8")
    assert FIXTURE.exists(), "run with QSTUDIO_UPDATE_FIXTURES=1 to write the fixture"
    assert FIXTURE.read_text(encoding="utf-8") == text, "stale: run with QSTUDIO_UPDATE_FIXTURES=1"
