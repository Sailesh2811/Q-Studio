"""A C/C++ lexer that knows what is code and what is not: comments, strings, character and raw-string
literals and preprocessor lines are recognised, so a name inside them is never mistaken for code.

It is lexical only (no macro expansion, no semantic analysis). It never raises: any text, including random
bytes, produces some token list."""

from __future__ import annotations

import re
from bisect import bisect_right
from dataclasses import dataclass

# Order matters: the first alternative that matches at a position wins.
_TOKEN = re.compile(
    r"""
    (?P<ws>[ \t\r\f\v]+|\\\r?\n)
  | (?P<nl>\n)
  | (?P<lc>//(?:\\\r?\n|[^\n])*)
  | (?P<bc>/\*.*?(?:\*/|\Z))
  | (?P<raw>(?:u8|u|U|L)?R"(?P<delim>[^()\\\s"]{0,16})\(.*?\)(?P=delim)")
  | (?P<str>(?:u8|u|U|L)?"(?:\\.|[^"\\\n])*(?:"|(?=\n)|\Z))
  | (?P<chr>(?:u8|u|U|L)?'(?:\\.|[^'\\\n])*(?:'|(?=\n)|\Z))
  | (?P<num>\.?[0-9](?:[eEpP][+-]|[0-9A-Za-z_.]|'(?=[0-9A-Fa-f]))*)
  | (?P<id>[A-Za-z_\u0080-\U0010ffff][A-Za-z0-9_\u0080-\U0010ffff]*)
  | (?P<op>::|->\*?|\.\*|\.\.\.|<<=|>>=|<=>|<<|>>|<=|>=|==|!=|&&|\|\||\+\+|--|[-+*/%&|^]=|.)
    """,
    re.S | re.X,
)


@dataclass(slots=True)
class Tok:
    kind: str  # id, num, str, chr, op, pp
    text: str
    pos: int
    line: int
    col: int


def _line_starts(text: str) -> list[int]:
    starts = [0]
    i = text.find("\n")
    while i != -1:
        starts.append(i + 1)
        i = text.find("\n", i + 1)
    return starts


@dataclass
class Scan:
    tokens: list[Tok]  # code tokens (no comments, no whitespace); preprocessor lines are one "pp" token each
    comments: list[Tok]  # kind "lc" or "bc"
    starts: list[int]
    text: str

    def locate(self, pos: int) -> tuple[int, int]:
        i = bisect_right(self.starts, pos) - 1
        return i + 1, pos - self.starts[i] + 1


def scan(text: str) -> Scan:
    """Tokenise ``text``. Lines and columns are 1-based; a column counts characters."""
    starts = _line_starts(text)
    toks: list[Tok] = []
    comments: list[Tok] = []
    pos, n = 0, len(text)
    at_line_start = True
    match = _TOKEN.match
    while pos < n:
        m = match(text, pos)
        if m is None:  # cannot happen ('.' matches anything but a lone surrogate-free gap), but never loop
            pos += 1
            continue
        kind = m.lastgroup
        if kind == "delim":
            kind = "raw"
        end = m.end()
        if kind == "ws":
            pos = end
            continue
        if kind == "nl":
            at_line_start = True
            pos = end
            continue
        line = bisect_right(starts, pos)
        col = pos - starts[line - 1] + 1
        if kind in ("lc", "bc"):
            comments.append(Tok(kind, m.group(), pos, line, col))
            pos = end
            continue
        if kind == "op" and m.group() == "#" and at_line_start:
            # A preprocessor directive: the rest of the logical line, comments inside it removed.
            e = pos + 1
            while True:
                nxt = match(text, e)
                if nxt is None or nxt.lastgroup == "nl":
                    break
                if nxt.lastgroup == "bc" and "\n" in nxt.group():
                    comments.append(Tok("bc", nxt.group(), e, bisect_right(starts, e), e - starts[bisect_right(starts, e) - 1] + 1))
                e = nxt.end()
                if e >= n:
                    break
            body = text[pos:e]
            toks.append(Tok("pp", body, pos, line, col))
            pos = e
            continue
        at_line_start = False
        if kind in ("str", "raw"):
            toks.append(Tok("str", m.group(), pos, line, col))
        else:
            toks.append(Tok(kind or "op", m.group(), pos, line, col))
        pos = end
    return Scan(toks, comments, starts, text)


_PP = re.compile(r"#\s*(\w+)\s*(.*)", re.S)
_DEFINE = re.compile(r"([A-Za-z_]\w*)(\(([^)]*)\))?")
_INCLUDE = re.compile(r'\s*(?:"([^"\n]+)"|<([^>\n]+)>)')


def parse_pp(body: str) -> tuple[str, str]:
    """(directive, rest) of a preprocessor token, comments and continuation lines flattened."""
    flat = re.sub(r"/\*.*?\*/", " ", body, flags=re.S)
    flat = re.sub(r"//[^\n]*", "", flat)
    flat = flat.replace("\\\r\n", " ").replace("\\\n", " ")
    m = _PP.match(flat)
    if not m:
        return "", ""
    return m.group(1), m.group(2).strip()


def parse_define(rest: str) -> tuple[str, str] | None:
    m = _DEFINE.match(rest)
    if not m:
        return None
    return m.group(1), (m.group(2) or "")


def parse_include(rest: str) -> tuple[str, bool] | None:
    """(name, is_angle) for the argument of #include / #include_next."""
    m = _INCLUDE.match(rest)
    if not m:
        return None
    return (m.group(1), False) if m.group(1) is not None else (m.group(2), True)


def code_identifiers(sc: Scan):
    """Every identifier occurrence that is code: outside comments and literals, including identifiers in
    preprocessor lines (macro names in #if, #define bodies) but not the directive word or #include operands."""
    for t in sc.tokens:
        if t.kind == "id":
            yield t
        elif t.kind == "pp":
            directive, rest = parse_pp(t.text)
            if directive in ("include", "include_next", "import", "pragma", "error", "warning", "line"):
                continue
            # offset of ``rest`` inside the raw token is unreliable after flattening: rescan the raw text
            sub = scan(t.text[1:])
            first = True
            for s in sub.tokens:
                if s.kind != "id":
                    continue
                if first:
                    first = False  # the directive word
                    continue
                line = t.line + t.text.count("\n", 0, s.pos + 1)
                nl = t.text.rfind("\n", 0, s.pos + 1)
                col = (s.pos + 1 + 1) + t.col - 1 if nl == -1 else s.pos + 1 - nl
                yield Tok("id", s.text, t.pos + 1 + s.pos, line, col)
