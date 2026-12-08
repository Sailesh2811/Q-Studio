"""Service commands of qaulium.cpp-tools. Each is ``function(ctx, payload)``.

Payload conventions (all optional unless said): ``workspace`` (folder), ``path`` (file, absolute or relative
to the workspace), ``text`` (unsaved editor text; read from ``path`` when absent), ``line`` and ``column``
(1-based), ``language`` ("c" or "cpp")."""

from __future__ import annotations

import hashlib
import json
import os
import re
import shutil
import tempfile
from pathlib import Path
from typing import Any

from . import diag, index, nav, proc, toolchain
from .config import Settings, compile_flags, load
from .scanner import scan

_SNIPPETS = Path(__file__).resolve().parent / "snippets.json"
_SAFE_FLAG = re.compile(r"^-(O[0-3sgz]?|g[0-3]?|W[A-Za-z0-9=+_-]*|f(?!plugin|wrapper)[A-Za-z0-9=+_-]+|D[A-Za-z_]\w*(=.*)?|l[\w+.-]+|std=[\w+:.-]+|m[a-z0-9=_-]+|pthread|pedantic|w)$")


def _payload(p: Any) -> dict[str, Any]:
    if p is None:
        return {}
    if not isinstance(p, dict):
        raise TypeError("the payload must be an object")
    return p


def _lang(p: dict[str, Any]) -> str:
    return diag.language_of(p)


def _data_dir(ctx: Any) -> str | None:
    d = getattr(ctx, "data", None)
    return str(d) if d else None


def _workspace(p: dict[str, Any]) -> str:
    ws = p.get("workspace")
    if not ws and p.get("path"):
        ws = os.path.dirname(os.path.abspath(str(p["path"])))
    if not isinstance(ws, str) or not os.path.isdir(ws):
        raise proc.ToolError("no-workspace", f"workspace {ws!r} is not a folder; pass {{'workspace': <folder>}} (or a 'path' inside it)")
    return ws


def _abs(p: dict[str, Any], ws: str) -> str | None:
    path = p.get("path")
    if not path:
        return None
    return os.path.abspath(path if os.path.isabs(path) else os.path.join(ws, path))


def _text(p: dict[str, Any], ws: str) -> tuple[str, str | None]:
    path = _abs(p, ws)
    if isinstance(p.get("text"), str):
        return p["text"], path
    if path is None:
        raise proc.ToolError("no-text", "pass 'text' or a 'path' to read")
    t = index.read_text(path)
    if t is None:
        raise proc.ToolError("unreadable", f"cannot read {path} (missing, or larger than 2 MB)")
    return t, path


def _pos(p: dict[str, Any]) -> tuple[int, int]:
    try:
        return max(1, int(p.get("line", 1))), max(1, int(p.get("column", 1)))
    except (TypeError, ValueError) as exc:
        raise proc.ToolError("bad-position", "line and column must be integers (1-based)") from exc


def _index(ctx: Any, ws: str) -> index.Index:
    idx = index.get(ws, _data_dir(ctx))
    idx.refresh()
    return idx


# ------------------------------------------------------------------------------------------ toolchain


def detect(ctx: Any, payload: Any) -> dict[str, Any]:
    """Which compilers and helper tools exist: versions, paths, target triples; what is missing and the fix."""
    p = _payload(payload)
    s = load(ctx, p)
    out = toolchain.detect(s)
    out["settingsProblems"] = s.problems
    for lang in ("c", "cpp"):
        cc = out["preferred"][lang]
        try:
            out.setdefault("includePaths", {})[lang] = toolchain.system_include_paths(cc, lang) if cc else []
        except proc.ToolError as exc:
            out.setdefault("includePaths", {})[lang] = []
            out["notes"].append(f"include paths for {lang}: {exc}")
    return out


def include_paths(ctx: Any, payload: Any) -> dict[str, Any]:
    p = _payload(payload)
    s = load(ctx, p)
    lang = _lang(p)
    cc = toolchain.find_compiler(lang, s)
    return {"compiler": cc["path"], "language": lang, "system": toolchain.system_include_paths(cc["path"], lang), "configured": s.include_paths}


# ------------------------------------------------------------------------------------------ diagnostics


def lint(ctx: Any, payload: Any) -> dict[str, Any]:
    """The linter protocol: ``{"text", "language"}`` in, ``{"diagnostics": [...]}`` out (plus details)."""
    p = _payload(payload)
    s = load(ctx, p)
    if not isinstance(p.get("text"), str):
        raise proc.ToolError("no-text", "the linter payload needs 'text': a string")
    return diag.check(p["text"], _lang(p), s, path=p.get("path"), extra_include=[x for x in p.get("extraIncludes", []) if isinstance(x, str)])


# ------------------------------------------------------------------------------------------ navigation


def index_workspace(ctx: Any, payload: Any) -> dict[str, Any]:
    p = _payload(payload)
    ws = _workspace(p)
    idx = index.get(ws, _data_dir(ctx))
    return {"workspace": ws, **idx.refresh()}


def definition(ctx: Any, payload: Any) -> dict[str, Any]:
    p = _payload(payload)
    ws = _workspace(p)
    text, path = _text(p, ws)
    line, col = _pos(p)
    idx = _index(ctx, ws)
    inc = nav.include_at(text, line)
    if inc is not None:
        return {"kind": "header", **header(ctx, {**p, "include": inc[0], "angle": inc[1], "workspace": ws})}
    return nav.definition(idx, text, path or "", line, col)


def references(ctx: Any, payload: Any) -> dict[str, Any]:
    p = _payload(payload)
    ws = _workspace(p)
    name = p.get("symbol")
    text = p.get("text") if isinstance(p.get("text"), str) else None
    path = _abs(p, ws)
    if not name:
        full, path = _text(p, ws)
        line, col = _pos(p)
        hit = nav.token_at(scan(full), line, col)
        if hit is None:
            return {"references": [], "reason": "the cursor is not on an identifier", "semantic": False}
        name, text = hit[1].text, full
    return nav.references(_index(ctx, ws), text, path, str(name))


def symbols(ctx: Any, payload: Any) -> dict[str, Any]:
    p = _payload(payload)
    ws = _workspace(p)
    kinds = [k for k in p.get("kinds", []) if isinstance(k, str)] or None
    return nav.find_symbols(_index(ctx, ws), str(p.get("query", "")), kinds, p.get("limit", 200))


def header(ctx: Any, payload: Any) -> dict[str, Any]:
    """Resolve ``#include "x.h"`` / ``<x.h>`` to a real file. Pass ``include`` and ``angle``, or a ``line`` of a file."""
    p = _payload(payload)
    s = load(ctx, p)
    ws = _workspace(p)
    name, angle = p.get("include"), bool(p.get("angle", False))
    path = _abs(p, ws)
    if not name:
        text, path = _text(p, ws)
        inc = nav.include_at(text, _pos(p)[0])
        if inc is None:
            return {"found": False, "reason": "that line is not an #include"}
        name, angle = inc
    if not isinstance(name, str) or not name or "\x00" in name:
        raise proc.ToolError("bad-include", "include must be a non-empty string")
    lang = "c" if (path or "").lower().endswith((".c", ".h")) and p.get("language") != "cpp" else "cpp"
    return nav.resolve_include(name, angle, path, _index(ctx, ws), s, lang)


def complete(ctx: Any, payload: Any) -> dict[str, Any]:
    p = _payload(payload)
    ws = p.get("workspace") or (os.path.dirname(os.path.abspath(p["path"])) if p.get("path") else None)
    idx = _index(ctx, ws) if isinstance(ws, str) and os.path.isdir(ws) else None
    text, _ = _text(p, ws or "") if (p.get("text") is not None or p.get("path")) else ("", None)
    line, col = _pos(p)
    out = nav.complete(idx, text, line, col, _lang(p), int(p.get("limit", 200)))
    if idx is None:
        out["warning"] = "no workspace: completion used only keywords and names in this file"
    return out


def hover(ctx: Any, payload: Any) -> dict[str, Any]:
    p = _payload(payload)
    ws = _workspace(p)
    text, path = _text(p, ws)
    line, col = _pos(p)
    return nav.hover(_index(ctx, ws), text, path or "", line, col)


# ------------------------------------------------------------------------------------------ format


def format_code(ctx: Any, payload: Any) -> dict[str, Any]:
    """Format with clang-format when it is on PATH. Without it this fails with how to get it: there is no
    built-in formatter, because a wrong one would change code."""
    p = _payload(payload)
    s = load(ctx, p)
    exe = proc.resolve("clang-format")
    if exe is None:
        raise proc.ToolError("clang-format-missing", f"clang-format is not on PATH, so nothing was formatted. Fix: {toolchain.fix_for('clang-format')}")
    text = p.get("text")
    if not isinstance(text, str):
        raise proc.ToolError("no-text", "pass 'text' to format")
    lang = _lang(p)
    name = os.path.basename(str(p["path"])) if p.get("path") else ("buffer.c" if lang == "c" else "buffer.cpp")
    style = s.clang_format_style
    if "\x00" in style or len(style) > 500:
        raise proc.ToolError("bad-style", "qaulium.cpp-tools.clangFormatStyle is not a valid clang-format style")
    r = proc.run([exe, "--assume-filename=" + name, "-style=" + style, "-fallback-style=LLVM"], input_text=text, timeout=30, cwd=os.path.dirname(os.path.abspath(str(p["path"]))) if p.get("path") else None)
    if r["timedOut"] or r["exitCode"] != 0:
        raise proc.ToolError("clang-format-failed", f"clang-format failed (exit {r['exitCode']}): {r['stderr'].strip()[:500]}")
    return {"text": r["stdout"], "formatter": exe}


# ------------------------------------------------------------------------------------------ build / run / debug


def _build(ctx: Any, p: dict[str, Any], *, debug: bool = False) -> dict[str, Any]:
    s = load(ctx, p)
    path = p.get("path")
    if not isinstance(path, str) or not path:
        raise proc.ToolError("no-path", "pass 'path': the source file to compile")
    path = os.path.abspath(path)
    if not os.path.isfile(path):
        raise proc.ToolError("no-file", f"{path} does not exist")
    lang = "c" if path.lower().endswith(".c") else "cpp"
    cc = toolchain.find_compiler(lang, s)
    if cc["family"] == "msvc":
        raise proc.ToolError("unsupported", "building with cl.exe is not supported by this command yet; use gcc or clang (set qaulium.cpp-tools.compiler)")
    extra = p.get("flags") or []
    bad = [f for f in extra if not isinstance(f, str) or not _SAFE_FLAG.match(f)]
    if bad:
        raise proc.ToolError("bad-flag", f"flag(s) not allowed: {bad!r}. Allowed: -O*, -g*, -W*, -f* (not -fplugin/-fwrapper), -D, -l, -std=, -m*, -pthread. Use the settings for include paths")
    out_dir = Path(_data_dir(ctx) or tempfile.gettempdir()) / "build"
    out_dir.mkdir(parents=True, exist_ok=True)
    stem = re.sub(r"[^A-Za-z0-9_.-]", "_", Path(path).stem)[:40]
    exe = str(out_dir / f"{stem}-{hashlib.sha1(path.encode('utf-8', 'replace')).hexdigest()[:8]}{'.exe' if os.name == 'nt' else ''}")
    src = path
    tmp = None
    if isinstance(p.get("text"), str):
        tmp = tempfile.mkdtemp(prefix="qcpp-b-")
        src = os.path.join(tmp, os.path.basename(path))
        with open(src, "w", encoding="utf-8", newline="") as f:
            f.write(p["text"])
    try:
        flags = compile_flags(s, lang, quote_dir=os.path.dirname(path) if tmp else None)
        argv = [cc["path"], "-x", "c" if lang == "c" else "c++"] + flags + (["-g", "-O0"] if debug else []) + list(extra) + ["-o", exe, src]
        if lang == "c" and cc["family"] != "msvc":
            argv.append("-lm")
        r = proc.run(argv, timeout=float(p.get("timeout", 120)), cwd=os.path.dirname(path))
    finally:
        if tmp:
            shutil.rmtree(tmp, ignore_errors=True)
    mine, other = diag.from_text(r["stderr"], src)
    ok = r["exitCode"] == 0 and os.path.isfile(exe)
    return {"ok": ok, "exitCode": r["exitCode"], "timedOut": r["timedOut"], "output": exe if ok else None, "command": argv, "stdout": r["stdout"], "stderr": r["stderr"],
            "diagnostics": mine, "compiler": cc["path"], "settingsProblems": s.problems, "ms": r["ms"], "otherFiles": other[:20]}


def build(ctx: Any, payload: Any) -> dict[str, Any]:
    """Compile one source file into an executable under the extension's data folder."""
    return _build(ctx, _payload(payload), debug=bool(_payload(payload).get("debug", False)))


def run(ctx: Any, payload: Any) -> dict[str, Any]:
    """Build one file and run it (arguments as a list, optional stdin, timeout). The program is the user's own code
    and runs with the user's rights: that is what Run means."""
    p = _payload(payload)
    b = _build(ctx, p)
    if not b["ok"]:
        return {**b, "ran": False, "reason": "the build failed; see diagnostics"}
    args = p.get("args") or []
    if not all(isinstance(a, str) for a in args):
        raise proc.ToolError("bad-args", "args must be a list of strings")
    timeout = min(max(float(p.get("runTimeout", 10)), 1.0), 300.0)
    r = proc.run([b["output"]] + args, input_text=p.get("stdin") if isinstance(p.get("stdin"), str) else None, timeout=timeout, cwd=str(p.get("cwd") or os.path.dirname(os.path.abspath(p["path"]))))
    return {"ran": True, "build": {k: b[k] for k in ("ok", "output", "diagnostics", "command", "compiler")}, "exitCode": r["exitCode"], "timedOut": r["timedOut"], "stdout": r["stdout"], "stderr": r["stderr"], "truncated": r["truncated"], "ms": r["ms"]}


def debug_launch(ctx: Any, payload: Any) -> dict[str, Any]:
    """Prepare (do not start) a gdb or lldb command line for a program. The Debug Adapter Protocol is NOT
    implemented: this only describes the process a front end could start."""
    p = _payload(payload)
    which = str(p.get("debugger") or "").lower() or None
    candidates = [which] if which else ["gdb", "lldb"]
    if any(c not in ("gdb", "lldb") for c in candidates):
        raise proc.ToolError("bad-debugger", "debugger must be 'gdb' or 'lldb'")
    exe_path = next(((c, proc.resolve(c)) for c in candidates if proc.resolve(c)), None)
    if exe_path is None:
        raise proc.ToolError("debugger-missing", f"no {' or '.join(candidates)} on PATH. Fix: {toolchain.fix_for(candidates[0])}")
    name, dbg = exe_path
    program = p.get("program")
    built = None
    if not program:
        built = _build(ctx, {**p, "debug": True}, debug=True)
        if not built["ok"]:
            return {"ready": False, "reason": "the build failed; see build.diagnostics", "build": built}
        program = built["output"]
    if not isinstance(program, str) or not os.path.isfile(program):
        raise proc.ToolError("no-program", f"program {program!r} does not exist")
    args = [a for a in (p.get("args") or []) if isinstance(a, str)]
    bps = []
    for b in p.get("breakpoints") or []:
        f, ln = str(b.get("path", "")), int(b.get("line", 0))
        if not f or ln < 1 or any(c in f for c in '"\n\r\x00'):
            raise proc.ToolError("bad-breakpoint", f"breakpoint {b!r}: needs a path without quotes or line breaks and a line >= 1")
        bps.append((f, ln))
    if name == "gdb":
        argv = [dbg, "-q", "--interpreter=mi3"]
        for f, ln in bps:
            argv += ["-ex", f'break "{f}":{ln}']
        argv += ["--args", program] + args
    else:
        argv = [dbg]
        for f, ln in bps:
            argv += ["-o", f'breakpoint set --file "{f}" --line {ln}']
        argv += ["--", program] + args
    import subprocess

    return {"ready": True, "debugger": name, "argv": argv, "commandLine": subprocess.list2cmdline(argv), "cwd": str(p.get("cwd") or os.path.dirname(program)), "program": program,
            "dap": False, "note": "This only prepares the command line. The Debug Adapter Protocol is not implemented by this extension; nothing was started.", "build": built}


# ------------------------------------------------------------------------------------------ snippets


def snippets(ctx: Any, payload: Any) -> dict[str, Any]:
    """The C and C++ snippets (CodeMirror syntax). They are served as data because the extension manifest's
    ``snippets`` contribution accepts only python, qasm and markdown in this Studio version."""
    p = _payload(payload)
    doc = json.loads(_SNIPPETS.read_text(encoding="utf-8"))
    lang = p.get("language")
    items = [s for s in doc["snippets"] if not lang or s["language"] == lang]
    return {"snippets": items, "count": len(items)}
