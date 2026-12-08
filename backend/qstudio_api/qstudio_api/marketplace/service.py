"""The Dataset Marketplace: discover, preview, download and publish datasets.

A listing is a dataset (in its publisher's org) with a data card, a
visibility (private: its publisher; org: its organization; public: everyone)
and versions, each pinned to a dataset version by checksum. Everything a
listing shows is computed from its data when it is published (statistics,
class balance, a correlation overview, the first rows), and cached with the
version. Counts (downloads, uses, adds) are real and start at 0.

The curated catalog is a set of files shipped with the release
(templates/datasets): only datasets whose licence allows redistribution,
each with its provenance. They are listed by the platform's own org
(``_curated``) and synced at startup, idempotently.

A curated card is ``hosted`` (its small data file ships and is ingested) or
``link_out`` (Phase 2.2 D2: only the card ships; the data stays at its
source). A link-out listing may declare ``fetch_subset``: one file a user can
import from the source into their workspace, on request, capped at
``max_bytes`` and ``QSTUDIO_DATASET_FETCH_MAX_BYTES`` (default 200 MB),
checked against its declared sha256, then ingested like an upload. The
catalog is never mirrored wholesale.
"""

from __future__ import annotations

import hashlib
import ipaddress
import json
import logging
import math
import os
import qstudio_config
import re
import tempfile
import time
import urllib.parse
import urllib.request
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import Any

import numpy as np
import pyarrow as pa
import yaml

from ..auth import Principal
from ..store import SqlStore, uuid7
from . import cards, pii

log = logging.getLogger("qstudio.marketplace")

CURATED_ORG = "_curated"
CURATED_PUBLISHER = "Qaulium Studio (curated)"
VISIBILITY = ("private", "org", "public")
REQUIRED = ("title", "summary", "intended_use", "limitations", "provenance", "license_spdx", "task")
SORTS = ("relevance", "newest", "downloads", "uses")
#: Default cap of one import from a link-out source (QSTUDIO_DATASET_FETCH_MAX_BYTES).
FETCH_MAX_BYTES_DEFAULT = 200_000_000
#: Imports from a source run here, off the request (two at a time per API process).
_FETCH_POOL = ThreadPoolExecutor(max_workers=2, thread_name_prefix="marketplace-fetch")
_SPDX = re.compile(r"^(LicenseRef-[A-Za-z0-9.-]+|[A-Za-z0-9.+-]+)$")


class MarketError(ValueError):
    def __init__(self, message: str, status: int = 422, detail: Any = None) -> None:
        super().__init__(message)
        self.status = status
        self.detail_extra = detail

    @property
    def detail(self) -> Any:
        return {"message": str(self), **self.detail_extra} if self.detail_extra else str(self)


def config() -> dict[str, Any]:
    path = Path(qstudio_config.environ.get("QSTUDIO_MARKETPLACE_CONFIG", "")) if qstudio_config.environ.get("QSTUDIO_MARKETPLACE_CONFIG") else None
    for candidate in (path, Path("config/marketplace.yaml"), Path(__file__).resolve().parents[4] / "config" / "marketplace.yaml"):
        if candidate and candidate.is_file():
            return yaml.safe_load(candidate.read_text(encoding="utf-8")) or {}
    return {"public_licenses": [], "featured": [], "tasks": [], "max_publish_mb": 500}


def fetch_max_bytes() -> int:
    """The platform's cap on one import from a link-out source (bytes)."""
    raw = qstudio_config.environ.get("QSTUDIO_DATASET_FETCH_MAX_BYTES", "").strip()
    return int(float(raw)) if raw else FETCH_MAX_BYTES_DEFAULT


def seeds_dir() -> Path | None:
    for candidate in (qstudio_config.environ.get("QSTUDIO_SEEDS_DIR"), "templates/datasets", Path(__file__).resolve().parents[4] / "templates" / "datasets"):
        if candidate and Path(candidate).is_dir():
            return Path(candidate)
    return None


# -- statistics computed at publish time ------------------------------------------------------------


def numeric_columns(meta: dict[str, Any], label: str | None) -> list[str]:
    return [c["name"] for c in meta.get("columns", []) if c.get("kind") == "number" and c["name"] != label]


def compatibility(meta: dict[str, Any], label: str | None) -> dict[str, Any]:
    """Which encoders and qubit counts the data fits, from its real columns."""
    cols = meta.get("columns", [])
    feats = numeric_columns(meta, label)
    text = [c["name"] for c in cols if c.get("kind") == "text" and c["name"] != label]
    missing = [c["name"] for c in cols if c.get("missing")]
    n = len(feats)
    suggestions = []
    if text:
        suggestions.append(f"One-hot encode the text column{'s' if len(text) > 1 else ''} {', '.join(text[:4])}{'…' if len(text) > 4 else ''} (or select only the numeric ones).")
    if missing:
        suggestions.append(f"Impute or drop missing values ({len(missing)} column{'s' if len(missing) > 1 else ''} have some).")
    if n > 8:
        suggestions.append(f"Reduce {n} features with PCA to your qubit count (e.g. PCA to 4 for 4 qubits).")
    if n:
        suggestions.append("Scale features to angles before an angle or ZZ encoder.")
    return {
        "features": n,
        "text_columns": text,
        "missing_columns": missing,
        "angle_qubits": n,
        "zz_qubits": n,
        "amplitude_qubits": math.ceil(math.log2(n)) if n > 1 else (1 if n == 1 else 0),
        "fits_with_pca": n > 0,
        "already_split": any(c["name"].lower() in ("split", "fold", "subset") for c in cols),
        "suggestions": suggestions,
    }


def correlations(table: pa.Table, columns: list[str], limit: int = 24) -> dict[str, Any] | None:
    """Pearson correlations of the numeric columns (at most ``limit``), over every row with values."""
    cols = columns[:limit]
    if len(cols) < 2:
        return None
    m = np.column_stack([np.asarray(table.column(c).to_numpy(zero_copy_only=False), dtype=float) for c in cols])
    m = m[~np.isnan(m).any(axis=1)]
    if len(m) < 3:
        return None
    with np.errstate(invalid="ignore", divide="ignore"):
        r = np.corrcoef(m, rowvar=False)
    r = np.where(np.isfinite(r), r, 0.0)
    return {"columns": cols, "matrix": [[round(float(x), 4) for x in row] for row in r], "rows_used": int(len(m)), "of_columns": len(columns)}


def class_balance(table: pa.Table, label: str | None) -> list[dict[str, Any]] | None:
    if not label or label not in table.column_names:
        return None
    import pyarrow.compute as pc

    vc = pc.value_counts(table.column(label)).to_pylist()
    total = sum(int(x["counts"]) for x in vc) or 1
    out = [{"value": x["values"], "count": int(x["counts"]), "share": round(int(x["counts"]) / total, 4)} for x in vc]
    return sorted(out, key=lambda x: -x["count"])[:50]


def stats_for(table: pa.Table, meta: dict[str, Any], label: str | None) -> dict[str, Any]:
    from ..datasets import metadata as md

    return {
        "rows": meta.get("rows"),
        "columns": meta.get("columns"),
        "class_balance": class_balance(table, label),
        "correlations": correlations(table, numeric_columns(meta, label)),
        "preview": md.preview(table, 0, 20),
        "compatibility": compatibility(meta, label),
    }


def card_markdown(listing: dict[str, Any], version: dict[str, Any] | None = None) -> str:
    """The data card as Markdown (stored with each version, and exported)."""
    s = (version or {}).get("stats") or {}
    lines = [
        f"# {listing['title']}",
        "",
        f"**Publisher:** {listing['publisher']}  ",
        f"**Licence:** {listing['license_spdx']} ({listing.get('license_url') or 'https://spdx.org/licenses/' + listing['license_spdx'] + '.html'})  ",
        *(["**Hosted:** no. The data stays at its source; open the source, or import its declared subset into your workspace.  "] if listing.get("kind") == "link_out" else []),
        f"**Task:** {listing['task']} · **Domain:** {listing.get('domain') or '—'}  ",
        f"**Version:** {(version or {}).get('version', '—')} · sha256 `{(version or {}).get('sha256', '')}`  ",
        f"**Rows × columns:** {s.get('rows', '—')} × {len(s.get('columns') or [])}",
        "",
        "## Summary",
        listing["summary"],
        "",
        "## Intended use",
        listing["intended_use"],
        "",
        "## Limitations",
        listing["limitations"],
        "",
        "## Known biases",
        listing.get("biases") or "None stated by the publisher.",
        "",
        "## Provenance",
        listing["provenance"],
    ]
    if listing.get("source_url"):
        lines += ["", f"Source: {listing['source_url']}"]
    if listing.get("citation_bibtex"):
        lines += ["", "## Citation", "", "```bibtex", listing["citation_bibtex"], "```"]
    cols = s.get("columns") or []
    if cols:
        lines += ["", "## Schema", "", "| column | type | missing % |", "|---|---|---|"]
        rows = max(int(s.get("rows") or 0), 1)
        lines += [f"| {c['name']} | {c.get('type')} | {100 * int(c.get('missing') or 0) / rows:.1f} |" for c in cols]
    return "\n".join(lines) + "\n"


# -- the service ----------------------------------------------------------------------------------


class Marketplace:
    def __init__(self, store: SqlStore, datasets: Any, blobs: Any, is_admin: Any) -> None:
        self.store = store
        self.datasets = datasets
        self.blobs = blobs
        self.is_admin = is_admin

    # visibility ---------------------------------------------------------------------------------
    @staticmethod
    def _visible_sql(who: Principal) -> tuple[str, list[Any]]:
        return (
            "status = 'published' AND (visibility = 'public' OR (visibility = 'org' AND org_id = ?) OR (visibility = 'private' AND org_id = ? AND created_by = ?))",
            [who.org_id, who.org_id, who.user_id],
        )

    def _row(self, who: Principal, listing_id: str, own: bool = False) -> dict[str, Any]:
        rows = self.store.query("SELECT * FROM listings WHERE id = ?", (listing_id,))
        if not rows:
            raise MarketError("unknown listing", 404)
        r = dict(rows[0])
        same_org = r["org_id"] == who.org_id
        # The publisher (the user who created the listing) owns it: a private one is theirs alone.
        owner = same_org and r["created_by"] == who.user_id
        visible = r["status"] == "published" and (r["visibility"] == "public" or (r["visibility"] == "org" and same_org) or owner)
        if own and not owner:
            raise MarketError("unknown listing", 404)
        if not (visible or owner or (r["status"] == "suspended" and self.is_admin(who))):
            raise MarketError("unknown listing", 404)
        return r

    @staticmethod
    def _view(r: dict[str, Any], latest: dict[str, Any] | None = None) -> dict[str, Any]:
        out = {k: r[k] for k in ("id", "title", "publisher", "visibility", "status", "summary", "intended_use", "limitations", "biases", "provenance", "citation_bibtex", "license_spdx", "task", "domain", "label", "source_url", "format", "bytes", "features", "downloads", "uses", "adds", "created", "updated", "dataset_id") if k in r}
        out["rows"] = r.get("n_rows")
        out["columns"] = r.get("n_columns")
        out["verified"] = bool(r.get("verified"))
        out["verified_at"] = r.get("verified_at")
        out["verified_by"] = r.get("verified_by")
        out["curated"] = bool(r.get("curated"))
        out["version"] = r.get("latest_version")
        out["kind"] = r.get("kind") or "hosted"
        out["qubits"] = r.get("qubits")
        out["license_url"] = r.get("license_url")
        if out["kind"] == "link_out":
            card = json.loads(r["card"]) if r.get("card") else {}
            sub = json.loads(r["fetch_subset"]) if r.get("fetch_subset") else None
            out["link_out"] = {
                "source_url": r.get("source_url"),
                "license_url": r.get("license_url"),
                "license_checked": card.get("license_checked"),
                "size_note": card.get("size_note"),
                "authors": card.get("authors"),
                "importable": sub is not None,
                "fetch_subset": {k: sub[k] for k in ("url", "filename", "bytes", "sha256", "description") if k in sub} if sub else None,
                "max_bytes": min(int(r["max_bytes"]), fetch_max_bytes()) if r.get("max_bytes") else None,
            }
        if latest is not None:
            out["spark"] = latest
        return out

    # browse --------------------------------------------------------------------------------------
    def search(self, who: Principal, *, q: str = "", task: str | None = None, domain: str | None = None, license: str | None = None, fmt: str | None = None, publisher: str | None = None, verified: bool | None = None, min_rows: int | None = None, max_rows: int | None = None, max_bytes: int | None = None, max_features: int | None = None, fits_qubits: int | None = None, with_pca: bool = False, sort: str = "relevance", limit: int = 48, offset: int = 0) -> dict[str, Any]:
        t0 = time.perf_counter()
        cond, args = self._visible_sql(who)
        where = [cond]
        for col, val in (("task", task), ("domain", domain), ("license_spdx", license), ("format", fmt)):
            if val:
                where.append(f"{col} = ?")
                args.append(val)
        if publisher:
            where.append("LOWER(publisher) LIKE ?")
            args.append(f"%{publisher.lower()}%")
        if verified is not None:
            where.append("verified = ?")
            args.append(1 if verified else 0)
        for col, op, val in (("n_rows", ">=", min_rows), ("n_rows", "<=", max_rows), ("bytes", "<=", max_bytes), ("features", "<=", max_features)):
            if val is not None:
                where.append(f"{col} {op} ?")
                args.append(int(val))
        if fits_qubits is not None and not with_pca:
            # Angle/ZZ encoders take one feature per qubit; with PCA every dataset fits.
            where.append("qubits <= ? AND qubits > 0")
            args.append(int(fits_qubits))
        terms = [t for t in re.split(r"\s+", q.lower().strip()) if t][:8]
        for t in terms:
            where.append("search_text LIKE ?")
            args.append(f"%{t}%")
        sql = " AND ".join(where)
        rows = [dict(r) for r in self.store.query(f"SELECT * FROM listings WHERE {sql}", tuple(args))]  # noqa: S608 - fixed columns, bound values
        if sort == "newest":
            rows.sort(key=lambda r: -r["created"])
        elif sort == "downloads":
            rows.sort(key=lambda r: (-r["downloads"], -r["created"]))
        elif sort == "uses":
            rows.sort(key=lambda r: (-r["uses"], -r["created"]))
        else:

            def score(r: dict[str, Any]) -> float:
                title = r["title"].lower()
                return sum(3 * title.count(t) + r["search_text"].count(t) for t in terms) + (0.5 if r.get("curated") else 0)

            rows.sort(key=lambda r: (-score(r), -r["created"]))
        page = rows[offset : offset + max(1, min(limit, 200))]
        sparks = self._sparks([r["id"] for r in page])
        return {"total": len(rows), "items": [self._view(r, sparks.get(r["id"])) for r in page], "took_ms": round((time.perf_counter() - t0) * 1000, 2)}

    def _sparks(self, ids: list[str]) -> dict[str, Any]:
        """A tiny real distribution per listing, for its card: class balance, else the first numeric histogram."""
        if not ids:
            return {}
        marks = ", ".join("?" * len(ids))
        out: dict[str, Any] = {}
        for r in self.store.query(f"SELECT listing_id, spark FROM listing_versions WHERE listing_id IN ({marks}) AND latest = 1", tuple(ids)):  # noqa: S608
            if r["spark"]:
                out[r["listing_id"]] = json.loads(r["spark"])
        return out

    def featured(self, who: Principal) -> list[dict[str, Any]]:
        cfg = config()
        out = []
        for col in cfg.get("featured") or []:
            seeds = list(col.get("seeds") or [""])
            rows = {r["seed"]: dict(r) for r in self.store.query(f"SELECT * FROM listings WHERE curated = 1 AND status = 'published' AND seed IN ({', '.join('?' * len(seeds))})", tuple(seeds))}  # noqa: S608
            ordered = [rows[s] for s in seeds if s in rows]  # the editor's order
            sparks = self._sparks([r["id"] for r in ordered])
            out.append({"title": col["title"], "description": col.get("description", ""), "items": [self._view(r, sparks.get(r["id"])) for r in ordered]})
        return out

    def get(self, who: Principal, listing_id: str) -> dict[str, Any]:
        r = self._row(who, listing_id)
        versions = [dict(v) for v in self.store.query("SELECT * FROM listing_versions WHERE listing_id = ? ORDER BY version DESC", (listing_id,))]
        latest = versions[0] if versions else None
        out = self._view(r)
        out["mine"] = r["org_id"] == who.org_id and r["created_by"] == who.user_id
        out["versions"] = [{"version": v["version"], "sha256": v["sha256"], "changelog": v["changelog"], "created": v["created"], "dataset_version": v["dataset_version"]} for v in versions]
        out["stats"] = json.loads(latest["stats"]) if latest else None
        out["card_markdown"] = latest["card_md"] if latest else (card_markdown(r) if r.get("kind") == "link_out" else None)
        return out

    @staticmethod
    def _hosted(r: dict[str, Any]) -> None:
        if r.get("kind") == "link_out" or not r.get("dataset_id"):
            raise MarketError("this dataset is not hosted here: import it from its source", 409, {"reason": "link_out", "source_url": r.get("source_url")})

    def rows(self, who: Principal, listing_id: str, version: int | None, offset: int, limit: int) -> dict[str, Any]:
        r = self._row(who, listing_id)
        self._hosted(r)
        v = self._version(listing_id, version)
        from ..datasets import metadata as md

        return md.preview(self.datasets.table(r["org_id"], r["dataset_id"], v["dataset_version"]), offset, limit)

    def _version(self, listing_id: str, version: int | None) -> dict[str, Any]:
        sql = "SELECT * FROM listing_versions WHERE listing_id = ? " + ("AND version = ?" if version else "ORDER BY version DESC LIMIT 1")
        rows = self.store.query(sql, (listing_id, version) if version else (listing_id,))
        if not rows:
            raise MarketError("no such version", 404)
        return dict(rows[0])

    # actions --------------------------------------------------------------------------------------
    def add(self, who: Principal, listing_id: str, version: int | None = None, count_as: str = "adds") -> dict[str, Any]:
        """A copy in your workspace (the blob is stored once per org; identical bytes are deduplicated)."""
        r = self._row(who, listing_id)
        self._hosted(r)
        v = self._version(listing_id, version)
        if r["org_id"] == who.org_id:
            ds = self.datasets.get(who.org_id, r["dataset_id"])
            out = {"dataset": ds, "version": v["dataset_version"], "copied": False}
        else:
            src = self.datasets._version_row(r["org_id"], r["dataset_id"], v["dataset_version"])
            with self.blobs.local_path(r["org_id"], src["sha256"]) as path:
                res = self.datasets.ingest(who.org_id, who.user_id, path, src["filename"], name=r["title"], description=f"{r['summary']}\n\nFrom the marketplace: {r['publisher']} · {r['license_spdx']} · listing {r['id']} v{v['version']}.", tags=["marketplace"])
            out = {"dataset": res["dataset"], "version": res["version"]["version"], "copied": True, "deduplicated": res.get("deduplicated", False)}
        col = "uses" if count_as == "uses" else "adds"
        self.store.execute(f"UPDATE listings SET {col} = {col} + 1 WHERE id = ?", (listing_id,))  # noqa: S608 - fixed column
        return out

    def download(self, who: Principal, listing_id: str, version: int | None, ttl_s: int = 900) -> dict[str, Any]:
        r = self._row(who, listing_id)
        self._hosted(r)
        v = self._version(listing_id, version)
        src = self.datasets._version_row(r["org_id"], r["dataset_id"], v["dataset_version"])
        signed = self.blobs.sign(r["org_id"], src["sha256"], src["filename"], ttl_s)
        self.store.execute("UPDATE listings SET downloads = downloads + 1 WHERE id = ?", (listing_id,))
        return {**signed, "sha256": src["sha256"], "bytes": int(src["bytes"]), "filename": src["filename"], "license": r["license_spdx"]}

    def report(self, who: Principal, listing_id: str, reason: Any) -> dict[str, Any]:
        self._row(who, listing_id)
        if not isinstance(reason, str) or len(reason.strip()) < 10:
            raise MarketError("say what is wrong (at least 10 characters)")
        rid = f"rep-{uuid7()}"
        self.store.execute(
            "INSERT INTO listing_reports (id, listing_id, reporter_org, reporter, reason, status, created) VALUES (?, ?, ?, ?, ?, 'open', ?)",
            (rid, listing_id, who.org_id, who.user_id, reason.strip()[:2000], time.time()),
        )
        return {"id": rid, "status": "open"}

    def reports(self, who: Principal, status: str = "open") -> list[dict[str, Any]]:
        if not self.is_admin(who):
            raise MarketError("only platform admins review reports", 403)
        rows = self.store.query(
            "SELECT r.*, l.title, l.status AS listing_status FROM listing_reports r JOIN listings l ON l.id = r.listing_id WHERE r.status = ? ORDER BY r.created",
            (status,),
        )
        return [dict(x) for x in rows]

    def resolve(self, who: Principal, report_id: str, action: str, notes: str = "") -> dict[str, Any]:
        """dismiss (keep the listing), takedown (suspend it) or restore (publish it again)."""
        if not self.is_admin(who):
            raise MarketError("only platform admins review reports", 403)
        rows = self.store.query("SELECT * FROM listing_reports WHERE id = ?", (report_id,))
        if not rows:
            raise MarketError("unknown report", 404)
        if action not in ("dismiss", "takedown", "restore"):
            raise MarketError("action: dismiss, takedown or restore")
        lid = rows[0]["listing_id"]
        if action == "takedown":
            self.store.execute("UPDATE listings SET status = 'suspended', updated = ? WHERE id = ?", (time.time(), lid))
        elif action == "restore":
            # Only a suspended listing comes back; a withdrawn one has no dataset behind it any more.
            self.store.execute("UPDATE listings SET status = 'published', updated = ? WHERE id = ? AND status = 'suspended'", (time.time(), lid))
        self.store.execute(
            "UPDATE listing_reports SET status = ?, reviewer = ?, notes = ?, resolved = ? WHERE id = ?",
            ("dismissed" if action == "dismiss" else "actioned", who.user_id, notes[:2000], time.time(), report_id),
        )
        return {"report": report_id, "action": action, "listing": lid}

    # publishing ----------------------------------------------------------------------------------
    def checks(self, who: Principal, dataset_id: str, version: int | str) -> dict[str, Any]:
        """What publishing checks: format, size, schema, personal data, the malware/zip scan."""
        v = self.datasets._version_row(who.org_id, dataset_id, version)
        meta = json.loads(v["metadata"])
        table = self.datasets.table(who.org_id, dataset_id, v["version"])
        cap = int(float(config().get("max_publish_mb", 500)) * 1e6)
        findings = pii.scan(table)
        items = [
            {"check": "format", "status": "passed", "message": f"Read as {v['format']} ({meta.get('rows')} rows × {len(meta.get('columns') or [])} columns)."},
            {"check": "size", "status": "passed" if int(v["bytes"]) <= cap else "error", "message": f"{int(v['bytes']) / 1e6:.2f} MB (limit {cap / 1e6:.0f} MB)."},
            {"check": "schema", "status": "passed" if meta.get("columns") else "error", "message": ", ".join(f"{c['name']}: {c.get('type')}" for c in (meta.get("columns") or [])[:12]) + ("…" if len(meta.get("columns") or []) > 12 else "")},
            {"check": "personal_data", "status": "warning" if findings else "passed", "message": f"{len(findings)} possible personal-data finding(s) to review." if findings else "No column looks like personal data (heuristics; not a guarantee).", "findings": findings},
            {"check": "malware_and_archive_scan", "status": "passed", "message": "Built-in checks passed at upload" + (" and ClamAV scanned it." if v["scan"] == "clamav" else " (ClamAV is not configured on this server).")},
        ]
        return {"dataset_id": dataset_id, "version": v["version"], "items": items, "ok": not any(i["status"] == "error" for i in items), "pii": findings}

    def publish(self, who: Principal, body: dict[str, Any], *, curated_seed: str | None = None) -> dict[str, Any]:
        """A new listing, or a new version of yours (``listing_id``). Blocked without the required card fields or a licence."""
        cfg = config()
        missing = [f for f in REQUIRED if not str(body.get(f) or "").strip()]
        if missing:
            raise MarketError(f"the data card needs: {', '.join(missing)}", 422, {"missing": missing})
        lic = str(body["license_spdx"]).strip()
        if not _SPDX.match(lic):
            raise MarketError("the licence must be an SPDX identifier (e.g. CC-BY-4.0) or LicenseRef-…")
        visibility = body.get("visibility", "private")
        if visibility not in VISIBILITY:
            raise MarketError("visibility: private, org or public")
        if visibility == "public" and lic not in (cfg.get("public_licenses") or []):
            raise MarketError(f"public datasets need a licence that allows redistribution ({', '.join(cfg.get('public_licenses') or [])}); {lic} is not one", 422, {"reason": "licence"})
        ds_id, ver = body.get("dataset_id"), body.get("version", "latest")
        checks = self.checks(who, str(ds_id), ver)
        if not checks["ok"]:
            raise MarketError("the dataset did not pass the publishing checks", 422, {"checks": checks["items"]})
        if checks["pii"] and not body.get("pii_reviewed"):
            raise MarketError("possible personal data was found: review it, then confirm (pii_reviewed)", 409, {"checks": checks["items"], "reason": "pii"})
        dv = self.datasets._version_row(who.org_id, str(ds_id), ver)
        meta = json.loads(dv["metadata"])
        label = body.get("label") or (meta.get("label_candidates") or [None])[0]
        table = self.datasets.table(who.org_id, str(ds_id), dv["version"])
        stats = stats_for(table, meta, label)
        feats = stats["compatibility"]["features"]
        qubits = cards.computed_qubits(str(body.get("task") or ""), meta, label)
        now = time.time()
        fields = {k: str(body.get(k) or "").strip() for k in ("title", "summary", "intended_use", "limitations", "biases", "provenance", "citation_bibtex", "task", "domain", "source_url")}
        search_text = " ".join([fields["title"], fields["summary"], fields["domain"], fields["task"], lic, str(body.get("publisher") or ""), " ".join(c["name"] for c in meta.get("columns") or [])]).lower()
        # "Verified" means the platform checked the bytes against their published source
        # (the curated seeds); a user's listing passed the publishing checks, which every listing must.
        verified = 1 if curated_seed else 0
        verified_by = "checksum against the published source, and the publishing checks" if curated_seed else None
        # A curated card is kept whole (authors, licence check, files, lineage); a user's card is its fields.
        curated_card = json.dumps(body["card"], sort_keys=True) if curated_seed and isinstance(body.get("card"), dict) else None
        lid = body.get("listing_id")
        if lid:
            r = self._row(who, str(lid), own=True)
            if r["dataset_id"] != ds_id:
                raise MarketError("a new version must come from the listing's own dataset")
            self.store.execute(
                "UPDATE listings SET title = ?, summary = ?, intended_use = ?, limitations = ?, biases = ?, provenance = ?, citation_bibtex = ?, license_spdx = ?, task = ?, domain = ?, label = ?, source_url = ?, visibility = ?, format = ?, bytes = ?, n_rows = ?, n_columns = ?, features = ?, qubits = ?, license_url = ?, card = ?, search_text = ?, verified = ?, verified_at = ?, verified_by = ?, updated = ? WHERE id = ?",
                (fields["title"], fields["summary"], fields["intended_use"], fields["limitations"], fields["biases"], fields["provenance"], fields["citation_bibtex"], lic, fields["task"], fields["domain"], label, fields["source_url"], visibility, dv["format"], int(dv["bytes"]), meta.get("rows"), len(meta.get("columns") or []), feats, qubits, body.get("license_url"), curated_card, search_text, verified, now if verified else None, verified_by, now, lid),
            )
        else:
            lid = f"lst-{uuid7()}"
            publisher = CURATED_PUBLISHER if curated_seed else _publisher(body, who)
            self.store.execute(
                "INSERT INTO listings (id, org_id, created_by, dataset_id, publisher, visibility, status, title, summary, intended_use, limitations, biases, provenance, citation_bibtex, license_spdx, task, domain, label, source_url, format, bytes, n_rows, n_columns, features, qubits, license_url, card, kind, search_text, verified, verified_at, verified_by, downloads, uses, adds, curated, seed, created, updated) "
                "VALUES (?, ?, ?, ?, ?, ?, 'published', ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 'hosted', ?, ?, ?, ?, 0, 0, 0, ?, ?, ?, ?)",
                (lid, who.org_id, who.user_id, ds_id, publisher, visibility, fields["title"], fields["summary"], fields["intended_use"], fields["limitations"], fields["biases"], fields["provenance"], fields["citation_bibtex"], lic, fields["task"], fields["domain"], label, fields["source_url"], dv["format"], int(dv["bytes"]), meta.get("rows"), len(meta.get("columns") or []), feats, qubits, body.get("license_url"), curated_card, search_text, verified, now if verified else None, verified_by, 1 if curated_seed else 0, curated_seed, now, now),
            )
        n = int(self.store.query("SELECT COALESCE(MAX(version), 0) AS v FROM listing_versions WHERE listing_id = ?", (lid,))[0]["v"]) + 1
        listing = {**fields, "license_spdx": lic, "publisher": CURATED_PUBLISHER if curated_seed else _publisher(body, who)}
        version_row = {"version": n, "sha256": dv["sha256"], "stats": stats}
        md = card_markdown(listing, version_row)
        spark = self._spark(stats)
        self.store.execute("UPDATE listing_versions SET latest = 0 WHERE listing_id = ?", (lid,))
        self.store.execute(
            "INSERT INTO listing_versions (id, listing_id, version, dataset_version, sha256, changelog, card, card_md, stats, spark, latest, created) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 1, ?)",
            (f"lv-{uuid7()}", lid, n, dv["version"], dv["sha256"], str(body.get("changelog") or ("First version." if n == 1 else ""))[:2000], json.dumps({**listing, "version": n, "sha256": dv["sha256"]}), md, json.dumps(stats, default=str), json.dumps(spark) if spark else None, now),
        )
        self.store.execute("UPDATE listings SET latest_version = ? WHERE id = ?", (n, lid))
        return self.get(who, lid)

    @staticmethod
    def _spark(stats: dict[str, Any]) -> dict[str, Any] | None:
        if stats.get("class_balance"):
            return {"kind": "classes", "values": [c["count"] for c in stats["class_balance"][:12]]}
        for c in stats.get("columns") or []:
            if c.get("histogram"):
                return {"kind": "histogram", "values": c["histogram"]["counts"], "column": c["name"]}
        return None

    def set_visibility(self, who: Principal, listing_id: str, visibility: str) -> dict[str, Any]:
        r = self._row(who, listing_id, own=True)
        if visibility not in VISIBILITY:
            raise MarketError("visibility: private, org or public")
        if visibility == "public" and r["license_spdx"] not in (config().get("public_licenses") or []):
            raise MarketError(f"public datasets need a licence that allows redistribution; {r['license_spdx']} is not one")
        self.store.execute("UPDATE listings SET visibility = ?, updated = ? WHERE id = ?", (visibility, time.time(), listing_id))
        return self.get(who, listing_id)

    def recommended(self, who: Principal, qubits: int | None, task: str | None) -> list[dict[str, Any]]:
        """For the Dataset node being configured: the same task, fitting its qubits (without PCA first)."""
        res = self.search(who, task=task, fits_qubits=qubits, sort="relevance", limit=8) if qubits else self.search(who, task=task, limit=8)
        return res["items"]

    # the curated catalog ---------------------------------------------------------------------------
    def sync_seeds(self) -> dict[str, Any]:
        """Import the shipped catalog (templates/datasets) once: check each card and file, then list it.

        Hosted cards: every file's sha256 must match its card, the data file must stay under
        ``seed_max_bytes`` and the card's ``qubits`` must equal the value computed from the data.
        Link-out cards are listed without data. A card that fails is skipped, with its reason.
        """
        root = seeds_dir()
        if root is None:
            return {"synced": 0, "skipped": [], "note": "no seed directory"}
        cfg = config()
        public = list(cfg.get("public_licenses") or [])
        cap = int(cfg.get("seed_max_bytes", 2_000_000))
        synced, updated, skipped = 0, 0, []
        for card_path in sorted(root.glob("*/card.json")):
            card = json.loads(card_path.read_text(encoding="utf-8"))
            sid = str(card.get("id") or card_path.parent.name)
            bad = cards.problems(card, public)
            if bad:
                skipped.append({"seed": sid, "reason": "; ".join(bad)})
                continue
            try:
                if card["kind"] == "link_out":
                    changed = self._sync_link_out(card)
                else:
                    changed = self._sync_hosted(card, card_path.parent, cap)
            except MarketError as exc:
                skipped.append({"seed": sid, "reason": str(exc)})
                continue
            synced += changed == "synced"
            updated += changed == "updated"
        return {"synced": synced, "updated": updated, "skipped": skipped}

    def _sync_hosted(self, card: dict[str, Any], folder: Path, cap: int) -> str | None:
        from ..datasets import metadata, readers, security

        data_entry = next(f for f in card["files"] if f.get("role") == "data")
        for entry in card["files"]:
            path = folder / entry["path"]
            if not path.is_file():
                raise MarketError(f"{entry['path']} is missing")
            raw = path.read_bytes()
            digest = hashlib.sha256(raw).hexdigest()
            if digest != entry["sha256"] and path.suffix in (".csv", ".json", ".txt") and hashlib.sha256(raw.replace(b"\r\n", b"\n")).hexdigest() == entry["sha256"]:
                path.write_bytes(raw.replace(b"\r\n", b"\n"))  # a checkout that turned LF into CRLF
                digest = entry["sha256"]
            if digest != entry["sha256"]:
                raise MarketError(f"{entry['path']} does not match the card's checksum")
        data = folder / data_entry["path"]
        if data.stat().st_size > cap:
            raise MarketError(f"{data_entry['path']} is {data.stat().st_size} bytes, above seed_max_bytes ({cap}): host a smaller subset")
        filename = f"{card['id']}.{card['format']}"
        meta = metadata.describe(readers.read(data, security.sniff(data, filename), filename))
        computed = cards.computed_qubits(card["task"], meta, card.get("label"))
        if computed != card["qubits"]:
            raise MarketError(f"qubits is {card['qubits']} on the card but {computed} from the data")
        card_json = json.dumps(card, sort_keys=True)
        have = self.store.query("SELECT l.id, l.card FROM listings l JOIN listing_versions v ON v.listing_id = l.id WHERE l.seed = ? AND v.sha256 = ?", (card["id"], card["sha256"]))
        if have:
            if have[0]["card"] == card_json:
                return None
            # Same bytes, a newer card (licence check, authors, lineage): update the listing, no new version.
            self.store.execute(
                "UPDATE listings SET card = ?, publisher = ?, license_url = ?, qubits = ?, title = ?, summary = ?, intended_use = ?, limitations = ?, biases = ?, provenance = ?, citation_bibtex = ?, source_url = ?, updated = ? WHERE id = ?",
                (card_json, CURATED_PUBLISHER, card.get("license_url"), card["qubits"], card["title"], card["summary"], card["intended_use"], card["limitations"], card.get("biases") or "", card["provenance"], card.get("citation_bibtex") or "", card.get("source_url") or "", time.time(), have[0]["id"]),
            )
            return "updated"
        curator = Principal(user_id="_curated", email=None, name=CURATED_PUBLISHER, org_id=CURATED_ORG)
        res = self.datasets.ingest(CURATED_ORG, "_curated", data, filename, name=card["title"], description=card["summary"], tags=["curated"])
        existing = self.store.query("SELECT id FROM listings WHERE seed = ?", (card["id"],))
        source = card.get("source_url") or (card.get("generator") or {}).get("script", "")
        self.publish(
            curator,
            {**card, "card": card, "dataset_id": res["dataset"]["id"], "version": res["version"]["version"], "visibility": "public", "pii_reviewed": True, "changelog": f"Curated seed, {source}", **({"listing_id": existing[0]["id"]} if existing else {})},
            curated_seed=card["id"],
        )
        return "synced"

    def _sync_link_out(self, card: dict[str, Any]) -> str | None:
        """List a link-out card (no data). Its ``fetch_subset`` is the only file a user may import from the source."""
        card_json = json.dumps(card, sort_keys=True)
        existing = self.store.query("SELECT id, card FROM listings WHERE seed = ?", (card["id"],))
        if existing and existing[0]["card"] == card_json:
            return None
        sub = card.get("fetch_subset")
        fields = {
            "title": card["title"], "summary": card["summary"], "intended_use": card["intended_use"], "limitations": card["limitations"],
            "biases": card.get("biases") or "", "provenance": card["provenance"], "citation_bibtex": card.get("citation_bibtex") or "",
            "license_spdx": card["license_spdx"], "task": card["task"], "domain": card.get("domain") or "", "label": card.get("label"),
            "source_url": card["source_url"], "format": (sub or {}).get("format"), "bytes": (sub or {}).get("bytes"), "qubits": card.get("qubits"),
            "license_url": card.get("license_url"), "card": card_json, "fetch_subset": json.dumps(sub, sort_keys=True) if sub else None,
            "max_bytes": card.get("max_bytes"),
            "search_text": " ".join([card["title"], card["summary"], card.get("domain") or "", card["task"], card["license_spdx"], card.get("publisher") or "", "link-out source"]).lower(),
        }  # fmt: skip
        now = time.time()
        if existing:
            cols = ", ".join(f"{k} = ?" for k in fields)
            self.store.execute(f"UPDATE listings SET {cols}, publisher = ?, updated = ? WHERE id = ?", (*fields.values(), CURATED_PUBLISHER, now, existing[0]["id"]))  # noqa: S608 - fixed columns
            return "updated"
        lid = f"lst-{uuid7()}"
        cols = ", ".join(fields)
        marks = ", ".join("?" * len(fields))
        self.store.execute(
            f"INSERT INTO listings (id, org_id, created_by, dataset_id, publisher, visibility, status, kind, verified, verified_at, verified_by, downloads, uses, adds, curated, seed, created, updated, {cols}) "  # noqa: S608 - fixed columns
            f"VALUES (?, ?, ?, NULL, ?, 'public', 'published', 'link_out', 0, NULL, NULL, 0, 0, 0, 1, ?, ?, ?, {marks})",
            (lid, CURATED_ORG, "_curated", CURATED_PUBLISHER, card["id"], now, now, *fields.values()),
        )
        return "synced"

    # imports from a link-out source ----------------------------------------------------------------
    def import_from_source(self, who: Principal, listing_id: str, *, wait: bool = False) -> dict[str, Any]:
        """Fetch a link-out listing's declared subset into the caller's workspace (user-initiated, size-capped).

        Runs off the request; the returned record is polled with ``fetch_status``. Only the URL the card
        declares is fetched, never more than ``min(max_bytes, QSTUDIO_DATASET_FETCH_MAX_BYTES)`` bytes, and
        the bytes must match the declared sha256 before ``Datasets.ingest`` stores them.
        """
        r = self._row(who, listing_id)
        if (r.get("kind") or "hosted") != "link_out":
            raise MarketError("this dataset is hosted: add it to your workspace instead", 409, {"reason": "hosted"})
        if not r.get("fetch_subset"):
            raise MarketError("this listing declares no subset to import; open its source instead", 409, {"reason": "no_subset", "source_url": r.get("source_url")})
        sub = json.loads(r["fetch_subset"])
        cap = min(int(r.get("max_bytes") or fetch_max_bytes()), fetch_max_bytes())
        if int(sub["bytes"]) > cap:
            raise MarketError(f"the declared subset is {int(sub['bytes'])} bytes, above the import limit of {cap} bytes", 413, {"reason": "too_large", "max_bytes": cap})
        fid = f"fetch-{uuid7()}"
        self.store.execute(
            "INSERT INTO listing_fetches (id, listing_id, org_id, user_id, url, status, max_bytes, expected_sha256, created) VALUES (?, ?, ?, ?, ?, 'queued', ?, ?, ?)",
            (fid, listing_id, who.org_id, who.user_id, sub["url"], cap, sub.get("sha256"), time.time()),
        )
        job = _FETCH_POOL.submit(self._run_fetch, fid, who, r, sub, cap)
        if wait:
            job.result()
        return self.fetch_status(who, fid)

    def fetch_status(self, who: Principal, fetch_id: str) -> dict[str, Any]:
        rows = self.store.query("SELECT * FROM listing_fetches WHERE id = ? AND org_id = ? AND user_id = ?", (fetch_id, who.org_id, who.user_id))
        if not rows:
            raise MarketError("unknown import", 404)
        return dict(rows[0])

    def _run_fetch(self, fid: str, who: Principal, r: dict[str, Any], sub: dict[str, Any], cap: int) -> None:
        self.store.execute("UPDATE listing_fetches SET status = 'running' WHERE id = ?", (fid,))
        path: Path | None = None
        try:
            path, digest, size = download_capped(str(sub["url"]), cap, sub.get("sha256"))
            note = f"Imported from {sub['url']} (sha256 {digest}, {size} bytes) for marketplace listing {r['id']} ({r['title']}; {r['license_spdx']}; source {r.get('source_url')})."
            res = self.datasets.ingest(who.org_id, who.user_id, path, str(sub["filename"]), name=str(r["title"])[:120], description=note, tags=["marketplace", "imported"])
            self.store.execute(
                "UPDATE listing_fetches SET status = 'done', sha256 = ?, bytes = ?, dataset_id = ?, dataset_version = ?, finished = ? WHERE id = ?",
                (digest, size, res["dataset"]["id"], int(res["version"]["version"]), time.time(), fid),
            )
            self.store.execute("UPDATE listings SET adds = adds + 1 WHERE id = ?", (r["id"],))
        except Exception as exc:  # noqa: BLE001 - recorded on the import, shown to its user
            log.warning("marketplace import %s failed: %s", fid, exc)
            self.store.execute("UPDATE listing_fetches SET status = 'failed', error = ?, finished = ? WHERE id = ?", (str(exc)[:500], time.time(), fid))
        finally:
            if path is not None:
                path.unlink(missing_ok=True)

    def usage(self, who: Principal, listing_id: str) -> dict[str, Any]:
        """Real counts, and the caller's own workflows that use their copy of it."""
        r = self._row(who, listing_id)
        mine = self.store.query("SELECT id FROM datasets WHERE org_id = ? AND (id = ? OR description LIKE ?)", (who.org_id, r["dataset_id"], f"%listing {listing_id} %"))
        ids = {m["id"] for m in mine}
        rows = self.store.query("SELECT id, name, project_id, doc FROM project_workflows WHERE org_id = ? AND deleted_at IS NULL", (who.org_id,))
        using = [{"id": w["id"], "name": w["name"], "project_id": w["project_id"]} for w in rows if any(i in w["doc"] for i in ids)]
        return {"downloads": r["downloads"], "uses": r["uses"], "adds": r["adds"], "your_workflows": using}


def write_temp(data: bytes, suffix: str) -> Path:
    fd, name = tempfile.mkstemp(suffix=suffix)
    with os.fdopen(fd, "wb") as f:
        f.write(data)
    return Path(name)


class FetchRefused(ValueError):
    """An import from a source refused: its URL, size or checksum."""


def _allowed_url(url: str) -> None:
    """https only; plain http only to a loopback address outside production (local tests and mirrors)."""
    from ..environment import is_production

    u = urllib.parse.urlsplit(url)
    if u.scheme == "https" and u.hostname:
        return
    if u.scheme == "http" and u.hostname and not is_production():
        try:
            if ipaddress.ip_address(u.hostname).is_loopback:
                return
        except ValueError:
            pass
    raise FetchRefused(f"refused to fetch {url!r}: only https sources are imported")


class _CheckedRedirects(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req: Any, fp: Any, code: int, msg: str, headers: Any, newurl: str) -> Any:
        _allowed_url(newurl)
        return super().redirect_request(req, fp, code, msg, headers, newurl)


def download_capped(url: str, max_bytes: int, expected_sha256: str | None, *, timeout_s: float = 60.0) -> tuple[Path, str, int]:
    """Stream ``url`` to a temporary file, refusing more than ``max_bytes``; the path, its sha256 and its size.

    The caller deletes the file. A declared checksum that does not match is refused (the file is removed).
    """
    _allowed_url(url)
    opener = urllib.request.build_opener(_CheckedRedirects())
    req = urllib.request.Request(url, headers={"User-Agent": "QuantumAIStudio-marketplace-import"})  # noqa: S310 - scheme checked above
    h = hashlib.sha256()
    size = 0
    fd, name = tempfile.mkstemp(prefix="qstudio-import-")
    path = Path(name)
    try:
        with opener.open(req, timeout=timeout_s) as resp, os.fdopen(fd, "wb") as out:
            declared = resp.headers.get("Content-Length")
            if declared and declared.isdigit() and int(declared) > max_bytes:
                raise FetchRefused(f"the source reports {int(declared)} bytes, above the import limit of {max_bytes}")
            while True:
                chunk = resp.read(1 << 20)
                if not chunk:
                    break
                size += len(chunk)
                if size > max_bytes:
                    raise FetchRefused(f"the source sent more than the import limit of {max_bytes} bytes; stopped")
                h.update(chunk)
                out.write(chunk)
        digest = h.hexdigest()
        if expected_sha256 and digest != expected_sha256:
            raise FetchRefused(f"the downloaded file's sha256 {digest} is not the declared {expected_sha256}")
        return path, digest, size
    except BaseException:
        path.unlink(missing_ok=True)
        raise


def _publisher(body: dict[str, Any], who: Principal) -> str:
    """The name a listing shows: what the person typed, else their display name; never an email address by
    default (LEG-7: the listing is public)."""
    for candidate in (body.get("publisher"), who.name):
        text = str(candidate or "").strip()
        if text and (candidate is body.get("publisher") or "@" not in text):
            return text[:120]
    return "A Qaulium Studio user"
