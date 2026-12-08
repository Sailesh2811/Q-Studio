"""Diagnostics: run the real compiler with ``-fsyntax-only`` over the editor text and turn its output into the
linter protocol ``{"diagnostics": [{line, column, endLine?, endColumn?, severity, message}]}``.

GCC (9 and newer) is asked for ``-fdiagnostics-format=json`` (ranges included); anything else, or a GCC that
does not understand it, is parsed from the text format (``file:line:col: severity: message``). MSVC ``cl``
output (``file(line,col): error C2143: ...``) is parsed too. The text is written to a temporary file; the
compiler is started without a shell with a timeout and a cap on the output it may produce."""

from __future__ import annotations

import json
import os
import re
import shutil
import tempfile
from typing import Any

from . import proc, toolchain
from .config import Settings, compile_flags

MAX_DIAGNOSTICS = 500
MAX_TEXT_BYTES = 4 * 1024 * 1024

_GCC_TEXT = re.compile(r"^(?P<file>.+?):(?P<line>\d+):(?:(?P<col>\d+):)?\s*(?P<sev>fatal error|error|warning|note):\s*(?P<msg>.*)$")
_MSVC = re.compile(r"^(?P<file>.+?)\((?P<line>\d+)(?:,(?P<col>\d+))?\)\s*:\s*(?P<sev>fatal error|error|warning|note)\s+(?P<code>[A-Z]+\d+)\s*:\s*(?P<msg>.*)$")
_SEVERITY = {"fatal error": "error", "error": "error", "warning": "warning", "note": "info", "remark": "info", "ice": "error", "sorry": "error"}


def _norm(p: str) -> str:
    return os.path.normcase(os.path.normpath(p))


def _fix_file(name: str) -> str:
    """GCC 10 on Windows writes every backslash of a path as the JSON escape for a newline, so
    a path arrives as ``C:<LF>x<LF>y.c``. A path never contains a real newline: restore the backslashes."""
    return name.replace(chr(10), chr(92)) if os.sep == chr(92) else name


def parse_gcc_json(text: str) -> list[dict[str, Any]] | None:
    """The JSON array GCC prints on stderr (other lines such as 'compilation terminated.' may follow)."""
    dec = json.JSONDecoder()
    for m in re.finditer(r"^\[", text, re.M):
        try:
            doc, _ = dec.raw_decode(text, m.start())
        except ValueError:
            continue
        if isinstance(doc, list):
            return doc
    return None


def from_gcc_json(doc: list[dict[str, Any]], source: str) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    mine, other = [], []
    src = _norm(source)

    def emit(item: dict[str, Any], parent: bool) -> None:
        sev = _SEVERITY.get(str(item.get("kind", "error")), "error")
        msg = str(item.get("message", ""))
        if item.get("option"):
            msg += f" [{item['option']}]"
        locs = item.get("locations") or []
        if not locs:
            if parent:
                mine.append({"line": 1, "column": 1, "severity": sev, "message": msg})
            return
        c = locs[0].get("caret") or {}
        fin = locs[0].get("finish") or locs[0].get("end")
        file = _fix_file(str(c.get("file", "")))
        d: dict[str, Any] = {"line": max(1, int(c.get("line", 1))), "column": max(1, int(c.get("column", 1))), "severity": sev, "message": msg}
        if fin and _fix_file(str(fin.get("file", ""))) == file:
            d["endLine"] = max(1, int(fin.get("line", d["line"])))
            d["endColumn"] = max(1, int(fin.get("column", d["column"])) + 1)  # GCC's finish is inclusive
        if _norm(file) == src:
            mine.append(d)
        else:
            other.append({"file": file, **d})

    for item in doc:
        if not isinstance(item, dict):
            continue
        emit(item, True)
        for ch in item.get("children") or []:
            if isinstance(ch, dict):
                emit(ch, False)
    return mine, other


def from_text(text: str, source: str) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    """Parse gcc/clang text output and MSVC output. Continuation lines (source excerpts, carets) are ignored."""
    mine, other = [], []
    src = _norm(source)
    for raw in text.splitlines():
        line = raw.rstrip()
        m = _GCC_TEXT.match(line)
        msvc = False
        if not m:
            m = _MSVC.match(line)
            msvc = m is not None
        if not m:
            continue
        sev = _SEVERITY[m.group("sev")]
        msg = m.group("msg").strip()
        if msvc:
            msg = f"{m.group('code')}: {msg}"
        d = {"line": max(1, int(m.group("line"))), "column": max(1, int(m.group("col") or 1)), "severity": sev, "message": msg}
        file = m.group("file")
        if _norm(file) == src:
            mine.append(d)
        else:
            other.append({"file": file, **d})
    return mine, other


def language_of(payload: dict[str, Any]) -> str:
    lang = str(payload.get("language") or "").lower()
    if lang in ("c",):
        return "c"
    if lang in ("cpp", "c++", "cxx", "cc"):
        return "cpp"
    ext = os.path.splitext(str(payload.get("path") or ""))[1].lower()
    return "c" if ext == ".c" else "cpp"


def missing_compiler_diagnostic(exc: proc.ToolError) -> dict[str, Any]:
    return {"line": 1, "column": 1, "severity": "info", "message": f"C/C++ checking is off: {exc}"}


def check(text: str, language: str, settings: Settings, *, path: str | None = None, extra_include: list[str] | None = None) -> dict[str, Any]:
    """Compile ``text`` with -fsyntax-only. Returns ``{"diagnostics": [...], "compiler": ..., ...}``; never raises
    for a missing compiler (that is an info diagnostic carrying the fix)."""
    notes = list(settings.problems)
    if not isinstance(text, str):
        return {"diagnostics": [{"line": 1, "column": 1, "severity": "error", "message": "no text to check"}], "notes": notes}
    if len(text.encode("utf-8", "replace")) > MAX_TEXT_BYTES:
        return {"diagnostics": [{"line": 1, "column": 1, "severity": "info", "message": "the file is larger than 4 MB; it was not checked"}], "notes": notes}
    try:
        cc = toolchain.find_compiler(language, settings)
    except proc.ToolError as exc:
        return {"diagnostics": [missing_compiler_diagnostic(exc)], "compiler": None, "notes": notes, "missingCompiler": True}
    tmp = tempfile.mkdtemp(prefix="qcpp-")
    try:
        source = os.path.join(tmp, "buffer" + (".c" if language == "c" else ".cpp"))
        with open(source, "w", encoding="utf-8", newline="") as f:
            f.write(text)
        quote_dir = os.path.dirname(os.path.abspath(path)) if path else None
        flags = compile_flags(settings, language, extra_include=extra_include, quote_dir=quote_dir)
        if cc["family"] == "msvc":
            std = settings.standard_for(language)
            argv = [cc["path"], "/nologo", "/Zs", "/W3", "/TC" if language == "c" else "/TP"]
            if std.startswith("c++"):
                argv.append("/std:" + std)
            argv += [f"/I{p}" for p in settings.include_paths + (extra_include or [])] + [f"/D{d}" for d in settings.defines] + [source]
            use_json = False
        else:
            use_json = cc["family"] == "gcc" and _gcc_major(cc["path"]) >= 9
            argv = [cc["path"], "-fsyntax-only", "-fno-diagnostics-color", "-x", "c" if language == "c" else "c++"] + flags
            argv += ["-fdiagnostics-format=json"] if use_json else ["-fno-caret-diagnostics", "-fno-color-diagnostics"] if cc["family"] == "clang" else ["-fno-diagnostics-show-caret"]
            argv += ["-fmax-errors=100", source] if cc["family"] == "gcc" else ["-ferror-limit=100", source]
        try:
            r = proc.run(argv, timeout=settings.lint_timeout, cwd=tmp)
        except proc.ToolError as exc:
            return {"diagnostics": [{"line": 1, "column": 1, "severity": "info", "message": f"could not run the compiler: {exc}"}], "compiler": cc, "notes": notes}
        if r["timedOut"]:
            return {"diagnostics": [{"line": 1, "column": 1, "severity": "info", "message": f"the compiler did not finish within {settings.lint_timeout:g} s; checking stopped. Raise qaulium.cpp-tools.lintTimeoutSeconds if the file is large"}], "compiler": cc, "notes": notes}
        out = r["stderr"] + ("\n" + r["stdout"] if r["stdout"] else "")  # cl writes diagnostics to stdout
        mine, other, how = [], [], "text"
        if use_json:
            doc = parse_gcc_json(r["stderr"])
            if doc is not None:
                mine, other = from_gcc_json(doc, source)
                how = "json"
        if how == "text":
            mine, other = from_text(out, source)
        mine = sorted(mine, key=lambda d: (d['line'], d['column']))[:MAX_DIAGNOSTICS]
        if not mine and r["exitCode"] not in (0, None) and not other:
            tail = (out.strip().splitlines() or ["(no output)"])[-1]
            mine = [{"line": 1, "column": 1, "severity": "error", "message": f"the compiler failed (exit {r['exitCode']}) and its output could not be parsed: {tail[:300]}"}]
        if other and not any(d["severity"] == "error" for d in mine) and any(o["severity"] == "error" for o in other):
            first = other[0]
            mine.append({"line": 1, "column": 1, "severity": "info", "message": f"{len(other)} diagnostic(s) are in included files (first: {first['file']}:{first['line']}: {first['message'][:120]})"})
        return {"diagnostics": mine, "otherFiles": other[:50], "compiler": {"path": cc["path"], "family": cc["family"]}, "format": how, "exitCode": r["exitCode"], "truncated": r["truncated"], "notes": notes}
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


_major_cache: dict[str, int] = {}


def _gcc_major(path: str) -> int:
    if path in _major_cache:
        return _major_cache[path]
    major = 0
    try:
        r = proc.run([path, "-dumpversion"], timeout=10)
        m = re.match(r"(\d+)", r["stdout"].strip())
        major = int(m.group(1)) if m else 0
    except proc.ToolError:
        major = 0
    _major_cache[path] = major
    return major
