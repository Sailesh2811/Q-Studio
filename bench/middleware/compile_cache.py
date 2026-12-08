"""What the compile cache gives variational templates (docs/middleware/PLAN.md §8), measured.

    uv run python bench/middleware/compile_cache.py     # prints, and writes bench/middleware/compile_cache.json

Each variational template runs twice in one process (its first backend, a fixed
seed): first with the compile cache empty, then again. Reported: compiles,
cache hits, and the time spent compiling, from the runner's own per-stage
``compile_ms``. A variational loop compiles its parametrised circuit once and
binds it per iteration, so parameter updates already reuse the compiled form;
the second run measures reuse across runs.
"""

from __future__ import annotations

import json
import os
import tempfile
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
tmp = tempfile.mkdtemp(prefix="qstudio-bench-cc-")
os.environ.update(QSTUDIO_DB=os.path.join(tmp, "r.db"), QSTUDIO_OBJECTS_DIR=os.path.join(tmp, "o"), QSTUDIO_SEED_CATALOG="off", QSTUDIO_PLATFORM_LOOPS="off")

from qstudio_compile.compilers import cache_stats, clear_cache  # noqa: E402
from qstudio_exec import RunConfig, run_graph  # noqa: E402

TEMPLATES = ["vqe-h2", "vqe-h2-uccsd", "qaoa-maxcut", "vqd-excited-states", "qml-vqc-iris"]


def compile_ms(run: dict) -> float:
    return sum(float(s.get("compile_ms") or 0) for s in run.get("stages") or [])


def main() -> None:
    rows = {}
    for name in TEMPLATES:
        path = ROOT / "templates" / "workflows" / f"{name}.qstudio.json"
        doc = json.loads(path.read_text())
        backend = (doc.get("backends") or ["menos"])[0]
        if any(n["type"] == "dataset" for n in doc["graph"]["nodes"]):
            continue
        clear_cache()
        t0 = time.perf_counter()
        first = run_graph(doc["graph"], RunConfig(backends=[backend], conditions={backend: {"seed": 5}}))
        t1 = time.perf_counter()
        s1 = cache_stats()
        second = run_graph(doc["graph"], RunConfig(backends=[backend], conditions={backend: {"seed": 5}}))
        t2 = time.perf_counter()
        s2 = cache_stats()
        rows[name] = {
            "backend": backend,
            "cold": {"compile_ms": round(compile_ms(first), 1), "run_s": round(t1 - t0, 2), "misses": s1["misses"], "hits": s1["hits"]},
            "warm": {"compile_ms": round(compile_ms(second), 1), "run_s": round(t2 - t1, 2), "misses": s2["misses"] - s1["misses"], "hits": s2["hits"] - s1["hits"]},
        }
        print(name, rows[name], flush=True)
    (ROOT / "bench" / "middleware" / "compile_cache.json").write_text(json.dumps({"measured": time.strftime("%Y-%m-%d"), "templates": rows}, indent=1) + "\n")


if __name__ == "__main__":
    main()
