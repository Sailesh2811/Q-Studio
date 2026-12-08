"""qstudio: work with the Qaulium Studio API running on this machine.

    qstudio doctor                      # check this machine and the local API
    qstudio serve                       # the API on this machine
    qstudio migrate                     # apply database migrations
    qstudio backup run|list|status|verify|restore|prune|drill   # encrypted backups
    qstudio alerts list|check|test       # operations alerts (config/alerts.yaml)
    qstudio queue status|dead            # run queues: depth, oldest job, workers, dead letters
    qstudio dataset upload iris.csv --name iris
    qstudio artifacts list --run <run id>
    qstudio service ls · qstudio volume snapshot data · qstudio job run nightly · qstudio exec api -- sh
    qstudio storage cp ./report.pdf qs://uploads/report.pdf   # buckets and objects (Storage)
    qstudio fn deploy ./hello --name hello --project shop      # functions: deploy, invoke, logs, aliases (Functions)

There is no sign-in: the CLI talks to the local API (http://127.0.0.1:8000, or the ``url`` in
~/.qstudio/cli.json) as the single local user.
"""

from __future__ import annotations

import json
import qstudio_config
from pathlib import Path
from typing import Any

import httpx
import typer

app = typer.Typer(help=__doc__.split("\n\n")[0], no_args_is_help=True, add_completion=False)
keys_app = typer.Typer(help="`keys rotate` rotates the master QSTUDIO_SECRET_KEY.", no_args_is_help=True)
app.add_typer(keys_app, name="keys")


def config_path() -> Path:
    return Path(qstudio_config.environ.get("QSTUDIO_CLI_CONFIG") or Path.home() / ".qstudio" / "cli.json")


def _read_file() -> dict[str, Any]:
    p = config_path()
    return json.loads(p.read_text()) if p.exists() else {}


def _write_file(cfg: dict[str, Any]) -> None:
    p = config_path()
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(json.dumps(cfg, indent=2))
    p.chmod(0o600)


def load() -> dict[str, Any]:
    """The settings (the local API's URL and the org); there is no sign-in."""
    return _read_file()


def save(cfg: dict[str, Any]) -> None:
    _write_file(cfg)


LOCAL_API = "http://127.0.0.1:8000"


def make_client() -> Any:
    """An HTTP client for the platform API (tests replace this)."""
    cfg = load()
    headers = {"X-Qstudio-Org": cfg["org"]} if cfg.get("org") else {}
    return httpx.Client(base_url=(cfg.get("url") or LOCAL_API).rstrip("/"), headers=headers, timeout=120)


def fail(message: str, code: int = 1) -> None:
    typer.secho(message, fg=typer.colors.RED, err=True)
    raise typer.Exit(code)


def call(method: str, path: str, _allow: tuple[int, ...] = (), **kw: Any) -> Any:
    r = make_client().request(method, path, **kw)
    if r.status_code >= 400 and r.status_code not in _allow:
        try:
            detail = r.json().get("detail")
        except ValueError:
            detail = r.text
        if isinstance(detail, dict):
            hint = detail.get("hint")
            detail = (detail.get("message") or json.dumps(detail)) + (f"\nFix: {hint}" if hint else "")
        fail(f"{r.status_code}: {detail}")
    return r.json()


def stream(path: str) -> Any:
    """Yield (event, data) from a server-sent-events endpoint."""
    with make_client().stream("GET", path, timeout=None) as r:
        event = "message"
        for line in r.iter_lines():
            if line.startswith("event: "):
                event = line[7:]
            elif line.startswith("data: "):
                yield event, json.loads(line[6:])
                event = "message"


@app.command()
def serve(
    host: str = typer.Option("127.0.0.1", help="The browser-facing address"),
    port: int = typer.Option(8000),
    gateway: bool = typer.Option(True, help="Also listen on the instances network, so deployed instances reach this API"),
) -> None:
    """Run the platform API on this machine (needs the full install: uv sync)."""
    try:
        from qstudio_api.serve import serve as run_api
    except ImportError:
        fail("`qstudio serve` runs the API from this checkout: install it with `uv sync` at the repository root.")
    run_api(host, port, detect=gateway)


SYMBOL = {"pass": ("✔", typer.colors.GREEN), "warn": ("!", typer.colors.YELLOW), "fail": ("✘", typer.colors.RED), "skip": ("–", None)}


@app.command()
def doctor(
    url: str | None = typer.Option(None, help="The platform API to ask (default: the one you logged in to, else http://localhost:8000)"),
    offline: bool = typer.Option(False, help="Skip the checks that go to the internet"),
    as_json: bool = typer.Option(False, "--json", help="Print the report as JSON"),
) -> None:
    """Check everything a deploy needs, and say how to fix what is wrong."""
    cfg = load()
    base = (url or cfg.get("url") or "http://localhost:8000").rstrip("/")
    headers: dict[str, str] = {}
    report: dict[str, Any] | None = None
    api_error = None
    try:
        r = httpx.get(f"{base}/v1/deploy/health", params={"network": not offline}, headers=headers, timeout=60)
        if r.status_code == 200:
            report = r.json()
        else:
            api_error = f"HTTP {r.status_code}: {r.text[:200]}"
    except httpx.HTTPError as exc:
        api_error = f"{type(exc).__name__}: {exc}"
    if report is None:
        try:
            from qstudio_api import doctor as local
        except ImportError:
            fail(f"The API at {base} did not answer ({api_error}), and the local checks need the full install (uv sync).")
        report = local.run(network=not offline)
        report["checks"].insert(
            0,
            {"id": "api", "title": "Platform API", "status": "fail", "detail": f"{base} did not answer ({api_error}); these are this machine's checks only.", "fix": "Start it with `qstudio serve`, or `docker compose up -d` (then use --url http://localhost:8080/api).", "ms": 0},
        )
        report["status"] = "fail"
    if as_json:
        typer.echo(json.dumps(report, indent=2))
    else:
        typer.echo(f"Deployment health ({'checked by the API at ' + base if report['where'] == 'api' else 'this machine'}):")
        for c in report["checks"]:
            mark, color = SYMBOL.get(c["status"], ("?", None))
            typer.secho(f" {mark} {c['title']}: {c['detail']}", fg=color)
            if c.get("fix") and c["status"] in ("fail", "warn"):
                typer.echo(f"     fix: {c['fix']}")
    if report["status"] == "fail":
        raise typer.Exit(1)


def _print_report(report: dict[str, Any], title: str, as_json: bool) -> None:
    if as_json:
        typer.echo(json.dumps(report, indent=2))
        return
    typer.echo(title)
    for c in report["checks"]:
        mark, color = SYMBOL.get(c["status"], ("?", None))
        typer.secho(f" {mark} {c['title']}: {c['detail']}", fg=color)
        if c.get("fix") and c["status"] in ("fail", "warn"):
            typer.echo(f"     fix: {c['fix']}")


@app.command(context_settings={"allow_extra_args": True, "ignore_unknown_options": True})
def migrate(ctx: typer.Context) -> None:
    """Apply the database migrations under a database lock (the release step; --check only reports)."""
    try:
        from qstudio_api.migrate import main as migrate_main
    except ImportError:
        fail("migrate needs the full install (uv sync).")
    raise typer.Exit(migrate_main(list(ctx.args)))


@app.command(context_settings={"allow_extra_args": True, "ignore_unknown_options": True})
def backup(ctx: typer.Context) -> None:
    """Encrypted backups: run, list, status, verify, restore (into a scratch directory), prune, drill."""
    try:
        from qstudio_api.backup import main as backup_main
    except ImportError:
        fail("backup needs the full install (uv sync).")
    raise typer.Exit(backup_main(list(ctx.args)))


@app.command(context_settings={"allow_extra_args": True, "ignore_unknown_options": True})
def ledger(ctx: typer.Context) -> None:
    """The Batteries ledger: check (reconcile; exit 1 on drift)."""
    try:
        from qstudio_api.ledger_check import main as ledger_main
    except ImportError:
        fail("ledger needs the full install (uv sync).")
    raise typer.Exit(ledger_main(list(ctx.args)))


@app.command(context_settings={"allow_extra_args": True, "ignore_unknown_options": True})
def alerts(ctx: typer.Context) -> None:
    """Operations alerts (config/alerts.yaml): list, check (evaluate once; exit 1 if any breaches), test (webhook)."""
    try:
        from qstudio_api.ops import main as ops_main
    except ImportError:
        fail("alerts needs the full install (uv sync).")
    raise typer.Exit(ops_main(["alerts", *ctx.args]))


@app.command(context_settings={"allow_extra_args": True, "ignore_unknown_options": True})
def queue(ctx: typer.Context) -> None:
    """The run queues: status (depth, oldest job, workers, dead letters), dead (list the dead letters)."""
    try:
        from qstudio_api.ops import main as ops_main
    except ImportError:
        fail("queue needs the full install (uv sync).")
    raise typer.Exit(ops_main(["queue", *ctx.args]))


@app.command(context_settings={"allow_extra_args": True, "ignore_unknown_options": True})
def retention(ctx: typer.Context) -> None:
    """Retention and deletion jobs: run [--dry-run] [--job NAME] (each audited)."""
    try:
        from qstudio_api.retention import main as retention_main
    except ImportError:
        fail("retention needs the full install (uv sync).")
    raise typer.Exit(retention_main(list(ctx.args)))


@app.command(name="admin-contract", context_settings={"allow_extra_args": True, "ignore_unknown_options": True})
def admin_contract(ctx: typer.Context) -> None:
    """The admin app's database contract: enable-login, disable-login, status, sql (PostgreSQL; Phase 2.2)."""
    try:
        from qstudio_api.admin_contract.__main__ import main as contract_main
    except ImportError:
        fail("admin-contract needs the full install (uv sync).")
    raise typer.Exit(contract_main(list(ctx.args)))


@app.command(name="seed-dev", context_settings={"allow_extra_args": True, "ignore_unknown_options": True})
def seed_dev(ctx: typer.Context) -> None:
    """Demo data for development and benchmarks, in this machine's database (refused in production)."""
    try:
        from qstudio_api.seed_dev import main as seed_main
    except ImportError:
        fail("seed-dev needs the platform installed here (run it from the repository with `uv run`).")
    raise typer.Exit(seed_main(list(ctx.args)))


@keys_app.command("rotate")
def keys_rotate(dry_run: bool = typer.Option(False, "--dry-run", help="Count what would change; write nothing.")) -> None:
    """Rotate the master key QSTUDIO_SECRET_KEY (not an instance API key): re-seal every stored secret.

    Runs on the server, against the database the API uses (QSTUDIO_DATABASE_URL or QSTUDIO_DB).
    First set the new key as QSTUDIO_SECRET_KEY and the old one in QSTUDIO_SECRET_KEY_PREVIOUS, and
    restart the API and workers; then run this. Every secret sealed with an old key is re-sealed with
    the new one, stored signatures are re-signed and the database's key check is updated. It is safe
    to run again. Afterwards remove QSTUDIO_SECRET_KEY_PREVIOUS and restart.
    See docs/deploy/operators/secret-key-rotation.md.
    """
    try:
        from qstudio_api.secret_keys import SecretKeyError, rotate
        from qstudio_api.store import open_store
    except ImportError:
        fail("keys rotate runs where the platform is installed (on the API's host or container, or from the repository with `uv run`).")
    try:
        out = rotate(open_store(), dry_run=dry_run)
    except (SecretKeyError, ValueError) as exc:
        fail(str(exc))
    verb = "would re-seal" if dry_run else "re-sealed"
    typer.echo(f"Key ID {out['key_id']}{' (dry run: nothing written)' if dry_run else ''}")
    for table, n in sorted(out["tables"].items()):
        typer.echo(f"  {table:<30} {verb} {n['resealed']:>5}   already current {n['current']:>5}   unreadable {n['failed']:>3}")
    for f in out["failures"]:
        typer.secho(f"  unreadable: {f}", fg=typer.colors.RED, err=True)
    if out["failures"]:
        fail("Some values could not be opened with any configured key; the key check was not updated. Add the key they were sealed with to QSTUDIO_SECRET_KEY_PREVIOUS and run again.")
    if not dry_run:
        typer.echo("Done. Remove QSTUDIO_SECRET_KEY_PREVIOUS and restart the API and workers.")


from . import local  # noqa: E402,F401  (registers validate, build, run, verify, sync)
from .data import artifacts_app, dataset_app  # noqa: E402

app.add_typer(dataset_app, name="dataset")
app.add_typer(artifacts_app, name="artifacts")

if __name__ == "__main__":
    app()
