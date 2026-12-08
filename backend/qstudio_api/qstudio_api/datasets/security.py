"""What an uploaded file may be, checked before anything reads it.

Nothing uploaded is ever executed or imported. A file is accepted only when
its name says one of the supported formats *and* its bytes agree (magic
numbers, or clean UTF-8 text for CSV/TSV/JSON). Pickle and other formats that
run code when loaded are refused by name and by content.

Archives (``.zip`` image folders, ``.npz``) are checked entry by entry before
extraction: entry count, total and per-entry uncompressed size, compression
ratio, no nesting, no absolute or ``..`` paths, no symlinks, no encryption.
Extraction itself counts bytes again, so a header that lies about its size
can't get past the limits.

Malware: the built-in checks always run. ClamAV runs too when ``QSTUDIO_CLAMD``
names a clamd (``host:port`` or a unix socket path); when it is configured but
unreachable the upload is refused rather than accepted unscanned.
"""

from __future__ import annotations

import qstudio_config
import socket
import stat
import struct
import zipfile
from dataclasses import dataclass
from pathlib import Path, PurePosixPath

#: Formats by extension.
FORMATS: dict[str, str] = {
    ".csv": "csv",
    ".tsv": "tsv",
    ".json": "json",
    ".jsonl": "jsonl",
    ".ndjson": "jsonl",
    ".parquet": "parquet",
    ".feather": "arrow",
    ".arrow": "arrow",
    ".npy": "npy",
    ".npz": "npz",
    ".h5": "hdf5",
    ".hdf5": "hdf5",
    ".png": "png",
    ".jpg": "jpeg",
    ".jpeg": "jpeg",
    ".zip": "images",
}

#: Refused by name: these formats execute code when loaded.
EXECUTABLE = {".pkl", ".pickle", ".pt", ".pth", ".joblib", ".sav", ".dill", ".ckpt", ".py", ".pyc", ".so", ".dll", ".exe", ".sh", ".bat", ".jar", ".whl", ".egg"}
#: Archives inside an archive are refused (no nesting).
ARCHIVES = {".zip", ".npz", ".gz", ".tgz", ".tar", ".bz2", ".xz", ".7z", ".rar", ".zst"}
IMAGE_EXT = {".png", ".jpg", ".jpeg"}


class UploadRejected(ValueError):
    def __init__(self, message: str, status: int = 422) -> None:
        super().__init__(message)
        self.status = status


@dataclass(frozen=True)
class ZipLimits:
    max_entries: int = int(qstudio_config.environ.get("QSTUDIO_ZIP_MAX_ENTRIES", "20000"))
    max_total: int = int(qstudio_config.environ.get("QSTUDIO_ZIP_MAX_BYTES", str(4 * 1024**3)))
    max_entry: int = int(qstudio_config.environ.get("QSTUDIO_ZIP_MAX_ENTRY_BYTES", str(512 * 1024**2)))
    max_ratio: float = float(qstudio_config.environ.get("QSTUDIO_ZIP_MAX_RATIO", "200"))


def format_for(filename: str) -> str:
    ext = PurePosixPath(filename.lower()).suffix
    if ext in EXECUTABLE:
        raise UploadRejected(f"{filename}: {ext} files are refused: loading them can run code. Export the data as CSV, Parquet, NPY or HDF5.")
    if ext not in FORMATS:
        raise UploadRejected(f"{filename}: unsupported file type {ext or '(none)'}. Supported: {', '.join(sorted(FORMATS))}.")
    return FORMATS[ext]


def _head(path: Path, n: int = 65536) -> bytes:
    with path.open("rb") as f:
        return f.read(n)


def _tail(path: Path, n: int) -> bytes:
    with path.open("rb") as f:
        f.seek(max(0, path.stat().st_size - n))
        return f.read(n)


def looks_like_pickle(head: bytes) -> bool:
    # Protocol 2+ starts with PROTO (0x80) then the protocol number. (Text-mode
    # protocol 0 can't be told from text reliably; no reader here unpickles
    # text, and NumPy is always loaded with allow_pickle=False.)
    return len(head) >= 2 and head[0] == 0x80 and 2 <= head[1] <= 5


def _hdf5_signature(path: Path) -> bool:
    sig = b"\x89HDF\r\n\x1a\n"
    size = path.stat().st_size
    with path.open("rb") as f:
        offset = 0
        while offset + 8 <= size:
            f.seek(offset)
            if f.read(8) == sig:
                return True
            offset = 512 if offset == 0 else offset * 2
    return False


def sniff(path: Path, filename: str) -> str:
    """The file's format, when its bytes agree with its name; UploadRejected otherwise."""
    fmt = format_for(filename)
    head = _head(path)
    if not head:
        raise UploadRejected(f"{filename} is empty.")
    if looks_like_pickle(head):
        raise UploadRejected(f"{filename} contains a Python pickle, which can run code when loaded. It is refused whatever its name.")
    ok: bool
    if fmt == "parquet":
        ok = head[:4] == b"PAR1" and _tail(path, 4) == b"PAR1"
    elif fmt == "arrow":
        ok = head[:6] == b"ARROW1" or head[:4] == b"FEA1"
    elif fmt == "npy":
        ok = head[:6] == b"\x93NUMPY"
    elif fmt in ("npz", "images"):
        ok = head[:4] in (b"PK\x03\x04", b"PK\x05\x06")
    elif fmt == "hdf5":
        ok = _hdf5_signature(path)
    elif fmt == "png":
        ok = head[:8] == b"\x89PNG\r\n\x1a\n"
    elif fmt == "jpeg":
        ok = head[:3] == b"\xff\xd8\xff"
    else:  # csv, tsv, json, jsonl: text
        if b"\x00" in head:
            raise UploadRejected(f"{filename} has binary content; a {fmt.upper()} file must be text.")
        try:
            # The sample may cut a multi-byte character in half at its end.
            head.decode("utf-8") if len(head) < 65536 else head[:-4].decode("utf-8")
        except UnicodeDecodeError as exc:
            raise UploadRejected(f"{filename} is not UTF-8 text (byte {exc.start}); save it as UTF-8.") from exc
        stripped = head.lstrip(b"\xef\xbb\xbf \t\r\n")
        ok = stripped[:1] in (b"[", b"{") if fmt == "json" else (stripped[:1] == b"{" if fmt == "jsonl" else True)
    if not ok:
        raise UploadRejected(f"{filename}: the content is not a valid {fmt.upper()} file (its bytes don't match the extension).")
    return fmt


def check_zip(path: Path, limits: ZipLimits | None = None, allowed: set[str] | None = None) -> list[zipfile.ZipInfo]:
    """The archive's file entries when every one passes; UploadRejected naming the first that doesn't."""
    limits = limits or ZipLimits()
    try:
        zf = zipfile.ZipFile(path)
    except zipfile.BadZipFile as exc:
        raise UploadRejected(f"not a readable zip archive: {exc}") from exc
    with zf:
        infos = zf.infolist()
        if len(infos) > limits.max_entries:
            raise UploadRejected(f"the archive has {len(infos)} entries; at most {limits.max_entries} are accepted.")
        total = 0
        files: list[zipfile.ZipInfo] = []
        for info in infos:
            name = info.filename
            parts = PurePosixPath(name.replace("\\", "/")).parts
            if name.startswith(("/", "\\")) or (len(name) > 1 and name[1] == ":") or ".." in parts:
                raise UploadRejected(f"archive entry {name!r} points outside the archive.")
            if info.flag_bits & 0x1:
                raise UploadRejected(f"archive entry {name!r} is encrypted; encrypted archives are refused.")
            if stat.S_ISLNK(info.external_attr >> 16):
                raise UploadRejected(f"archive entry {name!r} is a symbolic link; links are refused.")
            if info.is_dir():
                continue
            ext = PurePosixPath(name.lower()).suffix
            if ext in ARCHIVES:
                raise UploadRejected(f"archive entry {name!r} is itself an archive; nested archives are refused.")
            if ext in EXECUTABLE:
                raise UploadRejected(f"archive entry {name!r} is a {ext} file, which can run code; refused.")
            if allowed is not None and ext not in allowed and not _ignorable(name):
                raise UploadRejected(f"archive entry {name!r}: only {', '.join(sorted(allowed))} files are accepted here.")
            if info.file_size > limits.max_entry:
                raise UploadRejected(f"archive entry {name!r} expands to {info.file_size} bytes; the limit per entry is {limits.max_entry}.")
            if info.compress_size and info.file_size / info.compress_size > limits.max_ratio:
                raise UploadRejected(f"archive entry {name!r} compresses {info.file_size / info.compress_size:.0f}:1, above the {limits.max_ratio:.0f}:1 limit (a decompression bomb?).")
            total += info.file_size
            if total > limits.max_total:
                raise UploadRejected(f"the archive expands to more than {limits.max_total} bytes; refused.")
            files.append(info)
        return files


def _ignorable(name: str) -> bool:
    """OS clutter that zip tools add (macOS resource forks, thumbnails)."""
    base = PurePosixPath(name).name
    return name.startswith("__MACOSX/") or base.startswith("._") or base in (".DS_Store", "Thumbs.db", "desktop.ini")


def read_entry(zf: zipfile.ZipFile, info: zipfile.ZipInfo, limits: ZipLimits | None = None) -> bytes:
    """An entry's bytes, counting as it inflates: a header that understates the size can't slip past."""
    limits = limits or ZipLimits()
    out = bytearray()
    with zf.open(info) as f:
        while chunk := f.read(1024 * 1024):
            out += chunk
            if len(out) > limits.max_entry or len(out) > max(info.file_size, 1) * 1.01 + 1024:
                raise UploadRejected(f"archive entry {info.filename!r} expands beyond its declared size; refused.")
    return bytes(out)


# -- ClamAV ----------------------------------------------------------------------------------------


def clamd_target() -> str | None:
    return qstudio_config.environ.get("QSTUDIO_CLAMD") or None


def scan(path: Path) -> str:
    """'clamav' when clamd scanned the file clean, 'builtin-only' when no clamd is configured.

    A configured clamd that can't be reached refuses the upload: a scan that
    silently didn't happen would be worse than none advertised.
    """
    target = clamd_target()
    if not target:
        return "builtin-only"
    try:
        if ":" in target and not target.startswith("/"):
            host, port = target.rsplit(":", 1)
            sock = socket.create_connection((host, int(port)), timeout=30)
        else:
            sock = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
            sock.settimeout(30)
            sock.connect(target)
    except OSError as exc:
        raise UploadRejected(f"the malware scanner (clamd at {target}) is unreachable, so the upload was not accepted: {exc}", 503) from exc
    with sock:
        sock.sendall(b"zINSTREAM\0")
        with path.open("rb") as f:
            while chunk := f.read(64 * 1024):
                sock.sendall(struct.pack(">I", len(chunk)) + chunk)
        sock.sendall(struct.pack(">I", 0))
        reply = b""
        while not reply.endswith(b"\0"):
            part = sock.recv(4096)
            if not part:
                break
            reply += part
    text = reply.rstrip(b"\0").decode(errors="replace")
    if text.endswith("OK"):
        return "clamav"
    if "FOUND" in text:
        raise UploadRejected(f"the malware scanner flagged this file ({text.split(':', 1)[-1].strip()}); refused.")
    raise UploadRejected(f"the malware scanner did not give a clean result ({text or 'no reply'}); refused.", 503)
