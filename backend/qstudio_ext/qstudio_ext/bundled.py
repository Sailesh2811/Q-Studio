"""Extensions that ship inside the Qaulium Studio installation (the first-run Extensions step; docs/DECISIONS.md D21).

``scripts/build_studio.py`` packages each first-party extension into ``<installation>/extensions-bundled/``
with ``bundled.json``: every package's id, version, size and sha256, and what it adds. Nothing is
downloaded: the packages came with the installer, so they are trusted by the installation itself; each is
installed only when its bytes match the sha256 in ``bundled.json`` and its own contents hash is intact.

A checkout of the repository has no ``extensions-bundled`` folder; then nothing is listed and the reason is
given.
"""

from __future__ import annotations

import hashlib
import json
import shutil
from pathlib import Path
from typing import Any

from . import package

KIND = "qaulium-bundled-extensions/v1"
#: The one the first-run step selects by default (the entry point for quantum engineers).
PRESELECTED = "qaulium.quantum-architect"


class BundledError(RuntimeError):
    pass


def folder() -> Path:
    """``<installation>/extensions-bundled``: backend/qstudio_ext/qstudio_ext/bundled.py is 4 levels below it."""
    return Path(__file__).resolve().parents[3] / "extensions-bundled"


def listing(root: Path | None = None) -> dict[str, Any]:
    root = root or folder()
    doc_path = root / "bundled.json"
    if not doc_path.is_file():
        return {"extensions": [], "reason": "this installation has no bundled extensions (a source checkout; scripts/build_studio.py adds them)"}
    try:
        doc = json.loads(doc_path.read_text(encoding="utf-8"))
    except ValueError as exc:
        return {"extensions": [], "reason": f"bundled.json cannot be read: {exc}"}
    if doc.get("kind") != KIND:
        return {"extensions": [], "reason": f"bundled.json is not a {KIND} document"}
    out = []
    for e in doc.get("extensions") or []:
        out.append({**e, "preselected": e.get("id") == PRESELECTED, "present": (root / e["file"]).is_file()})
    return {"extensions": out, "reason": None}


def read(ext_id: str, root: Path | None = None) -> package.Package:
    """The bundled package of ``ext_id``, after checking its bytes against bundled.json (and, in
    ``package.read``, every file against the package's own contents hash)."""
    root = root or folder()
    entry = next((e for e in listing(root)["extensions"] if e["id"] == ext_id), None)
    if entry is None:
        raise BundledError(f"{ext_id} is not bundled with this installation")
    path = root / entry["file"]
    if not path.resolve().is_relative_to(root.resolve()):
        raise BundledError(f"{entry['file']}: outside the bundled folder")
    data = path.read_bytes()
    if len(data) != int(entry["size"]) or hashlib.sha256(data).hexdigest() != entry["sha256"]:
        raise BundledError(f"{path.name} does not match bundled.json (size or sha256): the installation is damaged; reinstall Qaulium Studio")
    pkg = package.read(data)
    if (pkg.manifest.id, pkg.manifest.version) != (ext_id, entry["version"]):
        raise BundledError(f"{path.name} holds {pkg.manifest.id} {pkg.manifest.version}, not {ext_id} {entry['version']}")
    return pkg


def check_space(store_root: Path, size: int) -> None:
    """Room for the package, its unpacked files and the previous version kept for rollback."""
    store_root.mkdir(parents=True, exist_ok=True)
    free = shutil.disk_usage(store_root).free
    need = size * 4 + 16 * 1024 * 1024
    if free < need:
        raise BundledError(f"not enough free space in {store_root}: {need:,} bytes needed, {free:,} free")


def write(extensions: list[Path], dest: Path) -> dict[str, Any]:
    """Build each extension folder into an (unsigned) package under ``dest`` and write bundled.json.

    Used by scripts/build_studio.py. Unsigned, because the installation is what vouches for these files;
    the sha256 in bundled.json is what install checks.
    """
    dest.mkdir(parents=True, exist_ok=True)
    rows = []
    for src in extensions:
        data = package.build(src, private_key_pem=None)
        pkg = package.read(data, check_engines=False)
        m = pkg.manifest
        name = f"{m.id}-{m.version}.qext"
        (dest / name).write_bytes(data)
        commands = [c["title"] for c in m.contributes.get("commands", [])]
        rows.append({
            "id": m.id, "version": m.version, "displayName": m.raw.get("displayName", m.id), "description": m.raw.get("description", ""),
            "permissions": m.permissions, "adds": commands, "file": name, "size": len(data), "sha256": hashlib.sha256(data).hexdigest(),
        })
    doc = {"kind": KIND, "extensions": rows}
    (dest / "bundled.json").write_text(json.dumps(doc, indent=2) + "\n", encoding="utf-8")
    return doc
