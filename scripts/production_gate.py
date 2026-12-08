"""The production gate (CI): fails the build if a production deployment would show demo content.

    uv run python scripts/production_gate.py            # all four checks
    uv run python scripts/production_gate.py --only db  # one of: db, strings, dist, service_key, images

1. db: migrations and start-up on an empty database with QSTUDIO_ENV=production
   create no rows but schema metadata and the curated dataset catalog.
2. strings: no user-visible string in the app's source (JSX text, aria-*,
   title, placeholder, alt, label) says example, demo, lorem or TODO, unless
   it is on the reviewed allowlist (scripts/production_gate_allowlist.txt).
3. dist: the production bundle (frontend/dist) names no localhost or
   127.0.0.1 URL (run `npx vite build` first).
4. service_key: no Supabase service-role key, by name or value, in the runtime,
   the web build or the deploy files (scripts/check_no_service_key.py).
5. images (Phase 2.5 M5): the Railway images and their definition carry nothing dev-only:
   no Docker socket, privileged mode, dev dependencies, demo seeds, auto-reload, local
   paths or copied secrets; the Python services run with QSTUDIO_ENV=production, a
   non-root user, HOME=/tmp (ephemeral filesystem) and start through qstudio_api.start
   (which binds the platform's PORT); the web server listens on $PORT; railway.ts sets
   no development switch and mounts no volume on a Studio service.
"""

from __future__ import annotations

import argparse
import base64
import json
import os
import re
import secrets
import subprocess
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
WORDS = re.compile(r"\b(examples?|demos?|lorem|todo)\b", re.I)
# Not names under the reserved .localhost domain (`*.localhost`, `x.endsWith(".localhost")`):
# the UI documents those as this machine's own service names, not as a server address.
LOCAL = re.compile(r"(?<![.\w*-])(https?://)?(localhost|127\.0\.0\.1)(:\d+)?\b")

# Tables the curated catalog fills (its own org), and the schema's own bookkeeping
# (platform_migrations: which per-module platform migration steps ran; platform_event_cursors:
# where each event-bus consumer starts reading; monitor_leases: which API process runs the
# Monitor collector; plan_catalog: the plans of config/plans.yaml mirrored for the admin contract).
# None of these is user-visible data.
CATALOG_ORG = "_curated"
CATALOG_TABLES = {"listings", "datasets", "dataset_versions", "org_plans"}
META_TABLES = {"meta", "schema_version", "platform_migrations", "platform_event_cursors", "monitor_leases", "plan_catalog"}


def check_db() -> list[str]:
    """Run the API's start-up in a fresh process against an empty database; list what it wrote."""
    tmp = Path(tempfile.mkdtemp(prefix="qstudio-gate-"))
    env = {
        **os.environ,
        "QSTUDIO_ENV": "production",
        "QSTUDIO_DB": str(tmp / "gate.db"),
        "QSTUDIO_OBJECTS_DIR": str(tmp / "objects"),
        # A fresh random key in the format the key check expects (urlsafe base64 of 32 bytes).
        "QSTUDIO_SECRET_KEY": os.environ.get("QSTUDIO_SECRET_KEY") or base64.urlsafe_b64encode(secrets.token_bytes(32)).decode(),
        "QSTUDIO_SEED_CATALOG": "off",  # synced below, in this process, so it has finished
        # The production instances file, as on Railway: instances are closed there by default (Phase 2.5), so the
        # driver is none and no Railway credentials are needed for this start-up probe.
        "QSTUDIO_INSTANCES_CONFIG": str(ROOT / "config" / "instances.production.yaml"),
    }
    # The settings check (cloud mode) refuses SQLite and the other laptop values used here; this gate
    # looks at what start-up writes, so the probe turns that check off in its own process only
    # (tests/unit/test_cloud_settings.py covers the check). Production never migrates on start: the
    # probe runs the release step (`qstudio migrate`) first, as a deployment does.
    probe = r"""
import json, sqlite3, os
from qstudio_api import migrate, settings
settings.enforce_at_startup = lambda role="api": None
settings.enforce = lambda role="api", env=None: []  # the release step checks settings too (Phase 2.5 M5)
settings.check_database = lambda store: []
assert migrate.main([]) == 0
from qstudio_api import main
main.marketplace.sync_seeds()
db = sqlite3.connect(os.environ["QSTUDIO_DB"])
tables = [r[0] for r in db.execute("SELECT name FROM sqlite_master WHERE type = 'table' AND name NOT LIKE 'sqlite_%'")]
out = {}
for t in tables:
    cols = [c[1] for c in db.execute(f'PRAGMA table_info("{t}")')]
    rows = [dict(zip(cols, r)) for r in db.execute(f'SELECT * FROM "{t}"')]
    if rows:
        out[t] = [{k: r.get(k) for k in ("id", "org_id", "curated", "listing_id") if k in r} for r in rows]
print(json.dumps(out))
"""
    res = subprocess.run([sys.executable, "-c", probe], env=env, cwd=ROOT, capture_output=True, text=True, timeout=600)
    if res.returncode != 0:
        return [f"start-up failed with QSTUDIO_ENV=production:\n{res.stderr[-2000:]}"]
    found: dict[str, list[dict[str, object]]] = json.loads(res.stdout.strip().splitlines()[-1])
    problems = []
    curated = {r["id"] for r in found.get("listings", []) if r.get("curated") and r.get("org_id") == CATALOG_ORG}
    for table, rows in sorted(found.items()):
        if table in META_TABLES:
            continue
        if table == "listing_versions":
            other = [r for r in rows if r.get("listing_id") not in curated]
            if other:
                problems.append(f"{table}: {len(other)} row(s) outside the curated catalog")
            continue
        if table in CATALOG_TABLES:
            other = [r for r in rows if r.get("org_id") != CATALOG_ORG or (table == "listings" and not r.get("curated"))]
            if other:
                problems.append(f"{table}: {len(other)} row(s) outside the curated catalog")
            continue
        problems.append(f"{table}: {len(rows)} row(s) created at start-up")
    if "listings" not in found:
        problems.append("the curated catalog did not sync (no listings)")
    return problems


def check_strings() -> list[str]:
    allow_file = ROOT / "scripts" / "production_gate_allowlist.txt"
    allowed = {ln.split("#", 1)[0].strip() for ln in allow_file.read_text(encoding="utf-8").splitlines()} - {""}
    res = subprocess.run(["node", "scripts/visible-strings.mjs"], cwd=ROOT / "frontend", capture_output=True, text=True, timeout=300)
    if res.returncode != 0:
        return [f"could not read the app's strings:\n{res.stderr[-2000:]}"]
    problems = []
    for line in res.stdout.splitlines():
        s = json.loads(line)
        if WORDS.search(s["text"]) and s["text"] not in allowed:
            problems.append(f"{s['file']}:{s['line']}: {s['text']!r}")
    return problems


def check_dist() -> list[str]:
    dist = ROOT / "frontend" / "dist"
    if not dist.is_dir():
        return ["frontend/dist is missing: run `npx vite build` in frontend/ first"]
    problems = []
    for f in sorted(dist.rglob("*")):
        if f.is_file() and f.suffix in (".js", ".html", ".css", ".json", ".map", ".svg"):
            text = f.read_text(encoding="utf-8", errors="replace")
            for m in LOCAL.finditer(text):
                if _hostname_comparison(text, m):
                    continue
                problems.append(f"{f.relative_to(ROOT)}: {m.group(0)!r}")
                break
    return problems


def _hostname_comparison(text: str, m: re.Match[str]) -> bool:
    """``x === "localhost"``: code comparing a hostname (e.g. @supabase/auth-js's WebAuthn domain check), not a URL
    the app would call. Only a bare, quoted hostname right after ``===``/``!==`` counts."""
    if m.group(1) or m.group(3):
        return False
    before, after = text[max(0, m.start() - 5) : m.start()], text[m.end() : m.end() + 1]
    return bool(re.search(r"[!=]==\s*[\"']$", before)) and after in ("'", '"')


def check_service_key() -> list[str]:
    """No Supabase service-role key (name or value) in the runtime, the web build or the deploy files (Phase 2.2)."""
    sys.path.insert(0, str(ROOT / "scripts"))
    from check_no_service_key import scan

    return [f"{h.path}:{h.line}: {h.kind}" for h in scan()]


#: Anything in an image definition that belongs on a laptop, not in production (Phase 2.5 M5).
IMAGE_FORBIDDEN = (
    (re.compile(r"docker\.sock"), "mounts or names the Docker socket"),
    (re.compile(r"--privileged|privileged:\s*true"), "runs privileged"),
    (re.compile(r"uv sync(?![^\n]*--no-dev)[^\n]*$", re.M), "installs dev dependencies (uv sync without --no-dev)"),
    (re.compile(r"\b(seed[-_]dev|seed_demo)\b"), "runs the demo seed"),
    (re.compile(r"--reload\b"), "starts with auto-reload"),
    (re.compile(r"(?<![\w/])(/home/(?!qstudio\b)\w+|/Users/\w+|C:\\\\Users)"), "names a developer's local path"),
    (re.compile(r"^COPY[^\n]*\.env\b", re.M), "copies a .env file (secrets)"),
    (re.compile(r"QSTUDIO_DEV_AUTH_SECRET|QSTUDIO_AUTH=(dev|off)\b|QSTUDIO_DB="), "sets a development-only variable"),
    (re.compile(r"^COPY\s+(tests|bench)\b", re.M), "copies tests or benchmarks into the image"),
)
STUDIO_IMAGES = ("api", "scheduler", "worker-sim", "worker-qpu")
#: Third-party images whose user is set by their base, not by us. otel/opentelemetry-collector runs as 10001 already;
#: VictoriaMetrics and VictoriaLogs run as root to write the Railway volume, which Railway mounts root-owned
#: (docs/release/SERVICES.md, "What remains"). Every image built from our code must set a non-root USER.
ROOT_USER_FROM_BASE = {"metrics", "logs", "otel-collector"}
#: railway.ts values that only make sense on a laptop.
IAC_FORBIDDEN = (
    (re.compile(r'QSTUDIO_AUTH:\s*"(dev|off|oidc)"'), "sign-in other than hosted Supabase"),
    (re.compile(r"QSTUDIO_DEV_|QSTUDIO_DB:"), "a development-only variable"),
    (re.compile(r'QSTUDIO_SANDBOX:\s*"on"'), "the code sandbox"),
    (re.compile(r'QSTUDIO_INSTANCES_DRIVER:\s*"(local|docker|local-docker)"'), "a Docker instances driver"),
    (re.compile(r"docker\.sock"), "the Docker socket"),
)


def image_problems(name: str, text: str) -> list[str]:
    """What is dev-only in one Dockerfile (``name`` without ``.Dockerfile``)."""
    body = "\n".join(line for line in text.splitlines() if not line.lstrip().startswith("#"))
    out = [f"{name}.Dockerfile {why}" for rx, why in IMAGE_FORBIDDEN if rx.search(body)]
    users = re.findall(r"^USER\s+(\S+)", body, re.M)
    if (not users and name not in ROOT_USER_FROM_BASE) or (users and users[-1] in ("root", "0")):
        out.append(f"{name}.Dockerfile runs as root")
    if name in STUDIO_IMAGES:
        for need, why in (("QSTUDIO_ENV=production", "does not set QSTUDIO_ENV=production"), ("HOME=/tmp", "does not keep HOME on /tmp (ephemeral, writable)")):
            if need not in body:
                out.append(f"{name}.Dockerfile {why}")
        if not re.search(r'^CMD \["python", "-m", "qstudio_api\.start"', body, re.M):
            out.append(f"{name}.Dockerfile does not start through qstudio_api.start (settings check, schema check, $PORT)")
    return out


def iac_problems(text: str, caddyfile: str) -> list[str]:
    body = "\n".join(line for line in text.splitlines() if not line.lstrip().startswith("//"))
    out = [f"railway.ts sets {why}" for rx, why in IAC_FORBIDDEN if rx.search(body)]
    for svc in ("api", "scheduler", "worker-sim", "worker-qpu", "web"):
        block = re.search(rf'service\("{svc}",(.*?)\n  \}}\);', body, re.S)
        if block is None:
            out.append(f"railway.ts does not declare {svc}")
        elif "volumeMounts" in block[1]:
            out.append(f"railway.ts mounts a volume on {svc} (Studio services keep no state on disk)")
    if ":{$PORT" not in caddyfile:
        out.append("Caddyfile does not listen on the platform's PORT")
    return out


def check_images() -> list[str]:
    rail = ROOT / "deploy" / "railway"
    problems: list[str] = []
    for f in sorted(rail.glob("*.Dockerfile")):
        problems += image_problems(f.name.removesuffix(".Dockerfile"), f.read_text(encoding="utf-8"))
    problems += iac_problems((rail / ".railway" / "railway.ts").read_text(encoding="utf-8"), (rail / "Caddyfile").read_text(encoding="utf-8"))
    return problems


CHECKS = {"db": check_db, "strings": check_strings, "dist": check_dist, "service_key": check_service_key, "images": check_images}


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--only", choices=sorted(CHECKS))
    args = ap.parse_args()
    failed = False
    for name, fn in CHECKS.items():
        if args.only and name != args.only:
            continue
        problems = fn()
        print(f"{name}: {'ok' if not problems else 'FAILED'}")
        for p in problems:
            print(f"  {p}")
        failed |= bool(problems)
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
