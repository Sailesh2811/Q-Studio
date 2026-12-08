"""Contract checks BETWEEN the frontend and the backend of the VS Code extension system.

These exist because a real run of the UI against the real backend found the two sides disagreeing: the install dialog
offered a permission (`workspace.read`) that the backend does not know, so every install from the UI was refused.
"""

from __future__ import annotations

import re
from pathlib import Path

REPO = Path(__file__).resolve().parents[3]
MODEL = REPO / "frontend" / "src" / "components" / "extensions" / "vsx" / "model.ts"
CLIENT = REPO / "frontend" / "src" / "lib" / "api" / "vsx.ts"


def _frontend_permissions() -> list[str]:
    src = MODEL.read_text(encoding="utf-8")
    block = re.search(r"export const ALL_PERMISSIONS = \[(.*?)\];", src, re.S)
    assert block, "ALL_PERMISSIONS not found in model.ts"
    return re.findall(r'"([a-z.]+)"', block.group(1))


def test_the_ui_only_ever_asks_for_permissions_the_backend_knows() -> None:
    from qstudio_ext.vsx.store import PERMISSIONS

    ui = _frontend_permissions()
    assert ui, "the fallback list is empty"
    unknown = [p for p in ui if p not in PERMISSIONS]
    assert not unknown, f"the install dialog would ask for {unknown}, which the backend refuses as unknown permissions"
    assert set(ui) == set(PERMISSIONS), "the fallback list must be every permission the backend has (nothing hidden)"


def test_every_permission_the_backend_can_report_is_described_to_the_person() -> None:
    from qstudio_ext.vsx.store import PERMISSIONS

    src = MODEL.read_text(encoding="utf-8")
    for p in PERMISSIONS:
        assert f'"{p}": {{' in src or f'id: "{p}"' in src, f"model.ts has no plain-language description for {p}"


def test_the_client_reads_the_fields_of_the_permission_required_error() -> None:
    """403 permission_required carries `missing` and `requested`; the UI re-asks consent from `missing`."""
    from qstudio_ext.vsx.store import VsxError  # noqa: F401  (the class that produces the error)

    src = CLIENT.read_text(encoding="utf-8")
    assert "d.missing" in src and "missing: string[]" in src


def test_the_backend_error_really_has_those_fields(tmp_path: Path) -> None:
    from fastapi import FastAPI
    from fastapi.testclient import TestClient

    from qstudio_api.vsx_api import make_router
    from vsxkit import build_vsix, make_manifest

    # A package whose code needs the network and child processes, offered through VSIX import.
    js = "const cp = require('child_process'); const http = require('http'); exports.activate = () => {};\n"
    vsix = build_vsix(make_manifest(name="needy", publisher="acme"), js=js)
    app = FastAPI()
    app.include_router(make_router(tmp_path), prefix="/v1/vsx")
    r = TestClient(app).post("/v1/vsx/install-vsix", files={"file": ("needy.vsix", vsix, "application/octet-stream")}, data={"granted": "[]"})
    assert r.status_code == 403, r.text[:300]
    detail = r.json()["detail"]
    assert detail["code"] == "permission_required"
    assert isinstance(detail["missing"], list) and detail["missing"], detail
    assert set(detail["missing"]) <= {"network", "process", "workspace.write"}
    assert isinstance(detail["requested"], dict)
