"""Finding the ``dotnet`` host and reading what it prints: ``--list-sdks``, ``--list-runtimes``, ``--info``."""

from __future__ import annotations

import os
import re
import sys
from pathlib import Path
from typing import Any

from . import proc

DOTNET_ENV = {"DOTNET_CLI_TELEMETRY_OPTOUT": "1", "DOTNET_NOLOGO": "1", "DOTNET_SKIP_FIRST_TIME_EXPERIENCE": "1", "DOTNET_CLI_UI_LANGUAGE": "en", "DOTNET_ROLL_FORWARD": ""}
EXE = "dotnet.exe" if sys.platform == "win32" else "dotnet"


def default_locations() -> list[tuple[str, str]]:
    """(directory, label) of the places dotnet is normally installed."""
    out: list[tuple[str, str]] = []
    e = os.environ
    if sys.platform == "win32":
        for var in ("ProgramFiles", "ProgramW6432", "ProgramFiles(x86)"):
            if e.get(var):
                out.append((os.path.join(e[var], "dotnet"), f"%{var}%\\dotnet"))
        if e.get("LOCALAPPDATA"):
            out.append((os.path.join(e["LOCALAPPDATA"], "Microsoft", "dotnet"), "per-user install (dotnet-install default)"))
    elif sys.platform == "darwin":
        out += [("/usr/local/share/dotnet", "/usr/local/share/dotnet"), ("/opt/homebrew/share/dotnet", "homebrew")]
    else:
        out += [("/usr/share/dotnet", "/usr/share/dotnet"), ("/usr/lib/dotnet", "/usr/lib/dotnet"), ("/usr/local/share/dotnet", "/usr/local/share/dotnet")]
    out.append((os.path.join(os.path.expanduser("~"), ".dotnet"), "~/.dotnet (dotnet-install default)"))
    return out


def locate(*, configured: str = "", own_dir: str | None = None) -> list[dict[str, str]]:
    """Every dotnet host found, in priority order: the setting, PATH, DOTNET_ROOT, default locations, this
    extension's own install directory. Duplicates (same real path) are listed once."""
    seen: set[str] = set()
    found: list[dict[str, str]] = []

    def add(path: str | None, source: str) -> None:
        if not path or not os.path.isfile(path):
            return
        key = os.path.normcase(os.path.realpath(path))
        if key in seen:
            return
        seen.add(key)
        found.append({"path": os.path.abspath(path), "source": source})

    if configured:
        add(configured, "setting qaulium.sdk-manager.dotnetPath")
    add(proc.resolve("dotnet"), "PATH")
    if os.environ.get("DOTNET_ROOT"):
        add(os.path.join(os.environ["DOTNET_ROOT"], EXE), "DOTNET_ROOT")
    for d, label in default_locations():
        add(os.path.join(d, EXE), label)
    if own_dir:
        add(os.path.join(own_dir, EXE), "installed by Qaulium SDK Manager")
    return found


_SDK = re.compile(r"^(\S+)\s+\[(.+)\]\s*$")
_RT = re.compile(r"^(\S+)\s+(\S+)\s+\[(.+)\]\s*$")


def parse_sdks(text: str) -> list[dict[str, str]]:
    out = []
    for line in text.splitlines():
        m = _SDK.match(line.strip())
        if m and re.match(r"^\d+\.\d+\.\d+", m.group(1)):
            out.append({"version": m.group(1), "path": m.group(2), "installDir": os.path.dirname(m.group(2).rstrip("\\/"))})
    return out


def parse_runtimes(text: str) -> list[dict[str, str]]:
    out = []
    for line in text.splitlines():
        m = _RT.match(line.strip())
        if m and re.match(r"^\d+\.\d+\.\d+", m.group(2)):
            out.append({"name": m.group(1), "version": m.group(2), "path": m.group(3), "installDir": os.path.dirname(os.path.dirname(m.group(3).rstrip("\\/")))})
    return out


def parse_info(text: str) -> dict[str, Any]:
    """``dotnet --info`` as sections of key/value pairs plus the lists it contains."""
    sections: dict[str, Any] = {}
    cur: str | None = None
    for raw in text.splitlines():
        if not raw.strip():
            continue
        if not raw.startswith(" ") and raw.rstrip().endswith(":"):
            cur = raw.strip()[:-1]
            sections[cur] = {}
            continue
        if cur is None:
            continue
        line = raw.strip()
        m = re.match(r"^([A-Za-z][A-Za-z0-9 ._()-]*?):\s+(.*)$", line)
        sec = sections[cur]
        if cur in (".NET SDKs installed", ".NET runtimes installed"):
            sec.setdefault("lines", []).append(line)
        elif m and not line.startswith("http"):
            sec[m.group(1)] = m.group(2).strip()
        else:
            sec.setdefault("lines", []).append(line)
    info: dict[str, Any] = {"sections": sections}
    sdk = next((v for k, v in sections.items() if k.startswith(".NET") and "SDK" in k and "installed" not in k), None)
    if sdk:
        info["sdkVersion"] = sdk.get("Version")
        info["commit"] = sdk.get("Commit")
        info["workloadVersion"] = sdk.get("Workload version")
    env = sections.get("Runtime Environment", {})
    info["os"] = {"name": env.get("OS Name"), "version": env.get("OS Version"), "platform": env.get("OS Platform"), "rid": env.get("RID"), "basePath": env.get("Base Path")}
    host = sections.get("Host", {})
    info["host"] = {"version": host.get("Version"), "architecture": host.get("Architecture"), "commit": host.get("Commit")}
    gj = sections.get("global.json file", {})
    info["globalJson"] = (gj.get("lines") or [None])[0]
    info["sdks"] = parse_sdks("\n".join(sections.get(".NET SDKs installed", {}).get("lines", [])))
    info["runtimes"] = parse_runtimes("\n".join(sections.get(".NET runtimes installed", {}).get("lines", [])))
    return info


def run_dotnet(path: str, args: list[str], *, cwd: str | None = None, timeout: float = 60.0, root: str | None = None) -> dict[str, Any]:
    env = dict(DOTNET_ENV)
    if root:
        env["DOTNET_ROOT"] = root
    return proc.run([path] + args, cwd=cwd, timeout=timeout, env={k: v for k, v in env.items() if v != ""})


def inspect(path: str, source: str, *, cwd: str | None = None, with_info: bool = False) -> dict[str, Any]:
    """Run the list commands for one dotnet host and parse them. Failures are reported in the result."""
    out: dict[str, Any] = {"path": path, "source": source, "problems": []}
    for key, args, parser in (("sdks", ["--list-sdks"], parse_sdks), ("runtimes", ["--list-runtimes"], parse_runtimes)):
        try:
            r = run_dotnet(path, args, cwd=cwd)
        except proc.ToolError as exc:
            out[key] = []
            out["problems"].append(f"dotnet {' '.join(args)}: {exc}")
            continue
        if r["timedOut"] or r["exitCode"] != 0:
            out["problems"].append(f"dotnet {' '.join(args)} failed (exit {r['exitCode']}{', timed out' if r['timedOut'] else ''}): {r['stderr'].strip()[:300]}")
            out[key] = []
        else:
            out[key] = parser(r["stdout"])
    if with_info:
        try:
            r = run_dotnet(path, ["--info"], cwd=cwd, timeout=120)
            out["info"] = parse_info(r["stdout"]) if r["exitCode"] == 0 else None
            if r["exitCode"] != 0:
                out["problems"].append(f"dotnet --info failed (exit {r['exitCode']}): {r['stderr'].strip()[:300]}")
        except proc.ToolError as exc:
            out["info"] = None
            out["problems"].append(f"dotnet --info: {exc}")
    return out


def scan_install_dir(root: str) -> dict[str, Any]:
    """What is installed in a dotnet directory, read from the folders (no dotnet process): sdk/<ver> and
    shared/<name>/<ver>. Used for the extension's own directory and to tell what an install added."""
    p = Path(root)
    sdks = sorted(d.name for d in (p / "sdk").iterdir() if d.is_dir()) if (p / "sdk").is_dir() else []
    runtimes: list[dict[str, str]] = []
    if (p / "shared").is_dir():
        for name in sorted(d for d in (p / "shared").iterdir() if d.is_dir()):
            runtimes += [{"name": name.name, "version": v.name} for v in sorted(name.iterdir()) if v.is_dir()]
    return {"sdks": sdks, "runtimes": runtimes}
