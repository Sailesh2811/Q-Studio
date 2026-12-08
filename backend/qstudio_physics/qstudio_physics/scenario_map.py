"""The block map: a scenario's geometry as rows of characters (PLAN.md §15, "Serialisation").

The scenario builder writes its blocks as a **map**, so a ``.qgraph.yaml`` diff shows the cells
that changed, one row per line:

.. code-block:: yaml

    map:
      legend:
        "#": {type: solid}
        I: {type: inlet, velocity: {value: 0.01, unit: m/s}, direction: +x, profile: parabolic}
        O: {type: outlet}
      rows:
      - '##########'
      - I........O
      - I...##...O
      - I........O
      - '##########'

* ``rows[0]`` is the **top** row (j = ny − 1) and ``rows[-1]`` the bottom one (j = 0), so the text
  looks like the picture; character ``i`` of a row is column ``i``.
* ``.`` is fluid. Every other character is a key of ``legend``, and all the cells with that
  character form **one block**: the legend entry is the block without ``cells``/``rect``.
* A legend key is one printable character other than ``.`` and white space; every key must be used
  by at least one cell, and every character used must be in the legend (nothing is implicit).

**3D (Phase 2.1).** With ``grid.nz > 1`` every block is a footprint extruded over its layers ``z: [k0, k1]``
(default: all layers), and a legend entry may carry ``z`` like any block. One character per (i, j) cell cannot
hold two blocks stacked in z (e.g. the front and back walls over the side walls), so such blocks stay in
``blocks`` (``rect`` + ``z``) beside the map: ``to_map`` puts a block in the map when its footprint is free and
keeps it in ``blocks`` otherwise. Each block is still one line (a legend entry or a ``blocks`` item), so a change
is a one-line diff (decision recorded in PLAN.md, "3D as built").

``expand`` turns a map into ordinary blocks (``cells: [[i, j], …]``), which the parser then checks
exactly like hand-written blocks; ``to_map`` writes blocks (``rect`` or ``cells``) as a map. A
record may hold ``map`` and ``blocks`` together: the map's blocks come first.
"""

from __future__ import annotations

from typing import Any, Final

import numpy as np

from .errors import ScenarioError

FLUID: Final = "."
#: Preferred legend characters per block type (the first free one is used), then a shared fallback.
PREFERRED: Final[dict[str, str]] = {
    "solid": "#",
    "inlet": "IJKL",
    "outlet": "OPQ",
    "moving_wall": "MN",
    "heater": "HGF",
    "cooler": "CDB",
    "emitter": "EXY",
}
FALLBACK: Final = "123456789abcdefghijklmnopqrstuvwxyzAZRSTUVW@%&*+=?!$"


def _check_key(key: Any, path: str) -> str:
    if not isinstance(key, str) or len(key) != 1 or key == FLUID or key.isspace() or not key.isprintable():
        raise ScenarioError(path, f"legend keys are single printable characters other than '.' and space, got {key!r}")
    return key


def expand(record: dict[str, Any], *, as_arrays: bool = False) -> list[tuple[str, dict[str, Any]]]:
    """``(path, block)`` for every block of the record: the map's (cells listed), then ``blocks``.

    ``as_arrays``: a map block's ``cells`` is an ``(n, 2)`` integer array instead of a list of ``[i, j]`` (the
    parser's form: a 1024 × 1024 map then costs arrays, not a million small lists; M9 security review)."""
    out: list[tuple[str, dict[str, Any]]] = []
    raw_map = record.get("map")
    if raw_map is not None:
        out += _expand_map(raw_map, record.get("grid") or {}, as_arrays)
    blocks = record.get("blocks", [])
    if isinstance(blocks, list):
        out += [(f"scenario.blocks[{n}]", b) for n, b in enumerate(blocks)]
    else:
        out.append(("scenario.blocks", blocks))
    return out


def _expand_map(raw: Any, grid: dict[str, Any], as_arrays: bool = False) -> list[tuple[str, dict[str, Any]]]:
    if not isinstance(raw, dict) or set(raw) - {"legend", "rows"} or "rows" not in raw:
        raise ScenarioError("scenario.map", "expected {legend: {char: block}, rows: [text, …]}")
    legend = raw.get("legend") or {}
    rows = raw["rows"]
    if not isinstance(legend, dict):
        raise ScenarioError("scenario.map.legend", "expected a mapping of one character to a block")
    nx, ny = grid.get("nx"), grid.get("ny")
    if not isinstance(nx, int) or not isinstance(ny, int) or isinstance(nx, bool) or isinstance(ny, bool):
        raise ScenarioError("scenario.grid", "a map needs grid.nx and grid.ny")
    if not isinstance(rows, list) or len(rows) != ny or not all(isinstance(r, str) for r in rows):
        raise ScenarioError("scenario.map.rows", f"expected {ny} rows of text (grid.ny), top row first, got {len(rows) if isinstance(rows, list) else type(rows).__name__}")
    keys = [_check_key(k, f"scenario.map.legend[{k!r}]") for k in legend]
    for r, text in enumerate(rows):
        if len(text) != nx:
            raise ScenarioError(f"scenario.map.rows[{r}]", f"row {r} (j = {ny - 1 - r}) has {len(text)} characters; grid.nx is {nx}")
    # One code point per cell, row j = 0 first (the rows run top to bottom): whole-array work, no per-cell objects.
    codes = np.frombuffer("".join(reversed(rows)).encode("utf-32-le"), dtype="<u4").reshape(ny, nx) if nx and ny else np.zeros((ny, nx), dtype="<u4")
    known = np.array([ord(FLUID), *(ord(k) for k in keys)], dtype="<u4")
    stray = ~np.isin(codes, known)
    if stray.any():
        # The first one in reading order (top row first, left to right), as the message has always named it.
        hits = np.argwhere(stray[::-1])
        r, i = (int(v) for v in hits[0])
        j = ny - 1 - r
        raise ScenarioError(f"scenario.map.rows[{r}]", f"character {chr(int(codes[j, i]))!r} at column {i} (j = {j}) is not in the legend", "add it to map.legend, or use '.' for fluid")
    out = []
    for k in keys:
        spec = legend[k]
        path = f"scenario.map.legend[{k!r}]"
        if not isinstance(spec, dict):
            raise ScenarioError(path, "expected a block without cells, e.g. {type: solid}")
        if "cells" in spec or "rect" in spec:
            raise ScenarioError(path, "a legend entry takes its cells from the rows; remove 'cells'/'rect'")
        jj, ii = np.nonzero(codes == ord(k))  # sorted by j, then i
        if not len(ii):
            raise ScenarioError(path, f"no cell uses {k!r}", "remove the legend entry or place it in the rows")
        cells = np.stack([ii, jj], axis=1).astype(np.intp)
        out.append((path, {**spec, "cells": cells if as_arrays else cells.tolist()}))
    return out


def _block_cells(block: Any, nx: int, ny: int, path: str) -> list[tuple[int, int]]:
    try:
        if "rect" in block:
            i0, j0, i1, j1 = (int(v) for v in block["rect"])
            return [(i, j) for j in range(j0, j1 + 1) for i in range(i0, i1 + 1)]
        if "cells" in block:
            return [(int(c[0]), int(c[1])) for c in block["cells"]]
    except (TypeError, ValueError, IndexError) as exc:
        raise ScenarioError(path, f"cells or rect are malformed ({exc})") from None
    raise ScenarioError(path, "give exactly one of 'cells' or 'rect'")


def to_map(record: dict[str, Any]) -> dict[str, Any]:
    """The record with its blocks written as a map (see the module docstring).

    Blocks keep their identity (one legend key each), except solid blocks, which have no properties
    and are merged into one key. Raises ``ScenarioError`` on overlapping or off-grid cells."""
    grid = record.get("grid") or {}
    nx, ny = int(grid["nx"]), int(grid["ny"])
    three_d = int(grid.get("nz", 1) or 1) > 1
    rows = [[FLUID] * nx for _ in range(ny)]
    legend: dict[str, dict[str, Any]] = {}
    used: set[str] = set()
    solid_key: str | None = None
    extra: list[dict[str, Any]] = []
    for path, block in expand(record, as_arrays=True):
        if not isinstance(block, dict):
            raise ScenarioError(path, "expected an object")
        if three_d:
            cells = _block_cells(block, nx, ny, path)
            if any(0 <= i < nx and 0 <= j < ny and rows[ny - 1 - j][i] != FLUID for i, j in cells):
                kept = {k: v for k, v in block.items() if k != "cells"}
                if "cells" in block:
                    kept["cells"] = [[int(c[0]), int(c[1])] for c in block["cells"]]
                extra.append(kept)  # stacked in z over a mapped block: stays a plain block
                continue
        spec = {k: v for k, v in block.items() if k not in ("cells", "rect")}
        if spec.get("type") == "solid" and set(spec) == {"type"} and solid_key is not None:
            key = solid_key
        else:
            key = _free_key(str(spec.get("type")), used)
            used.add(key)
            legend[key] = spec
            if spec.get("type") == "solid" and set(spec) == {"type"}:
                solid_key = key
        for i, j in _block_cells(block, nx, ny, path):
            if not (0 <= i < nx and 0 <= j < ny):
                raise ScenarioError(path, f"cell ({i}, {j}) lies outside the {nx} x {ny} grid")
            row = rows[ny - 1 - j]
            if row[i] != FLUID:
                raise ScenarioError(path, f"cell ({i}, {j}) is already taken by {row[i]!r}", "every cell belongs to one block")
            row[i] = key
    out = {k: v for k, v in record.items() if k not in ("blocks", "map")}
    out["map"] = {"legend": legend, "rows": ["".join(r) for r in rows]}
    if extra:
        out["blocks"] = extra
    return out


def _free_key(btype: str, used: set[str]) -> str:
    for ch in PREFERRED.get(btype, "") + FALLBACK:
        if ch not in used:
            return ch
    raise ScenarioError("scenario.blocks", "too many distinct blocks for a map legend", "merge blocks with the same settings")


def to_blocks(record: dict[str, Any]) -> dict[str, Any]:
    """The record with a map written out as plain blocks (``cells`` lists)."""
    if "map" not in record:
        return dict(record)
    out = {k: v for k, v in record.items() if k not in ("blocks", "map")}
    out["blocks"] = [b for _, b in expand(record)]
    return out
