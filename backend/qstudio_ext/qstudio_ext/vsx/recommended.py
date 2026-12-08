"""The curated recommendation list (``config/vsx_recommended.yaml``): ids and reasons only.

Everything a person sees about a recommended extension (name, version, ratings, downloads, licence, compatibility) is
fetched live from the registry by the API; this module only reads and VALIDATES the curation file. A malformed file is an
error with the problem named, never silently ignored.
"""

from __future__ import annotations

import re
from pathlib import Path
from typing import Any

import yaml

from .manifest import STUDIO_CATEGORIES

FILE_NAME = "vsx_recommended.yaml"
_ID = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_-]{0,63}\.[A-Za-z0-9][A-Za-z0-9_.-]{0,127}$")
MAX_PER_CATEGORY = 40
MAX_WHY = 200


class RecommendedError(ValueError):
    """The curation file cannot be used; the message names the problem."""


def find_config(start: Path | None = None) -> Path | None:
    """``config/vsx_recommended.yaml`` next to the running code, searching upwards like the other config files."""
    for base in (Path.cwd(), *(start or Path(__file__)).resolve().parents):
        candidate = base / "config" / FILE_NAME
        if candidate.is_file():
            return candidate
    return None


def parse(text: str, where: str = FILE_NAME) -> dict[str, list[dict[str, str]]]:
    try:
        doc = yaml.safe_load(text)
    except yaml.YAMLError as exc:
        raise RecommendedError(f"{where}: not valid YAML: {exc}") from exc
    if not isinstance(doc, dict) or not isinstance(doc.get("categories"), dict):
        raise RecommendedError(f"{where}: needs a top-level 'categories' mapping")
    out: dict[str, list[dict[str, str]]] = {}
    for category, entries in doc["categories"].items():
        if category not in STUDIO_CATEGORIES:
            raise RecommendedError(f"{where}: {category!r} is not one of the Studio categories")
        if not isinstance(entries, list):
            raise RecommendedError(f"{where}: {category}: must be a list")
        if len(entries) > MAX_PER_CATEGORY:
            raise RecommendedError(f"{where}: {category}: at most {MAX_PER_CATEGORY} entries")
        seen: set[str] = set()
        rows: list[dict[str, str]] = []
        for i, entry in enumerate(entries):
            if not isinstance(entry, dict) or not isinstance(entry.get("id"), str) or not isinstance(entry.get("why"), str):
                raise RecommendedError(f"{where}: {category}[{i}]: each entry needs text 'id' and 'why'")
            ext_id, why = entry["id"].strip(), entry["why"].strip()
            if not _ID.match(ext_id):
                raise RecommendedError(f"{where}: {category}[{i}]: {ext_id!r} is not a publisher.name id")
            if not why or len(why) > MAX_WHY:
                raise RecommendedError(f"{where}: {category}[{i}]: 'why' must be 1 to {MAX_WHY} characters")
            if ext_id.lower() in seen:
                raise RecommendedError(f"{where}: {category}: {ext_id} is listed twice")
            seen.add(ext_id.lower())
            rows.append({"id": ext_id, "why": why})
        out[category] = rows
    return out


def load(path: Path | None = None) -> dict[str, list[dict[str, str]]]:
    path = path or find_config()
    if path is None:
        raise RecommendedError(f"config/{FILE_NAME} was not found")
    return parse(Path(path).read_text(encoding="utf-8"), str(path))


def ids_for(table: dict[str, list[dict[str, str]]], category: str | None, limit: int = 60) -> list[dict[str, Any]]:
    """The entries to show: one category, or (no category) every category's first entries, de-duplicated."""
    if category:
        return [{**e, "category": category} for e in table.get(category, [])]
    seen: set[str] = set()
    out: list[dict[str, Any]] = []
    for cat, rows in table.items():
        for e in rows:
            if e["id"].lower() not in seen:
                seen.add(e["id"].lower())
                out.append({**e, "category": cat})
    return out[:limit]
