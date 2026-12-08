"""Exports of stored fields and frames (PLAN.md §13): npz, CSV, VTK ImageData, and the CPU colormap render.

Pure NumPy; the API encodes the rendered pixels as PNG or GIF (Pillow) and serves the files.

* **npz** — named float arrays (``numpy.savez_compressed``, no pickled objects) plus the frames
  manifest as a JSON string in ``manifest``.
* **CSV** — one field of one frame: a header row ``x [m],y [m],<field> [<unit>],solid``, then one row
  per node in the stored order (x varies fastest).
* **VTK ImageData** (``.vti``, XML) — written by hand from the documented skeleton [R6]:
  ``VTKFile type="ImageData"``, ``ImageData WholeExtent Origin Spacing``, ``Piece Extent``,
  ``PointData`` with one ``DataArray`` per field (``type``, ``Name``, ``NumberOfComponents``,
  ``format="ascii"``), data ordered with x increasing fastest, then y, then z [R6]. Node (i, j) sits
  at ``(i δx, j δx, 0)``, so ``Origin = 0 0 0`` and ``Spacing = δx δx δx``.
* **Colormap render** (chosen, deliberately simple; M5 builds the real renderer): a display frame's
  8-bit values through a 256-entry lookup table, ``gray`` (black to white) or ``bwr`` (blue, white,
  red; linear in each half), each value one ``scale × scale`` block, rows flipped so +y points up.
  The colours encode the stored display range (``offset`` to ``offset + 255 · scale``), never a
  per-image rescale.
"""

from __future__ import annotations

import io
import json
from collections.abc import Mapping
from typing import Any, Final

import numpy as np
from numpy.typing import NDArray

COLORMAPS: Final = ("gray", "bwr")


def colormap_lut(name: str) -> NDArray[np.uint8]:
    """A (256, 3) RGB table for 8-bit display values."""
    if name not in COLORMAPS:
        raise ValueError(f"unknown colormap {name!r}; use one of {', '.join(COLORMAPS)}")
    q = np.arange(256, dtype=np.float64)
    if name == "gray":
        lut = np.stack([q, q, q], axis=1)
    else:
        # 0 -> blue (0, 0, 255), 127.5 -> white, 255 -> red (255, 0, 0); linear in each half.
        a = np.clip(q / 127.5, 0.0, 1.0)  # rising half: blue to white
        b = np.clip((q - 127.5) / 127.5, 0.0, 1.0)  # falling half: white to red
        r = np.where(q <= 127.5, 255.0 * a, 255.0)
        g = np.where(q <= 127.5, 255.0 * a, 255.0 * (1.0 - b))
        bl = np.where(q <= 127.5, 255.0, 255.0 * (1.0 - b))
        lut = np.stack([r, g, bl], axis=1)
    out: NDArray[np.uint8] = np.rint(lut).astype(np.uint8)
    return out


def upscale(values: NDArray[np.uint8], nx: int, ny: int, scale: int = 1) -> NDArray[np.uint8]:
    """A display frame's 8-bit values as an image ``(ny·scale, nx·scale)``: each node a block, +y up.
    The values are the colormap's palette indices."""
    if scale < 1:
        raise ValueError("scale must be >= 1")
    grid = np.asarray(values, dtype=np.uint8).reshape(ny, nx)[::-1]
    out: NDArray[np.uint8] = np.repeat(np.repeat(grid, scale, axis=0), scale, axis=1)
    return out


def render(values: NDArray[np.uint8], nx: int, ny: int, lut: NDArray[np.uint8], scale: int = 1) -> NDArray[np.uint8]:
    """RGB pixels ``(ny·scale, nx·scale, 3)`` of one display frame, +y up."""
    out: NDArray[np.uint8] = lut[upscale(values, nx, ny, scale)]
    return out


def npz_bytes(arrays: Mapping[str, NDArray[Any]], manifest: Mapping[str, Any]) -> bytes:
    """Arrays plus the manifest (as JSON text), compressed; readable with ``numpy.load(allow_pickle=False)``."""
    buf = io.BytesIO()
    payload = {k: np.asarray(v) for k, v in arrays.items()}
    if "manifest" in payload:
        raise ValueError("'manifest' is reserved for the frames manifest")
    payload["manifest"] = np.array(json.dumps(manifest, sort_keys=True))
    np.savez_compressed(buf, allow_pickle=False, **payload)
    return buf.getvalue()


def _coords(nx: int, ny: int, dx: float) -> tuple[NDArray[np.float64], NDArray[np.float64]]:
    x = np.tile(np.arange(nx, dtype=np.float64) * dx, ny)
    y = np.repeat(np.arange(ny, dtype=np.float64) * dx, nx)
    return x, y


def csv_text(name: str, unit: str | None, values: NDArray[np.floating[Any]], solid: NDArray[np.bool_], nx: int, ny: int, dx: float, nz: int = 1) -> str:
    """One field of one frame as CSV (x fastest), with units in the header row; a 3D run (``nz > 1``) adds a z column."""
    if nz > 1:
        return _csv_3d(name, unit, values, solid, nx, ny, nz, dx)
    v = np.asarray(values, dtype=np.float64).reshape(ny * nx)
    s = np.asarray(solid, dtype=bool).reshape(ny * nx)
    x, y = _coords(nx, ny, dx)
    out = io.StringIO()
    out.write(f"x [m],y [m],{name} [{unit or '1'}],solid\n")
    for xi, yi, vi, si in zip(x.tolist(), y.tolist(), v.tolist(), s.tolist(), strict=True):
        out.write(f"{xi!r},{yi!r},{vi!r},{int(si)}\n")
    return out.getvalue()


def _csv_3d(name: str, unit: str | None, values: NDArray[np.floating[Any]], solid: NDArray[np.bool_], nx: int, ny: int, nz: int, dx: float) -> str:
    n = nx * ny * nz
    v = np.asarray(values, dtype=np.float64).reshape(n)
    s = np.asarray(solid, dtype=bool).reshape(n)
    x = np.tile(np.arange(nx, dtype=np.float64) * dx, ny * nz)
    y = np.tile(np.repeat(np.arange(ny, dtype=np.float64) * dx, nx), nz)
    z = np.repeat(np.arange(nz, dtype=np.float64) * dx, nx * ny)
    out = io.StringIO()
    out.write(f"x [m],y [m],z [m],{name} [{unit or '1'}],solid\n")
    for xi, yi, zi, vi, si in zip(x.tolist(), y.tolist(), z.tolist(), v.tolist(), s.tolist(), strict=True):
        out.write(f"{xi!r},{yi!r},{zi!r},{vi!r},{int(si)}\n")
    return out.getvalue()


def _ascii(values: NDArray[Any], ints: bool = False) -> str:
    flat = np.asarray(values).ravel().tolist()
    return " ".join(str(int(v)) for v in flat) if ints else " ".join(repr(float(v)) for v in flat)


def vti_text(fields: Mapping[str, NDArray[np.floating[Any]]], solid: NDArray[np.bool_] | None, nx: int, ny: int, dx: float, *, units: Mapping[str, str | None] | None = None, nz: int = 1) -> str:
    """VTK XML ImageData (ascii, Float64 point data; ``solid`` as UInt8) [R6]; a 3D run writes the whole volume
    (``WholeExtent 0 nx−1 0 ny−1 0 nz−1``, x fastest, then y, then z [R6])."""
    if not fields:
        raise ValueError("vti: no fields to write")
    extent = f"0 {nx - 1} 0 {ny - 1} 0 {nz - 1}"
    shape = (nz, ny, nx) if nz > 1 else (ny, nx)
    first = next(iter(fields))
    lines = [
        '<?xml version="1.0"?>',
        '<VTKFile type="ImageData" version="0.1" byte_order="LittleEndian">',
        f'  <ImageData WholeExtent="{extent}" Origin="0 0 0" Spacing="{dx!r} {dx!r} {dx!r}">',
        f'    <Piece Extent="{extent}">',
        f'      <PointData Scalars="{first}">',
    ]
    for name, values in fields.items():
        arr = np.asarray(values, dtype=np.float64).reshape(shape)
        unit = (units or {}).get(name)
        label = f"{name} [{unit}]" if unit else name
        lines.append(f'        <DataArray type="Float64" Name="{_xml_attr(label)}" NumberOfComponents="1" format="ascii">')
        lines.append("          " + _ascii(arr))
        lines.append("        </DataArray>")
    if solid is not None:
        lines.append('        <DataArray type="UInt8" Name="solid" NumberOfComponents="1" format="ascii">')
        lines.append("          " + _ascii(np.asarray(solid, dtype=np.uint8).reshape(shape), ints=True))
        lines.append("        </DataArray>")
    lines += ["      </PointData>", "    </Piece>", "  </ImageData>", "</VTKFile>", ""]
    return "\n".join(lines)


def _xml_attr(text: str) -> str:
    return text.replace("&", "&amp;").replace('"', "&quot;").replace("<", "&lt;").replace(">", "&gt;")
