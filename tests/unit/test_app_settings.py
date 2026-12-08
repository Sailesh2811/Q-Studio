"""Settings the person changes in the app: typed fields in settings.toml, validated, written atomically."""

from __future__ import annotations

import tomllib
from pathlib import Path

import pytest
import qstudio_config
from fastapi.testclient import TestClient
from qstudio_config import app_settings
from qstudio_config.app_settings import Field, SettingError


@pytest.fixture
def path(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    p = tmp_path / "cfg" / "settings.toml"
    monkeypatch.setattr(qstudio_config, "settings_path", lambda: p)
    return p


def test_no_file_means_every_default_and_no_url(path: Path) -> None:
    values, problems = app_settings.values()
    assert problems == {} and not path.exists()
    assert values["network.update_url"] == "" and values["updates.channel"] == "stable"
    assert values["extensions.auto_update"] == "notify" and values["extensions.developer_mode"] is False


def test_writing_keeps_the_qstudio_pairs_and_unknown_tables(path: Path) -> None:
    path.parent.mkdir(parents=True)
    path.write_text('QSTUDIO_MENOS_THREADS = "4"\n[someone_else]\nx = [1, 2]\n')
    app_settings.set_values({"updates.channel": "preview", "network.update_url": "https://updates.example.org/studio"})
    doc = tomllib.loads(path.read_text())
    assert doc["QSTUDIO_MENOS_THREADS"] == "4" and doc["someone_else"] == {"x": [1, 2]}
    assert doc["updates"]["channel"] == "preview" and doc["network"]["update_url"] == "https://updates.example.org/studio"
    assert qstudio_config.load_file(path) == {"QSTUDIO_MENOS_THREADS": "4"}  # the QSTUDIO_* reader ignores the tables
    app_settings.set_values({"updates.channel": None})
    assert "channel" not in tomllib.loads(path.read_text()).get("updates", {})


@pytest.mark.parametrize(
    ("key", "value"),
    [
        ("updates.channel", "nightly"),
        ("updates.check_interval_hours", 0),
        ("updates.check_interval_hours", True),
        ("network.update_checks", "yes"),
        ("network.update_url", "http://updates.example.org"),  # plain http only on this computer
        ("network.update_url", "ftp://x"),
        ("network.update_url", "https://a\nb"),
        ("no.such", 1),
    ],
)
def test_bad_values_are_refused_and_nothing_is_written(path: Path, key: str, value: object) -> None:
    with pytest.raises(SettingError):
        app_settings.set_values({"updates.channel": "preview", key: value})
    assert not path.exists()


def test_local_test_registries_are_allowed(path: Path) -> None:
    for url in ("http://127.0.0.1:8765/registry", "file:///home/me/registry", ""):
        assert app_settings.set_values({"network.update_url": url})["network.update_url"] == url


def test_a_bad_value_in_the_file_falls_back_to_the_default_and_says_so(path: Path) -> None:
    path.parent.mkdir(parents=True)
    path.write_text('[updates]\nchannel = "nightly"\n')
    values, problems = app_settings.values()
    assert values["updates.channel"] == "stable" and "nightly" in problems["updates.channel"]


def test_extension_fields_are_namespaced_and_go_with_the_extension(path: Path) -> None:
    good = Field("acme.tool.depth", "integer", 3, "Depth", "How deep", minimum=1)
    bad = Field("network.update_url", "string", "", "x", "x")
    wrong_default = Field("acme.tool.mode", "enum", "z", "Mode", "m", choices=("a", "b"))
    problems = app_settings.register("acme.tool", [good, bad, wrong_default])
    try:
        assert len(problems) == 2 and any("start with its id" in p for p in problems) and any("default" in p for p in problems)
        assert app_settings.set_values({"acme.tool.depth": 5})["acme.tool.depth"] == 5
        assert tomllib.loads(path.read_text())["acme"]["tool"]["depth"] == 5
    finally:
        app_settings.unregister("acme.tool")
    assert "acme.tool.depth" not in {f.key for f in app_settings.fields()}
    assert tomllib.loads(path.read_text())["acme"]["tool"]["depth"] == 5  # the value stays in the file


def test_the_writer_round_trips_awkward_text(path: Path) -> None:
    doc = {"A": 'quote " and \\ and é', "t": {"u": {"v": 1.5, "w": [True, "x"]}}}
    assert tomllib.loads(app_settings.dumps(doc)) == doc


def test_the_api_reads_and_changes_settings(path: Path) -> None:
    from qstudio_api.main import app

    c = TestClient(app)
    got = c.get("/v1/app-settings").json()
    assert got["path"] == str(path) and {f["key"] for f in got["fields"]} >= {"network.update_url", "updates.channel"}
    r = c.put("/v1/app-settings", json={"values": {"updates.check_interval_hours": 6}})
    assert r.status_code == 200 and r.json()["values"]["updates.check_interval_hours"] == 6
    r = c.put("/v1/app-settings", json={"values": {"updates.channel": "nightly"}})
    assert r.status_code == 422 and "stable, preview" in r.json()["detail"]["message"]
    about = c.get("/v1/about").json()
    assert about["product"] == "Qaulium Studio" and about["version"] and about["settings_file"] == str(path)
    assert about["licence"] and "menos" in about["components"]
