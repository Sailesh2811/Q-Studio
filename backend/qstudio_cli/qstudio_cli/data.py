"""``qstudio dataset`` and ``qstudio artifacts``: datasets and run artifacts from the terminal.

    qstudio dataset upload iris.csv --name iris --tag tabular
    qstudio dataset list
    qstudio dataset pull iris@2 --out iris.csv
    qstudio artifacts list --run 01a1…
    qstudio artifacts get art_… --out counts.json
    qstudio artifacts lineage art_…

Uploads are resumable: the CLI remembers each file's upload session (in
``~/.qstudio/uploads.json``), so running the same upload again after an
interruption sends only the parts the server doesn't have. The server checks
the SHA-256 the CLI computed.
"""

from __future__ import annotations

import hashlib
import json
from pathlib import Path
from typing import Any

import httpx
import typer

from .main import call, config_path, fail, make_client

dataset_app = typer.Typer(help="Datasets: upload, list, download.", no_args_is_help=True)
artifacts_app = typer.Typer(help="Artifacts runs saved: list, download, lineage.", no_args_is_help=True)


def _sessions_path() -> Path:
    return config_path().parent / "uploads.json"


def _sessions() -> dict[str, Any]:
    p = _sessions_path()
    return json.loads(p.read_text()) if p.exists() else {}


def _remember(key: str, value: dict[str, Any] | None) -> None:
    data = _sessions()
    if value is None:
        data.pop(key, None)
    else:
        data[key] = value
    p = _sessions_path()
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(json.dumps(data, indent=2))
    p.chmod(0o600)


def _sha256(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as f:
        while chunk := f.read(4 * 1024 * 1024):
            h.update(chunk)
    return h.hexdigest()


def _fmt_bytes(n: int) -> str:
    for unit in ("B", "KB", "MB", "GB"):
        if n < 1024 or unit == "GB":
            return f"{n:.0f} {unit}" if unit == "B" else f"{n:.1f} {unit}"
        n /= 1024  # type: ignore[assignment]
    return f"{n} B"


@dataset_app.command("upload")
def dataset_upload(
    file: Path = typer.Argument(..., exists=True, dir_okay=False, readable=True, help="CSV, TSV, JSON(L), Parquet, Arrow, NPY/NPZ, HDF5, PNG/JPEG or a zip of images"),
    name: str | None = typer.Option(None, help="Dataset name (default: the file name). An existing name gets a new version."),
    dataset: str | None = typer.Option(None, "--dataset", help="Add a version to this dataset id instead"),
    description: str | None = typer.Option(None),
    tag: list[str] = typer.Option([], "--tag", help="Tag (repeatable)"),
) -> None:
    """Upload a file as a dataset version (resumable; checksum verified by the server)."""
    stat = file.stat()
    key = f"{file.resolve()}:{stat.st_size}:{int(stat.st_mtime)}"
    prior = _sessions().get(key)
    session = None
    if prior:
        r = make_client().get(f"/v1/uploads/{prior['upload_id']}")
        if r.status_code == 200:
            session = r.json()
            typer.echo(f"Resuming: the server has {len(session['parts_received'])} of {session['parts_total']} parts.")
        else:
            _remember(key, None)
    if session is None:
        typer.echo(f"Checksumming {file.name} ({_fmt_bytes(stat.st_size)})…")
        sha = _sha256(file)
        session = call("POST", "/v1/uploads", json={"filename": file.name, "size": stat.st_size, "sha256": sha})
        _remember(key, {"upload_id": session["upload_id"], "sha256": sha})
    chunk = int(session["chunk_bytes"])
    missing = sorted(set(range(int(session["parts_total"]))) - set(session["parts_received"]))
    with file.open("rb") as f:
        for i, n in enumerate(missing, 1):
            f.seek(n * chunk)
            call("PUT", f"/v1/uploads/{session['upload_id']}/parts/{n}", content=f.read(chunk), headers={"content-type": "application/octet-stream"})
            typer.echo(f"\r  part {i}/{len(missing)}", nl=False)
    if missing:
        typer.echo("")
    body: dict[str, Any] = {"dataset_id": dataset} if dataset else {"name": name or file.stem}
    if description:
        body["description"] = description
    if tag:
        body["tags"] = list(tag)
    typer.echo("Reading the file and computing statistics on the server…")
    out = call("POST", f"/v1/uploads/{session['upload_id']}/complete", json=body)
    _remember(key, None)
    v = out["version"]
    meta = v["metadata"]
    typer.echo(f"{out['dataset']['name']} {v['ref']}: {meta['rows']} rows × {len(meta['columns'])} columns, {meta['missing']} missing values · {v['format']} · checks: {v['scan']}")
    if out.get("note"):
        typer.echo(out["note"])


@dataset_app.command("list")
def dataset_list(q: str | None = typer.Option(None, "--q", help="Search names and descriptions")) -> None:
    """Your datasets: id, latest version, rows × columns, size."""
    rows = call("GET", "/v1/datasets", params={"q": q} if q else None)
    if not rows:
        typer.echo("No datasets.")
    for d in rows:
        latest = d.get("latest")
        size = f"v{latest['version']} · {latest['rows']} × {latest['columns']} · {latest['format']} · {_fmt_bytes(latest['bytes'])}" if latest else "no versions"
        typer.echo(f"{d['id']:<36} {d['name']:<24} {size}")


def _resolve(ref: str) -> tuple[str, str]:
    """``id@version``, ``name@version`` or a bare id/name (latest) → (dataset id, version)."""
    target, _, version = ref.partition("@")
    version = version or "latest"
    if not target.startswith("ds_"):
        found = [d for d in call("GET", "/v1/datasets") if d["name"] == target]
        if not found:
            fail(f"No dataset named {target!r}.")
        target = found[0]["id"]
    return target, version


@dataset_app.command("pull")
def dataset_pull(
    ref: str = typer.Argument(..., help="DATASET[@VERSION]: an id or name; latest when no version"),
    out: Path | None = typer.Option(None, "--out", "-o", help="Where to write it (default: the original file name)"),
    parquet: bool = typer.Option(False, "--parquet", help="The table as Parquet instead of the original file"),
) -> None:
    """Download a dataset version (the original file, or its Parquet table)."""
    ds, version = _resolve(ref)
    meta = call("GET", f"/v1/datasets/{ds}/versions/{version}")
    signed = call("GET", f"/v1/datasets/{ds}/versions/{version}/download", params={"form": "parquet" if parquet else "original"})
    dest = out or Path(f"{Path(meta['filename']).stem}.v{meta['version']}.parquet" if parquet else meta["filename"])
    _fetch(signed["url"], dest)
    if not parquet and _sha256(dest) != meta["sha256"]:
        dest.unlink(missing_ok=True)
        fail("The download did not match the version's SHA-256; nothing was kept.")
    typer.echo(f"{meta['ref']} → {dest} ({_fmt_bytes(dest.stat().st_size)})")


def _fetch(url: str, dest: Path) -> None:
    client = make_client() if url.startswith("/") else httpx.Client(timeout=300)
    with client.stream("GET", url) as r:
        if r.status_code != 200:
            fail(f"{r.status_code}: the download link was refused")
        with dest.open("wb") as f:
            for chunk in r.iter_bytes():
                f.write(chunk)


@artifacts_app.command("list")
def artifacts_list(
    run: str | None = typer.Option(None, "--run", help="One run's artifacts"),
    workflow: str | None = typer.Option(None, "--workflow", help="A workflow id"),
    kind: str | None = typer.Option(None, "--kind", help="counts, plot, code, model, report, …"),
    tag: str | None = typer.Option(None, "--tag"),
    limit: int = typer.Option(50),
) -> None:
    """Artifacts, newest first."""
    params = {k: v for k, v in {"run_id": run, "workflow_id": workflow, "kind": kind, "tag": tag, "limit": limit}.items() if v}
    res = call("GET", "/v1/artifacts", params=params)
    if not res["items"]:
        typer.echo("No artifacts.")
    for a in res["items"]:
        flags = ("" if a["complete"] else " incomplete") + (" from-cache" if a["cached_from"] else "")
        typer.echo(f"{a['id']:<36} {a['kind']:<13} {a['format']:<8} {_fmt_bytes(a['bytes']):>9}  {a['name']}{flags}")
    if res["total"] > len(res["items"]):
        typer.echo(f"… {res['total'] - len(res['items'])} more (--limit)")


@artifacts_app.command("get")
def artifacts_get(art_id: str, out: Path | None = typer.Option(None, "--out", "-o", help="Where to write it")) -> None:
    """Download an artifact (its bytes are checked against its SHA-256)."""
    meta = call("GET", f"/v1/artifacts/{art_id}")
    signed = call("GET", f"/v1/artifacts/{art_id}/download")
    ext = {"qasm": "qasm", "py": "py", "csv": "csv", "parquet": "parquet", "svg": "svg", "npy": "npy"}.get(meta["format"], "json")
    dest = out or Path(f"{art_id}.{ext}")
    _fetch(signed["url"], dest)
    if _sha256(dest) != meta["sha256"]:
        dest.unlink(missing_ok=True)
        fail("The download did not match the artifact's SHA-256; nothing was kept.")
    typer.echo(f"{meta['name']} ({meta['kind']}) → {dest}")


@artifacts_app.command("lineage")
def artifacts_lineage(art_id: str, as_json: bool = typer.Option(False, "--json")) -> None:
    """Where an artifact came from: node, run, graph and IR, datasets, versions, seed."""
    res = call("GET", f"/v1/artifacts/{art_id}/lineage")
    if as_json:
        typer.echo(json.dumps(res, indent=2))
        return
    lin = res["lineage"]
    rows = [
        ("artifact", f"{res['artifact']['name']} ({res['artifact']['kind']}, {'complete' if res['artifact']['complete'] else 'incomplete'})"),
        ("produced by", f"{lin.get('node') or '-'}{'.' + lin['port'] if lin.get('port') else ''} · stage {lin.get('stage') or '-'}"),
        ("run", lin["run"]),
        ("workflow", f"{(lin.get('workflow') or {}).get('name') or '-'} ({(lin.get('workflow') or {}).get('id') or '-'})"),
        ("graph", lin.get("graph_hash") or "-"),
        ("IR", f"{lin.get('ir_hash')} ({lin.get('ir_schema')})"),
        ("datasets", ", ".join(f"{d['dataset_id']}@{d['version']}" for d in lin.get("datasets") or []) or "none"),
        ("backend", lin.get("backend") or ", ".join(lin.get("backends") or [])),
        ("seed", ", ".join(f"{b}={s}" for b, s in (lin.get("seeds") or {}).items()) or "none"),
        ("versions", ", ".join(f"{k} {v}" for k, v in (lin.get("versions") or {}).items())),
    ]
    if res["cached_from"]:
        rows.append(("from cache", res["cached_from"][0].get("id", "")))
    if res["dependents"]:
        rows.append(("depended on by", ", ".join(f"{d['ref_type']} {d['ref_id']}" for d in res["dependents"])))
    for k, v in rows:
        typer.echo(f"{k:<15} {v}")
