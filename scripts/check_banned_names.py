"""No competitor names in anything users see (docs/middleware/PLAN.md §15 Q8).

Scans every text file in the repository (tracked, plus new files not ignored)
for the names in ``config/banned_names.yaml``: case-insensitive, whole words.
A file may contain one only if ``config/banned_names_exemptions.yaml`` lists
it with a reason, and an exempt file under ``docs/`` must be excluded from the
published docs site. In a user-facing doc, an academic citation (a line with
an arXiv id or a DOI under a References / Sources / Bibliography heading) is
allowed; the same name in prose is not.

    uv run python scripts/check_banned_names.py --check
"""

from __future__ import annotations

import argparse
import fnmatch
import re
import subprocess
import sys
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import yaml

ROOT = Path(__file__).resolve().parents[1]
CITATION_HEADING = re.compile(r"^#{1,6}\s*(references|sources|bibliography|citations)\b", re.I)
CITATION_LINE = re.compile(r"arXiv:\s*\d|doi\.org/|\bdoi\b\s*:?\s*10\.", re.I)
#: Files never scanned: generated lockfiles (package names, not text anyone reads) and binaries.
SKIP = ("uv.lock", "frontend/package-lock.json", "package-lock.json")


@dataclass
class Finding:
    path: str
    line: int
    name: str
    text: str


def pattern(name: str) -> re.Pattern[str]:
    words = [re.escape(w) for w in name.split()]
    return re.compile(r"(?<![A-Za-z0-9])" + r"\s+".join(words) + r"(?![A-Za-z0-9])", re.I)


def matches(path: str, globs: list[str]) -> bool:
    return any(fnmatch.fnmatch(path, g) or (g.endswith("/**") and path.startswith(g[:-3] + "/")) for g in globs)


def load(root: Path) -> tuple[dict[str, Any], list[dict[str, str]]]:
    cfg = yaml.safe_load((root / "config" / "banned_names.yaml").read_text(encoding="utf-8"))
    ex = yaml.safe_load((root / "config" / "banned_names_exemptions.yaml").read_text(encoding="utf-8"))["exemptions"]
    for e in ex:
        if not str(e.get("why") or "").strip():
            raise SystemExit(f"banned names: the exemption {e.get('path')!r} has no reason")
    return cfg, ex


def files(root: Path) -> list[str]:
    out = subprocess.run(["git", "ls-files", "--cached", "--others", "--exclude-standard"], cwd=root, capture_output=True, text=True, check=True).stdout
    return sorted(p for p in out.splitlines() if p and (root / p).is_file())


def scan_text(path: str, text: str, names: list[str]) -> list[Finding]:
    found: list[Finding] = []
    pats = [(n, pattern(n)) for n in names]
    in_refs = False
    is_doc = path.endswith(".md")
    for i, line in enumerate(text.splitlines(), 1):
        if is_doc and line.lstrip().startswith("#"):
            in_refs = bool(CITATION_HEADING.match(line.lstrip()))
        if is_doc and in_refs and CITATION_LINE.search(line):
            continue  # an academic citation in a reference list
        for name, pat in pats:
            if pat.search(line):
                found.append(Finding(path, i, name, line.strip()[:140]))
                break
    return found


def site_excludes(root: Path) -> list[str]:
    cfg = (root / "docs" / ".vitepress" / "config.mts").read_text(encoding="utf-8")
    m = re.search(r"srcExclude:\s*\[([^\]]*)\]", cfg)
    return ["docs/" + s for s in re.findall(r"""["']([^"']+)["']""", m.group(1))] if m else []


def covered(path_glob: str, excluded: list[str]) -> bool:
    """Is this exempt path (a file or ``dir/**``) excluded from the docs site by one of its patterns?"""
    base = path_glob.removesuffix("/**")
    for x in excluded:
        xb = x.removesuffix("/**")
        if path_glob == x or base == xb or (x.endswith("/**") and base.startswith(xb + "/")):
            return True
    return False


def check(root: Path = ROOT) -> list[str]:
    cfg, exemptions = load(root)
    banned = list(cfg.get("banned") or [])
    exempt = [e["path"] for e in exemptions]
    problems: list[str] = []
    excluded = site_excludes(root)
    for e in exempt:
        if e.startswith("docs/") and not covered(e, excluded):
            problems.append(f"{e}: exempt from the name check but published on the docs site (add it to srcExclude)")
    for path in files(root):
        if path in SKIP:
            continue
        try:
            text = (root / path).read_text(encoding="utf-8")
        except (UnicodeDecodeError, OSError):
            continue  # binary
        if not matches(path, exempt):
            for f in scan_text(path, text, banned):
                problems.append(f"{f.path}:{f.line}: {f.name!r} in something users may see: {f.text}")
    return problems


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--check", action="store_true", help="exit 1 on any finding (CI)")
    ap.parse_args()
    problems = check()
    for p in problems:
        print(p)
    if problems:
        print(f"banned names: {len(problems)} finding(s); see config/banned_names.yaml and banned_names_exemptions.yaml", file=sys.stderr)
        return 1
    print("banned names: none in anything users see")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
