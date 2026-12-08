"""Dataset and preprocessing nodes (classical, over ``Table`` edges).

The Dataset node turns a pinned dataset version into a split bundle. Every
preprocessing node **fits on the training split only** and applies what it
fitted to all three splits, so nothing about validation or test rows leaks
into training. What a node fitted (means, ranges, PCA components, category
lists, fill values) is recorded as a step in the Table's descriptor, so any
later stage — or a deployed model — replays exactly the same transform.

Numeric steps work on the expanded feature matrix: list columns (pixels,
arrays) become one column per element (``pixels_0`` …) the first time a
numeric step touches them. Each node reports statistics of its features on
the training split before and after.
"""

from __future__ import annotations

import json
from typing import Any

import numpy as np
import pyarrow as pa
import pyarrow.compute as pc

from ..base import ClassicalContext, NodeImpl
from ..data import (
    SPLITS,
    TABLE_TAG,
    DataError,
    TableData,
    base_frames,
    expanded_names,
    feature_stats,
    is_list,
    is_numberish,
    matrix,
)

# -- schemas for the build-time fit check ---------------------------------------------------------
#
# A schema is {"features": [{"name", "kind": number|bool|text|array|other, "width", "distinct"}],
# "label": name | None, "rows": int}. ``width`` is the number of matrix columns the
# feature becomes (None while unknown, e.g. text before One-hot).


def column_schema(col: dict[str, Any]) -> dict[str, Any]:
    kind = col.get("kind", "other")
    width: int | None
    if kind in ("number", "boolean"):
        width = 1
    elif kind == "array":
        length = col.get("length") or {}
        width = int(length["min"]) if length and length.get("min") == length.get("max") else None
    else:
        width = None
    return {"name": col["name"], "kind": "bool" if kind == "boolean" else kind, "width": width, "distinct": col.get("distinct")}


def schema_width(schema: dict[str, Any]) -> tuple[int | None, list[str]]:
    """Total matrix width of a schema's features, and the features that keep it unknown."""
    unknown = [f["name"] for f in schema["features"] if f["width"] is None]
    if unknown:
        return None, unknown
    return sum(int(f["width"]) for f in schema["features"]), []


def _selected(schema_features: list[dict[str, Any]], columns: list[str] | None, numeric_only: bool = True) -> list[dict[str, Any]]:
    if columns:
        named = {f["name"]: f for f in schema_features}
        return [named[c] for c in columns if c in named]
    return [f for f in schema_features if not numeric_only or f["kind"] in ("number", "bool", "array")]


# -- runtime helpers ---------------------------------------------------------------------------------


def _numeric_columns(frame: pa.Table, features: list[str], columns: list[str] | None) -> list[str]:
    if columns:
        missing = [c for c in columns if c not in features]
        if missing:
            raise DataError(f"column(s) {missing} are not features of this Table (features: {features})")
        bad = [c for c in columns if not (is_numberish(frame.schema.field(c).type) or is_list(frame.schema.field(c).type))]
        if bad:
            raise DataError(f"column(s) {bad} are not numeric; One-hot encode them first, or leave them out")
        return list(columns)
    return [c for c in features if is_numberish(frame.schema.field(c).type) or is_list(frame.schema.field(c).type)]


def _replace(frame: pa.Table, features: list[str], columns: list[str], m: np.ndarray, names: list[str]) -> tuple[pa.Table, list[str]]:
    """Swap ``columns`` for float columns ``names`` (at the first one's place in the feature order)."""
    keep = [c for c in frame.column_names if c not in columns]
    out = frame.select(keep)
    for j, name in enumerate(names):
        out = out.append_column(name, pa.array(m[:, j], type=pa.float64()))
    first = next((i for i, c in enumerate(features) if c in columns), len(features))
    new_features = [c for c in features[:first] if c not in columns] + names + [c for c in features[first:] if c not in columns]
    return out, new_features


def apply_step(frame: pa.Table, step: dict[str, Any], split: str) -> pa.Table:
    """Apply one recorded step (with its fitted parameters) to one split's rows."""
    op = step["op"]
    features = step["features_in"]
    if op in ("standardize", "minmax_angle", "pca"):
        m = matrix(frame, step["columns"]) if frame.num_rows else np.zeros((0, len(step["names_in"])))
        if op == "standardize":
            out = (m - np.array(step["mean"])) / np.array(step["scale"])
        elif op == "minmax_angle":
            lo, hi = float(step["lo"]), float(step["hi"])
            span = np.array(step["max"]) - np.array(step["min"])
            span[span == 0] = 1.0
            out = lo + (m - np.array(step["min"])) / span * (hi - lo)
            out = np.clip(out, lo, hi)
        else:
            out = (m - np.array(step["mean"])) @ np.array(step["components"]).T
        return _replace(frame, features, step["columns"], out, step["names_out"])[0]
    if op == "select_features":
        label = step.get("label")
        # A predictor's input rows have no label column: keep it only when present.
        return frame.select([*step["keep"], *([label] if label and label not in step["keep"] and label in frame.column_names else [])])
    if op == "one_hot":
        out = frame
        for col, cats in step["categories"].items():
            values = [json.dumps(v, sort_keys=True, default=str) for v in out.column(col).to_pylist()]
            keys = [json.dumps(c, sort_keys=True, default=str) for c in cats]
            m = np.array([[1.0 if v == k else 0.0 for k in keys] for v in values]).reshape(len(values), len(keys))
            names = [f"{col}={c}" for c in cats]
            out, features = _replace(out, features, [col], m, names)
        return out
    if op == "impute":
        if step["strategy"] == "drop":
            mask = None
            for c in step["columns"]:
                valid = pc.is_valid(frame.column(c))
                if pa.types.is_floating(frame.schema.field(c).type):
                    valid = pc.and_(valid, pc.invert(pc.is_nan(frame.column(c))))
                mask = valid if mask is None else pc.and_(mask, valid)
            return frame.filter(mask) if mask is not None else frame
        out = frame
        for c, value in step["fill"].items():
            col = out.column(c)
            if pa.types.is_floating(col.type):
                col = pc.if_else(pc.is_nan(col), pa.scalar(None, col.type), col)
            if pa.types.is_integer(col.type) and isinstance(value, float) and not value.is_integer():
                col = col.cast(pa.float64())
            out = out.set_column(out.column_names.index(c), c, pc.fill_null(col, pa.scalar(value).cast(col.type)))
        return out
    if op == "balance":
        if split != "train":
            return frame
        y = [json.dumps(v, sort_keys=True, default=str) for v in frame.column(step["label"]).to_pylist()]
        rng = np.random.default_rng(int(step["seed"]))
        classes = sorted(set(y))
        groups = {c: np.flatnonzero(np.array(y) == c) for c in classes}
        target = (max if step["method"] == "oversample" else min)(len(g) for g in groups.values())
        picks = []
        for c in classes:
            g = groups[c]
            if len(g) == target:
                picks.append(g)
            elif len(g) < target:
                picks.append(np.concatenate([g, rng.choice(g, size=target - len(g), replace=True)]))
            else:
                picks.append(rng.choice(g, size=target, replace=False))
        idx = np.concatenate(picks)
        return frame.take(pa.array(idx[rng.permutation(len(idx))]))
    raise DataError(f"unknown preprocessing step {op!r}")


def _jsonable_scalar(v: Any) -> Any:
    if isinstance(v, (np.floating, np.integer)):
        return v.item()
    return v


# -- nodes -------------------------------------------------------------------------------------------


class Dataset(NodeImpl):
    """A pinned dataset version as a train / validation / test bundle (output only)."""

    def validate_params(self, params: dict[str, Any]) -> list[str]:
        errors: list[str] = []
        if not params.get("dataset_id") and not params.get("sample"):
            errors.append("Pick a dataset (upload one in the Datasets panel), or a sample dataset.")
            return errors
        resolved = params.get("resolved") or {}
        if resolved.get("error"):
            errors.append(str(resolved["error"]))
        split = params.get("split") or {}
        try:
            parts = [float(split.get(k, 0)) for k in SPLITS]
            if min(parts) < 0 or parts[0] <= 0 or abs(sum(parts) - 1) > 1e-9:
                errors.append(f"split ratios must be ≥ 0 with train > 0 and add up to 1 (now {parts[0]:g} / {parts[1]:g} / {parts[2]:g})")
        except (TypeError, ValueError):
            errors.append("split ratios must be numbers")
        columns = {c["name"] for c in resolved.get("columns", [])}
        if columns:
            label = params.get("label")
            if label and label not in columns:
                errors.append(f"label column {label!r} is not in this dataset version")
            missing = [f for f in params.get("features") or [] if f not in columns]
            if missing:
                errors.append(f"feature column(s) {missing} are not in this dataset version")
            if label and label in (params.get("features") or []):
                errors.append(f"{label!r} is both the label and a feature")
        return errors

    @staticmethod
    def feature_names(params: dict[str, Any]) -> list[str]:
        resolved = params.get("resolved") or {}
        label = params.get("label")
        chosen = params.get("features") or []
        return list(chosen) if chosen else [c["name"] for c in resolved.get("columns", []) if c["name"] != label]

    def table_schema(self, params: dict[str, Any], inputs: dict[str, Any]) -> dict[str, Any] | None:
        resolved = params.get("resolved") or {}
        if not resolved.get("columns"):
            return None
        by_name = {c["name"]: c for c in resolved["columns"]}
        names = self.feature_names(params)
        return {"data": {"features": [column_schema(by_name[n]) for n in names if n in by_name], "label": params.get("label"), "rows": resolved.get("rows")}}

    def run_classical(self, ctx: ClassicalContext) -> dict[str, Any]:
        p = ctx.params
        resolved = p.get("resolved") or {}
        if not resolved.get("table_sha256"):
            raise DataError(resolved.get("error") or "this Dataset node is not pinned to a stored version (the server resolves it when the graph is built)")
        if ctx.load_table is None:
            raise DataError("this run has no dataset store")
        table = ctx.load_table(resolved["table_sha256"])
        label = p.get("label") or None
        features = self.feature_names(p)
        classes = None
        if label:
            col = table.column(label)
            classes = sorted({v for v in col.to_pylist() if v is not None}, key=lambda v: json.dumps(v, sort_keys=True, default=str))
        split = {"train": 0.7, "val": 0.15, "test": 0.15, "stratify": bool(label), "seed": 0, **(p.get("split") or {})}
        desc: dict[str, Any] = {
            TABLE_TAG: 1,
            "source": {k: resolved[k] for k in ("dataset_id", "version", "sha256", "table_sha256") if k in resolved},
            "features": features,
            "base_features": features,
            "label": label,
            "classes": classes,
            "split": split,
            "shuffle_seed": p.get("shuffle_seed", 0),
            "subsample": p.get("subsample") or None,
            "steps": [],
        }
        frames = base_frames(desc, table)
        desc["counts"] = {k: f.num_rows for k, f in frames.items()}
        info: dict[str, Any] = {
            "dataset": f"{resolved.get('dataset_id')}@{resolved.get('version')}",
            "rows": table.num_rows,
            "unlabelled_dropped": int(table.column(label).null_count) if label else 0,
            "features": features,
            "label": label,
            "splits": dict(desc["counts"]),
        }
        if label:
            info["class_counts"] = {k: _class_counts(f.column(label).to_pylist()) for k, f in frames.items()}
        return {"data": TableData(desc, frames), "info": info}


def _class_counts(values: list[Any]) -> dict[str, int]:
    out: dict[str, int] = {}
    for v in values:
        key = str(v)
        out[key] = out.get(key, 0) + 1
    return dict(sorted(out.items()))


class _Step(NodeImpl):
    """A preprocessing node: Table in, Table out, fitted on the training split."""

    op = ""

    def fit(self, train: pa.Table, features: list[str], params: dict[str, Any], table: TableData) -> dict[str, Any]:
        raise NotImplementedError

    def schema(self, schema: dict[str, Any], params: dict[str, Any]) -> dict[str, Any]:
        return schema

    def table_schema(self, params: dict[str, Any], inputs: dict[str, Any]) -> dict[str, Any] | None:
        s = inputs.get("data")
        return {"data": self.schema(s, params)} if s else None

    def run_classical(self, ctx: ClassicalContext) -> dict[str, Any]:
        data = TableData.of(ctx.inputs.get("data"))
        frames = data.frames(ctx.load_table)
        features = data.features
        step = {"op": self.op, "features_in": features, "label": data.label, **self.fit(frames["train"], features, ctx.params, data)}
        new = {k: apply_step(f, step, k) for k, f in frames.items()}
        features_out = step.get("features_out") or self._features_after(new["train"], features, step)
        step["features_out"] = features_out
        before = _stats(frames["train"], features)
        after = _stats(new["train"], features_out)
        return {"data": data.with_step(step, new, features_out), "stats": {"step": self.op, "before": before, "after": after, **({"note": step["note"]} if step.get("note") else {})}}

    @staticmethod
    def _features_after(frame: pa.Table, features: list[str], step: dict[str, Any]) -> list[str]:
        return [f for f in features if f in frame.column_names]


def _stats(frame: pa.Table, features: list[str]) -> dict[str, Any]:
    numeric = [c for c in features if is_numberish(frame.schema.field(c).type) or is_list(frame.schema.field(c).type)]
    out: dict[str, Any] = {"rows": frame.num_rows, "features": len(features)}
    if numeric:
        try:
            m = matrix(frame, numeric)
            out["numeric"] = feature_stats(m, expanded_names(frame, numeric))
        except DataError as exc:
            out["note"] = str(exc)
    text = [c for c in features if c not in numeric]
    if text:
        out["text"] = [{"name": c, "distinct": int(pc.count_distinct(frame.column(c)).as_py()), "missing": int(frame.column(c).null_count)} for c in text]
    return out


class _Numeric(_Step):
    def _fit_matrix(self, train: pa.Table, features: list[str], params: dict[str, Any]) -> tuple[list[str], list[str], np.ndarray]:
        columns = _numeric_columns(train, features, params.get("columns") or None)
        if not columns:
            raise DataError(f"{self.manifest.label}: no numeric feature columns to work on (features: {features})")
        m = matrix(train, columns)
        if not np.isfinite(m).all():
            raise DataError(f"{self.manifest.label}: the training split has missing or non-finite values; add an Impute missing values node before it")
        if m.shape[0] == 0:
            raise DataError(f"{self.manifest.label}: the training split is empty")
        return columns, expanded_names(train, columns), m

    def schema(self, schema: dict[str, Any], params: dict[str, Any]) -> dict[str, Any]:
        """The selected numeric features become one block of ``_out_width`` columns, in place."""
        feats = schema["features"]
        cols = _selected(feats, params.get("columns") or None)
        names = {c["name"] for c in cols}
        width = None if any(c["width"] is None for c in cols) else sum(int(c["width"]) for c in cols)
        block = {"name": f"{self.manifest.label} ({len(cols)} columns)", "kind": "number", "width": self._out_width(width, params), "distinct": None}
        out: list[dict[str, Any]] = []
        for f in feats:
            if f["name"] not in names:
                out.append(f)
            elif block not in out:
                out.append(block)
        return {**schema, "features": out}

    def _out_width(self, width: int | None, params: dict[str, Any]) -> int | None:
        return width


class Standardize(_Numeric):
    op = "standardize"

    def fit(self, train: pa.Table, features: list[str], params: dict[str, Any], table: TableData) -> dict[str, Any]:
        columns, names, m = self._fit_matrix(train, features, params)
        mean = m.mean(axis=0)
        scale = m.std(axis=0, ddof=0)
        constant = int((scale == 0).sum())
        scale[scale == 0] = 1.0
        return {"columns": columns, "names_in": names, "names_out": names, "mean": mean.tolist(), "scale": scale.tolist(), **({"note": f"{constant} constant feature(s) left centred, not scaled"} if constant else {})}

    def _features_after(self, frame: pa.Table, features: list[str], step: dict[str, Any]) -> list[str]:
        return _replace_names(features, step["columns"], step["names_out"])


class MinMaxAngle(_Numeric):
    op = "minmax_angle"

    def fit(self, train: pa.Table, features: list[str], params: dict[str, Any], table: TableData) -> dict[str, Any]:
        columns, names, m = self._fit_matrix(train, features, params)
        lo = float(params.get("lo", 0.0))
        hi = float(params.get("hi", float(np.pi)))
        if not hi > lo:
            raise DataError(f"the range must have hi > lo (got [{lo}, {hi}])")
        return {"columns": columns, "names_in": names, "names_out": names, "min": m.min(axis=0).tolist(), "max": m.max(axis=0).tolist(), "lo": lo, "hi": hi, "note": "validation and test values outside the training range are clipped to it"}

    def _features_after(self, frame: pa.Table, features: list[str], step: dict[str, Any]) -> list[str]:
        return _replace_names(features, step["columns"], step["names_out"])


class PCA(_Numeric):
    op = "pca"

    def _out_width(self, width: int | None, params: dict[str, Any]) -> int | None:
        return int(params.get("n_components", 2))

    def validate_params(self, params: dict[str, Any]) -> list[str]:
        n = params.get("n_components", 2)
        return [] if isinstance(n, int) and n >= 1 else ["n_components must be a whole number ≥ 1"]

    def fit(self, train: pa.Table, features: list[str], params: dict[str, Any], table: TableData) -> dict[str, Any]:
        columns, names, m = self._fit_matrix(train, features, params)
        n = int(params.get("n_components", 2))
        if n > min(m.shape):
            raise DataError(f"PCA to {n} components needs at least {n} features and {n} training rows (have {m.shape[1]} features, {m.shape[0]} rows)")
        mean = m.mean(axis=0)
        _, s, vt = np.linalg.svd(m - mean, full_matrices=False)
        # Fix each component's sign (largest |loading| positive) so results don't flip between platforms.
        signs = np.sign(vt[np.arange(vt.shape[0]), np.argmax(np.abs(vt), axis=1)])
        signs[signs == 0] = 1.0
        vt = vt * signs[:, None]
        var = (s**2) / max(1, m.shape[0] - 1)
        explained = var[:n].sum() / var.sum() if var.sum() > 0 else 1.0
        return {
            "columns": columns,
            "names_in": names,
            "names_out": [f"pc{i}" for i in range(n)],
            "mean": mean.tolist(),
            "components": vt[:n].tolist(),
            "explained_variance_ratio": [float(v / var.sum()) if var.sum() > 0 else 0.0 for v in var[:n]],
            "note": f"{n} components keep {explained * 100:.1f}% of the training variance",
        }

    def _features_after(self, frame: pa.Table, features: list[str], step: dict[str, Any]) -> list[str]:
        return _replace_names(features, step["columns"], step["names_out"])


def _replace_names(features: list[str], columns: list[str], names: list[str]) -> list[str]:
    first = next((i for i, c in enumerate(features) if c in columns), len(features))
    return [c for c in features[:first] if c not in columns] + names + [c for c in features[first:] if c not in columns]


class SelectFeatures(_Step):
    op = "select_features"

    def validate_params(self, params: dict[str, Any]) -> list[str]:
        return [] if params.get("columns") else ["Name the feature columns to keep."]

    def schema(self, schema: dict[str, Any], params: dict[str, Any]) -> dict[str, Any]:
        keep = list(params.get("columns") or [])
        named = {f["name"]: f for f in schema["features"]}
        return {**schema, "features": [named[c] for c in keep if c in named] or [{"name": c, "kind": "other", "width": None, "distinct": None} for c in keep]}

    def fit(self, train: pa.Table, features: list[str], params: dict[str, Any], table: TableData) -> dict[str, Any]:
        keep = list(params.get("columns") or [])
        missing = [c for c in keep if c not in features]
        if missing:
            raise DataError(f"column(s) {missing} are not features of this Table (features: {features})")
        return {"keep": keep, "features_out": keep}


class OneHot(_Step):
    op = "one_hot"
    MAX_CATEGORIES = 100

    def schema(self, schema: dict[str, Any], params: dict[str, Any]) -> dict[str, Any]:
        cols = params.get("columns") or [f["name"] for f in schema["features"] if f["kind"] in ("text", "bool")]
        out = []
        for f in schema["features"]:
            if f["name"] in cols:
                out.append({"name": f"{f['name']} (one-hot)", "kind": "number", "width": f.get("distinct"), "distinct": None})
            else:
                out.append(f)
        return {**schema, "features": out}

    def fit(self, train: pa.Table, features: list[str], params: dict[str, Any], table: TableData) -> dict[str, Any]:
        cols = params.get("columns") or [c for c in features if not (is_numberish(train.schema.field(c).type) or is_list(train.schema.field(c).type)) or pa.types.is_boolean(train.schema.field(c).type)]
        if not cols:
            raise DataError("no text or category columns to encode; name the columns to one-hot")
        categories: dict[str, list[Any]] = {}
        for c in cols:
            if c not in features:
                raise DataError(f"{c!r} is not a feature of this Table")
            values = sorted({_jsonable_scalar(v) for v in train.column(c).to_pylist() if v is not None}, key=lambda v: json.dumps(v, sort_keys=True, default=str))
            if len(values) > self.MAX_CATEGORIES:
                raise DataError(f"{c!r} has {len(values)} categories in the training split; one-hot encoding is limited to {self.MAX_CATEGORIES} (it would add that many features)")
            categories[c] = values
        out = list(features)
        for c, cats in categories.items():
            out = _replace_names(out, [c], [f"{c}={v}" for v in cats])
        return {"categories": categories, "features_out": out, "note": "categories unseen in training become all zeros"}


class Impute(_Step):
    op = "impute"

    def fit(self, train: pa.Table, features: list[str], params: dict[str, Any], table: TableData) -> dict[str, Any]:
        strategy = params.get("strategy", "mean")
        cols = params.get("columns") or features
        if strategy == "drop":
            return {"strategy": "drop", "columns": list(cols), "fill": {}}
        fill: dict[str, Any] = {}
        for c in cols:
            col = train.column(c)
            if is_list(col.type):
                continue
            values = [v for v in col.to_pylist() if v is not None and not (isinstance(v, float) and np.isnan(v))]
            if not values:
                raise DataError(f"{c!r} has no values in the training split to fill from")
            if strategy == "constant":
                fill[c] = params.get("value", 0)
            elif is_numberish(col.type) and not pa.types.is_boolean(col.type) and strategy in ("mean", "median"):
                fill[c] = float(np.mean(values) if strategy == "mean" else np.median(values))
            else:  # most_frequent (and the text fallback for mean/median)
                counts: dict[str, tuple[int, Any]] = {}
                for v in values:
                    k = json.dumps(v, sort_keys=True, default=str)
                    counts[k] = (counts.get(k, (0, v))[0] + 1, v)
                fill[c] = max(counts.values(), key=lambda t: t[0])[1]
        return {"strategy": strategy, "columns": list(cols), "fill": fill}


class Balance(_Step):
    op = "balance"

    def fit(self, train: pa.Table, features: list[str], params: dict[str, Any], table: TableData) -> dict[str, Any]:
        if not table.label:
            raise DataError("balancing needs a label column (set one on the Dataset node)")
        method = params.get("method", "oversample")
        if method not in ("oversample", "undersample"):
            raise DataError("method must be oversample or undersample")
        return {"method": method, "seed": int(params.get("seed", 0)), "label": table.label, "note": "only the training split is resampled; validation and test keep their real class balance"}
