"""The artifact store: what runs produce, saved with lineage, immutable, deduplicated.

An artifact is a row (kind, name, format, size, preview, lineage) over a
content-addressed blob (``blobs/<org>/<sha256>``, via ``Blobs`` on the
``ArtifactStore`` drivers: the local filesystem by default, S3-compatible
storage when configured). Rows never change. The same bytes are stored once
per org however many artifacts name them; a run served from the cache gets
rows that point at the original run's artifacts (``cached_from``) and stores
nothing new.

Lineage is recorded with every artifact: producing node and port, stage, run,
workflow, graph hash (the graph version), IR hash, the dataset versions the
run read, SDK and runtime versions, backend, conditions and seed. "Where did
this come from?" is answered from the row alone; "Re-run exactly" re-runs the
recorded IR.

Deleting shows dependents first (deployments, cached copies); retention
policies (keep all, keep the last N versions, expire after N days) are
enforced on every save and hourly, and never delete an artifact something
depends on. No secret value is ever written into an artifact.
"""

from __future__ import annotations

import json
import threading
import time
from collections.abc import Callable
from dataclasses import dataclass, field
from typing import Any

from ..blobs import Blobs
from ..objects import ObjectStore
from ..store import SqlStore, uuid7

#: The storage interface behind artifacts (and datasets): ``LocalObjectStore``
#: (default, a directory) or ``S3ObjectStore`` (MinIO or any S3-compatible service).
ArtifactStore = ObjectStore

KINDS = ("counts", "probabilities", "expectation", "params", "model", "values", "table", "sweep_table", "plot", "plot_data", "code", "ir", "report", "checkpoint", "saved", "fields", "frames")
INLINE_PREVIEW_MAX = 2 * 1024 * 1024
TEXT_FORMATS = {"json", "csv", "qasm", "py", "svg", "md", "txt", "ipynb"}


class ArtifactError(ValueError):
    def __init__(self, message: str, status: int = 422, detail: Any = None) -> None:
        super().__init__(message)
        self.status = status
        self.detail = {"message": message, **detail} if isinstance(detail, dict) else (detail if detail is not None else message)


@dataclass
class NewArtifact:
    kind: str
    name: str
    data: bytes
    format: str
    media_type: str
    node: str | None = None
    port: str | None = None
    stage: str | None = None
    preview: dict[str, Any] = field(default_factory=dict)
    tags: list[str] = field(default_factory=list)
    #: Extra lineage for this artifact (e.g. the stage's backend).
    lineage: dict[str, Any] = field(default_factory=dict)
    #: ``(sha256, bytes)`` of a blob the run already stored (a simulation's frames and fields, written by
    #: the worker through ``frames.BlobFieldStore``): the row references it and ``data`` stays empty.
    stored: tuple[str, int] | None = None


@dataclass
class RunContext:
    """Lineage shared by every artifact of one run."""

    run_id: str
    org_id: str
    user_id: str | None
    workflow_id: str | None
    workflow_name: str | None
    ir_hash: str | None
    lineage: dict[str, Any]


def _row_json(r: dict[str, Any]) -> dict[str, Any]:
    return {
        "id": r["id"],
        "kind": r["kind"],
        "name": r["name"],
        "format": r["format"],
        "media_type": r["media_type"],
        "sha256": r["sha256"],
        "bytes": int(r["bytes"]),
        "tags": json.loads(r["tags"] or "[]"),
        "preview": json.loads(r["preview"] or "{}"),
        "complete": bool(r["complete"]),
        "cached_from": r["cached_from"],
        "run_id": r["run_id"],
        "workflow_id": r["workflow_id"],
        "workflow_name": r["workflow_name"],
        "node": r["node"],
        "port": r["port"],
        "stage": r["stage"],
        "ir_hash": r["ir_hash"],
        "created": r["created"],
        # What the user set (the recorded name and tags never change).
        "display_name": r.get("display_name"),
        "user_tags": json.loads(r.get("user_tags") or "[]"),
        "pinned": bool(r.get("pinned")),
        "starred": bool(r.get("starred")),
    }


class Artifacts:
    def __init__(self, store: SqlStore, blobs: Blobs, limits: Callable[[str], dict[str, int | None]], secrets: Callable[[str], list[str]] | None = None) -> None:
        """``limits(org)`` as for datasets; ``secrets(org)`` the org's secret values (never written into artifacts)."""
        self.store = store
        self.blobs = blobs
        self.limits = limits
        self.secrets = secrets or (lambda org: [])
        self._lock = threading.Lock()

    # -- saving ------------------------------------------------------------------------------------
    def _redact(self, org_id: str, item: NewArtifact) -> NewArtifact:
        if item.format not in TEXT_FORMATS or item.stored is not None:
            return item
        values = [v for v in self.secrets(org_id) if v and len(v) >= 4]
        if not values:
            return item
        text = item.data.decode("utf-8", errors="replace")
        hit = False
        for v in sorted(values, key=len, reverse=True):
            if v in text:
                text = text.replace(v, "[redacted secret]")
                hit = True
        if not hit:
            return item
        return NewArtifact(**{**item.__dict__, "data": text.encode("utf-8"), "tags": [*item.tags, "redacted"]})

    def save_output(self, rec: dict[str, Any], node: str, port: str, name: str | None = None, tags: list[str] | None = None) -> dict[str, Any]:
        """One output of a finished run, saved on request (the notebook's "Save as artifact"), with the run's lineage."""
        from .recorder import _output, _stage_backend, context

        result = rec.get("result") or {}
        key = f"{node}.{port}"
        for stage in result.get("stages") or []:
            if key in (stage.get("outputs") or {}):
                value, sid = stage["outputs"][key], stage["id"]
                break
        else:
            raise ArtifactError(f"this run has no output {key}", 404)
        item = _output(node, port, "Any", value, sid, _stage_backend(result, sid))[0]
        if name and name.strip():
            item.name = name.strip()[:200]
        item.tags = sorted({*item.tags, "saved", *(t.strip()[:40] for t in (tags or []) if t.strip())})
        done = self.save(context(rec, result), [item], complete=rec.get("status") == "succeeded")
        if not done["saved"]:
            raise ArtifactError(done["skipped"] or "not saved", 507)
        return done["saved"][0]  # type: ignore[no-any-return]

    def save(self, ctx: RunContext, items: list[NewArtifact], complete: bool = True) -> dict[str, Any]:
        """Store a run's artifacts; returns {"saved": [rows], "skipped": reason | None}."""
        org = ctx.org_id
        items = [self._redact(org, i) for i in items]
        # Blobs the worker already stored must exist; a row never points at nothing.
        items = [i for i in items if i.stored is None or self.blobs.exists(org, i.stored[0])]
        lim = self.limits(org)
        cap = lim.get("storage_limit")
        skipped = None
        if cap is not None:
            fresh = sum(len(i.data) for i in items if i.stored is None and not self._has_blob(org, _sha(i.data)))
            stored = int(lim.get("stored") or 0)
            if stored + fresh > cap:
                skipped = f"Artifacts not saved: they need {fresh / 1e6:.1f} MB and this workspace has {(cap - stored) / 1e6:.1f} MB left of its {cap / 1e9:.1f} GB storage limit. Delete artifacts or datasets, or change plan."
                # Stored simulation files are already in the store (checked against the limit when written):
                # they still get their rows, so they are counted, listed and can be deleted.
                items = [i for i in items if i.stored is not None]
                if not items:
                    return {"saved": [], "skipped": skipped}
        rows = []
        statements = []
        now = time.time()
        for i in items:
            if i.stored is not None:
                sha, size = i.stored
            else:
                sha, size, _ = self.blobs.put_bytes(org, i.data, i.media_type)
            art_id = "art_" + uuid7().replace("-", "")
            lineage = {**ctx.lineage, "node": i.node, "port": i.port, "stage": i.stage, **i.lineage}
            row = {
                "id": art_id,
                "org_id": org,
                "user_id": ctx.user_id,
                "kind": i.kind,
                "name": i.name,
                "format": i.format,
                "media_type": i.media_type,
                "sha256": sha,
                "bytes": size,
                "tags": json.dumps(sorted(set(i.tags))),
                "preview": json.dumps(i.preview, default=str),
                "complete": 1 if complete else 0,
                "cached_from": None,
                "run_id": ctx.run_id,
                "workflow_id": ctx.workflow_id,
                "workflow_name": ctx.workflow_name,
                "node": i.node,
                "port": i.port,
                "stage": i.stage,
                "ir_hash": ctx.ir_hash,
                "lineage": json.dumps(lineage, default=str),
                "created": now,
            }
            statements.append(self._insert(row))
            rows.append(_row_json(row))
        self.store.execute_many(statements)
        return {"saved": rows, "skipped": skipped}

    @staticmethod
    def _insert(row: dict[str, Any]) -> tuple[str, tuple[Any, ...]]:
        cols = ", ".join(row)
        return f"INSERT INTO artifacts ({cols}) VALUES ({', '.join('?' * len(row))})", tuple(row.values())

    def _has_blob(self, org_id: str, sha: str) -> bool:
        return bool(self.store.query("SELECT 1 FROM artifacts WHERE org_id = ? AND sha256 = ? LIMIT 1", (org_id, sha)))

    def link_cached(self, ctx: RunContext, cached_from_run: str) -> list[dict[str, Any]]:
        """A cache-served run: rows pointing at the original run's artifacts; no new bytes."""
        originals = self.store.query("SELECT * FROM artifacts WHERE org_id = ? AND run_id = ? ORDER BY created, id", (ctx.org_id, cached_from_run))
        now = time.time()
        statements = []
        out = []
        for o in originals:
            row = dict(o)
            original_id = row["cached_from"] or row["id"]
            lineage = {**json.loads(row["lineage"]), "run": ctx.run_id, "served_from_cache": cached_from_run}
            row.update(id="art_" + uuid7().replace("-", ""), run_id=ctx.run_id, user_id=ctx.user_id, cached_from=original_id, created=now, lineage=json.dumps(lineage, default=str), workflow_id=ctx.workflow_id or row["workflow_id"], workflow_name=ctx.workflow_name or row["workflow_name"])
            statements.append(self._insert(row))
            statements.append(("INSERT INTO artifact_refs (org_id, artifact_id, ref_type, ref_id, relation, created) VALUES (?, ?, 'artifact', ?, 'cached_copy', ?) ON CONFLICT DO NOTHING", (ctx.org_id, original_id, row["id"], now)))
            out.append(_row_json(row))
        if statements:
            self.store.execute_many(statements)
        return out

    def add_ref(self, org_id: str, artifact_id: str, ref_type: str, ref_id: str, relation: str) -> None:
        self._row(org_id, artifact_id)
        self.store.execute("INSERT INTO artifact_refs (org_id, artifact_id, ref_type, ref_id, relation, created) VALUES (?, ?, ?, ?, ?, ?) ON CONFLICT DO NOTHING", (org_id, artifact_id, ref_type, ref_id, relation, time.time()))

    # -- reading -----------------------------------------------------------------------------------
    def _row(self, org_id: str, art_id: str) -> dict[str, Any]:
        rows = self.store.query("SELECT * FROM artifacts WHERE id = ? AND org_id = ?", (art_id, org_id))
        if not rows:
            raise ArtifactError("No such artifact.", 404)
        return dict(rows[0])

    def get(self, org_id: str, art_id: str) -> dict[str, Any]:
        row = self._row(org_id, art_id)
        return {**_row_json(row), "lineage": json.loads(row["lineage"]), "dependents": self.dependents(org_id, art_id)}

    def list(
        self,
        org_id: str,
        *,
        run_id: str | None = None,
        workflow_id: str | None = None,
        kind: str | None = None,
        tag: str | None = None,
        q: str | None = None,
        since: float | None = None,
        until: float | None = None,
        node: str | None = None,
        limit: int = 200,
        offset: int = 0,
        starred: bool | None = None,
        pinned: bool | None = None,
        kinds: list[str] | None = None,
    ) -> dict[str, Any]:
        where, args = ["org_id = ?"], [org_id]
        if starred is not None:
            where.append("starred = ?")
            args.append(1 if starred else 0)
        if pinned is not None:
            where.append("pinned = ?")
            args.append(1 if pinned else 0)
        if kinds:
            where.append(f"kind IN ({', '.join('?' * len(kinds))})")
            args += list(kinds)
        for col, val in (("run_id", run_id), ("workflow_id", workflow_id), ("kind", kind), ("node", node)):
            if val:
                where.append(f"{col} = ?")
                args.append(val)
        if tag:
            where.append("(tags LIKE ? OR COALESCE(user_tags, '') LIKE ?)")
            args += [f'%"{tag}"%'] * 2
        if q:
            # Name (recorded or given), tags, type, workflow, node and run.
            where.append(
                "(LOWER(name) LIKE ? OR LOWER(COALESCE(display_name, '')) LIKE ? OR LOWER(tags) LIKE ? OR LOWER(COALESCE(user_tags, '')) LIKE ? "
                "OR LOWER(kind) LIKE ? OR LOWER(COALESCE(workflow_name, '')) LIKE ? OR LOWER(COALESCE(node, '')) LIKE ? OR LOWER(COALESCE(run_id, '')) LIKE ?)"
            )
            args += [f"%{q.lower()}%"] * 8
        if since is not None:
            where.append("created >= ?")
            args.append(since)
        if until is not None:
            where.append("created <= ?")
            args.append(until)
        sql = " AND ".join(where)
        total = int(self.store.query(f"SELECT COUNT(*) AS n FROM artifacts WHERE {sql}", tuple(args))[0]["n"])
        rows = self.store.query(f"SELECT * FROM artifacts WHERE {sql} ORDER BY created DESC, id DESC LIMIT ? OFFSET ?", (*args, max(1, min(limit, 500)), max(0, offset)))
        return {"total": total, "items": [_row_json(dict(r)) for r in rows]}

    def patch(self, org_id: str, art_id: str, body: dict[str, Any]) -> dict[str, Any]:
        """Rename, tag, pin or star. The recorded name, tags and content never change."""
        self._row(org_id, art_id)
        sets: list[str] = []
        args: list[Any] = []
        if "name" in body:
            name = body["name"]
            if name is not None and (not isinstance(name, str) or len(name) > 200):
                raise ArtifactError("a name is a string of at most 200 characters")
            sets.append("display_name = ?")
            args.append(name.strip() if isinstance(name, str) and name.strip() else None)
        if "tags" in body:
            tags = body["tags"]
            if not isinstance(tags, list) or len(tags) > 20 or any(not isinstance(t, str) or not t.strip() or len(t) > 40 for t in tags):
                raise ArtifactError("tags are up to 20 words of at most 40 characters")
            sets.append("user_tags = ?")
            args.append(json.dumps(sorted({t.strip() for t in tags})))
        for flag in ("pinned", "starred"):
            if flag in body:
                sets.append(f"{flag} = ?")
                args.append(1 if body[flag] else 0)
        if sets:
            self.store.execute(f"UPDATE artifacts SET {', '.join(sets)} WHERE org_id = ? AND id = ?", (*args, org_id, art_id))  # noqa: S608 - fixed columns
        return _row_json(self._row(org_id, art_id))

    def zip(self, org_id: str, ids: list[str], max_bytes: int = 500_000_000) -> tuple[str, bytes]:
        """Several artifacts as one zip: each as <name>.<format>, plus manifest.json (ids, checksums, lineage)."""
        import io
        import zipfile

        if not ids or len(ids) > 500:
            raise ArtifactError("pick 1 to 500 artifacts")
        rows = [self._row(org_id, i) for i in dict.fromkeys(ids)]
        total = sum(int(r["bytes"]) for r in rows)
        if total > max_bytes:
            raise ArtifactError(f"these artifacts are {total / 1e6:.0f} MB together; download at most {max_bytes / 1e6:.0f} MB at once", 413)
        buf = io.BytesIO()
        used: set[str] = set()
        manifest = []
        with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as z:
            for r in rows:
                stem = "".join(c if c.isalnum() or c in " ._-()" else "_" for c in (r.get("display_name") or r["name"]))[:120] or r["id"]
                name, n = f"{stem}.{r['format']}", 2
                while name in used:
                    name, n = f"{stem} ({n}).{r['format']}", n + 1
                used.add(name)
                z.writestr(name, self.blobs.read(org_id, r["sha256"]))
                manifest.append({"file": name, "id": r["id"], "kind": r["kind"], "sha256": r["sha256"], "run_id": r["run_id"], "lineage": json.loads(r["lineage"])})
            z.writestr("manifest.json", json.dumps(manifest, indent=1, default=str))
        return f"artifacts-{len(rows)}.zip", buf.getvalue()

    def content(self, org_id: str, art_id: str) -> tuple[dict[str, Any], bytes]:
        row = self._row(org_id, art_id)
        if int(row["bytes"]) > INLINE_PREVIEW_MAX:
            raise ArtifactError(f"This artifact is {int(row['bytes']) / 1e6:.1f} MB; download it instead of previewing.", 413)
        return _row_json(row), self.blobs.read(org_id, row["sha256"])

    def download(self, org_id: str, art_id: str, ttl_s: int) -> dict[str, Any]:
        row = self._row(org_id, art_id)
        return self.blobs.sign(org_id, row["sha256"], _filename(row), ttl_s, row["media_type"])

    def lineage(self, org_id: str, art_id: str) -> dict[str, Any]:
        row = self._row(org_id, art_id)
        lin = json.loads(row["lineage"])
        chain = []
        if row["cached_from"]:
            try:
                chain.append(_row_json(self._row(org_id, row["cached_from"])))
            except ArtifactError:
                chain.append({"id": row["cached_from"], "missing": True})
        siblings = self.store.query("SELECT id, kind, name, node, port FROM artifacts WHERE org_id = ? AND run_id = ? AND id <> ? ORDER BY created, id", (org_id, row["run_id"], art_id))
        return {"artifact": _row_json(row), "lineage": lin, "cached_from": chain, "same_run": [dict(s) for s in siblings], "dependents": self.dependents(org_id, art_id)}

    def dependents(self, org_id: str, art_id: str) -> list[dict[str, Any]]:
        rows = self.store.query("SELECT ref_type, ref_id, relation, created FROM artifact_refs WHERE org_id = ? AND artifact_id = ? ORDER BY created", (org_id, art_id))
        return [dict(r) for r in rows]

    # -- graphs ------------------------------------------------------------------------------------
    def resolve_models(self, org_id: str, graph: dict[str, Any]) -> dict[str, Any]:
        """The graph with every Load model (and Load parameters) node pinned to its artifact's content (by checksum)."""
        if not any(n.get("type") in ("load_model", "load_params") for n in graph.get("nodes", [])):
            return graph
        out = json.loads(json.dumps(graph))
        for node in out.get("nodes", []):
            if node.get("type") == "load_params":
                params = node.setdefault("params", {})
                art = params.get("artifact_id")
                try:
                    if not art:
                        raise ArtifactError("Pick a parameters artifact (a training run's trained parameters).")
                    row = self._row(org_id, art)
                    if row["kind"] != "params":
                        raise ArtifactError(f"artifact {art} is a {row['kind']}, not trained parameters")
                    params["resolved"] = {"artifact_id": art, "sha256": row["sha256"], "params": json.loads(self.blobs.read(org_id, row["sha256"]))}
                except ArtifactError as exc:
                    params["resolved"] = {"error": f"Parameters {art or ''}: {exc}".strip()}
                continue
            if node.get("type") != "load_model":
                continue
            params = node.setdefault("params", {})
            art = params.get("artifact_id")
            try:
                if not art:
                    raise ArtifactError("Pick a model artifact (from a training run's artifacts).")
                row = self._row(org_id, art)
                if row["kind"] != "model":
                    raise ArtifactError(f"artifact {art} is a {row['kind']}, not a model")
                params["resolved"] = {"artifact_id": art, "sha256": row["sha256"], "model": json.loads(self.blobs.read(org_id, row["sha256"]))}
            except ArtifactError as exc:
                params["resolved"] = {"error": f"Model {art or ''}: {exc}".strip()}
        return out

    # -- deleting ----------------------------------------------------------------------------------
    def delete(self, org_id: str, art_id: str, confirm: bool = False) -> dict[str, Any]:
        self._row(org_id, art_id)
        deps = self.dependents(org_id, art_id)
        if deps and not confirm:
            raise ArtifactError(f"{len(deps)} thing(s) depend on this artifact. Delete anyway with confirm.", 409, {"reason": "has_dependents", "dependents": deps})
        return {"deleted": [art_id], "freed_bytes": self._remove(org_id, [art_id])}

    def _remove(self, org_id: str, ids: list[str]) -> int:
        if not ids:
            return 0
        marks = ", ".join("?" * len(ids))
        shas = {r["sha256"] for r in self.store.query(f"SELECT sha256 FROM artifacts WHERE org_id = ? AND id IN ({marks})", (org_id, *ids))}
        self.store.execute_many(
            [
                (f"DELETE FROM artifacts WHERE org_id = ? AND id IN ({marks})", (org_id, *ids)),
                (f"DELETE FROM artifact_refs WHERE org_id = ? AND artifact_id IN ({marks})", (org_id, *ids)),
                (f"DELETE FROM artifact_refs WHERE org_id = ? AND ref_type = 'artifact' AND ref_id IN ({marks})", (org_id, *ids)),
            ]
        )
        freed = 0
        for sha in shas:
            still = self.store.query("SELECT 1 FROM artifacts WHERE org_id = ? AND sha256 = ? LIMIT 1", (org_id, sha))
            in_dataset = self.store.query("SELECT 1 FROM dataset_versions WHERE org_id = ? AND (sha256 = ? OR table_sha256 = ?) LIMIT 1", (org_id, sha, sha))
            if not still and not in_dataset:
                freed += self.blobs.objects.size(f"blobs/{org_id}/{sha}") or 0
                self.blobs.delete(org_id, sha)
        return freed

    # -- retention ---------------------------------------------------------------------------------
    def policy(self, org_id: str, workflow_id: str | None = None) -> dict[str, Any]:
        """The policy that applies: the workflow's own, else the workspace's, else keep all."""
        for wf in ([workflow_id] if workflow_id else []) + [""]:
            rows = self.store.query("SELECT policy FROM retention_policies WHERE org_id = ? AND workflow_id = ?", (org_id, wf))
            if rows:
                return {**json.loads(rows[0]["policy"]), "scope": "workflow" if wf else "workspace"}
        return {"mode": "keep_all", "scope": "default"}

    def set_policy(self, org_id: str, policy: dict[str, Any], workflow_id: str | None = None) -> dict[str, Any]:
        mode = policy.get("mode")
        if mode == "keep_all":
            clean: dict[str, Any] = {"mode": mode}
        elif mode == "keep_last":
            n = policy.get("n")
            if not isinstance(n, int) or n < 1:
                raise ArtifactError("keep_last needs n ≥ 1 (versions of each output to keep).")
            clean = {"mode": mode, "n": n}
        elif mode == "expire_days":
            d = policy.get("days")
            if not isinstance(d, (int, float)) or d <= 0:
                raise ArtifactError("expire_days needs days > 0.")
            clean = {"mode": mode, "days": float(d)}
        elif mode == "inherit" and workflow_id:
            self.store.execute("DELETE FROM retention_policies WHERE org_id = ? AND workflow_id = ?", (org_id, workflow_id))
            return self.policy(org_id, workflow_id)
        else:
            raise ArtifactError("mode must be keep_all, keep_last or expire_days (or inherit, for a workflow).")
        self.store.execute(
            "INSERT INTO retention_policies (org_id, workflow_id, policy, updated) VALUES (?, ?, ?, ?) ON CONFLICT (org_id, workflow_id) DO UPDATE SET policy = excluded.policy, updated = excluded.updated",
            (org_id, workflow_id or "", json.dumps(clean), time.time()),
        )
        return self.policy(org_id, workflow_id)

    def enforce(self, org_id: str, workflow_id: str | None = None, now: float | None = None) -> dict[str, Any]:
        """Apply the retention policies of one workflow (or every workflow of the org)."""
        now = now if now is not None else time.time()
        if workflow_id is None:
            wfs = [r["workflow_id"] for r in self.store.query("SELECT DISTINCT workflow_id FROM artifacts WHERE org_id = ?", (org_id,))]
        else:
            wfs = [workflow_id]
        doomed: list[str] = []
        kept: list[dict[str, Any]] = []
        for wf in wfs:
            pol = self.policy(org_id, wf)
            if pol["mode"] == "keep_all":
                continue
            rows = self.store.query(
                "SELECT id, node, port, kind, name, run_id, created FROM artifacts WHERE org_id = ? AND " + ("workflow_id = ?" if wf is not None else "workflow_id IS NULL") + " ORDER BY created DESC, id DESC",
                (org_id, wf) if wf is not None else (org_id,),
            )
            candidates: list[str] = []
            if pol["mode"] == "expire_days":
                cutoff = now - float(pol["days"]) * 86400
                candidates = [r["id"] for r in rows if r["created"] < cutoff]
            else:
                # Versions of the same output: one per run, newest first.
                runs_by_output: dict[tuple[Any, ...], list[str]] = {}
                for r in rows:
                    key = (r["node"], r["port"], r["kind"], r["name"])
                    runs = runs_by_output.setdefault(key, [])
                    if r["run_id"] not in runs:
                        runs.append(r["run_id"])
                    if runs.index(r["run_id"]) >= int(pol["n"]):
                        candidates.append(r["id"])
            for art_id in candidates:
                deps = self.dependents(org_id, art_id)
                live = [d for d in deps if not (d["ref_type"] == "artifact" and d["ref_id"] in candidates)]
                if live:
                    kept.append({"id": art_id, "reason": "depended on by " + ", ".join(f"{d['ref_type']} {d['ref_id']}" for d in live)})
                else:
                    doomed.append(art_id)
        freed = self._remove(org_id, doomed)
        return {"deleted": doomed, "kept": kept, "freed_bytes": freed}

    def enforce_all(self) -> None:
        for r in self.store.query("SELECT DISTINCT org_id FROM retention_policies", ()):
            self.enforce(r["org_id"])

    def start_sweeper(self, interval_s: float = 3600.0) -> None:
        """Enforce every org's policies periodically (on top of the check after each run)."""

        from ..lifecycle import draining, loops

        loops.register("artifact-retention", interval_s)

        def loop() -> None:
            while True:
                time.sleep(interval_s)
                if draining.is_set():
                    return
                with loops.tick("artifact-retention", interval_s):
                    try:
                        self.enforce_all()
                    except Exception:  # noqa: S110 - the next round retries; a failure must not kill the thread
                        pass

        threading.Thread(target=loop, name="artifact-retention", daemon=True).start()

    # -- storage -----------------------------------------------------------------------------------
    def stored_bytes(self, org_id: str) -> int:
        rows = self.store.query("SELECT COALESCE(SUM(b), 0) AS b FROM (SELECT DISTINCT sha256 AS s, bytes AS b FROM artifacts WHERE org_id = ?) AS blobs", (org_id,))
        return int(rows[0]["b"])


def _sha(data: bytes) -> str:
    import hashlib

    return hashlib.sha256(data).hexdigest()


_EXT = {"json": "json", "csv": "csv", "parquet": "parquet", "svg": "svg", "qasm": "qasm", "py": "py", "npy": "npy", "md": "md", "txt": "txt", "ipynb": "ipynb", "arrow": "arrow"}


def _filename(row: dict[str, Any]) -> str:
    import re

    stem = re.sub(r"[^\w.\-]+", "-", f"{row['node'] or row['kind']}-{row['name']}").strip("-")[:120] or row["id"]
    return f"{stem}.{_EXT.get(row['format'], 'bin')}"
