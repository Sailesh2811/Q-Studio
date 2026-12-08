"""OpenQASM formatter: indent by block depth, one statement per line, comma spacing, comments kept."""

from __future__ import annotations

MAX_CHARS = 2_000_000
_EXPR_BEFORE_BRACE = "=,({"


def format_text(text: str) -> str:
    text = text.replace("\r\n", "\n").replace("\r", "\n")
    if len(text) > MAX_CHARS or not text.strip():
        return "" if not text.strip() else text
    out: list[str] = []
    depth = 0
    buf: list[str] = []
    ws = False
    comma = False
    expr = 0
    pending: list[str] = []  # comments met in the middle of a statement
    last_end_line = -1  # source line on which the last emitted line ended (for trailing comments)
    blank_pending = False
    line_no = 0
    n = len(text)
    i = 0

    def ind() -> str:
        return "    " * depth

    def flush_pending() -> None:
        for c in pending:
            out.append(ind() + c)
        pending.clear()

    def emit(s: str) -> None:
        nonlocal blank_pending, last_end_line
        if blank_pending and out and out[-1] != "":
            out.append("")
        blank_pending = False
        flush_pending()
        out.append(ind() + s)
        last_end_line = line_no

    def take() -> str:
        nonlocal ws, comma
        s = "".join(buf)
        buf.clear()
        ws = comma = False
        return s

    def add(c: str) -> None:
        nonlocal ws, comma
        if buf and (comma or ws):
            buf.append(" ")
        buf.append(c)
        ws = comma = False

    while i < n:
        c = text[i]
        if c == "\n":
            line_no += 1
            j = i + 1
            while j < n and text[j] in " \t":
                j += 1
            if j < n and text[j] == "\n" and not buf:
                blank_pending = True
            if buf:
                ws = True
            i += 1
            continue
        if c in " \t":
            if buf:
                ws = True
            i += 1
            continue
        if not buf and (text.startswith(("#pragma", "@"), i) or (text.startswith("pragma", i) and (i + 6 >= n or not (text[i + 6].isalnum() or text[i + 6] == "_")))):
            j = text.find("\n", i)
            j = n if j < 0 else j
            emit(text[i:j].rstrip())
            i = j
            continue
        if text.startswith("//", i):
            j = text.find("\n", i)
            j = n if j < 0 else j
            cm = text[i:j].rstrip()
            if not buf and out and last_end_line == line_no and not pending:
                out[-1] += "  " + cm
            elif buf:
                pending.append(cm)
            else:
                emit(cm)
            i = j
            continue
        if text.startswith("/*", i):
            j = text.find("*/", i + 2)
            cm = text[i:n].rstrip() + " */" if j < 0 else text[i : j + 2]
            j = n if j < 0 else j + 2
            parts = [p.rstrip() for p in cm.split("\n")]
            if not buf and out and last_end_line == line_no and len(parts) == 1 and not pending:
                out[-1] += "  " + parts[0]
            elif buf:
                pending.append("\n".join(parts))
            else:
                emit(parts[0])
                out.extend(parts[1:])
            line_no += cm.count("\n")
            if not buf:
                last_end_line = line_no
            i = j
            continue
        if c == '"':
            j = i + 1
            while j < n and text[j] not in '"\n':
                j += 1
            if j < n and text[j] == '"':
                add(text[i : j + 1])
                i = j + 1
            else:  # no closing quote on this line: the rest of the line stays as written, on a line of its own
                add(text[i:j].rstrip())
                emit(take())
                i = j
            continue
        if c == ",":
            ws = False
            buf.append(",")
            comma = True
            i += 1
            continue
        if c == ";":
            ws = comma = False
            emit(take() + ";")
            i += 1
            continue
        if c == "{":
            head = "".join(buf).rstrip()
            if expr or (head and head[-1] in _EXPR_BEFORE_BRACE):
                add("{")
                expr += 1
                i += 1
                continue
            head = take()
            if head.startswith("else") and out and out[-1] == ind() + "}":
                flush_pending()
                out[-1] = ind() + "} " + head + " {"
            else:
                emit((head + " {") if head else "{")
            depth += 1
            i += 1
            continue
        if c == "}":
            if expr:
                expr -= 1
                add("}")
                i += 1
                continue
            if buf:
                emit(take())
            depth = max(0, depth - 1)
            emit("}")
            i += 1
            continue
        add(c)
        i += 1
    if buf:
        emit(take())
    flush_pending()
    while out and out[-1] == "":
        out.pop()
    return "\n".join(out) + "\n"
