"""A fingerprint of the Python sources, to tell whether an image was built from this checkout.

The instance base image records it at build time (``deploy/api.Dockerfile``
runs ``python -m qstudio_api.buildinfo /app``); an API running from a
checkout computes the same over its own files. Different values mean the
image is older (or newer) than the code deploying it: instances would rebuild
IR with other node manifests than the canvas used.
"""

from __future__ import annotations

import hashlib
import sys
from functools import lru_cache
from pathlib import Path

#: Written into the image's venv by the Dockerfile.
IMAGE_FILE = Path("/opt/venv/SOURCE_HASH")
SUFFIXES = {".py", ".json", ".yaml", ".yml", ".toml"}
SKIP = {"__pycache__", ".pytest_cache", ".mypy_cache", ".ruff_cache", "node_modules", "target"}


def source_hash(root: Path) -> str:
    """sha256 over backend/**/{py,json,yaml,toml}, pyproject.toml and uv.lock (paths and contents)."""
    h = hashlib.sha256()
    files = [root / "pyproject.toml", root / "uv.lock"]
    backend = root / "backend"
    files += sorted(p for p in backend.rglob("*") if p.is_file() and p.suffix in SUFFIXES and not SKIP.intersection(p.relative_to(backend).parts) and not any(part.endswith(".egg-info") for part in p.parts))
    for p in files:
        if not p.is_file():
            continue
        h.update(p.relative_to(root).as_posix().encode() + b"\0")
        h.update(hashlib.sha256(p.read_bytes()).digest())
    return h.hexdigest()[:16]


def checkout_root() -> Path | None:
    """The repository this code runs from, if it runs from a checkout (not an installed wheel)."""
    for base in Path(__file__).resolve().parents:
        if (base / "uv.lock").is_file() and (base / "backend" / "qstudio_api").is_dir():
            return base
    return None


@lru_cache(maxsize=1)
def running_source() -> str | None:
    """This process's fingerprint: its checkout's, or the one baked into its image."""
    root = checkout_root()
    if root is not None:
        return source_hash(root)
    return IMAGE_FILE.read_text().strip() if IMAGE_FILE.is_file() else None


if __name__ == "__main__":
    print(source_hash(Path(sys.argv[1] if len(sys.argv) > 1 else ".")))
