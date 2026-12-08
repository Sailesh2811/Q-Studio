"""Markdown formatter: trailing whitespace, blank lines around headings and list starts, one final newline.
Fenced code blocks and front matter are copied verbatim."""

from __future__ import annotations

import re

MAX_CHARS = 2_000_000
_HEADING = re.compile(r"^ {0,3}#{1,6}(\s|$)")
_LIST = re.compile(r"^ {0,3}([-*+]|\d{1,9}[.)])\s+\S")
_HR = re.compile(r"^ {0,3}([-*_])( *\1){2,} *$")
_FENCE = re.compile(r"^ {0,3}(`{3,}|~{3,})")


def _is_list(line: str) -> bool:
    return bool(_LIST.match(line)) and not _HR.match(line)


def format_text(text: str) -> str:
    text = text.replace("\r\n", "\n").replace("\r", "\n")
    if len(text) > MAX_CHARS or not text.strip():
        return "" if not text.strip() else text
    lines = text.split("\n")
    while lines and not lines[0].strip():
        lines.pop(0)
    out: list[str] = []
    verbatim: set[int] = set()  # indexes in out that must not be touched
    fence: tuple[str, int] | None = None
    front = lines[0].strip() == "---" and any(ln.strip() == "---" for ln in lines[1:])
    need_blank = False

    def push(line: str, *, keep: bool = False) -> None:
        nonlocal need_blank
        if need_blank and out and out[-1] != "":
            out.append("")
        need_blank = False
        if keep:
            verbatim.add(len(out))
        out.append(line)

    for i, raw in enumerate(lines):
        if front:
            push(raw, keep=True)
            if i > 0 and raw.strip() == "---":
                front = False
            continue
        if fence:
            push(raw, keep=True)
            m = _FENCE.match(raw)
            if m and m.group(1)[0] == fence[0] and len(m.group(1)) >= fence[1] and not raw.strip().strip(fence[0]):
                fence = None
            continue
        m = _FENCE.match(raw)
        if m:
            if out and out[-1] != "":
                out.append("")
            push(raw, keep=True)
            fence = (m.group(1)[0], len(m.group(1)))
            continue
        if not raw.strip():
            need_blank = False
            if out and out[-1] != "":
                out.append("")
            continue
        if _HEADING.match(raw):
            if out and out[-1] != "":
                out.append("")
            push(raw)
            need_blank = True
            continue
        if _is_list(raw) and out and out[-1] != "" and not _is_list(out[-1]) and not out[-1].startswith((" ", "\t")) and (len(out) - 1) not in verbatim:
            out.append("")
        push(raw)
    while out and out[-1] == "":
        out.pop()
    res = []
    for i, line in enumerate(out):
        if i in verbatim:
            res.append(line)
            continue
        stripped = line.rstrip()
        nxt = out[i + 1] if i + 1 < len(out) else ""
        hard = line.endswith("  ") and stripped and nxt.strip() and not _HEADING.match(nxt) and not _is_list(nxt) and not _FENCE.match(nxt)
        res.append(stripped + "  " if hard else stripped)
    return "\n".join(res) + "\n"
