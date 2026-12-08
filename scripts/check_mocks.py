"""Fail on mock markers: fake data, canned output and test fixtures leaking into the product.

Run:    uv run python scripts/check_mocks.py          (lists every hit)
Check:  uv run python scripts/check_mocks.py --check  (exit 1 on any hit not in the allow-list)

Scans product code only: frontend/src (minus its unit tests) and backend/ (minus build output).
Every exception lives in scripts/mock_allowlist.txt as `path  rule  # reason`; an entry
without a reason, or one that no longer matches anything, is itself an error.
"""

from __future__ import annotations

import re
import sys
from dataclasses import dataclass
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
ALLOWLIST = ROOT / "scripts" / "mock_allowlist.txt"

SOURCES = {
    "frontend": (ROOT / "frontend" / "src", {".ts", ".tsx", ".css", ".html"}),
    "backend": (ROOT / "backend", {".py", ".json"}),
    "packages": (ROOT / "packages", {".ts", ".tsx", ".css", ".html", ".json", ".mjs"}),
}
# Dependency manifests: no package may pull in another library's orb animations.
MANIFESTS = ["frontend/package.json", "frontend/package-lock.json", "docs/package.json", "docs/package-lock.json", "packages/*/package.json"]
SKIP_DIRS = {"__tests__", "__pycache__", "build", "dist", "node_modules", ".venv", "generated"}

# rule name -> (pattern, applies to)
RULES: dict[str, tuple[re.Pattern[str], set[str]]] = {
    "todo-mock": (re.compile(r"TODO_MOCK"), {"frontend", "backend"}),
    "fake-data": (re.compile(r"fake_?data", re.I), {"frontend", "backend"}),
    "mock-identifier": (re.compile(r"\bMOCK_[A-Z_]+"), {"frontend", "backend"}),
    "mock-word": (re.compile(r"\bmock(s|ed)?\b", re.I), {"frontend", "backend"}),
    "lorem-ipsum": (re.compile(r"lorem ipsum", re.I), {"frontend", "backend"}),
    "canned": (re.compile(r"\bcanned\b", re.I), {"frontend", "backend"}),
    "dummy": (re.compile(r"\bdummy\b", re.I), {"frontend", "backend"}),
    "illustrative": (re.compile(r"\billustrative\b", re.I), {"frontend", "backend"}),
    "math-random": (re.compile(r"Math\.random\s*\("), {"frontend"}),
    # An import or a quoted path into tests/fixtures; prose mentioning the folder is fine.
    "fixture-import": (
        re.compile(r"""(from\s+["']?[\w@/.]*fixtures|import\s+[\w.]*fixtures|["'][^"']*tests/fixtures[^"']*["'])"""),
        {"frontend", "backend"},
    ),
    "stub": (re.compile(r"\bstub\b", re.I), {"frontend", "backend"}),
    "fake-backend": (re.compile(r"\bfake\b|Fake[A-Z]\w*", re.I), {"backend"}),
    # Phase 1.6: no AI features in the product (the generic terms below stay banned).
    "ai-feature": (re.compile(r"\b(copilot|chatbot|ask[ -]ai|ai[ -]assistant|llm|openai|anthropic)\b", re.I), {"frontend", "backend", "packages"}),
    # Q-Orbs are our own design: no code from, or dependency on, the thinking-orbs library.
    "thinking-orbs": (re.compile(r"thinking[-_ ]?orbs", re.I), {"frontend", "backend", "packages"}),
}


@dataclass(frozen=True)
class Hit:
    path: str
    line: int
    rule: str
    text: str


def files() -> list[tuple[str, Path]]:
    out = []
    for area, (base, exts) in SOURCES.items():
        if not base.is_dir():
            continue
        for path in sorted(base.rglob("*")):
            if path.is_file() and path.suffix in exts and not SKIP_DIRS & set(path.relative_to(base).parts):
                out.append((area, path))
    return out


def scan() -> list[Hit]:
    hits = []
    for pattern in MANIFESTS:
        for path in sorted(ROOT.glob(pattern)):
            for no, line in enumerate(path.read_text(errors="replace").splitlines(), 1):
                if RULES["thinking-orbs"][0].search(line):
                    hits.append(Hit(path.relative_to(ROOT).as_posix(), no, "thinking-orbs", line.strip()[:120]))
    for area, path in files():
        rel = path.relative_to(ROOT).as_posix()
        for no, line in enumerate(path.read_text(errors="replace").splitlines(), 1):
            for rule, (pattern, areas) in RULES.items():
                if area in areas and pattern.search(line):
                    hits.append(Hit(rel, no, rule, line.strip()[:120]))
    return hits


def allowlist() -> tuple[set[tuple[str, str]], list[str]]:
    allowed, errors = set(), []
    for no, raw in enumerate(ALLOWLIST.read_text().splitlines(), 1):
        line = raw.strip()
        if not line or line.startswith("#"):
            continue
        entry, _, reason = line.partition("#")
        parts = entry.split()
        if len(parts) != 2 or not reason.strip():
            errors.append(f"mock_allowlist.txt:{no}: expected `path rule  # reason`")
            continue
        if parts[1] not in RULES:
            errors.append(f"mock_allowlist.txt:{no}: unknown rule {parts[1]!r}")
            continue
        allowed.add((parts[0], parts[1]))
    return allowed, errors


def check() -> list[str]:
    hits = scan()
    allowed, errors = allowlist()
    used = set()
    for hit in hits:
        key = (hit.path, hit.rule)
        if key in allowed:
            used.add(key)
        else:
            errors.append(f"{hit.path}:{hit.line}: [{hit.rule}] {hit.text}")
    for path, rule in sorted(allowed - used):
        errors.append(f"mock_allowlist.txt: stale entry `{path} {rule}` matches nothing")
    return errors


def main() -> int:
    if "--check" in sys.argv[1:]:
        errors = check()
        for e in errors:
            print(e)
        if errors:
            print(f"\n{len(errors)} problem(s). Wire or remove the code, or add an allow-list entry with a reason.")
            return 1
        print("no mock markers")
        return 0
    for hit in scan():
        print(f"{hit.path}:{hit.line}: [{hit.rule}] {hit.text}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
