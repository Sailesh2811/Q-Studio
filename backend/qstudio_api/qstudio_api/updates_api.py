"""Studio updates and the extension registry (docs/UPDATES.md, docs/REGISTRY.md).

* ``GET /v1/updates``: whether checking is on (and why not), the last check, a download in progress;
* ``POST /v1/updates/check``: check now; ``POST /v1/updates/skip`` ``{version}``: do not offer it again;
* ``POST /v1/updates/download``: fetch and verify the installer (in the background; progress in GET);
* ``POST /v1/updates/install``: hand the verified installer to the system (its own password prompt);
* ``GET /v1/registry``: the extension index (browse and search); ``POST /v1/registry/fetch`` ``{id, version}``:
  download a .qext, verify it against the signed index and hand it to the usual consent step.

A background thread checks at start (after a short wait) and then at the configured interval, only with
an update address set and checks switched on. Nothing is installed without the person's decision, except
extension updates when Settings → Extensions → Extension updates is "install" and the update asks for no
new permission.
"""

from __future__ import annotations

import logging
import threading
import time
from pathlib import Path
from typing import Any

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel
from qstudio_config import app_settings
from qstudio_ext.registry import RegistryError, contribution_kinds, download, extension_index, resolve, search_text
from qstudio_ext.updates import Updater

log = logging.getLogger("qstudio.updates")


class Skip(BaseModel):
    version: str


class Fetch(BaseModel):
    id: str
    version: str | None = None


def _values() -> dict[str, Any]:
    try:
        return app_settings.values()[0]
    except Exception:  # noqa: BLE001 - an unreadable settings file: everything off
        return {}


def _fail(exc: Exception) -> HTTPException:
    if isinstance(exc, RegistryError):
        status = {"off": 409, "address": 422, "network": 502, "signature": 422, "format": 422, "hash": 422, "space": 507, "size": 422}.get(exc.code, 400)
        return HTTPException(status, {"code": f"update_{exc.code}", "message": str(exc)})
    return HTTPException(500, {"code": "error", "message": str(exc)})


class Updates:
    def __init__(self, extensions: Any) -> None:
        self.extensions = extensions
        self.updater = Updater(extensions.store.root.parent / "updates", _values, extensions.store)
        self._download: threading.Thread | None = None
        self._stop = threading.Event()

    def start(self, first_delay_s: float = 20.0) -> None:
        def loop() -> None:
            if self._stop.wait(first_delay_s):
                return
            while not self._stop.is_set():
                try:
                    if self.updater.due():
                        out = self.updater.check()
                        log.info("update check: %s", self.describe(out))
                        self.auto_install(out)
                except RegistryError as exc:
                    log.warning("update check: %s", exc)
                except Exception:  # noqa: BLE001 - keep checking later
                    log.exception("update check failed")
                if self._stop.wait(600):
                    return

        threading.Thread(target=loop, name="qstudio-updates", daemon=True).start()

    def stop(self) -> None:
        self._stop.set()

    @staticmethod
    def describe(out: dict[str, Any]) -> str:
        s = out.get("studio") or {}
        parts = [f"Studio {s['version']} available" if s.get("newer") else "Studio is up to date" if s else "Studio: not checked"]
        parts.append(f"{sum(1 for e in out.get('extensions', []) if e.get('update'))} extension update(s)")
        if out.get("errors"):
            parts.append("; ".join(e["message"] for e in out["errors"]))
        return ", ".join(parts)

    def fetch_extension(self, ext_id: str, version: str | None) -> tuple[str, Any]:
        c = self.updater.config()
        if not c["url"]:
            raise RegistryError("off", "no update address is set (Settings → Network)")
        if not c["registry"]:
            raise RegistryError("off", "browsing and downloading extensions is switched off (Settings → Network)")
        index = extension_index(c["url"], c["channel"])
        entry = next((e for e in index.get("extensions", []) if e["id"] == ext_id), None)
        if entry is None:
            raise RegistryError("format", f"{ext_id} is not in the {c['channel']} registry")
        versions = entry.get("versions", [])
        v = next((x for x in versions if x["version"] == version), None) if version else (versions[-1] if versions else None)
        if v is None:
            raise RegistryError("format", f"{ext_id} {version} is not in the registry")
        dest = self.extensions.store.root / "downloads" / f"{ext_id}-{v['version']}.qext"
        path = download(resolve(c["url"], v["url"]), dest, size=int(v["size"]), sha256=str(v["sha256"]))
        handle, pkg = self.extensions.store.receive(path.read_bytes())
        path.unlink(missing_ok=True)
        return handle, pkg

    def auto_install(self, out: dict[str, Any]) -> None:
        mode = _values().get("extensions.auto_update")
        for row in out.get("extensions", []):
            info = self.extensions.store.installed().get(row["id"], {})
            per = info.get("auto_update") or mode
            if per != "install" or not row.get("update"):
                continue
            try:
                handle, pkg = self.fetch_extension(row["id"], row["update"]["version"])
                plan = self.extensions.store.plan(pkg)
                if plan["blockers"] or plan["new_permissions"]:
                    log.info("extension %s %s waits for you: %s", row["id"], pkg.manifest.version, "new permissions" if plan["new_permissions"] else "; ".join(plan["blockers"]))
                    continue
                self.extensions.store.install(pkg, granted=info.get("granted", []), source="registry", activation=self.extensions.activation())
                self.extensions.supervisor.stop(row["id"])
                log.info("extension %s updated to %s automatically", row["id"], pkg.manifest.version)
            except Exception as exc:  # noqa: BLE001 - reported, the old version stays
                log.warning("automatic update of %s did not happen: %s", row["id"], exc)


def make_router(up: Updates, current: Any) -> APIRouter:
    r = APIRouter(tags=["updates"], dependencies=[Depends(current)])

    @r.get("/v1/updates")
    def status() -> dict[str, Any]:
        return up.updater.status()

    @r.post("/v1/updates/check")
    def check() -> dict[str, Any]:
        try:
            out = up.updater.check()
        except Exception as exc:
            raise _fail(exc) from exc
        log.info("update check: %s", up.describe(out))
        return out

    @r.post("/v1/updates/skip")
    def skip(body: Skip) -> dict[str, Any]:
        app_settings.set_values({"updates.skipped_version": body.version})
        return up.updater.status()

    @r.post("/v1/updates/download")
    def start_download() -> dict[str, Any]:
        if up._download is not None and up._download.is_alive():  # noqa: SLF001
            return up.updater.status()

        def run() -> None:
            try:
                path = up.updater.download_studio()
                log.info("update downloaded and verified: %s", path)
            except Exception as exc:  # noqa: BLE001 - in the status for the window
                log.warning("update download: %s", exc)

        up._download = threading.Thread(target=run, name="qstudio-update-download", daemon=True)  # noqa: SLF001
        up._download.start()  # noqa: SLF001
        time.sleep(0.05)
        return up.updater.status()

    @r.post("/v1/updates/install")
    def install() -> dict[str, Any]:
        p = up.updater.progress
        if p.get("state") != "verified":
            raise HTTPException(409, {"code": "not_downloaded", "message": "download and verify the update first"})
        out = up.updater.install(Path(p["path"]))
        log.info("update install: %s", out.get("reason"))
        return out

    @r.get("/v1/registry")
    def registry(q: str = "") -> dict[str, Any]:
        c = up.updater.config()
        if not c["url"] or not c["registry"]:
            return {"off": "no update address is set (Settings → Network)" if not c["url"] else "browsing extensions is switched off (Settings → Network)", "extensions": []}
        try:
            index = extension_index(c["url"], c["channel"])
        except Exception as exc:
            raise _fail(exc) from exc
        installed = up.extensions.store.installed()
        rows = []
        for e in index.get("extensions", []):
            if q and q.lower() not in search_text(e):
                continue
            latest = e["versions"][-1] if e.get("versions") else None
            rows.append({**e, "latest": latest, "installed": installed.get(e["id"], {}).get("version"), "contributes": contribution_kinds(e)})
        return {"off": None, "channel": c["channel"], "signed_by": index["signed_by"], "extensions": rows}

    @r.post("/v1/registry/fetch")
    def fetch(body: Fetch) -> dict[str, Any]:
        from qstudio_ext.package import info

        try:
            handle, pkg = up.fetch_extension(body.id, body.version)
        except Exception as exc:
            raise _fail(exc) from exc
        return {"handle": handle, "package": info(pkg), "plan": up.extensions.store.plan(pkg, developer_mode=up.extensions.developer_mode()), "readme": pkg.text("README.md"), "changelog": pkg.text("CHANGELOG.md")}

    return r
