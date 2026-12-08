"""Editor calls (formatters, linters) go through the command route with {"text", "language"}: declared, active, bounded."""

from __future__ import annotations

from test_ext_api import api, put  # noqa: F401
from extkit import qext, signing  # noqa: F401

URL = "/v1/extensions/acme.tools/commands/acme.tools.hello"


def test_text_call_round_trips(api, tmp_path, signing) -> None:  # noqa: F811
    put(api, qext(tmp_path / "1", signing))
    r = api.post(URL, json={"payload": {"text": "x = 1\n", "language": "python"}})
    assert r.status_code == 200 and r.json()["value"]["echo"] == {"text": "x = 1\n", "language": "python"}


def test_text_over_one_megabyte_is_refused(api, tmp_path, signing) -> None:  # noqa: F811
    put(api, qext(tmp_path / "1", signing))
    r = api.post(URL, json={"payload": {"text": "a" * (1024 * 1024 + 1), "language": "python"}})
    assert r.status_code == 413 and r.json()["detail"]["code"] == "too_large"
    assert api.post(URL, json={"payload": {"text": "a" * 1024, "language": "python"}}).status_code == 200


def test_only_declared_commands_of_active_extensions(api, tmp_path, signing) -> None:  # noqa: F811
    put(api, qext(tmp_path / "1", signing))
    body = {"payload": {"text": "x", "language": "python"}}
    assert api.post("/v1/extensions/acme.tools/commands/acme.tools.nope", json=body).status_code == 404
    api.post("/v1/extensions/acme.tools/disable", json={})
    assert api.post(URL, json=body).status_code == 409
