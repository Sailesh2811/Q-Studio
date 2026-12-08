"""Frames and fields of a run, written as Arrow IPC files with zstd buffer compression (PLAN.md §12).

A run records a **frame** (every field on the whole grid) at step 0, every ``every`` steps and at
its last step. ``FrameRecorder.capture`` appends each frame as float32 to a temporary, uncompressed
Arrow IPC file on local disk (so memory stays at one frame) and tracks each field's range over the
fluid cells; ``finish`` then writes the stored files:

* **display** (``uint8``): every frame, quantised with one ``scale``/``offset`` per field for the
  whole run (``value ≈ offset + q · scale``, error at most ``scale/2``), so the viewer never
  rescales between frames. The range is the field's min/max over the fluid cells of all frames;
  solid cells are clipped into it.
* **raw** (``float32``): every ``raw_every``-th frame and the last one, for analysis and exports.
* **final** (``float64``): the final state, plus the ``solid`` mask (``uint8``).

Each file holds one record batch per frame (the "chunk"), with one column per field and
``nx · ny`` rows in row-major order ``[y][x]`` (x varies fastest; node (i, j) sits at
``(i δx, j δx)``). The IPC footer gives random access to any frame. Each batch carries its frame
``index`` and ``step`` as custom metadata.

The **manifest** (``frames.json``, ``MANIFEST_KIND``) records the grid, the fields with their units
and display scale/offset, the dtypes, every frame's step and physical time, Δt (lattice and
physical), which frames are raw, the steady-state frame, the solver version, the scenario SHA-256
and the files' SHA-256 (content addresses in the artifact store). The node output that crosses a
stage boundary is a small **field reference** (``FIELD_REF_KIND``) naming the manifest and files.

Nothing here is random and no wall-clock time is written, so the same run writes the same bytes
(the stage cache and "Re-run exactly" rely on it).
"""

from __future__ import annotations

import hashlib
import json
import math
import os
import tempfile
from collections.abc import Callable, Mapping
from dataclasses import dataclass, field
from typing import Any, Final, Protocol

import numpy as np
from numpy.typing import NDArray

MANIFEST_KIND: Final = "qstudio.frames-manifest/v1"
FIELD_REF_KIND: Final = "qstudio.field-ref/v1"
ARROW_MEDIA: Final = "application/vnd.apache.arrow.file"
JSON_MEDIA: Final = "application/json"
LAYOUT: Final = "one record batch per frame; one column per field; nx*ny rows in row-major order [y][x] (x varies fastest)"
#: 3D runs (nz > 1, Phase 2.1): the same files with every node of the volume per batch.
LAYOUT_3D: Final = "one record batch per frame; one column per field; nx*ny*nz rows in row-major order [z][y][x] (x varies fastest, then y, then z)"
#: Display quantisation: 8 bits per value.
LEVELS: Final = 255


class FieldStore(Protocol):
    """Where stored files go: content-addressed bytes (the artifact store's blobs in the API)."""

    def put(self, data: bytes, media_type: str) -> str:
        """Store ``data``; return its SHA-256 (hex)."""
        ...

    def get(self, sha256: str) -> bytes: ...

    def exists(self, sha256: str) -> bool: ...


class MemoryFieldStore:
    """A process-local store for runs without an artifact store (the SDK, tests): one run's lifetime."""

    def __init__(self) -> None:
        self._data: dict[str, bytes] = {}

    def put(self, data: bytes, media_type: str) -> str:
        sha = hashlib.sha256(data).hexdigest()
        self._data[sha] = bytes(data)
        return sha

    def get(self, sha256: str) -> bytes:
        try:
            return self._data[sha256]
        except KeyError:
            raise KeyError(f"no stored file {sha256[:12]}") from None

    def exists(self, sha256: str) -> bool:
        return sha256 in self._data


@dataclass(frozen=True)
class FrameSettings:
    """``target``: the most frames kept (0 = none: final fields only); ``every``: the starting
    interval in steps; ``raw_every``: every ``raw_every``-th kept frame (and the last) is also
    stored as float32.

    A run's length is not known in advance (it stops at steady state), so the interval adapts:
    when ``target`` frames are kept, every other one is dropped and the interval doubles (step 0
    stays). The kept frames are therefore evenly spaced, at most ``target`` plus the last step.
    """

    target: int
    every: int
    raw_every: int
@dataclass(frozen=True)
class FieldInfo:
    name: str
    unit: str | None
    description: str


def quantise(values: NDArray[np.floating[Any]], scale: float, offset: float) -> NDArray[np.uint8]:
    """``q = round((v − offset)/scale)`` clipped to 0…255 (non-finite values become 0)."""
    v = np.nan_to_num(np.asarray(values, dtype=np.float64), nan=offset, posinf=offset, neginf=offset)
    if scale <= 0.0:
        return np.zeros(v.shape, dtype=np.uint8)
    q = np.rint((v - offset) / scale)
    return np.clip(q, 0, LEVELS).astype(np.uint8)


def dequantise(q: NDArray[np.uint8], scale: float, offset: float) -> NDArray[np.float64]:
    out: NDArray[np.float64] = offset + q.astype(np.float64) * scale
    return out


def display_scale(lo: float, hi: float) -> tuple[float, float]:
    """(scale, offset) mapping ``[lo, hi]`` onto 0…255; a constant field gets scale 0."""
    if not (math.isfinite(lo) and math.isfinite(hi)):
        return 0.0, 0.0
    return (hi - lo) / LEVELS if hi > lo else 0.0, lo


def _sha(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def _schema_meta(kind: str, nx: int, ny: int, nz: int = 1) -> dict[bytes, bytes]:
    if nz > 1:
        return {b"qstudio": json.dumps({"file": kind, "nx": nx, "ny": ny, "nz": nz, "layout": LAYOUT_3D}, sort_keys=True).encode()}
    return {b"qstudio": json.dumps({"file": kind, "nx": nx, "ny": ny, "layout": LAYOUT}, sort_keys=True).encode()}


class FrameRecorder:
    """Collects frames during a run and writes the stored files at the end (see the module docstring)."""

    def __init__(
        self,
        *,
        nx: int,
        ny: int,
        fields: list[FieldInfo],
        settings: FrameSettings,
        dt_physical: float | None,
        fluid: NDArray[np.bool_],
        on_frame: Callable[[int, int, float | None], None] | None = None,
        nz: int = 1,
    ) -> None:
        if settings.target < 0 or settings.every < 1 or settings.raw_every < 1:
            raise ValueError("frames: target >= 0, every >= 1 and raw_every >= 1")
        self.nx, self.ny, self.nz = nx, ny, nz
        #: The array shape of one field: (ny, nx) in 2D, (nz, ny, nx) in 3D.
        self.shape: tuple[int, ...] = (nz, ny, nx) if nz > 1 else (ny, nx)
        self.fields = list(fields)
        self.settings = settings
        self.every = settings.every
        self.dt_physical = dt_physical
        self.fluid = np.asarray(fluid, dtype=bool).reshape(self.shape)
        self.on_frame = on_frame
        #: Kept frames in step order: (step, file, per-field (min, max) over the fluid cells, all values finite).
        self.kept: list[tuple[int, str, dict[str, tuple[float, float]], bool]] = []
        self.captured = 0
        self._dir = tempfile.TemporaryDirectory(prefix="qstudio-frames-")

    @property
    def count(self) -> int:
        return len(self.kept)

    @property
    def steps(self) -> list[int]:
        return [k[0] for k in self.kept]

    def wants(self, step: int) -> bool:
        return self.settings.target > 0 and step % self.every == 0 and (not self.kept or self.kept[-1][0] != step)

    def _decimate(self) -> None:
        """Keep every other frame (those on the doubled interval) and double the interval."""
        self.every *= 2
        keep = []
        for k in self.kept:
            if k[0] % self.every == 0:
                keep.append(k)
            else:
                os.unlink(k[1])
        self.kept = keep

    def capture(self, step: int, values: Mapping[str, NDArray[np.floating[Any]]], *, last: bool = False) -> None:
        """Keep one frame (each field ``(ny, nx)``, or ``(nz, ny, nx)`` in 3D, float64, physical units) as float32 on local disk.

        ``last``: the run's last step, always kept (it may be off the interval, and may exceed
        ``target`` by one)."""
        if self.settings.target <= 0 or (self.kept and step <= self.kept[-1][0]):
            return
        frame = np.empty((len(self.fields), *self.shape), dtype=np.float32)
        ranges: dict[str, tuple[float, float]] = {}
        for k, f in enumerate(self.fields):
            arr = np.asarray(values[f.name], dtype=np.float64).reshape(self.shape)
            sel = arr[self.fluid & np.isfinite(arr)]
            ranges[f.name] = (float(sel.min()), float(sel.max())) if sel.size else (math.inf, -math.inf)
            frame[k] = arr
        path = os.path.join(self._dir.name, f"{self.captured:08d}.npy")
        np.save(path, frame, allow_pickle=False)
        self.captured += 1
        self.kept.append((int(step), path, ranges, bool(np.isfinite(frame).all())))
        if len(self.kept) > self.settings.target and not last:
            self._decimate()
        if self.on_frame is not None:
            t = step * self.dt_physical if self.dt_physical is not None else None
            self.on_frame(len(self.kept), int(step), t)

    def capture_last(self, step: int, values: Mapping[str, NDArray[np.floating[Any]]]) -> None:
        if self.settings.target > 0 and not (self.kept and self.kept[-1][0] == step):
            self.capture(step, values, last=True)

    def close(self) -> None:
        """Drop the temporary files (also after a failure)."""
        self._dir.cleanup()

    def finish_diverged(self, *, solid: NDArray[np.bool_], meta: dict[str, Any], diverged: dict[str, Any]) -> StoredFrames | None:
        """The files of a run that stopped on NaN/Inf (PLAN.md §7): the frames written before the stop.

        Frames holding a non-finite value are dropped (NaN can appear between two checks). The **final**
        file holds the last kept frame (its float32 values, widened), since the solver's own state is not
        finite. The manifest says ``diverged`` (step, field, cell, message) and where the final values came
        from. None when no finite frame was kept (``frames: 0``, or a blow-up before the first frame)."""
        for k in self.kept:
            if not k[3]:
                os.unlink(k[1])
        self.kept = [k for k in self.kept if k[3]]
        if not self.kept:
            self.close()
            return None
        step, path, _, _ = self.kept[-1]
        frame = np.load(path, allow_pickle=False)
        final = {f.name: frame[k].astype(np.float64) for k, f in enumerate(self.fields)}
        stored = self.finish(final=final, final_step=step, solid=solid, meta=meta, converged=False)
        m = stored.manifest
        m["diverged"] = {**diverged, "last_frame_step": int(step)}
        m["files"]["final"]["source"] = "the last frame kept before the run diverged (float32 values widened to float64): the solver's state at the stop was not finite"
        return stored

    def finish(
        self,
        *,
        final: Mapping[str, NDArray[np.floating[Any]]],
        final_step: int,
        solid: NDArray[np.bool_],
        meta: dict[str, Any],
        converged: bool,
    ) -> StoredFrames:
        """Write the display, raw and final files and the manifest. ``meta``: grid ``dx`` (m), solver,
        scenario SHA-256 and module, copied into the manifest."""
        import pyarrow as pa  # type: ignore[import-untyped]

        try:
            opts = pa.ipc.IpcWriteOptions(compression="zstd")
            lo = {f.name: min((k[2][f.name][0] for k in self.kept), default=math.inf) for f in self.fields}
            hi = {f.name: max((k[2][f.name][1] for k in self.kept), default=-math.inf) for f in self.fields}
            scales = {f.name: display_scale(lo[f.name], hi[f.name]) for f in self.fields}
            n = len(self.kept)
            raw_idx = sorted({i for i in range(n) if i % self.settings.raw_every == 0} | ({n - 1} if n else set()))
            display = raw = None
            if n:
                d_schema = pa.schema([(f.name, pa.uint8()) for f in self.fields], metadata=_schema_meta("display", self.nx, self.ny, self.nz))
                r_schema = pa.schema([(f.name, pa.float32()) for f in self.fields], metadata=_schema_meta("raw", self.nx, self.ny, self.nz))
                d_sink, r_sink = pa.BufferOutputStream(), pa.BufferOutputStream()
                raw_set = set(raw_idx)
                with pa.ipc.new_file(d_sink, d_schema, options=opts) as d_w, pa.ipc.new_file(r_sink, r_schema, options=opts) as r_w:
                    for i, (step, path, _, _) in enumerate(self.kept):
                        frame = np.load(path, allow_pickle=False)
                        md = {"index": str(i), "step": str(step)}
                        cols = [pa.array(quantise(frame[k].ravel(), *scales[f.name])) for k, f in enumerate(self.fields)]
                        d_w.write_batch(pa.record_batch(cols, schema=d_schema), custom_metadata=md)
                        if i in raw_set:
                            r_w.write_batch(pa.record_batch([pa.array(frame[k].ravel()) for k in range(len(self.fields))], schema=r_schema), custom_metadata=md)
                display, raw = d_sink.getvalue().to_pybytes(), r_sink.getvalue().to_pybytes()
            f_schema = pa.schema([*((f.name, pa.float64()) for f in self.fields), ("solid", pa.uint8())], metadata=_schema_meta("final", self.nx, self.ny, self.nz))
            f_cols = [pa.array(np.asarray(final[f.name], dtype=np.float64).reshape(self.shape).ravel()) for f in self.fields]
            f_cols.append(pa.array(np.asarray(solid, dtype=bool).reshape(self.shape).ravel().astype(np.uint8)))
            f_sink = pa.BufferOutputStream()
            with pa.ipc.new_file(f_sink, f_schema, options=opts) as f_w:
                f_w.write_batch(pa.record_batch(f_cols, schema=f_schema), custom_metadata={"index": "final", "step": str(final_step)})
            final_bytes = f_sink.getvalue().to_pybytes()
        finally:
            steps = self.steps
            self.close()
        dt = self.dt_physical
        files: dict[str, Any] = {"final": {"sha256": _sha(final_bytes), "bytes": len(final_bytes), "media_type": ARROW_MEDIA, "dtype": "float64", "step": int(final_step)}}
        if display is not None and raw is not None:
            files["display"] = {"sha256": _sha(display), "bytes": len(display), "media_type": ARROW_MEDIA, "dtype": "uint8"}
            files["raw"] = {"sha256": _sha(raw), "bytes": len(raw), "media_type": ARROW_MEDIA, "dtype": "float32"}
        manifest = {
            "kind": MANIFEST_KIND,
            "format": {"container": "arrow-ipc-file", "compression": "zstd", "layout": LAYOUT if self.nz == 1 else LAYOUT_3D, "batch_metadata": ["index", "step"]},
            "module": meta.get("module"),
            "grid": {"nx": self.nx, "ny": self.ny, "nz": self.nz, "dx": {"value": meta["dx"], "unit": "m"}, "origin": {"x": 0.0, "y": 0.0, "unit": "m"} if self.nz == 1 else {"x": 0.0, "y": 0.0, "z": 0.0, "unit": "m"}},
            "fields": [
                {
                    "name": f.name,
                    "unit": f.unit,
                    "description": f.description,
                    "display": {"dtype": "uint8", "scale": scales[f.name][0], "offset": scales[f.name][1], "min": _finite(lo[f.name]), "max": _finite(hi[f.name]), "range": "fixed for the run: min to max over the fluid cells of every stored frame; solid cells are clipped"},
                }
                for f in self.fields
            ],
            "frames": {
                "count": n,
                "target": self.settings.target,
                "every_steps": self.every,
                "steps": steps,
                "t_physical": [s * dt for s in steps] if dt is not None else None,
                "raw_every": self.settings.raw_every,
                "raw_indices": raw_idx,
                "steady_index": (n - 1) if converged and n else None,
                "note": "evenly spaced every every_steps steps from step 0 (the interval doubles whenever target frames are kept), plus the last step",
            },
            "time": {"dt_lattice": 1, "dt_physical": {"value": dt, "unit": "s"} if dt is not None else None, "final_step": int(final_step), "final_t_physical": final_step * dt if dt is not None else None},
            "files": files,
            "solver": meta.get("solver"),
            "scenario_sha256": meta.get("scenario_sha256"),
            # The solvers are deterministic arithmetic: no seed enters a physics run (PLAN.md §9).
            "seed": None,
        }
        return StoredFrames(manifest=manifest, display=display, raw=raw, final=final_bytes)


def _finite(x: float) -> float | None:
    return x if math.isfinite(x) else None


@dataclass
class StoredFrames:
    manifest: dict[str, Any]
    display: bytes | None
    raw: bytes | None
    final: bytes
    shas: dict[str, str] = field(default_factory=dict)

    def manifest_bytes(self) -> bytes:
        return json.dumps(self.manifest, sort_keys=True, separators=(",", ":")).encode()

    def store(self, store: FieldStore) -> dict[str, Any]:
        """Put every file and the manifest into ``store``; return the field reference.

        A store with ``reserve(total_bytes)`` (the API's, which enforces the storage limit) is asked for the
        whole size first, so a refusal leaves nothing half-written."""
        reserve = getattr(store, "reserve", None)
        if reserve is not None:
            files = [d for d in (self.display, self.raw, self.final, self.manifest_bytes()) if d is not None]
            reserve(sum(len(d) for d in files if not store.exists(_sha(d))))
        for name, data in (("display", self.display), ("raw", self.raw), ("final", self.final)):
            if data is not None:
                sha = store.put(data, ARROW_MEDIA)
                if sha != self.manifest["files"][name]["sha256"]:
                    raise RuntimeError(f"the store returned a different SHA-256 for the {name} file")
        mbytes = self.manifest_bytes()
        msha = store.put(mbytes, JSON_MEDIA)
        m = self.manifest
        return {
            "kind": FIELD_REF_KIND,
            "stored": True,
            "manifest_sha256": msha,
            "manifest_bytes": len(mbytes),
            "files": {k: {"sha256": v["sha256"], "bytes": v["bytes"], "dtype": v["dtype"]} for k, v in m["files"].items()},
            "grid": m["grid"],
            "fields": [f["name"] for f in m["fields"]],
            "units": {f["name"]: f["unit"] for f in m["fields"]},
            "dtype": "float64",
            "frames": m["frames"]["count"],
            "module": m["module"],
            "solver": m["solver"],
            "scenario_sha256": m["scenario_sha256"],
            **({"diverged": m["diverged"]} if m.get("diverged") else {}),
        }


def unstored_ref(reason: str) -> dict[str, Any]:
    """The field reference of a run whose fields were not stored, saying why."""
    return {"kind": FIELD_REF_KIND, "stored": False, "reason": reason}


def is_field_ref(value: Any) -> bool:
    return isinstance(value, dict) and value.get("kind") == FIELD_REF_KIND


# -- reading -----------------------------------------------------------------------------------


def read_manifest(store: FieldStore, ref: Mapping[str, Any]) -> dict[str, Any]:
    if not is_field_ref(ref):
        raise ValueError("expected a field reference (qstudio.field-ref/v1)")
    if not ref.get("stored"):
        raise ValueError(f"these fields were not stored: {ref.get('reason') or 'no reason given'}")
    out: dict[str, Any] = json.loads(store.get(str(ref["manifest_sha256"])))
    if out.get("kind") != MANIFEST_KIND:
        raise ValueError("the referenced file is not a frames manifest")
    return out


def _reader(data: bytes) -> Any:
    import pyarrow as pa

    return pa.ipc.open_file(pa.BufferReader(data))


def batch_count(data: bytes) -> int:
    return int(_reader(data).num_record_batches)


def read_batch(data: bytes, position: int, names: list[str] | None = None) -> tuple[dict[str, NDArray[Any]], dict[str, str]]:
    """Columns of record batch ``position`` (flat arrays) and its custom metadata."""
    got = _reader(data).get_batch_with_custom_metadata(position)
    batch, md = got.batch, got.custom_metadata
    cols = {name: batch.column(name).to_numpy(zero_copy_only=False) for name in (names or batch.schema.names)}
    meta = {k.decode(): v.decode() for k, v in (md or {}).items()}
    return cols, meta


def grid_shape(manifest: Mapping[str, Any]) -> tuple[int, ...]:
    """A field's array shape in a manifest's files: ``(ny, nx)``, or ``(nz, ny, nx)`` for a 3D run."""
    g = manifest["grid"]
    nz = int(g.get("nz", 1))
    return (nz, int(g["ny"]), int(g["nx"])) if nz > 1 else (int(g["ny"]), int(g["nx"]))


def take_slice(values: NDArray[Any], shape: tuple[int, ...], axis: str, index: int) -> NDArray[Any]:
    """One axis-aligned plane of a 3D field stored flat ``[z][y][x]``, as a flat 2D array with its first coordinate
    fastest: ``z`` → (x, y) plane at layer ``index`` (rows y, columns x); ``y`` → (x, z) (rows z, columns x);
    ``x`` → (y, z) (rows z, columns y). Returns the plane flattened row-major (``width`` fastest)."""
    vol = np.asarray(values).reshape(shape)
    if axis == "z":
        plane = vol[index]
    elif axis == "y":
        plane = vol[:, index, :]
    elif axis == "x":
        plane = vol[:, :, index]
    else:
        raise ValueError("axis: x, y or z")
    return np.ascontiguousarray(plane).ravel()


def slice_dims(manifest: Mapping[str, Any], axis: str) -> tuple[int, int, int]:
    """(width, height, layers) of the planes normal to ``axis`` (layers = how many there are)."""
    g = manifest["grid"]
    nx, ny, nz = int(g["nx"]), int(g["ny"]), int(g.get("nz", 1))
    return {"z": (nx, ny, nz), "y": (nx, nz, ny), "x": (ny, nz, nx)}[axis]


def read_final(store: FieldStore, manifest: Mapping[str, Any]) -> dict[str, NDArray[Any]]:
    """The final fields as ``(ny, nx)`` float64 arrays (``(nz, ny, nx)`` in 3D), and ``solid`` as bool."""
    shape = grid_shape(manifest)
    cols, _ = read_batch(store.get(manifest["files"]["final"]["sha256"]), 0)
    out = {k: v.reshape(shape) for k, v in cols.items()}
    out["solid"] = out["solid"].astype(bool)
    return out
