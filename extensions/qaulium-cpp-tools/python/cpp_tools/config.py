"""The extension's settings, read and checked once per call. A bad value is reported, never ignored."""

from __future__ import annotations

import os
import re
from dataclasses import dataclass, field
from typing import Any

PREFIX = "qaulium.cpp-tools."
_STD = re.compile(r"^[A-Za-z0-9+:._-]{1,24}$")
_DEFINE = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*(=.*)?$", re.S)
WARNING_FLAGS = {"none": ["-w"], "default": [], "all": ["-Wall"], "extra": ["-Wall", "-Wextra"]}


@dataclass
class Settings:
    compiler: str = ""
    c_standard: str = "c11"
    cpp_standard: str = "c++17"
    include_paths: list[str] = field(default_factory=list)
    defines: list[str] = field(default_factory=list)
    warnings: str = "all"
    clang_format_style: str = "file"
    lint_timeout: float = 10.0
    problems: list[str] = field(default_factory=list)

    def standard_for(self, language: str) -> str:
        return self.c_standard if language == "c" else self.cpp_standard


def _split(value: Any) -> list[str]:
    if not isinstance(value, str):
        return []
    return [p.strip() for chunk in value.splitlines() for p in chunk.split(";") if p.strip()]


def load(ctx: Any, payload: dict[str, Any] | None = None) -> Settings:
    """Settings from ``ctx.setting``; a payload may override them for one call (keys: compiler, standard,
    includePaths (list), defines (list))."""
    payload = payload if isinstance(payload, dict) else {}
    s = Settings()

    def get(k: str, d: Any) -> Any:
        return ctx.setting(PREFIX + k, d) if ctx is not None else d

    s.compiler = str(get("compiler", "") or "")
    s.c_standard = str(get("cStandard", s.c_standard) or s.c_standard)
    s.cpp_standard = str(get("cppStandard", s.cpp_standard) or s.cpp_standard)
    s.include_paths = _split(get("includePaths", ""))
    s.defines = _split(get("defines", ""))
    s.warnings = str(get("warnings", "all") or "all")
    s.clang_format_style = str(get("clangFormatStyle", "file") or "file")
    try:
        s.lint_timeout = float(get("lintTimeoutSeconds", 10) or 10)
    except (TypeError, ValueError):
        s.problems.append("qaulium.cpp-tools.lintTimeoutSeconds is not a number; using 10")
    if isinstance(payload.get("compiler"), str):
        s.compiler = payload["compiler"]
    if isinstance(payload.get("includePaths"), list):
        s.include_paths = [p for p in payload["includePaths"] if isinstance(p, str) and p]
    if isinstance(payload.get("defines"), list):
        s.defines = [p for p in payload["defines"] if isinstance(p, str) and p]
    if isinstance(payload.get("standard"), str):
        s.c_standard = s.cpp_standard = payload["standard"]
    s.lint_timeout = min(max(s.lint_timeout, 1.0), 60.0)
    for name in ("c_standard", "cpp_standard"):
        if not _STD.match(getattr(s, name)):
            s.problems.append(f"the standard {getattr(s, name)!r} is not a plain name like c++17; using the default")
            setattr(s, name, "c11" if name == "c_standard" else "c++17")
    if s.warnings not in WARNING_FLAGS:
        s.problems.append(f"qaulium.cpp-tools.warnings {s.warnings!r} is not one of {', '.join(WARNING_FLAGS)}; using all")
        s.warnings = "all"
    good = []
    for d in s.defines:
        if _DEFINE.match(d):
            good.append(d)
        else:
            s.problems.append(f"define {d!r} ignored: it must be NAME or NAME=value")
    s.defines = good
    s.include_paths = [os.path.expanduser(p) for p in s.include_paths]
    return s


def compile_flags(s: Settings, language: str, *, extra_include: list[str] | None = None, quote_dir: str | None = None) -> list[str]:
    """Compiler options from the settings. Every value is one argv element (``-I<path>``): there is no
    shell and no splitting, so a path or define with spaces, quotes or ``;`` stays one argument."""
    flags = [f"-std={s.standard_for(language)}"] + WARNING_FLAGS[s.warnings]
    for p in s.include_paths + (extra_include or []):
        flags.append("-I" + p)
    if quote_dir:
        flags += ["-iquote", quote_dir]
    for d in s.defines:
        flags.append("-D" + d)
    return flags
