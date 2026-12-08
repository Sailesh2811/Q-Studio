"""Open, validate, extract and export VSIX packages (zip files) safely.

What we require of a VSIX
-------------------------
* a zip with ``extension/package.json`` (parsed by :mod:`manifest`);
* at least one of ``extension.vsixmanifest`` or ``[Content_Types].xml`` at the root (``vsce`` writes both; some
  repackaged files lack one, so either is tolerated, neither is rejected only when package.json is valid);
* only the ``extension/`` folder is extracted; other root entries are validated but not extracted.

Rejected (``VsixError.code``): ``bad_zip``, ``missing_manifest``, ``bad_name`` (traversal, absolute, drive letter,
backslash, NUL, control chars, empty/dot components, Windows reserved device names, alternate data streams,
trailing dot or space), ``symlink``, ``duplicate`` (names equal ignoring case), ``too_large`` (per file / total),
``too_many`` (entries), ``zip_bomb`` (ratio above 100x), ``encrypted``, ``unsupported_compression``.
Sizes are enforced on the bytes actually read during extraction, not only on the (forgeable) zip header.
"""

from __future__ import annotations

import hashlib
import io
import json
import os
import re
import shutil
import stat
import time
import unicodedata
import uuid
import zipfile
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from .manifest import ManifestError, VsxManifest, parse_manifest

_RESERVED = {"CON", "PRN", "AUX", "NUL", *(f"COM{i}" for i in range(1, 10)), *(f"LPT{i}" for i in range(1, 10)),
             "CONIN$", "CONOUT$"}
_ALLOWED_METHODS = (zipfile.ZIP_STORED, zipfile.ZIP_DEFLATED)
_CTRL = re.compile(r"[\x00-\x1f\x7f]")


class VsixError(ValueError):
    def __init__(self, code: str, message: str) -> None:
        super().__init__(message)
        self.code = code
        self.message = message


@dataclass(frozen=True)
class Limits:
    max_file_bytes: int = 100 * 1024 * 1024
    max_total_bytes: int = 500 * 1024 * 1024
    max_entries: int = 20000
    max_ratio: float = 100.0
    ratio_min_bytes: int = 64 * 1024  # the ratio check applies to entries/archives larger than this
    max_package_bytes: int = 500 * 1024 * 1024  # size of the .vsix file itself


DEFAULT_LIMITS = Limits()


@dataclass
class VsixInfo:
    manifest: VsxManifest
    sha256: str
    size: int
    entries: int
    uncompressed_bytes: int
    files: list[str]  # relative paths under extension/


@dataclass
class Extracted:
    root: Path
    files: dict[str, str] = field(default_factory=dict)  # relative path -> sha256


def sha256_file(path: Path, chunk: int = 1 << 20) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as fh:
        while block := fh.read(chunk):
            h.update(block)
    return h.hexdigest()


def check_entry_name(name: str) -> str:
    """Validate one zip entry name; return it (without a trailing slash) or raise VsixError."""
    if not name:
        raise VsixError("bad_name", "empty entry name")
    if "\x00" in name:
        raise VsixError("bad_name", f"NUL byte in entry name {name!r}")
    if _CTRL.search(name):
        raise VsixError("bad_name", f"control character in entry name {name!r}")
    if "\\" in name:
        raise VsixError("bad_name", f"backslash in entry name {name!r}")
    if name.startswith("/"):
        raise VsixError("bad_name", f"absolute path {name!r}")
    stripped = name[:-1] if name.endswith("/") else name
    for part in stripped.split("/"):
        if part == "":
            raise VsixError("bad_name", f"empty path component in {name!r}")
        if part in (".", ".."):
            raise VsixError("bad_name", f"path traversal component {part!r} in {name!r}")
        if ":" in part:
            raise VsixError("bad_name", f"drive letter or alternate data stream in {name!r}")
        if part.endswith((".", " ")):
            raise VsixError("bad_name", f"trailing dot or space in component of {name!r}")
        base = part.split(".", 1)[0].rstrip(" ").upper()
        if base in _RESERVED:
            raise VsixError("bad_name", f"Windows reserved device name {part!r} in {name!r}")
    return stripped


def _is_symlink(info: zipfile.ZipInfo) -> bool:
    mode = info.external_attr >> 16
    return stat.S_ISLNK(mode) if mode else False


def validate_zip(zf: zipfile.ZipFile, package_size: int, limits: Limits = DEFAULT_LIMITS) -> list[zipfile.ZipInfo]:
    """Check every entry; return the entries to extract (files under ``extension/``)."""
    infos = zf.infolist()
    if len(infos) > limits.max_entries:
        raise VsixError("too_many", f"{len(infos)} entries exceed the limit of {limits.max_entries}")
    seen: dict[str, str] = {}
    total = 0
    total_compressed = 0
    for info in infos:
        name = check_entry_name(info.filename)
        key = unicodedata.normalize("NFC", name).casefold()
        if key in seen:
            raise VsixError("duplicate", f"entries {seen[key]!r} and {name!r} differ only by case or are duplicated")
        seen[key] = name
        if info.flag_bits & 0x1:
            raise VsixError("encrypted", f"entry {name!r} is encrypted")
        if info.compress_type not in _ALLOWED_METHODS:
            raise VsixError("unsupported_compression", f"entry {name!r} uses compression method {info.compress_type}")
        if _is_symlink(info):
            raise VsixError("symlink", f"entry {name!r} is a symbolic link")
        if info.is_dir():
            continue
        if info.file_size > limits.max_file_bytes:
            raise VsixError("too_large", f"entry {name!r} is {info.file_size} bytes (limit {limits.max_file_bytes})")
        if info.file_size > limits.ratio_min_bytes:
            if info.compress_size == 0 or info.file_size / info.compress_size > limits.max_ratio:
                raise VsixError("zip_bomb", f"entry {name!r} compresses more than {limits.max_ratio:.0f}x")
        total += info.file_size
        total_compressed += info.compress_size
        if total > limits.max_total_bytes:
            raise VsixError("too_large", f"uncompressed size exceeds {limits.max_total_bytes} bytes")
    if total > limits.ratio_min_bytes and total / max(package_size, 1) > limits.max_ratio:
        raise VsixError("zip_bomb", f"archive expands {total / max(package_size, 1):.0f}x (limit {limits.max_ratio:.0f}x)")
    names = set(seen.values())
    if "extension/package.json" not in names:
        raise VsixError("missing_manifest", "the VSIX has no extension/package.json")
    if "extension.vsixmanifest" not in names and "[Content_Types].xml" not in names:
        raise VsixError("missing_manifest", "the VSIX has neither extension.vsixmanifest nor [Content_Types].xml")
    return [i for i in infos if not i.is_dir() and i.filename.startswith("extension/")]


def _open(path: Path) -> zipfile.ZipFile:
    try:
        return zipfile.ZipFile(path)
    except (zipfile.BadZipFile, OSError, EOFError, NotImplementedError) as exc:
        raise VsixError("bad_zip", f"not a readable zip file: {exc}") from exc


def inspect_vsix(path: Path, limits: Limits = DEFAULT_LIMITS, host_version: str | None = None) -> VsixInfo:
    """Validate a VSIX without extracting it; return its manifest, hash and size."""
    path = Path(path)
    try:
        size = path.stat().st_size
    except OSError as exc:
        raise VsixError("bad_zip", f"cannot read {path}: {exc}") from exc
    if size > limits.max_package_bytes:
        raise VsixError("too_large", f"package is {size} bytes (limit {limits.max_package_bytes})")
    with _open(path) as zf:
        entries = validate_zip(zf, size, limits)
        try:
            raw = _read_bounded(zf, "extension/package.json", 5 * 1024 * 1024)
            kwargs = {"host_version": host_version} if host_version else {}
            manifest = parse_manifest(raw, **kwargs)
        except ManifestError:
            raise
        except zipfile.BadZipFile as exc:
            raise VsixError("bad_zip", f"corrupt entry: {exc}") from exc
        total = sum(i.file_size for i in zf.infolist() if not i.is_dir())
        files = [i.filename[len("extension/"):] for i in entries]
    return VsixInfo(manifest, sha256_file(path), size, len(zf.infolist()), total, files)


def _read_bounded(zf: zipfile.ZipFile, name: str, cap: int) -> bytes:
    with zf.open(name) as fh:
        data = fh.read(cap + 1)
    if len(data) > cap:
        raise VsixError("too_large", f"{name} exceeds {cap} bytes")
    return data


def extract_to_staging(vsix: Path, staging_root: Path, limits: Limits = DEFAULT_LIMITS) -> Extracted:
    """Extract ``extension/`` into a fresh directory under ``staging_root``; the caller moves it into place.

    The directory is removed again if anything fails.  Enforces caps on the bytes actually written.
    """
    vsix = Path(vsix)
    staging_root.mkdir(parents=True, exist_ok=True)
    stage = staging_root / f"x-{uuid.uuid4().hex}"
    out = Extracted(stage)
    try:
        with _open(vsix) as zf:
            entries = validate_zip(zf, vsix.stat().st_size, limits)
            stage.mkdir()
            real_stage = stage.resolve()
            total = 0
            for info in entries:
                rel = info.filename[len("extension/"):]
                if not rel:
                    continue
                dest = (stage / rel).resolve()
                if real_stage not in dest.parents:
                    raise VsixError("bad_name", f"entry {info.filename!r} escapes the extraction folder")
                dest.parent.mkdir(parents=True, exist_ok=True)
                h = hashlib.sha256()
                written = 0
                try:
                    with zf.open(info) as src, open(dest, "xb") as dst:
                        while block := src.read(1 << 16):
                            written += len(block)
                            total += len(block)
                            if written > limits.max_file_bytes or total > limits.max_total_bytes:
                                raise VsixError("too_large", f"{info.filename!r} expands past the size limits")
                            if written > limits.ratio_min_bytes and written / max(info.compress_size, 1) > limits.max_ratio * 2:
                                raise VsixError("zip_bomb", f"{info.filename!r} expands beyond its declared ratio")
                            h.update(block)
                            dst.write(block)
                except (zipfile.BadZipFile, zlib_error) as exc:
                    raise VsixError("bad_zip", f"corrupt entry {info.filename!r}: {exc}") from exc
                if written != info.file_size:
                    raise VsixError("bad_zip", f"{info.filename!r}: header says {info.file_size} bytes, found {written}")
                out.files[rel] = h.hexdigest()
    except BaseException:
        shutil.rmtree(stage, ignore_errors=True)
        raise
    return out


import zlib  # noqa: E402

zlib_error = zlib.error


def atomic_move_dir(src: Path, dest: Path) -> None:
    """Move a staged directory to ``dest`` (which must not exist) with a single rename."""
    if dest.exists():
        raise VsixError("exists", f"{dest} already exists")
    dest.parent.mkdir(parents=True, exist_ok=True)
    last: Exception | None = None
    for _ in range(5):  # Windows: a scanner may briefly hold the folder
        try:
            os.replace(src, dest)
            return
        except PermissionError as exc:
            last = exc
            time.sleep(0.05)
    raise VsixError("io", f"cannot move {src} to {dest}: {last}")


def hash_tree(root: Path) -> dict[str, str]:
    """sha256 of every file under ``root`` (relative posix paths)."""
    out: dict[str, str] = {}
    for p in sorted(root.rglob("*")):
        if p.is_file() and not p.is_symlink():
            out[p.relative_to(root).as_posix()] = sha256_file(p)
    return out


def files_digest(files: dict[str, str]) -> str:
    """Canonical digest of a per-file hash manifest."""
    return hashlib.sha256(json.dumps(files, sort_keys=True, separators=(",", ":")).encode()).hexdigest()


def export_vsix(extension_dir: Path, out_path: Path, manifest: VsxManifest | None = None) -> str:
    """Package an installed extension folder back into a VSIX; return its sha256."""
    extension_dir = Path(extension_dir)
    if manifest is None:
        manifest = parse_manifest((extension_dir / "package.json").read_bytes())
    out_path = Path(out_path)
    out_path.parent.mkdir(parents=True, exist_ok=True)
    tmp = out_path.with_name(out_path.name + f".{uuid.uuid4().hex}.tmp")
    stamp = (2020, 1, 1, 0, 0, 0)

    def put(zf: zipfile.ZipFile, name: str, data: bytes) -> None:
        zi = zipfile.ZipInfo(name, stamp)
        zi.compress_type = zipfile.ZIP_DEFLATED
        zi.external_attr = 0o644 << 16
        zf.writestr(zi, data)

    xml = (
        '<?xml version="1.0" encoding="utf-8"?>\n'
        '<PackageManifest Version="2.0.0" xmlns="http://schemas.microsoft.com/developer/vsx-schema/2011">'
        f'<Metadata><Identity Language="en-US" Id="{_x(manifest.name)}" Version="{_x(manifest.version)}" '
        f'Publisher="{_x(manifest.publisher)}"/><DisplayName>{_x(manifest.display_name)}</DisplayName>'
        '</Metadata><Installation><InstallationTarget Id="Microsoft.VisualStudio.Code"/></Installation>'
        '<Assets><Asset Type="Microsoft.VisualStudio.Code.Manifest" Path="extension/package.json" '
        'Addressable="true"/></Assets></PackageManifest>'
    )
    ctypes = ('<?xml version="1.0" encoding="utf-8"?><Types xmlns="http://schemas.openxmlformats.org/package/2006/'
              'content-types"><Default Extension=".json" ContentType="application/json"/>'
              '<Default Extension=".vsixmanifest" ContentType="text/xml"/></Types>')
    try:
        with zipfile.ZipFile(tmp, "w") as zf:
            put(zf, "extension.vsixmanifest", xml.encode())
            put(zf, "[Content_Types].xml", ctypes.encode())
            for p in sorted(extension_dir.rglob("*")):
                if p.is_symlink():
                    raise VsixError("symlink", f"{p} is a symbolic link; refusing to export it")
                if p.is_file():
                    put(zf, "extension/" + p.relative_to(extension_dir).as_posix(), p.read_bytes())
        os.replace(tmp, out_path)
    finally:
        tmp.unlink(missing_ok=True)
    return sha256_file(out_path)


def _x(s: str) -> str:
    return (s.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;").replace('"', "&quot;"))


def build_vsix_bytes(files: dict[str, bytes | str], *, manifest: dict[str, Any] | None = None) -> bytes:
    """Build a VSIX in memory (used by tests and tools): ``files`` are paths relative to ``extension/``."""
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as zf:
        zf.writestr("extension.vsixmanifest", "<PackageManifest/>")
        zf.writestr("[Content_Types].xml", "<Types/>")
        if manifest is not None:
            zf.writestr("extension/package.json", json.dumps(manifest))
        for name, data in files.items():
            zf.writestr("extension/" + name, data)
    return buf.getvalue()
