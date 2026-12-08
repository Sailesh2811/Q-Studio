"""Real statistics of a dataset, computed over every row.

Per column: Arrow type, missing values, distinct count, and
* numbers: min, max, mean, standard deviation, quartiles and a histogram;
* text and categories: the most frequent values;
* list columns (arrays, image pixels): value-length range and element statistics.

Nothing is sampled or estimated; a statistic that doesn't apply is absent.
"""

from __future__ import annotations

import json
import math
from typing import Any

import numpy as np
import pyarrow as pa
import pyarrow.compute as pc

HISTOGRAM_BINS = 20
TOP_VALUES = 10
#: Above this many distinct values a column is not offered as a class label.
LABEL_MAX_CLASSES = 1000


def _num(v: Any) -> float | int | None:
    if v is None:
        return None
    if isinstance(v, (bool, np.bool_)):
        return int(v)
    f = float(v)
    if math.isnan(f) or math.isinf(f):
        return None
    return int(f) if isinstance(v, (int, np.integer)) else f


def _is_numeric(t: pa.DataType) -> bool:
    return pa.types.is_integer(t) or pa.types.is_floating(t) or pa.types.is_decimal(t)


def _numeric_stats(col: pa.ChunkedArray) -> dict[str, Any]:
    values = col.drop_null().to_numpy(zero_copy_only=False).astype(np.float64, copy=False)
    values = values[np.isfinite(values)]
    if values.size == 0:
        return {}
    q = np.quantile(values, [0.25, 0.5, 0.75])
    counts, edges = np.histogram(values, bins=HISTOGRAM_BINS if values.min() < values.max() else 1)
    return {
        "min": _num(values.min()),
        "max": _num(values.max()),
        "mean": _num(values.mean()),
        "std": _num(values.std(ddof=1)) if values.size > 1 else None,
        "q25": _num(q[0]),
        "median": _num(q[1]),
        "q75": _num(q[2]),
        "histogram": {"edges": [float(e) for e in edges], "counts": [int(c) for c in counts]},
        "non_finite": int(len(col) - col.null_count - values.size),
    }


def _top_values(col: pa.ChunkedArray) -> list[dict[str, Any]]:
    counts = pc.value_counts(col.drop_null())
    pairs = sorted(((v.as_py(), int(c.as_py())) for v, c in zip(counts.field("values"), counts.field("counts"), strict=True)), key=lambda p: (-p[1], str(p[0])))
    return [{"value": _jsonable(v), "count": c} for v, c in pairs[:TOP_VALUES]]


def _jsonable(v: Any) -> Any:
    if isinstance(v, (bytes, bytearray)):
        return f"<{len(v)} bytes>"
    if isinstance(v, float) and (math.isnan(v) or math.isinf(v)):
        return None
    if isinstance(v, (str, int, float, bool)) or v is None:
        return v
    return str(v)


def column_stats(name: str, col: pa.ChunkedArray) -> dict[str, Any]:
    t = col.type
    out: dict[str, Any] = {"name": name, "type": str(t), "missing": int(col.null_count)}
    if pa.types.is_list(t) or pa.types.is_large_list(t) or pa.types.is_fixed_size_list(t):
        lengths = pc.list_value_length(col).drop_null().to_numpy(zero_copy_only=False)
        out["kind"] = "array"
        if lengths.size:
            out["length"] = {"min": int(lengths.min()), "max": int(lengths.max())}
        flat = pc.list_flatten(col)
        if _is_numeric(flat.type):
            out["elements"] = {k: v for k, v in _numeric_stats(flat if isinstance(flat, pa.ChunkedArray) else pa.chunked_array([flat])).items() if k != "histogram"}
        return out
    if pa.types.is_boolean(t):
        out["kind"] = "boolean"
        out["distinct"] = int(pc.count_distinct(col).as_py())
        out["top"] = _top_values(col)
        return out
    if _is_numeric(t):
        out["kind"] = "number"
        out["distinct"] = int(pc.count_distinct(col).as_py())
        out.update(_numeric_stats(col))
        if out["distinct"] <= 20:
            out["top"] = _top_values(col)
        return out
    if pa.types.is_string(t) or pa.types.is_large_string(t) or pa.types.is_dictionary(t):
        out["kind"] = "text"
        out["distinct"] = int(pc.count_distinct(col).as_py())
        out["top"] = _top_values(col)
        return out
    if pa.types.is_temporal(t):
        out["kind"] = "time"
        mm = pc.min_max(col)
        out["min"], out["max"] = str(mm["min"].as_py()), str(mm["max"].as_py())
        return out
    out["kind"] = "other"
    return out


def describe(table: pa.Table) -> dict[str, Any]:
    columns = [column_stats(name, table.column(name)) for name in table.column_names]
    shapes = json.loads((table.schema.metadata or {}).get(b"qstudio.shapes", b"{}"))
    for c in columns:
        if c["name"] in shapes:
            c["shape"] = shapes[c["name"]]
    return {
        "rows": table.num_rows,
        "columns": columns,
        "missing": sum(c["missing"] for c in columns),
        "label_candidates": [c["name"] for c in columns if _label_like(c, table.num_rows)],
    }


def _label_like(c: dict[str, Any], rows: int) -> bool:
    """A column that could be a class label: few distinct values (numbers: at most 20)."""
    distinct = int(c.get("distinct", 0))
    if c["kind"] == "number":
        return 1 < distinct <= 20 and distinct < rows
    return c["kind"] in ("text", "boolean") and 1 < distinct <= min(LABEL_MAX_CLASSES, max(2, rows // 2))


def class_balance(table: pa.Table, label: str) -> dict[str, Any]:
    if label not in table.column_names:
        raise KeyError(label)
    col = table.column(label)
    counts = pc.value_counts(col.drop_null())
    pairs = sorted(((_jsonable(v.as_py()), int(c.as_py())) for v, c in zip(counts.field("values"), counts.field("counts"), strict=True)), key=lambda p: str(p[0]))
    if len(pairs) > LABEL_MAX_CLASSES:
        raise ValueError(f"{label!r} has {len(pairs)} distinct values; a class label may have at most {LABEL_MAX_CLASSES}.")
    total = sum(c for _, c in pairs)
    return {"label": label, "missing": int(col.null_count), "classes": [{"value": v, "count": c, "share": c / total if total else 0.0} for v, c in pairs]}


#: Filter operators the Data viewer offers (applied over every row, server-side).
FILTER_OPS = ("eq", "ne", "lt", "le", "gt", "ge", "contains", "missing", "present")


def query(table: pa.Table, sort: str | None = None, descending: bool = False, filters: list[dict[str, Any]] | None = None) -> pa.Table:
    """The table filtered (every condition must hold) and sorted, computed over all rows."""
    import pyarrow.compute as pc

    for f in filters or []:
        col, op, value = f.get("column"), f.get("op"), f.get("value")
        if col not in table.column_names:
            raise KeyError(col)
        if op not in FILTER_OPS:
            raise ValueError(f"unknown filter {op!r}; use one of {', '.join(FILTER_OPS)}")
        c = table.column(col)
        if op == "missing":
            mask = pc.is_null(c)
        elif op == "present":
            mask = pc.is_valid(c)
        elif op == "contains":
            mask = pc.match_substring(pc.cast(c, pa.string()), str(value), ignore_case=True)
        else:
            fn = {"eq": pc.equal, "ne": pc.not_equal, "lt": pc.less, "le": pc.less_equal, "gt": pc.greater, "ge": pc.greater_equal}[op]
            if pa.types.is_floating(c.type) or pa.types.is_integer(c.type):
                try:
                    mask = fn(pc.cast(c, pa.float64()), pa.scalar(float(value)))
                except (TypeError, ValueError) as exc:
                    raise ValueError(f"{col} is numeric; {value!r} is not a number") from exc
            else:
                mask = fn(pc.cast(c, pa.string()), pa.scalar(str(value)))
        table = table.filter(pc.fill_null(mask, False))
    if sort:
        if sort not in table.column_names:
            raise KeyError(sort)
        table = table.sort_by([(sort, "descending" if descending else "ascending")])
    return table


def preview(table: pa.Table, offset: int, limit: int, sort: str | None = None, descending: bool = False, filters: list[dict[str, Any]] | None = None) -> dict[str, Any]:
    total = table.num_rows
    if sort or filters:
        table = query(table, sort, descending, filters)
    offset = max(0, min(offset, table.num_rows))
    limit = max(1, min(limit, 500))
    page = table.slice(offset, limit)
    rows = []
    for row in page.to_pylist():
        rows.append({k: _cell(v) for k, v in row.items()})
    return {"offset": offset, "limit": limit, "total": table.num_rows, "unfiltered": total, "columns": table.column_names, "rows": rows}


def _cell(v: Any) -> Any:
    if isinstance(v, list):
        head = [_jsonable(x) for x in v[:8]]
        return {"array": head, "length": len(v)}
    return _jsonable(v)
