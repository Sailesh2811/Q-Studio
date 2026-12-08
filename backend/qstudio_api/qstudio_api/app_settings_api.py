"""Settings and About for the desktop app.

* ``GET /v1/app-settings``: every field (core and extensions), its value, and any problem with the file.
* ``PUT /v1/app-settings``: ``{"values": {"network.update_url": "", ...}}``; all or nothing; ``null`` resets.
* ``GET /v1/about``: version, Python and component versions, where settings and data live, and the licences.

These are the person's own settings on their own computer (there is one local user), so they are not
per-organisation and are not stored in the database.
"""

from __future__ import annotations

import logging
import platform
from importlib import metadata
from pathlib import Path
from typing import Any

import qstudio_config
from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel
from qstudio_config import app_settings

from .log_buffer import install as log_buffer
from .version import RELEASE

log = logging.getLogger("qstudio.settings")

ROOT = Path(__file__).resolve().parents[3]
#: Components whose versions About lists (only those installed here appear).
COMPONENTS = ("menos", "qiskit", "qiskit-aer", "pennylane", "pytket", "numpy", "scipy", "fastapi")


class SettingsChange(BaseModel):
    values: dict[str, Any]


def _state() -> dict[str, Any]:
    try:
        values, problems = app_settings.values()
        file_error = None
    except qstudio_config.SettingsFileError as exc:
        values, problems, file_error = {f.key: f.default for f in app_settings.fields()}, {}, str(exc)
    return {
        "path": str(qstudio_config.settings_path()),
        "fields": [f.to_json() for f in app_settings.fields()],
        "values": values,
        "problems": problems,
        "file_error": file_error,
    }


def _licence(name: str) -> str | None:
    p = ROOT / name
    return p.read_text(encoding="utf-8", errors="replace") if p.is_file() else None


def make_router(current: Any) -> APIRouter:
    r = APIRouter(tags=["desktop"], dependencies=[Depends(current)])

    @r.get("/v1/app-settings")
    def read_settings() -> dict[str, Any]:
        return _state()

    @r.put("/v1/app-settings")
    def change_settings(body: SettingsChange) -> dict[str, Any]:
        try:
            app_settings.set_values(body.values)
        except app_settings.SettingError as exc:
            raise HTTPException(422, {"code": "invalid_setting", "message": str(exc)}) from exc
        except qstudio_config.SettingsFileError as exc:
            raise HTTPException(409, {"code": "settings_file", "message": str(exc), "hint": "Fix or remove the file, then try again."}) from exc
        log.info("settings saved: %s", ", ".join(sorted(body.values)))
        return _state()

    @r.get("/v1/log")
    def server_log(after: int = 0, limit: int = 500) -> dict[str, Any]:
        """The server's own log lines after ``after`` (the Output tab's Server channel)."""
        return log_buffer().since(after, max(1, min(limit, 2000)))

    @r.get("/v1/about")
    def about() -> dict[str, Any]:
        versions = {}
        for name in COMPONENTS:
            try:
                versions[name] = metadata.version(name)
            except metadata.PackageNotFoundError:
                continue
        # Where the projects, runs and results are: the database's folder (QSTUDIO_DB, default ~/.qstudio).
        database = Path(qstudio_config.environ.get("QSTUDIO_DB") or Path.home() / ".qstudio" / "runs.db").expanduser()
        return {
            "product": "Qaulium Studio",
            "version": RELEASE,
            "python": platform.python_version(),
            "os": f"{platform.system()} {platform.release()} ({platform.machine()})",
            "components": versions,
            "settings_file": str(qstudio_config.settings_path()),
            "data_folder": str(database.parent),
            "licence": _licence("LICENSE"),
            "notice": _licence("NOTICE"),
        }

    return r
