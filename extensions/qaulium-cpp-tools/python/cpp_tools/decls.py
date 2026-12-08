"""A tolerant declaration extractor for C and C++.

It walks the code tokens of ``scanner.scan`` with a small state machine (scope stack plus the tokens of the
declaration being read) and records functions, methods, classes, structs, unions, enums, enumerators,
typedefs and aliases, namespaces, variables, members and macros, with their positions. Function bodies are
skipped. It does not preprocess, expand macros or resolve types, so the result is a *lexical* index: good
for navigation, not a substitute for a compiler front end. It never raises on any input."""

from __future__ import annotations

from typing import Any

from .scanner import Scan, Tok, parse_define, parse_include, parse_pp, scan

TYPE_KW = {"class", "struct", "union"}
BASIC = {"void", "int", "char", "short", "long", "float", "double", "signed", "unsigned", "bool", "wchar_t", "auto", "char8_t", "char16_t", "char32_t", "_Bool", "size_t"}
NOT_NAME = BASIC | {
    "if", "while", "for", "switch", "sizeof", "alignas", "alignof", "decltype", "__attribute__", "__declspec", "noexcept", "throw",
    "requires", "static_assert", "_Static_assert", "__asm__", "asm", "typeof", "__typeof__", "_Alignas", "return", "catch", "defined",
    "typedef", "using", "const", "volatile", "static", "extern", "inline", "register", "constexpr", "consteval", "constinit", "explicit",
    "virtual", "friend", "template", "typename", "operator", "new", "delete", "case", "default", "goto", "else", "do", "try", "this",
    "public", "private", "protected", "namespace", "enum", "class", "struct", "union", "final", "override", "mutable", "thread_local",
    "export", "import", "module", "nullptr", "true", "false", "__extension__", "_Noreturn", "__cdecl", "__stdcall", "__fastcall",
}
ACCESS = {"public", "private", "protected"}
SKIP_STMT = {"return", "goto", "break", "continue", "static_assert", "_Static_assert", "delete", "throw", "co_return"}
_OPEN, _CLOSE = {"(": ")", "[": "]", "{": "}"}, {")", "]", "}"}


def _is_id(t: Tok) -> bool:
    return t.kind == "id"


def _strip_prefix(buf: list[Tok]) -> list[Tok]:
    """Remove leading ``template<...>`` headers and ``[[...]]`` attributes."""
    i = 0
    while i < len(buf):
        if buf[i].text == "template" and i + 1 < len(buf) and buf[i + 1].text == "<":
            depth, j = 0, i + 1
            while j < len(buf):
                tx = buf[j].text
                if tx == "<":
                    depth += 1
                elif tx == ">":
                    depth -= 1
                elif tx == ">>":
                    depth -= 2
                elif tx == "(":
                    # skip default arguments with parentheses
                    d2 = 1
                    j += 1
                    while j < len(buf) and d2:
                        d2 += (buf[j].text == "(") - (buf[j].text == ")")
                        j += 1
                    continue
                j += 1
                if depth <= 0:
                    break
            i = j
            continue
        if buf[i].text == "[" and i + 1 < len(buf) and buf[i + 1].text == "[":
            j = i + 2
            while j + 1 < len(buf) and not (buf[j].text == "]" and buf[j + 1].text == "]"):
                j += 1
            i = j + 2
            continue
        break
    return buf[i:]


def _top_level(tb: list[Tok]) -> list[tuple[int, Tok]]:
    """(index, token) for tokens at bracket depth 0 (the brackets themselves are included)."""
    out, depth = [], 0
    for i, t in enumerate(tb):
        if t.kind == "op" and t.text in _OPEN:
            if depth == 0:
                out.append((i, t))
            depth += 1
        elif t.kind == "op" and t.text in _CLOSE:
            depth = max(0, depth - 1)
            if depth == 0:
                out.append((i, t))
        elif depth == 0:
            out.append((i, t))
    return out


def _find_function(tb: list[Tok]) -> dict[str, Any] | None:
    depth = 0
    for idx, t in enumerate(tb):
        if t.kind != "op":
            continue
        if t.text == "(" and depth == 0 and idx > 0:
            nxt = tb[idx + 1].text if idx + 1 < len(tb) else ""
            prev = tb[idx - 1]
            if nxt in ("*", "&", "^") or (nxt == "(" and prev.text in BASIC):
                depth += 1
                continue  # a function-pointer declarator, not a function
            if prev.text == "operator" and idx + 2 < len(tb) and tb[idx + 1].text == ")" and tb[idx + 2].text == "(":
                return {"name": "operator()", "qual": "", "start": idx - 1, "name_idx": idx - 1, "paren": idx + 2, "typed": idx - 1 > 0}
            name, start = None, idx
            name_idx = idx - 1
            if _is_id(prev) and prev.text not in NOT_NAME:
                name, start = prev.text, idx - 1
                if start >= 1 and tb[start - 1].text == "~":
                    name, start = "~" + name, start - 1
                # operator bool(), operator new(...)
                for back in range(1, 4):
                    if start - back >= 0 and tb[start - back].text == "operator":
                        name, start = "operator " + " ".join(x.text for x in tb[start - back + 1: idx]), start - back
                        name_idx = start
                        break
            elif prev.kind == "op":
                for back in range(1, 4):
                    if idx - back - 1 >= 0 and tb[idx - back - 1].text == "operator":
                        name = "operator" + "".join(x.text for x in tb[idx - back: idx])
                        start = idx - back - 1
                        name_idx = start
                        break
            if name is not None:
                qual: list[str] = []
                s = start
                while s >= 2 and tb[s - 1].text == "::":
                    if _is_id(tb[s - 2]):
                        qual.insert(0, tb[s - 2].text)
                        s -= 2
                    elif tb[s - 2].text == ">":
                        d, k = 0, s - 2
                        while k >= 0:
                            d += (tb[k].text == ">") - (tb[k].text == "<")
                            if d == 0:
                                break
                            k -= 1
                        if k >= 1 and _is_id(tb[k - 1]):
                            qual.insert(0, tb[k - 1].text)
                            s = k - 1
                        else:
                            break
                    else:
                        break
                return {"name": name, "qual": "::".join(qual), "start": s, "name_idx": name_idx, "paren": idx, "typed": s > 0 or bool(qual)}
        if t.text in _OPEN:
            depth += 1
        elif t.text in _CLOSE:
            depth = max(0, depth - 1)
    return None


class _Parser:
    def __init__(self, sc: Scan) -> None:
        self.sc = sc
        self.toks = sc.tokens
        self.syms: list[dict[str, Any]] = []
        self.includes: list[dict[str, Any]] = []
        self.scopes: list[dict[str, Any]] = []
        self.tail: dict[str, Any] | None = None

    # -- helpers -------------------------------------------------------------------------------------------

    def container(self) -> str:
        for s in reversed(self.scopes):
            if s["kind"] in ("namespace", "class", "struct", "union", "enum"):
                return s["qname"]
        return ""

    def in_type(self) -> dict[str, Any] | None:
        for s in reversed(self.scopes):
            if s["kind"] in ("class", "struct", "union"):
                return s
            if s["kind"] in ("namespace", "enum"):
                return None
        return None

    def add(self, name: str, kind: str, tok: Tok, *, decl: bool = False, qual: str = "", extra: dict[str, Any] | None = None) -> dict[str, Any]:
        cont = self.container()
        if qual:
            cont = f"{cont}::{qual}" if cont else qual
        qname = f"{cont}::{name}" if cont else name
        sym = {"name": name, "qname": qname, "kind": kind, "line": tok.line, "col": tok.col, "container": cont, "decl": decl}
        if extra:
            sym.update(extra)
        self.syms.append(sym)
        return sym

    def skip_braces(self, i: int) -> int:
        """``i`` indexes a ``{``; returns the index of its matching ``}`` (or the last token)."""
        depth, n = 0, len(self.toks)
        while i < n:
            t = self.toks[i]
            if t.kind == "op":
                if t.text == "{":
                    depth += 1
                elif t.text == "}":
                    depth -= 1
                    if depth == 0:
                        return i
            i += 1
        return n - 1

    # -- the walk ------------------------------------------------------------------------------------------

    def run(self) -> None:
        toks, n = self.toks, len(self.toks)
        buf: list[Tok] = []
        pdepth = 0
        i = 0
        while i < n:
            t = toks[i]
            if t.kind == "pp":
                self.directive(t)
                i += 1
                continue
            if t.kind != "op":
                buf.append(t)
                i += 1
                continue
            x = t.text
            scope = self.scopes[-1] if self.scopes else None
            if x == "(" or x == "[":
                pdepth += 1
            elif x == ")" or x == "]":
                pdepth = max(0, pdepth - 1)
            if pdepth > 0 and x not in ("{", "}"):
                buf.append(t)
            elif scope is not None and scope["kind"] == "enum" and x in (",", "}", "{"):
                if x == "{":
                    i = self.skip_braces(i)
                    buf.append(t)
                elif x == ",":
                    self.enumerator(buf, scope)
                    buf = []
                else:
                    self.enumerator(buf, scope)
                    buf = []
                    self.pop(t)
            elif x == ";":
                self.statement(buf)
                buf = []
                self.tail = None
            elif x == "{":
                if pdepth > 0:  # a brace inside parentheses: a lambda or compound literal; keep as one blob
                    j = self.skip_braces(i)
                    buf.append(t)
                    i = j
                else:
                    buf, i = self.open_brace(buf, i)
            elif x == "}":
                pdepth = 0
                buf = []
                self.pop(t)
            elif x == ":" and len(buf) == 1 and buf[0].text in ACCESS:
                buf = []
            elif x == ":" and len(buf) == 1 and buf[0].kind == "id" and buf[0].text in ("signals", "slots", "Q_SIGNALS", "Q_SLOTS", "default"):
                buf = []
            else:
                buf.append(t)
            i += 1
        # EOF: close what is open so ``endLine`` is set
        while self.scopes:
            self.pop(toks[-1] if toks else None)

    def pop(self, t: Tok | None) -> None:
        if not self.scopes:
            return
        s = self.scopes.pop()
        if s.get("sym") is not None and t is not None:
            s["sym"]["endLine"] = t.line
        if s["kind"] in ("class", "struct", "union", "enum"):
            self.tail = {"typedef": s.get("typedef", False), "kind": s["kind"], "qname": s["qname"]}

    def directive(self, t: Tok) -> None:
        d, rest = parse_pp(t.text)
        if d == "define":
            r = parse_define(rest)
            if r:
                name, params = r
                # column of the name inside the directive's first line
                first = t.text.split("\n", 1)[0]
                off = first.find(name)
                tok = Tok("id", name, t.pos, t.line, t.col + (off if off >= 0 else 1))
                self.add(name, "macro", tok, extra={"params": params})
        elif d in ("include", "include_next", "import"):
            r = parse_include(rest)
            if r:
                self.includes.append({"name": r[0], "angle": r[1], "line": t.line})

    def enumerator(self, buf: list[Tok], scope: dict[str, Any]) -> None:
        for t in buf:
            if t.kind == "id" and t.text not in NOT_NAME:
                self.add(t.text, "enumerator", t)
                return
            if t.kind == "op" and t.text in ("[", "("):
                return

    def open_brace(self, buf: list[Tok], i: int) -> tuple[list[Tok], int]:
        tb = _strip_prefix(buf)
        words = [t.text for t in tb]
        top = _top_level(tb)
        top_words = [t.text for _, t in top]
        self.tail = None
        if not tb:
            return [], self.skip_braces(i)
        if "namespace" in words[:3] and "(" not in top_words and "=" not in top_words:
            k = words.index("namespace")
            names = [t.text for t in tb[k + 1:] if t.kind == "id" and t.text not in ("inline",)]
            ids = [t for t in tb[k + 1:] if t.kind == "id"]
            nm = "::".join(names)
            sym = None
            if nm:
                sym = self.add(ids[-1].text if len(names) == 1 else nm, "namespace", ids[0])
            self.scopes.append({"kind": "namespace", "qname": (self.container() + "::" if self.container() else "") + nm if nm else self.container(), "sym": sym})
            return [], i
        if words and words[0] == "extern" and any(t.kind == "str" for t in tb) and "(" not in top_words:
            self.scopes.append({"kind": "extern", "qname": ""})
            return [], i
        if "=" in top_words and "enum" not in words:
            return buf + [self.toks[i]], self.skip_braces(i)
        if "enum" in top_words and "(" not in top_words:
            k = top_words.index("enum")
            name_tok = None
            for t in tb[k + 1:]:
                if t.text == ":":
                    break
                if t.kind == "id" and t.text not in ("class", "struct", "final") and name_tok is None:
                    name_tok = t
                if t.text == "[":
                    break
            sym = self.add(name_tok.text, "enum", name_tok) if name_tok else None
            q = self.container()
            if name_tok:
                q = f"{q}::{name_tok.text}" if q else name_tok.text
            self.scopes.append({"kind": "enum", "qname": q, "sym": sym, "typedef": "typedef" in words[:1]})
            return [], i
        kw = next((j for j, w in enumerate(top_words) if w in TYPE_KW), None)
        first_paren = top_words.index("(") if "(" in top_words else None
        colon = top_words.index(":") if ":" in top_words else None
        if kw is not None and (first_paren is None or (colon is not None and colon < first_paren)):
            j = kw + 1
            name_tok = None
            while j < len(tb):
                t = tb[j]
                if t.text in (":", "<", "final") or (t.text == "{"):
                    break
                if t.text in ("[", "("):
                    d, j = 0, j
                    while j < len(tb):
                        d += (tb[j].text in ("[", "(")) - (tb[j].text in ("]", ")"))
                        j += 1
                        if d == 0:
                            break
                    continue
                if t.kind == "id" and t.text not in NOT_NAME:
                    name_tok = t
                j += 1
            kind = top_words[kw]
            qual = ""
            if name_tok is not None:
                # struct A::B { : the qualifier is the identifiers before ::
                idx = tb.index(name_tok)
                if idx >= 2 and tb[idx - 1].text == "::" and _is_id(tb[idx - 2]):
                    qual = tb[idx - 2].text
            sym = self.add(name_tok.text, kind, name_tok, qual=qual) if name_tok else None
            q = self.container()
            if name_tok:
                q = f"{q}::{qual + '::' if qual else ''}{name_tok.text}" if q else f"{qual + '::' if qual else ''}{name_tok.text}"
            self.scopes.append({"kind": kind, "qname": q, "name": name_tok.text if name_tok else "", "sym": sym, "typedef": words[0] == "typedef"})
            return [], i
        if first_paren is not None:
            f = _find_function(tb)
            if f is not None and f["typed"] or (f is not None and self.in_type() is not None):
                # constructor initialiser list: ``X::X() : a(1), b{2} {``; a brace after an identifier belongs to the list
                after = top[[k for k, (idx, _) in enumerate(top) if idx == f["paren"]][0] + 1:] if any(idx == f["paren"] for idx, _ in top) else []
                prev = tb[-1]
                if any(t.text == ":" for _, t in after) and (prev.kind == "id" or prev.text == ">"):
                    return buf + [self.toks[i]], self.skip_braces(i)
                name_tok = tb[f["name_idx"]]
                scope_t = self.in_type()
                kind = "method" if (f["qual"] or scope_t is not None) else "function"
                sym = self.add(f["name"], kind, name_tok, qual=f["qual"])
                end = self.skip_braces(i)
                sym["endLine"] = self.toks[end].line
                return [], end
            # a function-looking thing without a type before it (a macro invocation) followed by a block
            return [], self.skip_braces(i)
        last = tb[-1]
        if last.kind == "id" and last.text not in NOT_NAME and len(tb) >= 2:
            return buf + [self.toks[i]], self.skip_braces(i)  # ``int a{3};`` / ``std::vector<int> v{1, 2};``
        # an unknown block: skip it
        return [], self.skip_braces(i)

    # -- statements ending in ';' ---------------------------------------------------------------------------

    def statement(self, buf: list[Tok]) -> None:
        tb = _strip_prefix(buf)
        if not tb:
            return
        words = [t.text for t in tb]
        top = _top_level(tb)
        top_words = [t.text for _, t in top]
        if self.tail is not None:
            self.declarators(tb, "typedef" if self.tail["typedef"] else None)
            return
        w0 = words[0]
        if w0 in SKIP_STMT or w0 == "friend" or (w0 == "extern" and len(tb) <= 2) or (w0 == "using" and len(words) > 1 and words[1] == "namespace"):
            return
        if w0 == "typedef" or "typedef" in words[:3]:
            self.typedef(tb)
            return
        if w0 == "using":
            if len(tb) >= 4 and tb[2].text == "=" and tb[1].kind == "id":
                self.add(tb[1].text, "typedef", tb[1])
            return
        if w0 == "namespace":
            return
        kw = next((j for j, w in enumerate(top_words) if w in TYPE_KW or w == "enum"), None)
        if kw is not None and "(" not in top_words and "=" not in top_words:
            ids = [t for t in tb[kw + 1:] if t.kind == "id" and t.text not in ("class", "struct", "final")]
            if len(ids) == 1 and len(tb) - kw <= 3 + (top_words[kw + 1] in ("class", "struct") if kw + 1 < len(top_words) else 0):
                self.add(ids[0].text, top_words[kw] if top_words[kw] != "enum" else "enum", ids[0], decl=True)
                return
        f = _find_function(tb)
        in_type = self.in_type()
        if f is not None and (f["typed"] or (in_type is not None and (f["name"] == in_type.get("name") or f["name"].startswith("~")))):
            name_tok = tb[f["name_idx"]]
            kind = "method" if (f["qual"] or in_type is not None) else "function"
            self.add(f["name"], kind, name_tok, decl=True, qual=f["qual"])
            return
        if "(" in top_words:
            # a function-pointer variable: type (*name)(args)
            for k in range(len(tb) - 3):
                if tb[k].text == "(" and tb[k + 1].text in ("*", "^") and _is_id(tb[k + 2]) and tb[k + 3].text == ")":
                    self.add(tb[k + 2].text, "member" if in_type else "variable", tb[k + 2], decl=True)
                    return
            return  # a macro invocation or something we do not understand: ignore
        self.declarators(tb, None)

    def typedef(self, tb: list[Tok]) -> None:
        # typedef int (*fn)(int);  typedef struct Foo Foo_t;  typedef int arr_t[4];
        for k in range(len(tb) - 3):
            if tb[k].text == "(" and tb[k + 1].text in ("*", "^") and _is_id(tb[k + 2]):
                self.add(tb[k + 2].text, "typedef", tb[k + 2])
                return
        self.declarators(tb[1:] if tb[0].text == "typedef" else tb, "typedef")

    def declarators(self, tb: list[Tok], force_kind: str | None) -> None:
        """Names declared by ``type a, *b = 1, c[3];``. For ``force_kind == "typedef"`` they are typedef names."""
        chunks: list[list[Tok]] = [[]]
        depth = 0
        for t in tb:
            if t.kind == "op":
                if t.text in _OPEN or t.text == "<":
                    depth += 1
                elif t.text in _CLOSE or t.text == ">":
                    depth = max(0, depth - 1)
                elif t.text == ">>":
                    depth = max(0, depth - 2)
                elif t.text == "," and depth == 0:
                    chunks.append([])
                    continue
            chunks[-1].append(t)
        in_type = self.in_type()
        for ci, ch in enumerate(chunks):
            name = None
            d = 0
            for t in ch:
                if t.kind == "op" and t.text in ("=", ":") and d == 0:
                    break
                if t.kind == "op" and t.text in ("[", "{", "("):
                    if t.text != "(":
                        break
                    d += 1
                elif t.kind == "op" and t.text == ")":
                    d = max(0, d - 1)
                elif t.kind == "id" and t.text not in NOT_NAME and d == 0:
                    name = t
            if name is None:
                continue
            others = [t for t in ch if t is not name]
            if ci == 0 and not others and force_kind is None and self.tail is None:
                continue  # a lone identifier: not a declaration
            if ci == 0 and self.tail is None and force_kind is None and ch.index(name) == 0 and all(t.kind != "id" for t in others):
                continue
            kind = force_kind or ("member" if in_type is not None else "variable")
            self.add(name.text, kind, name, decl="extern" in [t.text for t in tb[:2]])


def index_text(text: str) -> dict[str, Any]:
    """Symbols and includes of one file's text. ``{"symbols": [...], "includes": [...]}``"""
    sc = scan(text)
    p = _Parser(sc)
    try:
        p.run()
    except Exception as exc:  # noqa: BLE001 - a parser bug must not take the whole index down; it is reported
        return {"symbols": p.syms, "includes": p.includes, "error": f"{type(exc).__name__}: {exc}"}
    return {"symbols": p.syms, "includes": p.includes}
