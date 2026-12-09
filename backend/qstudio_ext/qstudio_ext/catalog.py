"""The Extensions marketplace catalog: what can be installed here, searched, filtered, sorted and installed.

The catalog is built from the extension packages themselves (``bundled.listing``: the installation's
bundled packages, or the first-party folders in a source checkout). Nothing is typed in a second place:

* name, publisher, version, categories, permissions and dependencies come from ``extension.json``;
* keywords, supported languages, features, technical specifications and previews come from the
  extension's own ``catalog.json``;
* release notes and the version history come from its ``CHANGELOG.md``;
* category and language *counts* are computed from the entries (``facets``), never stored.

Downloads, ratings and reviews exist only when a real source reports them. This catalog has none, so those
fields are ``None`` and the interface says "not available"; sorting by them puts entries without a value
last and says so. No number is made up.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Any

from . import bundled, package
from .categories import CATEGORIES, unknown
from .manifest import PERMISSIONS
from .semver import SemverError, Version, satisfies

SORTS = ("relevance", "downloads", "rating", "updated", "name")
SECTIONS = ("all", "recommended", "popular", "recent", "installed", "disabled", "builtin")
_HEADING = re.compile(r"^##\s+v?(\d+\.\d+\.\d+[0-9A-Za-z.+-]*)\s*(?:[-–(]+\s*(\d{4}-\d{2}-\d{2})\)?)?\s*$")


class CatalogError(RuntimeError):
    """``code``: unknown | conflict | cycle | missing | incompatible; the message says why."""

    def __init__(self, code: str, message: str) -> None:
        super().__init__(message)
        self.code = code


def parse_changelog(text: str | None) -> list[dict[str, Any]]:
    """``## 2.0.0 (2026-12-09)`` sections → ``[{"version", "date", "notes"}]``, newest first as written."""
    out: list[dict[str, Any]] = []
    cur: dict[str, Any] | None = None
    for line in (text or "").splitlines():
        m = _HEADING.match(line.strip())
        if m:
            cur = {"version": m.group(1), "date": m.group(2), "notes": ""}
            out.append(cur)
        elif cur is not None:
            cur["notes"] += line + "\n"
    for c in out:
        c["notes"] = c["notes"].strip()
    return out


def _catalog_json(pkg: package.Package) -> dict[str, Any]:
    import json

    raw = pkg.text("catalog.json")
    if not raw:
        return {}
    try:
        doc = json.loads(raw)
    except ValueError:
        return {}
    return doc if isinstance(doc, dict) else {}


@dataclass
class Entry:
    data: dict[str, Any]

    @property
    def id(self) -> str:
        return str(self.data["id"])


def build_entry(row: dict[str, Any], pkg: package.Package, *, source: str) -> dict[str, Any]:
    m = pkg.manifest
    cj = _catalog_json(pkg)
    history = parse_changelog(pkg.text("CHANGELOG.md"))
    current = next((h for h in history if h["version"] == m.version), None)
    categories = list(m.raw.get("categories") or [])
    return {
        "id": m.id,
        "name": m.raw.get("displayName", m.id),
        "version": m.version,
        "description": m.raw.get("description", ""),
        "publisher": m.raw.get("publisher"),
        "categories": categories,
        "unknown_categories": unknown(categories),
        "keywords": list(cj.get("keywords") or []),
        "languages": list(cj.get("languages") or []),
        "functionality": list(cj.get("functionality") or []),
        "features": list(cj.get("features") or []),
        "specs": list(cj.get("specs") or []),
        "previews": list(cj.get("previews") or []),
        "interop": list(cj.get("interop") or []),
        "limitations": list(cj.get("limitations") or []),
        "permissions": [{"name": p, "meaning": PERMISSIONS.get(p, p)} for p in m.permissions],
        "dependencies": dict((m.raw.get("dependencies") or {}).get("extensions") or {}),
        "engines": m.raw.get("engines"),
        "commands": [{"id": c["id"], "title": c["title"]} for c in m.contributes.get("commands", [])],
        "updated": (current or {}).get("date"),
        "size": row.get("size"),
        "sha256": row.get("sha256"),
        "source": source,
        "builtin": source == "installation",
        "preselected": bool(row.get("preselected")),
        # Real numbers only when a source reports them; this catalog has none.
        "downloads": None,
        "rating": None,
        "reviews": None,
        "readme": pkg.text("README.md"),
        "changelog": history,
    }


def entries(root: Any = None) -> tuple[list[dict[str, Any]], str | None]:
    """Every installable extension of this Studio, and why the list is empty if it is."""
    doc = bundled.listing(root)
    out = []
    for row in doc["extensions"]:
        try:
            pkg = bundled.read(row["id"], root)
        except Exception as exc:  # noqa: BLE001 - a damaged package is listed as unavailable, the rest stay
            out.append({"id": row["id"], "name": row.get("displayName", row["id"]), "version": row.get("version"), "problem": str(exc), "categories": [], "languages": [], "keywords": [], "functionality": []})
            continue
        out.append(build_entry(row, pkg, source=doc.get("source") or "installation"))
    return out, doc["reason"]


def facets(items: list[dict[str, Any]]) -> dict[str, Any]:
    """Category and language counts, computed from ``items``. Every fixed category is listed, with 0 when empty."""
    cats = {c: 0 for c in CATEGORIES}
    langs: dict[str, int] = {}
    pubs: dict[str, int] = {}
    for e in items:
        if e.get("publisher"):
            pubs[e["publisher"]] = pubs.get(e["publisher"], 0) + 1
        for c in set(e.get("categories") or []):
            cats[c] = cats.get(c, 0) + 1
        for lang in set(e.get("languages") or []):
            langs[lang] = langs.get(lang, 0) + 1
    return {"categories": [{"name": k, "count": v} for k, v in cats.items()], "languages": [{"name": k, "count": v} for k, v in sorted(langs.items())], "publishers": [{"name": k, "count": v} for k, v in sorted(pubs.items())]}


def _haystack(e: dict[str, Any]) -> dict[str, str]:
    return {
        "name": str(e.get("name", "")).lower(),
        "id": str(e.get("id", "")).lower(),
        "publisher": str(e.get("publisher") or "").lower(),
        "category": " ".join(e.get("categories") or []).lower(),
        "function": " ".join([*e.get("functionality", []), *e.get("keywords", []), str(e.get("description", ""))]).lower(),
        "language": " ".join(e.get("languages") or []).lower(),
    }


def score(e: dict[str, Any], query: str) -> int:
    """Relevance of ``e`` to ``query``: 0 = no match. Every word must match somewhere; a name match counts most."""
    words = [w for w in re.split(r"\s+", query.lower().strip()) if w]
    if not words:
        return 1
    h = _haystack(e)
    weights = {"name": 8, "id": 4, "publisher": 4, "category": 3, "function": 2, "language": 2}
    total = 0
    for w in words:
        best = max((wt for field, wt in weights.items() if w in h[field]), default=0)
        if best == 0:
            return 0
        total += best
    return total


def search(items: list[dict[str, Any]], *, query: str = "", category: str | None = None, language: str | None = None, publisher: str | None = None, sort: str = "relevance", section: str = "all", installed: dict[str, dict[str, Any]] | None = None) -> list[dict[str, Any]]:
    """Filter and order the entries. Entries lacking the sort value (downloads, rating) come last, in name order."""
    if sort not in SORTS:
        raise CatalogError("unknown", f"sort must be one of {', '.join(SORTS)}")
    if section not in SECTIONS:
        raise CatalogError("unknown", f"section must be one of {', '.join(SECTIONS)}")
    installed = installed or {}
    out = []
    for e in items:
        if category and category not in (e.get("categories") or []):
            continue
        if language and language.lower() not in [x.lower() for x in e.get("languages") or []]:
            continue
        if publisher and (e.get("publisher") or "").lower() != publisher.lower():
            continue
        s = score(e, query)
        if s == 0:
            continue
        info = installed.get(e["id"])
        if section == "installed" and info is None:
            continue
        if section == "disabled" and not (info is not None and not info.get("enabled", True)):
            continue
        if section == "builtin" and not e.get("builtin"):
            continue
        if section == "recommended" and not e.get("preselected"):
            continue
        out.append((s, e))
    if section == "popular":
        sort = "downloads"
    elif section == "recent":
        sort = "updated"
    if sort == "relevance":
        out.sort(key=lambda t: (-t[0], t[1]["name"].lower()))
    elif sort == "name":
        out.sort(key=lambda t: t[1]["name"].lower())
    elif sort == "updated":
        out.sort(key=lambda t: (t[1].get("updated") is None, _neg_date(t[1].get("updated") or ""), t[1]["name"].lower()))
    else:  # downloads, rating: highest first; an entry without a value goes last
        out.sort(key=lambda t: (t[1].get(sort) is None, -(t[1].get(sort) or 0), t[1]["name"].lower()))
    return [e for _, e in out]


def _neg_date(d: str) -> str:
    """Sorts ISO dates newest first with a plain ascending sort."""
    return "".join(chr(0x7F - ord(c)) if c.isdigit() else c for c in d)


def plan_install(ids: list[str], items: list[dict[str, Any]], installed: dict[str, dict[str, Any]]) -> dict[str, Any]:
    """Everything that installing ``ids`` needs, dependencies first, and what stands in the way.

    * a dependency the catalog does not hold, or whose version does not satisfy the range: ``missing`` / ``conflict``;
    * a dependency already installed at a version outside the range: ``conflict``;
    * two requests for different ranges that no single version satisfies: ``conflict``;
    * a dependency cycle: ``cycle``.
    ``order`` lists the extensions to install, in order; those already installed in a good version are not in it.
    """
    by_id = {e["id"]: e for e in items if not e.get("problem")}
    order: list[str] = []
    blockers: list[dict[str, str]] = []
    wanted: dict[str, list[tuple[str, str]]] = {}  # id -> [(range, asked by)]
    state: dict[str, int] = {}  # 1 visiting, 2 done

    def visit(ext_id: str, asked_by: str | None, rng: str | None) -> None:
        if rng is not None:
            wanted.setdefault(ext_id, []).append((rng, asked_by or "you"))
        entry = by_id.get(ext_id)
        if entry is None:
            blockers.append({"code": "missing", "id": ext_id, "message": f"{ext_id} is not in this catalog" + (f" ({asked_by} needs it)" if asked_by else "")})
            return
        if state.get(ext_id) == 2:
            return
        if state.get(ext_id) == 1:
            blockers.append({"code": "cycle", "id": ext_id, "message": f"{ext_id} depends on itself through {asked_by}"})
            return
        state[ext_id] = 1
        for dep, drange in sorted(entry["dependencies"].items()):
            visit(dep, ext_id, drange)
        state[ext_id] = 2
        have = installed.get(ext_id)
        if have is None or Version(have["version"]) < Version(entry["version"]):
            order.append(ext_id)

    for ext_id in ids:
        visit(ext_id, None, None)
    for ext_id, asks in wanted.items():
        entry = by_id.get(ext_id)
        have = installed.get(ext_id)
        version = (have or {}).get("version") or (entry or {}).get("version")
        if version is None:
            continue
        for rng, who in asks:
            try:
                ok = satisfies(version, rng)
            except SemverError:
                ok = False
            if not ok:
                blockers.append({"code": "conflict", "id": ext_id, "message": f"{who} needs {ext_id} {rng}, but {version} is {'installed' if have else 'what this catalog offers'}"})
        if have is not None and not have.get("enabled", True):
            blockers.append({"code": "disabled", "id": ext_id, "message": f"{ext_id} is needed but disabled; enable it first"})
    for ext_id in ids:
        e = by_id.get(ext_id)
        if e is not None and e.get("engines"):
            from . import SDK_VERSION, STUDIO_VERSION

            studio_range = (e["engines"] or {}).get("qaulium-studio")
            if studio_range and not satisfies(STUDIO_VERSION, studio_range):
                blockers.append({"code": "incompatible", "id": ext_id, "message": f"{ext_id} needs Qaulium Studio {studio_range}; this is {STUDIO_VERSION}"})
            sdk_range = (e["engines"] or {}).get("qaulium-sdk")
            if sdk_range and not satisfies(SDK_VERSION, sdk_range):
                blockers.append({"code": "incompatible", "id": ext_id, "message": f"{ext_id} needs the extension SDK {sdk_range}; this is {SDK_VERSION}"})
    return {"order": order, "blockers": blockers, "steps": [{"id": i, "name": by_id[i]["name"], "version": by_id[i]["version"], "permissions": [p["name"] for p in by_id[i]["permissions"]]} for i in order if i in by_id]}
