"""Semantic versions (semver.org 2.0) and the ranges extensions use in ``engines`` and ``dependencies``.

Ranges: ``1.2.3`` (exactly), ``>=1.2 <2``, ``^1.2.3`` (same major; for 0.x the same minor), ``~1.2.3`` (same
minor), ``1.x`` / ``1.2.x`` / ``*`` (any version, pre-releases included), and alternatives joined with ``||``. A pre-release version satisfies a
range only when the range names a pre-release of the same major.minor.patch (as npm does), so a beta never
slips into a range written for releases by accident.
"""

from __future__ import annotations

import re
from functools import total_ordering

_V = re.compile(r"^v?(0|[1-9]\d*)\.(0|[1-9]\d*)\.(0|[1-9]\d*)(?:-([0-9A-Za-z.-]+))?(?:\+[0-9A-Za-z.-]+)?$")


class SemverError(ValueError):
    pass


@total_ordering
class Version:
    def __init__(self, text: str) -> None:
        m = _V.match(text.strip())
        if not m:
            raise SemverError(f"{text!r} is not a semantic version (X.Y.Z[-pre])")
        self.major, self.minor, self.patch = int(m[1]), int(m[2]), int(m[3])
        self.pre = tuple(int(p) if p.isdigit() else p for p in m[4].split(".")) if m[4] else ()
        self.text = text.strip()

    def core(self) -> tuple[int, int, int]:
        return (self.major, self.minor, self.patch)

    def _key(self) -> tuple:
        # A release sorts after its pre-releases; numeric identifiers sort before alphanumeric ones.
        pre = tuple((0, p, "") if isinstance(p, int) else (1, 0, p) for p in self.pre)
        return (self.core(), 0 if self.pre else 1, pre)

    def __eq__(self, other: object) -> bool:
        return isinstance(other, Version) and self._key() == other._key()

    def __lt__(self, other: Version) -> bool:
        return self._key() < other._key()

    def __hash__(self) -> int:
        return hash(self._key())

    def __repr__(self) -> str:
        return f"Version({self.text!r})"


def _partial(text: str) -> tuple[list[int | None], tuple]:
    t = text.strip().lstrip("v")
    pre: tuple = ()
    if "-" in t:
        t, p = t.split("-", 1)
        pre = tuple(int(x) if x.isdigit() else x for x in p.split("."))
    parts: list[int | None] = []
    for p in t.split("."):
        if p in ("x", "X", "*", ""):
            parts.append(None)
        elif p.isdigit():
            parts.append(int(p))
        else:
            raise SemverError(f"{text!r} is not a version or a range")
    while len(parts) < 3:
        parts.append(None)
    if len(parts) > 3:
        raise SemverError(f"{text!r} has too many parts")
    return parts, pre


def _floor(parts: list[int | None], pre: tuple) -> Version:
    v = Version("0.0.0")
    v.major, v.minor, v.patch = (p or 0 for p in parts)
    v.pre = pre
    v.text = ".".join(str(p or 0) for p in parts)
    return v


Comparator = tuple[str, Version]


def _expand(token: str) -> list[Comparator]:
    """One range token as comparators (``op``, version)."""
    for op in (">=", "<=", ">", "<", "="):
        if token.startswith(op):
            parts, pre = _partial(token[len(op):])
            if None not in parts:
                return [(op, _floor(parts, pre))]
            # A partial version: ">=1.2" is ">=1.2.0", "<1" is "<1.0.0", ">1.2" is ">=1.3.0", "<=1.2" is "<1.3.0".
            if op in (">=", "<"):
                return [(op, _floor(parts, ()))]
            if op == "=":
                return _expand(token[1:])
            i = parts.index(None)
            if i == 0:
                return [("<", _floor([0, 0, 0], ()))] if op == ">" else []
            bumped = [p or 0 for p in parts[:i]]
            bumped[-1] += 1
            bumped += [0] * (3 - len(bumped))
            return [(">=" if op == ">" else "<", _floor(bumped, ()))]
    if token.startswith("^"):
        parts, pre = _partial(token[1:])
        low = _floor(parts, pre)
        if parts[0]:
            high = [parts[0] + 1, 0, 0]
        elif parts[1]:
            high = [0, parts[1] + 1, 0]
        elif parts[2] is not None and parts[1] is not None:
            high = [0, 0, (parts[2] or 0) + 1]
        else:
            high = [1, 0, 0] if parts[1] is None else [0, (parts[1] or 0) + 1, 0]
        return [(">=", low), ("<", _floor(high, ()))]
    if token.startswith("~"):
        parts, pre = _partial(token[1:])
        low = _floor(parts, pre)
        high = [parts[0] or 0, (parts[1] or 0) + 1, 0] if parts[1] is not None else [(parts[0] or 0) + 1, 0, 0]
        return [(">=", low), ("<", _floor(high, ()))]
    if token in ("*", "x", "X", ""):
        return []
    parts, pre = _partial(token)
    if None not in parts:
        return [("=", _floor(parts, pre))]
    i = parts.index(None)
    if i == 0:
        return []
    high = [p or 0 for p in parts[:i]]
    high[-1] += 1
    high += [0] * (3 - len(high))
    return [(">=", _floor(parts, ())), ("<", _floor(high, ()))]


def _test(v: Version, comps: list[Comparator]) -> bool:
    if not comps:
        return True  # "*": any version, pre-releases included
    for op, w in comps:
        ok = {"=": v == w, ">=": v >= w, ">": v > w, "<": v < w, "<=": v <= w}[op]
        if not ok:
            return False
    if v.pre:
        # A pre-release only matches when a comparator names a pre-release of the same X.Y.Z.
        return any(w.pre and w.core() == v.core() for _, w in comps)
    return True


def satisfies(version: str | Version, range_: str) -> bool:
    v = version if isinstance(version, Version) else Version(version)
    for alt in range_.split("||"):
        comps: list[Comparator] = []
        for token in re.findall(r"(?:[<>]=?|=|\^|~)?\s*[^\s<>=^~]+|\*", alt.strip()):
            comps += _expand(token.replace(" ", ""))
        if _test(v, comps):
            return True
    return False


def valid_range(range_: str) -> bool:
    try:
        satisfies("0.0.0", range_)
        return True
    except SemverError:
        return False
