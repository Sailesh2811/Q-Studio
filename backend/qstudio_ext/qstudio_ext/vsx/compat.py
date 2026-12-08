"""VS Code API support table (contract E) and a static compatibility scanner.

``SUPPORTED_API`` maps ``namespace.member`` (or a bare class/enum name such as ``Uri``) to ``full``, ``partial``
or ``unsupported``.  ``vscode-host/lib/vscode/support.js`` must export the same table.

Scanner limits (be honest): it is a static text scan of the extension's ``main`` file and the relative
``require("./x")`` files it reaches (up to 300 files / 8 MB).  It sees ``vscode.ns.member``, aliases bound from
``require("vscode")`` (also bundler-renamed ones such as ``vscode_1`` and ``import_vscode``), destructured
imports (``const { window } = require("vscode")`` / ``import { window } from "vscode"``) and one level of
namespace aliasing (``const w = vscode.window``).  Dynamic access (``vscode[x]``, ``Object.keys(vscode)``) cannot
be resolved and is reported as ``dynamicAccess`` with status ``unknown``.  Comments and strings are not
stripped, so a mention inside a string can add a false positive.  Minified code that hides the module behind an
indexed bundler require (``n(398).window``) is not followed.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from .manifest import STUDIO_CATEGORIES, VsxManifest, map_studio_categories  # noqa: F401  (re-exported)

FULL, PARTIAL, UNSUPPORTED = "full", "partial", "unsupported"

from .support_table import SUPPORTED_API  # noqa: E402  (identical to vscode-host/lib/vscode/support.js)

NAMESPACES = frozenset({"commands", "window", "workspace", "languages", "env", "extensions", "debug", "tasks", "scm",
                        "authentication", "comments", "notebooks", "tests", "chat", "lm", "l10n"})

_WRITE_FS = re.compile(r"\bworkspace\.fs\.(writeFile|delete|createDirectory|rename|copy)\b|\bworkspace\.applyEdit\b|"
                       r"\b(writeFile|writeFileSync|appendFile|appendFileSync|createWriteStream|mkdirSync|"
                       r"unlinkSync|rmSync|renameSync|copyFileSync)\b")
_NET = re.compile(r"""require\(\s*["'](?:node:)?(?:https?|net|tls|dgram|http2)["']\s*\)|from\s+["'](?:node:)?(?:https?|net|tls)["']|"""
                  r"""\bfetch\(|\bXMLHttpRequest\b|\bWebSocket\b|require\(\s*["'](?:node-fetch|axios|got|ws|undici)["']\s*\)""")
_PROC = re.compile(r"""require\(\s*["'](?:node:)?child_process["']\s*\)|from\s+["'](?:node:)?child_process["']|"""
                   r"""\b(?:spawn|spawnSync|execFile|execFileSync|fork)\(""")
_REQUIRE_VSCODE = re.compile(r"""(?:(\w+)\s*=\s*(?:\w+\(\s*)*require\(\s*["']vscode["']\s*\)|import\s+\*\s+as\s+(\w+)\s+from\s*["']vscode["']|"""
                             r"""import\s+(\w+)\s+from\s*["']vscode["'])""")
_DESTRUCT_REQ = re.compile(r"""(?:const|let|var)\s*\{([^}]*)\}\s*=\s*(?:\w+\(\s*)*require\(\s*["']vscode["']\s*\)""")
_DESTRUCT_IMP = re.compile(r"""import\s*\{([^}]*)\}\s*from\s*["']vscode["']""")
_REQ_LOCAL = re.compile(r"""require\(\s*["'](\.{1,2}/[^"']+)["']\s*\)""")
_NODE_NATIVE_HINT = re.compile(r"""require\(\s*["'][^"']*\.node["']\s*\)|process\.dlopen""")


@dataclass
class ScanResult:
    used: set[str] = field(default_factory=set)
    dynamic: bool = False
    files_scanned: int = 0
    truncated: bool = False
    main_found: bool = True
    text_flags: dict[str, bool] = field(default_factory=dict)


def _parse_names(spec: str) -> dict[str, str]:
    """``a, b as c`` -> {local: imported}."""
    out: dict[str, str] = {}
    for part in spec.split(","):
        part = part.strip()
        if not part:
            continue
        m = re.match(r"^(\w+)\s*(?:as|:)\s*(\w+)$", part)
        out[m.group(2) if m else part] = m.group(1) if m else part
    return out


def scan_source(text: str) -> tuple[set[str], bool]:
    """Static scan of one JS source string -> (used members, dynamic access seen)."""
    aliases = {"vscode"}
    for m in _REQUIRE_VSCODE.finditer(text):
        aliases.add(next(g for g in m.groups() if g))
    aliases |= set(re.findall(r"\b(vscode__WEBPACK_\w+|vscode_\d+|import_vscode\d*|vscode\d+)\b", text))
    destructured: dict[str, str] = {}
    for rx in (_DESTRUCT_REQ, _DESTRUCT_IMP):
        for m in rx.finditer(text):
            destructured.update(_parse_names(m.group(1)))
    used: set[str] = set()
    dynamic = False
    alias_rx = "|".join(re.escape(a) for a in sorted(aliases, key=len, reverse=True))
    ns_alias: dict[str, str] = {}
    for m in re.finditer(rf"\b(?:{alias_rx})\.(\w+)(?:\.(\w+))?", text):
        a, b = m.group(1), m.group(2)
        if a in NAMESPACES:
            used.add(f"{a}.{b}" if b else a)
        else:
            used.add(a)
    for m in re.finditer(rf"(?:const|let|var)\s+(\w+)\s*=\s*(?:{alias_rx})\.(\w+)\s*[;,\n]", text):
        if m.group(2) in NAMESPACES:
            ns_alias[m.group(1)] = m.group(2)
    for local, ns in ns_alias.items():
        for m in re.finditer(rf"\b{re.escape(local)}\.(\w+)", text):
            used.add(f"{ns}.{m.group(1)}")
    for local, imported in destructured.items():
        if imported in NAMESPACES:
            found = False
            for m in re.finditer(rf"(?<![\w.]){re.escape(local)}\.(\w+)", text):
                used.add(f"{imported}.{m.group(1)}")
                found = True
            if not found:
                used.add(imported)
        else:
            used.add(imported)
    if re.search(rf"\b(?:{alias_rx})\s*\[", text) or re.search(rf"Object\.(?:keys|entries|values)\(\s*(?:{alias_rx})\s*\)", text):
        dynamic = True
    for local in destructured:
        if destructured[local] in NAMESPACES and re.search(rf"(?<![\w.]){re.escape(local)}\s*\[", text):
            dynamic = True
    return used, dynamic


def classify_member(member: str) -> str:
    if member in SUPPORTED_API:
        return SUPPORTED_API[member]
    ns = member.split(".", 1)[0]
    if "." in member and ns in NAMESPACES:
        return UNSUPPORTED  # a namespace member we have no entry for
    if "." in member:
        # Uri.file, Range.contains ...: a static member of a class we know
        return SUPPORTED_API.get(ns, UNSUPPORTED)
    if member in NAMESPACES:
        return FULL  # bare namespace reference, e.g. passed around; members are judged separately
    return UNSUPPORTED


def _resolve_js(base: Path, rel: str) -> Path | None:
    p = (base / rel).resolve()
    for cand in (p, p.with_suffix(p.suffix + ".js") if p.suffix != ".js" else p, p / "index.js", Path(str(p) + ".js")):
        if cand.is_file():
            return cand
    return None


def scan_extension(ext_dir: Path, manifest: VsxManifest, max_files: int = 300, max_bytes: int = 8 * 1024 * 1024) -> ScanResult:
    ext_dir = Path(ext_dir).resolve()
    res = ScanResult()
    if not manifest.main:
        res.main_found = False
        return res
    start = _resolve_js(ext_dir, manifest.main)
    if start is None or ext_dir not in start.parents:
        res.main_found = False
        return res
    queue, seen, total = [start], set(), 0
    flags = {"network": False, "process": False, "write": False, "native_load": False}
    while queue:
        f = queue.pop()
        if f in seen:
            continue
        if len(seen) >= max_files or total >= max_bytes:
            res.truncated = True
            break
        seen.add(f)
        try:
            text = f.read_text(encoding="utf-8", errors="replace")
        except OSError:
            continue
        total += len(text)
        used, dyn = scan_source(text)
        res.used |= used
        res.dynamic |= dyn
        flags["network"] |= bool(_NET.search(text))
        flags["process"] |= bool(_PROC.search(text))
        flags["write"] |= bool(_WRITE_FS.search(text))
        flags["native_load"] |= bool(_NODE_NATIVE_HINT.search(text))
        for m in _REQ_LOCAL.finditer(text):
            nxt = _resolve_js(f.parent, m.group(1))
            if nxt is not None and ext_dir in nxt.parents and nxt not in seen:
                queue.append(nxt)
    res.files_scanned = len(seen)
    res.text_flags = flags
    return res


def find_native_modules(ext_dir: Path, limit: int = 20000) -> list[str]:
    out: list[str] = []
    n = 0
    for p in Path(ext_dir).rglob("*.node"):
        out.append(p.relative_to(ext_dir).as_posix())
        n += 1
        if n >= limit:
            break
    return out


def analyze(manifest: VsxManifest, ext_dir: Path | None = None, host_version: str | None = None) -> dict[str, Any]:
    """Compatibility verdict ``{status, reasons, unsupportedApis, partialApis, permissions, ...}``."""
    reasons: list[str] = []
    notes: list[str] = []  # informational: cannot make a verdict "partial" on their own
    unsupported: list[str] = []
    partial: list[str] = []
    permissions: set[str] = set()
    status = "supported"
    hard = False
    scan = ScanResult(main_found=False)

    if not manifest.engine_compatible:
        reasons.append(f"requires VS Code {manifest.engines_vscode}, newer than this host")
        hard = True
    if manifest.browser and not manifest.main:
        reasons.append("web extension only (browser entry, no main); the Node host cannot run it")
        hard = True
    contributes = manifest.contributes
    declarative_only = not manifest.main and not manifest.browser
    if ext_dir is not None and manifest.main:
        scan = scan_extension(Path(ext_dir), manifest)
        if not scan.main_found:
            reasons.append(f"main file {manifest.main!r} not found in the package")
            hard = True
        natives = find_native_modules(Path(ext_dir))
        if natives:
            reasons.append(f"ships native modules ({natives[0]}{' ...' if len(natives) > 1 else ''}); not supported")
            hard = True
        for member in sorted(scan.used):
            st = classify_member(member)
            if st == UNSUPPORTED:
                unsupported.append(member)
            elif st == PARTIAL:
                partial.append(member)
        if scan.dynamic:
            notes.append("uses dynamic access to the vscode module; API use cannot be fully determined")
        if scan.truncated:
            notes.append("scan limit reached; some files were not analysed")
        if manifest.dependencies and not (Path(ext_dir) / "node_modules").is_dir():
            notes.append("declares npm dependencies but ships no node_modules (they are never installed)")
        f = scan.text_flags
        if f.get("network"):
            permissions.add("network")
        if f.get("process"):
            permissions.add("process")
        if f.get("write"):
            permissions.add("workspace.write")
    elif manifest.main and ext_dir is None:
        notes.append("package content not available; only manifest facts were checked")
    if "debuggers" in contributes:
        reasons.append("contributes debuggers; debug adapters are not run by Studio")
        partial.append("contributes.debuggers")
    if any(("webview" in k.lower() or k == "customEditors") for k in contributes):
        reasons.append("uses webviews/custom editors, which are not supported")
        unsupported.append("contributes.customEditors")
    deps_blob = " ".join(manifest.dependencies)
    if "vscode-languageclient" in deps_blob:
        reasons.append("is a language-server client: needs the server binary and the 'process' permission")
        permissions.add("process")
        partial.append("language server")
    if manifest.extension_kind == ["ui"]:
        reasons.append("declares extensionKind ui only")
    if "tasks.registerTaskProvider" in unsupported or "taskDefinitions" in contributes:
        permissions.add("process")
    if unsupported:
        reasons.append("uses unsupported APIs: " + ", ".join(sorted(set(unsupported))[:12]))
    if partial:
        reasons.append("uses partially supported APIs: " + ", ".join(sorted(set(partial))[:12]))

    total = len(scan.used) or 1
    if hard:
        status = "unsupported"
    elif unsupported:
        status = "unsupported" if (len(set(unsupported)) / total >= 0.5 and not declarative_only) else "partial"
    elif partial or reasons:
        status = "partial"
    if status == "supported" and (scan.dynamic or scan.truncated or (manifest.main and ext_dir is None)):
        status = "unknown"
    reasons += notes
    if "debuggers" in contributes and status == "supported":
        status = "partial"
    return {
        "status": status, "reasons": reasons, "unsupportedApis": sorted(set(unsupported)),
        "partialApis": sorted(set(partial)), "permissions": sorted(permissions),
        "usedApis": sorted(scan.used), "dynamicAccess": scan.dynamic, "filesScanned": scan.files_scanned,
    }


def needed_permissions(compat: dict[str, Any]) -> list[str]:
    return list(compat.get("permissions", []))
