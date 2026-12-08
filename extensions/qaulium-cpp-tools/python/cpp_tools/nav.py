"""Code navigation over the lexical index: definition, references, symbols, headers, completion, hover.

Everything here is name based. It does not resolve overloads, templates, namespaces' ``using`` directives,
inheritance or types; a result says so (``"semantic": false``) and ranks candidates by simple evidence
(a definition beats a declaration, a matching ``Qualifier::`` beats none, the same file beats another)."""

from __future__ import annotations

import os
import re
from typing import Any

from . import decls, proc, toolchain
from .config import Settings
from .index import Index, read_text
from .scanner import Scan, Tok, code_identifiers, parse_include, parse_pp, scan

MAX_REFERENCES = 2000
NOTE = "Lexical, name-based results: not semantic analysis (no overload, template, inheritance or type resolution)."

KEYWORDS_C = ["auto", "break", "case", "char", "const", "continue", "default", "do", "double", "else", "enum", "extern", "float", "for", "goto", "if", "inline", "int", "long", "register", "restrict", "return", "short", "signed", "sizeof", "static", "struct", "switch", "typedef", "union", "unsigned", "void", "volatile", "while", "_Bool", "_Static_assert"]
KEYWORDS_CPP = KEYWORDS_C[:] + ["alignas", "alignof", "bool", "catch", "class", "constexpr", "const_cast", "decltype", "delete", "dynamic_cast", "explicit", "false", "final", "friend", "mutable", "namespace", "new", "noexcept", "nullptr", "operator", "override", "private", "protected", "public", "reinterpret_cast", "static_assert", "static_cast", "template", "this", "throw", "true", "try", "typeid", "typename", "using", "virtual", "concept", "requires", "co_await", "co_return", "co_yield", "consteval", "constinit"]


def _rel(idx: Index, path: str) -> str | None:
    try:
        ap = os.path.abspath(path if os.path.isabs(path) else os.path.join(idx.workspace, path))
        r = os.path.relpath(ap, idx.workspace)
    except ValueError:
        return None
    return None if r.startswith("..") else r.replace(os.sep, "/")


def _symbol_loc(idx: Index, rel: str, s: dict[str, Any]) -> dict[str, Any]:
    out = {"path": idx.abspath(rel), "relPath": rel, "line": s["line"], "column": s["col"], "name": s["name"], "qname": s["qname"], "kind": s["kind"], "container": s["container"], "isDeclaration": s["decl"]}
    if "endLine" in s:
        out["endLine"] = s["endLine"]
    return out


def candidates(idx: Index, name: str, override: tuple[str, str] | None = None) -> list[tuple[str, dict[str, Any]]]:
    """Symbols called ``name``; ``override`` is (rel path, unsaved text) whose symbols replace the file's indexed ones."""
    found = list(idx.by_name.get(name, []))
    if override is not None:
        rel, text = override
        found = [(r, s) for r, s in found if r != rel]
        found += [(rel, s) for s in decls.index_text(text)["symbols"] if s["name"] == name]
    return found


def token_at(sc: Scan, line: int, col: int) -> tuple[int, Tok] | None:
    """The identifier token containing (line, col), counting the position just after it as inside."""
    for i, t in enumerate(sc.tokens):
        if t.line == line and t.kind == "id" and t.col <= col <= t.col + len(t.text):
            return i, t
        if t.line > line:
            break
    return None


def _context(sc: Scan, i: int) -> dict[str, Any]:
    toks = sc.tokens
    ctx: dict[str, Any] = {"qualifier": "", "member": False}
    if i >= 1 and toks[i - 1].text in (".", "->"):
        ctx["member"] = True
    elif i >= 2 and toks[i - 1].text == "::" and toks[i - 2].kind == "id":
        ctx["qualifier"] = toks[i - 2].text
    return ctx


def _score(idx: Index, rel: str, s: dict[str, Any], ctx: dict[str, Any], current_rel: str | None) -> int:
    sc = 0
    if not s["decl"]:
        sc += 10
    if s["kind"] == "macro":
        sc += 1
    q = ctx["qualifier"]
    if q and (s["container"] == q or s["container"].endswith("::" + q)):
        sc += 20
    if ctx["member"]:
        sc += 5 if s["kind"] in ("member", "method") else -5
    elif s["kind"] in ("member", "method") and not q:
        sc -= 2
    if rel == current_rel:
        sc += 2
    return sc


def definition(idx: Index, text: str, path: str, line: int, col: int) -> dict[str, Any]:
    sc = scan(text)
    rel = _rel(idx, path) if path else None
    hit = token_at(sc, line, col)
    if hit is None:
        return {"found": False, "locations": [], "reason": "the cursor is not on an identifier (it may be in a comment or a string)", "semantic": False}
    i, t = hit
    ctx = _context(sc, i)
    found = candidates(idx, t.text, (rel, text) if rel else None)
    if not found:
        return {"found": False, "name": t.text, "locations": [], "reason": f"no declaration of {t.text!r} in the indexed workspace ({len(idx.files)} files); it may be in a system header", "semantic": False, "note": NOTE}
    ranked = sorted(found, key=lambda rs: (-_score(idx, rs[0], rs[1], ctx, rel), rs[0], rs[1]["line"]))
    best = _score(idx, ranked[0][0], ranked[0][1], ctx, rel)
    top = [rs for rs in ranked if _score(idx, rs[0], rs[1], ctx, rel) == best]
    return {"found": True, "name": t.text, "locations": [_symbol_loc(idx, r, s) for r, s in ranked[:25]], "ambiguous": len(top) > 1, "semantic": False, "note": NOTE}


def references(idx: Index, text: str | None, path: str | None, name: str, cap: int = MAX_REFERENCES) -> dict[str, Any]:
    """Every code occurrence of the identifier ``name`` in the workspace: comments, strings and character
    literals never match, and ``foobar`` is not a reference to ``foo``."""
    if not re.fullmatch(r"[A-Za-z_\u0080-\U0010ffff][\w\u0080-\U0010ffff]*", name or ""):
        return {"references": [], "reason": f"{name!r} is not an identifier", "semantic": False}
    cur = _rel(idx, path) if path else None
    defs = {(r, s["line"], s["col"]) for r, s in idx.by_name.get(name, [])}
    refs: list[dict[str, Any]] = []
    filesWith = 0
    for rel in list(idx.files):
        src = text if (rel == cur and text is not None) else read_text(idx.abspath(rel))
        if src is None or name not in src:
            continue
        lines = src.split("\n")
        hit = False
        for t in code_identifiers(scan(src)):
            if t.text != name:
                continue
            hit = True
            if len(refs) >= cap:
                return {"references": refs, "truncated": True, "files": filesWith, "semantic": False, "note": NOTE}
            refs.append({"path": idx.abspath(rel), "relPath": rel, "line": t.line, "column": t.col, "endColumn": t.col + len(name), "preview": lines[t.line - 1].strip()[:200] if t.line <= len(lines) else "", "isDeclaration": (rel, t.line, t.col) in defs})
        filesWith += hit
    return {"references": refs, "truncated": False, "files": filesWith, "semantic": False, "note": NOTE}


def _subsequence(q: str, s: str) -> bool:
    it = iter(s)
    return all(c in it for c in q)


def find_symbols(idx: Index, query: str, kinds: list[str] | None = None, limit: int = 200) -> dict[str, Any]:
    q = (query or "").lower()
    scored: list[tuple[int, str, dict[str, Any]]] = []
    for rel, s in idx.all_symbols():
        if kinds and s["kind"] not in kinds:
            continue
        n = s["name"].lower()
        if not q:
            rank = 3
        elif n == q:
            rank = 0
        elif n.startswith(q):
            rank = 1
        elif q in n or q in s["qname"].lower():
            rank = 2
        elif _subsequence(q, n):
            rank = 4
        else:
            continue
        scored.append((rank, rel, s))
    scored.sort(key=lambda x: (x[0], x[2]["decl"], len(x[2]["name"]), x[1], x[2]["line"]))
    limit = max(1, min(int(limit), 1000))
    return {"symbols": [_symbol_loc(idx, r, s) for _, r, s in scored[:limit]], "total": len(scored), "truncated": len(scored) > limit}


# ---------------------------------------------------------------------------------------------- headers


def resolve_include(name: str, angle: bool, from_file: str | None, idx: Index | None, settings: Settings, language: str = "cpp") -> dict[str, Any]:
    """Find the file ``#include "name"`` / ``<name>`` means: the including file's folder (quotes only), the
    configured include paths, the compiler's own search list, and the workspace (by path suffix)."""
    name = name.replace("\\", "/")
    while name.startswith("./"):
        name = name[2:]
    tried: list[dict[str, Any]] = []
    notes: list[str] = []

    def probe(base: str, how: str) -> str | None:
        p = os.path.normpath(os.path.join(base, name))
        tried.append({"dir": base, "how": how})
        return p if os.path.isfile(p) else None

    def result(p: str, how: str) -> dict[str, Any]:
        return {"found": True, "path": p, "line": 1, "column": 1, "how": how, "tried": tried}

    if not angle and from_file:
        p = probe(os.path.dirname(os.path.abspath(from_file)), "relative to the including file")
        if p:
            return result(p, "relative")
    for d in settings.include_paths:
        base = d if os.path.isabs(d) or idx is None else os.path.join(idx.workspace, d)
        p = probe(base, "include path setting")
        if p:
            return result(p, "include-path")
    system: list[str] = []
    try:
        cc = toolchain.find_compiler(language, settings)
        system = toolchain.system_include_paths(cc["path"], language)
    except proc.ToolError as exc:
        notes.append(str(exc))
    order = [("system", system), ("workspace", None)] if angle else [("workspace", None), ("system", system)]
    for kind, dirs in order:
        if kind == "system":
            for d in dirs or []:
                p = probe(d, "compiler search path")
                if p:
                    return result(p, "system")
        elif idx is not None:
            best = None
            for rel in idx.files:
                if rel == name or rel.endswith("/" + name):
                    if best is None or len(rel) < len(best):
                        best = rel
            tried.append({"dir": idx.workspace, "how": "workspace path suffix"})
            if best:
                return result(idx.abspath(best), "workspace")
    return {"found": False, "path": None, "reason": f"{name!r} was not found in the include paths, the compiler's search list or the workspace", "notes": notes, "tried": tried,
            "fix": "add the folder that contains it to qaulium.cpp-tools.includePaths"}


def include_at(text: str, line: int) -> tuple[str, bool] | None:
    for t in scan(text).tokens:
        if t.kind == "pp" and t.line <= line <= t.line + t.text.count("\n"):
            d, rest = parse_pp(t.text)
            if d in ("include", "include_next", "import"):
                return parse_include(rest)
    return None


# ---------------------------------------------------------------------------------------------- hover


def comment_above(src: str, line: int) -> str:
    sc = scan(src)
    lines = src.split("\n")
    by_start = {c.line: c for c in sc.comments if c.kind == "lc"}
    out: list[str] = []
    ln = line - 1
    while ln >= 1 and ln in by_start and lines[ln - 1].lstrip().startswith("//"):
        out.insert(0, re.sub(r"^\s*//[/!]?<?\s?", "", by_start[ln].text.rstrip()))
        ln -= 1
    if out:
        return "\n".join(out)
    for c in sc.comments:
        if c.kind == "bc" and c.line + c.text.count("\n") == line - 1 and lines[c.line - 1][: c.col - 1].strip() == "":
            body = re.sub(r"^/\*+!?\s?|\s?\*+/$", "", c.text.strip())
            return "\n".join(re.sub(r"^\s*\*\s?", "", ln2) for ln2 in body.split("\n")).strip()
    return ""


def declaration_text(src: str, line: int) -> str:
    lines = src.split("\n")
    out: list[str] = []
    for ln in lines[line - 1: line + 4]:
        out.append(ln.strip())
        if "{" in ln or ";" in ln:
            break
    text = " ".join(out)
    cut = min([text.find(c) for c in ("{", ";") if c in text] or [len(text)])
    return text[:cut].strip()[:300] or lines[line - 1].strip()[:300]


def hover(idx: Index, text: str, path: str, line: int, col: int) -> dict[str, Any]:
    d = definition(idx, text, path, line, col)
    if not d.get("found"):
        return {"found": False, "reason": d.get("reason"), "semantic": False}
    loc = d["locations"][0]
    cur = _rel(idx, path) if path else None
    src = text if loc["relPath"] == cur and text else read_text(loc["path"])
    if src is None:
        return {"found": False, "reason": f"cannot read {loc['path']}", "semantic": False}
    decl = declaration_text(src, loc["line"])
    doc_line, src_lines = loc["line"], src.split(chr(10))
    while doc_line >= 2 and src_lines[doc_line - 2].lstrip().startswith(("template", "[[")):
        doc_line -= 1  # the comment sits above the template header, not between it and the class
    return {"found": True, "name": loc["name"], "kind": loc["kind"], "qname": loc["qname"], "declaration": decl, "documentation": comment_above(src, doc_line),
            "path": loc["path"], "line": loc["line"], "column": loc["column"], "otherCandidates": len(d["locations"]) - 1, "semantic": False, "note": NOTE}


# ---------------------------------------------------------------------------------------------- completion


def _type_of(text: str, var: str) -> str | None:
    pat = re.compile(r"(?<![\w:])([A-Za-z_]\w*(?:::[A-Za-z_]\w*)*)\s*(?:<[^;(){}]*>)?\s*[*&\s]+" + re.escape(var) + r"\s*(?:[;=,)\[({]|$)")
    for m in pat.finditer(text):
        if m.group(1) not in ("return", "else", "delete", "new", "case", "goto", "throw", "and", "or", "not"):
            return m.group(1).split("::")[-1]
    return None


def complete(idx: Index | None, text: str, line: int, col: int, language: str = "cpp", limit: int = 200) -> dict[str, Any]:
    """Best-effort completion: index symbols, keywords and names in the current text. NOT semantic: the
    object's type is guessed from a declaration in the same text, and unknown types list every member."""
    lines = text.split("\n")
    cur = lines[line - 1][: col - 1] if 1 <= line <= len(lines) else ""
    items: dict[str, dict[str, Any]] = {}

    def add(label: str, kind: str, detail: str, source: str) -> None:
        if label not in items:
            items[label] = {"label": label, "kind": kind, "detail": detail, "source": source}

    m = re.search(r"([A-Za-z_]\w*|\))\s*(\.|->)\s*(\w*)$", cur)
    q = re.search(r"([A-Za-z_]\w*)::(\w*)$", cur)
    confidence = "medium"
    if m and idx is not None:
        prefix = m.group(3).lower()
        typ = _type_of(text, m.group(1)) if m.group(1) != ")" else None
        types = {s["qname"] for _, s in idx.all_symbols() if s["kind"] in ("class", "struct", "union") and typ and s["name"] == typ}
        if typ is None and m.group(1) == "this":
            confidence = "low"
        members = [(r, s) for r, s in idx.all_symbols() if s["kind"] in ("member", "method")]
        if types:
            members = [(r, s) for r, s in members if s["container"] in types]
        else:
            confidence = "low"
        for _, s in members:
            if s["name"].lower().startswith(prefix):
                add(s["name"], s["kind"], s["qname"], "index")
        scope = "member"
    elif q and idx is not None:
        prefix = q.group(2).lower()
        for _, s in idx.all_symbols():
            if (s["container"] == q.group(1) or s["container"].endswith("::" + q.group(1))) and s["name"].lower().startswith(prefix):
                add(s["name"], s["kind"], s["qname"], "index")
        scope = "qualified"
    else:
        wm = re.search(r"([A-Za-z_]\w*)$", cur)
        prefix = (wm.group(1) if wm else "").lower()
        if idx is not None:
            for _, s in idx.all_symbols():
                if s["kind"] not in ("member", "method") and s["name"].lower().startswith(prefix):
                    add(s["name"], s["kind"], s["qname"], "index")
        for kw in KEYWORDS_C if language == "c" else KEYWORDS_CPP:
            if kw.startswith(prefix):
                add(kw, "keyword", "keyword", "keyword")
        for t in scan(text).tokens:
            if t.kind == "id" and t.text.lower().startswith(prefix) and t.text.lower() != prefix:
                add(t.text, "identifier", "in this file", "local")
        scope = "general"
    out = sorted(items.values(), key=lambda it: ({"index": 0, "local": 1, "keyword": 2}[it["source"]], it["label"]))
    return {"items": out[:limit], "total": len(out), "scope": scope, "confidence": confidence, "semantic": False,
            "note": "Completion is a lexical guess from the workspace index, keywords and this file's names; it does not know types, inheritance or templates."}
