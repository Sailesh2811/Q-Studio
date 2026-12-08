"""Datasets: resumable uploads, content-addressed versions, real metadata.

An upload is a session: the client declares the file's name, size and
SHA-256, sends fixed-size parts in any order (any part may be resent), and
completes. Completing joins the parts, verifies the checksum, runs the
security checks and the malware scan, reads the file into a table, computes
its statistics and stores two blobs: the original bytes and their Parquet
form. Both are keyed by content, so identical bytes are stored once per org.

Versions are immutable. Uploading bytes a dataset already has returns that
version; new bytes make the next version. A version can be read as a table
(preview pages, class balance) by the API and by the runner.
"""

from __future__ import annotations

import json
import math
import qstudio_config
import re
import tempfile
import threading
import time
from collections import OrderedDict
from collections.abc import Callable
from pathlib import Path
from typing import Any

import pyarrow as pa
import pyarrow.parquet as pq

from ..blobs import Blobs, sha256_file
from ..store import SqlStore, uuid7
from . import metadata, readers, security

UPLOAD_TTL_S = 24 * 3600
DEFAULT_CHUNK = int(float(qstudio_config.environ.get("QSTUDIO_UPLOAD_CHUNK_MB", "8")) * 1024**2)
#: Upload cap when plans aren't enforced (metering off), and the ceiling over any plan.
ENV_UPLOAD_MAX = int(float(qstudio_config.environ.get("QSTUDIO_UPLOAD_MAX_MB", "20480")) * 1024**2)
NAME = re.compile(r"^[\w][\w .,()+\-]{0,119}$")
TABLE_CACHE_BYTES = int(qstudio_config.environ.get("QSTUDIO_TABLE_CACHE_MB", "512")) * 1024**2


class DatasetError(ValueError):
    def __init__(self, message: str, status: int = 422, detail: Any = None) -> None:
        super().__init__(message)
        self.status = status
        # Structured details always carry the message too, for clients that show it.
        self.detail = {"message": message, **detail} if isinstance(detail, dict) else (detail if detail is not None else message)


def dataset_id() -> str:
    return "ds_" + uuid7().replace("-", "")


class _TableCache:
    """Recently read version tables, bounded by their in-memory size."""

    def __init__(self, limit: int) -> None:
        self.limit = limit
        self._items: OrderedDict[tuple[str, str], pa.Table] = OrderedDict()
        self._lock = threading.Lock()

    def get(self, key: tuple[str, str], load: Callable[[], pa.Table]) -> pa.Table:
        with self._lock:
            if key in self._items:
                self._items.move_to_end(key)
                return self._items[key]
        table = load()
        with self._lock:
            self._items[key] = table
            while len(self._items) > 1 and sum(t.nbytes for t in self._items.values()) > self.limit:
                self._items.popitem(last=False)
        return table


class Datasets:
    def __init__(self, store: SqlStore, blobs: Blobs, limits: Callable[[str], dict[str, int | None]]) -> None:
        """``limits(org)`` → {"max_upload": bytes, "storage_limit": bytes | None, "stored": bytes}."""
        self.store = store
        self.blobs = blobs
        self.limits = limits
        self._tables = _TableCache(TABLE_CACHE_BYTES)

    # -- uploads ----------------------------------------------------------------------------------
    def _check_room(self, org_id: str, size: int) -> None:
        lim = self.limits(org_id)
        max_upload = min(int(lim["max_upload"] or ENV_UPLOAD_MAX), ENV_UPLOAD_MAX)
        if size > max_upload:
            raise DatasetError(f"The file is {_mb(size)}; your plan accepts uploads up to {_mb(max_upload)}.", 413, {"reason": "upload_too_large", "size": size, "limit": max_upload})
        cap = lim.get("storage_limit")
        stored = int(lim.get("stored") or 0)
        if cap is not None and stored + size > cap:
            raise DatasetError(
                f"Storing this file would use {_mb(stored + size)} of your plan's {_mb(cap)} storage limit. Delete datasets or artifacts, or change plan.",
                413,
                {"reason": "storage_limit", "stored": stored, "size": size, "limit": cap},
            )

    def start_upload(self, org_id: str, user_id: str, filename: str, size: int, sha256: str) -> dict[str, Any]:
        filename = Path(filename).name
        security.format_for(filename)
        if size <= 0:
            raise DatasetError("The file is empty.")
        if not re.fullmatch(r"[0-9a-f]{64}", sha256 or ""):
            raise DatasetError("sha256 must be the file's SHA-256 as 64 lowercase hex digits.")
        self._check_room(org_id, size)
        self._expire(org_id)
        upload_id = "up_" + uuid7().replace("-", "")
        now = time.time()
        self.store.execute(
            "INSERT INTO uploads (id, org_id, user_id, filename, size, sha256, chunk, parts, created, expires) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (upload_id, org_id, user_id, filename, size, sha256, DEFAULT_CHUNK, "[]", now, now + UPLOAD_TTL_S),
        )
        return self.upload(org_id, upload_id)

    def _upload_row(self, org_id: str, upload_id: str) -> dict[str, Any]:
        rows = self.store.query("SELECT * FROM uploads WHERE id = ? AND org_id = ?", (upload_id, org_id))
        if not rows or rows[0]["expires"] < time.time():
            raise DatasetError("No such upload (it may have expired; start again).", 404)
        row = dict(rows[0])
        row["parts"] = json.loads(row["parts"])
        return row

    def upload(self, org_id: str, upload_id: str) -> dict[str, Any]:
        row = self._upload_row(org_id, upload_id)
        total = max(1, math.ceil(row["size"] / row["chunk"]))
        return {
            "upload_id": row["id"],
            "filename": row["filename"],
            "size": row["size"],
            "sha256": row["sha256"],
            "chunk_bytes": row["chunk"],
            "parts_total": total,
            "parts_received": sorted(row["parts"]),
            "expires": row["expires"],
        }

    def put_part(self, org_id: str, upload_id: str, part: int | str, data: bytes) -> dict[str, Any]:
        row = self._upload_row(org_id, upload_id)
        try:
            n = int(part)
        except ValueError as exc:
            raise DatasetError(f"part must be a number, not {part!r}.") from exc
        total = max(1, math.ceil(row["size"] / row["chunk"]))
        if not 0 <= n < total:
            raise DatasetError(f"part {n} is out of range: this upload has parts 0..{total - 1}.")
        want = row["chunk"] if n < total - 1 else row["size"] - row["chunk"] * (total - 1)
        if len(data) != want:
            raise DatasetError(f"part {n} must be {want} bytes; received {len(data)}.")
        self.blobs.objects.put(f"uploads/{org_id}/{upload_id}/{n:06d}", data, "application/octet-stream")
        # Record the part; a concurrent writer's parts are merged, not lost.
        for _ in range(5):
            current = self._upload_row(org_id, upload_id)
            parts = sorted(set(current["parts"]) | {n})
            if self.store.count("UPDATE uploads SET parts = ? WHERE id = ? AND parts = ?", (json.dumps(parts), upload_id, json.dumps(current["parts"]))) > 0:
                break
        return self.upload(org_id, upload_id)

    def abort(self, org_id: str, upload_id: str) -> None:
        row = self._upload_row(org_id, upload_id)
        self._drop_parts(org_id, row)

    def _drop_parts(self, org_id: str, row: dict[str, Any]) -> None:
        total = max(1, math.ceil(row["size"] / row["chunk"]))
        for n in range(total):
            self.blobs.objects.delete(f"uploads/{org_id}/{row['id']}/{n:06d}")
        self.store.execute("DELETE FROM uploads WHERE id = ? AND org_id = ?", (row["id"], org_id))

    def _expire(self, org_id: str) -> None:
        for row in self.store.query("SELECT * FROM uploads WHERE org_id = ? AND expires < ?", (org_id, time.time())):
            r = dict(row)
            r["parts"] = json.loads(r["parts"])
            self._drop_parts(org_id, r)

    def complete(self, org_id: str, user_id: str, upload_id: str, *, dataset: str | None = None, name: str | None = None, description: str | None = None, tags: list[str] | None = None) -> dict[str, Any]:
        row = self._upload_row(org_id, upload_id)
        total = max(1, math.ceil(row["size"] / row["chunk"]))
        missing = sorted(set(range(total)) - set(row["parts"]))
        if missing:
            raise DatasetError(f"{len(missing)} part(s) not received yet: {missing[:10]}", 409, {"reason": "parts_missing", "missing": missing})
        with tempfile.TemporaryDirectory(prefix="qstudio-upload-") as tmpdir:
            path = Path(tmpdir) / row["filename"]
            with path.open("wb") as out:
                for n in range(total):
                    out.write(self.blobs.objects.get(f"uploads/{org_id}/{upload_id}/{n:06d}"))
            digest = sha256_file(path)
            if digest != row["sha256"]:
                self._drop_parts(org_id, row)
                raise DatasetError(f"Checksum mismatch: the file you declared has SHA-256 {row['sha256'][:12]}…, the bytes received have {digest[:12]}…. The upload was discarded; send it again.", 422, {"reason": "checksum_mismatch"})
            try:
                result = self.ingest(org_id, user_id, path, row["filename"], dataset=dataset, name=name, description=description, tags=tags)
            finally:
                self._drop_parts(org_id, row)
        return result

    # -- ingest -----------------------------------------------------------------------------------
    def ingest(self, org_id: str, user_id: str, path: Path, filename: str, *, dataset: str | None = None, name: str | None = None, description: str | None = None, tags: list[str] | None = None) -> dict[str, Any]:
        """A local file as a dataset version (the upload's last step; also used by tests and seeding)."""
        target = self._target(org_id, user_id, dataset, name or Path(filename).stem, description, tags)
        digest = sha256_file(path)
        existing = self.store.query("SELECT version FROM dataset_versions WHERE dataset_id = ? AND sha256 = ?", (target["id"], digest))
        if existing:
            return {"dataset": self.get(org_id, target["id"]), "version": self.version(org_id, target["id"], existing[0]["version"]), "deduplicated": True, "note": f"These bytes are already version {existing[0]['version']} of {target['name']}; nothing new was stored."}
        twin = self.store.query("SELECT * FROM dataset_versions WHERE org_id = ? AND sha256 = ? ORDER BY created LIMIT 1", (org_id, digest))
        # Reuse a twin's blobs only when they are really there: a row is not proof (a database restored without
        # its bucket, a purge). Otherwise these bytes, just received, are stored again below.
        if twin and not (self.blobs.exists(org_id, digest) and self.blobs.exists(org_id, twin[0]["table_sha256"])):
            twin = []
        if twin:
            # Same bytes in another dataset: reuse its blobs and statistics; stored once.
            src = twin[0]
            fmt, table_sha, table_bytes, meta, scan = src["format"], src["table_sha256"], src["table_bytes"], json.loads(src["metadata"]), src["scan"]
            stored_once = True
        else:
            self._check_room(org_id, path.stat().st_size)
            fmt = security.sniff(path, filename)
            scan = security.scan(path)
            table = readers.read(path, fmt, filename)
            meta = metadata.describe(table)
            with tempfile.TemporaryDirectory(prefix="qstudio-table-") as tmpdir:
                tpath = Path(tmpdir) / "table.parquet"
                pq.write_table(table, tpath, compression="zstd")
                table_sha, table_bytes, _ = self.blobs.put(org_id, tpath, "application/vnd.apache.parquet")
            self.blobs.put(org_id, path)
            stored_once = False
        for attempt in range(5):
            rows = self.store.query("SELECT COALESCE(MAX(version), 0) AS v FROM dataset_versions WHERE dataset_id = ?", (target["id"],))
            version = int(rows[0]["v"]) + 1
            try:
                now = time.time()
                self.store.execute_many(
                    [
                        (
                            "INSERT INTO dataset_versions (id, dataset_id, org_id, version, sha256, bytes, filename, format, table_sha256, table_bytes, metadata, scan, created_by, created) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                            (uuid7(), target["id"], org_id, version, digest, path.stat().st_size, Path(filename).name, fmt, table_sha, table_bytes, json.dumps(meta), scan, user_id, now),
                        ),
                        ("UPDATE datasets SET updated = ? WHERE id = ?", (now, target["id"])),
                    ]
                )
                break
            except Exception:
                # A concurrent upload took this version number (retry) or stored the same bytes (done).
                if self.store.query("SELECT 1 FROM dataset_versions WHERE dataset_id = ? AND sha256 = ?", (target["id"], digest)):
                    break
                if attempt == 4:
                    raise
        out = {"dataset": self.get(org_id, target["id"]), "version": self.version(org_id, target["id"], "latest"), "deduplicated": stored_once}
        if stored_once:
            out["note"] = "These bytes were already stored in this workspace; the new version shares them (no extra storage)."
        return out

    def _target(self, org_id: str, user_id: str, dataset: str | None, name: str, description: str | None, tags: list[str] | None) -> dict[str, Any]:
        if dataset:
            return self._row(org_id, dataset)
        found = self.store.query("SELECT * FROM datasets WHERE org_id = ? AND name = ?", (org_id, name))
        if found:
            return dict(found[0])
        return self._row(org_id, self.create(org_id, user_id, name, description, tags)["id"])

    # -- datasets ---------------------------------------------------------------------------------
    def create(self, org_id: str, user_id: str, name: str, description: str | None = None, tags: list[str] | None = None) -> dict[str, Any]:
        name = (name or "").strip()
        if not NAME.match(name):
            raise DatasetError("A dataset name is 1–120 characters: letters, digits, spaces and . , ( ) + - _")
        if self.store.query("SELECT 1 FROM datasets WHERE org_id = ? AND name = ?", (org_id, name)):
            raise DatasetError(f"A dataset named {name!r} already exists in this workspace.", 409)
        new_id = dataset_id()
        now = time.time()
        self.store.execute(
            "INSERT INTO datasets (id, org_id, name, description, tags, created_by, created, updated) VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
            (new_id, org_id, name, description or "", json.dumps(_tags(tags)), user_id, now, now),
        )
        return self.get(org_id, new_id)

    def _row(self, org_id: str, ds_id: str) -> dict[str, Any]:
        rows = self.store.query("SELECT * FROM datasets WHERE id = ? AND org_id = ?", (ds_id, org_id))
        if not rows:
            raise DatasetError("No such dataset.", 404)
        return dict(rows[0])

    def _summary(self, row: dict[str, Any]) -> dict[str, Any]:
        latest = self.store.query("SELECT version, bytes, format, metadata, created FROM dataset_versions WHERE dataset_id = ? ORDER BY version DESC LIMIT 1", (row["id"],))
        count = self.store.query("SELECT COUNT(*) AS n FROM dataset_versions WHERE dataset_id = ?", (row["id"],))[0]["n"]
        out = {"id": row["id"], "name": row["name"], "description": row["description"] or "", "tags": json.loads(row["tags"] or "[]"), "created": row["created"], "updated": row["updated"], "created_by": row["created_by"], "versions": int(count)}
        if latest:
            meta = json.loads(latest[0]["metadata"])
            out["latest"] = {"version": latest[0]["version"], "bytes": latest[0]["bytes"], "format": latest[0]["format"], "rows": meta["rows"], "columns": len(meta["columns"]), "created": latest[0]["created"]}
        return out

    def get(self, org_id: str, ds_id: str) -> dict[str, Any]:
        return self._summary(self._row(org_id, ds_id))

    def list(self, org_id: str, q: str | None = None, tag: str | None = None) -> list[dict[str, Any]]:
        rows = self.store.query("SELECT * FROM datasets WHERE org_id = ? ORDER BY updated DESC", (org_id,))
        out = [self._summary(dict(r)) for r in rows]
        if q:
            ql = q.lower()
            out = [d for d in out if ql in d["name"].lower() or ql in d["description"].lower()]
        if tag:
            out = [d for d in out if tag in d["tags"]]
        return out

    def update(self, org_id: str, ds_id: str, *, name: str | None = None, description: str | None = None, tags: list[str] | None = None) -> dict[str, Any]:
        row = self._row(org_id, ds_id)
        if name is not None and name.strip() != row["name"]:
            name = name.strip()
            if not NAME.match(name):
                raise DatasetError("A dataset name is 1–120 characters: letters, digits, spaces and . , ( ) + - _")
            if self.store.query("SELECT 1 FROM datasets WHERE org_id = ? AND name = ? AND id <> ?", (org_id, name, ds_id)):
                raise DatasetError(f"A dataset named {name!r} already exists in this workspace.", 409)
            row["name"] = name
        if description is not None:
            row["description"] = description
        if tags is not None:
            row["tags"] = json.dumps(_tags(tags))
        self.store.execute("UPDATE datasets SET name = ?, description = ?, tags = ?, updated = ? WHERE id = ? AND org_id = ?", (row["name"], row["description"], row["tags"], time.time(), ds_id, org_id))
        return self.get(org_id, ds_id)

    def usage(self, org_id: str, ds_id: str) -> list[dict[str, Any]]:
        """Saved workflows whose graph names this dataset."""
        self._row(org_id, ds_id)
        rows = self.store.query("SELECT id, name, updated FROM workflows WHERE org_id = ? AND doc LIKE ?", (org_id, f'%"{ds_id}"%'))
        return [{"id": r["id"], "name": r["name"], "updated": r["updated"]} for r in rows]

    def listings(self, org_id: str, ds_id: str) -> list[dict[str, Any]]:
        """Marketplace listings published from this dataset (they serve its bytes to other workspaces)."""
        rows = self.store.query("SELECT id, title, visibility FROM listings WHERE org_id = ? AND dataset_id = ? AND status IN ('published', 'suspended')", (org_id, ds_id))
        return [{"id": r["id"], "title": r["title"], "visibility": r["visibility"]} for r in rows]

    def delete(self, org_id: str, ds_id: str, confirm: bool = False) -> dict[str, Any]:
        row = self._row(org_id, ds_id)
        used = self.usage(org_id, ds_id)
        published = self.listings(org_id, ds_id)
        if published and not confirm:
            raise DatasetError(
                f"{row['name']} is published in the marketplace ({len(published)} listing(s)). Deleting it withdraws them; "
                "copies others already added stay theirs. Delete anyway with confirm.",
                409,
                {"reason": "published", "listings": published, "workflows": used},
            )
        if used and not confirm:
            raise DatasetError(f"{row['name']} is used by {len(used)} workflow(s). Delete anyway with confirm.", 409, {"reason": "in_use", "workflows": used})
        versions = self.store.query("SELECT sha256, table_sha256 FROM dataset_versions WHERE dataset_id = ?", (ds_id,))
        now = time.time()
        # Withdraw the listings in the same transaction: a listing must never outlive the bytes it serves.
        self.store.execute_many(
            [
                *[("UPDATE listings SET status = 'withdrawn', updated = ? WHERE id = ? AND org_id = ?", (now, x["id"], org_id)) for x in published],
                ("DELETE FROM dataset_versions WHERE dataset_id = ? AND org_id = ?", (ds_id, org_id)),
                ("DELETE FROM datasets WHERE id = ? AND org_id = ?", (ds_id, org_id)),
            ]
        )
        freed = 0
        for v in versions:
            for sha in (v["sha256"], v["table_sha256"]):
                if not self.store.query("SELECT 1 FROM dataset_versions WHERE org_id = ? AND (sha256 = ? OR table_sha256 = ?)", (org_id, sha, sha)) and self.blobs.exists(org_id, sha):
                    freed += self.blobs.objects.size(f"blobs/{org_id}/{sha}") or 0
                    self.blobs.delete(org_id, sha)
        return {"deleted": ds_id, "freed_bytes": freed, "withdrawn_listings": [x["id"] for x in published]}

    # -- versions ---------------------------------------------------------------------------------
    def _version_row(self, org_id: str, ds_id: str, version: int | str) -> dict[str, Any]:
        self._row(org_id, ds_id)
        if version == "latest":
            rows = self.store.query("SELECT * FROM dataset_versions WHERE dataset_id = ? AND org_id = ? ORDER BY version DESC LIMIT 1", (ds_id, org_id))
        else:
            try:
                v = int(version)
            except (TypeError, ValueError) as exc:
                raise DatasetError(f"version must be a number or 'latest', not {version!r}") from exc
            rows = self.store.query("SELECT * FROM dataset_versions WHERE dataset_id = ? AND org_id = ? AND version = ?", (ds_id, org_id, v))
        if not rows:
            raise DatasetError("No such dataset version." if version != "latest" else "This dataset has no versions yet.", 404)
        return dict(rows[0])

    @staticmethod
    def _version_json(row: dict[str, Any]) -> dict[str, Any]:
        return {
            "dataset_id": row["dataset_id"],
            "version": row["version"],
            "ref": f"{row['dataset_id']}@{row['version']}",
            "sha256": row["sha256"],
            "bytes": row["bytes"],
            "filename": row["filename"],
            "format": row["format"],
            "table_sha256": row["table_sha256"],
            "table_bytes": row["table_bytes"],
            "scan": row["scan"],
            "created": row["created"],
            "created_by": row["created_by"],
            "metadata": json.loads(row["metadata"]),
        }

    def version(self, org_id: str, ds_id: str, version: int | str) -> dict[str, Any]:
        return self._version_json(self._version_row(org_id, ds_id, version))

    def versions(self, org_id: str, ds_id: str) -> list[dict[str, Any]]:
        self._row(org_id, ds_id)
        rows = self.store.query("SELECT * FROM dataset_versions WHERE dataset_id = ? AND org_id = ? ORDER BY version DESC", (ds_id, org_id))
        out = []
        for r in rows:
            v = self._version_json(dict(r))
            meta = v.pop("metadata")
            v["rows"], v["columns"] = meta["rows"], len(meta["columns"])
            out.append(v)
        return out

    def table(self, org_id: str, ds_id: str, version: int | str) -> pa.Table:
        row = self._version_row(org_id, ds_id, version)
        return self.table_by_sha(org_id, row["table_sha256"])

    def table_by_sha(self, org_id: str, table_sha256: str, progress: Any = None) -> pa.Table:
        """A version's rows; ``progress(done, total)`` hears the bytes of a blob fetched from object storage."""

        def load() -> pa.Table:
            with self.blobs.local_path(org_id, table_sha256, progress) as p:
                return pq.read_table(p, memory_map=True)

        return self._tables.get((org_id, table_sha256), load)

    def describe_table(self, org_id: str, table_sha256: str) -> tuple[str, int] | None:
        """``("<dataset> v<n>", bytes)`` for a stored table, for progress reports."""
        rows = self.store.query(
            "SELECT d.name, v.version, v.table_bytes FROM dataset_versions v JOIN datasets d ON d.id = v.dataset_id "
            "WHERE v.org_id = ? AND v.table_sha256 = ? ORDER BY v.version DESC LIMIT 1",
            (org_id, table_sha256),
        )
        if not rows:
            return None
        return f"{rows[0]['name']} v{rows[0]['version']}", int(rows[0]["table_bytes"])

    def rows(self, org_id: str, ds_id: str, version: int | str, offset: int, limit: int, sort: str | None = None, descending: bool = False, filters: list[dict[str, Any]] | None = None) -> dict[str, Any]:
        table = self.table(org_id, ds_id, version)  # 404s for an unknown (or another org's) dataset first
        try:
            return metadata.preview(table, offset, limit, sort, descending, filters)
        except KeyError as exc:
            raise DatasetError(f"No column named {exc.args[0]!r}.", 404) from exc
        except (ValueError, pa.ArrowInvalid, pa.ArrowNotImplementedError) as exc:
            raise DatasetError(str(exc)) from exc

    def balance(self, org_id: str, ds_id: str, version: int | str, label: str) -> dict[str, Any]:
        table = self.table(org_id, ds_id, version)
        if not label:
            raise DatasetError("Name the label column (?label=…).")
        try:
            return metadata.class_balance(table, label)
        except KeyError as exc:
            raise DatasetError(f"No column named {label!r}.", 404) from exc
        except ValueError as exc:
            raise DatasetError(str(exc)) from exc

    def download(self, org_id: str, ds_id: str, version: int | str, ttl_s: int, form: str = "original") -> dict[str, Any]:
        row = self._version_row(org_id, ds_id, version)
        if form == "parquet":
            name = f"{Path(row['filename']).stem}.v{row['version']}.parquet"
            return self.blobs.sign(org_id, row["table_sha256"], name, ttl_s, "application/vnd.apache.parquet")
        return self.blobs.sign(org_id, row["sha256"], row["filename"], ttl_s)

    # -- graphs ------------------------------------------------------------------------------------
    def resolve_graph(self, org_id: str, graph: dict[str, Any]) -> dict[str, Any]:
        """The graph with every Dataset node pinned: concrete version, checksums and column schema.

        ``"latest"`` becomes the newest version now, so the IR (and its hash)
        names the exact data a run will read. A node that can't be resolved
        gets ``resolved.error``, which its validation reports.
        """
        if not _mentions_dataset(graph):
            return graph
        out = json.loads(json.dumps(graph))
        self._resolve_nodes(org_id, out)
        return out

    def _resolve_nodes(self, org_id: str, graph: dict[str, Any]) -> None:
        for node in graph.get("nodes", []):
            params = node.get("params") or {}
            if node.get("type") == "dataset":
                node["params"] = {**params, "resolved": self._resolve(org_id, params)}
            inner = params.get("graph")
            if isinstance(inner, dict):
                self._resolve_nodes(org_id, inner)

    def sample(self, org_id: str, key: str) -> str:
        """The workspace's copy of a sample dataset, imported on first use (see samples.py)."""
        from . import samples

        def find(name: str) -> str | None:
            rows = self.store.query("SELECT d.id FROM datasets d WHERE d.org_id = ? AND d.name = ? AND EXISTS (SELECT 1 FROM dataset_versions v WHERE v.dataset_id = d.id)", (org_id, name))
            return str(rows[0]["id"]) if rows else None

        def ingest(path: Path, name: str, description: str) -> str:
            try:
                return str(self.ingest(org_id, "samples", path, path.name, name=name, description=description, tags=["sample"])["dataset"]["id"])
            except DatasetError:
                # Imported concurrently by another build: use that copy.
                found = find(name)
                if found:
                    return found
                raise

        with tempfile.TemporaryDirectory(prefix="qstudio-sample-") as tmp:
            return samples.ensure(org_id, find, ingest, key, Path(tmp))

    def _resolve(self, org_id: str, params: dict[str, Any]) -> dict[str, Any]:
        ds, version = params.get("dataset_id"), params.get("version")
        if not ds and params.get("sample"):
            try:
                ds = self.sample(org_id, str(params["sample"]))
            except KeyError as exc:
                return {"error": str(exc.args[0])}
            version = version or "latest"
        if not ds:
            return {"error": "Pick a dataset (upload one in the Datasets panel)."}
        if version is None:
            return {"error": "Pick a version of the dataset (or \"latest\", resolved each time the graph is built)."}
        try:
            row = self._version_row(org_id, ds, version)
        except DatasetError as exc:
            return {"error": f"Dataset {ds}@{version}: {exc}"}
        meta = json.loads(row["metadata"])
        keep = ("name", "kind", "type", "distinct", "length", "shape")
        return {
            "dataset_id": ds,
            **({"sample": params["sample"]} if params.get("sample") else {}),
            "version": int(row["version"]),
            "latest": version == "latest",
            "sha256": row["sha256"],
            "table_sha256": row["table_sha256"],
            "rows": meta["rows"],
            "columns": [{k: c[k] for k in keep if k in c} for c in meta["columns"]],
        }

    def stored_bytes(self, org_id: str) -> int:
        """Bytes of distinct blobs behind this org's dataset versions."""
        rows = self.store.query(
            "SELECT COALESCE(SUM(b), 0) AS b FROM ("
            "SELECT DISTINCT sha256 AS s, bytes AS b FROM dataset_versions WHERE org_id = ? "
            "UNION SELECT DISTINCT table_sha256 AS s, table_bytes AS b FROM dataset_versions WHERE org_id = ?) AS blobs",
            (org_id, org_id),
        )
        return int(rows[0]["b"])


def _mentions_dataset(graph: dict[str, Any]) -> bool:
    return any(n.get("type") == "dataset" or (isinstance((n.get("params") or {}).get("graph"), dict) and _mentions_dataset(n["params"]["graph"])) for n in graph.get("nodes", []))


def _tags(tags: list[str] | None) -> list[str]:
    out = sorted({t.strip()[:40] for t in (tags or []) if t and t.strip()})
    if len(out) > 20:
        raise DatasetError("At most 20 tags.")
    return out


def _mb(n: int) -> str:
    return f"{n / 1024**3:.1f} GB" if n >= 1024**3 else f"{n / 1024**2:.1f} MB"
