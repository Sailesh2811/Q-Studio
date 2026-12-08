"""Fail when a Supabase service-role (secret) key could reach Studio's runtime (Phase 2.2 A1; PLAN.md §2.9).

Run:    uv run python scripts/check_no_service_key.py          (lists every hit)
Check:  uv run python scripts/check_no_service_key.py --check  (exit 1 on any hit)

The service-role key bypasses every row-level rule of a Supabase project. Only the admin app (its own repository,
server side) and the end-to-end test harness (``tests/e2e_supabase/``, its own environment variable) may hold it.
So the Studio runtime, the web app's source and build output, the deploy files and the example environment files must
never name it or contain one. Flagged:

* the names ``service_role`` / ``SERVICE_ROLE_KEY`` / ``SUPABASE_SECRET_KEY`` (code that would read such a key);
* a Supabase secret key value (``sb_secret_…``);
* a JWT whose payload says ``"role": "service_role"`` (a legacy service-role key).

``settings.py`` is allowed to name these, because it refuses them in production (SERVICE_KEY_SETTINGS), and so is
``supabase_auth.py``'s docstring. Values are never printed: a hit shows the file, line and kind only.
"""

from __future__ import annotations

import base64
import json
import re
import sys
from dataclasses import dataclass
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
SCANNED = [
    (ROOT / "backend" / "qstudio_api" / "qstudio_api", {".py", ".yaml", ".yml", ".json", ".toml"}),
    (ROOT / "frontend" / "src", {".ts", ".tsx", ".js", ".mjs", ".json"}),
    (ROOT / "frontend" / "dist", {".js", ".html", ".json", ".map"}),
    (ROOT / "deploy", {".Dockerfile", ".toml", ".json", ".yaml", ".yml", ".sh", ""}),
    (ROOT / "config", {".yaml", ".yml", ".json"}),
]
FILES = [ROOT / ".env.example", ROOT / "docker-compose.yml", ROOT / "docker-compose.production-like.yml", *sorted(ROOT.glob("*.Dockerfile")), *sorted(ROOT.glob("Dockerfile*"))]
#: Files that name the key only to refuse it.
ALLOWED = {
    "backend/qstudio_api/qstudio_api/settings.py",
    "backend/qstudio_api/qstudio_api/supabase_auth.py",
}
SKIP_DIRS = {"__pycache__", "node_modules", ".venv"}

NAME = re.compile(r"service[_-]?role|SERVICE_ROLE_KEY|SUPABASE_SECRET_KEY", re.IGNORECASE)
SECRET_VALUE = re.compile(r"\bsb_secret_[A-Za-z0-9_-]{8,}")
JWT = re.compile(r"\beyJ[A-Za-z0-9_-]{8,}\.(eyJ[A-Za-z0-9_-]{8,})\.[A-Za-z0-9_-]{8,}")


@dataclass(frozen=True)
class Hit:
    path: str
    line: int
    kind: str


def _service_jwt(payload: str) -> bool:
    try:
        claims = json.loads(base64.urlsafe_b64decode(payload + "=" * (-len(payload) % 4)))
    except (ValueError, TypeError):
        return False
    return isinstance(claims, dict) and claims.get("role") == "service_role"


def scan_text(rel: str, text: str) -> list[Hit]:
    hits = []
    for n, line in enumerate(text.splitlines(), 1):
        if SECRET_VALUE.search(line):
            hits.append(Hit(rel, n, "a Supabase secret key value"))
        for m in JWT.finditer(line):
            if _service_jwt(m.group(1)):
                hits.append(Hit(rel, n, "a service-role JWT"))
        if rel not in ALLOWED and NAME.search(line):
            hits.append(Hit(rel, n, "names the service-role key"))
    return hits


def files() -> list[Path]:
    out = [f for f in FILES if f.is_file()]
    for root, exts in SCANNED:
        if not root.exists():
            continue
        for p in sorted(root.rglob("*")):
            if p.is_file() and not any(part in SKIP_DIRS for part in p.parts) and (p.suffix in exts or (p.name.endswith(".Dockerfile") and ".Dockerfile" in exts)):
                out.append(p)
    return out


def scan() -> list[Hit]:
    hits: list[Hit] = []
    for p in files():
        hits += scan_text(p.relative_to(ROOT).as_posix(), p.read_text(encoding="utf-8", errors="replace"))
    return hits


def main(argv: list[str]) -> int:
    hits = scan()
    for h in hits:
        print(f"{h.path}:{h.line}: {h.kind}")
    print(f"{len(hits)} hit(s) in {len(files())} file(s)")
    return 1 if hits and "--check" in argv else 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
