"""SBOMs (CycloneDX JSON) and the third-party licence report (``NOTICE``).

    uv run python scripts/sbom.py                   # Python + npm SBOMs into dist/sbom/, NOTICE rewritten
    uv run python scripts/sbom.py --check           # NOTICE current for the lockfiles? (no Docker, no network)
    uv run python scripts/sbom.py --images          # also one SBOM per release image (built beforehand)
    uv run python scripts/sbom.py --images --image qstudio-api:dev --image qstudio-web:dev

What is produced (docs/release/SBOM.md):

* ``dist/sbom/python.cdx.json``: the Python packages the images install (``uv.lock``, no dev group), by
  ``trivy fs`` (the image pinned by digest in ``scripts/security_scan.py``), enriched with each package's
  licence read from its installed metadata;
* ``dist/sbom/npm-frontend.cdx.json``: the frontend's npm packages (``frontend/package-lock.json``), with the
  licence the lockfile records; ``dist/sbom/npm-docs.cdx.json``: the docs site's (``docs/package-lock.json``);
* ``dist/sbom/image-<name>.cdx.json`` with ``--images``: ``trivy image`` over a ``docker save`` archive
  (trivy never gets the Docker socket): OS packages, Python packages, Go modules of each release image.

``NOTICE`` is generated from the same data: the dependency sections from the lockfiles and the installed
metadata (cheap, checked in the backend CI job with ``--check``), the image section from the image SBOMs
(rewritten only with ``--images``; CI's security job runs it on the images it builds). Every copyleft
component must have an entry in ``COPYLEFT_USES`` saying how it is used, else the run fails.

``--check`` needs the environment synced from the lockfile (``uv sync --locked``, as CI does): licences are
read from the installed packages' metadata.
"""

from __future__ import annotations

import argparse
import json
import re
import subprocess
import sys
import tempfile
from collections import defaultdict
from collections.abc import Iterable, Mapping
from dataclasses import dataclass, field
from importlib import metadata
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))
from security_scan import TRIVY  # noqa: E402  (one pin for both scripts)

NOTICE = ROOT / "NOTICE"
OUT = ROOT / "dist" / "sbom"
TRIVY_CACHE = "qstudio-trivy-cache"  # the scan gate's volume (scripts/security_scan.py)

#: Release images and what each is (the tags the CI security job builds; --image overrides).
DEFAULT_IMAGES = ("qstudio-api:dev", "qstudio-web:dev", "qstudio-sandbox:latest", "qstudio-logs:dev")
IMAGE_ROLES = {
    "api": "API, scheduler and workers (deploy/api.Dockerfile; deploy/railway/{api,scheduler,worker-sim,worker-qpu}.Dockerfile install the same packages on the same base)",
    "web": "web edge: Caddy serving the built frontend and docs (deploy/web.Dockerfile, deploy/railway/web.Dockerfile)",
    "sandbox": "code-import sandbox (deploy/sandbox/Dockerfile; laptop only, off in production)",
    "logs": "VictoriaLogs with BusyBox (deploy/monitor/logs.Dockerfile; opt-in observability profile)",
    "metrics": "VictoriaMetrics, Monitor's metrics store (deploy/railway/metrics.Dockerfile; the laptop pulls the same upstream image)",
    "otel-collector": "OpenTelemetry Collector core (deploy/railway/otel-collector.Dockerfile; the laptop pulls the same upstream image)",
}

#: Packages of the docs site that end up in the built site (/docs/ in the web image); the rest of
#: docs/package-lock.json is build tooling that never ships.
DOCS_BUNDLED = re.compile(r"^(vitepress|vue|@vue/.*|@vueuse/.*|@docsearch/.*|focus-trap|tabbable|mark\.js|minisearch|@shikijs/.*|shiki)$")

#: The image every Python package is installed for (markers in uv.lock are evaluated against it).
TARGET_ENV = {
    "implementation_name": "cpython",
    "implementation_version": "3.12.15",
    "os_name": "posix",
    "platform_machine": "x86_64",
    "platform_python_implementation": "CPython",
    "platform_system": "Linux",
    "python_full_version": "3.12.15",
    "python_version": "3.12",
    "sys_platform": "linux",
}

_CLASSIFIERS = {
    "MIT License": "MIT",
    "MIT No Attribution License (MIT-0)": "MIT-0",
    "Apache Software License": "Apache-2.0",
    "BSD License": "BSD",
    "ISC License (ISCL)": "ISC",
    "Python Software Foundation License": "PSF-2.0",
    "Mozilla Public License 2.0 (MPL 2.0)": "MPL-2.0",
    "GNU Lesser General Public License v3 (LGPLv3)": "LGPL-3.0",
    "GNU Lesser General Public License v3 or later (LGPLv3+)": "LGPL-3.0-or-later",
    "GNU Lesser General Public License v2 (LGPLv2)": "LGPL-2.0",
    "GNU Library or Lesser General Public License (LGPL)": "LGPL",
    "GNU General Public License v2 (GPLv2)": "GPL-2.0",
    "GNU General Public License v3 (GPLv3)": "GPL-3.0",
    "The Unlicense (Unlicense)": "Unlicense",
    "Historical Permission Notice and Disclaimer (HPND)": "HPND",
    "Zope Public License": "ZPL",
    "Eclipse Public License 2.0 (EPL-2.0)": "EPL-2.0",
}

_STRONG = re.compile(r"\b(A?GPL|GPL)", re.I)
_WEAK = re.compile(r"\b(LGPL|MPL|EPL|CDDL|EUPL|OSL|CPL|CC-BY-SA|Artistic)", re.I)
_PERMISSIVE = re.compile(r"\b(MIT|BSD|Apache|ISC|PSF|Python|Zlib|0BSD|Unlicense|CC0|HPND|ZPL|BlueOak|WTFPL|X11|curl|OpenSSL|Public[- ]Domain)", re.I)

#: How every copyleft component is used. Keys: a package name, or ``os:<image role>`` for the base-OS
#: packages of that image (each of them is covered by the image's entry unless listed by name).
COPYLEFT_USES: dict[str, str] = {
    # Python packages (imported by our Python code in the API/worker images; unmodified, from PyPI).
    "psycopg": "LGPL-3.0: the PostgreSQL driver, imported unmodified as a separate Python package (dynamic use, replaceable by the user). Source: PyPI/GitHub.",
    "psycopg-binary": "LGPL-3.0: binary wheel of psycopg (bundles libpq, PostgreSQL licence), imported unmodified.",
    "psycopg-pool": "LGPL-3.0: psycopg's connection pool, imported unmodified.",
    "certifi": "MPL-2.0: the Mozilla CA bundle, read as a data file, unmodified (file-level copyleft: changes to its files would have to be published).",
    "orjson": "Apache-2.0 OR MIT for its own code; one vendored file is MPL-2.0, shipped unmodified inside the compiled extension, imported as a separate package.",
    # Base operating systems of the images: unmodified distribution packages, each a separate program or a
    # dynamically linked system library; sources are published by Debian / Alpine for the exact versions.
    "os:api": "Debian 13 (python:3.12.15-slim): GPL/LGPL packages of the base OS (bash, coreutils, dpkg, apt, tar, grep, sed, util-linux, glibc …) run as separate programs or, for glibc (LGPL-2.1+), are dynamically linked by CPython. libgomp1 (GPL-3.0 with the GCC Runtime Library Exception) is installed by our Dockerfile for Qiskit Aer's OpenMP and dynamically linked; libgcc-s1/libstdc++6 carry the same exception. All unmodified; sources at sources.debian.org.",
    "os:sandbox": "Same Debian 13 base as the api image (python:3.12.15-slim), unmodified, plus Qiskit and NumPy from PyPI.",
    "os:web": "Alpine Linux (caddy:2.11.7-alpine): BusyBox (GPL-2.0) provides the shell and utilities as a separate program; musl (MIT), apk-tools (GPL-2.0, separate program); libcurl/brotli are upgraded unmodified packages. Caddy (Apache-2.0) is the server. Unmodified; sources at the Alpine aports repository.",
    "os:metrics": "Alpine Linux base of victoriametrics/victoria-metrics:v1.155.0 (Apache-2.0): BusyBox (GPL-2.0) provides the shell and utilities (sh for deploy/monitor/start.sh, wget for the health check) as a separate program; musl (MIT), apk-tools, scanelf and musl-utils (GPL-2.0, separate programs, not run). Unmodified; sources at the Alpine aports repository.",
    "os:logs": "victoriametrics/victoria-logs:v1.53.0 (Apache-2.0) on a minimal Debian 13 layer (base-files, netbase: data files, no programs), plus BusyBox 1.37.0 (GPL-2.0) copied unmodified as one static binary from busybox:1.37.0-musl by our Dockerfile and run as a separate program (sh, sed, awk, wget for the health check). trivy does not see the copied binary (no package database entry), so it is named here. Source: busybox.net, release 1.37.0.",
}


#: Copyleft code inside permissively licensed packages (their metadata names only the main licence).
EMBEDDED_NOTES = [
    "NumPy, SciPy and scipy-openblas32 wheels bundle libgfortran and libquadmath (GPL-3.0 with the GCC Runtime Library Exception; libquadmath LGPL-2.1), dynamically loaded, unmodified.",
    "OpenMP runtime libgomp (GPL-3.0 with the GCC Runtime Library Exception), used by Qiskit Aer: installed as Debian's libgomp1 by our Dockerfile and dynamically loaded, unmodified.",
    "docutils (Public Domain OR BSD OR GPL per file): used under its public-domain/BSD terms, imported unmodified.",
]


@dataclass(frozen=True)
class Component:
    name: str
    version: str
    license: str
    ecosystem: str  # pypi | npm | os | go | ...


KIND_LABEL = {
    "strong": "copyleft (GPL family, at least in part)",
    "weak": "weak copyleft (LGPL/MPL family)",
    "permissive": "permissive",
    "unknown": "licence not recorded by the package (see the package's copyright file)",
}


@dataclass
class ImageReport:
    role: str
    ref: str
    os: str = ""
    os_components: list[Component] = field(default_factory=list)
    other: list[Component] = field(default_factory=list)


# -- licences -----------------------------------------------------------------------------------------


def _split_top(expr: str, op: str) -> list[str]:
    """Split on ``op`` (AND/OR) outside parentheses."""
    parts, depth, start = [], 0, 0
    for m in re.finditer(r"\(|\)|\b%s\b" % op, expr):
        tok = m.group(0)
        if tok == "(":
            depth += 1
        elif tok == ")":
            depth -= 1
        elif depth == 0:
            parts.append(expr[start : m.start()])
            start = m.end()
    parts.append(expr[start:])
    return [p.strip() for p in parts if p.strip()]


def _strip_parens(expr: str) -> str:
    e = expr.strip()
    while e.startswith("(") and e.endswith(")") and _split_top(e[1:-1], "OR") and _balanced(e[1:-1]):
        e = e[1:-1].strip()
    return e


def _balanced(expr: str) -> bool:
    depth = 0
    for ch in expr:
        depth += {"(": 1, ")": -1}.get(ch, 0)
        if depth < 0:
            return False
    return depth == 0


def classify(expr: str) -> str:
    """``strong`` (GPL/AGPL), ``weak`` (LGPL, MPL, EPL …), ``permissive`` or ``unknown``.

    An ``OR`` expression with a permissive choice is permissive (we take that option); ``AND`` takes the
    strongest part. GCC's runtime exception keeps GPL code from reaching the linking program: weak."""
    e = _strip_parens(expr or "")
    if not e or e.upper() in ("UNKNOWN", "NOASSERTION", "NONE"):
        return "unknown"
    alternatives = _split_top(e, "OR")
    if len(alternatives) > 1:
        kinds = [classify(p) for p in alternatives]
        for k in ("permissive", "weak", "strong"):
            if k in kinds:
                return k
        return "unknown"
    parts = [p for q in _split_top(e, "AND") for p in q.split(",") if p.strip()]
    if len(parts) > 1:
        kinds = [classify(p) for p in parts]
        for k in ("strong", "weak", "unknown"):
            if k in kinds:
                return k
        return "permissive"
    if re.search(r"exception", e, re.I) and _STRONG.search(e):
        return "weak"
    if _WEAK.search(e):  # before strong: LGPL contains GPL
        return "weak"
    if _STRONG.search(e):
        return "strong"
    if _PERMISSIVE.search(e):
        return "permissive"
    return "unknown"


#: Free-text licence names in package metadata, mapped to SPDX ids.
ALIASES = {
    "apache": "Apache-2.0", "apache 2": "Apache-2.0", "apache 2.0": "Apache-2.0", "apache-2": "Apache-2.0",
    "apache 2.0 license": "Apache-2.0", "apache license 2.0": "Apache-2.0", "apache license, version 2.0": "Apache-2.0",
    "apache 2.0 software license": "Apache-2.0", "apache software license": "Apache-2.0", "apache license": "Apache-2.0",
    "3-clause bsd license": "BSD-3-Clause", "bsd 3-clause": "BSD-3-Clause", "modified bsd license": "BSD-3-Clause",
    "new bsd license": "BSD-3-Clause", "bsd-3": "BSD-3-Clause", "bsd 2-clause": "BSD-2-Clause",
    "mit license": "MIT", "the mit license": "MIT", "isc license": "ISC", "isc license (iscl)": "ISC",
}


def spdx(name: str) -> str:
    return ALIASES.get(name.strip().lower(), name.strip())


def python_license(md: Mapping[str, Any] | Any) -> str:
    """One licence string from a package's core metadata: License-Expression, a short License field,
    else the trove classifiers (joined with OR when there are several)."""
    expr = (md.get("License-Expression") or "").strip()
    if expr:
        return expr
    text = (md.get("License") or "").strip()
    if text and "\n" not in text and len(text) <= 60 and "copyright" not in text.lower() and text.upper() != "UNKNOWN":
        if classify(spdx(text)) != "unknown":
            return spdx(text)
    classifiers = md.get_all("Classifier") if hasattr(md, "get_all") else md.get("Classifier", [])
    found = []
    for c in classifiers or []:
        if c.startswith("License :: "):
            label = c.split(" :: ")[-1]
            name = _CLASSIFIERS.get(label, label)
            if name not in found and label != "OSI Approved":
                found.append(name)
    return " OR ".join(found) if found else "UNKNOWN"


def cdx_license(component: Mapping[str, Any]) -> str:
    """A CycloneDX component's licence(s) as one expression."""
    names = []
    for entry in component.get("licenses") or []:
        if "expression" in entry:
            names.append(str(entry["expression"]))
        else:
            lic = entry.get("license") or {}
            names.append(str(lic.get("id") or lic.get("name") or ""))
    names = [n for n in names if n]
    return " AND ".join(dict.fromkeys(names)) if names else "UNKNOWN"


def group(components: Iterable[Component]) -> dict[str, list[Component]]:
    """Components by licence, licences sorted, components sorted by name."""
    out: dict[str, list[Component]] = defaultdict(list)
    for c in components:
        out[c.license].append(c)
    return {k: sorted(out[k], key=lambda c: (c.name.lower(), c.version)) for k in sorted(out, key=str.lower)}


def unexplained(components: Iterable[Component], role: str | None = None) -> list[Component]:
    """Copyleft (strong or weak) components with no entry in ``COPYLEFT_USES``. OS packages of an image are
    explained by that image's ``os:<role>`` entry."""
    missing = []
    for c in components:
        if classify(c.license) not in ("strong", "weak"):
            continue
        if COPYLEFT_USES.get(c.name):
            continue
        if c.ecosystem == "os" and role and COPYLEFT_USES.get(f"os:{role}"):
            continue
        missing.append(c)
    return missing


# -- collectors ----------------------------------------------------------------------------------------


def shipped_python(lock_export: str | None = None) -> list[tuple[str, str]]:
    """(name, version) of every non-dev Python package the images install, from ``uv export``."""
    from packaging.markers import Marker

    if lock_export is None:
        lock_export = subprocess.run(
            ["uv", "export", "--frozen", "--no-dev", "--no-hashes", "--all-packages", "--no-emit-workspace", "--no-header"],
            cwd=ROOT, capture_output=True, text=True, check=True,
        ).stdout
    out = []
    for line in lock_export.splitlines():
        line = line.strip()
        if not line or line.startswith(("#", "-")):
            continue
        spec, _, marker = line.partition(";")
        name, _, version = spec.strip().partition("==")
        if marker.strip() and not Marker(marker.strip()).evaluate(dict(TARGET_ENV)):
            continue
        out.append((name.strip(), version.strip()))
    return sorted(set(out))


def python_components(packages: Iterable[tuple[str, str]]) -> list[Component]:
    found = []
    for name, version in packages:
        try:
            md = metadata.metadata(name)
            lic = python_license(md)
            if md.get("Version") != version:
                raise SystemExit(f"sbom: {name} {md.get('Version')} is installed, uv.lock has {version}: run `uv sync --locked` first")
        except metadata.PackageNotFoundError:
            raise SystemExit(f"sbom: {name} {version} is not installed: run `uv sync --locked` first") from None
        found.append(Component(_norm(name), version, lic, "pypi"))
    return found


def npm_components(lockfile: Path, bundled: re.Pattern[str] | None = None) -> list[Component]:
    """Packages of an npm v3 lockfile that ship: not ``dev`` (frontend), or matching ``bundled`` (docs).
    Local workspace packages (``file:``) are ours and left out."""
    data = json.loads(lockfile.read_text())
    out = []
    for path, pkg in (data.get("packages") or {}).items():
        if not path or "node_modules/" not in path or pkg.get("link"):
            continue
        name = pkg.get("name") or path.rsplit("node_modules/", 1)[-1]
        if name.startswith("@qstudio/"):
            continue
        ships = bundled.match(name) is not None if bundled else not pkg.get("dev")
        if not ships:
            continue
        lic = pkg.get("license") or "UNKNOWN"
        out.append(Component(name, str(pkg.get("version", "")), str(lic), "npm"))
    return sorted(set(out), key=lambda c: (c.name, c.version))


def image_report(role: str, ref: str, sbom: Mapping[str, Any]) -> ImageReport:
    rep = ImageReport(role, ref)
    for comp in sbom.get("components") or []:
        if comp.get("type") == "operating-system":
            rep.os = f"{comp.get('name', '')} {comp.get('version', '')}".strip()
            continue
        if comp.get("type") not in ("library", None):
            continue
        props = {p.get("name"): p.get("value") for p in comp.get("properties") or []}
        kind = str(props.get("aquasecurity:trivy:PkgType") or "")
        c = Component(str(comp.get("name")), str(comp.get("version", "")), cdx_license(comp), "os" if kind in ("debian", "alpine", "ubuntu", "redhat", "wolfi") else kind or "other")
        (rep.os_components if c.ecosystem == "os" else rep.other).append(c)
    return rep


def role_of(ref: str) -> str:
    """The image's role (``IMAGE_ROLES``); the Railway scheduler, worker and instance-runtime images are the api image's contents."""
    base = ref.split("/")[-1].split(":")[0].split("@")[0]
    if base.endswith(("-scheduler", "-worker-sim", "-worker-qpu", "-instance")):
        return "api"
    for role in IMAGE_ROLES:
        if base.endswith(f"-{role}") or base == role:
            return role
    return base


# -- trivy -----------------------------------------------------------------------------------------------


def _docker(cmd: list[str], **kw: Any) -> subprocess.CompletedProcess[str]:
    return subprocess.run(cmd, capture_output=True, text=True, **kw)


def trivy_fs(target: str, dev: bool = False) -> dict[str, Any]:
    """``trivy fs`` over one lockfile of the repository (mounted read-only); ``dev`` keeps dev dependencies."""
    extra = ["--include-dev-deps"] if dev else []
    out = _docker(["docker", "run", "--rm", "-v", f"{ROOT}:/src:ro", "-v", f"{TRIVY_CACHE}:/root/.cache/trivy", TRIVY, "fs", "--format", "cyclonedx", "--quiet", *extra, f"/src/{target}"])
    if out.returncode:
        raise SystemExit(f"sbom: trivy fs {target} failed: {out.stderr.strip()[-400:]}")
    return dict(json.loads(out.stdout))


def trivy_image(ref: str) -> dict[str, Any]:
    with tempfile.TemporaryDirectory() as tmp:
        tar = Path(tmp) / "image.tar"
        saved = _docker(["docker", "save", "-o", str(tar), ref])
        if saved.returncode:
            raise SystemExit(f"sbom: cannot save {ref} (build it first): {saved.stderr.strip()[:200]}")
        out = _docker(["docker", "run", "--rm", "-v", f"{tmp}:/scan:ro", "-v", f"{TRIVY_CACHE}:/root/.cache/trivy", TRIVY, "image", "--input", "/scan/image.tar", "--format", "cyclonedx", "--quiet"])
        if out.returncode:
            raise SystemExit(f"sbom: trivy image {ref} failed: {out.stderr.strip()[-400:]}")
        return dict(json.loads(out.stdout))


def enrich(sbom: dict[str, Any], licences: Mapping[str, str]) -> dict[str, Any]:
    """Add each component's licence (by normalised name) where trivy left it empty."""
    for comp in sbom.get("components") or []:
        lic = licences.get(_norm(str(comp.get("name", ""))))
        if lic and lic != "UNKNOWN" and not comp.get("licenses"):
            comp["licenses"] = [{"expression": lic}] if re.search(r"\b(AND|OR|WITH)\b", lic) else [{"license": {"name": lic}}]
    return sbom


def _norm(name: str) -> str:
    return re.sub(r"[-_.]+", "-", name).lower()


# -- NOTICE ----------------------------------------------------------------------------------------------

DEPS_BEGIN, DEPS_END = "<!-- deps:begin (scripts/sbom.py) -->", "<!-- deps:end -->"
IMAGES_BEGIN, IMAGES_END = "<!-- images:begin (scripts/sbom.py --images) -->", "<!-- images:end -->"

HEADER = """Qaulium Studio
Copyright (c) 2026 Qaulium AI. All rights reserved. See LICENSE.

Qaulium Studio's own code is proprietary (LICENSE) and is not listed here: the Python packages
qstudio* (licence LicenseRef-Proprietary), the npm packages qaulium-studio, qstudio-docs and @qstudio/*
(UNLICENSED, private) and the node manifests (LicenseRef-Proprietary).

This product includes third-party software. Each component is licensed under its own terms, listed
below by licence. Generated by scripts/sbom.py from uv.lock, frontend/package-lock.json,
docs/package-lock.json and the release images; regenerate with `uv run python scripts/sbom.py`
(and `--images` for the image section). Do not edit between the markers by hand.
Component licences of the deployment platform's separately run services (PostgreSQL, Valkey, RustFS,
VictoriaMetrics, OpenTelemetry Collector, ...) are reviewed in docs/deploy/LICENSE_REVIEW.md; we ship
references to those images, not the images themselves.
"""


def render_copyleft(sections: Mapping[str, Iterable[Component]], images: Iterable[ImageReport] = ()) -> list[str]:
    lines = ["## Copyleft components in shipped images and how they are used", ""]
    if sections:
        lines += [f"- {note}" for note in EMBEDDED_NOTES]
    for title, comps in sections.items():
        for c in sorted((c for c in comps if classify(c.license) in ("strong", "weak")), key=lambda c: c.name.lower()):
            lines.append(f"- {c.name} {c.version} ({c.license}; {title}): {COPYLEFT_USES.get(c.name) or 'NOT EXPLAINED'}")
    for rep in images:
        os_copyleft = sorted({c.name for c in rep.os_components if classify(c.license) in ("strong", "weak")})
        if os_copyleft:
            lines.append(f"- base OS of the {rep.role} image ({len(os_copyleft)} packages: {', '.join(os_copyleft)}): {COPYLEFT_USES.get('os:' + rep.role) or 'NOT EXPLAINED'}")
        for c in sorted((c for c in rep.other if classify(c.license) in ("strong", "weak") and c.ecosystem not in ("python-pkg",)), key=lambda c: c.name):
            lines.append(f"- {c.name} {c.version} ({c.license}; {rep.role} image, {c.ecosystem}): {COPYLEFT_USES.get(c.name) or 'NOT EXPLAINED'}")
    lines.append("")
    return lines


def render_deps(sections: Mapping[str, list[Component]]) -> str:
    lines = [DEPS_BEGIN, ""]
    lines += render_copyleft(sections)
    for title, comps in sections.items():
        lines += [f"## {title} ({len(comps)} packages)", ""]
        for lic, members in group(comps).items():
            lines.append(f"### {lic} ({len(members)})")
            lines.append(", ".join(f"{c.name} {c.version}" for c in members))
            lines.append("")
    lines.append(DEPS_END)
    return "\n".join(lines)


def render_images(images: list[ImageReport]) -> str:
    lines = [IMAGES_BEGIN, ""]
    if not images:
        lines += ["## Release images", "", "Not generated yet: run `scripts/sbom.py --images` with the images built.", ""]
    else:
        lines += render_copyleft({}, images)
        lines[lines.index("## Copyleft components in shipped images and how they are used")] = "## Copyleft components of the release images (base OS and copied programs)"
        for rep in images:
            lines += [f"## Image: {rep.role} ({IMAGE_ROLES.get(rep.role, rep.ref)})", ""]
            if rep.os:
                lines.append(f"Base OS: {rep.os}.")
            lines.append(
                f"OS packages ({len(rep.os_components)}), by kind of licence (names only; versions follow the base image; "
                "each package's full licence list is in the image SBOM, image-<role>.cdx.json):"
            )
            lines.append("")
            by_kind: dict[str, set[str]] = defaultdict(set)
            for c in rep.os_components:
                by_kind[classify(c.license)].add(c.name)
            for kind in ("strong", "weak", "permissive", "unknown"):
                if by_kind.get(kind):
                    lines.append(f"- {KIND_LABEL[kind]}: {', '.join(sorted(by_kind[kind]))}")
            kinds: dict[str, dict[str, set[str]]] = defaultdict(lambda: defaultdict(set))
            for c in rep.other:
                kinds[c.ecosystem][c.license].add(c.name)
            for kind in sorted(kinds):
                count = sum(len(v) for v in kinds[kind].values())
                if kind == "python-pkg" and rep.role == "api":
                    lines.append(f"- Python packages ({count}): as listed under \"Python packages\" above, plus Qaulium Studio's own packages")
                    continue
                if kind == "gobinary" and set(kinds[kind]) == {"UNKNOWN"}:
                    names = sorted(kinds[kind]["UNKNOWN"])
                    lines.append(f"- Go modules compiled into the server binary ({count}; Go binaries record no licences; Caddy and VictoriaLogs themselves are Apache-2.0 (docs/deploy/LICENSE_REVIEW.md); module licences are not scanned): {', '.join(names)}")
                    continue
                parts = "; ".join(f"{lic}: {', '.join(sorted(names))}" for lic, names in sorted(kinds[kind].items(), key=lambda kv: kv[0].lower()))
                lines.append(f"- {kind} components ({count}): {parts}")
            lines.append("")
    lines.append(IMAGES_END)
    return "\n".join(lines)


def _between(text: str, begin: str, end: str) -> str | None:
    i, j = text.find(begin), text.find(end)
    return text[i : j + len(end)] if i >= 0 and j > i else None


def compose_notice(deps: str, images: str) -> str:
    return f"{HEADER}\n{deps}\n\n{images}\n"


def deps_sections() -> dict[str, list[Component]]:
    return {
        "Python packages (API, scheduler and worker images)": python_components(shipped_python()),
        "npm packages bundled into the web frontend": npm_components(ROOT / "frontend" / "package-lock.json"),
        "npm packages bundled into the docs site (/docs/ in the web image)": npm_components(ROOT / "docs" / "package-lock.json", DOCS_BUNDLED),
    }


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0], formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--check", action="store_true", help="fail if NOTICE is not current (deps; with --images also images); writes nothing")
    ap.add_argument("--images", action="store_true", help="also scan the release images (built beforehand)")
    ap.add_argument("--image", action="append", default=[], help=f"an image to scan (repeatable; default {', '.join(DEFAULT_IMAGES)})")
    ap.add_argument("--out", type=Path, default=OUT, help="where the SBOMs go (default dist/sbom)")
    ap.add_argument("--no-sbom", action="store_true", help="NOTICE only: skip the trivy SBOM files (no Docker)")
    ap.add_argument("--no-notice", action="store_true", help="with --images: only the image SBOMs, NOTICE untouched")
    args = ap.parse_args(argv)

    sections = deps_sections()
    problems = [f"{c.name} {c.version} ({c.license}): copyleft without an entry in COPYLEFT_USES (scripts/sbom.py)" for comps in sections.values() for c in unexplained(comps)]

    images: list[ImageReport] = []
    if args.images:
        for ref in args.image or list(DEFAULT_IMAGES):
            role = role_of(ref)
            sbom = trivy_image(ref)
            if not args.check:
                args.out.mkdir(parents=True, exist_ok=True)
                (args.out / f"image-{role}.cdx.json").write_text(json.dumps(sbom, indent=1) + "\n")
            rep = image_report(role, ref, sbom)
            images.append(rep)
            problems += [f"{c.name} {c.version} ({c.license}) in {ref}: copyleft without an entry in COPYLEFT_USES" for c in unexplained(rep.os_components + [c for c in rep.other if c.ecosystem != "python-pkg"], role)]

    if args.no_notice and not args.check:
        for p in problems:
            print(f"sbom: {p}", file=sys.stderr)
        print(f"sbom: {len(images)} image SBOM(s) in {args.out}; NOTICE untouched")
        return 1 if problems else 0

    current = NOTICE.read_text() if NOTICE.exists() else ""
    deps = render_deps(sections)
    image_block = render_images(images) if args.images else (_between(current, IMAGES_BEGIN, IMAGES_END) or render_images([]))
    wanted = compose_notice(deps, image_block)

    if args.check:
        if _between(current, DEPS_BEGIN, DEPS_END) != deps:
            problems.append("NOTICE: the dependency sections are not current: run `uv run python scripts/sbom.py --no-sbom`")
        if args.images and _between(current, IMAGES_BEGIN, IMAGES_END) != image_block:
            # Base images move (unpinned apk/apt upgrades): report, do not fail.
            print("sbom: warning: the image section of NOTICE differs from these images; regenerate with --images", file=sys.stderr)
        for p in problems:
            print(f"sbom: {p}", file=sys.stderr)
        if not problems:
            print(f"sbom: NOTICE current ({sum(len(v) for v in sections.values())} dependency packages{', %d images' % len(images) if images else ''})")
        return 1 if problems else 0

    if not args.no_sbom:
        args.out.mkdir(parents=True, exist_ok=True)
        py_lic = {_norm(c.name): c.license for c in sections["Python packages (API, scheduler and worker images)"]}
        (args.out / "python.cdx.json").write_text(json.dumps(enrich(trivy_fs("uv.lock"), py_lic), indent=1) + "\n")
        for folder in ("frontend", "docs"):
            comps = npm_components(ROOT / folder / "package-lock.json", re.compile(".*"))
            sbom = enrich(trivy_fs(f"{folder}/package-lock.json", dev=folder == "docs"), {_norm(c.name): c.license for c in comps})
            (args.out / f"npm-{folder}.cdx.json").write_text(json.dumps(sbom, indent=1) + "\n")
    NOTICE.write_text(wanted)
    for p in problems:
        print(f"sbom: {p}", file=sys.stderr)
    print(f"sbom: NOTICE written; SBOMs in {args.out if not args.no_sbom else '(skipped)'}")
    return 1 if problems else 0


if __name__ == "__main__":
    raise SystemExit(main())
