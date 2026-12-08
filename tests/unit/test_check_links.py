"""``scripts/check_links.py``: which URLs in the docs are checked as links."""

from __future__ import annotations

import importlib.util
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
_spec = importlib.util.spec_from_file_location("check_links", ROOT / "scripts" / "check_links.py")
assert _spec and _spec.loader
links = importlib.util.module_from_spec(_spec)
sys.modules["check_links"] = links
_spec.loader.exec_module(links)


def test_urls_in_inline_code_are_not_links(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """0.9.0-beta.1: CSP origins written as code (`https://fonts.gstatic.com`) were fetched and failed with 404."""
    (tmp_path / "page.md").write_text(
        "See [the guide](https://docs.example.net/guide) and https://www.python.org/downloads/.\n"
        "`font-src 'self' https://fonts.gstatic.com`, ``https://backboard.railway.com/graphql/v2``\n"
        "and a link after code: `x` https://github.com/astral-sh/uv\n",
        encoding="utf-8",
    )
    monkeypatch.setattr(links, "DOCS", tmp_path)
    found = links.urls()
    assert set(found) == {"https://www.python.org/downloads/", "https://github.com/astral-sh/uv"}
    assert found["https://github.com/astral-sh/uv"] == ["docs/page.md:3"]
