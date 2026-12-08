"""OpenQASM linter (2 and 3): header, semicolons, declared registers, index ranges, known gates.
Heuristic and line based: it never executes anything and it prefers silence to a false alarm."""

from __future__ import annotations

import bisect
import re
from typing import Any

MAX_CHARS = 2_000_000
MAX_DIAGNOSTICS = 300

#: stdgates.inc (OpenQASM 3), qelib1.inc (OpenQASM 2) and the common Qiskit additions.
STANDARD_GATES = frozenset("""
U CX gphase p x y z h s sdg t tdg sx sxdg rx ry rz cx cy cz cp crx cry crz ch swap ccx cswap cu phase cphase id
u u1 u2 u3 cu1 cu3 csx iswap rxx ryy rzz rzx ecr dcx c3x c4x rccx rc3x
""".split())
_BLOCK_WORDS = frozenset("if else while for gate def defcal box switch case default cal".split())
_KEYWORDS = frozenset("""
OPENQASM include qubit bit qreg creg int uint float angle bool complex const input output let gate def defcal cal extern
if else for while switch case default break continue return end box delay pragma array duration stretch barrier reset
measure opaque durationof
""".split())
_RESERVED_STARTS = _KEYWORDS | {"true", "false"}
_MODIFIER = re.compile(r"^((ctrl|negctrl|inv|pow)\s*(\([^()]*\))?\s*@\s*)+")
_DECL_Q = re.compile(r"^qubit\s*(\[\s*(\w+)\s*\])?\s*(\w+)\s*$")
_DECL_C = re.compile(r"^bit\s*(\[\s*(\w+)\s*\])?\s*(\w+)\s*(=.*)?$", re.S)
_DECL_V2 = re.compile(r"^(qreg|creg)\s+(\w+)\s*\[\s*(\w+)\s*\]\s*$")
_ASSIGN = re.compile(r"^\w+\s*(\[[^\]]*\])?\s*([-+*/%&|^]|<<|>>)?=(?!=)")
_REF = re.compile(r"^\s*([A-Za-z_]\w*)\s*(\[(.*)\])?\s*$", re.S)
_INT = re.compile(r"^[-+]?\d+$")
_GATE_CALL = re.compile(r"^([A-Za-z_]\w*)\s*(\(.*?\))?\s*(.*)$", re.S)


def _d(line: int, col: int, sev: str, msg: str, end_line: int | None = None, end_col: int | None = None) -> dict[str, Any]:
    d: dict[str, Any] = {"line": max(1, line), "column": max(1, col), "severity": sev, "message": msg}
    if end_line is not None and end_col is not None:
        d["endLine"], d["endColumn"] = max(1, end_line), max(1, end_col)
    return d


def lint_text(text: str) -> list[dict[str, Any]]:
    try:
        return _lint(text)
    except Exception as exc:  # never raise on any input
        return [_d(1, 1, "error", f"the OpenQASM linter could not read this text ({type(exc).__name__})")]


def _mask(text: str) -> str:
    """Comments and strings blanked with spaces (newlines and length kept) so offsets still match the source."""
    out = list(text)
    n = len(text)
    i = 0
    while i < n:
        c = text[i]
        if c == "/" and i + 1 < n and text[i + 1] == "/":
            j = text.find("\n", i)
            j = n if j < 0 else j
        elif c == "/" and i + 1 < n and text[i + 1] == "*":
            j = text.find("*/", i + 2)
            j = n if j < 0 else j + 2
        elif c == '"':
            j = i + 1
            while j < n and text[j] not in '"\n':
                j += 1
            j = j + 1 if j < n and text[j] == '"' else j
            for k in range(i + 1, max(i + 1, j - 1)):
                out[k] = " "
            i = j
            continue
        else:
            i += 1
            continue
        for k in range(i, j):
            if out[k] != "\n":
                out[k] = " "
        i = j
    return "".join(out)


def _lint(text: str) -> list[dict[str, Any]]:
    if isinstance(text, bytes):
        text = text.decode("utf-8", "replace")
    if not isinstance(text, str):
        return [_d(1, 1, "error", "the text to lint must be a string")]
    text = text.replace("\r\n", "\n").replace("\r", "\n")
    out: list[dict[str, Any]] = []
    truncated = len(text) > MAX_CHARS
    if truncated:
        cut = text.rfind("\n", 0, MAX_CHARS)
        text = text[: cut if cut > 0 else MAX_CHARS]
        out.append(_d(1, 1, "info", f"the text is longer than {MAX_CHARS} characters: only the first part was checked"))
    if not text.strip():
        return out
    masked = _mask(text)
    starts = [0]
    for m in re.finditer("\n", text):
        starts.append(m.end())

    def pos(off: int) -> tuple[int, int]:
        ln = bisect.bisect_right(starts, off) - 1
        return ln + 1, off - starts[ln] + 1

    # Statement pieces: (start, end, delimiter) with the delimiter one of ; { } or '' at the end of the text.
    pieces: list[tuple[int, int, str]] = []
    begin = 0
    for m in re.finditer(r"[;{}]", masked):
        pieces.append((begin, m.start(), m.group()))
        begin = m.end()
    pieces.append((begin, len(masked), ""))

    # Pass 1: split pieces whose lines run together without a semicolon, and report them.
    stmts: list[tuple[int, str, str]] = []  # (offset of first character, text, delimiter)
    for a, b, delim in pieces:
        seg = masked[a:b]
        if not seg.strip():
            if delim:
                stmts.append((a, "", delim))
            continue
        lines = []
        off = a
        for ln in seg.split("\n"):
            lines.append((off, ln))
            off += len(ln) + 1
        lines = [(o, ln) for o, ln in lines if ln.strip()]
        cur: list[tuple[int, str]] = []
        for idx, (o, ln) in enumerate(lines):
            cur.append((o, ln))
            first = cur[0][1].strip().split(None, 1)[0] if cur[0][1].strip() else ""
            word = re.match(r"[A-Za-z_]\w*", first)
            w = word.group() if word else ""
            last_line = idx == len(lines) - 1
            stripped = ln.rstrip()
            looks_done = bool(stripped) and (stripped[-1].isalnum() or stripped[-1] in "_]\"$") and w not in _BLOCK_WORDS
            if not last_line:
                nxt = lines[idx + 1][1].lstrip()
                if looks_done and nxt and (nxt[0].isalpha() or nxt[0] in "@$_") and not nxt.startswith("in "):
                    endoff = o + len(stripped)
                    out.append(_d(*pos(endoff), "error", "missing ';' at the end of this statement", *pos(endoff)))
                    stmts.append((cur[0][0] + (len(cur[0][1]) - len(cur[0][1].lstrip())), " ".join(x[1].strip() for x in cur), ";"))
                    cur = []
            elif delim in ("}", "") and looks_done and w not in _RESERVED_STARTS - {"measure", "reset", "barrier"}:
                if not (delim == "" and truncated):
                    endoff = o + len(stripped)
                    out.append(_d(*pos(endoff), "error", "missing ';' at the end of this statement", *pos(endoff)))
                    stmts.append((cur[0][0] + (len(cur[0][1]) - len(cur[0][1].lstrip())), " ".join(x[1].strip() for x in cur), ";"))
                    cur = []
        if cur:
            stmts.append((cur[0][0] + (len(cur[0][1]) - len(cur[0][1].lstrip())), " ".join(x[1].strip() for x in cur), delim))
        if delim and not cur and False:
            pass
        if delim in ("{", "}") and (not cur):
            stmts.append((b, "", delim))
    # Pass 2: names defined anywhere.
    user_gates: set[str] = set()
    other_includes = False
    for _o, s, _dl in stmts:
        m = re.match(r"(gate|def|defcal|extern|opaque)\s+([A-Za-z_]\w*)", s)
        if m:
            user_gates.add(m.group(2))
    for m in re.finditer(r'include\s*"([^"]*)"', text):
        if m.group(1) not in ("stdgates.inc", "qelib1.inc"):
            other_includes = True
    # Header.
    first = next(((o, s) for o, s, _d2 in stmts if s.strip()), None)
    if first is not None and not re.match(r"OPENQASM\s+\d+(\.\d+)?\s*$", first[1].strip()):
        out.append(_d(*pos(first[0]), "warning", "missing OPENQASM version header (for example OPENQASM 3.0;)"))
    elif first is None:
        return out
    # Pass 3: registers, gates, indexes.
    qregs: dict[str, int | None] = {}
    cregs: dict[str, int | None] = {}
    other: set[str] = set()
    stack: list[bool] = []  # True: a block whose names are formal (gate, def, defcal)
    pending_formal = False
    for off, s, delim in stmts:
        s = s.strip()
        if len(out) >= MAX_DIAGNOSTICS:
            break
        if s:
            w = (re.match(r"[A-Za-z_]\w*", s) or [""])[0] if re.match(r"[A-Za-z_]\w*", s) else ""
            if delim == "{":
                pending_formal = w in ("gate", "def", "defcal")
            if not any(stack):
                _check_statement(s, off, pos, out, qregs, cregs, other, user_gates, other_includes, delim)
        if delim == "{":
            stack.append(pending_formal)
            pending_formal = False
        elif delim == "}":
            if stack:
                stack.pop()
            else:
                out.append(_d(*pos(off), "error", "'}' without a matching '{'", *pos(off + 1)))
    if stack and not truncated:
        out.append(_d(*pos(len(text)), "error", "'{' is never closed"))
    if len(out) >= MAX_DIAGNOSTICS:
        out = out[:MAX_DIAGNOSTICS]
        out.append(_d(1, 1, "info", f"more than {MAX_DIAGNOSTICS} findings: the rest are not shown"))
    return out


def _size(tok: str | None) -> int | None:
    return int(tok) if tok is not None and tok.isdigit() else None


def _check_statement(s: str, off: int, pos: Any, out: list[dict[str, Any]], qregs: dict, cregs: dict, other: set[str],
                     user_gates: set[str], other_includes: bool, delim: str) -> None:
    def err(msg: str, rel: int = 0, length: int = 1) -> None:
        out.append(_d(*pos(off + rel), "error", msg, *pos(off + rel + max(1, length))))

    def locate(name: str) -> int:
        i = s.find(name)
        return max(0, i)

    # Declarations.
    m = _DECL_V2.match(s)
    if m:
        (qregs if m.group(1) == "qreg" else cregs)[m.group(2)] = _size(m.group(3))
        return
    m = _DECL_Q.match(s)
    if m:
        qregs[m.group(3)] = _size(m.group(2)) if m.group(1) else 1
        return
    m = _DECL_C.match(s)
    if m:
        cregs[m.group(3)] = _size(m.group(2)) if m.group(1) else 1
        if m.group(4):
            _check_measure(m.group(4), s, locate, err, qregs, cregs, other)
        return
    word = re.match(r"[A-Za-z_]\w*", s)
    w = word.group() if word else ""
    if w in ("let", "input", "output", "const", "int", "uint", "float", "angle", "bool", "complex", "duration", "stretch", "array"):
        m2 = re.search(r"([A-Za-z_]\w*)\s*(=|$)", re.sub(r"\[[^\]]*\]", "", s)[len(w):])
        if m2:
            other.add(m2.group(1))
        return
    # Peel `if (...)`, `while (...)` and `else` off the front.
    while True:
        m = re.match(r"(if|while)\s*\(", s)
        if m:
            depth, i = 1, m.end()
            while i < len(s) and depth:
                depth += (s[i] == "(") - (s[i] == ")")
                i += 1
            if depth:
                return
            s = s[i:].strip()
            continue
        if s.startswith("else") and (len(s) == 4 or not (s[4].isalnum() or s[4] == "_")):
            s = s[4:].strip()
            continue
        break
    if not s:
        return
    word = re.match(r"[A-Za-z_]\w*", s)
    w = word.group() if word else ""
    if w in ("measure", "reset", "barrier"):
        if w == "measure":
            _check_measure(s, s, locate, err, qregs, cregs, other)
        else:
            for part in s[len(w):].split(","):
                if part.strip():
                    _check_ref(part, "qubit", locate, err, qregs, cregs, other)
        return
    if "measure" in s and "=" in s:
        _check_measure(s[s.index("="):], s, locate, err, qregs, cregs, other)
        return
    if not w or w in _RESERVED_STARTS or _ASSIGN.match(s) or s.startswith(("{", "}")):
        return
    body = _MODIFIER.sub("", s)
    m = _GATE_CALL.match(body)
    if not m:
        return
    name, _params, rest = m.group(1), m.group(2), m.group(3).strip()
    if not rest:
        return  # a subroutine call or a bare expression
    if name in _RESERVED_STARTS:
        return
    if name not in STANDARD_GATES and name not in user_gates and not other_includes:
        err(f"unknown gate '{name}' (not in the standard gate set and not defined with 'gate' in this file)", locate(name), len(name))
    for part in _split_operands(rest):
        _check_ref(part, "qubit", locate, err, qregs, cregs, other)


def _split_operands(rest: str) -> list[str]:
    parts, depth, cur = [], 0, []
    for ch in rest:
        depth += (ch == "[") - (ch == "]")
        if ch == "," and depth == 0:
            parts.append("".join(cur))
            cur = []
        else:
            cur.append(ch)
    parts.append("".join(cur))
    return [p for p in parts if p.strip()]


def _check_measure(frag: str, s: str, locate: Any, err: Any, qregs: dict, cregs: dict, other: set[str]) -> None:
    m = re.search(r"measure\s+([^;>]+?)\s*(->\s*(.+))?$", frag if "measure" in frag else s, re.S)
    if not m:
        return
    _check_ref(m.group(1), "qubit", locate, err, qregs, cregs, other)
    if m.group(3):
        _check_ref(m.group(3), "bit", locate, err, qregs, cregs, other)


def _check_ref(part: str, kind: str, locate: Any, err: Any, qregs: dict, cregs: dict, other: set[str]) -> None:
    part = part.strip()
    if part.startswith("$"):
        return
    m = _REF.match(part)
    if not m:
        return
    name, idx = m.group(1), m.group(3)
    want, wrong = (qregs, cregs) if kind == "qubit" else (cregs, qregs)
    if name in want:
        size = want[name]
    elif name in wrong:
        err(f"'{name}' is a {'bit' if kind == 'qubit' else 'qubit'} register, but a {kind} is needed here", locate(name), len(name))
        return
    elif name in other:
        return
    else:
        err(f"'{name}' is not a declared {kind} register", locate(name), len(name))
        return
    if size is None or idx is None:
        return
    nums = [x.strip() for x in idx.split(":")]
    if not all(_INT.match(x) for x in nums if x):
        return
    for x in nums:
        if x and not -size <= int(x) < size:
            err(f"index {int(x)} is out of range for {kind} register '{name}' of size {size}", locate(name), len(name))
            return
