"""Versions, global.json roll-forward and target-framework runtime rules for .NET.

The roll-forward rules follow the documented behaviour of ``global.json`` (``sdk.rollForward``): see
https://learn.microsoft.com/dotnet/core/tools/global-json . An SDK version is ``major.minor.patch`` where the
patch number encodes the feature band (``patch // 100``) and the patch level (``patch % 100``)."""

from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Any

_VER = re.compile(r"^(\d+)\.(\d+)\.(\d+)(?:-([0-9A-Za-z.-]+))?(?:\+[0-9A-Za-z.-]+)?$")
ROLL_FORWARD = ("patch", "feature", "minor", "major", "latestPatch", "latestFeature", "latestMinor", "latestMajor", "disable")


@dataclass(frozen=True, order=False)
class Ver:
    major: int
    minor: int
    patch: int
    pre: str = ""

    @property
    def band(self) -> int:
        return self.patch // 100

    @property
    def level(self) -> int:
        return self.patch % 100

    def key(self) -> tuple:
        # a release sorts above its own prereleases
        pre = tuple((0, int(p), "") if p.isdigit() else (1, 0, p) for p in self.pre.split(".")) if self.pre else ((9, 0, ""),)
        return (self.major, self.minor, self.patch, pre)

    def __lt__(self, o: Ver) -> bool:
        return self.key() < o.key()

    def __str__(self) -> str:
        return f"{self.major}.{self.minor}.{self.patch}" + (f"-{self.pre}" if self.pre else "")


def parse(text: str) -> Ver | None:
    m = _VER.match(text.strip()) if isinstance(text, str) else None
    return Ver(int(m.group(1)), int(m.group(2)), int(m.group(3)), m.group(4) or "") if m else None


def is_valid(text: str) -> bool:
    return parse(text) is not None


def resolve_sdk(requested: str, installed: list[str], roll_forward: str | None = None, allow_prerelease: bool | None = None) -> dict[str, Any]:
    """Which installed SDK ``global.json`` would select. ``roll_forward`` None means the documented default,
    ``latestPatch``. Returns ``{"satisfied", "selected", "candidates", "reason"}``."""
    want = parse(requested)
    if want is None:
        return {"satisfied": False, "selected": None, "candidates": [], "reason": f"{requested!r} is not a valid SDK version (major.minor.patch)"}
    rf = roll_forward or "latestPatch"
    if rf not in ROLL_FORWARD:
        return {"satisfied": False, "selected": None, "candidates": [], "reason": f"rollForward {rf!r} is not one of {', '.join(ROLL_FORWARD)}"}
    prerelease_ok = True if allow_prerelease is None else bool(allow_prerelease)
    have = [v for v in (parse(i) for i in installed) if v is not None and (prerelease_ok or not v.pre)]
    exact = [v for v in have if (v.major, v.minor, v.patch, v.pre) == (want.major, want.minor, want.patch, want.pre)]

    def done(pool: list[Ver], pick_latest: bool, why: str) -> dict[str, Any]:
        if not pool:
            return {"satisfied": False, "selected": None, "candidates": [], "reason": why}
        chosen = max(pool) if pick_latest else (exact[0] if exact else _lowest_group_latest(pool))
        return {"satisfied": True, "selected": str(chosen), "candidates": [str(v) for v in sorted(pool)], "reason": f"rollForward {rf} selects {chosen}"}

    if rf == "disable":
        return done(exact, False, f"rollForward is disable and SDK {requested} is not installed")
    same_band = [v for v in have if (v.major, v.minor, v.band) == (want.major, want.minor, want.band) and v.key() >= want.key()]
    same_minor = [v for v in have if (v.major, v.minor) == (want.major, want.minor) and v.key() >= want.key()]
    same_major = [v for v in have if v.major == want.major and v.key() >= want.key()]
    anything = [v for v in have if v.key() >= want.key()]
    if rf in ("patch", "latestPatch"):
        return done(same_band, rf == "latestPatch", f"no installed SDK in {want.major}.{want.minor}.{want.band}xx at or above {requested}")
    if rf in ("feature", "latestFeature"):
        return done(same_minor, rf == "latestFeature", f"no installed SDK {want.major}.{want.minor}.x at or above {requested}")
    if rf in ("minor", "latestMinor"):
        return done(same_major, rf == "latestMinor", f"no installed SDK {want.major}.x at or above {requested}")
    return done(anything, rf == "latestMajor", f"no installed SDK at or above {requested}")


def _lowest_group_latest(pool: list[Ver]) -> Ver:
    """Roll forward to the next higher (minor, feature band) and use its latest patch level."""
    low = min(pool, key=lambda v: (v.major, v.minor, v.band))
    group = [v for v in pool if (v.major, v.minor, v.band) == (low.major, low.minor, low.band)]
    return max(group)


# ---------------------------------------------------------------------------------------------- target frameworks

_TFM_NET = re.compile(r"^net(\d+)\.(\d+)(?:-([a-z]+)[\d.]*)?$")
_TFM_CORE = re.compile(r"^netcoreapp(\d+)\.(\d+)$")
_TFM_STD = re.compile(r"^netstandard(\d+)\.(\d+)$")
_TFM_FW = re.compile(r"^net(4\d{1,2})$")
RUNTIME_NAMES = {"dotnet": "Microsoft.NETCore.App", "aspnetcore": "Microsoft.AspNetCore.App", "windowsdesktop": "Microsoft.WindowsDesktop.App"}


def target_requirements(tfm: str, *, aspnetcore: bool = False, desktop: bool = False) -> dict[str, Any]:
    """The runtime(s) and minimum SDK a target framework moniker needs."""
    t = (tfm or "").strip().lower()
    m = _TFM_NET.match(t)
    if m and int(m.group(1)) >= 5:
        major, minor, platform = int(m.group(1)), int(m.group(2)), m.group(3)
    else:
        m = _TFM_CORE.match(t)
        major, minor, platform = (int(m.group(1)), int(m.group(2)), None) if m else (None, None, None)
    if major is not None:
        runtimes = [{"name": RUNTIME_NAMES["dotnet"], "version": f"{major}.{minor}.0"}]
        if aspnetcore:
            runtimes.append({"name": RUNTIME_NAMES["aspnetcore"], "version": f"{major}.{minor}.0"})
        notes = []
        if platform == "windows" or desktop:
            if desktop:
                runtimes.append({"name": RUNTIME_NAMES["windowsdesktop"], "version": f"{major}.{minor}.0"})
            else:
                notes.append(f"{t} may also need Microsoft.WindowsDesktop.App (Windows Forms or WPF); pass desktop=true to check it")
        elif platform:
            notes.append(f"the {platform} platform part needs a .NET workload (`dotnet workload install`), which this extension does not manage")
        return {"framework": t, "kind": "dotnet", "runtimes": runtimes, "minSdkMajor": major, "notes": notes}
    m = _TFM_STD.match(t)
    if m:
        return {"framework": t, "kind": "netstandard", "runtimes": [], "minSdkMajor": 2 if int(m.group(1)) == 2 else 1,
                "notes": ["netstandard is an API set, not a runtime: the app that uses the library chooses the runtime"]}
    if _TFM_FW.match(t):
        return {"framework": t, "kind": "dotnet-framework", "runtimes": [], "minSdkMajor": None,
                "notes": [".NET Framework ships with Windows or is installed separately; it is not managed by the dotnet command or this extension"]}
    return {"framework": t, "kind": "unknown", "runtimes": [], "minSdkMajor": None, "error": f"{tfm!r} is not a target framework moniker this extension understands (examples: net8.0, net6.0, netcoreapp3.1, netstandard2.0, net48)"}


def runtime_satisfied(requirement: dict[str, str], installed: list[dict[str, str]]) -> dict[str, Any]:
    """Default runtime roll-forward (Minor): same major version, at or above the requested version."""
    want = parse(requirement["version"])
    assert want is not None
    same = [i for i in installed if i["name"] == requirement["name"]]
    vers = [(parse(i["version"]), i["version"]) for i in same]
    ok = [(v, s) for v, s in vers if v is not None and v.major == want.major and v.key() >= want.key() and not v.pre]
    return {"name": requirement["name"], "required": f"{requirement['version']} or a newer {want.major}.x", "satisfied": bool(ok),
            "best": max(ok)[1] if ok else None, "installedVersions": sorted(s for _, s in vers), }
