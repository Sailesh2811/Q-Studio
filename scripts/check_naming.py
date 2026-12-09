"""The product and company names are spelled one way (docs/release/NAMING.md). CI runs it.

    uv run python scripts/check_naming.py --check

The product is **Qaulium Studio**, the company **Qaulium AI**, the admin app **Qaulium Admin**, the domain
``qauliumai.com`` (``qauliumai.test`` in tests). This check fails, case-insensitively, on:

* ``Qualium`` and ``Quilium`` (misspellings), starting a word: ``Qualium``, ``QualiumAI``, ``qualium_admin`` and
  ``generate_qualium_…`` all count, so a misspelling cannot hide inside an identifier;
* ``Quantum AI Studio`` as a whole phrase (the former working name of the product);
* any domain that contains ``qaulium`` or ``qualium`` other than ``qauliumai.com`` and ``qauliumai.test`` and
  their subdomains (for example ``qualium.ai``, a domain the company does not own).

It scans every text file git knows (tracked, plus new files not ignored), skipping ``.git``, ``node_modules``,
``.venv``, ``dist`` and binary files, and also each file's path. A hit is allowed only when
``config/naming_exemptions.yaml`` lists that file with the **exact** string that contains it and a reason; an
exemption that no longer matches anything fails the check too, so the list stays reviewed. This script, the
exemption file and the script's unit test are not scanned: they must spell the forms they look for.
"""

from __future__ import annotations

import argparse
import fnmatch
import os
import re
import subprocess
import sys
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import yaml

ROOT = Path(__file__).resolve().parents[1]
EXEMPTIONS = Path("config") / "naming_exemptions.yaml"
SKIP_DIRS = {".git", "node_modules", ".venv", "dist"}
MAX_BYTES = 5_000_000
#: Files that must name the forbidden forms to do their job.
SELF = {"scripts/check_naming.py", EXEMPTIONS.as_posix(), "tests/unit/test_check_naming.py"}

#: (what was found, what to write instead, pattern)
TERMS: list[tuple[str, str, re.Pattern[str]]] = [
    ("Qualium", "Qaulium AI / Qaulium Studio / Qaulium Admin", re.compile(r"(?<![a-z])qualium", re.I)),
    ("Quilium", "Qaulium AI / Qaulium Studio / Qaulium Admin", re.compile(r"(?<![a-z])quilium", re.I)),
    ("Quantum AI Studio", "Qaulium Studio", re.compile(r"(?<![a-z0-9])quantum\s+ai\s+studio(?![a-z0-9])", re.I)),
]
DOMAIN = re.compile(r"(?<![a-z0-9.-])((?:[a-z0-9-]+\.)*[a-z0-9-]*q(?:au|ua)lium[a-z0-9-]*(?:\.[a-z0-9-]+)*\.([a-z]{2,24}))(?![a-z0-9-])", re.I)
ALLOWED_DOMAINS = ("qauliumai.com", "qauliumai.test")
#: A "domain" ending in one of these is a file name (``qaulium-logo.tsx``), not a domain.
FILE_SUFFIXES = {
    "py", "pyi", "ts", "tsx", "js", "mjs", "cjs", "mts", "json", "md", "yaml", "yml", "toml", "txt", "html", "css",
    "sql", "sh", "lock", "pdf", "png", "svg", "jpg", "jpeg", "gif", "webp", "csv", "cfg", "ini", "j2", "jinja",
    "example", "log", "xml", "map", "vue", "scss", "dockerfile", "conf", "env", "qext",
}  # fmt: skip
#: First-party extension identifiers (``qaulium.<name>``, and their commands, views and settings
#: ``qaulium.<name>.…``): the ids the extension specification fixes, not domains.
EXTENSION_IDS = re.compile(r"^qaulium\.(architect|observatory|profiler|debugger|reliability|quantum-architect|compiler-observatory|quantum-profiler|quantum-debugger|reliability-analyzer|openqasm|tket|themes|editor-tools|git|cpp-tools|cpp-pack|sdk-manager)(\.[A-Za-z0-9-]+)*$")


@dataclass(frozen=True)
class Finding:
    path: str
    line: int
    found: str
    use: str
    text: str
    span: tuple[int, int]

    def __str__(self) -> str:
        where = f"{self.path}:{self.line}" if self.line else f"{self.path} (file path)"
        return f'{where}: found "{self.found}", use "{self.use}" (docs/release/NAMING.md): {self.text.strip()[:140]}'


def domain_allowed(domain: str) -> bool:
    d = domain.lower()
    return any(d == a or d.endswith("." + a) for a in ALLOWED_DOMAINS)


def scan_line(path: str, n: int, line: str) -> list[Finding]:
    out: list[Finding] = []
    for found, use, pat in TERMS:
        for m in pat.finditer(line):
            out.append(Finding(path, n, found, use, line, m.span()))
    for m in DOMAIN.finditer(line):
        if m.group(2).lower() in FILE_SUFFIXES or domain_allowed(m.group(1)) or EXTENSION_IDS.match(m.group(1)):
            continue
        out.append(Finding(path, n, m.group(1), "qauliumai.com", line, m.span(1)))
    return out


def scan_text(path: str, text: str) -> list[Finding]:
    found = scan_line(path, 0, path)
    for n, line in enumerate(text.splitlines(), 1):
        found.extend(scan_line(path, n, line))
    return found


def files(root: Path) -> list[str]:
    try:
        out = subprocess.run(
            ["git", "ls-files", "--cached", "--others", "--exclude-standard"],  # noqa: S607 - a fixed command
            cwd=root, capture_output=True, text=True, check=True,
        ).stdout.splitlines()  # fmt: skip
    except (OSError, subprocess.CalledProcessError):  # not a git checkout: walk the folder
        out = []
        for d, dirs, fs in os.walk(root):
            dirs[:] = [x for x in dirs if x not in SKIP_DIRS]
            out.extend(Path(d, f).relative_to(root).as_posix() for f in fs)
    return sorted(p for p in out if p and not (set(Path(p).parts) & SKIP_DIRS) and (root / p).is_file())


def read_text(p: Path) -> str | None:
    """The file as text, or None for a binary or oversized file."""
    if p.is_symlink() or p.stat().st_size > MAX_BYTES:
        return None
    data = p.read_bytes()
    if b"\0" in data[:8192]:
        return None
    try:
        return data.decode("utf-8")
    except UnicodeDecodeError:
        return None


def load_exemptions(root: Path, rel: Path = EXEMPTIONS) -> list[dict[str, Any]]:
    f = root / rel
    if not f.exists():
        return []
    entries = (yaml.safe_load(f.read_text(encoding="utf-8")) or {}).get("exemptions") or []
    for e in entries:
        for key in ("path", "string", "reason"):
            if not str(e.get(key) or "").strip():
                raise SystemExit(f"naming: an exemption ({e!r}) has no {key}")
    return entries


def exempt(f: Finding, entries: list[dict[str, Any]], used: set[int]) -> bool:
    for i, e in enumerate(entries):
        if not (f.path == e["path"] or fnmatch.fnmatchcase(f.path, e["path"])):
            continue
        s = str(e["string"])
        start = f.text.find(s)
        while start != -1:
            if start <= f.span[0] and f.span[1] <= start + len(s):
                used.add(i)
                return True
            start = f.text.find(s, start + 1)
    return False


def run(root: Path, exemptions: Path = EXEMPTIONS) -> tuple[list[Finding], list[dict[str, Any]]]:
    """Findings not exempted, and exemptions that matched nothing."""
    entries = load_exemptions(root, exemptions)
    used: set[int] = set()
    bad: list[Finding] = []
    for rel in files(root):
        if rel in SELF:
            continue
        text = read_text(root / rel)
        if text is None:
            continue
        bad.extend(f for f in scan_text(rel, text) if not exempt(f, entries, used))
    unused = [e for i, e in enumerate(entries) if i not in used]
    return bad, unused


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--check", action="store_true", help="exit 1 on any finding or stale exemption")
    ap.add_argument("--root", type=Path, default=ROOT)
    args = ap.parse_args(argv)
    bad, unused = run(args.root.resolve())
    for f in bad:
        print(f)
    for e in unused:
        print(f"{EXEMPTIONS}: exemption matches nothing (remove it): {e['path']} {e['string']!r}")
    print(f"naming: {len(bad)} finding(s), {len(unused)} stale exemption(s)")
    return 1 if (bad or unused) and args.check else 0


if __name__ == "__main__":
    sys.exit(main())
