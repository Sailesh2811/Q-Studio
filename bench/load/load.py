"""Load test against a running platform (docker compose): closed-loop clients.

    uv run python bench/load/load.py --platform http://127.0.0.1:8080 --levels 10,100,1000

Each level runs N concurrent clients for --seconds. A client submits a small
simulator run (Grover, 3 qubits, aer_shots), follows its log over the same
WebSocket the canvas uses until the final status, fetches the record (for
the server-side queue wait and execution time), and repeats. Clients are
spread over N/2 dev accounts, because a Free workspace allows 2 runs at
once — so this is multi-tenant load with metering on, not one user.

Scenarios:
  runs   every run has a fresh seed: nothing is cached (worst case)
  cache  every run is the same seeded run: after the first, cache hits

Summaries are written to bench/load/results/<run>.json (committed) and every
per-run sample to <run>.raw.json (git-ignored). docs/SCALE.md quotes only
what these files contain.
"""

from __future__ import annotations

import argparse
import asyncio
import json
import os
import platform
import random
import statistics
import time
from pathlib import Path
from typing import Any

import httpx
import websockets

ROOT = Path(__file__).resolve().parents[2]
GRAPH = json.loads((ROOT / "tests/fixtures/graphs/grover_builtin.json").read_text())


def pct(values: list[float], q: float) -> float | None:
    if not values:
        return None
    s = sorted(values)
    return round(s[min(len(s) - 1, int(q * len(s)))], 1)


async def login(api: httpx.AsyncClient, i: int, tag: str) -> str:
    r = await api.post("/auth/dev/login", json={"email": f"load-{tag}-{i}@example.com"})
    r.raise_for_status()
    return r.json()["token"]


async def client(api: httpx.AsyncClient, ws_base: str, token: str, scenario: str, until: float, out: list[dict[str, Any]]) -> None:
    headers = {"Authorization": f"Bearer {token}"}
    while time.time() < until:
        seed = 1234 if scenario == "cache" else random.randrange(1, 2**31)
        sample: dict[str, Any] = {"t0": time.time()}
        try:
            t0 = time.perf_counter()
            r = await api.post("/runs", json={"graph": GRAPH, "backends": ["aer_shots"], "conditions": {"aer_shots": {"seed": seed}}}, headers=headers)
            sample["submit_ms"] = (time.perf_counter() - t0) * 1000
            if r.status_code != 200:
                sample.update(error=f"submit {r.status_code}: {r.text[:120]}")
                out.append(sample)
                await asyncio.sleep(0.5)
                continue
            run_id = r.json()["run_id"]
            sample["cache"] = r.headers.get("x-cache")
            async with websockets.connect(f"{ws_base}/runs/{run_id}/log?token={token}", open_timeout=60, close_timeout=5, max_size=None) as ws:
                async for msg in ws:
                    e = json.loads(msg)
                    if e.get("type") == "status":
                        sample["status"] = e["status"]
                        break
            sample["e2e_ms"] = (time.perf_counter() - t0) * 1000
            rec = (await api.get(f"/runs/{run_id}", headers=headers)).json()
            if rec.get("started") and rec.get("created"):
                sample["queue_ms"] = (rec["started"] - rec["created"]) * 1000
            if rec.get("finished") and rec.get("started"):
                sample["exec_ms"] = (rec["finished"] - rec["started"]) * 1000
        except Exception as exc:  # recorded, never hidden
            sample["error"] = f"{type(exc).__name__}: {str(exc)[:120]}"
        out.append(sample)


async def drive(platform_url: str, n: int, seconds: float, scenario: str, tag: str, offset: int) -> list[dict[str, Any]]:
    """One process's share of the clients (accounts offset so processes never share one)."""
    limits = httpx.Limits(max_connections=n + 50, max_keepalive_connections=n + 50)
    async with httpx.AsyncClient(base_url=f"{platform_url}/api", timeout=600, limits=limits) as api:
        users = max(1, (n + 1) // 2)
        sem = asyncio.Semaphore(50)

        async def one(i: int) -> str:
            async with sem:
                return await login(api, offset + i, tag)

        tokens = await asyncio.gather(*(one(i) for i in range(users)))
        ws_base = platform_url.replace("http", "ws", 1) + "/api"
        samples: list[dict[str, Any]] = []
        until = time.time() + seconds
        await asyncio.gather(*(client(api, ws_base, tokens[i // 2], scenario, until, samples) for i in range(n)))
    return samples


def _drive(args: tuple[str, int, float, str, str, int]) -> list[dict[str, Any]]:
    return asyncio.run(drive(*args))


def level(platform_url: str, n: int, seconds: float, scenario: str, tag: str, procs: int) -> dict[str, Any]:
    """N clients over several processes: one Python process saturates a core near a few hundred clients."""
    from concurrent.futures import ProcessPoolExecutor

    procs = max(1, min(procs, n))
    shares = [n // procs + (1 if i < n % procs else 0) for i in range(procs)]
    offsets = [sum(shares[:i]) for i in range(procs)]
    start = time.time()
    with ProcessPoolExecutor(procs) as pool:
        parts = list(pool.map(_drive, [(platform_url, k, seconds, scenario, tag, off) for k, off in zip(shares, offsets, strict=True)]))
    wall = time.time() - start
    samples = [s for part in parts for s in part]
    ok = [s for s in samples if s.get("status") == "succeeded"]
    errors = [s for s in samples if "error" in s or s.get("status") not in (None, "succeeded")]
    return {
        "concurrency": n,
        "client_processes": procs,
        "scenario": scenario,
        "seconds": round(wall, 1),
        "completed": len(ok),
        "errors": len(errors),
        "error_examples": sorted({s.get("error") or s.get("status") for s in errors})[:5],
        "throughput_per_s": round(len(ok) / wall, 2),
        "submit_ms": {"p50": pct([s["submit_ms"] for s in ok], 0.5), "p95": pct([s["submit_ms"] for s in ok], 0.95)},
        "e2e_ms": {"p50": pct([s["e2e_ms"] for s in ok], 0.5), "p95": pct([s["e2e_ms"] for s in ok], 0.95)},
        "queue_ms": {"p50": pct([s["queue_ms"] for s in ok if "queue_ms" in s], 0.5), "p95": pct([s["queue_ms"] for s in ok if "queue_ms" in s], 0.95)},
        "exec_ms": {"p50": pct([s["exec_ms"] for s in ok if "exec_ms" in s], 0.5), "p95": pct([s["exec_ms"] for s in ok if "exec_ms" in s], 0.95)},
        "cache_hits": sum(1 for s in ok if s.get("cache") == "hit"),
        "samples": samples,
    }


def host() -> dict[str, Any]:
    cpu = "?"
    try:
        for line in Path("/proc/cpuinfo").read_text().splitlines():
            if line.startswith("model name"):
                cpu = line.split(":", 1)[1].strip()
                break
        mem = int(next(x for x in Path("/proc/meminfo").read_text().splitlines() if x.startswith("MemTotal")).split()[1]) * 1024
    except Exception:
        mem = 0
    return {"cpu": cpu, "cores": os.cpu_count(), "memory_gib": round(mem / 2**30, 1), "os": platform.platform(), "python": platform.python_version()}


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--platform", default="http://127.0.0.1:8080")
    ap.add_argument("--levels", default="10,50,100,250,500,1000")
    ap.add_argument("--seconds", type=float, default=60)
    ap.add_argument("--scenario", choices=["runs", "cache"], default="runs")
    ap.add_argument("--label", default="", help="e.g. 'workers=8' — recorded with the results")
    ap.add_argument("--procs", type=int, default=8, help="client processes (the generator must not be the bottleneck)")
    args = ap.parse_args()
    tag = f"{int(time.time())}"
    results = {"host": host(), "label": args.label, "scenario": args.scenario, "started": time.strftime("%Y-%m-%dT%H:%M:%S"), "levels": []}
    for n in [int(x) for x in args.levels.split(",")]:
        r = level(args.platform, n, args.seconds, args.scenario, f"{tag}-{n}", args.procs)
        results["levels"].append(r)
        print(json.dumps({k: v for k, v in r.items() if k != "samples"}), flush=True)
    stem = ROOT / "bench/load/results" / f"{tag}-{args.scenario}-{args.label.replace('=', '').replace(' ', '_') or 'run'}"
    stem.parent.mkdir(parents=True, exist_ok=True)
    # Every sample (large, git-ignored) and the summaries (committed, quoted in docs/SCALE.md).
    Path(f"{stem}.raw.json").write_text(json.dumps(results))
    summary = {**results, "levels": [{k: v for k, v in lv.items() if k != "samples"} for lv in results["levels"]]}
    Path(f"{stem}.json").write_text(json.dumps(summary, indent=1))
    print(f"wrote {stem.relative_to(ROOT)}.json (+ .raw.json)")


if __name__ == "__main__":
    main()
