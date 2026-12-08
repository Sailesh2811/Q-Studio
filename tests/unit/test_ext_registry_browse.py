"""Registry browse rows: contribution kinds and search text (additive fields of GET /v1/registry)."""

from __future__ import annotations

from qstudio_ext.registry import contribution_kinds, search_text


def test_contribution_kinds_from_entry_or_latest_version() -> None:
    assert contribution_kinds({"contributes": {"themes": [{"id": "x"}], "commands": [], "snippets": [1]}}) == ["snippets", "themes"]
    assert contribution_kinds({"contributes": ["linters", "linters", "themes"]}) == ["linters", "themes"]
    assert contribution_kinds({"versions": [{"version": "1"}, {"version": "2", "contributes": {"formatters": [1]}}]}) == ["formatters"]


def test_contribution_kinds_never_guesses() -> None:
    assert contribution_kinds({"id": "a", "versions": []}) == []
    assert contribution_kinds({"contributes": "themes"}) == []


def test_search_text_covers_id_name_publisher_description_categories() -> None:
    t = search_text({"id": "Acme.Dark", "displayName": "Dark Pack", "publisher": "Zed Co", "description": "night colours", "categories": ["Themes"]})
    for word in ("acme.dark", "dark pack", "zed co", "night", "themes"):
        assert word in t
    assert search_text({"id": "a", "publisher": None, "categories": None}) == "a"
