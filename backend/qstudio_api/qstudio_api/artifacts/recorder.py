"""What a run saves, automatically, when it ends (succeeded, failed or cancelled).

From the run record and its result (or, for a failed or cancelled run, the
stages that finished before it stopped):

* every output of the graph by kind: counts with their probabilities and a
  histogram; expectation values with a loss curve when they have a history;
  trained parameters; trained models; Tables (their descriptor); other values;
* exact probabilities of unmeasured stages; a sweep's table (Parquet and CSV)
  and plot;
* each quantum stage's compiled code (QASM 3 and the Qiskit the backend ran),
  the whole workflow as Qiskit and PennyLane scripts, and the compiled IR;
* a report: settings, backends, timings, the MENOS plan of each stage, the
  battery cost and the run's outcome;
* a simulation's stored frames and fields (Phase 2.0 M4): its field reference, frames
  manifest, display and raw frames and final fields, as rows over the blobs the worker
  already wrote (nothing is copied), with the solver version and scenario hash in lineage;
* loop checkpoints of a run that stopped early (to resume from);
* whatever a Save to Artifacts node names.

Plots are SVG with their data saved beside them. A statevector is never
invented: the run's backends return samples or probabilities, and the report
says so.
"""

from __future__ import annotations

import csv
import io
import json
from typing import Any

from qstudio_build import IRDocument

from . import svg
from .service import NewArtifact, RunContext

JSON = "application/json"
MAX_SAVED_VALUE = 50 * 1024 * 1024


def _json(value: Any) -> bytes:
    return json.dumps(value, indent=2, sort_keys=True, default=lambda v: v.tolist() if hasattr(v, "tolist") else str(v)).encode()


def _title(node: str, port: str) -> str:
    return f"{node}.{port}"


def _is_counts(v: Any) -> bool:
    return isinstance(v, dict) and bool(v) and all(isinstance(k, str) and isinstance(x, int) and not isinstance(x, bool) for k, x in v.items())


def context(rec: dict[str, Any], result: dict[str, Any] | None = None) -> RunContext:
    ir = rec.get("ir") or {}
    datasets = []
    for path, node in (ir.get("nodes") or {}).items():
        res = (node.get("params") or {}).get("resolved") or {}
        if node.get("type") == "dataset" and res.get("dataset_id"):
            datasets.append({"node": path, "dataset_id": res["dataset_id"], "version": res.get("version"), "sha256": res.get("sha256"), "latest": bool(res.get("latest"))})
    config = rec.get("config") or {}
    lineage = {
        "run": rec["id"],
        "status": rec.get("status"),
        "workflow": {"id": rec.get("workflow_id"), "name": rec.get("workflow_name")},
        "graph_hash": rec.get("graph_hash"),
        "ir_hash": rec.get("ir_hash"),
        "ir_schema": ir.get("schema"),
        "datasets": datasets,
        "versions": rec.get("versions") or {},
        "backends": rec.get("backends") or [],
        "conditions": config.get("conditions") or {},
        # The seeds the stages actually ran with (a backend's default when none was set).
        "seeds": _effective_seeds(result) or {b: (c or {}).get("seed") for b, c in (config.get("conditions") or {}).items()},
        "stage_conditions": {s["id"]: s["conditions"] for s in (result or {}).get("stages") or [] if s.get("conditions")},
        "rerun_of": rec.get("rerun_of"),
        "created": rec.get("created"),
    }
    return RunContext(run_id=rec["id"], org_id=rec["org_id"], user_id=rec.get("user_id"), workflow_id=rec.get("workflow_id"), workflow_name=rec.get("workflow_name"), ir_hash=rec.get("ir_hash"), lineage=lineage)


def _effective_seeds(result: dict[str, Any] | None) -> dict[str, int | None]:
    out: dict[str, int | None] = {}
    for s in (result or {}).get("stages") or []:
        cond = s.get("conditions") or {}
        if s.get("backend") and "seed" in cond:
            out.setdefault(s["backend"], cond["seed"])
    return out


def _stage_backend(result: dict[str, Any], stage: str | None) -> str | None:
    for s in result.get("stages") or []:
        if s.get("id") == stage:
            return s.get("backend")
    return None


def _spark(values: Any, n: int = 40) -> list[float] | None:
    """Up to ``n`` evenly spaced points of a real numeric series, for a card's thumbnail."""
    if not isinstance(values, list) or not values or not all(isinstance(v, (int, float)) for v in values):
        return None
    if len(values) <= n:
        return [float(v) for v in values]
    step = (len(values) - 1) / (n - 1)
    return [float(values[round(i * step)]) for i in range(n)]


def _output(node: str, port: str, kind: str, value: Any, stage: str | None, backend: str | None) -> list[NewArtifact]:
    where = {"node": node, "port": port, "stage": stage, "lineage": {"backend": backend} if backend else {}}
    name = _title(node, port)
    out: list[NewArtifact] = []
    if kind in ("Counts",) or (kind in ("Any", "Values") and _is_counts(value)):
        counts = {k: int(v) for k, v in value.items()}
        shots = sum(counts.values()) or 1
        top = sorted(counts.items(), key=lambda kv: -kv[1])
        out.append(NewArtifact("counts", f"{name} counts", _json(counts), "json", JSON, preview={"shots": shots, "outcomes": len(counts), "top": top[:8]}, tags=["counts"], **where))
        probs = {k: v / shots for k, v in counts.items()}
        out.append(NewArtifact("probabilities", f"{name} probabilities", _json(probs), "json", JSON, preview={"top": [(k, probs[k]) for k, _ in top[:8]]}, tags=["probabilities"], **where))
        data = {"labels": [k for k, _ in top[:64]], "values": [v for _, v in top[:64]], "y_label": "count"}
        title = f"{name}: {shots} shots" + (f", top 32 of {len(counts)}" if len(counts) > 32 else "")
        out.append(NewArtifact("plot", f"{name} histogram", svg.plot_spec("histogram", data, title).encode(), "svg", "image/svg+xml", preview={"plot": "histogram"}, tags=["plot", "histogram"], **where))
        out.append(NewArtifact("plot_data", f"{name} histogram data", _json({"plot": "histogram", **data}), "json", JSON, tags=["plot-data"], **where))
        return out
    if kind == "Expectation" and isinstance(value, dict):
        preview = {k: value[k] for k in ("value", "evaluations", "iterations", "stopped") if k in value}
        if (spark := _spark(value.get("history"))) is not None:
            preview["spark"] = spark
        out.append(NewArtifact("expectation", f"{name}", _json(value), "json", JSON, preview=preview, tags=["expectation"], **where))
        history = value.get("history")
        if isinstance(history, list) and len(history) > 1 and all(isinstance(h, (int, float)) for h in history):
            data = {"values": history, "x_label": "iteration", "y_label": port}
            out.append(NewArtifact("plot", f"{name} curve", svg.plot_spec("curve", data, f"{name}: {len(history)} iterations").encode(), "svg", "image/svg+xml", preview={"plot": "curve"}, tags=["plot", "loss-curve"], **where))
            out.append(NewArtifact("plot_data", f"{name} curve data", _json({"plot": "curve", **data}), "json", JSON, tags=["plot-data"], **where))
        return out
    if kind == "Params":
        values = value.get("values") if isinstance(value, dict) else value
        preview = {"parameters": len(values) if isinstance(values, list) else None, **({k: value[k] for k in ("accuracy", "val_accuracy") if isinstance(value, dict) and k in value})}
        if (spark := _spark(values)) is not None:
            preview["spark"] = spark
        return [NewArtifact("params", f"{name} trained parameters", _json(value), "json", JSON, preview=preview, tags=["parameters", "trained"], **where)]
    if kind == "Model":
        preview = {k: value.get(k) for k in ("type", "n", "classes", "features") if isinstance(value, dict)}
        return [NewArtifact("model", f"{name} model", _json(value), "json", JSON, preview=preview, tags=["model", str((value or {}).get("type", ""))], **where)]
    if isinstance(value, dict) and value.get("kind") == "qstudio.field-ref/v1":
        return _fields(name, value, where)
    if kind == "Table" or (isinstance(value, dict) and value.get("$table")):
        preview = {"source": value.get("source"), "counts": value.get("counts"), "features": len(value.get("features") or [])}
        return [NewArtifact("table", f"{name} table (by reference)", _json(value), "json", JSON, preview=preview, tags=["table"], **where)]
    preview = {"type": type(value).__name__, **({"keys": sorted(value)[:12]} if isinstance(value, dict) else {}), **({"length": len(value)} if isinstance(value, list) else {})}
    if isinstance(value, dict):
        for k in ("accuracy", "f1_macro", "auc", "mse", "r2"):
            if isinstance(value.get(k), (int, float)):
                preview[k] = value[k]
    out = [NewArtifact("values", f"{name}", _json(value), "json", JSON, preview=preview, tags=["values"] + (["metrics"] if isinstance(value, dict) and "task" in value else []), **where)]
    if isinstance(value, dict):
        out += _qml_plots(name, value, where)
    return out


ARROW = "application/vnd.apache.arrow.file"
_FIELD_FILES = {
    "display": ("frames", "display frames (uint8)", ["frames", "display"]),
    "raw": ("frames", "raw frames (float32)", ["frames", "raw"]),
    "final": ("fields", "final fields (float64)", ["fields", "final"]),
}


def _fields(name: str, ref: dict[str, Any], where: dict[str, Any]) -> list[NewArtifact]:
    """A simulation's field reference and the stored files it names (rows over existing blobs)."""
    solver = ref.get("solver") or {}
    lin = {**where.get("lineage", {}), "solver_version": solver.get("version"), "collision": solver.get("collision"), "scenario_sha256": ref.get("scenario_sha256"), "manifest_sha256": ref.get("manifest_sha256"), "seed": None}
    w = {**where, "lineage": lin}
    preview = {"stored": bool(ref.get("stored")), "frames": ref.get("frames"), "grid": ref.get("grid"), "fields": ref.get("fields"), "units": ref.get("units"), "module": ref.get("module")}
    out = [NewArtifact("fields", f"{name} field reference", _json(ref), "json", JSON, preview=preview, tags=["fields", "simulation"], **w)]
    if not ref.get("stored"):
        return out
    out.append(NewArtifact("frames", f"{name} frames manifest", b"", "json", JSON, preview={"frames": ref.get("frames"), "grid": ref.get("grid"), "fields": ref.get("fields")}, tags=["frames", "manifest", "simulation"], stored=(str(ref["manifest_sha256"]), int(ref.get("manifest_bytes") or 0)), **w))
    for key, info in (ref.get("files") or {}).items():
        kind, label, tags = _FIELD_FILES.get(key, ("frames", key, ["frames"]))
        out.append(NewArtifact(kind, f"{name} {label}", b"", "arrow", ARROW, preview={"dtype": info.get("dtype"), "frames": ref.get("frames") if key != "final" else 1, "grid": ref.get("grid")}, tags=[*tags, "simulation"], stored=(str(info["sha256"]), int(info["bytes"])), **w))
    return out


def _plot(name: str, kind: str, data: dict[str, Any], title: str, tags: list[str], where: dict[str, Any]) -> list[NewArtifact]:
    """A plot and the data it was drawn from."""
    return [
        NewArtifact("plot", name, svg.plot_spec(kind, data, title).encode(), "svg", "image/svg+xml", preview={"plot": kind}, tags=["plot", *tags], **where),
        NewArtifact("plot_data", f"{name} data", _json({"plot": kind, **data}), "json", JSON, tags=["plot-data", *tags], **where),
    ]


def _qml_plots(name: str, value: dict[str, Any], where: dict[str, Any]) -> list[NewArtifact]:
    """Evaluation and kernel plots from real metrics: confusion matrix, ROC, predicted vs true, boundary, kernel."""
    out: list[NewArtifact] = []
    cm = value.get("confusion_matrix")
    if isinstance(cm, dict) and cm.get("matrix"):
        data = {"matrix": cm["matrix"], "rows": cm["labels"], "cols": cm["labels"], "y_label": "true class", "x_label": "predicted class"}
        out += _plot(f"{name} confusion matrix", "heatmap", data, f"{name}: confusion matrix ({value.get('split', '')} split, {value.get('rows', '')} rows)", ["confusion-matrix"], where)
    roc = value.get("roc")
    if isinstance(roc, list) and roc:
        series = [{"x": c["fpr"], "y": c["tpr"], "label": f"{c['class']} (AUC {c['auc']:.3f})" if c.get("auc") is not None else str(c["class"])} for c in roc[:8]]
        out += _plot(f"{name} ROC", "xy", {"series": series, "x_label": "false positive rate", "y_label": "true positive rate", "square": True, "diagonal": True}, f"{name}: ROC", ["roc"], where)
    sc = value.get("scatter")
    if isinstance(sc, dict) and sc.get("truth"):
        out += _plot(f"{name} predicted vs true", "xy", {"series": [{"x": sc["truth"], "y": sc["predicted"], "label": "rows"}], "x_label": "true value", "y_label": "predicted", "square": True, "diagonal": True, "points": True}, f"{name}: predicted vs true (MSE {value.get('mse', 0):.4g})", ["regression"], where)
    db = value.get("decision_boundary")
    if isinstance(db, dict) and db.get("z"):
        out += _plot(f"{name} decision boundary", "boundary", db, f"{name}: decision boundary ({len(db['x'])}×{len(db['y'])} grid)", ["decision-boundary"], where)
    if isinstance(value.get("matrix"), list) and value.get("shots"):
        labels_ = value.get("labels") or [str(i) for i in range(len(value["matrix"]))]
        out += _plot(f"{name} kernel matrix", "heatmap", {"matrix": value["matrix"], "rows": labels_, "cols": labels_, "x_label": "training row", "y_label": "training row"}, f"{name}: fidelity kernel ({value.get('rows')} rows, {value['shots']} shots per entry)", ["kernel"], where)
    for base in ("baseline",):
        if isinstance(value.get(base), dict):
            out += _qml_plots(f"{name} {base}", value[base], where)
    return out


def _saved(node: str, params: dict[str, Any], value: Any, stage: str | None) -> list[NewArtifact]:
    """A Save to Artifacts node: the value under its name, tags and format."""
    name = str(params.get("name") or node)
    tags = [str(t) for t in params.get("tags") or []] + ["saved"]
    fmt = params.get("format", "json")
    where = {"node": node, "port": "value", "stage": stage}
    if fmt == "csv":
        rows = _rows(value)
        buf = io.StringIO()
        writer = csv.DictWriter(buf, fieldnames=list(rows[0]) if rows else ["value"])
        writer.writeheader()
        writer.writerows(rows)
        data, media = buf.getvalue().encode(), "text/csv"
    elif fmt == "parquet":
        import pyarrow as pa
        import pyarrow.parquet as pq

        out = io.BytesIO()
        pq.write_table(pa.Table.from_pylist(_rows(value)), out)
        data, media = out.getvalue(), "application/vnd.apache.parquet"
    else:
        data, media, fmt = _json(value), JSON, "json"
    if len(data) > MAX_SAVED_VALUE:
        raise ValueError(f"{node}: the value is {len(data)} bytes; Save to Artifacts takes up to {MAX_SAVED_VALUE}")
    return [NewArtifact("saved", name, data, fmt, media, preview={"format": fmt, "bytes": len(data)}, tags=tags, **where)]


def _rows(value: Any) -> list[dict[str, Any]]:
    """A value as table rows, for CSV and Parquet."""
    if _is_counts(value):
        return [{"outcome": k, "count": v} for k, v in sorted(value.items(), key=lambda kv: -kv[1])]
    if isinstance(value, list) and value and all(isinstance(r, dict) for r in value):
        return value
    if isinstance(value, dict) and value and all(isinstance(v, list) for v in value.values()):
        n = max(len(v) for v in value.values())
        return [{k: (v[i] if i < len(v) else None) for k, v in value.items()} for i in range(n)]
    if isinstance(value, list):
        return [{"index": i, "value": v} for i, v in enumerate(value)]
    if isinstance(value, dict):
        return [{"key": k, "value": json.dumps(v) if isinstance(v, (dict, list)) else v} for k, v in value.items()]
    return [{"value": value}]


def _sweep(result: dict[str, Any], stage: dict[str, Any]) -> list[NewArtifact]:
    from ..sweeps import export_csv, export_parquet

    sid = stage["id"]
    sweep = stage.get("sweep") or {}
    where = {"stage": sid}
    out = [
        NewArtifact("sweep_table", f"stage {sid} sweep table", export_parquet(result), "parquet", "application/vnd.apache.parquet", preview={"points": sweep.get("total"), "axes": [a.get("name") for a in sweep.get("axes", [])]}, tags=["sweep"], **where),
        NewArtifact("sweep_table", f"stage {sid} sweep table (CSV)", export_csv(result).encode(), "csv", "text/csv", preview={"points": sweep.get("total")}, tags=["sweep"], **where),
    ]
    axes = sweep.get("axes") or []
    points = sweep.get("points") or []
    metric = _sweep_metric(points)
    if metric and len(axes) == 1:
        xs = [p["values"][0] for p in points]
        ys = [metric[1](p) for p in points]
        data = {"values": ys, "x_label": f"{axes[0]['name']} (point index; values {xs[0]:g}…{xs[-1]:g})", "y_label": metric[0]}
        out.append(NewArtifact("plot", f"stage {sid} sweep curve", svg.plot_spec("curve", data, f"stage {sid}: {metric[0]} over {axes[0]['name']}").encode(), "svg", "image/svg+xml", preview={"plot": "curve"}, tags=["plot", "sweep"], **where))
        out.append(NewArtifact("plot_data", f"stage {sid} sweep curve data", _json({"plot": "curve", "x": xs, **data}), "json", JSON, tags=["plot-data", "sweep"], **where))
    elif metric and len(axes) == 2:
        rows_v = sorted({p["values"][0] for p in points})
        cols_v = sorted({p["values"][1] for p in points})
        grid = [[float("nan")] * len(cols_v) for _ in rows_v]
        for p in points:
            grid[rows_v.index(p["values"][0])][cols_v.index(p["values"][1])] = metric[1](p)
        data = {"matrix": grid, "rows": [f"{v:g}" for v in rows_v], "cols": [f"{v:g}" for v in cols_v], "y_label": axes[0]["name"], "x_label": axes[1]["name"]}
        out.append(NewArtifact("plot", f"stage {sid} sweep heatmap", svg.plot_spec("heatmap", data, f"stage {sid}: {metric[0]}").encode(), "svg", "image/svg+xml", preview={"plot": "heatmap"}, tags=["plot", "sweep", "heatmap"], **where))
        out.append(NewArtifact("plot_data", f"stage {sid} sweep heatmap data", _json({"plot": "heatmap", **data}), "json", JSON, tags=["plot-data", "sweep"], **where))
    return out


def _sweep_metric(points: list[dict[str, Any]]) -> tuple[str, Any] | None:
    """What a sweep plot shows: the most likely outcome's probability, from each point's real counts."""
    if not points:
        return None
    first = points[0].get("outputs") or {}
    counts_key = next((k for k, v in first.items() if _is_counts(v)), None)
    if counts_key is None:
        return None
    top = max(first[counts_key], key=first[counts_key].get)

    def f(p: dict[str, Any]) -> float:
        c = (p.get("outputs") or {}).get(counts_key) or {}
        return c.get(top, 0) / (sum(c.values()) or 1)

    return f"P({top}) of {counts_key}", f


def _report(rec: dict[str, Any], result: dict[str, Any] | None, status: str, cost: dict[str, Any] | None, notes: list[str]) -> NewArtifact:
    stages = []
    for s in (result or {}).get("stages") or []:
        meta = s.get("metadata") or {}
        plan = meta.get("plan") or {}
        winner = next((c for c in plan.get("candidates", []) if c.get("winner")), None)
        stages.append(
            {
                "id": s.get("id"),
                "engine": s.get("engine"),
                "backend": s.get("backend"),
                "sdk": s.get("sdk"),
                "elapsed_ms": s.get("elapsed_ms"),
                "cached": bool(s.get("cached")),
                "menos": {"method": meta.get("method"), "exact": meta.get("exact"), "winner": winner, "candidates": len(plan.get("candidates", []))} if meta.get("engine") == "menos" else None,
                "transpile_check": s.get("transpile_check"),
            }
        )
    report = {
        "run": rec["id"],
        "status": status,
        "error": rec.get("error"),
        "workflow": {"id": rec.get("workflow_id"), "name": rec.get("workflow_name")},
        "ir_hash": rec.get("ir_hash"),
        "graph_hash": rec.get("graph_hash"),
        "backends": rec.get("backends"),
        "settings": rec.get("config"),
        "created": rec.get("created"),
        "started": rec.get("started"),
        "finished": rec.get("finished"),
        "stages": stages,
        "battery_cost": cost,
        "versions": rec.get("versions"),
        "notes": notes,
    }
    return NewArtifact("report", "run report", _json(report), "json", JSON, preview={"status": status, "stages": len(stages), "batteries": (cost or {}).get("batteries")}, tags=["report"])


def build(rec: dict[str, Any], result: dict[str, Any] | None, status: str, cost: dict[str, Any] | None = None, checkpoint: dict[str, Any] | None = None) -> list[NewArtifact]:
    """Every artifact of a finished run (``result`` may be partial when it stopped early)."""
    items: list[NewArtifact] = []
    notes: list[str] = []
    ir = rec.get("ir") or {}
    nodes = ir.get("nodes") or {}
    result = result or {}
    seen: set[tuple[str, str]] = set()
    for term in result.get("results") or []:
        value = term.get("value")
        if value is None or term.get("kind") == "Sink":
            continue
        seen.add((term["node"], term["port"]))
        items += _output(term["node"], term["port"], term["kind"], value, term.get("stage"), _stage_backend(result, term.get("stage")))
    # Outputs another node consumed are saved too (a trained model feeding Predict is still a model).
    produced = {s.get("id"): s.get("outputs") or {} for s in result.get("stages") or []}
    for stage in ir.get("stages") or []:
        values = produced.get(stage["id"])
        if values is None:
            continue
        for o in stage.get("outputs") or []:
            key = (o["node"], o["port"])
            value = values.get(f"{o['node']}.{o['port']}")
            if key in seen or value is None or o["kind"] in ("Oracle", "Unitary"):
                continue
            seen.add(key)
            items += _output(o["node"], o["port"], o["kind"], value, stage["id"], _stage_backend(result, stage["id"]))
    for stage in result.get("stages") or []:
        sid = stage.get("id")
        art = stage.get("artifact") or {}
        where = {"stage": sid, "lineage": {"backend": stage.get("backend")}}
        if art.get("qasm3"):
            items.append(NewArtifact("code", f"stage {sid} · OpenQASM 3", art["qasm3"].encode(), "qasm", "text/plain", preview={"lines": art["qasm3"].count("\n") + 1, "qubits": art.get("num_qubits"), "depth": art.get("depth")}, tags=["code", "qasm3", "transpiled"], **where))
        if art.get("python"):
            items.append(NewArtifact("code", f"stage {sid} · {stage.get('sdk') or 'SDK'} (as run)", art["python"].encode(), "py", "text/x-python", preview={"lines": art["python"].count("\n") + 1}, tags=["code", str(stage.get("sdk") or "sdk"), "transpiled"], **where))
        if stage.get("probabilities"):
            items.append(NewArtifact("probabilities", f"stage {sid} exact probabilities", _json(stage["probabilities"]), "json", JSON, preview={"states": len(stage["probabilities"])}, tags=["probabilities", "exact"], **where))
        if stage.get("sweep"):
            try:
                items += _sweep(result, stage)
            except Exception as exc:  # the sweep's own exporter explains what is missing
                notes.append(f"sweep table of {sid} not saved: {exc}")
        for key, value in (stage.get("outputs") or {}).items():
            node, _, port = key.rpartition(".")
            if (nodes.get(node) or {}).get("type") == "save_artifact" and port == "value":
                try:
                    items += _saved(node, nodes[node].get("params") or {}, value, sid)
                except Exception as exc:
                    notes.append(str(exc))
    if any(s.get("engine") == "quantum" for s in result.get("stages") or []):
        notes.append("statevector: not saved. These backends return samples or exact probabilities, not amplitudes; the State view in the notebook computes the exact statevector of a circuit on demand.")
    if ir:
        items.append(NewArtifact("ir", "compiled IR", _json(ir), "json", JSON, preview={"schema": ir.get("schema"), "stages": len(ir.get("stages") or []), "ir_hash": ir.get("content_hash")}, tags=["ir"]))
        items += _scripts(rec, notes)
    if checkpoint:
        for sid, state in checkpoint.items():
            items.append(NewArtifact("checkpoint", f"stage {sid} loop checkpoint", _json({"stage": sid, "state": state}), "json", JSON, stage=sid, preview={"iteration": (state or {}).get("iteration"), "best": (state or {}).get("best_value")}, tags=["checkpoint", "resumable"]))
    items.append(_report(rec, result, status, cost, notes))
    return items


def _scripts(rec: dict[str, Any], notes: list[str]) -> list[NewArtifact]:
    """The workflow as standalone Qiskit and PennyLane scripts (export.py)."""
    from ..export import ExportError, export_pennylane, export_qiskit

    name = rec.get("workflow_name") or "workflow"
    out = []
    for label, fn, tag in (("Qiskit script", export_qiskit, "qiskit"), ("PennyLane script", export_pennylane, "pennylane")):
        try:
            text = fn(name, IRDocument(rec["ir"]), rec)
        except ExportError as exc:
            notes.append(f"{label} not saved: {exc}")
            continue
        except Exception as exc:  # an exporter that can't express this graph says why
            notes.append(f"{label} not saved: {type(exc).__name__}: {exc}")
            continue
        out.append(NewArtifact("code", f"{name} · {label}", text.encode(), "py", "text/x-python", preview={"lines": text.count("\n") + 1}, tags=["code", tag, "export"]))
    return out
