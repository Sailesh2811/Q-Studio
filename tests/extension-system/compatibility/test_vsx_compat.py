from __future__ import annotations

import json
import shutil
import subprocess
from pathlib import Path

import pytest
from qstudio_ext.vsx import compat as C
from qstudio_ext.vsx.manifest import parse_manifest
from vsxkit import make_manifest

REPO = Path(__file__).resolve().parents[3]


def ext(tmp_path: Path, js: str, **mf) -> tuple[Path, object]:
    m = make_manifest(**mf)
    (tmp_path / "package.json").write_text(json.dumps(m))
    if m.get("main"):
        (tmp_path / m["main"].lstrip("./")).write_text(js)
    return tmp_path, parse_manifest(m)


def test_table_values_valid_and_core_members_present():
    assert set(C.SUPPORTED_API.values()) <= {"full", "partial", "unsupported"}
    assert C.SUPPORTED_API["commands.registerCommand"] == "full"
    assert C.SUPPORTED_API["window.createWebviewPanel"] == "unsupported"
    assert C.SUPPORTED_API["Uri"] == "full"
    for k in ("languages.createDiagnosticCollection", "window.createOutputChannel", "workspace.getConfiguration"):
        assert C.SUPPORTED_API[k] == "full"


def test_scan_namespaced_alias_destructured_and_ns_alias():
    used, dyn = C.scan_source("""
      const vscode = require('vscode');
      vscode.commands.registerCommand('a', f); vscode.window.showInformationMessage('x'); new vscode.Position(1,2);
      const w = vscode.window; w.createOutputChannel('x');
      const { workspace, Uri } = require('vscode'); workspace.getConfiguration('a'); Uri.file('x');
    """)
    assert {"commands.registerCommand", "window.showInformationMessage", "Position", "window.createOutputChannel",
            "workspace.getConfiguration", "Uri"} <= used and not dyn


def test_scan_bundler_aliases_and_imports():
    used, _ = C.scan_source("var vscode_1 = require('vscode'); vscode_1.languages.registerHoverProvider(a,b);"
                            " var import_vscode = __toESM(require('vscode')); import_vscode.window.createWebviewPanel(1);"
                            " import { debug as d } from 'vscode'; d.startDebugging(1)")
    assert {"languages.registerHoverProvider", "window.createWebviewPanel", "debug.startDebugging"} <= used


def test_dynamic_access_flagged():
    _, dyn = C.scan_source("const vscode = require('vscode'); const k='window'; vscode[k].showErrorMessage('x')")
    assert dyn
    _, dyn2 = C.scan_source("const vscode = require('vscode'); Object.keys(vscode)")
    assert dyn2


def test_supported_extension(tmp_path):
    d, m = ext(tmp_path, "const vscode=require('vscode'); vscode.commands.registerCommand('a',()=>{}); vscode.window.showInformationMessage('x');")
    r = C.analyze(m, d)
    assert r["status"] == "supported" and r["unsupportedApis"] == [] and r["permissions"] == []


def test_partial_with_unsupported_api(tmp_path):
    js = ("const vscode=require('vscode'); vscode.commands.registerCommand('a',f); vscode.window.showInformationMessage(1);"
          "vscode.workspace.getConfiguration(); vscode.languages.createDiagnosticCollection(); vscode.window.createOutputChannel('x');"
          "vscode.window.createWebviewPanel('a','b',1,{});")
    d, m = ext(tmp_path, js)
    r = C.analyze(m, d)
    assert r["status"] == "partial" and r["unsupportedApis"] == ["window.createWebviewPanel"]


def test_mostly_unsupported_is_unsupported(tmp_path):
    d, m = ext(tmp_path, "const vscode=require('vscode'); vscode.debug.startDebugging(1,2); vscode.tasks.executeTask(3);"
                         "vscode.scm.createSourceControl('x');")
    assert C.analyze(m, d)["status"] == "unsupported"


def test_unknown_namespace_member_unsupported(tmp_path):
    d, m = ext(tmp_path, "const vscode=require('vscode'); vscode.window.showInformationMessage(1); vscode.window.madeUpThing();")
    assert "window.madeUpThing" in C.analyze(m, d)["unsupportedApis"]


def test_browser_only_unsupported(tmp_path):
    d, m = ext(tmp_path, "", main=None, browser="./web.js")
    r = C.analyze(m, d)
    assert r["status"] == "unsupported" and any("browser" in x for x in r["reasons"])


def test_native_node_module_unsupported(tmp_path):
    d, m = ext(tmp_path, "const vscode=require('vscode');")
    (d / "build").mkdir()
    (d / "build" / "addon.node").write_bytes(b"MZ")
    r = C.analyze(m, d)
    assert r["status"] == "unsupported" and any(".node" in x or "native" in x for x in r["reasons"])


def test_declarative_extension_supported(tmp_path):
    d, m = ext(tmp_path, "", main=None, contributes={"themes": [{"label": "T", "path": "./t.json"}]})
    assert C.analyze(m, d)["status"] == "supported"


def test_missing_main_file(tmp_path):
    m = parse_manifest(make_manifest())
    r = C.analyze(m, tmp_path)
    assert r["status"] == "unsupported" and any("not found" in x for x in r["reasons"])


def test_engine_too_new(tmp_path):
    d, m = ext(tmp_path, "const vscode=require('vscode');", engines={"vscode": "^1.200.0"})
    assert C.analyze(m, d)["status"] == "unsupported"


def test_webview_debugger_languageclient_facts(tmp_path):
    d, m = ext(tmp_path, "const vscode=require('vscode'); vscode.commands.registerCommand('a',f);",
               contributes={"debuggers": [{"type": "x"}], "customEditors": [{"viewType": "v"}]},
               dependencies={"vscode-languageclient": "^9"}, extensionKind=["ui"])
    r = C.analyze(m, d)
    assert r["status"] in ("partial", "unsupported") and "process" in r["permissions"]
    text = " ".join(r["reasons"])
    assert "debug" in text and "webview" in text.lower() and "language-server" in text and "extensionKind" in text


def test_permissions_detected(tmp_path):
    js = ("const vscode=require('vscode'); const https=require('node:https'); const cp=require('child_process');"
          "const fs=require('fs'); fs.writeFileSync('a','b'); cp.execFile('x'); vscode.workspace.fs.writeFile(u,b);")
    d, m = ext(tmp_path, js)
    assert C.analyze(m, d)["permissions"] == ["network", "process", "workspace.write"]


def test_follows_relative_requires(tmp_path):
    (tmp_path / "lib").mkdir()
    (tmp_path / "lib" / "util.js").write_text("const vscode=require('vscode'); vscode.window.createWebviewPanel(1);")
    d, m = ext(tmp_path, "const u=require('./lib/util'); const vscode=require('vscode'); vscode.commands.registerCommand('a',f);")
    r = C.analyze(m, d)
    assert "window.createWebviewPanel" in r["usedApis"] and r["filesScanned"] == 2


def test_dynamic_access_makes_status_unknown(tmp_path):
    d, m = ext(tmp_path, "const vscode=require('vscode'); vscode[x].y(); vscode.commands.registerCommand('a',f);")
    r = C.analyze(m, d)
    assert r["status"] == "unknown" and r["dynamicAccess"]


def test_no_package_dir_gives_unknown():
    r = C.analyze(parse_manifest(make_manifest()), None)
    assert r["status"] == "unknown"


def test_path_escape_in_main_not_followed(tmp_path):
    inner = tmp_path / "e"
    inner.mkdir()
    (tmp_path / "outside.js").write_text("vscode.debug.startDebugging()")
    m = parse_manifest(make_manifest())
    (inner / "extension.js").write_text("require('../outside.js')")
    assert "debug.startDebugging" not in C.scan_extension(inner, m).used


@pytest.mark.skipif(not (REPO / "vscode-host" / "test" / "print-support.js").exists() or shutil.which("node") is None,
                    reason="vscode-host/test/print-support.js not present yet")
def test_table_identical_to_node_host():
    script = REPO / "vscode-host" / "test" / "print-support.js"
    out = subprocess.run(["node", str(script)], capture_output=True, text=True, timeout=30)
    assert out.returncode == 0, out.stderr
    assert json.loads(out.stdout) == C.SUPPORTED_API
