"""examples/hello-extension is a real, tested .qext: it installs, its command runs in its own process on the
open workflow, and its answer is the compile Studio itself makes."""

from __future__ import annotations

import json
from pathlib import Path

import pytest
from extkit import signing  # noqa: F401

from qaulium_sdk import qeg
from qstudio_config import app_settings
from qstudio_ext import package
from qstudio_ext.service import Supervisor
from qstudio_ext.store import Activation, Store

ROOT = Path(__file__).resolve().parents[2]
EXAMPLE = ROOT / "examples" / "hello-extension"
GHZ = json.loads((ROOT / "templates" / "workflows" / "ghz-state.qstudio.json").read_text())["graph"]


def test_the_example_manifest_is_clean() -> None:
    from qstudio_ext.manifest import parse

    files = {p.relative_to(EXAMPLE).as_posix() for p in EXAMPLE.rglob("*") if p.is_file() and "__pycache__" not in p.parts}
    m = parse(json.loads((EXAMPLE / "extension.json").read_text()), files=files)
    assert m.rejected == [] and m.warnings == []
    assert set(m.contributes) == {"commands", "views", "menus", "keybindings", "statusBar", "settings"}


def test_it_installs_and_summarises_the_real_compile(tmp_path: Path, signing: bytes, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("HOME", str(tmp_path / "home"))  # the service process reads its settings from here too
    monkeypatch.setenv("USERPROFILE", str(tmp_path / "home"))  # Windows ignores HOME: without this the test writes the real settings.toml
    store = Store(tmp_path / "exts")
    sup = Supervisor(store)
    pkg = package.read(package.build(EXAMPLE, private_key_pem=signing))
    store.install(pkg, granted=pkg.manifest.permissions, activation=Activation(check=lambda i, f, m: sup.activate_check(i, f, m)))
    try:
        out = sup.call("examples.hello", "hello_ext.main:summarize", {"workflow": {"id": "w1", "name": "GHZ state", "graph": GHZ}})
        got = out["value"]
        assert got["target"] == "backend:menos" and out["logs"][0]["text"].startswith("compiled 'GHZ state'")
        direct = qeg.observe(GHZ, "backend:menos", snapshots=False)["stages"][0]
        st = got["stages"][0]
        assert st["compiled"] == direct["compiled"]["metrics"] and st["source"] == direct["source"]["metrics"]
        # The extension's own setting changes the target: an IBM device snapshot needs its basis and coupling.
        app_settings.register("examples.hello", [app_settings.Field("examples.hello.target", "string", "backend:menos", "Target", "")])
        app_settings.set_values({"examples.hello.target": "sdk:fake_manila"})
        got = sup.call("examples.hello", "hello_ext.main:summarize", {"workflow": {"id": "w1", "name": "GHZ state", "graph": GHZ}})["value"]
        assert got["target"] == "sdk:fake_manila"
        assert "BasisTranslator" in got["stages"][0]["passes_that_changed_the_circuit"]
    finally:
        sup.stop_all()
        app_settings.unregister("examples.hello")
