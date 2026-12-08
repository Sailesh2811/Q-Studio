"""Service commands of qaulium.sdk-manager. Each is ``function(ctx, payload)``."""

from __future__ import annotations

import os
from pathlib import Path
from typing import Any

from . import dotnet, installer, versions

PREFIX = "qaulium.sdk-manager."


def _p(payload: Any) -> dict[str, Any]:
    if payload is None:
        return {}
    if not isinstance(payload, dict):
        raise TypeError("the payload must be an object")
    return payload


def _own_dir(ctx: Any) -> str:
    return installer.install_dir_for(Path(ctx.data))


def _hosts(ctx: Any, p: dict[str, Any], *, with_info: bool = False) -> list[dict[str, Any]]:
    configured = str(ctx.setting(PREFIX + "dotnetPath", "") or "")
    cwd = p.get("workspace") if isinstance(p.get("workspace"), str) and os.path.isdir(p["workspace"]) else None
    found = dotnet.locate(configured=configured, own_dir=_own_dir(ctx))
    out = []
    for i, f in enumerate(found):
        info = dotnet.inspect(f["path"], f["source"], cwd=cwd, with_info=with_info and i == 0)
        info["ours"] = os.path.normcase(os.path.realpath(f["path"])).startswith(os.path.normcase(os.path.realpath(_own_dir(ctx))))
        out.append(info)
    if configured and not found:
        out.append({"path": configured, "source": "setting", "problems": [f"the dotnetPath setting {configured!r} is not a file"], "sdks": [], "runtimes": []})
    return out


def _all_installed(hosts: list[dict[str, Any]]) -> tuple[list[str], list[dict[str, str]]]:
    sdks = sorted({s["version"] for h in hosts for s in h.get("sdks", [])})
    rts: list[dict[str, str]] = []
    for h in hosts:
        for r in h.get("runtimes", []):
            if {"name": r["name"], "version": r["version"]} not in rts:
                rts.append({"name": r["name"], "version": r["version"]})
    return sdks, rts


def detect(ctx: Any, payload: Any = None) -> dict[str, Any]:
    """Find dotnet (setting, PATH, DOTNET_ROOT, default install locations, this extension's own directory) and
    parse ``--list-sdks``, ``--list-runtimes`` and ``--info`` for each."""
    p = _p(payload)
    hosts = _hosts(ctx, p, with_info=True)
    if not hosts:
        return {"found": False, "hosts": [], "reason": "dotnet was not found on PATH, in DOTNET_ROOT or in the default install locations",
                "fix": "Plan an install with plan-install (for example {\"channel\": \"8.0\"}) and run it with install (needs the network permission), or install .NET from https://dotnet.microsoft.com/download",
                "searched": [d for d, _ in dotnet.default_locations()]}
    sdks, rts = _all_installed(hosts)
    primary = hosts[0]
    return {"found": True, "primary": {"path": primary["path"], "source": primary["source"]}, "hosts": hosts, "sdks": sdks, "runtimes": rts,
            "problems": [x for h in hosts for x in h.get("problems", [])], "info": primary.get("info")}


def list_installed(ctx: Any, payload: Any = None) -> dict[str, Any]:
    """Every SDK and runtime, with where it lives and whether this extension installed it (and may remove it)."""
    p = _p(payload)
    hosts = _hosts(ctx, p)
    own = installer.read_records(Path(ctx.data)).get("owned", {"sdks": [], "runtimes": []})
    own_dir = os.path.normcase(os.path.realpath(_own_dir(ctx)))
    rows_sdk, rows_rt = [], []
    seen: set[tuple[str, str]] = set()
    for h in hosts:
        for s in h.get("sdks", []):
            k = ("sdk", os.path.normcase(os.path.join(s["path"], s["version"])))
            if k in seen:
                continue
            seen.add(k)
            ours = os.path.normcase(os.path.realpath(s["path"])).startswith(own_dir)
            rows_sdk.append({**s, "host": h["path"], "installedByThisExtension": ours and s["version"] in own["sdks"], "removable": ours and s["version"] in own["sdks"]})
        for r in h.get("runtimes", []):
            k = ("rt", os.path.normcase(os.path.join(r["path"], r["version"])))
            if k in seen:
                continue
            seen.add(k)
            ours = os.path.normcase(os.path.realpath(r["path"])).startswith(own_dir)
            mine = ours and {"name": r["name"], "version": r["version"]} in own["runtimes"]
            rows_rt.append({**r, "host": h["path"], "installedByThisExtension": mine, "removable": mine})
    rows_sdk.sort(key=lambda s: versions.parse(s["version"]) or versions.Ver(0, 0, 0), reverse=True)
    return {"sdks": rows_sdk, "runtimes": rows_rt, "ownInstallDir": _own_dir(ctx), "found": bool(hosts)}


def global_json(ctx: Any, payload: Any = None) -> dict[str, Any]:
    """Which SDK the workspace's global.json pins and whether an installed SDK satisfies it."""
    p = _p(payload)
    ws = p.get("workspace")
    if not isinstance(ws, str) or not os.path.isdir(ws):
        raise ValueError(f"workspace {ws!r} is not a folder")
    sdks, _ = _all_installed(_hosts(ctx, p))
    return installer.read_global_json(ws, sdks)


def check_target(ctx: Any, payload: Any = None) -> dict[str, Any]:
    """Whether the runtimes (and SDK) a target framework needs are installed, with the fix for what is not."""
    p = _p(payload)
    tfm = p.get("framework")
    if not isinstance(tfm, str):
        raise ValueError("pass 'framework', for example 'net8.0'")
    req = versions.target_requirements(tfm, aspnetcore=bool(p.get("aspnetcore")), desktop=bool(p.get("desktop")))
    if req.get("error"):
        return {"ok": False, **req}
    hosts = _hosts(ctx, p)
    sdks, rts = _all_installed(hosts)
    checks = [versions.runtime_satisfied(r, rts) for r in req["runtimes"]]
    sdk_ok = None
    if req["minSdkMajor"] is not None:
        sdk_ok = any((versions.parse(s) or versions.Ver(0, 0, 0)).major >= req["minSdkMajor"] for s in sdks)
    missing = [c for c in checks if not c["satisfied"]]
    fixes: list[dict[str, Any]] = []
    own = _own_dir(ctx)
    for c in missing:
        key = next(k for k, n in installer.RUNTIMES.items() if n == c["name"])
        major_minor = ".".join(next(r["version"] for r in req["runtimes"] if r["name"] == c["name"]).split(".")[:2])
        fixes.append({"missing": f"{c['name']} {c['required']}", "plan": installer.plan_install({"kind": "runtime", "runtime": key, "channel": major_minor}, install_dir=own)})
    if sdk_ok is False and req["minSdkMajor"] is not None:
        fixes.append({"missing": f".NET SDK {req['minSdkMajor']}.x (to build this target)", "plan": installer.plan_install({"kind": "sdk", "channel": f"{req['minSdkMajor']}.0"}, install_dir=own)})
    return {"ok": not missing and sdk_ok is not False, "framework": req["framework"], "kind": req["kind"], "runtimes": checks, "sdkForBuild": {"minMajor": req["minSdkMajor"], "satisfied": sdk_ok},
            "notes": req["notes"], "fixes": fixes, "dotnetFound": bool(hosts)}


def plan_install(ctx: Any, payload: Any = None) -> dict[str, Any]:
    """The exact official dotnet-install invocation for a request. Runs nothing, downloads nothing."""
    p = _p(payload)
    return installer.plan_install({k: v for k, v in p.items() if k != "platform"}, install_dir=_own_dir(ctx), platform=p.get("platform") if p.get("platform") in ("windows", "posix") else None)


def install(ctx: Any, payload: Any = None) -> dict[str, Any]:
    """Install an SDK or runtime into this extension's own directory. Needs the 'network' permission."""
    p = _p(payload)
    req = {k: v for k, v in p.items() if k != "platform"}
    return installer.install(ctx, req)


def uninstall(ctx: Any, payload: Any = None) -> dict[str, Any]:
    return installer.uninstall(ctx, _p(payload))


def use_sdk(ctx: Any, payload: Any = None) -> dict[str, Any]:
    """Write (or update) global.json in the workspace so it pins the given SDK. Needs project.files.write."""
    p = _p(payload)
    sdks, _ = _all_installed(_hosts(ctx, p))
    return installer.write_global_json(ctx, str(p.get("workspace", "")), str(p.get("version", "")), p.get("rollForward"), p.get("allowPrerelease"), sdks)


def path_instructions(ctx: Any, payload: Any = None) -> dict[str, Any]:
    p = _p(payload)
    return installer.path_instructions(_own_dir(ctx), p.get("platform") if p.get("platform") in ("windows", "posix") else None)

