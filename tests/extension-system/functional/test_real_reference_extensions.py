"""The reference extensions, REAL: downloaded from open-vsx.org, installed through the REST API, and run in the real
Node extension host. Nothing here is mocked or hard-coded: if Open VSX or Node is unavailable the tests skip.

What these tests establish (and what they deliberately record as limitations) is summarised in
docs/extension-system/API_COMPATIBILITY.md and KNOWN_LIMITATIONS.md.
"""

from __future__ import annotations

import json
import shutil
import subprocess
from pathlib import Path
from typing import Any

import httpx
import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

REPO = Path(__file__).resolve().parents[3]
PROBE = Path(__file__).parent / "helpers" / "ext_probe.js"
NODE = shutil.which("node")
NPM = shutil.which("npm")
GRANTS = ["network", "process", "workspace.write"]
IDS = {
    "markdownlint": "DavidAnson.vscode-markdownlint",
    "eslint": "dbaeumer.vscode-eslint",
    "npm": "christian-kohler.npm-intellisense",
    "dotnet": "ms-dotnettools.vscode-dotnet-runtime",
    "firefox": "firefox-devtools.vscode-firefox-debug",
    "cpptools_themes": "ms-vscode.cpptools-themes",
}


def _online() -> bool:
    try:
        return httpx.get("https://open-vsx.org/api/-/search?query=markdownlint&size=1", timeout=10).status_code == 200
    except httpx.HTTPError:
        return False


pytestmark = [
    pytest.mark.network,
    pytest.mark.skipif(NODE is None, reason="node is not installed"),
    pytest.mark.skipif(not (REPO / "vscode-host" / "host.js").exists(), reason="vscode-host is missing"),
]


@pytest.fixture(scope="module")
def real(tmp_path_factory: pytest.TempPathFactory) -> dict[str, Any]:
    if not _online():
        pytest.skip("open-vsx.org is not reachable")
    from qstudio_api.vsx_api import make_router

    cfg = tmp_path_factory.mktemp("real-vsx")
    app = FastAPI()
    app.include_router(make_router(cfg), prefix="/v1/vsx")
    client = TestClient(app)
    installed: dict[str, Any] = {}
    for key, ext_id in IDS.items():
        r = client.post("/v1/vsx/install", json={"id": ext_id, "granted": GRANTS, "allowUnsigned": True})
        assert r.status_code == 200, (ext_id, r.text[:300])
        installed[key] = r.json()
    yield {"client": client, "cfg": cfg, "installed": installed}
    client.post("/v1/vsx/host/stop")


def ext_folder(real: dict[str, Any], ext_id: str) -> Path:
    versions = sorted((real["cfg"] / "vsx" / "extensions" / ext_id.lower()).iterdir())
    assert versions, f"{ext_id} has no installed version folder"
    return versions[-1]


def probe(real: dict[str, Any], key: str, tmp: Path, *, sandbox: bool, **extra: str) -> dict[str, Any]:
    argv = [NODE, str(PROBE), "--ext", str(ext_folder(real, IDS[key])), "--ws", str(tmp)]
    for k, v in extra.items():
        argv += [f"--{k}", v]
    if sandbox:
        argv.append("--permission")
    out = subprocess.run(argv, capture_output=True, text=True, timeout=120)
    line = [ln for ln in out.stdout.splitlines() if ln.startswith("{")][-1]
    report = json.loads(line)
    assert "fatal" not in report, report
    return report


# -- installation is real ---------------------------------------------------------------------------------------


def test_every_reference_extension_really_installed_with_a_verified_download(real: dict[str, Any]) -> None:
    for key, body in real["installed"].items():
        steps = {s["step"]: s for s in body["steps"]}
        assert steps["download"]["ok"] and "matches registry" in steps["download"]["detail"] or "sha256=" in steps["download"]["detail"], key
        assert steps["validate"]["ok"] and steps["extract"]["ok"] and steps["register"]["ok"], key
        folder = ext_folder(real, IDS[key])
        assert (folder / "package.json").is_file(), key


def test_details_list_the_permissions_the_ui_will_ask_for_and_only_known_ones(real: dict[str, Any]) -> None:
    from qstudio_ext.vsx.store import PERMISSIONS

    for key in ("markdownlint", "eslint", "npm", "cpptools_themes"):
        d = real["client"].get(f"/v1/vsx/extensions/{IDS[key]}").json()
        assert isinstance(d["permissions"], list), (key, sorted(d))
        assert set(d["permissions"]) <= set(PERMISSIONS), (key, d["permissions"])
        assert d["permissionsFinal"] is True  # installed in this fixture: the scan has run


def test_consent_is_enforced_for_permissions_the_package_needs(tmp_path: Path) -> None:
    if not _online():
        pytest.skip("open-vsx.org is not reachable")
    from qstudio_api.vsx_api import make_router

    app = FastAPI()
    app.include_router(make_router(tmp_path), prefix="/v1/vsx")
    r = TestClient(app).post("/v1/vsx/install", json={"id": IDS["markdownlint"], "granted": [], "allowUnsigned": True})
    assert r.status_code == 403 and r.json()["detail"]["code"] == "permission_required"
    assert set(r.json()["detail"]["missing"]) >= {"process", "workspace.write"}
    assert not (tmp_path / "vsx" / "extensions").exists() or not any((tmp_path / "vsx" / "extensions").iterdir())  # nothing half-installed


# -- markdownlint: through the supervisor, i.e. under the production permission sandbox -------------------------------


def test_markdownlint_runs_in_the_sandboxed_host_and_reports_real_rule_violations(real: dict[str, Any]) -> None:
    c: TestClient = real["client"]
    assert c.post("/v1/vsx/host/start").json()["state"] == "running"
    text = "# Title\n\n\n\nSome text with trailing spaces   \n## Skipped heading level\n\n* item\n- other marker\n\n[empty link]()\n\n```\ncode\n```\n"
    r = c.post("/v1/vsx/language/diagnostics", json={"uri": "file:///workspace/test.md", "languageId": "markdown", "text": text})
    assert r.status_code == 200
    codes = {d["code"] for d in r.json()["diagnostics"]}
    assert {"MD012", "MD009", "MD022", "MD032", "MD004", "MD042", "MD040"} <= codes, codes
    d = next(x for x in r.json()["diagnostics"] if x["code"] == "MD009")
    assert d["range"]["start"]["line"] == 4 and d["severity"] == "warning"  # line 5 (0-based 4) has the trailing spaces
    assert c.get("/v1/vsx/host").json()["state"] == "running"  # an extension never takes the host down


def test_markdownlint_is_clean_on_a_clean_document(real: dict[str, Any]) -> None:
    c: TestClient = real["client"]
    r = c.post("/v1/vsx/language/diagnostics", json={"uri": "file:///workspace/ok.md", "languageId": "markdown", "text": "# Title\n\nA clean paragraph.\n"})
    assert r.status_code == 200 and r.json()["diagnostics"] == []


# -- ESLint: the real extension, its real language server, the real eslint package ----------------------------------


@pytest.fixture(scope="module")
def eslint_workspace(tmp_path_factory: pytest.TempPathFactory) -> Path:
    if NPM is None:
        pytest.skip("npm is not installed")
    ws = tmp_path_factory.mktemp("eslint-ws")
    (ws / "package.json").write_text('{"name":"ws","version":"1.0.0","private":true}')
    out = subprocess.run([NPM, "install", "eslint@9", "@eslint/js@9", "--no-audit", "--no-fund", "--loglevel=error"], cwd=ws, capture_output=True, text=True, timeout=240, shell=False)
    if out.returncode != 0:
        pytest.skip(f"npm install failed (offline?): {out.stderr[:200]}")
    (ws / "eslint.config.js").write_text("const js = require('@eslint/js');\nmodule.exports = [js.configs.recommended, { rules: { eqeqeq: 'error', semi: ['error', 'always'] } }];\n")
    return ws


JS_SAMPLE = "var x = 1\nif (x == 2) { console.log(y) }\nconst unused = 3;\n"


def test_eslint_real_language_server_reports_real_lint_errors(real: dict[str, Any], eslint_workspace: Path) -> None:
    rep = probe(real, "eslint", eslint_workspace, sandbox=False, file="sample.js", lang="javascript", text=JS_SAMPLE)
    assert rep["activate"]["ok"], rep["activate"]
    rules = {d["code"] for d in rep["diagnostics"]}
    assert {"semi", "eqeqeq", "no-undef", "no-unused-vars"} <= rules, rep["diagnostics"]
    semi = next(d for d in rep["diagnostics"] if d["code"] == "semi")
    assert semi["range"]["start"] == {"line": 0, "character": 9} and semi["source"] == "eslint"


def test_eslint_cannot_lint_under_the_os_sandbox_and_says_why(real: dict[str, Any], eslint_workspace: Path) -> None:
    """KNOWN LIMITATION (KNOWN_LIMITATIONS.md): ESLint walks up the directory tree for config, which the permission
    model forbids outside the granted folders. We do NOT widen the sandbox to make it work (rule 16). This test pins the
    behaviour so a change to it is noticed, and checks the failure is reported, not silent."""
    rep = probe(real, "eslint", eslint_workspace, sandbox=True, file="sample.js", lang="javascript", text=JS_SAMPLE, wait="8000")
    assert rep["activate"]["ok"]
    assert rep["diagnostics"] == []
    assert any("restricted" in e or "Access to this API" in e for e in rep["errors"]), rep["errors"]


# -- the other reference extensions -----------------------------------------------------------------------------


def test_cpptools_themes_loads_and_is_classified_supported(real: dict[str, Any], tmp_path: Path) -> None:
    d = real["client"].get(f"/v1/vsx/extensions/{IDS['cpptools_themes']}").json()
    assert d["compat"]["status"] == "supported"
    rep = probe(real, "cpptools_themes", tmp_path, sandbox=True)
    assert rep["activate"]["ok"] and rep["errors"] == [] and rep["unsupported"] == []  # a contributes-only package: nothing to run
    contributed = real["client"].get("/v1/vsx/contributions").json()
    themes = contributed["themes"]
    assert any(t.get("extension", "").lower() == IDS["cpptools_themes"].lower() or "cpptools" in json.dumps(t).lower() for t in themes), themes


def test_npm_intellisense_activates_in_the_sandbox_without_errors(real: dict[str, Any], tmp_path: Path) -> None:
    rep = probe(real, "npm", tmp_path, sandbox=True)
    assert rep["activate"]["ok"], rep["activate"]
    assert rep["errors"] == []


def test_dotnet_install_tool_activates_unsandboxed_and_is_refused_by_the_sandbox(real: dict[str, Any], tmp_path: Path) -> None:
    """KNOWN LIMITATION: the .NET Install Tool's config lookup reads directories above the workspace."""
    open_rep = probe(real, "dotnet", tmp_path, sandbox=False)
    assert open_rep["activate"]["ok"], open_rep["activate"]
    sandboxed = probe(real, "dotnet", tmp_path, sandbox=True)
    assert not sandboxed["activate"]["ok"] and "restricted" in sandboxed["activate"]["message"]


def test_firefox_debug_is_loaded_but_honestly_classified_partial(real: dict[str, Any], tmp_path: Path) -> None:
    d = real["client"].get(f"/v1/vsx/extensions/{IDS['firefox']}").json()
    assert d["compat"]["status"] == "partial"
    assert any("debug" in r.lower() for r in d["compat"]["reasons"])
    rep = probe(real, "firefox", tmp_path, sandbox=True)
    assert rep["activate"]["ok"] and rep["errors"] == []
    # The debugger it contributes is REPORTED (so the UI can say "contributed but not displayed"), and nothing can start
    # a session: vscode.debug.startDebugging is unsupported in the host (vscode-host tests assert it throws).
    debuggers = real["client"].get("/v1/vsx/contributions").json()["debuggers"]
    assert any("firefox" in json.dumps(x).lower() for x in debuggers), debuggers


def test_a_vscode_extension_that_needs_a_newer_api_than_the_host_is_reported_not_hidden(real: dict[str, Any]) -> None:
    d = real["client"].get("/v1/vsx/extensions/ms-edgedevtools.vscode-edge-devtools").json()
    assert d["compat"]["status"] == "unsupported"
    assert any("newer than this host" in r for r in d["compat"]["reasons"])
