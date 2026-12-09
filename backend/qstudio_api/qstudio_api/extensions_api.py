"""The extension platform's routes (docs/extensions/).

Packages and consent:
* ``POST /v1/extensions/packages`` (the ``.qext`` bytes): checked and kept; answers what it is and the plan
  (install, update or downgrade; permissions, new ones first; what stands in the way). Nothing is installed.
* ``POST /v1/extensions/packages/{handle}/install`` ``{granted, allow_downgrade}``: the person's decision.
  The new version is activated in a throwaway process first; if that fails the previous version stays.

Installed extensions:
* ``GET /v1/extensions`` (list, Safe Mode, developer mode), ``GET /v1/extensions/{id}`` (details);
* ``POST .../{id}/enable|disable`` ``{project?}``, ``POST .../{id}/rollback``, ``DELETE .../{id}?remove_data=``;
* ``POST .../{id}/commands/{command}`` ``{payload}``: run a service command in the extension's own process;
* ``GET /v1/extensions/contributions?project=&since=``: what the interface shows now, with a revision;
* ``GET /v1/extensions/{id}/files/{path}``: a view's files, under a content policy of their own;
* ``POST /v1/extensions/dev/load`` ``{path, granted}``: developer mode only;
* ``POST /v1/extensions/bisect/start|answer|stop``: find the extension behind a problem.
"""

from __future__ import annotations

import hashlib
import json
import logging
import mimetypes
import threading
import time
from collections import deque
from pathlib import Path
from typing import Any

from fastapi import APIRouter, Body, Depends, HTTPException, Request, Response
from pydantic import BaseModel
from qstudio_config import app_settings
from qstudio_ext import runtime
from qstudio_ext.package import PackageError
from qstudio_ext.service import ServiceError, Supervisor
from qstudio_ext.store import Activation, Store, StoreError

log = logging.getLogger("qstudio.extensions")

#: Where a view's files may come from inside the extension folder.
SERVED_DIRS = ("ui/", "assets/")


class Install(BaseModel):
    granted: list[str] = []
    allow_downgrade: bool = False


class Toggle(BaseModel):
    project: str | None = None


class Run(BaseModel):
    payload: Any = None


class AutoUpdate(BaseModel):
    mode: str | None = None


class BundledInstall(BaseModel):
    granted: list[str] = []


class DevLoad(BaseModel):
    path: str
    granted: list[str] = []


class Answer(BaseModel):
    good: bool


MAX_TEXT_IN = 1024 * 1024
MAX_TEXT_OUT = 2 * 1024 * 1024


def _fail(exc: Exception) -> HTTPException:
    if isinstance(exc, PackageError):
        return HTTPException(422, {"code": f"package_{exc.code}", "message": str(exc)})
    if isinstance(exc, StoreError):
        status = {"not_installed": 404, "no_package": 404, "busy": 409, "consent": 403}.get(exc.code, 409)
        return HTTPException(status, {"code": exc.code, "message": str(exc)})
    if isinstance(exc, ServiceError):
        return HTTPException(502 if exc.code in ("stopped", "timeout") else 409 if exc.code in ("crashed", "refused") else 422, {"code": f"service_{exc.code}", "message": str(exc), "logs": exc.logs})
    return HTTPException(500, {"code": "error", "message": str(exc)})


class Extensions:
    def __init__(self, store: Store | None = None, bundled_root: Path | None = None) -> None:
        self.store = store or Store()
        #: Where this installation's bundled packages are (None: qstudio_ext.bundled.folder()).
        self.bundled_root = bundled_root
        self.supervisor = Supervisor(self.store)
        self.recovered = self.store.recover()
        for line in self.recovered:
            log.info("extensions: %s", line)
        # An installation from before the current line-up: retired extensions are removed once, and nothing else is touched.
        from qstudio_ext import migrate

        self.migrated = migrate.retire_legacy(self.store, purge_settings=lambda names: app_settings.purge_sections("qaulium", names))
        self._logs: dict[str, deque[dict[str, Any]]] = {}
        # The default catalog is registered and loaded at start; a failure is kept and reported by the catalog routes.
        from qstudio_ext.catalogs import CatalogRegistry, CatalogUnavailable

        self.catalogs = CatalogRegistry(self.store.root, bundled_root)
        try:
            self.catalogs.load()
        except CatalogUnavailable as exc:
            log.warning("extensions: %s", exc)
        self._settings_owners: set[str] = set()
        self._lock = threading.Lock()
        self._cache: tuple[str, dict[str, Any]] | None = None

    # -- per-extension log (lifecycle events and the lines a service wrote with ctx.log) -------------------------

    def note(self, ext_id: str, text: str, level: str = "info", *, t: float | None = None) -> None:
        with self._lock:
            self._logs.setdefault(ext_id, deque(maxlen=500)).append({"t": t if t is not None else time.time(), "level": level, "text": text})

    def logs(self, ext_id: str) -> list[dict[str, Any]]:
        with self._lock:
            return list(self._logs.get(ext_id, ()))

    def catalog(self) -> tuple[list[dict[str, Any]], str | None]:
        """The default catalog's entries with this installation's state. Raises CatalogUnavailable naming the step that failed."""
        doc = self.catalogs.load(refresh=True)
        installed = self.store.installed()
        out = []
        for e in doc["extensions"]:
            info = installed.get(e["id"])
            out.append({**e, "installed": None if info is None else {"version": info["version"], "enabled": info.get("enabled", True), "status": info.get("status"), "problem": info.get("problem"), "update_available": _newer(e.get("version"), info["version"])}})
        return out, doc["reason"]

    # -- what is active ---------------------------------------------------------------------------------

    def developer_mode(self) -> bool:
        try:
            return bool(app_settings.get("extensions.developer_mode"))
        except Exception:  # noqa: BLE001 - an unreadable settings file: off
            return False

    def active(self, project: str | None = None) -> list[str]:
        if runtime.safe_mode:
            return []
        dev = self.developer_mode()
        out = []
        for ext_id, info in sorted(self.store.installed().items()):
            if not info.get("enabled", True) or info.get("status") == "crashed":
                continue
            if project and project in info.get("disabled_in", []):
                continue
            if info.get("source") == "dev" and not dev:
                continue
            if info.get("bisect_off"):
                continue
            out.append(ext_id)
        return out

    def revision(self, project: str | None) -> str:
        h = hashlib.sha256()
        try:
            h.update((self.store.root / "state.json").read_bytes())
        except FileNotFoundError:
            pass
        h.update(f"{runtime.safe_mode}|{self.developer_mode()}|{project}".encode())
        for ext_id, info in self.store.installed().items():
            if info.get("source") == "dev":  # live reload: any change in the folder is a new revision
                folder = Path(info["dev_path"])
                stamps = sorted((p.relative_to(folder).as_posix(), p.stat().st_mtime_ns) for p in folder.rglob("*") if p.is_file() and "__pycache__" not in p.parts)
                h.update(json.dumps([ext_id, stamps]).encode())
        return h.hexdigest()[:16]

    def contributions(self, project: str | None) -> dict[str, Any]:
        rev = self.revision(project)
        with self._lock:
            if self._cache and self._cache[0] == rev:
                return self._cache[1]
            items: list[dict[str, Any]] = []
            conflicts: list[str] = []
            keys: dict[str, str] = {}
            problems: list[dict[str, str]] = []
            active = self.active(project)
            installed = self.store.installed()
            owners_now: set[str] = set()
            for ext_id in active:
                info = installed[ext_id]
                try:
                    m = self.store.manifest(ext_id)
                except Exception as exc:  # noqa: BLE001 - a broken install shows as a problem, the rest load
                    problems.append({"extension": ext_id, "reason": str(exc)})
                    continue
                for kind, entries in m.contributes.items():
                    for c in entries:
                        if kind == "keybindings":
                            holder = keys.get(c["key"])
                            if holder:
                                conflicts.append(f"{c['key']}: {ext_id} asks for it, {holder} has it; {ext_id}'s binding is not used")
                                continue
                            keys[c["key"]] = ext_id
                        items.append({"kind": kind, "extension": ext_id, "version": m.version, **c})
                fields = [app_settings.Field(key=s["key"], type=s["type"], default=s.get("default"), title=s["title"], description=s.get("description", ""), choices=tuple(s.get("choices") or ()), minimum=s.get("minimum"), maximum=s.get("maximum")) for s in m.contributes.get("settings", [])]
                app_settings.unregister(ext_id)
                for problem in app_settings.register(ext_id, fields):
                    problems.append({"extension": ext_id, "reason": problem})
                owners_now.add(ext_id)
            for gone in self._settings_owners - owners_now:
                app_settings.unregister(gone)
            self._settings_owners = owners_now
            unsigned = [i for i in active if installed[i].get("source") == "dev" or (not installed[i].get("signed_by") and installed[i].get("source") != "bundled")]
            out = {"revision": rev, "safe_mode": runtime.safe_mode, "items": items, "conflicts": conflicts, "problems": problems, "active": active, "unsigned": unsigned}
            self._cache = (rev, out)
            return out

    def activation(self) -> Activation:
        return Activation(check=lambda ext_id, folder, m: self.supervisor.activate_check(ext_id, folder, m))

    def listing(self) -> dict[str, Any]:
        out = []
        running = self.supervisor.running()
        for ext_id, info in sorted(self.store.installed().items()):
            try:
                summary = self.store.manifest(ext_id).summary()
            except Exception as exc:  # noqa: BLE001
                summary = {"id": ext_id, "displayName": ext_id, "problem": str(exc)}
            out.append({**summary, "state": info, "running": ext_id in running})
        return {"safe_mode": runtime.safe_mode, "developer_mode": self.developer_mode(), "extensions": out, "recovered": self.recovered, "bisect": self.store.state().get("bisect")}

    # -- bisect -----------------------------------------------------------------------------------------

    def _set_bisect(self, ids_off: set[str], record: dict[str, Any] | None) -> None:
        with self.store.locked():
            state = self.store.state()
            for ext_id, info in state["extensions"].items():
                info.pop("bisect_off", None)
                if ext_id in ids_off:
                    info["bisect_off"] = True
            if record is None:
                state.pop("bisect", None)
            else:
                state["bisect"] = record
            from qstudio_ext.store import _atomic_json

            _atomic_json(self.store.root / "state.json", state)

    def bisect_start(self) -> dict[str, Any]:
        candidates = [i for i, e in sorted(self.store.installed().items()) if e.get("enabled", True)]
        if len(candidates) < 1:
            raise StoreError("nothing", "no enabled extension to look through")
        half = candidates[: (len(candidates) + 1) // 2]
        self._set_bisect(set(half), {"candidates": candidates, "off": half, "steps": 0})
        return self.bisect_status()

    def bisect_answer(self, good: bool) -> dict[str, Any]:
        rec = self.store.state().get("bisect")
        if not rec:
            raise StoreError("no_bisect", "no extension search is running")
        off, cands = rec["off"], rec["candidates"]
        # good: the problem went away with `off` disabled, so it is among them; else among the others.
        remaining = off if good else [c for c in cands if c not in off]
        rec["steps"] += 1
        if len(remaining) <= 1:
            self._set_bisect(set(), None)
            return {"done": True, "culprit": remaining[0] if remaining else None, "steps": rec["steps"]}
        half = remaining[: (len(remaining) + 1) // 2]
        rec.update(candidates=remaining, off=half)
        self._set_bisect(set(half), rec)
        return self.bisect_status()

    def bisect_status(self) -> dict[str, Any]:
        rec = self.store.state().get("bisect")
        return {"done": False, **rec} if rec else {"done": True, "culprit": None}

    def bisect_stop(self) -> dict[str, Any]:
        self._set_bisect(set(), None)
        return {"done": True, "culprit": None}


def _newer(candidate: str | None, installed: str) -> bool:
    from qstudio_ext.semver import Version

    try:
        return candidate is not None and Version(candidate) > Version(installed)
    except Exception:  # noqa: BLE001 - an unreadable version is not an update
        return False


_LIST_OMIT = ("readme", "changelog", "features", "specs", "previews", "interop", "limitations")


def _catalog_or_503(ext: Extensions) -> tuple[list[dict[str, Any]], str | None]:
    from qstudio_ext.catalogs import CatalogUnavailable

    try:
        return ext.catalog()
    except CatalogUnavailable as exc:
        raise HTTPException(503, {"code": "catalog_unavailable", "message": str(exc), "catalog": exc.status}) from exc


def make_router(ext: Extensions, current: Any) -> APIRouter:
    r = APIRouter(tags=["extensions"], dependencies=[Depends(current)])

    @r.get("/v1/extensions")
    def listing() -> dict[str, Any]:
        return ext.listing()

    @r.get("/v1/extensions/contributions")
    def contributions(project: str | None = None, since: str | None = None) -> dict[str, Any]:
        rev = ext.revision(project)
        if since == rev:
            return {"revision": rev, "unchanged": True}
        return ext.contributions(project)

    @r.post("/v1/extensions/packages")
    async def receive(request: Request) -> dict[str, Any]:
        from qstudio_ext.package import MAX_PACKAGE_BYTES, info

        body = await request.body()
        if len(body) > MAX_PACKAGE_BYTES:
            raise HTTPException(413, {"code": "package_size", "message": f"the package is larger than {MAX_PACKAGE_BYTES:,} bytes"})
        try:
            handle, pkg = ext.store.receive(body)
        except Exception as exc:
            raise _fail(exc) from exc
        return {"handle": handle, "package": info(pkg), "plan": ext.store.plan(pkg, developer_mode=ext.developer_mode()), "readme": pkg.text("README.md"), "changelog": pkg.text("CHANGELOG.md")}

    @r.post("/v1/extensions/packages/{handle}/install")
    def install(handle: str, body: Install) -> dict[str, Any]:
        try:
            pkg = ext.store.incoming(handle)
            entry = ext.store.install(pkg, granted=body.granted, allow_downgrade=body.allow_downgrade, developer_mode=ext.developer_mode(), activation=ext.activation())
        except Exception as exc:
            raise _fail(exc) from exc
        ext.supervisor.stop(pkg.manifest.id)  # the next call starts the new version
        ext.supervisor.reset_failures(pkg.manifest.id)
        log.info("extensions: %s %s installed (%s)", pkg.manifest.id, pkg.manifest.version, "signed" if pkg.signed_by else "unsigned, developer mode")
        return {"id": pkg.manifest.id, "state": entry}

    @r.get("/v1/extensions/bisect")
    def bisect_status() -> dict[str, Any]:
        return ext.bisect_status()

    @r.post("/v1/extensions/bisect/start")
    def bisect_start() -> dict[str, Any]:
        try:
            return ext.bisect_start()
        except Exception as exc:
            raise _fail(exc) from exc

    @r.post("/v1/extensions/bisect/answer")
    def bisect_answer(body: Answer) -> dict[str, Any]:
        try:
            return ext.bisect_answer(body.good)
        except Exception as exc:
            raise _fail(exc) from exc

    @r.post("/v1/extensions/bisect/stop")
    def bisect_stop() -> dict[str, Any]:
        return ext.bisect_stop()

    @r.post("/v1/extensions/dev/load")
    def dev_load(body: DevLoad) -> dict[str, Any]:
        if not ext.developer_mode():
            raise HTTPException(403, {"code": "developer_mode_off", "message": "turn on Settings → Extensions → Developer mode to load unpacked extensions"})
        try:
            entry = ext.store.load_unpacked(Path(body.path), granted=body.granted)
        except Exception as exc:
            raise _fail(exc) from exc
        return {"state": entry}

    # -- the marketplace catalog (extension packages that can be installed here) -----------------------------

    @r.get("/v1/extensions/catalog")
    def catalog_list(q: str = "", category: str | None = None, language: str | None = None, publisher: str | None = None, sort: str = "relevance", section: str = "all") -> dict[str, Any]:
        from qstudio_ext import catalog

        items, reason = _catalog_or_503(ext)
        installed = ext.store.installed()
        try:
            found = catalog.search(items, query=q, category=category, language=language, publisher=publisher, sort=sort, section=section, installed=installed)
        except catalog.CatalogError as exc:
            raise HTTPException(422, {"code": exc.code, "message": str(exc)}) from exc
        # Counts come from the whole catalog and from the current search: a chip says how many it would show.
        searched = catalog.search(items, query=q, installed=installed)
        return {
            "entries": [{k: v for k, v in e.items() if k not in _LIST_OMIT} for e in found],
            "total": len(items),
            "reason": reason,
            "source": items[0]["source"] if items and "source" in items[0] else None,
            "facets": catalog.facets(searched),
            "sections": {
                "all": len(searched),
                "recommended": len(catalog.search(searched, section="recommended", installed=installed)),
                "installed": len(catalog.search(searched, section="installed", installed=installed)),
                "disabled": len(catalog.search(searched, section="disabled", installed=installed)),
                "builtin": len(catalog.search(searched, section="builtin", installed=installed)),
            },
            "catalog": ext.catalogs.status(),
            "downloads_available": any(e.get("downloads") is not None for e in items),
            "ratings_available": any(e.get("rating") is not None for e in items),
        }

    @r.post("/v1/extensions/catalog/refresh")
    def catalog_refresh() -> dict[str, Any]:
        """Register the default catalog if missing, rebuild and validate it, and say what each step did."""
        from qstudio_ext.catalogs import CatalogUnavailable

        try:
            doc = ext.catalogs.load(refresh=True)
        except CatalogUnavailable as exc:
            raise HTTPException(503, {"code": "catalog_unavailable", "message": str(exc), "catalog": exc.status}) from exc
        return {**ext.catalogs.status(), "extensions": len(doc["extensions"])}

    @r.get("/v1/extensions/catalog/status")
    def catalog_status() -> dict[str, Any]:
        return ext.catalogs.status()

    @r.get("/v1/extensions/catalog/plan")
    def catalog_plan(ids: str) -> dict[str, Any]:
        from qstudio_ext import catalog

        items, _ = _catalog_or_503(ext)
        return catalog.plan_install([i for i in ids.split(",") if i], items, ext.store.installed())

    @r.get("/v1/extensions/catalog/{ext_id}")
    def catalog_details(ext_id: str) -> dict[str, Any]:
        items, _ = _catalog_or_503(ext)
        e = next((x for x in items if x["id"] == ext_id), None)
        if e is None:
            raise HTTPException(404, {"code": "not_in_catalog", "message": f"{ext_id} is not in this catalog"})
        dependents = [i for i, info in ext.store.installed().items() if ext_id in ext.store._deps(i)]
        return {**e, "dependents": dependents, "running": ext_id in ext.supervisor.running()}

    @r.get("/v1/extensions/{ext_id}/logs")
    def extension_logs(ext_id: str) -> dict[str, Any]:
        return {"id": ext_id, "lines": ext.logs(ext_id), "note": "Kept in memory since Studio started; the last 500 lines."}

    @r.post("/v1/extensions/{ext_id}/reinstall")
    def reinstall(ext_id: str) -> dict[str, Any]:
        """Remove the installed copy (keeping its data and settings) and install the catalog's package again."""
        from qstudio_ext import bundled

        info = ext.store.installed().get(ext_id)
        if info is None:
            raise HTTPException(404, {"code": "not_installed", "message": f"{ext_id} is not installed"})
        try:
            pkg = bundled.read(ext_id, ext.bundled_root)  # checked before anything is removed
            granted = info.get("granted", [])
            was_enabled = info.get("enabled", True)
            ext.supervisor.stop(ext_id)
            ext.store.uninstall(ext_id, remove_data=False)
            try:
                entry = ext.store.install(pkg, granted=[p for p in pkg.manifest.permissions if p in granted] or pkg.manifest.permissions, source="bundled", developer_mode=ext.developer_mode(), activation=ext.activation())
            except Exception:
                ext.note(ext_id, "reinstall failed after removal; install it again from the catalog", "error")
                raise
            if not was_enabled:
                ext.store.set_enabled(ext_id, False)
        except bundled.BundledError as exc:
            raise HTTPException(409, {"code": "bundled", "message": str(exc)}) from exc
        except Exception as exc:
            raise _fail(exc) from exc
        ext.supervisor.reset_failures(ext_id)
        ext.note(ext_id, f"reinstalled {pkg.manifest.version}")
        return {"id": ext_id, "state": entry}

    # -- extensions included with this installation (the first-run Extensions step) ---------------------------

    @r.get("/v1/extensions/bundled")
    def bundled_list() -> dict[str, Any]:
        from qstudio_ext import bundled
        from qstudio_ext.manifest import PERMISSIONS

        doc = bundled.listing(ext.bundled_root)
        installed = ext.store.installed()
        rows = [{**e, "permissions": [{"name": p, "meaning": PERMISSIONS.get(p, p)} for p in e.get("permissions", [])], "installed": (installed.get(e["id"]) or {}).get("version")} for e in doc["extensions"]]
        return {"extensions": rows, "reason": doc["reason"], "first_run_done": (ext.store.root / "first-run.json").is_file()}

    @r.post("/v1/extensions/bundled/first-run-done")
    def bundled_first_run_done() -> dict[str, Any]:
        ext.store.root.mkdir(parents=True, exist_ok=True)
        (ext.store.root / "first-run.json").write_text(json.dumps({"offered_at": time.time()}), encoding="utf-8")
        return {"first_run_done": True}

    @r.post("/v1/extensions/bundled/{ext_id}/install")
    def bundled_install(ext_id: str, body: BundledInstall) -> dict[str, Any]:
        from qstudio_ext import bundled

        try:
            pkg = bundled.read(ext_id, ext.bundled_root)
            bundled.check_space(ext.store.root, pkg.size)
            entry = ext.store.install(pkg, granted=body.granted, source="bundled", developer_mode=ext.developer_mode(), activation=ext.activation())
        except bundled.BundledError as exc:
            raise HTTPException(409, {"code": "bundled", "message": str(exc)}) from exc
        except Exception as exc:
            raise _fail(exc) from exc
        ext.supervisor.stop(pkg.manifest.id)
        ext.supervisor.reset_failures(pkg.manifest.id)
        log.info("extensions: %s %s installed from this installation's bundled packages", pkg.manifest.id, pkg.manifest.version)
        ext.note(pkg.manifest.id, f"installed {pkg.manifest.version}; permissions granted: {', '.join(entry.get('granted', [])) or 'none'}")
        return {"id": pkg.manifest.id, "state": entry}

    @r.get("/v1/extensions/{ext_id}")
    def details(ext_id: str) -> dict[str, Any]:
        try:
            info = ext.store.installed()[ext_id]
        except KeyError as exc:
            raise HTTPException(404, {"code": "not_installed", "message": f"{ext_id} is not installed"}) from exc
        folder = ext.store.folder(ext_id)
        m = ext.store.manifest(ext_id)

        def text(name: str) -> str | None:
            p = folder / name
            return p.read_text(encoding="utf-8", errors="replace") if p.is_file() else None

        versions = sorted(p.name for p in (ext.store.root / "packages" / ext_id).iterdir()) if info.get("source") != "dev" and (ext.store.root / "packages" / ext_id).is_dir() else []
        return {**m.summary(), "state": info, "readme": text("README.md"), "changelog": text("CHANGELOG.md"), "license": text("LICENSE"), "versions_on_disk": versions, "running": ext_id in ext.supervisor.running()}

    @r.post("/v1/extensions/{ext_id}/enable")
    def enable(ext_id: str, body: Toggle = Body(default=Toggle())) -> dict[str, Any]:
        try:
            info = ext.store.set_enabled(ext_id, True, project=body.project)
            if info.get("status") == "crashed" and body.project is None:
                ext.store.set_status(ext_id, "ok", None)
                ext.supervisor.reset_failures(ext_id)
        except Exception as exc:
            raise _fail(exc) from exc
        ext.note(ext_id, "enabled" + (f" in project {body.project}" if body.project else ""))
        return ext.store.installed()[ext_id]

    @r.post("/v1/extensions/{ext_id}/disable")
    def disable(ext_id: str, body: Toggle = Body(default=Toggle())) -> dict[str, Any]:
        try:
            info = ext.store.set_enabled(ext_id, False, project=body.project)
        except Exception as exc:
            raise _fail(exc) from exc
        if body.project is None:
            ext.supervisor.stop(ext_id)
        ext.note(ext_id, "disabled" + (f" in project {body.project}" if body.project else ""))
        return info

    @r.post("/v1/extensions/{ext_id}/auto-update")
    def auto_update(ext_id: str, body: AutoUpdate) -> dict[str, Any]:
        if body.mode not in (None, "notify", "install"):
            raise HTTPException(422, {"code": "invalid", "message": "mode is null (follow Settings), notify or install"})
        try:
            ext.store.set_auto_update(ext_id, body.mode)
        except Exception as exc:
            raise _fail(exc) from exc
        return ext.store.installed()[ext_id]

    @r.post("/v1/extensions/{ext_id}/rollback")
    def rollback(ext_id: str) -> dict[str, Any]:
        try:
            info = ext.store.rollback(ext_id)
        except Exception as exc:
            raise _fail(exc) from exc
        ext.supervisor.stop(ext_id)
        return info

    @r.delete("/v1/extensions/{ext_id}")
    def uninstall(ext_id: str, remove_data: bool = False) -> dict[str, Any]:
        ext.supervisor.stop(ext_id)
        try:
            ext.store.uninstall(ext_id, remove_data=remove_data)
        except Exception as exc:
            raise _fail(exc) from exc
        app_settings.unregister(ext_id)
        ext.note(ext_id, "uninstalled" + (" (its data removed)" if remove_data else " (its data kept)"))
        return {"removed": ext_id, "data_removed": remove_data}

    @r.post("/v1/extensions/{ext_id}/commands/{command}")
    def run_command(ext_id: str, command: str, body: Run, project: str | None = None) -> dict[str, Any]:
        if ext_id not in ext.active(project):
            raise HTTPException(409, {"code": "not_active", "message": f"{ext_id} is not active" + (" (Safe Mode)" if runtime.safe_mode else "")})
        cmd = next((c for c in ext.store.manifest(ext_id).contributes.get("commands", []) if c["id"] == command), None)
        if cmd is None or cmd["run"]["kind"] != "service":
            raise HTTPException(404, {"code": "no_command", "message": f"{ext_id} has no service command {command}"})
        if cmd.get("input") == "workflow" and "workflow.read" not in ext.store.installed()[ext_id].get("granted", []):
            raise HTTPException(403, {"code": "permission", "message": f"{command} reads the workflow, and {ext_id} was not granted workflow.read"})
        # Editor calls (formatters, linters) pass {"text": ...}: bound what goes in and what comes back.
        texty = isinstance(body.payload, dict) and isinstance(body.payload.get("text"), str)
        if texty and len(body.payload["text"].encode("utf-8", "replace")) > MAX_TEXT_IN:
            raise HTTPException(413, {"code": "too_large", "message": f"the text is larger than {MAX_TEXT_IN:,} bytes"})
        try:
            out = ext.supervisor.call(ext_id, cmd["run"]["function"], body.payload)
        except Exception as exc:
            raise _fail(exc) from exc
        if texty and len(json.dumps(out.get("value"), default=str)) > MAX_TEXT_OUT:
            raise HTTPException(413, {"code": "too_large", "message": f"{command} returned more than {MAX_TEXT_OUT:,} bytes"})
        for line in out["logs"]:
            log.info("%s: %s", ext_id, line["text"])
            ext.note(ext_id, line["text"], line.get("level", "info"), t=line.get("t"))
        return {**out, "command": command, "showIn": cmd["run"].get("showIn", "output"), "view": cmd["run"].get("view")}

    @r.get("/v1/extensions/{ext_id}/files/{path:path}")
    def files(ext_id: str, path: str, request: Request) -> Response:
        if ext_id not in ext.active(None):
            raise HTTPException(404, "no such file")
        root = ext.store.folder(ext_id).resolve()
        file = (root / path).resolve()
        # Judged on the resolved path: "ui/../extension.json" (however it was encoded) is not under ui/.
        if not file.is_file() or not any(file.is_relative_to(root / d.rstrip("/")) for d in SERVED_DIRS):
            raise HTTPException(404, "no such file")
        base = str(request.base_url).rstrip("/")
        # The address the browser used: the desktop server strips /api before the API sees the request.
        prefix = request.scope.get("qaulium_prefix", "") + request.url.path[: request.url.path.index(f"/v1/extensions/{ext_id}/files/")]
        own = f"{base}{prefix}/v1/extensions/{ext_id}/files/"
        csp = (
            f"default-src 'none'; script-src {own}; style-src {own} 'unsafe-inline'; img-src {own} data: blob:; font-src {own} data:; "
            "connect-src 'none'; frame-src 'none'; form-action 'none'; base-uri 'none'; frame-ancestors 'self'"
        )
        ctype = mimetypes.guess_type(file.name)[0] or "application/octet-stream"
        return Response(
            file.read_bytes(),
            media_type=ctype,
            # The sandboxed frame has an opaque origin, so its own scripts are cross-origin requests: CORP
            # "same-origin" would block them. These are the extension's static files on the loopback address.
            headers={"content-security-policy": csp, "x-frame-options": "SAMEORIGIN", "cache-control": "no-cache", "cross-origin-resource-policy": "cross-origin"},
        )

    return r
