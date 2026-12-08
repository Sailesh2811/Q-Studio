from __future__ import annotations

import copy

import pytest
from qstudio_ext.vsx.manifest import (STUDIO_CATEGORIES, ManifestError, engine_satisfied, map_studio_categories,
                                      npm_dependencies_missing, parse_activation_event, parse_manifest)
from vsxkit import make_manifest


def test_valid_manifest_full():
    m = parse_manifest(make_manifest(
        version="1.2.3-beta.1", repository={"type": "git", "url": "https://x/y"}, license="MIT",
        extensionDependencies=["Pub.Other"], extensionPack=["a.b"], dependencies={"lodash": "^4"},
        capabilities={"untrustedWorkspaces": {"supported": "limited", "description": "x"}},
        contributes={"commands": [{"command": "demo.hi", "title": "Hi"}], "weird": {}}, browser="./web.js"))
    assert m.id == "acme.demo" and m.version == "1.2.3-beta.1"
    assert m.extension_dependencies == ["pub.other"] and m.extension_pack == ["a.b"]
    assert m.repository == "https://x/y" and m.license == "MIT" and m.dependencies == {"lodash": "^4"}
    assert m.unknown_contributes == ["weird"] and any("weird" in w for w in m.warnings)
    assert m.untrusted_workspaces["supported"] == "limited"
    assert m.browser == "web.js" or m.browser == "./web.js"


BAD = [
    ("name", {"name": None}), ("name", {"name": ""}), ("name", {"name": "has space"}), ("name", {"name": 5}),
    ("publisher", {"publisher": None}), ("publisher", {"publisher": "a b"}),
    ("version", {"version": "1.0"}), ("version", {"version": "abc"}), ("version", {"version": None}),
    ("engines", {"engines": None}), ("engines.vscode", {"engines": {}}), ("engines.vscode", {"engines": {"vscode": 3}}),
    ("engines.vscode", {"engines": {"vscode": "garbage"}}),
    ("main", {"main": 7}), ("main", {"main": "../evil.js"}), ("main", {"main": "/abs.js"}), ("main", {"main": "C:/x.js"}),
    ("browser", {"browser": "a/../../b.js"}),
    ("activationEvents", {"activationEvents": "onStartupFinished"}), ("activationEvents[0]", {"activationEvents": [1]}),
    ("contributes", {"contributes": []}),
    ("contributes.configuration.properties", {"contributes": {"configuration": {"properties": []}}}),
    ("dependencies", {"dependencies": {"a": 1}}), ("dependencies", {"dependencies": []}),
    ("extensionDependencies", {"extensionDependencies": "a.b"}),
    ("extensionDependencies[0]", {"extensionDependencies": ["nodot"]}),
    ("extensionDependencies", {"extensionDependencies": ["acme.demo"]}),
    ("extensionPack", {"extensionPack": ["acme.demo"]}),
    ("categories", {"categories": "Other"}), ("categories[0]", {"categories": [3]}),
    ("repository", {"repository": 5}), ("license", {"license": []}),
    ("capabilities", {"capabilities": 1}),
    ("capabilities.untrustedWorkspaces.supported", {"capabilities": {"untrustedWorkspaces": {"supported": "maybe"}}}),
    ("extensionKind", {"extensionKind": ["cloud"]}), ("displayName", {"displayName": 3}),
]


@pytest.mark.parametrize(("field", "patch"), BAD)
def test_invalid_field_is_named(field, patch):
    data = make_manifest()
    for k, v in patch.items():
        if v is None:
            data.pop(k, None)
        else:
            data[k] = copy.deepcopy(v)
    with pytest.raises(ManifestError) as ei:
        parse_manifest(data)
    assert ei.value.field == field, str(ei.value)


def test_not_json_and_not_object():
    with pytest.raises(ManifestError) as ei:
        parse_manifest(b"{nope")
    assert ei.value.field == "package.json"
    with pytest.raises(ManifestError):
        parse_manifest("[1]")
    assert parse_manifest("\ufeff" + '{"name":"a","publisher":"b","version":"1.0.0","engines":{"vscode":"*"}}').id == "b.a"


@pytest.mark.parametrize(("rng", "host", "ok"), [
    ("^1.80.0", "1.100.0", True), ("^1.108.0", "1.100.0", False), ("~1.100.0", "1.100.5", True),
    ("~1.99.0", "1.100.0", False), (">=1.50.0", "1.100.0", True), ("<1.50.0", "1.100.0", False),
    (">=1.50.0 <2.0.0", "1.100.0", True), (">=1.50.0 <1.90.0", "1.100.0", False), ("*", "1.100.0", True),
    ("1.x", "1.100.0", True), ("1.100.0", "1.100.0", True), ("1.99.0", "1.100.0", False),
    ("^1.100.0-insider", "1.100.0", True), (">=1.0.0 || ^2.0.0", "1.100.0", True), ("^0.50.0", "1.100.0", False),
])
def test_engine_ranges(rng, host, ok):
    assert engine_satisfied(rng, host) is ok


def test_engine_incompatibility_flag_and_host_param():
    m = parse_manifest(make_manifest(engines={"vscode": "^1.108.0"}))
    assert m.engine_compatible is False
    assert parse_manifest(make_manifest(engines={"vscode": "^1.108.0"}), host_version="1.110.0").engine_compatible


@pytest.mark.parametrize(("raw", "kind", "arg", "known"), [
    ("*", "*", None, True), ("onStartupFinished", "onStartupFinished", None, True),
    ("onCommand:a.b", "onCommand", "a.b", True), ("onLanguage:python", "onLanguage", "python", True),
    ("workspaceContains:**/*.py", "workspaceContains", "**/*.py", True), ("onView:explorer", "onView", "explorer", True),
    ("onUri", "onUri", None, True), ("onDebug", "onDebug", None, True),
    ("onDebugResolve:node", "onDebugResolve", "node", True), ("onDebugInitialConfigurations", "onDebugInitialConfigurations", None, True),
    ("onFileSystem:sftp", "onFileSystem", "sftp", True), ("onCommand:", "onCommand", "", False),
    ("onSomethingNew:x", "onSomethingNew", None, False),
])
def test_activation_events(raw, kind, arg, known):
    ev = parse_activation_event(raw)
    assert (ev.kind, ev.known) == (kind, known)
    if known and arg is not None:
        assert ev.arg == arg


def test_unknown_activation_event_is_warning_not_error():
    m = parse_manifest(make_manifest(activationEvents=["onSomethingNew:x", "onCommand:a"]))
    assert any("onSomethingNew" in w for w in m.warnings)


def test_effective_events_derive_from_contributions():
    m = parse_manifest(make_manifest(activationEvents=None, contributes={
        "commands": [{"command": "c.one", "title": "x"}], "languages": [{"id": "foo"}],
        "views": {"explorer": [{"id": "v1", "name": "V"}]}}))
    assert {"onCommand:c.one", "onLanguage:foo", "onView:v1"} <= set(m.effective_activation_events)


def test_npm_deps_recorded_not_installed(tmp_path):
    m = parse_manifest(make_manifest(dependencies={"left-pad": "1", "other": "2"}))
    assert npm_dependencies_missing(m, tmp_path) == ["left-pad", "other"]
    (tmp_path / "node_modules" / "left-pad").mkdir(parents=True)
    (tmp_path / "node_modules" / "left-pad" / "package.json").write_text("{}")
    assert npm_dependencies_missing(m, tmp_path) == ["other"]
    assert not (tmp_path / "node_modules" / "other").exists()


def test_studio_categories_cover_20_and_mapping():
    assert len(STUDIO_CATEGORIES) == 20 and len(set(STUDIO_CATEGORIES)) == 20
    assert map_studio_categories(["Programming Languages"], [], None, "") == ["Programming Languages"]
    assert "Linters" in map_studio_categories(["Linters"], ["markdown"], None, "markdownlint")
    assert "Markdown" in map_studio_categories(["Linters"], ["markdown"], None, "markdownlint")
    assert map_studio_categories(["Other"], [], None, "") == ["Developer Utilities"]
    assert "Quantum Computing" in map_studio_categories([], ["qiskit"], None, "")
    assert "Container Development" in map_studio_categories(["Other"], ["docker"], None, "")
    assert "Themes" in map_studio_categories([], [], {"themes": [{}]}, "")
    assert "Debuggers" in map_studio_categories([], [], {"debuggers": [{}]}, "")
    assert all(c in STUDIO_CATEGORIES for c in map_studio_categories(["Azure", "AI", "Notebooks"], ["sql"], None, "aws"))
    assert len(map_studio_categories(["Linters", "Formatters", "Themes", "Debuggers"], [], None, "")) <= 3
