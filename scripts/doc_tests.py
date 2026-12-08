#!/usr/bin/env python3
"""Doc tests: run the command and code samples of the deployment docs, so they cannot rot.

    uv run python scripts/doc_tests.py                    # offline samples (CI: backend job)
    QSTUDIO_DOCTEST_URL=http://127.0.0.1:8080/api \\
      uv run python scripts/doc_tests.py --mode stack     # samples that need the running platform (CI: platform job)
    uv run python scripts/doc_tests.py --list             # every marked sample, its mode and why any is skipped
    uv run python scripts/doc_tests.py --page tutorials/backup-restore   # one page (a substring of its path)
    QSTUDIO_DOCTEST_PRODLIKE=1 \\
      uv run python scripts/doc_tests.py --mode prodlike  # samples run against the production-like profile
                                                          # (Docker; CI: production-like job)

**The marker.** A sample is tested when the line right before its fence (blank lines allowed) is an
HTML comment, which the site does not render::

    <!-- doctest: offline -->            bash or python; run here against an in-process API (SQLite, no Docker)
    <!-- doctest: stack -->              bash or python; run against a running platform (QSTUDIO_DOCTEST_URL),
                                         skipped cleanly without it
    <!-- doctest: prodlike -->           bash; run from the repository root against the production-like
                                         compose profile (docker-compose.production-like.yml), in page order;
                                         the page's samples start and stop the stack themselves. Needs Docker
                                         and QSTUDIO_DOCTEST_PRODLIKE=1, skipped cleanly without it
    <!-- doctest: plan -->               yaml; a deploy file (or a list of resources) checked with
                                         `POST /v1/platform/plan` on the in-process API
    <!-- doctest: skip reason="..." -->  not run; the reason is listed by --list and in the report

Options after the mode: ``expect="text"`` (the output must contain it), ``timeout="600"`` (seconds).

**Coverage.** In the pages listed in ``TESTED`` every ``bash``/``sh``/``shell``/``python``/``yaml``
sample must carry a marker; an unmarked one fails the run (so a new sample cannot skip testing
silently). Output examples (``text``, ``json``, ``http``) are not commands and need none.

**How samples run.** The blocks of one page run in order, in one scratch directory (``templates`` and
``scripts`` link to the repository's, so repo-relative paths work), in ``bash -euo pipefail``; variables a block sets are seen by the next
block of the same page (as in one terminal). ``qstudio`` and ``python`` are this checkout's (``.venv/bin`` first on PATH).
The CLI is logged in before the page starts, and these variables are set (the docs use
``${VAR:-default}`` so a reader's own values are kept):

* ``QSTUDIO_URL``: the API base (stack: ``QSTUDIO_DOCTEST_URL``; offline: the in-process API);
* ``QSTUDIO_WEB``: the web entry (stack: ``QSTUDIO_DOCTEST_WEB``, default ``QSTUDIO_DOCTEST_URL`` without ``/api``);
* ``QSTUDIO_CLI_CONFIG``: the logged-in CLI settings of this run.

The placeholder sign-in address ``you@example.com`` in a sample is replaced by this run's own
address: a fresh ``doctest-<random>@example.com`` per run, or ``QSTUDIO_DOCTEST_EMAIL`` in stack mode.
In stack mode the runner then asks for the ``team`` plan for that org (it works when the address is in
the server's ``QSTUDIO_ADMINS``, as in CI; otherwise the org keeps its plan, and samples that need more
than its limits, e.g. a second database, fail with 429), and at the end
removes what is left in the org: every instance, and every resource (an empty deploy file applied
per project and environment). ``--keep`` leaves them.
"""

from __future__ import annotations

import argparse
import json
import os
import re
import secrets
import shlex
import shutil
import signal
import socket
import subprocess
import sys
import tempfile
import threading
import time
import uuid
from dataclasses import dataclass, field
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
DOCS = ROOT / "docs"
VENV_BIN = ROOT / ".venv" / "bin"

#: Pages whose samples must all be marked, in the order their samples run (tutorials build on nothing
#: but their own page). Globs relative to docs/.
TESTED = [
    "guide/databases.md",
    "guide/self-host.md",
    # Phase 1.12 M5: the release pages with commands.
    "release/DEPLOY_TO_RAILWAY.md",
    "release/UPGRADE.md",
    "release/ROLLBACK.md",
    # Phase 2.5 M8: every user guide and reference page, the troubleshooting and development pages, the
    # architecture pages and the home page.
    "guide/*.md",
    "reference/*.md",
    "project/troubleshooting.md",
    "project/development.md",
    "architecture/*.md",
    "index.md",
]
COMMAND_LANGS = {"bash", "sh", "shell", "console", "python", "py", "yaml", "yml"}
MARKER = re.compile(r"^\s*<!--\s*doctest:\s*(?P<mode>[a-z]+)(?P<opts>.*?)-->\s*$")
OPTION = re.compile(r'(\w+)="([^"]*)"')
FENCE = re.compile(r"^(?P<indent>\s*)(?P<fence>`{3,}|~{3,})(?P<info>.*)$")
PLACEHOLDER_EMAIL = "you@example.com"
#: After a bash sample: every shell variable it set (not only exported ones), as a reader's terminal would
#: keep them, minus bash's own and read-only variables, so the next sample of the page sees them.
SAVE_STATE = r"""for __v in $(compgen -v); do
  case "$__v" in BASH*|FUNCNAME|GROUPS|DIRSTACK|PIPESTATUS|RANDOM|SRANDOM|LINENO|SECONDS|EPOCH*|HISTCMD|OPT*|_|__v|PWD|OLDPWD|SHLVL|PPID|UID|EUID|SHELLOPTS|COLUMNS|LINES|IFS|PS[0-9]|HOSTNAME|HOSTTYPE|MACHTYPE|OSTYPE) continue ;; esac
  declare -p "$__v" 2>/dev/null
done | grep -v '^declare -[a-zA-Z]*r' > STATE || true
"""


@dataclass
class Sample:
    page: Path
    line: int
    lang: str
    code: str
    mode: str | None
    opts: dict[str, str] = field(default_factory=dict)

    @property
    def where(self) -> str:
        return f"{self.page.relative_to(ROOT)}:{self.line}"


def pages() -> list[Path]:
    seen: list[Path] = []
    for pattern in TESTED:
        for p in sorted(DOCS.glob(pattern)):
            if p not in seen:
                seen.append(p)
    return seen


def extract(page: Path) -> list[Sample]:
    lines = page.read_text(encoding="utf-8").splitlines()
    out: list[Sample] = []
    i = 0
    while i < len(lines):
        m = FENCE.match(lines[i])
        if not m:
            i += 1
            continue
        fence, info = m.group("fence"), m.group("info").strip()
        lang = info.split()[0].split("{")[0].split("[")[0].lower() if info else ""
        start = i
        body: list[str] = []
        i += 1
        while i < len(lines) and not lines[i].strip().startswith(fence):
            body.append(lines[i][len(m.group("indent")):] if lines[i].startswith(m.group("indent")) else lines[i])
            i += 1
        i += 1
        mode, opts = None, {}
        j = start - 1
        while j >= 0 and not lines[j].strip():
            j -= 1
        if j >= 0:
            mm = MARKER.match(lines[j])
            if mm:
                mode, opts = mm.group("mode"), dict(OPTION.findall(mm.group("opts")))
        out.append(Sample(page, start + 1, lang, "\n".join(body) + "\n", mode, opts))
    return out


def lint(samples: list[Sample]) -> list[str]:
    errors = []
    for s in samples:
        if s.mode is None:
            if s.lang in COMMAND_LANGS:
                errors.append(f"{s.where}: a {s.lang} sample without a <!-- doctest: ... --> marker")
            continue
        if s.mode not in ("offline", "stack", "plan", "skip", "prodlike"):
            errors.append(f"{s.where}: unknown doctest mode {s.mode!r}")
        elif s.mode == "skip" and not s.opts.get("reason"):
            errors.append(f'{s.where}: <!-- doctest: skip --> needs reason="..."')
        elif s.mode == "plan" and s.lang not in ("yaml", "yml"):
            errors.append(f"{s.where}: doctest plan is for yaml samples, not {s.lang!r}")
        elif s.mode in ("offline", "stack") and s.lang not in ("bash", "sh", "shell", "python", "py"):
            errors.append(f"{s.where}: doctest {s.mode} runs bash or python, not {s.lang!r}")
        elif s.mode == "prodlike" and s.lang not in ("bash", "sh", "shell"):
            errors.append(f"{s.where}: doctest prodlike runs bash, not {s.lang!r}")
    return errors


# -- the API the samples talk to ---------------------------------------------------------------------


def free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return int(s.getsockname()[1])


def start_offline_api(scratch: Path) -> str:
    """The real app in this process (SQLite, no Docker, background loops off), on a free local port."""
    os.environ.update(
        {
            "QSTUDIO_DB": str(scratch / "doctest.db"),
            "QSTUDIO_OBJECTS_DIR": str(scratch / "objects"),
            "QSTUDIO_AUTH": "dev",
            "QSTUDIO_BATTERIES": "off",
            "QSTUDIO_SEED_CATALOG": "off",
            "QSTUDIO_PLATFORM_LOOPS": "off",
            "QSTUDIO_COMPUTE_DRIVER": "none",
            "QSTUDIO_DATABASE_DRIVER": "none",
            "QSTUDIO_FUNCTIONS_DRIVER": "none",
            "QSTUDIO_SECRET_KEY": secrets.token_urlsafe(32),
        }
    )
    os.environ.pop("QSTUDIO_DATABASE_URL", None)
    os.environ.pop("QSTUDIO_REDIS_URL", None)
    import uvicorn

    from qstudio_api.main import app

    port = free_port()
    server = uvicorn.Server(uvicorn.Config(app, host="127.0.0.1", port=port, log_level="warning", lifespan="on"))
    threading.Thread(target=server.run, daemon=True).start()
    url = f"http://127.0.0.1:{port}"
    import httpx

    for _ in range(300):
        try:
            if httpx.get(f"{url}/health", timeout=2).status_code == 200:
                return url
        except httpx.HTTPError:
            pass
        time.sleep(0.1)
    raise SystemExit("the in-process API did not start")


@dataclass
class Session:
    api: str
    web: str
    email: str
    token: str
    cli_config: Path


def sign_in(api: str, web: str, scratch: Path, stack: bool) -> Session:
    import httpx

    email = os.environ.get("QSTUDIO_DOCTEST_EMAIL") if stack else None
    email = email or f"doctest-{uuid.uuid4().hex[:8]}@example.com"
    r = httpx.post(f"{api}/auth/dev/login", json={"email": email}, timeout=30)
    if r.status_code != 200:
        raise SystemExit(f"dev sign-in at {api} failed ({r.status_code}): the doc tests need QSTUDIO_AUTH=dev")
    token = r.json()["token"]
    cfg = scratch / "cli.json"
    cfg.write_text(json.dumps({"url": api, "token": token}))
    if stack:
        h = {"Authorization": f"Bearer {token}"}
        me = httpx.get(f"{api}/me", headers=h, timeout=30).json()
        org = me.get("org_id") or (me.get("org") or {}).get("id") or me.get("user", {}).get("org_id")
        if org:
            p = httpx.put(f"{api}/admin/orgs/{org}/plan", json={"plan": "team"}, headers=h, timeout=30)
            print(f"signed in as {email}; plan: " + ("team" if p.status_code == 200 else f"unchanged ({p.status_code}; put the address in QSTUDIO_ADMINS for the team plan)"))
    return Session(api, web, email, token, cfg)


def cleanup(s: Session) -> None:
    """Remove every instance and resource the run's org still has."""
    import httpx

    h = {"Authorization": f"Bearer {s.token}"}
    c = httpx.Client(base_url=s.api, headers=h, timeout=300)
    for inst in c.get("/v1/instances").json() if c.get("/v1/instances").status_code == 200 else []:
        c.delete(f"/v1/instances/{inst['id']}")
        print(f"cleanup: instance {inst['id']}")
    r = c.get("/v1/platform/resources")
    if r.status_code != 200:
        return
    rows = r.json()
    rows = rows.get("resources", rows) if isinstance(rows, dict) else rows
    scopes = sorted({(x["project"], x["environment"]) for x in rows if not (x.get("spec") or {}).get("adopted")})
    for project, env in scopes:
        doc = {"version": 1, "project": project, "environment": env, "resources": []}
        p = c.post("/v1/platform/plan", json={"document": doc})
        if p.status_code != 200:
            print(f"cleanup: plan for {project}/{env} failed: {p.status_code} {p.text[:200]}")
            continue
        a = c.post("/v1/platform/apply", json={"document": doc, "plan_hash": p.json()["hash"]})
        print(f"cleanup: {project}/{env}: {a.status_code}")


# -- running samples -------------------------------------------------------------------------------


@dataclass
class Outcome:
    sample: Sample
    status: str  # passed | failed | skipped
    detail: str = ""
    seconds: float = 0.0


def env_for(s: Session, workdir: Path) -> dict[str, str]:
    env = dict(os.environ)
    env.update(
        {
            "PATH": f"{VENV_BIN}{os.pathsep}{env.get('PATH', '')}",
            "QSTUDIO_URL": s.api,
            "QSTUDIO_WEB": s.web,
            "QSTUDIO_CLI_CONFIG": str(s.cli_config),
            "HOME": env.get("HOME", str(workdir)),
            "PYTHONUNBUFFERED": "1",
            "COLUMNS": "120",
        }
    )
    return env


def run_code(sample: Sample, s: Session, workdir: Path, state: Path, procs: list[subprocess.Popen[str]], cwd: Path | None = None) -> Outcome:
    """Run one sample; its script is written to ``workdir``, it runs in ``cwd`` (default ``workdir``)."""
    code = sample.code.replace(PLACEHOLDER_EMAIL, s.email)
    timeout = float(sample.opts.get("timeout", "900"))
    t0 = time.perf_counter()
    if sample.lang in ("python", "py"):
        script = workdir / f"sample_{sample.line}.py"
        script.write_text(code)
        cmd = [str(VENV_BIN / "python"), str(script)]
    else:
        script = workdir / f"sample_{sample.line}.sh"
        script.write_text(
            "set -euo pipefail\n"
            f'if [ -f {shlex.quote(str(state))} ]; then source {shlex.quote(str(state))}; fi\n'
            + code
            + "\n"
            + SAVE_STATE.replace("STATE", shlex.quote(str(state)))
        )
        cmd = ["bash", str(script)]
    proc = subprocess.Popen(cmd, cwd=cwd or workdir, env=env_for(s, workdir), stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True, start_new_session=True)
    procs.append(proc)
    try:
        out, _ = proc.communicate(timeout=timeout)
    except subprocess.TimeoutExpired:
        os.killpg(proc.pid, signal.SIGKILL)
        out, _ = proc.communicate()
        return Outcome(sample, "failed", f"timed out after {timeout:g} s\n{tail(out)}", time.perf_counter() - t0)
    secs = time.perf_counter() - t0
    if proc.returncode != 0:
        return Outcome(sample, "failed", f"exit {proc.returncode}\n{tail(out)}", secs)
    if sample.opts.get("expect") and sample.opts["expect"] not in out:
        return Outcome(sample, "failed", f"output lacks {sample.opts['expect']!r}\n{tail(out)}", secs)
    return Outcome(sample, "passed", tail(out, 6), secs)


def run_plan(sample: Sample, s: Session) -> Outcome:
    import httpx
    import yaml

    t0 = time.perf_counter()
    # The YAML text goes to the server as the CLI sends it (the server parses it: YAML 1.1 quirks such as
    # an unquoted `on:` key are handled there, not lost in a client-side round trip through JSON).
    doc = yaml.safe_load(sample.code)
    text = sample.code
    if isinstance(doc, list) or (isinstance(doc, dict) and "kind" in doc):
        body = sample.code if isinstance(doc, list) else "- " + sample.code.replace("\n", "\n  ")
        text = "version: 1\nproject: doctest\nenvironment: development\nresources:\n" + "".join(f"  {line}\n" for line in body.splitlines())
    r = httpx.post(f"{s.api}/v1/platform/plan", json={"yaml": text}, headers={"Authorization": f"Bearer {s.token}"}, timeout=60)
    if r.status_code != 200:
        return Outcome(sample, "failed", f"plan answered {r.status_code}: {r.text[:600]}", time.perf_counter() - t0)
    summary = r.json()["summary"]
    return Outcome(sample, "passed", f"plan: {summary}", time.perf_counter() - t0)


def tail(text: str, n: int = 40) -> str:
    lines = (text or "").rstrip().splitlines()
    return "\n".join(lines[-n:])


def run_page(page: Path, samples: list[Sample], s: Session, scratch: Path, modes: set[str]) -> list[Outcome]:
    workdir = scratch / re.sub(r"[^a-z0-9]+", "-", str(page.relative_to(DOCS)).lower())
    workdir.mkdir(parents=True, exist_ok=True)
    for name in ("templates", "scripts"):
        link = workdir / name
        if not link.exists():
            link.symlink_to(ROOT / name)
    state = workdir / ".state.sh"
    procs: list[subprocess.Popen[str]] = []
    outcomes: list[Outcome] = []
    failed = False
    try:
        for sample in samples:
            if sample.mode not in modes:
                continue
            if failed:
                outcomes.append(Outcome(sample, "skipped", "an earlier sample of this page failed"))
                continue
            print(f"  {sample.mode:<7} {sample.where} ({sample.lang}) …", flush=True)
            # prodlike samples run from the repository root, as a reader runs them in a checkout.
            cwd = ROOT if sample.mode == "prodlike" else None
            o = run_plan(sample, s) if sample.mode == "plan" else run_code(sample, s, workdir, state, procs, cwd)
            outcomes.append(o)
            print(f"  {o.status:<7} {sample.where} in {o.seconds:.1f} s" + (f"\n{indent(o.detail)}" if o.status == "failed" else ""), flush=True)
            failed = failed or o.status == "failed"
    finally:
        for p in procs:
            try:
                os.killpg(p.pid, signal.SIGTERM)
            except (ProcessLookupError, PermissionError):
                pass
    return outcomes


def indent(text: str) -> str:
    return "\n".join("      " + line for line in text.splitlines())


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("--mode", choices=("offline", "stack", "prodlike", "all"), default="offline", help="offline: offline + plan samples; stack: stack samples; prodlike: production-like samples (Docker); all: offline and stack")
    ap.add_argument("--page", action="append", default=[], help="only pages whose path contains this (repeatable)")
    ap.add_argument("--list", action="store_true", help="list every marked sample and exit")
    ap.add_argument("--keep", action="store_true", help="stack mode: do not remove what the run created")
    args = ap.parse_args()

    all_samples = {p: extract(p) for p in pages()}
    errors = lint([x for xs in all_samples.values() for x in xs])
    if errors:
        print("\n".join(errors))
        print(f"{len(errors)} sample(s) need a doctest marker (see scripts/doc_tests.py)")
        return 1
    marked = [x for xs in all_samples.values() for x in xs if x.mode]
    if args.list:
        for x in marked:
            extra = f"  ({x.opts['reason']})" if x.mode == "skip" else ""
            print(f"{x.mode:<7} {x.where} {x.lang}{extra}")
        counts = {m: sum(1 for x in marked if x.mode == m) for m in ("offline", "plan", "stack", "prodlike", "skip")}
        print(f"{len(marked)} marked samples: " + ", ".join(f"{n} {m}" for m, n in counts.items()))
        return 0

    modes = {"offline": {"offline", "plan"}, "stack": {"stack"}, "prodlike": {"prodlike"}, "all": {"offline", "plan", "stack"}}[args.mode]
    selected = {p: xs for p, xs in all_samples.items() if not args.page or any(f in str(p) for f in args.page)}
    scratch = Path(tempfile.mkdtemp(prefix="qstudio-doctest-"))
    outcomes: list[Outcome] = []
    sessions: dict[str, Session] = {}
    stack_url = os.environ.get("QSTUDIO_DOCTEST_URL", "").rstrip("/")
    try:
        if modes & {"offline", "plan"}:
            api = start_offline_api(scratch)
            (scratch / "offline-cli").mkdir()
            sessions["offline"] = sign_in(api, api, scratch / "offline-cli", stack=False)
        if "stack" in modes and stack_url:
            web = os.environ.get("QSTUDIO_DOCTEST_WEB", stack_url.removesuffix("/api")).rstrip("/")
            (scratch / "stack-cli").mkdir()
            sessions["stack"] = sign_in(stack_url, web, scratch / "stack-cli", stack=True)
        if "prodlike" in modes and os.environ.get("QSTUDIO_DOCTEST_PRODLIKE"):
            # No sign-in: the samples manage the production-like stack themselves (docker compose).
            pl_web = f"http://127.0.0.1:{os.environ.get('PL_WEB_PORT', '19080')}"
            (scratch / "prodlike-cli").mkdir()
            sessions["prodlike"] = Session(f"{pl_web}/api", pl_web, PLACEHOLDER_EMAIL, "", scratch / "prodlike-cli" / "cli.json")
        for page, samples in selected.items():
            for group, group_modes in (("offline", {"offline", "plan"}), ("stack", {"stack"}), ("prodlike", {"prodlike"})):
                want = modes & group_modes
                todo = [x for x in samples if x.mode in want]
                if not todo:
                    continue
                if group not in sessions:
                    why = "QSTUDIO_DOCTEST_PRODLIKE is not set (needs Docker and the production-like images)" if group == "prodlike" else "QSTUDIO_DOCTEST_URL is not set (no running platform)"
                    outcomes += [Outcome(x, "skipped", why) for x in todo]
                    continue
                print(f"{page.relative_to(ROOT)} [{group}]", flush=True)
                outcomes += run_page(page, todo, sessions[group], scratch / group, want)
    finally:
        if "stack" in sessions and not args.keep:
            cleanup(sessions["stack"])
        shutil.rmtree(scratch, ignore_errors=True)

    skipped_markers = [x for xs in selected.values() for x in xs if x.mode == "skip"]
    passed = sum(o.status == "passed" for o in outcomes)
    failed = [o for o in outcomes if o.status == "failed"]
    skipped = [o for o in outcomes if o.status == "skipped"]
    print()
    print(f"doc tests ({args.mode}): {len(outcomes)} selected, {passed} passed, {len(failed)} failed, {len(skipped)} skipped; {len(skipped_markers)} marked skip")
    reasons: dict[str, int] = {}
    for o in skipped:
        reasons[o.detail] = reasons.get(o.detail, 0) + 1
    for x in skipped_markers:
        reasons[f"marked skip: {x.opts.get('reason')}"] = reasons.get(f"marked skip: {x.opts.get('reason')}", 0) + 1
    for reason, n in sorted(reasons.items()):
        print(f"  skipped {n}: {reason}")
    for o in failed:
        print(f"FAILED {o.sample.where}\n{indent(o.detail)}")
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
