"""Soak and load runs against a running platform (docs/deploy/RELIABILITY.md, docs/BENCHMARKS.md).

    # Mixed workload for 2 h, sampling the stack every minute (JSON lines in --out):
    uv run python scripts/reliability.py soak --web http://localhost:8080 --compose-project qstudio \\
        --hours 2 --out soak.jsonl
    uv run python scripts/reliability.py summarize soak.jsonl

    # Load: N concurrent clients for S seconds against one target (api, storage or functions):
    uv run python scripts/reliability.py load --web http://localhost:8080 --target api --concurrency 16 --seconds 60

Both sign in with the dev sign-in (``QSTUDIO_AUTH=dev``) as ``--email`` and create what they use in
``--project`` (deleted at the end unless ``--keep``). Every number they print is measured here: wall
clock latencies of real requests (``time.perf_counter``), and for the soak, per-minute samples of
``docker stats`` and ``/proc`` of the stack's containers. No load tool beyond httpx/boto3 (both
pinned in the project) is used.
"""

from __future__ import annotations

import argparse
import functools
import io
import json
import math
import os
import random
import statistics
import subprocess
import sys
import threading
import time
import uuid
import zipfile
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
from typing import Any

import httpx

FN_CODE = """
import json, time

def handler(event, context):
    n = int((event or {}).get("n", 1000))
    return {"sum": sum(range(n)), "at": time.time()}
"""


# -- the platform -------------------------------------------------------------------------------------


class Stack:
    """A signed-in client of one running platform, and the resources this run created."""

    def __init__(self, web: str, email: str, project: str) -> None:
        self.web = web.rstrip("/")
        self.api = httpx.Client(base_url=f"{self.web}/api", timeout=300)
        r = self.api.post("/auth/dev/login", json={"email": email})
        r.raise_for_status()
        self.token = r.json()["token"]
        self.api.headers["Authorization"] = f"Bearer {self.token}"
        me = self.api.get("/me").json()
        self.org = me.get("org_id") or (me.get("org") or {}).get("id") or (me.get("user") or {}).get("org_id")
        if self.org:
            # Works when the address is in QSTUDIO_ADMINS (the soak needs a service, a function and a database).
            self.api.put(f"/admin/orgs/{self.org}/plan", json={"plan": "team"})
        self.project = project
        self.created: list[str] = []
        self.keys: list[str] = []

    def create(self, kind: str, name: str, spec: dict[str, Any]) -> dict[str, Any]:
        r = self.api.post("/v1/platform/resources", json={"project": self.project, "environment": "production", "kind": kind, "name": name, "spec": spec})
        if r.status_code == 409:
            found = [x for x in self.resources() if x["kind"] == kind and x["name"] == name]
            if found:
                return found[0]
        if r.status_code != 200:
            raise SystemExit(f"create {kind} {name}: {r.status_code} {r.text[:500]}")
        res = r.json()["resource"]
        self.created.append(res["id"])
        return dict(res)

    def resources(self) -> list[dict[str, Any]]:
        rows = self.api.get("/v1/platform/resources", params={"project": self.project}).json()
        return list(rows.get("resources", rows) if isinstance(rows, dict) else rows)

    def get(self, res_id: str) -> dict[str, Any]:
        return dict(self.api.get(f"/v1/platform/resources/{res_id}").json())

    def wait_ready(self, res_id: str, timeout_s: float = 600, until: Callable[[dict[str, Any]], bool] | None = None) -> dict[str, Any]:
        end = time.monotonic() + timeout_s
        res: dict[str, Any] = {}
        while time.monotonic() < end:
            res = self.get(res_id)
            if (until or (lambda x: x.get("phase") == "Ready"))(res):
                return res
            if res.get("phase") == "Failed":
                raise SystemExit(f"{res_id} failed: {json.dumps(res.get('conditions'))[:800]}")
            time.sleep(2)
        raise SystemExit(f"{res_id} not ready after {timeout_s:.0f} s: {res.get('phase')} {json.dumps(res.get('conditions'))[:800]}")

    def bundle(self, code: str) -> str:
        buf = io.BytesIO()
        with zipfile.ZipFile(buf, "w") as zf:
            zf.writestr("main.py", code)
        r = self.api.post("/v1/platform/functions/bundles", content=buf.getvalue(), headers={"content-type": "application/zip"})
        r.raise_for_status()
        return str(r.json()["id"])

    def s3(self, bucket: dict[str, Any]) -> Any:
        import boto3
        from botocore.config import Config

        policy = [{"effect": "allow", "actions": ["storage:*"], "resources": [f"bucket/{bucket['name']}", f"bucket/{bucket['name']}/*"]}]
        r = self.api.post("/v1/platform/keys", json={"name": f"reliability {uuid.uuid4().hex[:6]}", "policy": policy, "project": self.project})
        r.raise_for_status()
        key = r.json()
        self.keys.append(key["id"])
        endpoint = self.wait_ready(bucket["id"])["outputs"]["endpoint"]
        cfg = Config(s3={"addressing_style": "path"}, signature_version="s3v4", retries={"max_attempts": 1}, max_pool_connections=64)
        return boto3.client("s3", endpoint_url=endpoint, region_name="us-east-1", aws_access_key_id=key["access_key_id"], aws_secret_access_key=key["secret"], config=cfg)

    def cleanup(self) -> None:
        for res_id in reversed(self.created):
            res = self.api.get(f"/v1/platform/resources/{res_id}")
            if res.status_code != 200:
                continue
            name = res.json()["name"]
            if res.json()["kind"] == "bucket":
                self.api.delete(f"/v1/platform/storage/buckets/{res_id}", params={"force": "true"})
            elif res.json()["kind"] == "database":
                self.api.delete(f"/v1/platform/databases/{res_id}", params={"confirm": name, "final_backup": "false"})
            else:
                self.api.delete(f"/v1/platform/resources/{res_id}", params={"confirm": name})
        for key_id in self.keys:
            self.api.delete(f"/v1/platform/keys/{key_id}")


def timed(fn: Callable[[], Any]) -> tuple[float, str | None]:
    t0 = time.perf_counter()
    try:
        fn()
        return (time.perf_counter() - t0) * 1000, None
    except Exception as exc:  # noqa: BLE001 - every failure is counted with its reason
        return (time.perf_counter() - t0) * 1000, f"{type(exc).__name__}: {str(exc)[:200]}"


def check(r: httpx.Response) -> httpx.Response:
    if r.status_code >= 400:
        raise RuntimeError(f"HTTP {r.status_code}: {r.text[:200]}")
    return r


def pct(values: list[float], p: float) -> float | None:
    if not values:
        return None
    xs = sorted(values)
    k = max(0, min(len(xs) - 1, math.ceil(p / 100 * len(xs)) - 1))
    return round(xs[k], 1)


def stats_of(lat: list[float], errors: int, seconds: float) -> dict[str, Any]:
    return {
        "requests": len(lat) + errors,
        "errors": errors,
        "throughput_rps": round(len(lat) / seconds, 1) if seconds else None,
        "p50_ms": pct(lat, 50),
        "p95_ms": pct(lat, 95),
        "p99_ms": pct(lat, 99),
        "max_ms": round(max(lat), 1) if lat else None,
        "mean_ms": round(statistics.fmean(lat), 1) if lat else None,
    }


# -- host and stack samples ---------------------------------------------------------------------------


def docker(*args: str) -> str:
    return subprocess.run(["docker", *args], capture_output=True, text=True, timeout=120, check=False).stdout


def _bytes(text: str) -> float:
    units = {"B": 1, "KiB": 2**10, "MiB": 2**20, "GiB": 2**30, "kB": 1e3, "MB": 1e6, "GB": 1e9}
    text = text.strip()
    for u in sorted(units, key=len, reverse=True):
        if text.endswith(u):
            return float(text[: -len(u)]) * units[u]
    return float(text or 0)


def sample(compose_project: str) -> dict[str, Any]:
    """One minute's sample: each stack container's memory, CPU and open files; platform containers and networks."""
    out: dict[str, Any] = {"ts": time.time(), "containers": {}}
    lines = docker("stats", "--no-stream", "--format", "{{json .}}").splitlines()
    for line in lines:
        try:
            s = json.loads(line)
        except ValueError:
            continue
        name = s.get("Name", "")
        if not name.startswith(f"{compose_project}-"):
            continue
        mem = _bytes(s.get("MemUsage", "0B / 0B").split("/")[0])
        fds = docker("exec", name, "sh", "-c", "n=0; for p in /proc/[0-9]*; do n=$((n + $(ls $p/fd 2>/dev/null | wc -l))); done; echo $n").strip()
        out["containers"][name.removeprefix(f"{compose_project}-")] = {"mem_mb": round(mem / 2**20, 1), "cpu_pct": float(s.get("CPUPerc", "0%").rstrip("%") or 0), "pids": int(s.get("PIDs") or 0), "fds": int(fds) if fds.isdigit() else None}
    out["platform_containers"] = len(docker("ps", "-aq", "--filter", "label=qstudio.platform.managed=true").split())
    out["instance_containers"] = len(docker("ps", "-aq", "--filter", "label=qstudio.instance").split())
    nets = docker("network", "ls", "--format", "{{.Name}}").split()
    out["networks"] = {"total": len(nets), "project": sum(n.startswith("qsn-") for n in nets), "function": sum(n.startswith("qsf-") for n in nets)}
    out["volumes"] = len(docker("volume", "ls", "-q").split())
    try:
        with open("/proc/meminfo") as fh:
            mi = {ln.split(":")[0]: int(ln.split()[1]) for ln in fh}
        out["host_mem_available_mb"] = round(mi["MemAvailable"] / 1024)
        out["host_load1"] = os.getloadavg()[0]
    except OSError:
        pass
    return out


# -- soak ---------------------------------------------------------------------------------------------


def soak(args: argparse.Namespace) -> int:
    st = Stack(args.web, args.email, args.project)
    out = open(args.out, "a", buffering=1)  # noqa: SIM115 - kept open for the whole run

    def emit(kind: str, **data: Any) -> None:
        out.write(json.dumps({"ts": time.time(), "kind": kind, **data}) + "\n")

    emit("start", web=args.web, project=args.project, hours=args.hours)
    bucket = st.create("bucket", "soak-data", {})
    fn = st.create("function", "soak-fn", {"runtime": "python3.12", "code": st.bundle(FN_CODE), "handler": "main.handler", "memory_mb": 128, "cpus": 0.25, "timeout_s": 10})
    db = st.create("database", "soakdb", {"engine": "postgres", "size": "nano", "storage_gb": 1, "backups": {"schedule": None}})
    web = st.create("service", "soak-web", {"source": {"type": "image", "image": "python:3.12.15-slim", "command": ["python", "-m", "http.server", "8000"]}, "size": "nano", "ports": [{"port": 8000}], "health": {"path": "/", "timeout_s": 2}, "env": {"REV": "0"}})
    for r in (bucket, fn, db, web):
        st.wait_ready(r["id"], 900)
    s3 = st.s3(bucket)
    sql = f"/v1/platform/databases/{db['id']}/sql"
    check(st.api.post(sql, json={"statement": "CREATE TABLE IF NOT EXISTS soak (id bigserial PRIMARY KEY, at double precision, body text)", "mode": "write"}))
    emit("ready", resources={k: v["id"] for k, v in (("bucket", bucket), ("function", fn), ("database", db), ("service", web))})

    stop = time.monotonic() + args.hours * 3600
    minute = 0
    rows_written = 0
    while time.monotonic() < stop:
        t_minute = time.monotonic()
        lat: dict[str, list[float]] = {}
        errs: dict[str, list[str]] = {}

        def run(op: str, fn_: Callable[[], Any], lat: dict[str, list[float]] = lat, errs: dict[str, list[str]] = errs) -> None:
            ms, err = timed(fn_)
            (errs.setdefault(op, []).append(err) if err else lat.setdefault(op, []).append(ms))

        for i in range(args.calls):
            run("invoke", functools.partial(lambda n: check(st.api.post(f"/v1/platform/functions/{fn['id']}/invoke", json={"n": n})), 1000 + i))
            run("service_call", lambda: check(httpx.get(f"{st.web}/s/{web['id']}/", timeout=30)))
        for i in range(args.uploads):
            key = f"m{minute % 60:02d}/obj-{i}.bin"
            body = os.urandom(args.object_kb * 1024)
            run("upload", functools.partial(s3.put_object, Bucket="soak-data", Key=key, Body=body))
            run("download", functools.partial(lambda k: s3.get_object(Bucket="soak-data", Key=k)["Body"].read(), key))
        for _ in range(args.writes):
            run("db_write", lambda: check(st.api.post(sql, json={"statement": "INSERT INTO soak (at, body) VALUES (extract(epoch from now()), repeat('x', 512))", "mode": "write"})))
            rows_written += 1
        run("api_list", lambda: check(st.api.get("/v1/platform/resources", params={"project": args.project})))
        if minute % args.deploy_every == args.deploy_every - 1:
            # A rolling deploy of the service (a new revision) and a new function version.
            run("deploy_service", lambda: check(st.api.put(f"/v1/platform/resources/{web['id']}", json={"spec": {**web["spec"], "env": {"REV": str(minute)}}})))
            run("deploy_function", lambda: check(st.api.put(f"/v1/platform/resources/{fn['id']}", json={"spec": {**fn["spec"], "code": st.bundle(FN_CODE + f"\n# rev {minute}\n")}})))
        if minute % args.backup_every == args.backup_every - 1:
            run("backup", lambda: check(st.api.post(f"/v1/platform/databases/{db['id']}/backups", params={"wait": "true"})))
        ops = {op: stats_of(v, len(errs.get(op, [])), 0) for op, v in lat.items()} | {op: stats_of([], len(e), 0) for op, e in errs.items() if op not in lat}
        emit("ops", minute=minute, ops=ops, errors={op: e[:3] for op, e in errs.items()}, rows_written=rows_written)
        emit("sample", minute=minute, **sample(args.compose_project))
        minute += 1
        time.sleep(max(0.0, 60 - (time.monotonic() - t_minute)))

    # Final state: everything the run created is still there exactly once, and consistent.
    final: dict[str, Any] = {"resources": [{k: r.get(k) for k in ("kind", "name", "phase")} for r in st.resources()]}
    count = check(st.api.post(sql, json={"statement": "SELECT count(*) AS n FROM soak", "mode": "read"})).json()
    final["db_rows"] = count
    final["db_rows_written"] = rows_written
    final["objects"] = sum(len(page.get("Contents", [])) for page in s3.get_paginator("list_objects_v2").paginate(Bucket="soak-data"))
    final["backups"] = len(st.api.get(f"/v1/platform/databases/{db['id']}/backups").json())
    emit("end", **final)
    if not args.keep:
        for o in s3.list_objects_v2(Bucket="soak-data").get("Contents", []):
            s3.delete_object(Bucket="soak-data", Key=o["Key"])
        st.cleanup()
    out.close()
    return 0


def summarize(args: argparse.Namespace) -> int:
    rows = [json.loads(line) for line in open(args.file) if line.strip()]
    samples = [r for r in rows if r["kind"] == "sample"]
    ops = [r for r in rows if r["kind"] == "ops"]
    print(f"minutes: {len(ops)}; samples: {len(samples)}")
    totals: dict[str, dict[str, Any]] = {}
    for r in ops:
        for op, s in r["ops"].items():
            t = totals.setdefault(op, {"requests": 0, "errors": 0, "p95": []})
            t["requests"] += s["requests"]
            t["errors"] += s["errors"]
            if s["p95_ms"] is not None:
                t["p95"].append(s["p95_ms"])
    print("operation          requests  errors  median of per-minute p95 (ms)  worst minute p95 (ms)")
    for op, t in sorted(totals.items()):
        p = t["p95"]
        print(f"{op:18} {t['requests']:8}  {t['errors']:6}  {statistics.median(p) if p else '-':>29}  {max(p) if p else '-':>21}")
    if samples:
        first, last = samples[0], samples[-1]
        n = len(samples)
        q = max(1, n // 4)
        print("\ncontainer           mem MB first→last (first-quarter mean → last-quarter mean)   fds first→last   cpu % mean")
        for name in sorted(first["containers"]):
            series = [s["containers"].get(name) for s in samples if s["containers"].get(name)]
            if not series:
                continue
            m = [x["mem_mb"] for x in series]
            f = [x["fds"] for x in series if x["fds"] is not None]
            c = [x["cpu_pct"] for x in series]
            print(f"{name:18} {m[0]:7.1f} → {m[-1]:7.1f} ({statistics.fmean(m[:q]):7.1f} → {statistics.fmean(m[-q:]):7.1f})   {f[0] if f else '-'} → {f[-1] if f else '-'}   {statistics.fmean(c):6.1f}")
        for key in ("platform_containers", "volumes"):
            print(f"{key}: {first.get(key)} → {last.get(key)} (max {max(s.get(key, 0) for s in samples)})")
        print(f"networks: {first['networks']} → {last['networks']}")
        print(f"host MemAvailable MB: {first.get('host_mem_available_mb')} → {last.get('host_mem_available_mb')}")
    end = [r for r in rows if r["kind"] == "end"]
    if end:
        print("\nend:", json.dumps(end[-1])[:1500])
    return 0


# -- load ---------------------------------------------------------------------------------------------


def load(args: argparse.Namespace) -> int:
    st = Stack(args.web, args.email, args.project)
    try:
        if args.target == "api":
            client = httpx.Client(base_url=f"{st.web}/api", headers={"Authorization": f"Bearer {st.token}"}, timeout=60, limits=httpx.Limits(max_connections=args.concurrency * 2))

            def one(i: int) -> None:
                check(client.get("/v1/platform/resources", params={"project": args.project}) if i % 2 else client.get("/health"))

        elif args.target == "storage":
            bucket = st.create("bucket", "load-data", {})
            s3 = st.s3(bucket)
            body = os.urandom(args.object_kb * 1024)
            for i in range(64):
                s3.put_object(Bucket="load-data", Key=f"seed-{i}", Body=body)

            def one(i: int) -> None:
                if i % 2:
                    s3.put_object(Bucket="load-data", Key=f"k-{i % 256}", Body=body)
                else:
                    s3.get_object(Bucket="load-data", Key=f"seed-{i % 64}")["Body"].read()

        elif args.target == "functions":
            fn = st.create("function", "load-fn", {"runtime": "python3.12", "code": st.bundle(FN_CODE), "handler": "main.handler", "memory_mb": 128, "cpus": 0.5, "timeout_s": 10, "concurrency": {"reserved": 0, "max": args.concurrency}})
            st.wait_ready(fn["id"], 900)
            client = httpx.Client(base_url=f"{st.web}/api", headers={"Authorization": f"Bearer {st.token}"}, timeout=60, limits=httpx.Limits(max_connections=args.concurrency * 2))
            for _ in range(3):
                check(client.post(f"/v1/platform/functions/{fn['id']}/invoke", json={"n": 10}))

            def one(i: int) -> None:
                check(client.post(f"/v1/platform/functions/{fn['id']}/invoke", json={"n": 1000}))

        else:
            raise SystemExit(f"unknown target {args.target}")

        lat: list[float] = []
        errors: list[str] = []
        lock = threading.Lock()
        counter = iter(range(10**9))
        end = time.monotonic() + args.seconds

        def worker() -> None:
            while time.monotonic() < end:
                i = next(counter)
                ms, err = timed(lambda: one(i))
                with lock:
                    (errors.append(err) if err else lat.append(ms))

        t0 = time.monotonic()
        with ThreadPoolExecutor(args.concurrency) as pool:
            for _ in range(args.concurrency):
                pool.submit(worker)
        took = time.monotonic() - t0
        result = {"target": args.target, "concurrency": args.concurrency, "seconds": round(took, 1), **stats_of(lat, len(errors), took), "error_samples": sorted(set(errors))[:5]}
        print(json.dumps(result))
        if args.out:
            with open(args.out, "a") as fh:
                fh.write(json.dumps({"ts": time.time(), **result}) + "\n")
    finally:
        if not args.keep:
            if args.target == "storage":
                try:
                    for o in s3.list_objects_v2(Bucket="load-data").get("Contents", []):
                        s3.delete_object(Bucket="load-data", Key=o["Key"])
                except Exception:  # noqa: BLE001
                    pass
            st.cleanup()
    return 0


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    sub = ap.add_subparsers(dest="cmd", required=True)
    for name in ("soak", "load"):
        p = sub.add_parser(name)
        p.add_argument("--web", default=os.environ.get("QSTUDIO_WEB", "http://localhost:8080"))
        p.add_argument("--email", default=f"reliability-{uuid.uuid4().hex[:6]}@example.com")
        p.add_argument("--project", default=f"{name}{random.randint(1000, 9999)}")
        p.add_argument("--keep", action="store_true")
        p.add_argument("--object-kb", type=int, default=4)
        p.add_argument("--out")
    s = sub.choices["soak"]
    s.add_argument("--compose-project", default="qstudio")
    s.add_argument("--hours", type=float, default=2.0)
    s.add_argument("--calls", type=int, default=20, help="function invocations and service calls per minute (each)")
    s.add_argument("--uploads", type=int, default=5, help="objects uploaded (and read back) per minute")
    s.add_argument("--writes", type=int, default=10, help="database inserts per minute")
    s.add_argument("--deploy-every", type=int, default=10, help="minutes between rolling deploys of the service and the function")
    s.add_argument("--backup-every", type=int, default=15, help="minutes between database backups")
    lo = sub.choices["load"]
    lo.add_argument("--target", choices=("api", "storage", "functions"), required=True)
    lo.add_argument("--concurrency", type=int, default=8)
    lo.add_argument("--seconds", type=float, default=60)
    sm = sub.add_parser("summarize")
    sm.add_argument("file")
    args = ap.parse_args()
    if args.cmd == "soak" and not args.out:
        raise SystemExit("soak needs --out <file.jsonl>")
    return {"soak": soak, "load": load, "summarize": summarize}[args.cmd](args)


if __name__ == "__main__":
    sys.exit(main())
