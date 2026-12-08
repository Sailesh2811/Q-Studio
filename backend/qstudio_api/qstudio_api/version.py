"""The product version (Phase 1.12 M5).

One release has two spellings. ``RELEASE`` is the semantic version used for the git tag, the images, the
npm packages, the OpenAPI ``info.version`` and the docs (``0.9.0-beta.1``). Python packages need PEP 440,
so the ``pyproject.toml`` files carry ``PEP440`` (``0.9.0b1``). ``scripts/release_version.py --check`` keeps
every place in step (CI, backend job); the mapping is documented in ``docs/release/RELEASE_NOTES_0.9.0-beta.1.md``.
"""

from __future__ import annotations

import re

RELEASE = "0.9.0-beta.1"

_PRE = {"alpha": "a", "beta": "b", "rc": "rc"}
_SEMVER = re.compile(r"^(?P<base>\d+\.\d+\.\d+)(?:-(?P<kind>alpha|beta|rc)\.(?P<n>\d+))?$")
_PEP440 = re.compile(r"^(?P<base>\d+\.\d+\.\d+)(?:(?P<kind>a|b|rc)(?P<n>\d+))?$")


def to_pep440(semver: str) -> str:
    """``0.9.0-beta.1`` → ``0.9.0b1``; ``1.0.0`` → ``1.0.0``. Only the pre-release kinds we use are accepted."""
    m = _SEMVER.match(semver)
    if not m:
        raise ValueError(f"not a release version: {semver!r} (expected X.Y.Z or X.Y.Z-alpha|beta|rc.N)")
    return m["base"] + (f"{_PRE[m['kind']]}{m['n']}" if m["kind"] else "")


def to_semver(pep440: str) -> str:
    """``0.9.0b1`` → ``0.9.0-beta.1``; the inverse of ``to_pep440``."""
    m = _PEP440.match(pep440)
    if not m:
        raise ValueError(f"not a release version: {pep440!r} (expected X.Y.Z or X.Y.Z(a|b|rc)N)")
    if not m["kind"]:
        return m["base"]
    kind = {v: k for k, v in _PRE.items()}[m["kind"]]
    return f"{m['base']}-{kind}.{m['n']}"


PEP440 = to_pep440(RELEASE)
