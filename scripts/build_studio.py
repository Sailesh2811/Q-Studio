"""Assemble what the desktop app runs: desktop/build/studio-<platform>.

    uv run python scripts/build_studio.py linux     # desktop/build/studio-linux
    uv run python scripts/build_studio.py win       # desktop/build/studio-win

Each folder holds:

* ``python/``: CPython 3.12 from python-build-standalone (the build uv installs), checked against the
  release's published SHA-256, with every third-party package of ``uv.lock`` installed into its
  ``site-packages`` for that platform (wheels only, nothing is compiled);
* ``backend/``, ``config/``, ``templates/``, ``schemas/``: Qaulium Studio's own code and data, in the same
  layout as the repository, so every path the code computes from its own location still holds;
* ``frontend/dist``: the built interface (run ``npm run build`` in ``frontend/`` first);
* ``qstudio.pth`` in ``site-packages`` puts the backend packages on ``sys.path``.

Network: downloads the CPython archive, its checksum list and the wheels (from PyPI, through uv).
"""

from __future__ import annotations

import hashlib
import json
import shutil
import subprocess
import sys
import tarfile
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
OUT = ROOT / "desktop" / "build"
CACHE = ROOT / "desktop" / ".cache"
PYTHON = "3.12"
TARGETS = {
    "linux": {"uv_key": "linux-x86_64-gnu", "platform": "x86_64-manylinux_2_28", "site": "lib/python3.12/site-packages"},
    "win": {"uv_key": "windows-x86_64-none", "platform": "x86_64-pc-windows-msvc", "site": "Lib/site-packages"},
}
DATA_DIRS = ("config", "templates", "schemas")
SKIP_DIRS = {"__pycache__", "tests", ".pytest_cache", ".mypy_cache", "build", "dist", "image"}
USER_AGENT = "qaulium-studio-build"


def run(*cmd: str, **kw: object) -> str:
    print("+", " ".join(cmd), flush=True)
    return subprocess.run(cmd, check=True, text=True, capture_output=True, cwd=ROOT, **kw).stdout  # type: ignore[call-overload]


def fetch(url: str, dest: Path) -> Path:
    if dest.exists():
        return dest
    dest.parent.mkdir(parents=True, exist_ok=True)
    print("download", url, flush=True)
    req = urllib.request.Request(url, headers={"User-Agent": USER_AGENT})
    tmp = dest.with_suffix(dest.suffix + ".part")
    with urllib.request.urlopen(req, timeout=120) as r, tmp.open("wb") as f:  # noqa: S310 - https, a fixed host
        shutil.copyfileobj(r, f)
    tmp.rename(dest)
    return dest


def python_archive(target: str) -> tuple[Path, str]:
    """The CPython archive for ``target``, verified; returns (path, version)."""
    listing = json.loads(run("uv", "python", "list", "--all-platforms", "--only-downloads", "--show-urls", "--output-format", "json"))
    key_part = TARGETS[target]["uv_key"]
    found = [x for x in listing if x["key"].startswith(f"cpython-{PYTHON}.") and x["key"].endswith(key_part)]
    if not found:
        raise SystemExit(f"uv lists no CPython {PYTHON} for {key_part}")
    entry = sorted(found, key=lambda x: [int(p) for p in x["key"].split("-")[1].split(".")])[-1]
    url = entry["url"]
    name = url.rsplit("/", 1)[1].replace("%2B", "+")
    archive = fetch(url, CACHE / name)
    sums = fetch(url.rsplit("/", 1)[0] + "/SHA256SUMS", CACHE / f"SHA256SUMS-{url.split('/')[-2]}")
    expected = next((line.split()[0] for line in sums.read_text().splitlines() if line.endswith(name)), None)
    actual = hashlib.sha256(archive.read_bytes()).hexdigest()
    if expected != actual:
        archive.unlink()
        raise SystemExit(f"{name}: SHA-256 {actual} is not the published {expected}")
    print(f"verified {name} sha256 {actual}", flush=True)
    return archive, entry["key"].split("-")[1]


def requirements() -> Path:
    """Every third-party package uv.lock pins for the application (no dev tools, no workspace packages)."""
    req = CACHE / "requirements.txt"
    req.parent.mkdir(parents=True, exist_ok=True)
    run("uv", "export", "--frozen", "--no-dev", "--no-emit-workspace", "--no-hashes", "--no-annotate", "--no-header", "-o", str(req))
    return req


def copy_tree(src: Path, dest: Path) -> None:
    def ignore(_dir: str, names: list[str]) -> set[str]:
        return {n for n in names if n in SKIP_DIRS or n.endswith((".pyc", ".pyo"))}

    shutil.copytree(src, dest, ignore=ignore, dirs_exist_ok=True)


#: The extensions this installation includes (the first-run Extensions step lists them in this order): the
#: five first-party extensions, then the interoperability ones.
BUNDLED_EXTENSIONS = ("quantum-architect", "compiler-observatory", "quantum-profiler", "quantum-debugger", "reliability-analyzer", "openqasm", "tket", "qaulium-themes", "qaulium-editor-tools", "qaulium-git", "qaulium-cpp-tools", "qaulium-cpp-pack", "qaulium-sdk-manager")


def bundle_extensions(dest: Path) -> None:
    """``<dest>/extensions-bundled``: each extension as a package and bundled.json (qstudio_ext.bundled)."""
    sys.path.insert(0, str(ROOT / "backend" / "qstudio_ext"))
    from qstudio_ext import bundled

    run(sys.executable, str(ROOT / "scripts" / "sync_extension_ui.py"), "--check")
    doc = bundled.write([ROOT / "extensions" / n for n in BUNDLED_EXTENSIONS], dest / "extensions-bundled")
    print(f"bundled {len(doc['extensions'])} extensions ({sum(e['size'] for e in doc['extensions']):,} bytes)")


def build(target: str) -> Path:
    spec = TARGETS[target]
    dest = OUT / f"studio-{target}"
    if dest.exists():
        shutil.rmtree(dest)
    dest.mkdir(parents=True)

    archive, version = python_archive(target)
    with tarfile.open(archive) as tf:
        tf.extractall(dest, filter="data")  # the archive's top folder is python/
    site = dest / "python" / spec["site"]
    if not site.is_dir():
        raise SystemExit(f"no {site} in the CPython archive")

    run(
        "uv", "pip", "install", "--no-deps", "--only-binary", ":all:", "--no-config",
        "--python-platform", spec["platform"], "--python-version", PYTHON,
        "--target", str(site), "-r", str(requirements()),
    )

    # Qaulium Studio's own packages, in the repository's layout.
    packages = []
    for pkg_dir in sorted((ROOT / "backend").iterdir()):
        if not (pkg_dir / "pyproject.toml").is_file() or pkg_dir.name == "qstudio_build_native":
            continue
        for child in pkg_dir.iterdir():
            if child.is_dir() and (child / "__init__.py").is_file():
                copy_tree(child, dest / "backend" / pkg_dir.name / child.name)
        for module in pkg_dir.glob("*.py"):
            if module.name != "setup.py":
                (dest / "backend" / pkg_dir.name).mkdir(parents=True, exist_ok=True)
                shutil.copy2(module, dest / "backend" / pkg_dir.name / module.name)
        packages.append(pkg_dir.name)
    for name in DATA_DIRS:
        copy_tree(ROOT / name, dest / name)
    dist = ROOT / "frontend" / "dist"
    if not (dist / "index.html").is_file():
        raise SystemExit("frontend/dist is missing: run `npm run build` in frontend/ first")
    copy_tree(dist, dest / "frontend" / "dist")
    for name in ("LICENSE", "NOTICE"):
        shutil.copy2(ROOT / name, dest / name)
    bundle_extensions(dest)

    # Each package's metadata (entry points: the simulators register themselves as ``qstudio.backends``;
    # versions), taken from its own wheel. The code itself runs from backend/ (above).
    wheels = CACHE / "wheels"
    if wheels.exists():
        shutil.rmtree(wheels)
    for pkg_dir in sorted((ROOT / "backend").iterdir()):
        if (pkg_dir / "pyproject.toml").is_file() and pkg_dir.name != "qstudio_build_native":
            run("uv", "build", "--wheel", "--no-build-logs", "-o", str(wheels), str(pkg_dir))
    import zipfile

    for wheel in sorted(wheels.glob("*.whl")):
        if wheel.name.startswith("qstudio_build_native"):
            continue
        with zipfile.ZipFile(wheel) as zf:
            for member in zf.namelist():
                if member.split("/", 1)[0].endswith(".dist-info"):
                    zf.extract(member, site)

    # sys.path entries, relative to site-packages (site.addpackage joins them to it).
    rel = Path(*([".."] * len(Path(spec["site"]).parts))) / ".." / "backend"
    lines = [str(rel / p).replace("\\", "/") for p in packages]
    (site / "qstudio.pth").write_text("\n".join(lines) + "\n")
    # The glibc static-TLS hook qstudio-exec installs (Linux; it does nothing elsewhere).
    shutil.copy2(ROOT / "backend" / "qstudio_exec" / "qstudio_gomp_preload.pth", site / "qstudio_gomp_preload.pth")

    # Byte-code for every module, made here: otherwise Python writes __pycache__ into the installation folder
    # on first use (as root, files the package manager does not know, so they outlive an uninstall). The .pyc
    # format is the same on every platform for one Python version; "unchecked-hash" does not depend on the
    # files' modification times, which packaging may change.
    if sys.version_info[:2] != (3, 12):
        raise SystemExit("run this with Python 3.12 (uv run): the byte-code must match the bundled CPython")
    compiled = subprocess.run(
        [sys.executable, "-m", "compileall", "-q", "-j", "0", "--invalidation-mode", "unchecked-hash", str(dest / "python"), str(dest / "backend")],
        capture_output=True, text=True,
    )
    failures = [line for line in compiled.stdout.splitlines() if line.startswith("***")]
    print(f"byte-compiled ({len(failures)} files could not be compiled and stay source-only)", flush=True)

    size = sum(f.stat().st_size for f in dest.rglob("*") if f.is_file())
    (dest / "BUILD.json").write_text(json.dumps({"target": target, "python": version, "python_archive": archive.name, "bytes": size, "packages": packages}, indent=2))
    print(f"{dest}: {size / 2**20:.0f} MiB, CPython {version}", flush=True)
    return dest


if __name__ == "__main__":
    targets = sys.argv[1:] or ["linux", "win"]
    for t in targets:
        if t not in TARGETS:
            raise SystemExit(f"unknown target {t!r} (linux, win)")
        build(t)
