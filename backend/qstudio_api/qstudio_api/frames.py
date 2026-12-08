"""Simulation frames and fields: storage for the worker, the frame API and the exports (Phase 2.0 M4).

The physics nodes write their frames and final fields through ``BlobFieldStore`` into the org's
artifact blobs (content-addressed, so a re-run that computes the same fields stores nothing new);
the run's artifacts then reference those blobs (``artifacts/recorder.py``). The files and their
manifest are ``qstudio_physics.frames``'s.

Routes (control plane, ``/v1``). Every one loads the run through the caller's org (another org's
run is a 404, as for artifacts) and, with ``project_id``, also requires the run to belong to that
project (a mismatch is the same 404). Frames are served only from a finished run's stored files.

  GET /v1/runs/{id}/frames                       the run's frame sets (node, port) with their manifests
  GET /v1/runs/{id}/frames/range?start=&stop=    consecutive display frames of one field, as raw uint8
  GET /v1/runs/{id}/frames/export?format=        png | gif | npz | csv | vti (webm: 501, not built)
  GET /v1/runs/{id}/frames/solid                 the solid mask (blocks) as raw uint8, 1 = solid (M5)
  GET /v1/runs/{id}/frames/{index}?field=&format=u8|f32|json   one frame of one field

Common query parameters: ``node`` (the solver node; needed only when the run has several frame sets),
``field`` (default: the first field) and ``project_id``. A 3D run (``grid.nz > 1``, Phase 2.1) is served as
axis-aligned **slices**: ``axis`` (x, y or z; default z) and ``layer`` (default the middle one) pick the plane of a
frame, a range, a PNG or a GIF, and the headers carry ``axis``, ``layer`` and the full ``grid``; ``/solid`` without
``axis`` returns the whole voxel mask (x fastest, then y, then z); npz, CSV and VTI hold the whole volume. Responses larger than
``multiphysics.frames.max_response_bytes`` are refused with 413 before they are built.
"""

from __future__ import annotations

import hashlib
import io
import json
import math
import re
from collections.abc import Callable
from typing import Any

import numpy as np
from fastapi import APIRouter, Depends, HTTPException, Response
from qstudio_physics import load_limits
from qstudio_physics.export import COLORMAPS, colormap_lut, csv_text, npz_bytes, render, upscale, vti_text
from qstudio_physics.frames import dequantise, grid_shape, is_field_ref, slice_dims, take_slice

from .auth import Principal
from .blobs import Blobs

FORMATS = ("png", "gif", "npz", "csv", "vti", "webm")
#: Pixel scale of PNG and GIF exports (each node becomes a scale × scale block).
MAX_SCALE = 16
#: A GIF frame's display time (ms) bounds.
GIF_MS = (20, 5000)
#: Characters kept in a download's file name; anything else (quotes, ";", CR/LF, non-ASCII) becomes "_". The node id
#: comes from the person's graph, so it must not reach the Content-Disposition header as written (M9 security review).
_UNSAFE_NAME = re.compile(r"[^A-Za-z0-9._-]+")


def safe_filename(name: str) -> str:
    """``name`` reduced to ``[A-Za-z0-9._-]`` (at most 120 characters, never starting with a dot)."""
    out = _UNSAFE_NAME.sub("_", name).lstrip(".")[:120]
    return out or "export"


class FieldStoreFull(RuntimeError):
    """Storing these fields would pass the workspace's storage limit."""


class BlobFieldStore:
    """``qstudio_physics.frames.FieldStore`` over one org's artifact blobs, inside its storage limit."""

    def __init__(self, blobs: Blobs, org_id: str, limits: Callable[[str], dict[str, int | None]] | None = None) -> None:
        self.blobs = blobs
        self.org_id = org_id
        self.limits = limits
        self._pending = 0

    def reserve(self, nbytes: int) -> None:
        """Refuse, before anything is written, files that would pass the storage limit (``FieldStoreFull``)."""
        if self.limits is None:
            return
        lim = self.limits(self.org_id)
        cap = lim.get("storage_limit")
        stored = int(lim.get("stored") or 0)
        if cap is not None and stored + self._pending + nbytes > cap:
            left = max(0, cap - stored - self._pending)
            raise FieldStoreFull(
                f"the simulation's fields were not stored: they need {nbytes / 1e6:.1f} MB and this workspace has {left / 1e6:.1f} MB left of its "
                f"{cap / 1e9:.1f} GB storage limit. Store fewer frames (scenario parameter frames), delete artifacts or datasets, or change plan."
            )

    def put(self, data: bytes, media_type: str) -> str:
        sha = hashlib.sha256(data).hexdigest()
        if self.blobs.exists(self.org_id, sha):
            return sha
        self.reserve(len(data))
        got, _, _ = self.blobs.put_bytes(self.org_id, data, media_type)
        self._pending += len(data)
        return got

    def get(self, sha256: str) -> bytes:
        if not self.blobs.exists(self.org_id, sha256):
            raise KeyError(f"stored file {sha256[:12]} no longer exists")
        return self.blobs.read(self.org_id, sha256)

    def exists(self, sha256: str) -> bool:
        return self.blobs.exists(self.org_id, sha256)


# -- the frame sets of a run ----------------------------------------------------------------------


def frame_sets(rec: dict[str, Any]) -> list[dict[str, Any]]:
    """Every stored field reference among the run's stage outputs: ``{node, port, stage, ref}``."""
    out: list[dict[str, Any]] = []
    for stage in (rec.get("result") or {}).get("stages") or []:
        for key, value in (stage.get("outputs") or {}).items():
            if is_field_ref(value) and value.get("stored"):
                node, _, port = key.rpartition(".")
                out.append({"node": node, "port": port, "stage": stage.get("id"), "ref": value})
    return out


class Frames:
    """Reads a run's stored frames (through its own org's blobs) and builds the exports."""

    def __init__(self, blobs: Blobs) -> None:
        self.blobs = blobs

    # -- lookup ------------------------------------------------------------------------------------
    def frame_set(self, rec: dict[str, Any], node: str | None) -> dict[str, Any]:
        if rec.get("status") not in ("succeeded", "failed", "cancelled"):
            raise HTTPException(409, f"this run is {rec.get('status')}: frames can be fetched once it has finished (follow its frame events until then)")
        sets = frame_sets(rec)
        if node is not None:
            sets = [s for s in sets if s["node"] == node]
        if not sets:
            raise HTTPException(404, "this run stored no frames" + (f" for node {node!r}" if node else ""))
        if len(sets) > 1:
            raise HTTPException(422, {"message": "this run has several frame sets; name one with ?node=", "nodes": [s["node"] for s in sets]})
        return sets[0]

    def manifest(self, rec: dict[str, Any], fs: dict[str, Any]) -> dict[str, Any]:
        data = self._read(rec, fs["ref"]["manifest_sha256"])
        out: dict[str, Any] = json.loads(data)
        return out

    def _read(self, rec: dict[str, Any], sha: str) -> bytes:
        org = rec["org_id"]
        if not self.blobs.exists(org, sha):
            raise HTTPException(410, "the stored frames of this run were deleted (retention or by hand); run it again to recompute them")
        return self.blobs.read(org, sha)

    def _reader(self, rec: dict[str, Any], manifest: dict[str, Any], which: str) -> Any:
        import pyarrow as pa

        info = manifest["files"].get(which)
        if info is None:
            raise HTTPException(404, f"this run stored no {which} frames (the scenario asked for frames = 0)")
        return pa.ipc.open_file(pa.BufferReader(self._read(rec, info["sha256"])))

    @staticmethod
    def field_info(manifest: dict[str, Any], field: str | None) -> dict[str, Any]:
        fields = manifest["fields"]
        if field is None:
            return dict(fields[0])
        for f in fields:
            if f["name"] == field:
                return dict(f)
        raise HTTPException(422, {"message": f"unknown field {field!r}", "fields": [f["name"] for f in fields]})

    @staticmethod
    def check_index(manifest: dict[str, Any], index: int) -> None:
        n = manifest["frames"]["count"]
        if not 0 <= index < n:
            raise HTTPException(404, f"no frame {index}: this run stored frames 0 to {n - 1}" if n else "this run stored no frames")

    @staticmethod
    def cap(nbytes: int, what: str) -> None:
        limit = load_limits().max_response_bytes
        if nbytes > limit:
            raise HTTPException(413, f"{what} would be {nbytes / 1e6:.1f} MB; the limit is {limit / 1e6:.1f} MB (multiphysics.frames.max_response_bytes). Ask for fewer frames, a smaller scale or one field.")

    # -- frames ------------------------------------------------------------------------------------
    def display(self, rec: dict[str, Any], manifest: dict[str, Any], index: int, field: str) -> np.ndarray[Any, Any]:
        batch = self._reader(rec, manifest, "display").get_batch(index)
        out: np.ndarray[Any, Any] = batch.column(field).to_numpy(zero_copy_only=False)
        return out

    def displays(self, rec: dict[str, Any], manifest: dict[str, Any], indices: list[int], field: str) -> list[np.ndarray[Any, Any]]:
        """Several display frames of one field from **one** read of the display file (M9 security review: a range
        or a GIF used to read the whole file once per frame)."""
        reader = self._reader(rec, manifest, "display")
        return [reader.get_batch(i).column(field).to_numpy(zero_copy_only=False) for i in indices]

    def raw(self, rec: dict[str, Any], manifest: dict[str, Any], index: int, fields: list[str]) -> dict[str, np.ndarray[Any, Any]]:
        """float32 values of a raw frame (``index`` must be one of ``raw_indices``)."""
        raw_idx = manifest["frames"]["raw_indices"]
        if index not in raw_idx:
            near = sorted(raw_idx, key=lambda i: abs(i - index))[:2]
            raise HTTPException(409, {"message": f"frame {index} is stored only as 8-bit display values; float values are kept for every {manifest['frames']['raw_every']}th frame and the last", "nearest_raw": sorted(near)})
        batch = self._reader(rec, manifest, "raw").get_batch(raw_idx.index(index))
        return {f: batch.column(f).to_numpy(zero_copy_only=False) for f in fields}

    def raws(self, rec: dict[str, Any], manifest: dict[str, Any], fields: list[str]) -> list[dict[str, np.ndarray[Any, Any]]]:
        """Every raw frame (``raw_indices`` order) of ``fields``, from one read of the raw file."""
        reader = self._reader(rec, manifest, "raw")
        return [{f: reader.get_batch(k).column(f).to_numpy(zero_copy_only=False) for f in fields} for k in range(len(manifest["frames"]["raw_indices"]))]

    def final(self, rec: dict[str, Any], manifest: dict[str, Any]) -> dict[str, np.ndarray[Any, Any]]:
        batch = self._reader(rec, manifest, "final").get_batch(0)
        return {name: batch.column(name).to_numpy(zero_copy_only=False) for name in batch.schema.names}


def plane(m: dict[str, Any], axis: str | None, layer: int | None) -> tuple[Callable[[np.ndarray[Any, Any]], np.ndarray[Any, Any]], dict[str, Any]]:
    """How to cut one frame of this manifest to what is served, and the header keys describing it.

    2D: the frame itself (``axis``/``layer`` refused). 3D: the plane normal to ``axis`` at ``layer`` (default z, the
    middle layer); ``nx``/``ny`` of the header are the plane's width and height, so a 2D reader draws it as is."""
    g = m["grid"]
    nz = int(g.get("nz", 1))
    if nz == 1:
        if axis is not None or layer is not None:
            raise HTTPException(422, "axis and layer pick a slice of a 3D run; this run is 2D (nz = 1)")
        return (lambda v: v), {"nx": g["nx"], "ny": g["ny"]}
    ax = axis or "z"
    if ax not in ("x", "y", "z"):
        raise HTTPException(422, "axis: x, y or z")
    width, height, layers = slice_dims(m, ax)
    k = layers // 2 if layer is None else layer
    if not 0 <= k < layers:
        raise HTTPException(422, f"layer: 0 to {layers - 1} along {ax}")
    shape = grid_shape(m)
    return (lambda v: take_slice(v, shape, ax, k)), {"nx": width, "ny": height, "axis": ax, "layer": k, "grid": {"nx": g["nx"], "ny": g["ny"], "nz": nz}}


def _header(value: dict[str, Any]) -> str:
    return json.dumps(value, separators=(",", ":"), allow_nan=False)


def _parse_frame(frame: str | None, manifest: dict[str, Any]) -> int | str:
    """``final``, or a frame index (default: the last frame)."""
    n = manifest["frames"]["count"]
    if frame is None:
        return n - 1 if n else "final"
    if frame == "final":
        return "final"
    try:
        idx = int(frame)
    except ValueError:
        raise HTTPException(422, "frame: an index or 'final'") from None
    Frames.check_index(manifest, idx)
    return idx


def make_router(frames: Frames, current: Any, own_run: Callable[[str, Principal], dict[str, Any]]) -> APIRouter:
    r = APIRouter()

    def load(run_id: str, who: Principal, project_id: str | None, node: str | None) -> tuple[dict[str, Any], dict[str, Any], dict[str, Any]]:
        rec = own_run(run_id, who)  # 404 for another org's run, before anything else
        if project_id is not None and rec.get("project_id") != project_id:
            raise HTTPException(404, "unknown run")
        fs = frames.frame_set(rec, node)
        return rec, fs, frames.manifest(rec, fs)

    def etag(fs: dict[str, Any], *parts: Any) -> str:
        return '"' + hashlib.sha256(json.dumps([fs["ref"]["manifest_sha256"], *parts], default=str).encode()).hexdigest()[:32] + '"'

    cache = {"Cache-Control": "private, max-age=86400, immutable", "X-Content-Type-Options": "nosniff"}

    @r.get("/v1/runs/{run_id}/frames")
    def list_frames(run_id: str, project_id: str | None = None, who: Principal = Depends(current)) -> dict[str, Any]:
        """The run's stored frame sets: node, port, stage and manifest."""
        rec = own_run(run_id, who)
        if project_id is not None and rec.get("project_id") != project_id:
            raise HTTPException(404, "unknown run")
        sets = frame_sets(rec) if rec.get("status") in ("succeeded", "failed", "cancelled") else []
        return {"run_id": run_id, "status": rec.get("status"), "sets": [{"node": s["node"], "port": s["port"], "stage": s["stage"], "manifest": frames.manifest(rec, s)} for s in sets]}

    @r.get("/v1/runs/{run_id}/frames/range")
    def frame_range(run_id: str, start: int = 0, stop: int | None = None, field: str | None = None, node: str | None = None, project_id: str | None = None, axis: str | None = None, layer: int | None = None, who: Principal = Depends(current)) -> Response:
        """Display frames ``start`` to ``stop − 1`` of one field: ``count × nx × ny`` uint8, frame after frame (3D: one
        slice of each, ``axis``/``layer``)."""
        rec, fs, m = load(run_id, who, project_id, node)
        info = Frames.field_info(m, field)
        n = m["frames"]["count"]
        stop = n if stop is None else stop
        if not 0 <= start < stop <= n:
            raise HTTPException(422, f"need 0 <= start < stop <= {n}")
        cut, dims = plane(m, axis, layer)
        Frames.cap((stop - start) * dims["nx"] * dims["ny"], "this range")
        body = b"".join(cut(a).tobytes() for a in frames.displays(rec, m, list(range(start, stop)), info["name"]))
        d = info["display"]
        head = {"field": info["name"], "unit": info["unit"], "start": start, "stop": stop, "count": stop - start, **dims, "dtype": "uint8", "scale": d["scale"], "offset": d["offset"], "steps": m["frames"]["steps"][start:stop]}
        return Response(body, media_type="application/octet-stream", headers={**cache, "X-QStudio-Frames": _header(head), "ETag": etag(fs, "range", start, stop, info["name"], *(() if "axis" not in dims else (dims["axis"], dims["layer"])))})

    @r.get("/v1/runs/{run_id}/frames/solid")
    def solid_mask(run_id: str, node: str | None = None, project_id: str | None = None, axis: str | None = None, layer: int | None = None, who: Principal = Depends(current)) -> Response:
        """The solid mask of the run's grid (``nx × ny`` uint8, x fastest, 1 = solid), from the final fields file:
        the Simulation window draws these cells as blocks. 3D: the whole ``nx × ny × nz`` voxel mask (x, then y,
        then z), or one slice with ``axis``."""
        rec, fs, m = load(run_id, who, project_id, node)
        g = m["grid"]
        nz = int(g.get("nz", 1))
        if nz > 1 and axis is None:
            if layer is not None:
                raise HTTPException(422, "layer needs an axis")
            Frames.cap(g["nx"] * g["ny"] * nz, "this mask")
            body = np.ascontiguousarray(frames.final(rec, m)["solid"], dtype=np.uint8).tobytes()
            head = {"nx": g["nx"], "ny": g["ny"], "nz": nz, "dtype": "uint8", "meaning": "1 = solid"}
            return Response(body, media_type="application/octet-stream", headers={**cache, "X-QStudio-Frame": _header(head), "ETag": etag(fs, "solid")})
        cut, dims = plane(m, axis, layer)
        Frames.cap(dims["nx"] * dims["ny"], "this mask")
        body = np.ascontiguousarray(cut(frames.final(rec, m)["solid"]), dtype=np.uint8).tobytes()
        head = {"nx": dims["nx"], "ny": dims["ny"], "nz": g.get("nz", 1), "dtype": "uint8", "meaning": "1 = solid", **({k: dims[k] for k in ("axis", "layer", "grid")} if "axis" in dims else {})}
        return Response(body, media_type="application/octet-stream", headers={**cache, "X-QStudio-Frame": _header(head), "ETag": etag(fs, "solid", *(() if "axis" not in dims else (dims["axis"], dims["layer"])))})

    @r.get("/v1/runs/{run_id}/frames/export")
    def frame_export(
        run_id: str,
        format: str | None = None,  # noqa: A002 - the query parameter's name
        field: str | None = None,
        frame: str | None = None,
        start: int = 0,
        stop: int | None = None,
        every: int = 1,
        scale: int = 4,
        colormap: str = "gray",
        ms: int = 100,
        node: str | None = None,
        project_id: str | None = None,
        axis: str | None = None,
        layer: int | None = None,
        who: Principal = Depends(current),
    ) -> Response:
        """A file: ``png`` (one frame of one field), ``gif`` (frames start..stop−1 every ``every``), ``npz``
        (``frame`` = final (default), a raw index, or ``raw`` for every raw frame), ``csv`` (one field of a raw or
        the final frame), ``vti`` (every field of a raw or the final frame). ``webm`` is not built (501)."""
        # The run is authorised first: another org's run is a 404 whatever the other parameters say.
        rec, fs, m = load(run_id, who, project_id, node)
        if format not in FORMATS:
            raise HTTPException(422, f"format: one of {', '.join(FORMATS)}")
        if format == "webm":
            raise HTTPException(501, "WebM export is not built on the server (it needs a video encoder, a new dependency); PLAN.md §13 records it in the browser (MediaRecorder) with the Simulation window. See docs/release/NOT_COVERED_REGISTER.md.")
        g = m["grid"]
        nx, ny, dx = g["nx"], g["ny"], g["dx"]["value"]
        nz = int(g.get("nz", 1))
        stem = safe_filename(f"{fs['node']}-{run_id[:8]}")
        if format in ("png", "gif"):
            # A 3D run's image is one slice (axis, layer); the slice's width and height replace nx and ny.
            cut, dims = plane(m, axis, layer)
            nx, ny = dims["nx"], dims["ny"]
            if colormap not in COLORMAPS:
                raise HTTPException(422, f"colormap: one of {', '.join(COLORMAPS)}")
            if not 1 <= scale <= MAX_SCALE:
                raise HTTPException(422, f"scale: 1 to {MAX_SCALE}")
            info = Frames.field_info(m, field)
            lut = colormap_lut(colormap)
            n = m["frames"]["count"]
            if n == 0:
                raise HTTPException(404, "this run stored no frames (the scenario asked for frames = 0)")
            if format == "png":
                pick = _parse_frame(frame, m)
                if pick == "final":
                    raise HTTPException(422, "png renders a stored frame: give its index (the last frame is the final state)")
                assert isinstance(pick, int)
                Frames.cap(nx * ny * scale * scale * 3, "this image")
                return _png(render(cut(frames.display(rec, m, pick, info["name"])), nx, ny, lut, scale), info, m, pick, safe_filename(f"{stem}-{info['name']}-{pick}.png"))
            stop = n if stop is None else stop
            if not 0 <= start < stop <= n or every < 1:
                raise HTTPException(422, f"need 0 <= start < stop <= {n} and every >= 1")
            if not GIF_MS[0] <= ms <= GIF_MS[1]:
                raise HTTPException(422, f"ms: {GIF_MS[0]} to {GIF_MS[1]}")
            picks = list(range(start, stop, every))
            Frames.cap(len(picks) * nx * ny * scale * scale, "this animation")
            images = [upscale(cut(a), nx, ny, scale) for a in frames.displays(rec, m, picks, info["name"])]
            return _gif(images, lut, ms, info, m, picks, safe_filename(f"{stem}-{info['name']}.gif"))
        if axis is not None or layer is not None:
            raise HTTPException(422, "axis and layer apply to png and gif; npz, csv and vti hold the whole grid")
        names = [f["name"] for f in m["fields"]]
        units = {f["name"]: f["unit"] for f in m["fields"]}
        shape = grid_shape(m)
        cells = nx * ny * nz
        if format == "npz":
            if frame == "raw":
                raw_idx = m["frames"]["raw_indices"]
                Frames.cap(len(raw_idx) * len(names) * cells * 4, "this file")
                rows = frames.raws(rec, m, names)
                arrays: dict[str, Any] = {n_: np.stack([r[n_].reshape(shape) for r in rows]) for n_ in names}
                arrays["steps"] = np.asarray([m["frames"]["steps"][i] for i in raw_idx], dtype=np.int64)
                arrays["frame_index"] = np.asarray(raw_idx, dtype=np.int64)
                final = frames.final(rec, m)
                arrays["solid"] = final["solid"].reshape(shape).astype(bool)
                return _file(npz_bytes(arrays, m), "application/octet-stream", f"{stem}-raw-frames.npz")
            pick = _parse_frame(frame or "final", m)
            Frames.cap(len(names) * cells * 8, "this file")
            values, step = _values(frames, rec, m, pick, names)
            arrays = {k: v.reshape(shape) for k, v in values.items()}
            arrays["step"] = np.asarray(step, dtype=np.int64)
            return _file(npz_bytes(arrays, m), "application/octet-stream", f"{stem}-{pick}.npz")
        pick = _parse_frame(frame or "final", m)
        if format == "csv":
            info = Frames.field_info(m, field)
            Frames.cap(cells * 80, "this file")
            values, _ = _values(frames, rec, m, pick, [info["name"], "solid"])
            text = csv_text(info["name"], info["unit"], values[info["name"]], values["solid"].astype(bool), nx, ny, dx, nz)
            return _file(text.encode(), "text/csv", safe_filename(f"{stem}-{info['name']}-{pick}.csv"))
        # vti
        chosen = [Frames.field_info(m, field)["name"]] if field else names
        Frames.cap((len(chosen) * 26 + 2) * cells + 4096, "this file")
        values, _ = _values(frames, rec, m, pick, [*chosen, "solid"])
        text = vti_text({k: values[k] for k in chosen}, values["solid"].astype(bool), nx, ny, dx, units=units, nz=nz)
        return _file(text.encode(), "application/xml", f"{stem}-{pick}.vti")

    @r.get("/v1/runs/{run_id}/frames/{index}")
    def one_frame(run_id: str, index: str, field: str | None = None, format: str = "u8", node: str | None = None, project_id: str | None = None, axis: str | None = None, layer: int | None = None, who: Principal = Depends(current)) -> Response:  # noqa: A002
        """One frame of one field: ``u8`` (display values, raw bytes), ``f32`` (raw frames only, little-endian
        float32) or ``json`` (numbers: float32 values for a raw frame, else the dequantised display values)."""
        rec, fs, m = load(run_id, who, project_id, node)  # authorised before any parameter is checked
        if format not in ("u8", "f32", "json"):
            raise HTTPException(422, "format: u8, f32 or json")
        if not index.isdigit():
            raise HTTPException(422, "index: a frame number (0, 1, …)")
        idx = int(index)
        Frames.check_index(m, idx)
        info = Frames.field_info(m, field)
        cut, dims = plane(m, axis, layer)
        t = m["frames"]["t_physical"]
        head = {
            "index": idx,
            "step": m["frames"]["steps"][idx],
            "t_physical": t[idx] if t else None,
            "field": info["name"],
            "unit": info["unit"],
            **dims,
        }
        tag = etag(fs, idx, info["name"], format, *(() if "axis" not in dims else (dims["axis"], dims["layer"])))
        if format == "u8":
            d = info["display"]
            body = cut(frames.display(rec, m, idx, info["name"])).tobytes()
            return Response(body, media_type="application/octet-stream", headers={**cache, "X-QStudio-Frame": _header({**head, "dtype": "uint8", "scale": d["scale"], "offset": d["offset"]}), "ETag": tag})
        if format == "f32":
            vals = cut(frames.raw(rec, m, idx, [info["name"]])[info["name"]])
            return Response(vals.astype("<f4").tobytes(), media_type="application/octet-stream", headers={**cache, "X-QStudio-Frame": _header({**head, "dtype": "float32"}), "ETag": tag})
        Frames.cap(dims["nx"] * dims["ny"] * 24, "this frame as JSON")  # a float as text is at most ~24 bytes
        if idx in m["frames"]["raw_indices"]:
            vals = cut(frames.raw(rec, m, idx, [info["name"]])[info["name"]]).astype(np.float64)
            source = "raw float32"
        else:
            d = info["display"]
            vals = dequantise(cut(frames.display(rec, m, idx, info["name"])), d["scale"], d["offset"])
            source = f"8-bit display values, dequantised (error at most {d['scale'] / 2:.3g} {info['unit'] or ''})".rstrip()
        return Response(json.dumps({**head, "source": source, "values": [v if math.isfinite(v) else None for v in vals.tolist()]}), media_type="application/json", headers={**cache, "ETag": tag})

    return r


def _values(frames: Frames, rec: dict[str, Any], m: dict[str, Any], pick: int | str, names: list[str]) -> tuple[dict[str, np.ndarray[Any, Any]], int]:
    """Float values of the final state (float64) or a raw frame (float32), plus the solid mask."""
    final = frames.final(rec, m)
    if pick == "final":
        return {k: final[k] for k in names}, int(m["time"]["final_step"])
    assert isinstance(pick, int)
    want = [k for k in names if k != "solid"]
    out = frames.raw(rec, m, pick, want)
    if "solid" in names:
        out["solid"] = final["solid"]
    return out, int(m["frames"]["steps"][pick])


def _file(data: bytes, media: str, filename: str) -> Response:
    Frames.cap(len(data), "this file")
    return Response(data, media_type=media, headers={"Content-Disposition": f'attachment; filename="{filename}"', "X-Content-Type-Options": "nosniff", "Cache-Control": "private, max-age=3600"})


def _legend(info: dict[str, Any], m: dict[str, Any]) -> dict[str, str]:
    d = info["display"]
    return {"field": info["name"], "unit": str(info["unit"] or ""), "range": f"{d['offset']!r} to {d['offset'] + 255 * d['scale']!r}", "solver": str((m.get("solver") or {}).get("version") or ""), "scenario_sha256": str(m.get("scenario_sha256") or "")}


def _png(pixels: np.ndarray[Any, Any], info: dict[str, Any], m: dict[str, Any], index: int, filename: str) -> Response:
    from PIL import Image
    from PIL.PngImagePlugin import PngInfo

    meta = PngInfo()
    for k, v in {**_legend(info, m), "frame": str(index), "step": str(m["frames"]["steps"][index])}.items():
        meta.add_text(f"qstudio:{k}", v)
    buf = io.BytesIO()
    Image.fromarray(pixels, "RGB").save(buf, format="PNG", pnginfo=meta)
    return _file(buf.getvalue(), "image/png", filename)


def _gif(images: list[np.ndarray[Any, Any]], lut: np.ndarray[Any, Any], ms: int, info: dict[str, Any], m: dict[str, Any], picks: list[int], filename: str) -> Response:
    """A looping GIF whose palette is the colormap: each pixel's index is its 8-bit display value."""
    from PIL import Image

    palette = lut.astype(np.uint8).ravel().tolist()
    frames_p = []
    for px in images:
        img = Image.fromarray(np.ascontiguousarray(px, dtype=np.uint8), "P")
        img.putpalette(palette)
        frames_p.append(img)
    buf = io.BytesIO()
    comment = json.dumps({**_legend(info, m), "frames": [picks[0], picks[-1], len(picks)]}).encode()[:250]
    frames_p[0].save(buf, format="GIF", save_all=True, append_images=frames_p[1:], duration=ms, loop=0, optimize=False, comment=comment)
    return _file(buf.getvalue(), "image/gif", filename)
