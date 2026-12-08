"""Quantum Functions template: a dataset lands in a bucket → train a VQC on MENOS → artifacts to a bucket, results to PostgreSQL.

Runs on the ``quantum`` runtime (the API image: qstudio SDK, build factory,
MENOS). Triggered by ``object.created`` on the ``datasets`` bucket (prefix
``incoming/``). For each CSV it:

1. reads the object through the platform's S3 gateway (the bucket's own
   scoped key, injected at start);
2. runs the bundled ``qml-vqc-iris`` workflow (templates/workflows) with the
   uploaded table as its dataset (``LABEL`` column, ``FEATURES`` columns) on
   ``BACKEND`` (default ``menos``, the simulator);
3. writes ``<name>.metrics.json`` (test accuracy, F1, confusion matrix) and
   ``<name>.model.json`` (trained weights, loss curve) to the ``artifacts``
   bucket;
4. inserts one row into ``qml_runs`` of the ``results`` database
   (``DATABASE_URL``; skipped, and said so in the result, when it is unset).

The handler is idempotent by object (key, ETag): a redelivered event writes
the same artifacts and the database row is an upsert.
"""

from __future__ import annotations

import hashlib
import io
import json
import os
import time
from pathlib import Path
from typing import Any

TEMPLATE = os.environ.get("WORKFLOW_TEMPLATE", "qml-vqc-iris")
TEMPLATES = [Path(os.environ.get("QSTUDIO_TEMPLATES_DIR", "/app/templates/workflows")), Path("/app/templates/workflows")]


def s3(prefix: str) -> Any:
    import boto3
    from botocore.config import Config

    return boto3.client(
        "s3",
        endpoint_url=os.environ[f"{prefix}_ENDPOINT"],
        aws_access_key_id=os.environ[f"{prefix}_ACCESS_KEY_ID"],
        aws_secret_access_key=os.environ[f"{prefix}_SECRET_ACCESS_KEY"],
        region_name=os.environ.get("S3_REGION", "us-east-1"),
        config=Config(s3={"addressing_style": "path"}, signature_version="s3v4", retries={"max_attempts": 3}),
    )


def workflow() -> dict[str, Any]:
    for d in TEMPLATES:
        p = d / f"{TEMPLATE}.qstudio.json"
        if p.is_file():
            return dict(json.loads(p.read_text())["graph"])
    raise FileNotFoundError(f"workflow template {TEMPLATE!r} is not in this runtime image")


def pin_dataset(graph: dict[str, Any], table: Any, sha: str, label: str, features: list[str]) -> dict[str, Any]:
    from qstudio_api.datasets.metadata import describe

    keep = ("name", "kind", "type", "distinct", "length")
    for node in graph["nodes"]:
        p = node.setdefault("params", {})
        if node["type"] == "dataset":
            p.pop("sample", None)
            p["dataset_id"] = "bucket"
            p["label"] = label
            p["resolved"] = {"dataset_id": "bucket", "version": 1, "sha256": sha, "table_sha256": sha, "rows": table.num_rows, "columns": [{k: c[k] for k in keep if k in c} for c in describe(table)["columns"]]}
        if node["type"] == "select_features":
            p["columns"] = features
    return graph


def save_results(row: dict[str, Any]) -> str:
    url = os.environ.get("DATABASE_URL")
    if not url:
        return "skipped: DATABASE_URL is not set"
    import psycopg

    with psycopg.connect(url, connect_timeout=10) as conn, conn.cursor() as cur:
        cur.execute(
            """CREATE TABLE IF NOT EXISTS qml_runs (
                object_key TEXT NOT NULL, etag TEXT NOT NULL, request_id TEXT NOT NULL, backend TEXT NOT NULL,
                rows INTEGER NOT NULL, accuracy DOUBLE PRECISION, f1_macro DOUBLE PRECISION,
                baseline_accuracy DOUBLE PRECISION, seconds DOUBLE PRECISION, metrics_key TEXT, created TIMESTAMPTZ NOT NULL DEFAULT now(),
                PRIMARY KEY (object_key, etag))"""
        )
        cur.execute(
            """INSERT INTO qml_runs (object_key, etag, request_id, backend, rows, accuracy, f1_macro, baseline_accuracy, seconds, metrics_key)
               VALUES (%(object_key)s, %(etag)s, %(request_id)s, %(backend)s, %(rows)s, %(accuracy)s, %(f1_macro)s, %(baseline_accuracy)s, %(seconds)s, %(metrics_key)s)
               ON CONFLICT (object_key, etag) DO UPDATE SET request_id = EXCLUDED.request_id, accuracy = EXCLUDED.accuracy, f1_macro = EXCLUDED.f1_macro,
                 baseline_accuracy = EXCLUDED.baseline_accuracy, seconds = EXCLUDED.seconds, metrics_key = EXCLUDED.metrics_key""",
            row,
        )
    return "saved"


def handler(event: dict[str, Any], context: Any) -> dict[str, Any]:
    import pyarrow.csv as pcsv

    from qstudio_exec import RunConfig, run_graph

    key = str(event["key"])
    if not key.lower().endswith(".csv"):
        print(f"skipping {key}: not a CSV")
        return {"skipped": key}
    raw = s3("DATA").get_object(Bucket=os.environ.get("DATA_BUCKET") or event["bucket"], Key=key)["Body"].read()
    sha = hashlib.sha256(raw).hexdigest()
    table = pcsv.read_csv(io.BytesIO(raw))
    label = os.environ.get("LABEL", "species")
    features = [c.strip() for c in os.environ.get("FEATURES", "petal_length_cm,petal_width_cm").split(",") if c.strip()]
    backend = os.environ.get("BACKEND", "menos")
    print(f"dataset {key}: {table.num_rows} rows, columns {table.column_names}; training on {backend}")
    t0 = time.time()
    result = run_graph(pin_dataset(workflow(), table, sha, label, features), RunConfig(backends=[backend], load_table=lambda _sha: table))
    seconds = round(time.time() - t0, 3)
    values = {f"{r['node']}.{r['port']}": r["value"] for r in result["results"]}
    metrics = values.get("ev.metrics") or {}
    base = key.rsplit("/", 1)[-1].rsplit(".", 1)[0]
    out = s3("ARTIFACTS")
    bucket = os.environ["ARTIFACTS_BUCKET"]
    metrics_key = f"results/{base}.metrics.json"
    summary = {"source": {"bucket": event.get("bucket"), "key": key, "etag": event.get("etag"), "sha256": sha}, "backend": backend, "seconds": seconds, "metrics": metrics, "request_id": context.request_id}
    out.put_object(Bucket=bucket, Key=metrics_key, Body=json.dumps(summary, default=str).encode(), ContentType="application/json")
    out.put_object(Bucket=bucket, Key=f"results/{base}.model.json", Body=json.dumps({"weights": values.get("v.weights"), "loss": values.get("v.loss")}, default=str).encode(), ContentType="application/json")
    accuracy = metrics.get("accuracy")
    baseline = (metrics.get("baseline") or {}).get("accuracy") if isinstance(metrics.get("baseline"), dict) else None
    db = save_results(
        {"object_key": key, "etag": str(event.get("etag") or sha), "request_id": context.request_id, "backend": backend, "rows": table.num_rows, "accuracy": accuracy, "f1_macro": metrics.get("f1_macro"), "baseline_accuracy": baseline, "seconds": seconds, "metrics_key": metrics_key}
    )
    print(f"accuracy {accuracy}; artifacts in {bucket}/results/{base}.*; database: {db}")
    return {"key": key, "accuracy": accuracy, "f1_macro": metrics.get("f1_macro"), "seconds": seconds, "metrics_key": metrics_key, "database": db}
