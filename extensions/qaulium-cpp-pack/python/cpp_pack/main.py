"""Service commands of qaulium.cpp-pack. Each is ``function(ctx, payload)``.

How the pack knows its components: a service process cannot call the host's store API, but the host starts
it with ``ctx.data`` = ``<store root>/data/<id>``, and the store keeps what is installed in
``<store root>/state.json``. The pack reads that file (read only). This depends on the store's on-disk layout
(documented at the top of ``qstudio_ext/store.py``); if the layout is not found the commands say so instead
of guessing. The pack cannot *install* anything: installing is the person's action (or the REST route
``POST /v1/extensions/bundled/<id>/install``), so the pack reports the exact steps."""

from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
import sys
from pathlib import Path
from typing import Any

#: (id, what it is for). The version ranges come from the pack's own manifest (``dependencies.extensions``).
COMPONENTS = [
    ("qaulium.cpp-tools", "C/C++ diagnostics, navigation, formatting, build and run"),
    ("qaulium.themes", "Colour themes"),
    ("qaulium.editor-tools", "Snippets, formatters and linters for Python, OpenQASM and Markdown"),
    ("qaulium.git", "Git"),
]

#: Toolchain roles. A role is satisfied when any of its tools is on PATH.
ROLES = [
    ("cpp-compiler", "A C++ compiler", ["g++", "clang++", "cl"], True),
    ("c-compiler", "A C compiler", ["gcc", "clang", "cl"], True),
    ("build-tool", "A build tool", ["cmake", "make", "mingw32-make", "ninja"], True),
    ("debugger", "A debugger", ["gdb", "lldb"], False),
    ("formatter", "clang-format (for the Format command)", ["clang-format"], False),
    ("language-server", "clangd (not used by this version; informational)", ["clangd"], False),
]

FIX_WINDOWS = {
    "cpp-compiler": "Install a C++ compiler: MSYS2 (`pacman -S mingw-w64-ucrt-x86_64-gcc`), WinLibs/TDM-GCC, or LLVM (`winget install -e --id LLVM.LLVM`); put its bin folder on PATH",
    "c-compiler": "Install a C compiler (the same packages as the C++ compiler include it)",
    "build-tool": "Install CMake (`winget install -e --id Kitware.CMake`) or GNU make (MSYS2 `pacman -S make`)",
    "debugger": "Install gdb (MSYS2 `pacman -S mingw-w64-ucrt-x86_64-gdb`) or lldb (LLVM)",
    "formatter": "Install LLVM (`winget install -e --id LLVM.LLVM`); clang-format ships with it",
    "language-server": "Install LLVM (`winget install -e --id LLVM.LLVM`); clangd ships with it",
}
FIX_POSIX = {
    "cpp-compiler": "Install g++ or clang++: `sudo apt install build-essential`, `sudo dnf install gcc-c++` or `xcode-select --install`",
    "c-compiler": "Install gcc or clang (installed with the C++ compiler packages)",
    "build-tool": "Install cmake or make: `sudo apt install cmake make` or `brew install cmake`",
    "debugger": "Install gdb (`sudo apt install gdb`) or lldb (`sudo apt install lldb`, or Xcode tools on macOS)",
    "formatter": "Install clang-format: `sudo apt install clang-format` or `brew install clang-format`",
    "language-server": "Install clangd: `sudo apt install clangd` or `brew install llvm`",
}


# ------------------------------------------------------------------------------------------ versions


def _ver(v: str) -> tuple[int, int, int, bool]:
    m = re.match(r"^(\d+)(?:\.(\d+))?(?:\.(\d+))?(-[0-9A-Za-z.-]+)?$", v.strip())
    if not m:
        raise ValueError(f"not a version: {v!r}")
    return int(m.group(1)), int(m.group(2) or 0), int(m.group(3) or 0), m.group(4) is not None


def satisfies(version: str, rng: str) -> bool:
    """The range forms used for dependencies: exact, ``^x.y.z``, ``~x.y.z``, ``>=a <b`` sets, ``x``/``*``, and ``a || b``."""
    try:
        v = _ver(version)
    except ValueError:
        return False
    for alt in rng.split("||"):
        parts = alt.split()
        ok = bool(parts)
        for p in parts:
            try:
                ok = ok and _match(v, p)
            except ValueError:
                ok = False
        if ok:
            return True
    return False


def _match(v: tuple[int, int, int, bool], p: str) -> bool:
    if p == "*":
        return True
    if p.startswith("^"):
        b = _ver(p[1:])
        hi = (b[0] + 1, 0, 0) if b[0] > 0 else ((0, b[1] + 1, 0) if b[1] > 0 else (0, 0, b[2] + 1))
        return v[:3] >= b[:3] and v[:3] < hi and (not v[3] or b[3])
    if p.startswith("~"):
        b = _ver(p[1:])
        return v[:3] >= b[:3] and v[:3] < (b[0], b[1] + 1, 0) and (not v[3] or b[3])
    for op in (">=", "<=", ">", "<", "="):
        if p.startswith(op):
            b = _ver(p[len(op):])
            c = (v[:3] > b[:3]) - (v[:3] < b[:3])
            return {">=": c >= 0, "<=": c <= 0, ">": c > 0, "<": c < 0, "=": c == 0}[op]
    m = re.match(r"^(\d+)(?:\.(\d+|x))?(?:\.(\d+|x))?$", p)
    if m and (m.group(2) in (None, "x") or m.group(3) in (None, "x")):
        return v[0] == int(m.group(1)) and (m.group(2) in (None, "x") or v[1] == int(m.group(2)))
    return v[:3] == _ver(p)[:3]


# ------------------------------------------------------------------------------------------ the store


def _own_ranges(ctx: Any) -> dict[str, str]:
    manifest = json.loads((Path(ctx.folder) / "extension.json").read_text(encoding="utf-8"))
    return dict((manifest.get("dependencies") or {}).get("extensions") or {})


def _state(ctx: Any) -> tuple[dict[str, Any] | None, str]:
    root = Path(ctx.data).parent.parent
    path = root / "state.json"
    if not path.is_file() and (root / "packages").is_dir() and (root / "data").is_dir():
        return {}, ""  # a store that exists but has installed nothing yet writes no state.json
    if not path.is_file():
        return None, f"the extension store file {path} was not found (the pack expects <store>/data/<id> as its data folder); component status is unknown"
    try:
        doc = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        return None, f"cannot read the extension store file {path}: {exc}"
    return dict(doc.get("extensions") or {}), ""


def components(ctx: Any, payload: Any = None) -> dict[str, Any]:
    """Each component of the pack: installed, enabled, version against the required range, health, and the fix."""
    ranges = _own_ranges(ctx)
    state, problem = _state(ctx)
    rows: list[dict[str, Any]] = []
    for cid, role in COMPONENTS:
        rng = ranges.get(cid, "*")
        row: dict[str, Any] = {"id": cid, "role": role, "requires": rng}
        if state is None:
            row.update(known=False, ok=False, installed=None, fix="Open the Extensions page and check that this extension is installed and enabled")
        else:
            info = state.get(cid)
            if info is None:
                row.update(known=True, installed=False, ok=False, state="missing", fix=_install_step(cid))
            else:
                ver = str(info.get("version", ""))
                problems = []
                if not info.get("enabled", True):
                    problems.append("disabled")
                if info.get("status") == "crashed":
                    problems.append(f"crashed: {info.get('problem')}")
                if not satisfies(ver, rng):
                    problems.append(f"version {ver} does not satisfy {rng}")
                fix = None
                if "disabled" in problems:
                    fix = f"Enable {cid} on the Extensions page"
                elif any(p.startswith("version") for p in problems):
                    fix = f"Update {cid} to a version satisfying {rng}"
                elif problems:
                    fix = f"Reset or reinstall {cid} on the Extensions page"
                row.update(known=True, installed=True, version=ver, enabled=bool(info.get("enabled", True)), source=info.get("source"), ok=not problems,
                           state="ok" if not problems else "; ".join(problems), fix=fix)
        rows.append(row)
    return {"pack": "qaulium.cpp-pack", "components": rows, "complete": state is not None and all(r["ok"] for r in rows), "warning": problem or None,
            "limits": "The pack reads the extension store; it cannot install or enable extensions itself."}


def _install_step(cid: str) -> str:
    return f"Install {cid}: Extensions page, bundled extensions, Install (the REST route is POST /v1/extensions/bundled/{cid}/install)"


# ------------------------------------------------------------------------------------------ the toolchain


def _which(name: str) -> str | None:
    p = shutil.which(name)
    return os.path.abspath(p) if p else None


def _version(path: str) -> str | None:
    try:
        r = subprocess.run([path, "--version"], capture_output=True, timeout=15, shell=False)
    except (OSError, subprocess.TimeoutExpired):
        return None
    text = (r.stdout or r.stderr).decode("utf-8", "replace").strip().splitlines()
    return text[0].strip() if text else None


def toolchain(ctx: Any = None, payload: Any = None) -> dict[str, Any]:
    fixes = FIX_WINDOWS if sys.platform == "win32" else FIX_POSIX
    roles = []
    for rid, label, tools, required in ROLES:
        found = []
        for t in tools:
            p = _which(t)
            if p:
                found.append({"tool": t, "path": p, "version": _version(p) if t != "cl" else None})
        roles.append({"role": rid, "label": label, "required": required, "ok": bool(found), "found": found, "fix": None if found else fixes[rid]})
    missing = [r for r in roles if not r["ok"]]
    return {"roles": roles, "missing": [{"role": r["role"], "label": r["label"], "required": r["required"], "fix": r["fix"]} for r in missing],
            "ready": all(r["ok"] for r in roles if r["required"]), "platform": sys.platform}


# ------------------------------------------------------------------------------------------ the plan


def install_plan(ctx: Any, payload: Any = None) -> dict[str, Any]:
    """Ordered, exact steps to complete the set: extensions first, then tools."""
    comps = components(ctx)
    tc = toolchain()
    steps: list[dict[str, str]] = []
    for c in comps["components"]:
        if c["fix"]:
            steps.append({"kind": "extension", "target": c["id"], "action": c["fix"]})
    for m in tc["missing"]:
        steps.append({"kind": "tool", "target": m["role"], "action": m["fix"], "required": str(m["required"]).lower()})
    return {"steps": steps, "complete": not steps, "components": comps, "toolchain": tc,
            "note": "Installing this pack through Studio installs and enables its component extensions first (dependencies.extensions); this command reports what is still missing or unhealthy now."}


def status(ctx: Any, payload: Any = None) -> dict[str, Any]:
    plan = install_plan(ctx)
    return {"ready": plan["components"]["complete"] and plan["toolchain"]["ready"], "components": plan["components"], "toolchain": plan["toolchain"], "steps": plan["steps"]}
