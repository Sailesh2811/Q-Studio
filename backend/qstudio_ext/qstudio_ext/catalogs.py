"""The catalog registry: which extension catalogs Studio knows, and the lifecycle that makes the default one
available at start without the person installing anything.

The default catalog (``qaulium.default``) is built from the extension packages that come with Studio
(``bundled.listing``). It is *registered* in ``<store>/catalogs.json`` the first time Studio starts, never twice,
and *validated* every time it is loaded: a catalog document (``qaulium-extension-catalog/v1``) is generated
from the packages themselves, checked, and given a content-derived revision so a refresh can say whether
anything changed.

Lifecycle, each step recorded in ``status()["steps"]`` so a failure names the step that failed:
``register`` → ``discover`` → ``validate`` → ``load``.
"""

from __future__ import annotations

import hashlib
import json
import logging
import threading
import time
from pathlib import Path
from typing import Any

from . import bundled, catalog
from .categories import CATEGORIES
from .semver import SemverError, Version

log = logging.getLogger("qstudio.extensions.catalogs")

KIND = "qaulium-extension-catalog/v1"
DEFAULT_ID = "qaulium.default"
DEFAULT_TITLE = "Qaulium extensions"
CATALOG_VERSION = 1
_REQUIRED = ("id", "name", "version", "publisher", "description", "categories", "engines", "commands", "sha256")


class CatalogRegistry:
    def __init__(self, root: Path, bundled_root: Path | None = None) -> None:
        self.root = root
        self.bundled_root = bundled_root
        self._lock = threading.RLock()
        self._loaded: dict[str, Any] | None = None
        self._steps: list[dict[str, Any]] = []

    # -- registration (persisted, idempotent) -------------------------------------------------------------

    @property
    def path(self) -> Path:
        return self.root / "catalogs.json"

    def registered(self) -> list[dict[str, Any]]:
        try:
            doc = json.loads(self.path.read_text(encoding="utf-8"))
            rows = doc.get("catalogs")
            return rows if isinstance(rows, list) else []
        except (FileNotFoundError, ValueError):
            return []

    def ensure_default(self) -> bool:
        """Register the default catalog if it is missing (also when the file is unreadable). True if it was added."""
        with self._lock:
            rows = [r for r in self.registered() if isinstance(r, dict) and r.get("id")]
            if any(r["id"] == DEFAULT_ID for r in rows):
                return False
            rows.append({"id": DEFAULT_ID, "title": DEFAULT_TITLE, "kind": "bundled", "registered_at": time.time()})
            self.root.mkdir(parents=True, exist_ok=True)
            tmp = self.path.with_suffix(".part")
            tmp.write_text(json.dumps({"version": CATALOG_VERSION, "catalogs": rows}, indent=2), encoding="utf-8")
            tmp.replace(self.path)
            log.info("extensions: registered the default catalog %s", DEFAULT_ID)
            return True

    # -- build, validate, load ----------------------------------------------------------------------------

    def _step(self, name: str, ok: bool, detail: str) -> None:
        self._steps.append({"step": name, "ok": ok, "detail": detail})

    def build(self) -> dict[str, Any]:
        items, reason = catalog.entries(self.bundled_root)
        good = [e for e in items if not e.get("problem")]
        doc = {
            "kind": KIND,
            "id": DEFAULT_ID,
            "title": DEFAULT_TITLE,
            "catalogVersion": CATALOG_VERSION,
            "reason": reason,
            "problems": [{"id": e["id"], "problem": e["problem"]} for e in items if e.get("problem")],
            "extensions": good,
        }
        doc["revision"] = hashlib.sha256(json.dumps([(e["id"], e["version"], e["sha256"]) for e in good], sort_keys=True).encode()).hexdigest()[:16]
        return doc

    @staticmethod
    def validate(doc: dict[str, Any]) -> list[str]:
        """Everything wrong with a catalog document; empty means valid."""
        errors: list[str] = []
        if doc.get("kind") != KIND:
            errors.append(f"kind must be {KIND}")
        seen: set[str] = set()
        for e in doc.get("extensions", []):
            eid = str(e.get("id"))
            for k in _REQUIRED:
                if e.get(k) in (None, ""):
                    errors.append(f"{eid}: missing {k}")
            if eid in seen:
                errors.append(f"{eid}: listed twice")
            seen.add(eid)
            try:
                Version(str(e.get("version")))
            except (SemverError, ValueError):
                errors.append(f"{eid}: version {e.get('version')!r} is not semver")
            bad = [c for c in e.get("categories") or [] if c not in CATEGORIES]
            if bad:
                errors.append(f"{eid}: unknown categories {bad}")
            if not e.get("commands"):
                errors.append(f"{eid}: no activation entry (no commands)")
        return errors

    def load(self, *, refresh: bool = False) -> dict[str, Any]:
        """Register, discover, validate and load the default catalog; raises CatalogUnavailable naming the failing step."""
        with self._lock:
            if self._loaded is not None and not refresh:
                return self._loaded
            self._steps = []
            try:
                added = self.ensure_default()
                self._step("register", True, "registered the default catalog" if added else "already registered")
            except OSError as exc:
                self._step("register", False, f"cannot write {self.path}: {exc}")
                raise CatalogUnavailable("register", self.status()) from exc
            try:
                doc = self.build()
            except Exception as exc:  # noqa: BLE001 - reported with the step
                self._step("discover", False, f"{type(exc).__name__}: {exc}")
                raise CatalogUnavailable("discover", self.status()) from exc
            if not doc["extensions"]:
                self._step("discover", False, doc["reason"] or "no extension packages were found")
                raise CatalogUnavailable("discover", self.status())
            self._step("discover", True, f"found {len(doc['extensions'])} extension package(s)")
            errors = self.validate(doc)
            if errors:
                self._step("validate", False, "; ".join(errors[:5]))
                raise CatalogUnavailable("validate", self.status())
            self._step("validate", True, "catalog document is valid")
            previous = (self._loaded or {}).get("revision")
            self._loaded = doc
            self._step("load", True, f"revision {doc['revision']}" + ("" if previous in (None, doc["revision"]) else f" (was {previous})"))
            return doc

    def status(self) -> dict[str, Any]:
        loaded = self._loaded
        return {
            "id": DEFAULT_ID,
            "registered": any(r.get("id") == DEFAULT_ID for r in self.registered()),
            "loaded": loaded is not None,
            "revision": (loaded or {}).get("revision"),
            "catalogVersion": CATALOG_VERSION,
            "steps": list(self._steps),
        }


class CatalogUnavailable(RuntimeError):
    def __init__(self, step: str, status: dict[str, Any]) -> None:
        failed = next((s for s in reversed(status["steps"]) if not s["ok"]), {"detail": "unknown"})
        super().__init__(f"the extension catalog is unavailable: step '{step}' failed: {failed['detail']}")
        self.step = step
        self.status = status
