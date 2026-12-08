"""Measure the platform as it stands (Phase 1.6 M0, docs/STATE_OF_THE_PLATFORM.md).

    uv run python bench/state/measure.py --platform http://127.0.0.1:8080 --label "compose"

For every template graph (tests/fixtures/graphs) and for generated coherent
chains of 10 / 100 / 1,000 nodes, it times, --repeat times each:

  build     POST /graphs/build          (canvas graph -> DAG -> IR)
  compile   POST /graphs/compile        (IR -> SDK artifacts)
  submit    POST /runs                  (admission, battery checks, enqueue)
  queue     record.started - record.created
  exec      record.finished - record.started
  stages    the runner's own compile_ms / run_ms / elapsed_ms per stage
  e2e       submit until the final status arrives on the run's WebSocket

plus plain API latency (GET /health, /nodes, /backends) and, with
--instances, an instance's deploy-to-live and sleep-to-awake times. Runs set
no_cache, so none is served from the cache. Everything is written to
bench/state/results/<label>.json; the doc quotes only those files.
"""

from __future__ import annotations

import argparse
import asyncio
import json
import os
import platform
import statistics
import time
from pathlib import Path
from typing import Any

import httpx
import websockets

ROOT = Path(__file__).resolve().parents[2]
OUT = ROOT / "bench/state/results"


def stats(values: list[float]) -> dict[str, float | int | None]:
    if not values:
        return {"n": 0, "p50": None, "p95": None, "min": None, "max": None}
    s = sorted(values)
    return {
        "n": len(s),
        "p50": round(statistics.median(s), 2),
        "p95": round(s[min(len(s) - 1, int(0.95 * len(s)))], 2),
        "min": round(s[0], 2),
        "max": round(s[-1], 2),
    }


def chain(n: int) -> dict[str, Any]:
    """prep -> (qft, iqft)* -> measure: n nodes in one coherent 4-qubit chain."""
    nodes = [{"id": "prep", "type": "state_prep", "params": {"n": 4, "mode": "basis", "state": "1011"}}]
    for i in range(n - 2):
        nodes.append({"id": f"c{i}", "type": "qft" if i % 2 == 0 else "iqft"})
    nodes.append({"id": "m", "type": "measure"})
    edges = [{"source": a["id"], "sourcePort": "out", "target": b["id"], "targetPort": "in"} for a, b in zip(nodes, nodes[1:], strict=False)]
    return {"schema": "qstudio-graph/v0.2", "name": f"chain-{n}", "nodes": nodes, "edges": edges}


def stage_times(result: Any) -> dict[str, float]:
    """Sum the runner's own per-stage timings, wherever they sit in the result."""
    out = {"compile_ms": 0.0, "run_ms": 0.0, "elapsed_ms": 0.0}

    def walk(v: Any) -> None:
        if isinstance(v, dict):
            for k in out:
                if isinstance(v.get(k), (int, float)):
                    out[k] += float(v[k])
            for x in v.values():
                walk(x)
        elif isinstance(v, list):
            for x in v:
                walk(x)

    walk(result)
    return {k: round(v, 2) for k, v in out.items()}


class Platform:
    def __init__(self, url: str) -> None:
        self.url = url.rstrip("/")
        self.api = httpx.Client(base_url=f"{self.url}/api", timeout=900)
        self.headers: dict[str, str] = {}
        self.token = ""
        mode = self.api.get("/auth/config").json().get("mode", "off")
        if mode == "dev":
            r = self.api.post("/auth/dev/login", json={"email": "state-of-platform@example.com"})
            r.raise_for_status()
            self.token = r.json()["token"]
            self.headers = {"Authorization": f"Bearer {self.token}"}

    def timed(self, method: str, path: str, **kw: Any) -> tuple[float, httpx.Response]:
        t0 = time.perf_counter()
        r = self.api.request(method, path, headers=self.headers, **kw)
        return (time.perf_counter() - t0) * 1000, r

    async def follow(self, run_id: str) -> str:
        ws = self.url.replace("http", "ws", 1) + f"/api/runs/{run_id}/log" + (f"?token={self.token}" if self.token else "")
        async with websockets.connect(ws, open_timeout=60, max_size=None) as sock:
            async for msg in sock:
                e = json.loads(msg)
                if e.get("type") == "status":
                    return str(e["status"])
        return "closed"


def measure_graph(p: Platform, name: str, graph: dict[str, Any], repeat: int) -> dict[str, Any]:
    row: dict[str, Any] = {"graph": name, "nodes": len(graph["nodes"])}
    build, comp, submit, e2e, queue, exe = [], [], [], [], [], []
    st: dict[str, list[float]] = {"compile_ms": [], "run_ms": [], "elapsed_ms": []}
    errors: list[str] = []
    for _ in range(repeat):
        ms, r = p.timed("POST", "/graphs/build", json={"graph": graph})
        if r.status_code != 200:
            errors.append(f"build {r.status_code}: {r.text[:200]}")
            break
        build.append(ms)
        ms, r = p.timed("POST", "/graphs/compile", json={"graph": graph})
        if r.status_code == 200:
            comp.append(ms)
        else:
            errors.append(f"compile {r.status_code}: {r.text[:200]}")
        t0 = time.perf_counter()
        ms, r = p.timed("POST", "/runs", json={"graph": graph, "no_cache": True})
        if r.status_code != 200:
            errors.append(f"run {r.status_code}: {r.text[:200]}")
            continue
        submit.append(ms)
        run_id = r.json()["run_id"]
        status = asyncio.run(p.follow(run_id))
        e2e.append((time.perf_counter() - t0) * 1000)
        rec = p.api.get(f"/runs/{run_id}", headers=p.headers).json()
        if status != "succeeded":
            errors.append(f"run {status}: {str(rec.get('error'))[:200]}")
            continue
        queue.append((rec["started"] - rec["created"]) * 1000)
        exe.append((rec["finished"] - rec["started"]) * 1000)
        for k, v in stage_times(rec.get("result")).items():
            st[k].append(v)
    row.update(
        build_ms=stats(build),
        compile_ms=stats(comp),
        submit_ms=stats(submit),
        queue_ms=stats(queue),
        exec_ms=stats(exe),
        e2e_ms=stats(e2e),
        runner_compile_ms=stats(st["compile_ms"]),
        runner_simulate_ms=stats(st["run_ms"]),
        runner_stage_ms=stats(st["elapsed_ms"]),
        errors=sorted(set(errors)),
    )
    return row


def measure_api(p: Platform, n: int = 50) -> dict[str, Any]:
    out = {}
    for path in ("/health", "/nodes", "/backends"):
        out[path] = stats([p.timed("GET", path)[0] for _ in range(n)])
    return out


def measure_instance(p: Platform, timeout: float = 600) -> dict[str, Any]:
    """Deploy the Grover template: create -> live; sleep -> wake -> answering."""

    def wait(inst_id: str, want: str) -> float:
        t0 = time.perf_counter()
        while time.perf_counter() - t0 < timeout:
            v = p.api.get(f"/v1/instances/{inst_id}", headers=p.headers).json()
            if v.get("status") == want:
                return (time.perf_counter() - t0) * 1000
            if v.get("status") == "failed":
                raise RuntimeError(f"instance failed: {v}")
            time.sleep(0.25)
        raise TimeoutError(want)

    graph = json.loads((ROOT / "tests/fixtures/graphs/grover_builtin.json").read_text())
    t0 = time.perf_counter()
    r = p.api.post("/v1/instances", json={"graph": graph, "name": "state-measure", "backend": "aer_shots"}, headers=p.headers)
    r.raise_for_status()
    inst = r.json()
    inst_id = inst["id"]
    out: dict[str, Any] = {"instance": inst_id}
    try:
        wait(inst_id, "live")
        out["deploy_to_live_ms"] = round((time.perf_counter() - t0) * 1000, 1)
        p.api.post(f"/v1/instances/{inst_id}/sleep", headers=p.headers).raise_for_status()
        wait(inst_id, "sleeping")
        t1 = time.perf_counter()
        p.api.post(f"/v1/instances/{inst_id}/wake", headers=p.headers).raise_for_status()
        wait(inst_id, "live")
        out["wake_to_live_ms"] = round((time.perf_counter() - t1) * 1000, 1)
    finally:
        p.api.delete(f"/v1/instances/{inst_id}", headers=p.headers)
    return out


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--platform", default="http://127.0.0.1:8080")
    ap.add_argument("--label", default="compose")
    ap.add_argument("--repeat", type=int, default=5)
    ap.add_argument("--chains", default="10,100,1000")
    ap.add_argument("--instances", action="store_true")
    a = ap.parse_args()
    p = Platform(a.platform)
    result: dict[str, Any] = {
        "label": a.label,
        "when": time.strftime("%Y-%m-%dT%H:%M:%S%z"),
        "machine": {"platform": platform.platform(), "cpus": os.cpu_count(), "python": platform.python_version()},
        "health": p.api.get("/health").json(),
        "api_latency_ms": measure_api(p),
        "graphs": [],
    }
    for f in sorted((ROOT / "tests/fixtures/graphs").glob("*.json")):
        print("graph", f.stem, flush=True)
        result["graphs"].append(measure_graph(p, f.stem, json.loads(f.read_text()), a.repeat))
    for n in [int(x) for x in a.chains.split(",") if x]:
        print("chain", n, flush=True)
        result["graphs"].append(measure_graph(p, f"chain-{n}", chain(n), a.repeat if n < 1000 else max(1, a.repeat // 2 + 1)))
    if a.instances:
        print("instance", flush=True)
        try:
            result["instance"] = measure_instance(p)
        except Exception as exc:  # recorded, never hidden
            result["instance"] = {"error": f"{type(exc).__name__}: {exc}"}
    OUT.mkdir(parents=True, exist_ok=True)
    path = OUT / f"{a.label}.json"
    path.write_text(json.dumps(result, indent=2) + "\n")
    print(path)


if __name__ == "__main__":
    main()
