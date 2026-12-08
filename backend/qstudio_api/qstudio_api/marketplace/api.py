"""Marketplace routes (``/v1/marketplace``). Listings are read by visibility; changes are the publisher's own.

  GET    /v1/marketplace                     ?q&task&domain&license&format&publisher&verified&min_rows&max_rows
                                             &max_bytes&max_features&fits_qubits&with_pca&sort&limit&offset
  GET    /v1/marketplace/meta                tasks, licences, featured collections
  GET    /v1/marketplace/recommended         ?qubits&task   (for a Dataset node)
  GET    /v1/marketplace/{listing_id}        the listing, its versions, cached statistics and data card
  GET    /v1/marketplace/{listing_id}/rows   ?version&offset&limit
  GET    /v1/marketplace/{listing_id}/card.md  ?version
  GET    /v1/marketplace/{listing_id}/usage
  POST   /v1/marketplace/{listing_id}/add    {version?, use?}  a copy in your workspace (use: counts as a use)
  POST   /v1/marketplace/{listing_id}/download  {version?}   a signed URL and its checksum
  POST   /v1/marketplace/{listing_id}/import   a link-out listing's declared subset, fetched into your workspace
  GET    /v1/marketplace/imports/{fetch_id}  that import's status (queued, running, done, failed)
  POST   /v1/marketplace/{listing_id}/report {reason}
  PATCH  /v1/marketplace/{listing_id}        {visibility}
  POST   /v1/marketplace/checks              {dataset_id, version}  what publishing would check
  POST   /v1/marketplace                     the card, {dataset_id, version, visibility, listing_id?}
  GET    /v1/marketplace/admin/reports       ?status        (platform admins)
  POST   /v1/marketplace/admin/reports/{report_id}  {action: dismiss|takedown|restore, notes?}
"""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Body, Depends, HTTPException
from fastapi.responses import PlainTextResponse

from ..auth import Principal
from ..datasets.service import DatasetError
from .service import SORTS, MarketError, Marketplace, card_markdown, config, fetch_max_bytes


def make_router(market: Marketplace, current: Any) -> APIRouter:
    r = APIRouter()

    def call(fn: Any, *args: Any, **kw: Any) -> Any:
        try:
            return fn(*args, **kw)
        except (MarketError, DatasetError) as exc:
            raise HTTPException(exc.status, exc.detail) from exc

    @r.get("/v1/marketplace")
    def search(
        q: str = "",
        task: str | None = None,
        domain: str | None = None,
        license: str | None = None,  # noqa: A002 - the query parameter's name
        format: str | None = None,  # noqa: A002
        publisher: str | None = None,
        verified: bool | None = None,
        min_rows: int | None = None,
        max_rows: int | None = None,
        max_bytes: int | None = None,
        max_features: int | None = None,
        fits_qubits: int | None = None,
        with_pca: bool = False,
        sort: str = "relevance",
        limit: int = 48,
        offset: int = 0,
        who: Principal = Depends(current),
    ) -> Any:
        if sort not in SORTS:
            raise HTTPException(422, f"sort: {', '.join(SORTS)}")
        return market.search(
            who, q=q[:200], task=task, domain=domain, license=license, fmt=format, publisher=publisher, verified=verified,
            min_rows=min_rows, max_rows=max_rows, max_bytes=max_bytes, max_features=max_features,
            fits_qubits=fits_qubits, with_pca=with_pca, sort=sort, limit=limit, offset=max(0, offset),
        )  # fmt: skip

    @r.get("/v1/marketplace/meta")
    def meta(who: Principal = Depends(current)) -> Any:
        cfg = config()
        return {
            "tasks": cfg.get("tasks") or [],
            "public_licenses": cfg.get("public_licenses") or [],
            "suggested_licenses": cfg.get("suggested_licenses") or [],
            "max_publish_mb": cfg.get("max_publish_mb"),
            "fetch_max_bytes": fetch_max_bytes(),
            "featured": market.featured(who),
            "admin": bool(market.is_admin(who)),
        }

    @r.get("/v1/marketplace/recommended")
    def recommended(qubits: int | None = None, task: str | None = None, who: Principal = Depends(current)) -> Any:
        return market.recommended(who, qubits, task)

    @r.get("/v1/marketplace/admin/reports")
    def reports(status: str = "open", who: Principal = Depends(current)) -> Any:
        return call(market.reports, who, status)

    @r.post("/v1/marketplace/admin/reports/{report_id}")
    def resolve(report_id: str, body: dict[str, Any] = Body(default_factory=dict), who: Principal = Depends(current)) -> Any:
        return call(market.resolve, who, report_id, str(body.get("action") or ""), str(body.get("notes") or ""))

    @r.post("/v1/marketplace/checks")
    def checks(body: dict[str, Any] = Body(default_factory=dict), who: Principal = Depends(current)) -> Any:
        return call(market.checks, who, str(body.get("dataset_id") or ""), body.get("version", "latest"))

    @r.post("/v1/marketplace", status_code=201)
    def publish(body: dict[str, Any] = Body(default_factory=dict), who: Principal = Depends(current)) -> Any:
        body = {k: v for k, v in body.items() if k != "publisher" or v}
        return call(market.publish, who, body)

    @r.get("/v1/marketplace/imports/{fetch_id}")
    def import_status(fetch_id: str, who: Principal = Depends(current)) -> Any:
        return call(market.fetch_status, who, fetch_id)

    @r.post("/v1/marketplace/{listing_id}/import", status_code=202)
    def import_from_source(listing_id: str, who: Principal = Depends(current)) -> Any:
        """User-initiated: fetch the declared subset (size-capped, checksum-verified), then ingest it."""
        return call(market.import_from_source, who, listing_id)

    @r.get("/v1/marketplace/{listing_id}")
    def get(listing_id: str, who: Principal = Depends(current)) -> Any:
        return call(market.get, who, listing_id)

    @r.get("/v1/marketplace/{listing_id}/rows")
    def rows(listing_id: str, version: int | None = None, offset: int = 0, limit: int = 50, who: Principal = Depends(current)) -> Any:
        return call(market.rows, who, listing_id, version, max(0, offset), max(1, min(limit, 500)))

    @r.get("/v1/marketplace/{listing_id}/card.md", response_class=PlainTextResponse)
    def card(listing_id: str, version: int | None = None, who: Principal = Depends(current)) -> Any:
        listing = call(market._row, who, listing_id)
        v = call(market._version, listing_id, version)
        return PlainTextResponse(v["card_md"] or card_markdown(listing), media_type="text/markdown")

    @r.get("/v1/marketplace/{listing_id}/usage")
    def usage(listing_id: str, who: Principal = Depends(current)) -> Any:
        return call(market.usage, who, listing_id)

    @r.post("/v1/marketplace/{listing_id}/add")
    def add(listing_id: str, body: dict[str, Any] = Body(default_factory=dict), who: Principal = Depends(current)) -> Any:
        return call(market.add, who, listing_id, body.get("version"), "uses" if body.get("use") else "adds")

    @r.post("/v1/marketplace/{listing_id}/download")
    def download(listing_id: str, body: dict[str, Any] = Body(default_factory=dict), who: Principal = Depends(current)) -> Any:
        return call(market.download, who, listing_id, body.get("version"))

    @r.post("/v1/marketplace/{listing_id}/report", status_code=201)
    def report(listing_id: str, body: dict[str, Any] = Body(default_factory=dict), who: Principal = Depends(current)) -> Any:
        return call(market.report, who, listing_id, body.get("reason"))

    @r.patch("/v1/marketplace/{listing_id}")
    def patch(listing_id: str, body: dict[str, Any] = Body(default_factory=dict), who: Principal = Depends(current)) -> Any:
        return call(market.set_visibility, who, listing_id, str(body.get("visibility") or ""))

    return r
