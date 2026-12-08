"""Dataset values that flow over ``Table`` edges, passed by reference.

A ``Table`` value is a *descriptor*: which dataset version (by content hash),
which columns are features and which is the label, how rows were split into
train / validation / test (seeded), and every preprocessing step with the
parameters it fitted on the training split. The rows themselves stay in the
blob store; any stage rebuilds them from the descriptor with ``frames``,
replaying the steps exactly. So a boundary carries a few kilobytes whatever the
dataset's size, the stage cache stores the descriptor, and the same graph
always sees the same rows.

Feature columns may be numbers, booleans, text (until One-hot encodes them) or
fixed-length lists (image pixels, array columns); ``matrix`` turns a split into
a float matrix, expanding lists into one column per element.
"""

from __future__ import annotations

import json
from collections.abc import Callable
from dataclasses import dataclass, field
from typing import Any

import numpy as np
import pyarrow as pa
import pyarrow.compute as pc

TABLE_TAG = "$table"
SPLITS = ("train", "val", "test")

#: ``load(table_sha256) -> pyarrow.Table``: the dataset version's rows (supplied by the runner).
TableLoader = Callable[[str], pa.Table]


class DataError(ValueError):
    pass


@dataclass
class TableData:
    """A dataset split bundle. ``desc`` is the whole value; ``_frames`` only caches its rows."""

    desc: dict[str, Any]
    _frames: dict[str, pa.Table] | None = field(default=None, repr=False, compare=False)

    @staticmethod
    def of(value: Any) -> TableData:
        """A Table input as it arrives: a TableData, or its descriptor (from the stage cache)."""
        if isinstance(value, TableData):
            return value
        if isinstance(value, dict) and value.get(TABLE_TAG):
            return TableData(value)
        raise DataError("expected a Table (a dataset split from a Dataset node), got " + type(value).__name__)

    def descriptor(self) -> dict[str, Any]:
        return self.desc

    @property
    def features(self) -> list[str]:
        return list(self.desc["features"])

    @property
    def label(self) -> str | None:
        return self.desc.get("label")

    @property
    def classes(self) -> list[Any] | None:
        return self.desc.get("classes")

    def frames(self, load: TableLoader | None) -> dict[str, pa.Table]:
        """The rows of each split, rebuilt from the descriptor when not cached."""
        if self._frames is None:
            if load is None:
                raise DataError("this run has no dataset store to read the Table from")
            from .library.preprocess import apply_step

            frames = base_frames(self.desc, load(self.desc["source"]["table_sha256"]))
            for step in self.desc.get("steps", []):
                frames = {k: apply_step(f, step, k) for k, f in frames.items()}
            self._frames = frames
        return self._frames

    def with_step(self, step: dict[str, Any], frames: dict[str, pa.Table], features: list[str]) -> TableData:
        desc = {**self.desc, "steps": [*self.desc.get("steps", []), step], "features": features, "counts": {k: f.num_rows for k, f in frames.items()}}
        return TableData(desc, frames)


# -- splitting --------------------------------------------------------------------------------------


def _take(n: int, ratio: float) -> int:
    return int(round(n * ratio))


def split_indices(n: int, labels: list[Any] | None, split: dict[str, Any]) -> dict[str, np.ndarray]:
    """Row indices of each split: a seeded permutation, per class when stratified. Deterministic."""
    train, val, test = (float(split.get(k, 0.0)) for k in SPLITS)
    if min(train, val, test) < 0 or abs(train + val + test - 1.0) > 1e-9 or train <= 0:
        raise DataError(f"split ratios must be ≥ 0, train > 0, and add up to 1 (got train {train}, val {val}, test {test})")
    rng = np.random.default_rng(int(split.get("seed", 0)))
    groups: list[np.ndarray]
    if split.get("stratify") and labels is not None:
        keys = np.array([json.dumps(v, sort_keys=True, default=str) for v in labels])
        groups = [np.flatnonzero(keys == k) for k in sorted(set(keys.tolist()))]
    else:
        groups = [np.arange(n)]
    out: dict[str, list[np.ndarray]] = {k: [] for k in SPLITS}
    for g in groups:
        perm = g[rng.permutation(len(g))]
        n_train = _take(len(g), train)
        n_val = _take(len(g), val) if test > 0 else len(g) - n_train
        out["train"].append(perm[:n_train])
        out["val"].append(perm[n_train : n_train + n_val])
        out["test"].append(perm[n_train + n_val :])
    return {k: np.sort(np.concatenate(v)) if v else np.array([], dtype=np.int64) for k, v in out.items()}


def base_frames(desc: dict[str, Any], table: pa.Table) -> dict[str, pa.Table]:
    """Select, drop unlabelled rows, subsample, split and shuffle: the Dataset node's output rows."""
    # The dataset's own columns; ``features`` names them after any steps (pc0, colour=red, …).
    features: list[str] = list(desc.get("base_features") or desc["features"])
    label: str | None = desc.get("label")
    missing = [c for c in [*features, *([label] if label else [])] if c not in table.column_names]
    if missing:
        raise DataError(f"column(s) {missing} are not in this dataset version (it has {table.column_names})")
    cols = [*features, *([label] if label and label not in features else [])]
    t = table.select(cols)
    if label:
        t = t.filter(pc.is_valid(t.column(label)))
    sub = desc.get("subsample")
    if sub:
        rng = np.random.default_rng(int(sub.get("seed", 0)))
        k = int(sub["rows"]) if "rows" in sub else _take(t.num_rows, float(sub["fraction"]))
        k = max(1, min(k, t.num_rows))
        t = t.take(pa.array(np.sort(rng.choice(t.num_rows, size=k, replace=False))))
    labels = t.column(label).to_pylist() if label else None
    idx = split_indices(t.num_rows, labels, desc["split"])
    frames = {k: t.take(pa.array(v)) for k, v in idx.items()}
    seed = desc.get("shuffle_seed")
    if seed is not None:
        rng = np.random.default_rng(int(seed))
        frames = {k: f.take(pa.array(rng.permutation(f.num_rows))) for k, f in frames.items()}
    return frames


# -- matrices -----------------------------------------------------------------------------------------


def is_list(t: pa.DataType) -> bool:
    return pa.types.is_list(t) or pa.types.is_large_list(t) or pa.types.is_fixed_size_list(t)


def is_numberish(t: pa.DataType) -> bool:
    return pa.types.is_integer(t) or pa.types.is_floating(t) or pa.types.is_boolean(t) or pa.types.is_decimal(t)


def column_matrix(col: pa.ChunkedArray, name: str) -> np.ndarray:
    """One feature column as an (n, k) float matrix (k = 1, or a list column's length)."""
    t = col.type
    if is_numberish(t):
        return col.to_numpy(zero_copy_only=False).astype(np.float64).reshape(-1, 1)
    if is_list(t):
        lengths = pc.list_value_length(col).to_numpy(zero_copy_only=False)
        if len(lengths) and lengths.min() != lengths.max():
            raise DataError(f"column {name!r} holds arrays of different lengths ({lengths.min()}–{lengths.max()}); they must all be the same length to be features")
        flat = pc.list_flatten(col).to_numpy(zero_copy_only=False).astype(np.float64)
        width = int(lengths[0]) if len(lengths) else 0
        return flat.reshape(len(col), width)
    raise DataError(f"column {name!r} is {t}; it can't be a numeric feature. Add a One-hot encoding node for text or categories, or leave it out of the features.")


def matrix(frame: pa.Table, features: list[str]) -> np.ndarray:
    if not features:
        raise DataError("no feature columns selected")
    return np.hstack([column_matrix(frame.column(c), c) for c in features]) if frame.num_rows else np.zeros((0, sum(width_of_type(frame.schema.field(c).type) or 0 for c in features)))


def width_of_type(t: pa.DataType) -> int | None:
    if is_numberish(t):
        return 1
    if pa.types.is_fixed_size_list(t):
        return int(t.list_size)
    return None


def expanded_names(frame: pa.Table, features: list[str]) -> list[str]:
    out: list[str] = []
    for c in features:
        col = frame.column(c)
        if is_list(col.type):
            w = column_matrix(col.slice(0, 1), c).shape[1] if frame.num_rows else (width_of_type(col.type) or 0)
            out += [f"{c}_{i}" for i in range(w)]
        else:
            out.append(c)
    return out


def labels(frame: pa.Table, label: str | None) -> list[Any]:
    if not label:
        raise DataError("this dataset has no label column; pick one on the Dataset node")
    return frame.column(label).to_pylist()


def encode_labels(values: list[Any], classes: list[Any]) -> np.ndarray:
    index = {json.dumps(c, sort_keys=True, default=str): i for i, c in enumerate(classes)}
    try:
        return np.array([index[json.dumps(v, sort_keys=True, default=str)] for v in values], dtype=np.int64)
    except KeyError as exc:
        raise DataError(f"label {exc.args[0]} is not one of the dataset's classes {classes}") from exc


def feature_stats(m: np.ndarray, names: list[str], limit: int = 64) -> dict[str, Any]:
    """Per-feature summary of a matrix (the first ``limit`` features listed)."""
    cols = []
    for j, name in enumerate(names[:limit]):
        v = m[:, j]
        v = v[np.isfinite(v)]
        cols.append({"name": name, "mean": float(v.mean()) if v.size else None, "std": float(v.std(ddof=1)) if v.size > 1 else None, "min": float(v.min()) if v.size else None, "max": float(v.max()) if v.size else None, "missing": int(m.shape[0] - v.size)})
    return {"rows": int(m.shape[0]), "features": len(names), "columns": cols, "listed": min(limit, len(names))}
