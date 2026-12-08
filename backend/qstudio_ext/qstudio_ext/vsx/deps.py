"""Dependency resolution for extensions.

``extensionDependencies`` are hard (the dependency must be installed and enabled first); ``extensionPack``
members are installed together with the pack but are not dependencies (removing the pack leaves them).
``resolve_plan`` works over a ``fetch(id, version=None) -> Candidate`` callable (Open VSX in production) and
the installed state; it returns the order to install in (dependencies first).
"""

from __future__ import annotations

from collections.abc import Callable, Iterable
from dataclasses import dataclass, field
from typing import Any

from qstudio_ext.semver import SemverError, Version

from .manifest import DEFAULT_HOST_VERSION, engine_satisfied


class DependencyError(Exception):
    code = "dependency_error"

    def __init__(self, message: str, **extra: Any) -> None:
        super().__init__(message)
        self.message = message
        self.extra = extra


class DependencyMissing(DependencyError):
    code = "dependency_missing"


class DependencyCycle(DependencyError):
    code = "dependency_cycle"


class DependencyConflict(DependencyError):
    code = "dependency_conflict"


class HasDependents(DependencyError):
    code = "dependents"


@dataclass
class Candidate:
    id: str
    version: str
    engines_vscode: str = "*"
    extension_dependencies: list[str] = field(default_factory=list)
    extension_pack: list[str] = field(default_factory=list)
    # older versions to fall back to when the newest fails the engine check: [(version, engines)]
    alternatives: list[tuple[str, str]] = field(default_factory=list)


@dataclass
class PlanItem:
    id: str
    version: str | None
    action: str  # install | present | enable
    required_by: list[str] = field(default_factory=list)
    kind: str = "root"  # root | dependency | pack


@dataclass
class Plan:
    items: list[PlanItem]

    @property
    def to_install(self) -> list[PlanItem]:
        return [i for i in self.items if i.action == "install"]

    def ids(self) -> list[str]:
        return [i.id for i in self.items]


Fetch = Callable[..., Candidate]


def resolve_plan(roots: Iterable[tuple[str, str | None]], installed: dict[str, dict[str, Any]], fetch: Fetch,
                 host_version: str = DEFAULT_HOST_VERSION) -> Plan:
    """Order the installs needed for ``roots`` ((id, version|None)); raise Missing/Cycle/Conflict."""
    from .openvsx import NotFound  # local: keeps deps.py importable without httpx users caring

    want: dict[str, str | None] = {}
    for rid, ver in roots:
        rid = rid.lower()
        if rid in want and want[rid] != ver:
            raise DependencyConflict(f"{rid} is requested at two versions ({want[rid]} and {ver})", id=rid)
        want[rid] = ver
    items: dict[str, PlanItem] = {}
    order: list[str] = []
    cand_cache: dict[str, Candidate] = {}

    def candidate(eid: str, version: str | None, by: str | None) -> Candidate:
        key = f"{eid}@{version or ''}"
        if key not in cand_cache:
            try:
                cand_cache[key] = fetch(eid, version)
            except NotFound as exc:
                raise DependencyMissing(
                    f"{eid} is not available" + (f" (required by {by})" if by else ""), id=eid, required_by=by) from exc
        return cand_cache[key]

    def pick_version(c: Candidate, pinned: str | None) -> str:
        if pinned:
            if not engine_satisfied(c.engines_vscode, host_version):
                raise DependencyConflict(f"{c.id}@{pinned} needs VS Code {c.engines_vscode}", id=c.id)
            return pinned
        if engine_satisfied(c.engines_vscode, host_version):
            return c.version
        for v, eng in c.alternatives:
            if engine_satisfied(eng, host_version):
                return v
        raise DependencyConflict(f"no version of {c.id} works with VS Code {host_version} (latest needs {c.engines_vscode})",
                                 id=c.id)

    def visit(eid: str, version: str | None, by: str | None, kind: str, path: tuple[str, ...]) -> None:
        eid = eid.lower()
        if eid in path:
            raise DependencyCycle("dependency cycle: " + " -> ".join((*path, eid)), cycle=[*path, eid])
        if eid in items:
            if by and by not in items[eid].required_by:
                items[eid].required_by.append(by)
            if version and items[eid].version and items[eid].version != version:
                raise DependencyConflict(f"{eid} needed at {version} and {items[eid].version}", id=eid)
            return
        cur = installed.get(eid)
        c: Candidate | None
        if cur is not None and (version is None or cur.get("version") == version):
            # Present already: still walk its recorded requirements for cycle checks and enabling.
            action = "present" if cur.get("enabled", True) else "enable"
            deps = list(cur.get("requires", []))
            pack: list[str] = []
            c = None
            chosen = cur.get("version")
        else:
            c = candidate(eid, version, by)
            chosen = pick_version(c, version)
            if chosen != c.version:
                c = candidate(eid, chosen, by)
            action = "install"
            deps, pack = list(c.extension_dependencies), list(c.extension_pack)
        for d in deps:
            visit(d, None, eid, "dependency", (*path, eid))
        for m in pack:
            visit(m, None, eid, "pack", (*path, eid))
        items[eid] = PlanItem(eid, chosen, action, [by] if by else [], kind if by else "root")
        order.append(eid)

    for rid, ver in want.items():
        visit(rid, ver, None, "root", ())
    return Plan([items[i] for i in order])


# ---------------------------------------------------------------- dependents (installed state)

def dependents_of(ext_id: str, state: dict[str, dict[str, Any]], *, only_enabled: bool = False) -> list[str]:
    """Installed extensions that (transitively) depend on ``ext_id`` through ``extensionDependencies``."""
    target = ext_id.lower()
    out: list[str] = []
    frontier = [target]
    seen = {target}
    while frontier:
        cur = frontier.pop()
        for eid, e in state.items():
            if eid in seen:
                continue
            if cur in [r.lower() for r in e.get("requires", [])] and (e.get("enabled", True) or not only_enabled):
                seen.add(eid)
                out.append(eid)
                frontier.append(eid)
    return sorted(out)


def direct_dependents(ext_id: str, state: dict[str, dict[str, Any]]) -> list[str]:
    t = ext_id.lower()
    return sorted(eid for eid, e in state.items() if t in [r.lower() for r in e.get("requires", [])])


def disable_cascade(ext_id: str, state: dict[str, dict[str, Any]], force: bool) -> list[str]:
    """Extensions to disable together with ``ext_id`` (enabled dependents); raise HasDependents unless ``force``."""
    deps = dependents_of(ext_id, state, only_enabled=True)
    if deps and not force:
        raise HasDependents(f"{ext_id} is required by {', '.join(deps)}", dependents=deps)
    return deps


def uninstall_check(ext_id: str, state: dict[str, dict[str, Any]], force: bool) -> list[str]:
    deps = dependents_of(ext_id, state)
    if deps and not force:
        raise HasDependents(f"{ext_id} is required by {', '.join(deps)}", dependents=deps)
    return deps


def enable_closure(ext_id: str, state: dict[str, dict[str, Any]]) -> list[str]:
    """Ids to enable (dependencies first, then ``ext_id``); raise DependencyMissing for one not installed."""
    out: list[str] = []

    def walk(eid: str, path: tuple[str, ...]) -> None:
        if eid in path:
            raise DependencyCycle("dependency cycle: " + " -> ".join((*path, eid)), cycle=[*path, eid])
        e = state.get(eid)
        if e is None:
            raise DependencyMissing(f"{eid} is required but not installed", id=eid, required_by=path[-1] if path else None)
        for d in e.get("requires", []):
            walk(d.lower(), (*path, eid))
        if eid not in out:
            out.append(eid)

    walk(ext_id.lower(), ())
    return [i for i in out if not state[i].get("enabled", True)]


def newest(versions: Iterable[str]) -> str | None:
    best: Version | None = None
    for v in versions:
        try:
            ver = Version(v)
        except SemverError:
            continue
        if ver.pre:
            continue
        if best is None or ver > best:
            best = ver
    return best.text if best else None
