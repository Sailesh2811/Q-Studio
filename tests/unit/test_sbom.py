"""scripts/sbom.py: licence classification, grouping, NOTICE rendering (no Docker, no network)."""

from __future__ import annotations

import importlib.util
import json
import sys
from email.message import Message
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]


def _load():
    spec = importlib.util.spec_from_file_location("qstudio_sbom_script", ROOT / "scripts" / "sbom.py")
    assert spec and spec.loader
    mod = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = mod
    spec.loader.exec_module(mod)
    return mod


sbom = _load()
C = sbom.Component


@pytest.mark.parametrize(
    ("expr", "kind"),
    [
        ("MIT", "permissive"),
        ("Apache-2.0", "permissive"),
        ("BSD-3-Clause AND 0BSD AND MIT AND Zlib AND CC0-1.0", "permissive"),
        ("LGPL-3.0-only", "weak"),
        ("MPL-2.0", "weak"),
        ("GPL-2.0-only", "strong"),
        ("AGPL-3.0", "strong"),
        ("GPL-3.0-or-later WITH GCC-exception-3.1", "weak"),
        ("MIT OR GPL-2.0", "permissive"),
        ("MPL-2.0 AND (Apache-2.0 OR MIT)", "weak"),
        ("(Apache-2.0 OR MIT) AND GPL-2.0", "strong"),
        ("LGPL-2.1 OR GPL-2.0", "weak"),
        ("Public Domain OR BSD OR GNU General Public License (GPL)", "permissive"),
        ("UNKNOWN", "unknown"),
        ("", "unknown"),
    ],
)
def test_classify(expr: str, kind: str) -> None:
    assert sbom.classify(expr) == kind


def _md(**fields: object) -> Message:
    m = Message()
    for key, value in fields.items():
        for v in value if isinstance(value, list) else [value]:
            m[key.replace("_", "-")] = str(v)
    return m


def test_python_license_prefers_expression_then_short_text_then_classifiers() -> None:
    assert sbom.python_license(_md(License_Expression="Apache-2.0", License="MIT")) == "Apache-2.0"
    assert sbom.python_license(_md(License="Apache License, Version 2.0")) == "Apache-2.0"
    # A full licence text or an uninformative label falls through to the classifiers.
    long_text = "Copyright (c) 2001 Somebody\nRedistribution and use ..."
    assert sbom.python_license(_md(License=long_text, Classifier=["License :: OSI Approved :: BSD License"])) == "BSD"
    two = ["License :: OSI Approved :: Apache Software License", "License :: OSI Approved :: BSD License"]
    assert sbom.python_license(_md(License="Dual License", Classifier=two)) == "Apache-2.0 OR BSD"
    assert sbom.python_license(_md()) == "UNKNOWN"


def test_cdx_license_reads_ids_names_and_expressions() -> None:
    assert sbom.cdx_license({"licenses": [{"license": {"id": "GPL-2.0-only"}}, {"license": {"name": "LGPL-2.1"}}]}) == "GPL-2.0-only AND LGPL-2.1"
    assert sbom.cdx_license({"licenses": [{"expression": "MIT OR Apache-2.0"}]}) == "MIT OR Apache-2.0"
    assert sbom.cdx_license({}) == "UNKNOWN"


def test_group_sorts_licences_and_members() -> None:
    grouped = sbom.group([C("zeta", "1", "MIT", "pypi"), C("Alpha", "2", "MIT", "pypi"), C("beta", "1", "Apache-2.0", "pypi")])
    assert list(grouped) == ["Apache-2.0", "MIT"]
    assert [c.name for c in grouped["MIT"]] == ["Alpha", "zeta"]


def test_unexplained_copyleft_is_reported_unless_documented(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(sbom, "COPYLEFT_USES", {"psycopg": "imported unmodified", "os:web": "base OS"})
    comps = [
        C("psycopg", "3", "LGPL-3.0-only", "pypi"),
        C("newgpl", "1", "GPL-3.0", "pypi"),
        C("busybox", "1.37", "GPL-2.0-only", "os"),
        C("left-pad", "1", "MIT", "npm"),
    ]
    assert [c.name for c in sbom.unexplained(comps, "web")] == ["newgpl"]
    # The same OS package in an image without an os:<role> entry is not explained.
    assert [c.name for c in sbom.unexplained(comps, "logs")] == ["newgpl", "busybox"]


def test_every_copyleft_dependency_in_notice_is_explained() -> None:
    notice = (ROOT / "NOTICE").read_text()
    assert "NOT EXPLAINED" not in notice
    assert "All rights reserved" in (ROOT / "LICENSE").read_text()


def test_npm_components_ship_only_non_dev_and_skip_our_packages(tmp_path: Path) -> None:
    lock = {
        "lockfileVersion": 3,
        "packages": {
            "": {"name": "app"},
            "../packages/q-orbs": {"name": "@qstudio/q-orbs"},
            "node_modules/@qstudio/q-orbs": {"resolved": "../packages/q-orbs", "link": True},
            "node_modules/react": {"version": "19.2.1", "license": "MIT"},
            "node_modules/vitest": {"version": "5.0.0", "license": "MIT", "dev": True},
            "node_modules/a/node_modules/b": {"version": "1.0.0"},
        },
    }
    path = tmp_path / "package-lock.json"
    path.write_text(json.dumps(lock))
    assert [(c.name, c.license) for c in sbom.npm_components(path)] == [("b", "UNKNOWN"), ("react", "MIT")]
    import re

    assert [c.name for c in sbom.npm_components(path, re.compile("vitest"))] == ["vitest"]


def test_shipped_python_evaluates_markers_for_the_linux_image() -> None:
    export = "\n".join([
        "anyio==4.15.1",
        "colorama==0.4.6 ; sys_platform == 'win32'",
        "uvloop==0.22.0 ; sys_platform != 'win32'",
        "    # via typer",
        "-e ./backend/qstudio_api",
    ])
    assert sbom.shipped_python(export) == [("anyio", "4.15.1"), ("uvloop", "0.22.0")]


def test_image_report_splits_os_packages_from_language_packages() -> None:
    doc = {
        "components": [
            {"type": "operating-system", "name": "alpine", "version": "3.22"},
            {"type": "library", "name": "busybox", "version": "1.37.0-r20", "licenses": [{"license": {"id": "GPL-2.0-only"}}], "properties": [{"name": "aquasecurity:trivy:PkgType", "value": "alpine"}]},
            {"type": "library", "name": "github.com/caddyserver/caddy/v2", "version": "v2.11.7", "properties": [{"name": "aquasecurity:trivy:PkgType", "value": "gobinary"}]},
        ]
    }
    rep = sbom.image_report("web", "qstudio-web:dev", doc)
    assert [c.name for c in rep.os_components] == ["busybox"]
    assert [(c.name, c.ecosystem) for c in rep.other] == [("github.com/caddyserver/caddy/v2", "gobinary")]
    text = sbom.render_images([rep])
    assert text.startswith(sbom.IMAGES_BEGIN) and text.endswith(sbom.IMAGES_END)
    assert "- copyleft (GPL family, at least in part): busybox" in text
    assert "Base OS: alpine 3.22." in text
    assert "base OS of the web image (1 packages: busybox)" in text


def test_render_deps_lists_copyleft_first_and_groups_by_licence() -> None:
    text = sbom.render_deps({"Python": [C("psycopg", "3.3.6", "LGPL-3.0-only", "pypi"), C("fastapi", "0.1", "MIT", "pypi")]})
    assert text.startswith(sbom.DEPS_BEGIN) and text.endswith(sbom.DEPS_END)
    assert text.index("## Copyleft components") < text.index("## Python (2 packages)")
    assert "- psycopg 3.3.6 (LGPL-3.0-only; Python):" in text
    assert "### MIT (1)\nfastapi 0.1" in text


def test_role_of_image_refs() -> None:
    assert sbom.role_of("qstudio-api:dev") == "api"
    assert sbom.role_of("ghcr.io/qauliumai/qstudio-railway-web:0.9.0") == "web"
    assert sbom.role_of("qstudio-sandbox:latest") == "sandbox"
    assert sbom.role_of("qstudio-railway-worker-sim:release") == "api"
    assert sbom.role_of("qstudio-railway-scheduler:release") == "api"
