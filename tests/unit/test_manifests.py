import json

import jsonschema

from conftest import ROOT
from qstudio_nodes import default_registry
from qstudio_nodes.registry import builtin_manifests


def test_manifests_match_schema() -> None:
    schema = json.loads((ROOT / "schemas" / "node-manifest-v0.5.json").read_text())
    for m in builtin_manifests():
        jsonschema.validate(m, schema)


def test_registry_binds_every_manifest() -> None:
    reg = default_registry()
    for m in builtin_manifests():
        assert reg.get(m["id"]).manifest.id == m["id"]


def test_generated_files_are_current() -> None:
    """schemas/port-compat.json and frontend/src/data/generated/* match the code."""
    import subprocess
    import sys

    proc = subprocess.run([sys.executable, str(ROOT / "scripts" / "export_schemas.py"), "--check"], capture_output=True, text=True)
    assert proc.returncode == 0, proc.stdout


def test_generated_docs_reference_pages_are_current() -> None:
    """docs/reference/*.md are generated from the code (nodes, ports, backends, API)."""
    import subprocess
    import sys

    proc = subprocess.run([sys.executable, str(ROOT / "scripts" / "gen_docs.py"), "--check"], capture_output=True, text=True)
    assert proc.returncode == 0, proc.stdout
