"""Commands that work on local files, without a server (validate, build, run, verify),
and ``sync``, which keeps a file and an open canvas in step through the platform.

    qstudio validate graph.qgraph.yaml
    qstudio build graph.qgraph.yaml > ir.json
    qstudio run graph.qgraph.yaml --backend menos --shots 4096
    qstudio verify graph.qgraph.yaml          # the file's `verify:` specs, exactly
    qstudio sync graph.qgraph.yaml            # live: file <-> canvas

They need the simulation stack: ``pip install "qstudio-cli[local]"`` (the
platform's own environment has it).
"""

from __future__ import annotations

import hashlib
import json
import time
from pathlib import Path
from typing import Any

import typer

from .main import app, call, fail, load


def _sdk() -> Any:
    try:
        import qstudio
    except ImportError:
        fail('Local commands need the simulation stack: pip install "qstudio-cli[local]".')
    return qstudio


def _graph(path: Path) -> Any:
    qs = _sdk()
    if not path.exists():
        fail(f"No such file: {path}")
    try:
        return qs.Graph.from_doc(qs.load_doc(path))
    except Exception as exc:
        fail(f"{path}: {exc}")


@app.command()
def validate(file: Path) -> None:
    """Check a graph exactly as the canvas does: errors and warnings, with their codes."""
    report = _graph(file).validate()
    for d in report["errors"]:
        typer.secho(f"error   {d.get('code', '')}: {d['message']}", fg=typer.colors.RED)
    for d in report["warnings"]:
        typer.secho(f"warning {d.get('code', '')}: {d['message']}", fg=typer.colors.YELLOW)
    if not report["ok"]:
        raise typer.Exit(1)
    typer.echo(f"{file}: valid ({len(report['warnings'])} warning(s))")


@app.command()
def build(file: Path, out: Path | None = typer.Option(None, "--out", "-o", help="Write the IR here (default: stdout)")) -> None:
    """The graph's IR (qstudio-ir), deterministic: the same file always gives the same IR and hash."""
    ir = _graph(file).build()
    text = json.dumps(ir, indent=2, sort_keys=True)
    if out:
        out.write_text(text + "\n")
        typer.echo(f"{out}: {ir['schema']} {ir['content_hash']}")
    else:
        typer.echo(text)


@app.command()
def run(
    file: Path,
    backend: str = typer.Option("menos", help="Any installed backend (menos, aer_shots, …)"),
    shots: int | None = typer.Option(None),
    seed: int | None = typer.Option(1234),
    json_out: bool = typer.Option(False, "--json", help="The full result as JSON"),
    sweep: Path | None = typer.Option(None, "--sweep", help="A sweep (YAML or JSON: {params, sample}): run one circuit stage at every point"),
    csv_out: Path | None = typer.Option(None, "--csv", help="With --sweep: write the points as CSV rows"),
) -> None:
    """Run on this machine; prints each output (counts, values, energies…)."""
    spec = None
    if sweep is not None:
        import yaml

        try:
            spec = yaml.safe_load(sweep.read_text())
        except (OSError, yaml.YAMLError) as exc:
            fail(f"cannot read the sweep {sweep}: {exc}")
    try:
        result = _graph(file).run(backend=backend, shots=shots, seed=seed, sweep=spec)
    except Exception as exc:
        fail(f"run failed: {exc}")
    if json_out:
        typer.echo(json.dumps(result, indent=2, default=str))
        return
    if spec is not None:
        from qstudio import sweep_rows

        stage = next(s for s in result["stages"] if s.get("sweep"))
        sw = stage["sweep"]
        typer.secho(f"{stage['id']}: {sw['total']} points on {stage['backend']} ({sw['computed']} computed) in {stage['elapsed_ms']} ms; compiled once", bold=True)
        rows = sweep_rows(result)
        if csv_out is not None:
            import csv

            with csv_out.open("w", newline="") as fh:
                writer = csv.DictWriter(fh, fieldnames=list(rows[0]))
                writer.writeheader()
                writer.writerows(rows)
            typer.echo(f"wrote {len(rows)} rows to {csv_out}")
        else:
            for point in sw["points"][:20]:
                values = ", ".join(f"{k}={v:.4g}" for k, v in point["values"].items())
                text = json.dumps(point.get("outputs") or point.get("probabilities"), default=str)
                typer.echo(f"  {values}: {text[:200]}{'…' if len(text) > 200 else ''}")
            if sw["total"] > 20:
                typer.echo(f"  … {sw['total'] - 20} more (use --csv FILE or --json)")
        return
    for stage in result["stages"]:
        engine = (stage.get("metadata") or {}).get("method") or stage.get("engine")
        typer.secho(f"{stage['id']} [{stage['engine']}] on {stage.get('backend', '—')} ({engine}) in {stage['elapsed_ms']} ms", bold=True)
        for key, value in (stage.get("outputs") or {}).items():
            if isinstance(value, dict) and "fragment" in value:
                continue
            text = json.dumps(value, default=str)
            typer.echo(f"  {key}: {text[:300]}{'…' if len(text) > 300 else ''}")


@app.command()
def verify(file: Path) -> None:
    """Check every spec in the file's `verify:` section (exact unitary equivalence); exit 1 on any failure."""
    g = _graph(file)
    if not g.specs:
        fail(f"{file} has no `verify:` section (node id: {{kind: truth_table|circuit|matrix, …}})")
    failed = 0
    for node_id, res in g.verify().items():
        if res.get("passed"):
            typer.secho(f"verified  {node_id}: equal to its spec (max difference {res.get('max_difference', 0):.1e})", fg=typer.colors.GREEN)
        else:
            failed += 1
            typer.secho(f"FAILED    {node_id}: {res.get('reason')}", fg=typer.colors.RED)
            if res.get("marked_by_block") is not None:
                typer.echo(f"          block marks {res['marked_by_block']}, spec marks {res['marked_by_spec']}")
    if failed:
        raise typer.Exit(1)


# -- sync: a file and the canvas, through the platform ------------------------------------------
def _sha(text: str) -> str:
    return hashlib.sha256(text.encode()).hexdigest()


def _state_path(file: Path) -> Path:
    return file.parent / ".qstudio" / "sync.json"


def _read_state(file: Path) -> dict[str, Any]:
    p = _state_path(file)
    return json.loads(p.read_text()).get(file.name, {}) if p.exists() else {}


def _write_state(file: Path, entry: dict[str, Any]) -> None:
    p = _state_path(file)
    p.parent.mkdir(exist_ok=True)
    data = json.loads(p.read_text()) if p.exists() else {}
    data[file.name] = entry
    p.write_text(json.dumps(data, indent=2) + "\n")


@app.command()
def sync(
    file: Path,
    interval: float = typer.Option(0.5, help="Seconds between checks of the file and the platform"),
    once: bool = typer.Option(False, help="Sync one step (push or pull) and exit, instead of watching"),
) -> None:
    """Keep a .qgraph.yaml file and the canvas in step: edits on either side reach the other.

    The file becomes a workflow on the platform (opened in the canvas from the
    project's Synced files, or at the printed link). Saving the file pushes it;
    canvas edits are written back to the file. If both changed at once, the
    canvas version wins and your file edit is kept beside it as
    ``<file>.conflict.qgraph.yaml``.
    """
    qs = _sdk()
    if not file.exists():
        fail(f"No such file: {file}")
    state = _read_state(file)
    text = file.read_text()
    doc = qs.qgraph.loads(text)
    if not state.get("workflow"):
        created = call("POST", "/workflows", json={"doc": doc, "source": file.name})
        state = {"workflow": created["id"], "version": created["version"], "sha": _sha(text)}
        _write_state(file, state)
        typer.echo(f"{file} is now workflow {created['id']}; open it in the canvas from Synced files ({load().get('url', '').removesuffix('/api')}/?workflow={created['id']}).")
    # What the file held at the last sync (kept across runs): a difference is a local edit.
    last_sha = state.get("sha")
    while True:
        text = file.read_text()
        if _sha(text) != last_sha:
            try:
                doc = qs.qgraph.loads(text)
            except Exception as exc:
                typer.secho(f"{file}: not pushed: {exc}", fg=typer.colors.YELLOW)
                last_sha = _sha(text)
            else:
                r = call("PUT", f"/workflows/{state['workflow']}", json={"doc": doc, "base_version": state["version"]}, _allow=(409,))
                detail = r.get("detail") if isinstance(r.get("detail"), dict) else {}
                if detail.get("conflict"):
                    conflict = file.with_name(file.name.removesuffix(".qgraph.yaml") + ".conflict.qgraph.yaml")
                    conflict.write_text(text)
                    server = detail["current"]
                    pulled = qs.qgraph.dumps(server["doc"])
                    file.write_text(pulled)
                    last_sha = _sha(pulled)
                    state["version"] = server["version"]
                    typer.secho(f"conflict: the canvas changed it too; its version is in {file}, yours in {conflict}", fg=typer.colors.YELLOW)
                else:
                    state["version"] = r["version"]
                    last_sha = _sha(text)
                    typer.echo(f"pushed {file} → version {r['version']}")
                state["sha"] = last_sha
                _write_state(file, state)
        else:
            server = call("GET", f"/workflows/{state['workflow']}")
            if server["version"] > state["version"]:
                pulled = qs.qgraph.dumps({**server["doc"], "verify": server["doc"].get("verify")})
                file.write_text(pulled)
                last_sha = _sha(pulled)
                state["version"], state["sha"] = server["version"], last_sha
                _write_state(file, state)
                typer.echo(f"pulled version {server['version']} from the canvas → {file}")
        if once:
            return
        time.sleep(interval)
