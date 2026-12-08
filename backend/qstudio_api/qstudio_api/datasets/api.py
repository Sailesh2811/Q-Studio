"""Dataset routes (control plane, ``/v1``). Every route is scoped to the caller's org.

  POST   /v1/uploads                      {filename, size, sha256} -> upload session
  GET    /v1/uploads/{id}                 parts received so far (resume)
  PUT    /v1/uploads/{id}/parts/{n}       raw bytes of part n
  POST   /v1/uploads/{id}/complete        {dataset_id? | name?, description?, tags?} -> version
  DELETE /v1/uploads/{id}
  POST   /v1/datasets                     {name, description?, tags?}
  GET    /v1/datasets                     ?q=&tag=
  GET    /v1/datasets/{id}                PATCH /v1/datasets/{id}   DELETE /v1/datasets/{id}?confirm=1
  GET    /v1/datasets/{id}/usage          saved workflows that use it
  GET    /v1/datasets/{id}/versions
  GET    /v1/datasets/{id}/versions/{v}   metadata and statistics (v: a number or "latest")
  GET    /v1/datasets/{id}/versions/{v}/rows?offset=&limit=&sort=&order=asc|desc&filter=[{column,op,value}]
  GET    /v1/datasets/{id}/versions/{v}/balance?label=
  GET    /v1/datasets/{id}/versions/{v}/download?form=original|parquet&ttl=  -> signed URL
  GET    /v1/blobs/{token}                the signed download itself (no login: the token is the grant)
"""

from __future__ import annotations

import json
import re
from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.responses import StreamingResponse
from pydantic import BaseModel, Field

from ..auth import Principal
from ..blobs import DEFAULT_URL_TTL_S, BlobError, Blobs
from .security import UploadRejected
from .service import DatasetError, Datasets


class UploadRequest(BaseModel):
    filename: str
    size: int
    sha256: str


class CompleteRequest(BaseModel):
    dataset_id: str | None = None
    name: str | None = None
    description: str | None = None
    tags: list[str] | None = None


class DatasetRequest(BaseModel):
    name: str
    description: str | None = None
    tags: list[str] = Field(default_factory=list)


class DatasetPatch(BaseModel):
    name: str | None = None
    description: str | None = None
    tags: list[str] | None = None


def _safe_filename(name: str) -> str:
    return re.sub(r'[^\w.\- ()+]', "_", name)[:200] or "download"


def make_router(datasets: Datasets, blobs: Blobs, current: Any) -> APIRouter:
    r = APIRouter()

    def call(fn: Any, *args: Any, **kw: Any) -> Any:
        try:
            return fn(*args, **kw)
        except DatasetError as exc:
            raise HTTPException(exc.status, exc.detail) from exc
        except UploadRejected as exc:
            raise HTTPException(exc.status, {"reason": "rejected", "message": str(exc)}) from exc
        except BlobError as exc:
            raise HTTPException(exc.status, str(exc)) from exc

    # -- uploads ------------------------------------------------------------------------------------
    @r.post("/v1/uploads")
    def start_upload(req: UploadRequest, who: Principal = Depends(current)) -> dict[str, Any]:
        return call(datasets.start_upload, who.org_id, who.user_id, req.filename, req.size, req.sha256)  # type: ignore[no-any-return]

    @r.get("/v1/uploads/{upload_id}")
    def upload_status(upload_id: str, who: Principal = Depends(current)) -> dict[str, Any]:
        return call(datasets.upload, who.org_id, upload_id)  # type: ignore[no-any-return]

    @r.put("/v1/uploads/{upload_id}/parts/{n}")
    async def put_part(upload_id: str, n: str, request: Request, who: Principal = Depends(current)) -> dict[str, Any]:
        data = await request.body()
        return call(datasets.put_part, who.org_id, upload_id, n, data)  # type: ignore[no-any-return]

    @r.post("/v1/uploads/{upload_id}/complete")
    def complete_upload(upload_id: str, req: CompleteRequest, who: Principal = Depends(current)) -> dict[str, Any]:
        return call(datasets.complete, who.org_id, who.user_id, upload_id, dataset=req.dataset_id, name=req.name, description=req.description, tags=req.tags)  # type: ignore[no-any-return]

    @r.delete("/v1/uploads/{upload_id}")
    def abort_upload(upload_id: str, who: Principal = Depends(current)) -> dict[str, Any]:
        call(datasets.abort, who.org_id, upload_id)
        return {"aborted": upload_id}

    # -- datasets -----------------------------------------------------------------------------------
    @r.get("/v1/datasets/samples")
    def list_samples(who: Principal = Depends(current)) -> list[dict[str, Any]]:
        from .samples import SAMPLES

        return [{"key": k, "name": v["name"], "label": v["label"], "description": v["description"]} for k, v in SAMPLES.items()]

    @r.post("/v1/datasets/samples/{key}")
    def import_sample(key: str, who: Principal = Depends(current)) -> dict[str, Any]:
        try:
            ds = datasets.sample(who.org_id, key)
        except KeyError as exc:
            raise HTTPException(404, str(exc.args[0])) from exc
        return call(datasets.get, who.org_id, ds)  # type: ignore[no-any-return]

    @r.post("/v1/datasets")
    def create_dataset(req: DatasetRequest, who: Principal = Depends(current)) -> dict[str, Any]:
        return call(datasets.create, who.org_id, who.user_id, req.name, req.description, req.tags)  # type: ignore[no-any-return]

    @r.get("/v1/datasets")
    def list_datasets(q: str | None = None, tag: str | None = None, who: Principal = Depends(current)) -> list[dict[str, Any]]:
        return call(datasets.list, who.org_id, q, tag)  # type: ignore[no-any-return]

    @r.get("/v1/datasets/{ds_id}")
    def get_dataset(ds_id: str, who: Principal = Depends(current)) -> dict[str, Any]:
        return call(datasets.get, who.org_id, ds_id)  # type: ignore[no-any-return]

    @r.patch("/v1/datasets/{ds_id}")
    def patch_dataset(ds_id: str, req: DatasetPatch, who: Principal = Depends(current)) -> dict[str, Any]:
        return call(datasets.update, who.org_id, ds_id, name=req.name, description=req.description, tags=req.tags)  # type: ignore[no-any-return]

    @r.delete("/v1/datasets/{ds_id}")
    def delete_dataset(ds_id: str, confirm: bool = False, who: Principal = Depends(current)) -> dict[str, Any]:
        return call(datasets.delete, who.org_id, ds_id, confirm)  # type: ignore[no-any-return]

    @r.get("/v1/datasets/{ds_id}/usage")
    def dataset_usage(ds_id: str, who: Principal = Depends(current)) -> list[dict[str, Any]]:
        return call(datasets.usage, who.org_id, ds_id)  # type: ignore[no-any-return]

    @r.get("/v1/datasets/{ds_id}/versions")
    def list_versions(ds_id: str, who: Principal = Depends(current)) -> list[dict[str, Any]]:
        return call(datasets.versions, who.org_id, ds_id)  # type: ignore[no-any-return]

    @r.get("/v1/datasets/{ds_id}/versions/{version}")
    def get_version(ds_id: str, version: str, who: Principal = Depends(current)) -> dict[str, Any]:
        return call(datasets.version, who.org_id, ds_id, version)  # type: ignore[no-any-return]

    @r.get("/v1/datasets/{ds_id}/versions/{version}/rows")
    def version_rows(ds_id: str, version: str, offset: int = 0, limit: int = 50, sort: str | None = None, order: str = "asc", filter: str | None = None, who: Principal = Depends(current)) -> dict[str, Any]:  # noqa: A002 - the query parameter's name
        filters = None
        if filter:
            try:
                filters = json.loads(filter)
                assert isinstance(filters, list)
            except (ValueError, AssertionError) as exc:
                raise HTTPException(422, "filter is a JSON list of {column, op, value}") from exc
        return call(datasets.rows, who.org_id, ds_id, version, offset, limit, sort, order == "desc", filters)  # type: ignore[no-any-return]

    @r.get("/v1/datasets/{ds_id}/versions/{version}/balance")
    def version_balance(ds_id: str, version: str, label: str = "", who: Principal = Depends(current)) -> dict[str, Any]:
        return call(datasets.balance, who.org_id, ds_id, version, label)  # type: ignore[no-any-return]

    @r.get("/v1/datasets/{ds_id}/versions/{version}/download")
    def version_download(ds_id: str, version: str, form: str = "original", ttl: int = DEFAULT_URL_TTL_S, who: Principal = Depends(current)) -> dict[str, Any]:
        if form not in ("original", "parquet"):
            raise HTTPException(422, "form must be 'original' or 'parquet'")
        return call(datasets.download, who.org_id, ds_id, version, ttl, form)  # type: ignore[no-any-return]

    # -- signed downloads ---------------------------------------------------------------------------
    @r.get("/v1/blobs/{token}")
    def blob_download(token: str) -> StreamingResponse:
        claims = call(blobs.verify, token)
        org, sha = claims["o"], str(claims["k"]).rsplit("/", 1)[-1]
        if not blobs.exists(org, sha):
            raise HTTPException(404, "This download link is invalid or has expired.")
        f = blobs.open(org, sha)

        def stream() -> Any:
            with f:
                while chunk := f.read(1024 * 1024):
                    yield chunk

        name = _safe_filename(str(claims.get("f") or sha))
        return StreamingResponse(stream(), media_type=str(claims.get("t") or "application/octet-stream"), headers={"Content-Disposition": f'attachment; filename="{name}"', "Cache-Control": "private, no-store", "X-Content-Type-Options": "nosniff"})

    return r
