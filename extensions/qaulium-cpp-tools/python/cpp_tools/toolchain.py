"""Toolchain detection: which compilers and helpers exist, their versions, targets and include paths."""

from __future__ import annotations

import os
import re
import sys
from concurrent.futures import ThreadPoolExecutor
from typing import Any

from . import proc
from .config import Settings

TOOLS = ("gcc", "g++", "clang", "clang++", "cl", "make", "mingw32-make", "cmake", "gdb", "lldb", "clangd", "clang-format", "ctags")

FIXES_WINDOWS = {
    "gcc": "Install a GCC for Windows (MSYS2 `pacman -S mingw-w64-ucrt-x86_64-gcc`, or WinLibs/TDM-GCC) and add its bin folder to PATH",
    "g++": "Install g++ with the same package as gcc (MSYS2 mingw-w64 gcc includes it) and add its bin folder to PATH",
    "clang": "Install LLVM (`winget install -e --id LLVM.LLVM`) and add its bin folder to PATH",
    "clang++": "Install LLVM (`winget install -e --id LLVM.LLVM`) and add its bin folder to PATH",
    "cl": "Install Visual Studio Build Tools with the 'Desktop development with C++' workload, then use a Developer Command Prompt or set the compiler path setting to cl.exe",
    "make": "Install GNU make (MSYS2 `pacman -S make`) or use mingw32-make from your MinGW install",
    "mingw32-make": "Part of MinGW-w64/TDM-GCC; add its bin folder to PATH",
    "cmake": "Install CMake (`winget install -e --id Kitware.CMake`)",
    "gdb": "Install gdb (MSYS2 `pacman -S mingw-w64-ucrt-x86_64-gdb`, or TDM-GCC's gdb)",
    "lldb": "Install LLVM (`winget install -e --id LLVM.LLVM`); lldb ships with it",
    "clangd": "Install LLVM (`winget install -e --id LLVM.LLVM`); clangd ships with it",
    "clang-format": "Install LLVM (`winget install -e --id LLVM.LLVM`); clang-format ships with it",
    "ctags": "Install Universal Ctags (`winget install -e --id UniversalCtags.Ctags`)",
}
FIXES_POSIX = {
    "gcc": "Install gcc: `sudo apt install build-essential` (Debian/Ubuntu), `sudo dnf install gcc` (Fedora) or `xcode-select --install` (macOS)",
    "g++": "Install g++: `sudo apt install build-essential` or `sudo dnf install gcc-c++`",
    "clang": "Install clang: `sudo apt install clang`, `sudo dnf install clang` or `xcode-select --install`",
    "clang++": "Install clang: `sudo apt install clang`, `sudo dnf install clang` or `xcode-select --install`",
    "cl": "cl.exe (MSVC) is Windows only; use gcc or clang on this system",
    "make": "Install make: `sudo apt install make` or `xcode-select --install`",
    "mingw32-make": "mingw32-make is Windows only; use make",
    "cmake": "Install cmake: `sudo apt install cmake` or `brew install cmake`",
    "gdb": "Install gdb: `sudo apt install gdb` (on macOS use lldb)",
    "lldb": "Install lldb: `sudo apt install lldb` or `xcode-select --install`",
    "clangd": "Install clangd: `sudo apt install clangd` or `brew install llvm`",
    "clang-format": "Install clang-format: `sudo apt install clang-format` or `brew install clang-format`",
    "ctags": "Install Universal Ctags: `sudo apt install universal-ctags` or `brew install universal-ctags`",
}


def fix_for(tool: str) -> str:
    return (FIXES_WINDOWS if sys.platform == "win32" else FIXES_POSIX).get(tool, f"Install {tool} and put it on PATH")


def _vswhere_cl() -> tuple[str | None, str | None]:
    """The newest MSVC ``cl.exe`` found through vswhere (Windows). Returns (path, note)."""
    if sys.platform != "win32":
        return None, None
    base = os.environ.get("ProgramFiles(x86)") or os.environ.get("ProgramFiles") or ""
    vswhere = os.path.join(base, "Microsoft Visual Studio", "Installer", "vswhere.exe")
    if not os.path.isfile(vswhere):
        return None, "vswhere.exe is not installed, so Visual Studio could not be located"
    try:
        r = proc.run([vswhere, "-latest", "-products", "*", "-requires", "Microsoft.VisualStudio.Component.VC.Tools.x86.x64", "-property", "installationPath"], timeout=15)
    except proc.ToolError as exc:
        return None, str(exc)
    root = r["stdout"].strip().splitlines()[0].strip() if r["stdout"].strip() else ""
    if not root:
        return None, "vswhere found no Visual Studio with the C++ x64 tools"
    msvc = os.path.join(root, "VC", "Tools", "MSVC")
    try:
        versions = sorted(os.listdir(msvc), reverse=True)
    except OSError as exc:
        return None, f"cannot read {msvc}: {exc}"
    for v in versions:
        cand = os.path.join(msvc, v, "bin", "Hostx64", "x64", "cl.exe")
        if os.path.isfile(cand):
            return cand, None
    return None, f"no cl.exe under {msvc}"


def _first_line(text: str) -> str:
    for line in text.splitlines():
        if line.strip():
            return line.strip()
    return ""


_VERSION = re.compile(r"(\d+\.\d+(?:\.\d+)?(?:[-.][0-9A-Za-z]+)*)")


def probe(name: str, path: str) -> dict[str, Any]:
    info: dict[str, Any] = {"name": name, "found": True, "path": path}
    try:
        if name == "cl":
            r = proc.run([path], timeout=15)  # cl prints its banner on stderr when given nothing
            info["version"] = _first_line(r["stderr"] or r["stdout"])
            m = re.search(r"Version (\d+\.\d+\.\d+)", info["version"])
            info["versionNumber"] = m.group(1) if m else None
            m2 = re.search(r"\bfor (x64|x86|ARM64|ARM)\b", info["version"])
            info["triple"] = m2.group(1) if m2 else None
            return info
        r = proc.run([path, "--version"], timeout=15)
        if r["timedOut"]:
            info["error"] = "--version timed out"
            return info
        text = r["stdout"] or r["stderr"]
        info["version"] = _first_line(text)
        m = _VERSION.search(info["version"])
        info["versionNumber"] = m.group(1) if m else None
        if r["exitCode"] != 0:
            info["error"] = f"--version exited with {r['exitCode']}: {_first_line(r['stderr'])}"
        if name in ("gcc", "g++", "clang", "clang++"):
            t = proc.run([path, "-dumpmachine"], timeout=15)
            info["triple"] = _first_line(t["stdout"]) or None
    except proc.ToolError as exc:
        info.update(found=False, error=str(exc))
    return info


def detect(settings: Settings | None = None) -> dict[str, Any]:
    """Every tool in TOOLS (and the configured compiler), with version, path and target. Missing tools come
    back with ``found: false`` and the fix."""
    found: dict[str, str | None] = {t: proc.resolve(t) for t in TOOLS}
    notes: list[str] = []
    if found["cl"] is None:
        cl, note = _vswhere_cl()
        found["cl"] = cl
        if note and sys.platform == "win32":
            notes.append(note)
    with ThreadPoolExecutor(max_workers=6) as pool:
        futures = {t: pool.submit(probe, t, p) for t, p in found.items() if p}
        tools: dict[str, Any] = {}
        for t in TOOLS:
            if t in futures:
                tools[t] = futures[t].result()
            else:
                tools[t] = {"name": t, "found": False, "path": None, "fix": fix_for(t)}
    configured = None
    if settings is not None and settings.compiler:
        p = proc.resolve(settings.compiler)
        configured = probe(os.path.basename(settings.compiler), p) if p else {"name": settings.compiler, "found": False, "path": None, "error": f"the compiler setting {settings.compiler!r} is not an executable file or a name on PATH"}
    c = pick_compiler(tools, "c", settings)
    cpp = pick_compiler(tools, "cpp", settings)
    return {
        "platform": sys.platform,
        "tools": tools,
        "configuredCompiler": configured,
        "preferred": {"c": c["path"] if c else None, "cpp": cpp["path"] if cpp else None},
        "missing": [{"tool": t, "fix": tools[t]["fix"]} for t in TOOLS if not tools[t]["found"] and t in ("gcc", "g++", "clang", "clang++", "cl", "cmake", "gdb", "make")],
        "canCompileC": c is not None,
        "canCompileCpp": cpp is not None,
        "notes": notes,
    }


def pick_compiler(tools: dict[str, Any], language: str, settings: Settings | None) -> dict[str, Any] | None:
    if settings is not None and settings.compiler:
        p = proc.resolve(settings.compiler)
        return {"name": os.path.basename(settings.compiler), "path": p} if p else None
    order = ("gcc", "clang", "cl") if language == "c" else ("g++", "clang++", "cl")
    for n in order:
        if tools.get(n, {}).get("found"):
            return tools[n]
    return None


def find_compiler(language: str, settings: Settings) -> dict[str, Any]:
    """The compiler to use for ``language``: the configured one, else the first on PATH. Cheap (no probing)."""
    if settings.compiler:
        p = proc.resolve(settings.compiler)
        if p is None:
            raise proc.ToolError("compiler-missing", f"the compiler setting {settings.compiler!r} is not an executable file or a name on PATH. Fix: set qaulium.cpp-tools.compiler to a full path such as C:\\msys64\\ucrt64\\bin\\g++.exe, or clear it to search PATH")
        return {"path": p, "name": os.path.basename(p), "family": family(p)}
    order = ("gcc", "clang") if language == "c" else ("g++", "clang++")
    for n in order:
        p = proc.resolve(n)
        if p:
            return {"path": p, "name": n, "family": family(p)}
    raise proc.ToolError("compiler-missing", f"no {'C' if language == 'c' else 'C++'} compiler found on PATH (looked for {', '.join(order)}). Fix: {fix_for(order[0])}; or set qaulium.cpp-tools.compiler to its full path")


def family(path: str) -> str:
    n = os.path.basename(path).lower()
    if n.startswith("cl.") or n == "cl":
        return "msvc"
    if "clang" in n:
        return "clang"
    return "gcc"


_cache: dict[tuple[str, str], list[str]] = {}


def system_include_paths(compiler: str, language: str) -> list[str]:
    """The compiler's default include search paths, from ``<cc> -E -x c++ -v -`` (gcc and clang)."""
    key = (compiler, language)
    if key in _cache:
        return list(_cache[key])
    if family(compiler) == "msvc":
        paths = [p for p in os.environ.get("INCLUDE", "").split(os.pathsep) if p]
        _cache[key] = paths
        return list(paths)
    r = proc.run([compiler, "-E", "-x", "c" if language == "c" else "c++", "-v", "-"], input_text="", timeout=15)
    paths = parse_include_search(r["stderr"])
    _cache[key] = paths
    return list(paths)


def parse_include_search(text: str) -> list[str]:
    out: list[str] = []
    on = False
    for line in text.splitlines():
        if line.startswith("#include <...> search starts here"):
            on = True
            continue
        if line.startswith("End of search list"):
            break
        if on and line.startswith(" "):
            p = re.sub(r" \(framework directory\)$", "", line.strip())
            if p:
                out.append(os.path.normpath(p))
    return out
