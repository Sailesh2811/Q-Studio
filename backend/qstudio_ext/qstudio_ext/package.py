"""The ``.qext`` package: a deterministic zip, a content manifest of hashes, and a signature.

Layout::

    extension.json        the manifest
    CONTENTS.sha256       "<sha256>  <path>" for every other file, sorted by path
    SIGNATURE             {"alg": "ed25519", "key_id", "signature"} over the hash of CONTENTS.sha256
    README.md, CHANGELOG.md, LICENSE   (optional; shown on the details page)
    ui/...                the views (optional)
    python/...            the service code (optional)
    assets/...

Reading checks, before anything is written to disk: the size of the file (64 MB), the number of entries
(5000) and their total size (256 MB), every path (relative, no ``..``, no backslash, no drive), no links, no
duplicates; then that CONTENTS.sha256 lists exactly the files present with the right hashes; then the
signature against the trusted keys. Extraction writes only verified files, into a folder that must not
exist yet.
"""

from __future__ import annotations

import base64
import hashlib
import io
import json
import stat
import zipfile
from dataclasses import dataclass, field
from pathlib import Path, PurePosixPath
from typing import Any

from . import trust
from .manifest import Manifest, parse

MAX_PACKAGE_BYTES = 64 * 1024 * 1024
MAX_UNPACKED_BYTES = 256 * 1024 * 1024
MAX_ENTRIES = 5000
CONTENTS = "CONTENTS.sha256"
SIGNATURE = "SIGNATURE"
_FIXED_TIME = (1980, 1, 1, 0, 0, 0)


class PackageError(ValueError):
    """The package is refused; the message says why (``code`` names the check)."""

    def __init__(self, code: str, message: str) -> None:
        super().__init__(message)
        self.code = code


@dataclass
class Package:
    manifest: Manifest
    contents_hash: str
    files: dict[str, int]  # path -> size
    signed_by: trust.Key | None
    signature_problem: str | None
    sha256: str  # of the .qext file itself
    size: int
    _zip: zipfile.ZipFile = field(repr=False)

    def read(self, path: str) -> bytes:
        return self._zip.read(path)

    def text(self, path: str) -> str | None:
        return self._zip.read(path).decode("utf-8", errors="replace") if path in self.files else None

    def extract(self, dest: Path) -> None:
        """Write every verified file under ``dest`` (which must not exist)."""
        dest.mkdir(parents=True, exist_ok=False)
        root = dest.resolve()
        for name in sorted(self.files):
            target = (root / name).resolve()
            if root not in target.parents:
                raise PackageError("path", f"{name!r} would be written outside the extension folder")
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_bytes(self._zip.read(name))
        (root / "extension.json").write_bytes(self._zip.read("extension.json"))


def _safe_name(info: zipfile.ZipInfo) -> str:
    name = info.filename
    p = PurePosixPath(name)
    if "\\" in name or name.startswith("/") or p.is_absolute() or ".." in p.parts or (len(name) > 1 and name[1] == ":") or "" in p.parts[:-1]:
        raise PackageError("path", f"unsafe path in the package: {name!r}")
    mode = info.external_attr >> 16
    if stat.S_ISLNK(mode):
        raise PackageError("link", f"the package contains a link: {name!r}")
    return name


def read(data: bytes, *, check_engines: bool = True) -> Package:
    if len(data) > MAX_PACKAGE_BYTES:
        raise PackageError("size", f"the package is {len(data):,} bytes; the limit is {MAX_PACKAGE_BYTES:,}")
    try:
        zf = zipfile.ZipFile(io.BytesIO(data))
    except zipfile.BadZipFile as exc:
        raise PackageError("format", f"not a .qext (zip) file: {exc}") from exc
    infos = zf.infolist()
    if len(infos) > MAX_ENTRIES:
        raise PackageError("size", f"the package has {len(infos)} entries; the limit is {MAX_ENTRIES}")
    names: dict[str, int] = {}
    total = 0
    for info in infos:
        name = _safe_name(info)
        if info.is_dir():
            continue
        if name in names:
            raise PackageError("path", f"{name!r} appears twice in the package")
        total += info.file_size
        if total > MAX_UNPACKED_BYTES:
            raise PackageError("size", f"the package unpacks to more than {MAX_UNPACKED_BYTES:,} bytes")
        names[name] = info.file_size
    if "extension.json" not in names:
        raise PackageError("format", "the package has no extension.json")
    if CONTENTS not in names:
        raise PackageError("format", f"the package has no {CONTENTS}")
    listing = zf.read(CONTENTS)
    expected: dict[str, str] = {}
    for line in listing.decode("utf-8").splitlines():
        if not line.strip():
            continue
        digest, _, path = line.partition("  ")
        expected[path] = digest
    present = {n for n in names if n not in (CONTENTS, SIGNATURE)}
    if set(expected) != present:
        extra, missing = sorted(present - set(expected)), sorted(set(expected) - present)
        raise PackageError("contents", f"{CONTENTS} does not match the files: not listed {extra[:5]}, missing {missing[:5]}")
    for path, digest in expected.items():
        if hashlib.sha256(zf.read(path)).hexdigest() != digest:
            raise PackageError("hash", f"{path!r} does not match its hash in {CONTENTS} (the package was changed)")
    contents_hash = hashlib.sha256(listing).hexdigest()
    signed_by, problem = None, "unsigned"
    if SIGNATURE in names:
        try:
            sig = json.loads(zf.read(SIGNATURE))
            if sig.get("alg") != "ed25519":
                raise ValueError(f"algorithm {sig.get('alg')!r} is not ed25519")
            signed_by = trust.verify(contents_hash, str(sig["key_id"]), base64.b64decode(sig["signature"]))
            problem = None if signed_by else ("signed with an unknown key" if sig["key_id"] not in {k.key_id for k in trust.trusted()} else "the signature does not match the contents")
        except (ValueError, KeyError, TypeError) as exc:
            problem = f"the signature cannot be read: {exc}"
    try:
        raw = json.loads(zf.read("extension.json"))
    except json.JSONDecodeError as exc:
        raise PackageError("manifest", f"extension.json is not JSON: {exc}") from exc
    try:
        manifest = parse(raw, files=present, check_engines=check_engines)
    except ValueError as exc:
        raise PackageError("manifest", str(exc)) from exc
    files = {n: s for n, s in names.items() if n not in (CONTENTS, SIGNATURE, "extension.json")}
    return Package(manifest, contents_hash, files, signed_by, problem, hashlib.sha256(data).hexdigest(), len(data), zf)


def build(folder: Path, *, private_key_pem: bytes | None = None) -> bytes:
    """A deterministic ``.qext`` from an extension folder (signed when a key is given)."""
    folder = folder.resolve()
    files = sorted(p for p in folder.rglob("*") if p.is_file() and "__pycache__" not in p.parts and p.name not in (CONTENTS, SIGNATURE))
    for p in folder.rglob("*"):
        if p.is_symlink():
            raise PackageError("link", f"{p} is a link: packages hold plain files only")
    rel = {p: p.relative_to(folder).as_posix() for p in files}
    if "extension.json" not in rel.values():
        raise PackageError("format", f"{folder} has no extension.json")
    # Every file is listed, extension.json too, so the signature covers the manifest. Sorted by path.
    lines = [f"{hashlib.sha256(p.read_bytes()).hexdigest()}  {rel[p]}\n" for p in sorted(files, key=lambda q: rel[q])]
    contents = "".join(lines).encode()
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED, compresslevel=9) as zf:
        def put(name: str, data: bytes) -> None:
            info = zipfile.ZipInfo(name, date_time=_FIXED_TIME)
            info.external_attr = (stat.S_IFREG | 0o644) << 16
            info.compress_type = zipfile.ZIP_DEFLATED
            zf.writestr(info, data)

        for p in sorted(files, key=lambda q: rel[q]):
            put(rel[p], p.read_bytes())
        put(CONTENTS, contents)
        if private_key_pem is not None:
            put(SIGNATURE, json.dumps(trust.sign(hashlib.sha256(contents).hexdigest(), private_key_pem), sort_keys=True).encode())
    return buf.getvalue()


def info(pkg: Package) -> dict[str, Any]:
    """What the install prompt shows: the manifest summary, size, signature and the README."""
    return {
        **pkg.manifest.summary(),
        "size": pkg.size,
        "sha256": pkg.sha256,
        "files": len(pkg.files),
        "signed_by": {"key_id": pkg.signed_by.key_id, "publisher": pkg.signed_by.publisher} if pkg.signed_by else None,
        "signature_problem": pkg.signature_problem,
    }
