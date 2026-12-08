"""REST surface of the VS Code extension system (contract C), mounted by the lead at ``/v1/vsx``.

    app.include_router(vsx_api.make_router(), prefix="/v1/vsx")

``make_router(config_dir, host_factory)``: ``config_dir`` is where ``vsx/`` lives (default ``$QSTUDIO_HOME`` or
``~/.qstudio``); ``host_factory(store) -> supervisor | None`` builds the Node host supervisor on first use (default:
the real one when ``vscode-host/host.js`` and ``node`` exist).  Extra keyword-only ``client`` (an
``OpenVsxClient``) and ``host_version`` are for tests and embedding.

Errors: HTTP status + ``{"detail": {"code", "message", ...}}``.  Consent: an install is refused with 403
``permission_required`` unless ``granted`` covers every permission the compat/manifest analysis says the extension
needs (``network``, ``process``, ``workspace.write``); the response and the error list what was asked.
"""

from __future__ import annotations

import email.parser
import email.policy
import json
import logging
import os
import re
import threading
import time
import uuid
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import Any

from fastapi import APIRouter, Body, HTTPException, Query, Request, Response
from qstudio_ext.vsx import compat as compat_mod
from qstudio_ext.vsx import deps as deps_mod
from qstudio_ext.vsx.manifest import DEFAULT_HOST_VERSION, STUDIO_CATEGORIES, ManifestError, engine_satisfied, parse_manifest
from qstudio_ext.vsx.openvsx import (BadRequest, NetworkError, NotFound, OpenVsxClient, OpenVsxError, TooLarge,
                                     IntegrityError, summarise)
from qstudio_ext.vsx import recommended as recommended_mod
from qstudio_ext.vsx.store import PERMISSIONS, VsxError, VsxStore, _rmtree
from qstudio_ext.vsx.supervisor import HostError, HostSupervisor, default_host_js, find_node
from qstudio_ext.vsx.vsix import VsixError
from pydantic import BaseModel, Field

log = logging.getLogger("qstudio_api.vsx")

MAX_UPLOAD_BYTES = 100 * 1024 * 1024
_ID = re.compile(r"^[a-z0-9][a-z0-9-]*\.[a-z0-9][a-z0-9._-]*$")
_VERSION = re.compile(r"^[0-9A-Za-z][0-9A-Za-z.+_-]{0,63}$")
_COMMAND = re.compile(r"^[\w.\-:/]{1,200}$")

# Studio category -> Open VSX category (where one maps cleanly); others become search keywords.
_STUDIO_TO_REGISTRY = {"Programming Languages": "Programming Languages", "Debuggers": "Debuggers", "Linters": "Linters",
                       "Formatters": "Formatters", "Themes": "Themes", "Testing Tools": "Testing",
                       "Git and Version Control": "SCM Providers", "AI Development Tools": "AI"}


def _fail(status: int, code: str, message: str, **extra: Any) -> HTTPException:
    return HTTPException(status, {"code": code, "message": message, **extra})


def to_http(exc: Exception) -> HTTPException:
    """Map every domain error to a typed HTTP error (never a bare 500 for a known failure)."""
    if isinstance(exc, HTTPException):
        return exc
    if isinstance(exc, deps_mod.HasDependents):
        return _fail(409, "dependents", exc.message, dependents=exc.extra.get("dependents", []))
    if isinstance(exc, deps_mod.DependencyConflict):
        return _fail(409, exc.code, exc.message, **exc.extra)
    if isinstance(exc, deps_mod.DependencyError):
        return _fail(404 if isinstance(exc, deps_mod.DependencyMissing) else 422, exc.code, exc.message, **exc.extra)
    if isinstance(exc, VsxError):
        return _fail(exc.status, exc.code, exc.message, **{k: v for k, v in exc.extra.items()})
    if isinstance(exc, ManifestError):
        return _fail(422, "invalid_manifest", str(exc), field=exc.field)
    if isinstance(exc, VsixError):
        return _fail(413 if exc.code == "too_large" else 422, f"vsix_{exc.code}", exc.message)
    if isinstance(exc, NotFound):
        return _fail(404, "not_found", exc.message)
    if isinstance(exc, TooLarge):
        return _fail(413, "too_large", exc.message)
    if isinstance(exc, BadRequest):
        return _fail(400, "bad_request", exc.message)
    if isinstance(exc, IntegrityError):
        return _fail(502, "hash_mismatch", exc.message)
    if isinstance(exc, (NetworkError, OpenVsxError)):
        return _fail(502, getattr(exc, "code", "registry_error"), exc.message)
    if isinstance(exc, HostError):
        status = 504 if exc.code == "TIMEOUT" else (501 if exc.code == "UNSUPPORTED_API" else
                                                    403 if exc.code == "PERMISSION_DENIED" else
                                                    400 if exc.code == "BAD_REQUEST" else 503)
        return _fail(status, f"host_{exc.code.lower()}", exc.message)
    log.exception("unexpected error in vsx api", exc_info=exc)
    return _fail(500, "internal", f"{type(exc).__name__}: {exc}")


def _ext_id(raw: str) -> str:
    v = raw.strip().lower()
    if not _ID.match(v):
        raise _fail(400, "bad_id", f"{raw!r} is not a valid extension id (publisher.name)")
    return v


def _version(raw: str | None) -> str | None:
    if raw is None or raw == "":
        return None
    if not _VERSION.match(raw):
        raise _fail(400, "bad_version", f"{raw!r} is not a valid version")
    return raw


def _granted(raw: list[str]) -> list[str]:
    bad = [g for g in raw if g not in PERMISSIONS]
    if bad:
        raise _fail(422, "bad_permission", f"unknown permission(s) {bad}; known: {list(PERMISSIONS)}")
    return sorted(set(raw))


class InstallBody(BaseModel):
    id: str
    version: str | None = None
    granted: list[str] = Field(default_factory=list)
    allowUnsigned: bool = False


class VersionBody(BaseModel):
    version: str
    granted: list[str] | None = None
    allowUnsigned: bool = False


class AutoUpdateBody(BaseModel):
    enabled: bool


def _parse_multipart(content_type: str, body: bytes) -> dict[str, tuple[str | None, bytes]]:
    msg = email.parser.BytesParser(policy=email.policy.HTTP).parsebytes(
        b"Content-Type: " + content_type.encode("latin-1") + b"\r\nMIME-Version: 1.0\r\n\r\n" + body)
    if not msg.is_multipart():
        raise _fail(400, "bad_multipart", "the body is not multipart/form-data")
    out: dict[str, tuple[str | None, bytes]] = {}
    for part in msg.iter_parts():
        name = part.get_param("name", header="content-disposition")
        if name:
            out[str(name)] = (part.get_filename(), part.get_payload(decode=True) or b"")
    return out


def make_router(config_dir: Path | None = None, host_factory: Callable[[VsxStore], Any] | None = None, *,
                client: OpenVsxClient | None = None, host_version: str = DEFAULT_HOST_VERSION,
                prefix: str = "", auto_update_interval: float | None = 6 * 3600.0,
                recommended_file: Path | None = None) -> APIRouter:
    cfg = Path(config_dir) if config_dir else Path(os.environ.get("QSTUDIO_HOME") or Path.home() / ".qstudio")
    reg = client or OpenVsxClient()
    store = VsxStore(cfg, host_version=host_version, client=reg)
    router = APIRouter(prefix=prefix)  # full paths live on the router, like the other routers (the security test reads them)
    host_box: dict[str, Any] = {"host": None, "error": None, "built": False}
    host_lock = threading.Lock()
    doc_versions: dict[str, int] = {}

    def on_note(method: str, params: dict[str, Any]) -> None:
        if method == "log" and params.get("extension"):
            try:
                store.append_log(str(params["extension"]), str(params.get("level", "info")), str(params.get("text", "")))
            except VsxError as exc:
                log.error("cannot append log: %s", exc)

    def default_factory(s: VsxStore) -> Any:
        js = default_host_js()
        if not js.is_file():
            raise HostError("HOST_MISSING", f"{js} does not exist")
        find_node()
        ws = Path(os.environ.get("QSTUDIO_WORKSPACE") or Path.cwd())
        return HostSupervisor(host_js=js, workspace_root=ws, storage_path=s.root / "storage",
                              extension_roots=[s.root / "extensions"], on_notification=on_note,
                              vscode_version=host_version)

    def get_host(required: bool = True) -> Any:
        with host_lock:
            if not host_box["built"]:
                try:
                    host_box["host"] = (host_factory or default_factory)(store)
                except (HostError, OSError) as exc:
                    host_box["error"] = str(exc)
                host_box["built"] = True
        if host_box["host"] is None and required:
            raise _fail(503, "host_unavailable", host_box["error"] or "no extension host is configured")
        return host_box["host"]

    def running_host() -> Any:
        h = host_box["host"]
        return h if h is not None and getattr(h, "state", "stopped") == "running" else None

    def load_in_host(ext_id: str, steps: list[dict[str, Any]]) -> None:
        h = running_host()
        if h is None:
            steps.append({"step": "host", "ok": True, "detail": f"{ext_id}: host not running; loads when it starts"})
            return
        e = store.require(ext_id)
        m = store.manifest(ext_id)
        try:
            h.load_extension(ext_id, store.ext_dir(ext_id, e["version"]), m.raw, e.get("granted", []))
            steps.append({"step": "host", "ok": True, "detail": f"{ext_id} loaded"})
        except HostError as exc:
            store.append_log(ext_id, "error", f"load failed: {exc}")
            steps.append({"step": "host", "ok": False, "detail": f"{ext_id}: {exc}"})

    def unload_from_host(ext_id: str) -> None:
        h = running_host()
        if h is not None:
            try:
                h.unload_extension(ext_id)
            except HostError as exc:
                log.error("unload of %s failed: %s", ext_id, exc)

    def run(fn: Callable[[], Any]) -> Any:
        try:
            return fn()
        except HTTPException:
            raise
        except Exception as exc:
            raise to_http(exc) from exc

    def decorate(summary: dict[str, Any], installed: dict[str, dict[str, Any]]) -> dict[str, Any]:
        cur = installed.get(summary["id"])
        summary.update({"installed": cur is not None, "installedVersion": cur["version"] if cur else None,
                        "enabled": bool(cur and cur.get("enabled", True)), "builtin": False})
        engines = (summary.get("engines") or {}).get("vscode")
        if cur and cur.get("compat"):
            summary["compat"] = cur["compat"]
        elif engines and not _safe_engine(engines):
            summary["compat"] = {"status": "unknown", "unsupportedApis": [],
                                 "reasons": [f"the newest release needs VS Code {engines}, newer than this host; Studio installs the newest older release that fits, if there is one"]}
        else:
            summary["compat"] = {"status": "unknown", "reasons": ["package not analysed until installed"],
                                 "unsupportedApis": []}
        return summary

    def _safe_engine(r: str) -> bool:
        try:
            return engine_satisfied(r, host_version)
        except ValueError:
            return False

    # ------------------------------------------------------------ registry
    @router.get("/search")
    def search(q: str = "", category: str | None = None, language: str | None = None,
               sort: str = Query("relevance", pattern="^(relevance|downloads|rating|updated)$"),
               offset: int = Query(0, ge=0, le=100000), size: int = Query(20, ge=1, le=100)) -> dict[str, Any]:
        def go() -> dict[str, Any]:
            cat, query = category, q
            if category and not q.strip() and sort == "relevance":
                sort_by = "downloads"  # a category with nothing typed: the most used first, not an arbitrary order
            else:
                sort_by = sort
            if category and category in STUDIO_CATEGORIES:
                cat = _STUDIO_TO_REGISTRY.get(category)
                if cat is None:
                    query = f"{q} {category}".strip()
            res = reg.search(query, category=cat, sort_by=sort_by, offset=offset, size=size, language=language)
            inst = store.state()
            res["items"] = [decorate(i, inst) for i in res["items"]]
            return res
        return run(go)

    @router.get("/extensions/{ext_id}")
    def details(ext_id: str, version: str | None = None) -> dict[str, Any]:
        eid, ver = _ext_id(ext_id), _version(version)

        def go() -> dict[str, Any]:
            d = reg.get_extension(eid, ver)
            out = decorate(summarise(d), store.state())
            for key, fn in (("readme", reg.readme), ("changelog", reg.changelog)):
                try:
                    out[key] = fn(d)
                except (NotFound, NetworkError, TooLarge) as exc:
                    out[key] = None
                    out[f"{key}Error"] = str(exc)
            vers = reg.versions(eid, 100)
            for v in vers[:5]:  # enrich the newest few; one request each
                try:
                    dv = reg.get_extension(eid, v["version"])
                    v["timestamp"], v["engines"] = dv.get("timestamp"), dv.get("engines")
                except OpenVsxError as exc:
                    v["error"] = str(exc)
            out["versions"] = vers
            out["dependencies"] = [f"{x['namespace']}.{x['name']}".lower() for x in d.get("dependencies") or []]
            out["extensionPack"] = [f"{x['namespace']}.{x['name']}".lower() for x in d.get("bundledExtensions") or []]
            out["repository"] = d.get("repository")
            out["homepage"] = d.get("homepage")
            try:
                pj = reg.package_json(d)
            except OpenVsxError as exc:
                pj = None
                out["manifestError"] = str(exc)
            if pj:
                try:
                    m = parse_manifest(pj, host_version)
                    out["activationEvents"] = m.effective_activation_events
                    out["contributes"] = sorted(m.contributes)
                    out["studioCategories"] = m.studio_categories
                    if out["compat"]["status"] == "unknown" or not out["installed"]:
                        out["compat"] = compat_mod.analyze(m, None, host_version)
                        out["compat"]["reasons"].append("static scan of the package code runs at install")
                except ManifestError as exc:
                    out["manifestError"] = str(exc)
            latest_engines = (d.get("engines") or {}).get("vscode")
            if latest_engines and not _safe_engine(latest_engines):
                fits = next((v for v in vers[:5] if v.get("engines") and _safe_engine((v["engines"] or {}).get("vscode", "*"))), None)
                if fits is not None:
                    out["compatibleVersion"] = fits["version"]
                    out["compat"] = {**out["compat"], "status": "unknown",
                                     "reasons": [f"the newest release ({d.get('version')}) needs VS Code {latest_engines}; release {fits['version']} fits this host and is the one that will be installed"]}
            perms = (out.get("compat") or {}).get("permissions")
            if not isinstance(perms, list):
                # Installed: the permissions it was granted at install are the ones it holds.
                cur = store.state().get(str(out.get("id", "")).lower())
                perms = list(cur.get("granted") or []) if cur else None
            if isinstance(perms, list):
                out["permissions"] = perms
                # The package code is scanned at install: until then this list comes from the manifest alone.
                out["permissionsFinal"] = bool(out.get("installed"))
            return out
        return run(go)

    # ------------------------------------------------------------ install
    def finish_install(res: Any) -> dict[str, Any]:
        for item in res.installed:
            if store.state().get(item["id"], {}).get("enabled", True):
                load_in_host(item["id"], res.steps)
        return res.as_dict()

    @router.post("/install")
    def install(body: InstallBody) -> dict[str, Any]:
        eid, ver, granted = _ext_id(body.id), _version(body.version), _granted(body.granted)
        return run(lambda: finish_install(store.install(eid, ver, granted=granted, allow_unsigned=body.allowUnsigned)))

    @router.post("/install-vsix")
    async def install_vsix(request: Request) -> dict[str, Any]:
        ct = request.headers.get("content-type", "")
        if not ct.lower().startswith("multipart/form-data"):
            raise _fail(415, "unsupported_media_type", "send multipart/form-data with a 'file' part")
        declared = request.headers.get("content-length")
        if declared and declared.isdigit() and int(declared) > MAX_UPLOAD_BYTES:
            raise _fail(413, "too_large", f"upload exceeds {MAX_UPLOAD_BYTES} bytes")
        chunks: list[bytes] = []
        total = 0
        async for chunk in request.stream():
            total += len(chunk)
            if total > MAX_UPLOAD_BYTES:
                raise _fail(413, "too_large", f"upload exceeds {MAX_UPLOAD_BYTES} bytes")
            chunks.append(chunk)
        body = b"".join(chunks)
        chunks.clear()

        def go() -> dict[str, Any]:
            parts = _parse_multipart(ct, body)
            if "file" not in parts or not parts["file"][1]:
                raise _fail(400, "missing_file", "the multipart body needs a non-empty 'file' part")
            raw_granted = parts.get("granted", (None, b"[]"))[1].decode("utf-8", "replace").strip() or "[]"
            try:
                granted = json.loads(raw_granted) if raw_granted.startswith("[") else [g for g in raw_granted.split(",") if g]
            except ValueError as exc:
                raise _fail(400, "bad_granted", f"granted must be a JSON list or comma-separated: {exc}") from exc
            if not isinstance(granted, list) or not all(isinstance(g, str) for g in granted):
                raise _fail(400, "bad_granted", "granted must be a list of strings")
            tmp_dir = store.root / "staging" / f"up-{uuid.uuid4().hex}"
            tmp_dir.mkdir(parents=True)
            try:
                f = tmp_dir / "upload.vsix"
                f.write_bytes(parts["file"][1])
                return finish_install(store.install_file(f, granted=_granted(granted), source="vsix"))
            finally:
                _rmtree(tmp_dir)
        return run(go)

    # ------------------------------------------------------------ lifecycle
    @router.post("/extensions/{ext_id}/enable")
    def enable(ext_id: str) -> dict[str, Any]:
        eid = _ext_id(ext_id)

        def go() -> dict[str, Any]:
            also = store.enable(eid)
            steps: list[dict[str, Any]] = []
            for i in also:
                load_in_host(i, steps)
            return {"id": eid, "enabled": True, "alsoEnabled": [i for i in also if i != eid], "steps": steps}
        return run(go)

    @router.post("/extensions/{ext_id}/disable")
    def disable(ext_id: str, body: dict[str, Any] | None = Body(default=None)) -> dict[str, Any]:
        eid, force = _ext_id(ext_id), bool((body or {}).get("force"))

        def go() -> dict[str, Any]:
            also = store.disable(eid, force=force)
            for i in [eid, *also]:
                unload_from_host(i)
            return {"id": eid, "enabled": False, "alsoDisabled": also}
        return run(go)

    @router.post("/extensions/{ext_id}/uninstall")
    def uninstall(ext_id: str, body: dict[str, Any] | None = Body(default=None)) -> dict[str, Any]:
        eid, b = _ext_id(ext_id), body or {}

        def go() -> dict[str, Any]:
            res = store.uninstall(eid, force=bool(b.get("force")), purge=bool(b.get("purge")))
            for i in [eid, *res["disabledDependents"]]:
                unload_from_host(i)
            return res
        return run(go)

    @router.post("/extensions/{ext_id}/update")
    def update(ext_id: str, body: dict[str, Any] | None = Body(default=None)) -> dict[str, Any]:
        eid, b = _ext_id(ext_id), body or {}
        granted = _granted(b["granted"]) if isinstance(b.get("granted"), list) else None

        def go() -> dict[str, Any]:
            res = store.update(eid, granted=granted, force=bool(b.get("force")), allow_unsigned=bool(b.get("allowUnsigned")))
            if res["updated"]:
                unload_from_host(eid)
                load_in_host(eid, res["steps"])
            return res
        return run(go)

    @router.post("/extensions/{ext_id}/install-version")
    def install_version(ext_id: str, body: VersionBody) -> dict[str, Any]:
        eid, ver = _ext_id(ext_id), _version(body.version)
        granted = _granted(body.granted) if body.granted is not None else None

        def go() -> dict[str, Any]:
            res = store.install_version(eid, ver or "", granted=granted, allow_unsigned=body.allowUnsigned)
            unload_from_host(eid)
            return finish_install(res)
        return run(go)

    @router.put("/extensions/{ext_id}/auto-update")
    def auto_update(ext_id: str, body: AutoUpdateBody) -> dict[str, Any]:
        eid = _ext_id(ext_id)
        run(lambda: store.set_auto_update(eid, body.enabled))
        return {"id": eid, "autoUpdate": body.enabled}

    @router.get("/installed")
    def installed(verify: bool = False) -> dict[str, Any]:
        return {"extensions": run(lambda: store.list(verify=verify))}

    @router.get("/extensions/{ext_id}/logs")
    def logs(ext_id: str, tail: int = Query(200, ge=1, le=5000)) -> dict[str, Any]:
        eid = _ext_id(ext_id)
        run(lambda: store.require(eid))
        return {"id": eid, "lines": run(lambda: store.read_logs(eid, tail))}

    @router.get("/extensions/{ext_id}/verify")
    def verify(ext_id: str) -> dict[str, Any]:
        eid = _ext_id(ext_id)
        return run(lambda: store.verify(eid))

    @router.get("/extensions/{ext_id}/settings")
    def get_settings(ext_id: str) -> dict[str, Any]:
        eid = _ext_id(ext_id)
        return run(lambda: store.get_settings(eid))

    @router.put("/extensions/{ext_id}/settings")
    def put_settings(ext_id: str, body: dict[str, Any] = Body(...)) -> dict[str, Any]:
        eid = _ext_id(ext_id)
        replace = bool(body.get("replace")) if "values" in body else False
        values = body["values"] if isinstance(body.get("values"), dict) and set(body) <= {"values", "replace"} else body
        return run(lambda: store.set_settings(eid, values, replace=replace))

    @router.post("/extensions/{ext_id}/export")
    def export(ext_id: str) -> Response:
        eid = _ext_id(ext_id)

        def go() -> Response:
            tmp = store.root / "staging" / f"exp-{uuid.uuid4().hex}"
            tmp.mkdir(parents=True)
            try:
                out = tmp / f"{eid}.vsix"
                digest = store.export(eid, out)
                data = out.read_bytes()
            finally:
                _rmtree(tmp)
            ver = store.require(eid)["version"]
            return Response(data, media_type="application/octet-stream",
                            headers={"Content-Disposition": f'attachment; filename="{eid}-{ver}.vsix"',
                                     "X-Content-Sha256": digest})
        return run(go)

    # ------------------------------------------------------------ host-backed
    @router.post("/commands/{command}/run")
    def run_command(command: str, body: dict[str, Any] | None = Body(default=None)) -> dict[str, Any]:
        if not _COMMAND.match(command):
            raise _fail(400, "bad_command", f"{command!r} is not a valid command id")
        args = (body or {}).get("args", [])
        if not isinstance(args, list):
            raise _fail(400, "bad_args", "args must be a list")

        def go() -> dict[str, Any]:
            res = get_host().request("executeCommand", {"command": command, "args": args})
            return {"value": (res or {}).get("value")}
        return run(go)

    @router.get("/contributions")
    def contributions() -> dict[str, Any]:
        return run(store.contributions)

    def language(op: str, method: str, extra: tuple[str, ...]) -> Callable[..., dict[str, Any]]:
        def handler(body: dict[str, Any] = Body(...)) -> dict[str, Any]:
            uri = body.get("uri")
            if not isinstance(uri, str) or not uri or not isinstance(body.get("text", ""), str):
                raise _fail(400, "bad_request", "uri (string) and text (string) are required")

            def go() -> dict[str, Any]:
                h = get_host()
                ver = doc_versions.get(uri, 0) + 1
                h.request("document", {"op": "open" if uri not in doc_versions else "change", "uri": uri,
                                       "languageId": body.get("languageId", "plaintext"), "version": ver,
                                       "text": body.get("text", "")})
                doc_versions[uri] = ver
                params = {"uri": uri, **{k: body[k] for k in extra if k in body}}
                return h.request(method, params) or {}
            return run(go)
        router.add_api_route(f"/language/{op}", handler, methods=["POST"])
        return handler

    language("diagnostics", "provideDiagnostics", ())
    language("completions", "provideCompletions", ("line", "character", "trigger"))
    language("format", "provideFormatting", ("options",))
    language("code-actions", "provideCodeActions", ("range", "diagnostics"))

    count_cache: dict[str, Any] = {"at": 0.0, "data": {}}
    rec_cache: dict[str, tuple[float, dict[str, Any] | None, str | None]] = {}

    def registry_counts() -> dict[str, tuple[int | None, str]]:
        """Live totals per Studio category (a Studio category with an Open VSX category uses it; the others are a keyword
        search, so their count is approximate). Cached for 15 minutes; a failed lookup gives None, never a made-up number."""
        now = time.time()
        if count_cache["data"] and now - count_cache["at"] < 900:
            return count_cache["data"]

        def one(name: str) -> tuple[str, tuple[int | None, str]]:
            cat = _STUDIO_TO_REGISTRY.get(name)
            try:
                res = reg.search("" if cat else name, category=cat, size=1)
                return name, (int(res["total"]), "category" if cat else "keyword")
            except Exception as exc:  # noqa: BLE001 - reported to the caller as "no count", logged
                logging.getLogger("qstudio.vsx").warning("category count for %s failed: %s", name, exc)
                return name, (None, "unavailable")

        with ThreadPoolExecutor(max_workers=8) as pool:
            data = dict(pool.map(one, STUDIO_CATEGORIES))
        if any(v[0] is not None for v in data.values()):
            count_cache.update(at=now, data=data)
        return data

    @router.get("/categories")
    def categories() -> dict[str, Any]:
        installed = dict.fromkeys(STUDIO_CATEGORIES, 0)
        for e in run(store.state).values():
            for c in e.get("studioCategories", []):
                if c in installed:
                    installed[c] += 1
        live = registry_counts()
        out = []
        for n in STUDIO_CATEGORIES:
            total, kind = live.get(n, (None, "unavailable"))
            out.append({"id": n, "name": n, "count": total if total is not None else installed[n], "installed": installed[n], "countKind": kind})
        return {"categories": out}

    @router.get("/recommended")
    def recommended(category: str | None = None) -> dict[str, Any]:
        """The curated list for a category (or a mix), with every detail fetched live from the registry."""
        if category is not None and category not in STUDIO_CATEGORIES:
            raise _fail(422, "bad_category", f"{category!r} is not one of the Studio categories")
        try:
            table = recommended_mod.load(recommended_file)
        except recommended_mod.RecommendedError as exc:
            raise _fail(500, "recommended_unreadable", str(exc)) from exc
        entries = recommended_mod.ids_for(table, category)

        def one(entry: dict[str, Any]) -> tuple[dict[str, Any], dict[str, Any] | None, str | None]:
            eid = entry["id"].lower()
            hit = rec_cache.get(eid)
            if hit and time.time() - hit[0] < 600:
                return entry, hit[1], hit[2]
            try:
                item, why = summarise(reg.get_extension(entry["id"])), None
            except NotFound:
                item, why = None, "not on Open VSX"
            except (NetworkError, OpenVsxError) as exc:
                item, why = None, f"registry error: {exc}"
            rec_cache[eid] = (time.time(), item, why)
            return entry, item, why

        with ThreadPoolExecutor(max_workers=8) as pool:
            fetched = list(pool.map(one, entries))
        inst = store.state()
        items, unavailable = [], []
        for entry, item, why in fetched:
            if item is None:
                unavailable.append({"id": entry["id"], "reason": why})
                continue
            row = decorate(dict(item), inst)
            row["why"], row["recommendedFor"] = entry["why"], entry["category"]
            items.append(row)
        return {"category": category, "total": len(items), "items": items, "unavailable": unavailable, "source": "config/vsx_recommended.yaml"}

    @router.get("/host")
    def host_status() -> dict[str, Any]:
        h = get_host(required=False)
        if h is None:
            return {"state": "stopped", "pid": None, "restarts": 0, "memoryMb": None, "loaded": [],
                    "error": host_box["error"]}
        return h.status()

    @router.post("/host/{action}")
    def host_control(action: str) -> dict[str, Any]:
        if action not in ("start", "stop", "restart"):
            raise _fail(404, "not_found", f"unknown host action {action!r}")

        def go() -> dict[str, Any]:
            h = get_host()
            if action == "stop":
                h.stop()
            else:
                if action == "restart":
                    h.restart()
                else:
                    h.start()
                steps: list[dict[str, Any]] = []
                for eid, e in store.state().items():
                    if e.get("enabled", True) and eid not in h.loaded:
                        load_in_host(eid, steps)
            return h.status()
        return run(go)

    def auto_update_all() -> dict[str, Any]:
        """Update every extension whose Auto Update flag is on, never one that is pinned.

        An update is installed with the permissions the person ALREADY granted. A version that needs more is not
        installed (the store answers permission_required): it is reported here and the person is asked in the UI.
        """
        results: list[dict[str, Any]] = []
        for eid, entry in list(store.state().items()):
            if not entry.get("autoUpdate") or entry.get("pinned"):
                continue
            try:
                res = store.update(eid, allow_unsigned=not entry.get("signed"))
                if res["updated"]:
                    unload_from_host(eid)
                    load_in_host(eid, res["steps"])
                results.append({"id": eid, "updated": res["updated"], "from": res["from"], "to": res["to"]})
            except VsxError as exc:
                results.append({"id": eid, "updated": False, "error": {"code": getattr(exc, "code", "error"), "message": str(exc)}})
        return {"checked": len(results), "updated": sum(1 for r in results if r["updated"]), "results": results}

    @router.post("/auto-update/run")
    def auto_update_run() -> dict[str, Any]:
        """Run the Auto Update pass now (the background loop runs the same code every few hours)."""
        return run(auto_update_all)

    stop_updates = threading.Event()

    def auto_update_loop() -> None:
        log = logging.getLogger("qstudio.vsx")
        while not stop_updates.wait(auto_update_interval or 0):
            try:
                out = auto_update_all()
                if out["checked"]:
                    log.info("VS Code extension auto-update: %s checked, %s updated", out["checked"], out["updated"])
            except Exception:  # noqa: BLE001 - a failed pass is logged with its traceback and retried next interval
                log.exception("VS Code extension auto-update pass failed")

    def start_auto_updates() -> None:
        if auto_update_interval:
            threading.Thread(target=auto_update_loop, name="vsx-auto-update", daemon=True).start()

    def stop_host_on_shutdown() -> None:
        stop_updates.set()
        # The Node host is a child process: never leave it running when the API stops.
        h = host_box["host"]
        if h is not None:
            h.stop()

    router.add_event_handler("startup", start_auto_updates)
    router.add_event_handler("shutdown", stop_host_on_shutdown)
    router.vsx_store = store  # type: ignore[attr-defined]  (tests and the lead can reach the store)
    return router
