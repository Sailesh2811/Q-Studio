"""Extensions that ship inside the Qaulium Studio installation (the first-run Extensions step; docs/DECISIONS.md D21).

``scripts/build_studio.py`` packages each first-party extension into ``<installation>/extensions-bundled/``
with ``bundled.json``: every package's id, version, size and sha256, and what it adds. Nothing is
downloaded: the packages came with the installer, so they are trusted by the installation itself; each is
installed only when its bytes match the sha256 in ``bundled.json`` and its own contents hash is intact.

A checkout of the repository has no ``extensions-bundled`` folder; there the first-party extension folders
under ``extensions/`` are the source: each is built into a package on demand (``source`` is then
``"checkout"``) and trusted the same way, because the code is the repository's own. With neither, nothing is
listed and the reason is given.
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
PRESELECTED = "qaulium.architect"
#: The order the extensions are listed in: the workflow they serve, Design → Compile → Profile → Debug → Validate.
ORDER = ("qaulium.architect", "qaulium.observatory", "qaulium.profiler", "qaulium.debugger", "qaulium.reliability")


class BundledError(RuntimeError):
    pass


def folder() -> Path:
    """``<installation>/extensions-bundled``: backend/qstudio_ext/qstudio_ext/bundled.py is 4 levels below it."""
    return Path(__file__).resolve().parents[3] / "extensions-bundled"


def checkout_folder() -> Path:
    """``<repository>/extensions``: the first-party sources in a source checkout."""
    return Path(__file__).resolve().parents[3] / "extensions"


_built: dict[str, tuple[tuple[int, int], bytes, dict[str, Any]]] = {}


def _stamp(folder: Path) -> tuple[int, int]:
    files = [p for p in folder.rglob("*") if p.is_file() and "__pycache__" not in p.parts]
    return len(files), max((p.stat().st_mtime_ns for p in files), default=0)


def _checkout_rows() -> list[dict[str, Any]]:
    rows = []
    root = checkout_folder()
    for src in sorted(p for p in root.iterdir() if p.is_dir() and not p.name.startswith("_") and (p / "extension.json").is_file()) if root.is_dir() else []:
        stamp = _stamp(src)
        hit = _built.get(src.name)
        if hit is None or hit[0] != stamp:
            data = package.build(src, private_key_pem=None)
            pkg = package.read(data, check_engines=False)
            m = pkg.manifest
            row = {
                "id": m.id, "version": m.version, "displayName": m.raw.get("displayName", m.id), "description": m.raw.get("description", ""),
                "permissions": m.permissions, "adds": [c["title"] for c in m.contributes.get("commands", [])],
                "file": f"{m.id}-{m.version}.qext", "size": len(data), "sha256": hashlib.sha256(data).hexdigest(), "folder": src.name,
            }
            hit = (stamp, data, row)
            _built[src.name] = hit
        rows.append(hit[2])
    return rows


def _ordered(rows: list[dict[str, Any]]) -> list[dict[str, Any]]:
    rank = {i: n for n, i in enumerate(ORDER)}
    return sorted(rows, key=lambda r: (rank.get(r["id"], len(rank)), r["id"]))


def listing(root: Path | None = None) -> dict[str, Any]:
    """What can be installed without a download. ``source``: ``"installation"`` (bundled.json), ``"checkout"``, or None."""
    explicit = root is not None
    root = root or folder()
    doc_path = root / "bundled.json"
    if not doc_path.is_file():
        if not explicit:
            rows = _checkout_rows()
            if rows:
                return {"extensions": [{**e, "preselected": e["id"] == PRESELECTED, "present": True} for e in _ordered(rows)], "reason": None, "source": "checkout"}
        return {"extensions": [], "reason": "this installation has no bundled extensions (a source checkout without an extensions folder; scripts/build_studio.py adds them)", "source": None}
    try:
        doc = json.loads(doc_path.read_text(encoding="utf-8"))
    except ValueError as exc:
        return {"extensions": [], "reason": f"bundled.json cannot be read: {exc}", "source": None}
    if doc.get("kind") != KIND:
        return {"extensions": [], "reason": f"bundled.json is not a {KIND} document", "source": None}
    out = []
    for e in doc.get("extensions") or []:
        out.append({**e, "preselected": e.get("id") == PRESELECTED, "present": (root / e["file"]).is_file()})
    return {"extensions": out, "reason": None, "source": "installation"}


def read(ext_id: str, root: Path | None = None) -> package.Package:
    """The bundled package of ``ext_id``, after checking its bytes against bundled.json (and, in
    ``package.read``, every file against the package's own contents hash)."""
    explicit = root is not None
    root = root or folder()
    doc = listing(root if explicit else None)
    entry = next((e for e in doc["extensions"] if e["id"] == ext_id), None)
    if entry is None:
        raise BundledError(f"{ext_id} is not bundled with this installation")
    if doc.get("source") == "checkout":
        data = _built[entry["folder"]][1]
        pkg = package.read(data)
        if (pkg.manifest.id, pkg.manifest.version) != (ext_id, entry["version"]):
            raise BundledError(f"{entry['folder']} holds {pkg.manifest.id} {pkg.manifest.version}, not {ext_id} {entry['version']}")
        return pkg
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
