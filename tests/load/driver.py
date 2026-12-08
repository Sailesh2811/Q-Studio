"""Load and soak driver without Locust (Phase 2.5 M7): threads + httpx, the same mix as ``locustfile.py``.

Locust (MIT) is the chosen tool; this is the fallback for a machine where it is not installed (no network to
install it). Each simulated user signs in (``QSTUDIO_AUTH=dev``: its own account and org) or uses the local
user (``QSTUDIO_AUTH=off``), then loops: browse (reads), start a simulator run of a template workflow and poll it
until it ends, think. Every request is one JSON line in ``--out``; every run's timeline (created, queued,
started, finished) is one line at its end; with ``--watch name=pid`` the resident memory of those processes is
sampled every ``--sample-s`` seconds (the soak). ``scripts/slo_report.py --load <out>`` turns the file into the
SLO table.

    python tests/load/driver.py --base http://127.0.0.1:8931 --users 20 --duration 120 --out load.jsonl
    python tests/load/driver.py --base http://127.0.0.1:8931 --profile soak --users 5 --duration 600 \\
        --watch api=12345 --out soak.jsonl

Mix (weights per action): reads 70 (projects, the template catalogue, recent runs, backends, me), a run start 15
(POST /runs with checks, a template graph on its first simulator backend, then GET /runs/{id} every second),
an idle think of 0.5-2 s between actions. The soak profile uses the same mix with longer think times.

Scenarios (``--scenario``; the default ``mix`` is the above):

* ``nominal`` (owner decision 5): the numbers come from ``config/slo.yaml`` (``--config``): ``nominal_load.users``
  signed-in users (the seeded accounts ``load-seed-NNN@example.com`` of ``scripts/seed_load_dataset.py``, or bearer
  tokens), the realistic read mix ``READ_MIX`` paced to ``read_rps`` requests/s in all for ``duration_s``, a keeper
  that holds ``runs_in_queue`` simulator runs queued or running throughout; then the burst: ``burst.multiplier`` x
  the rate for ``burst.duration_s``. Every request line says its ``phase`` (nominal, burst); the first request of
  the test is marked ``cold`` (excluded: the first request after a cold start). No file download is in the mix.
  ``--quick`` shortens only the two durations (``quick:`` in the config) and is written in the file: a quick run is
  never the measured result.
* ``throughput`` (owner decision 2): ``--users`` users start simulator runs back to back (no reads, no think), so
  the queue never empties; ``scripts/slo_report.py --load FILE --throughput`` turns the finished runs into worker
  throughput (runs/minute) and the queue cap it implies (throughput x the 10 s wait target).

    python tests/load/driver.py --base http://127.0.0.1:8950 --scenario nominal --out nominal.jsonl [--quick]
    python tests/load/driver.py --base http://127.0.0.1:8950 --scenario throughput --users 8 --duration 120 --out thr.jsonl
"""

from __future__ import annotations

import argparse
import json
import os
import random
import sys
import threading
import time
from pathlib import Path
from typing import Any

import httpx

ROOT = Path(__file__).resolve().parents[2]
READS = [("GET /v1/projects", "/v1/projects"), ("GET /v1/marketplace", "/v1/marketplace?kind=template"), ("GET /runs", "/runs?limit=20"), ("GET /backends", "/backends"), ("GET /me", "/me")]
SIMULATORS = ("aer_shots", "aer_statevector", "menos", "pennylane_default", "qiskit_statevector")
TERMINAL = ("succeeded", "failed", "cancelled", "blocked", "paused")
#: The nominal load's read mix (weights sum to 100): what a signed-in person's pages ask for. ``{run}`` is one of
#: the account's own runs (from its first GET /runs). No file download (excluded from the read target).
READ_MIX = [
    ("GET /runs", 25), ("GET /runs/{id}", 20), ("GET /v1/artifacts?run_id", 15), ("GET /v1/projects", 15),
    ("GET /me", 10), ("GET /v1/marketplace", 10), ("GET /backends", 5),
]
READ_PATHS = {
    "GET /runs": "/runs?limit=20", "GET /runs/{id}": "/runs/{run}", "GET /v1/artifacts?run_id": "/v1/artifacts?run_id={run}&limit=50",
    "GET /v1/projects": "/v1/projects", "GET /me": "/me", "GET /v1/marketplace": "/v1/marketplace?kind=template", "GET /backends": "/backends",
}
SEED_EMAIL = "load-seed-{:03d}@example.com"


def nominal_plan(config: Path, quick: bool = False) -> dict[str, Any]:
    """The nominal-load test's numbers from ``config/slo.yaml``; ``quick`` shortens only the durations."""
    import yaml

    cfg = yaml.safe_load(Path(config).read_text()) or {}
    n, b, q = cfg["nominal_load"], cfg["burst"], cfg.get("quick") or {}
    return {
        "users": int(n["users"]), "read_rps": float(n["read_rps"]), "runs_in_queue": int(n["runs_in_queue"]),
        "duration_s": float(q.get("duration_s", 120)) if quick else float(n["duration_s"]),
        "burst_rps": float(n["read_rps"]) * float(b["multiplier"]),
        "burst_s": float(q.get("burst_duration_s", 20)) if quick else float(b["duration_s"]), "quick": quick,
    }


def templates(names: list[str] | None = None, max_qubits: int = 8) -> list[dict[str, Any]]:
    """Template workflows (``templates/workflows``) small enough for a laptop, each with a simulator backend."""
    out = []
    for p in sorted((ROOT / "templates" / "workflows").glob("*.qstudio.json")):
        doc = json.loads(p.read_text())
        if names and doc.get("id") not in names:
            continue
        backend = next((b for b in doc.get("backends") or [] if b in SIMULATORS), None)
        if backend and int(doc.get("qubits") or 0) <= max_qubits and doc.get("graph"):
            out.append({"id": doc["id"], "graph": doc["graph"], "backend": backend})
    return out


class Recorder:
    def __init__(self, path: Path) -> None:
        self.f = path.open("w")
        self.lock = threading.Lock()

    def write(self, rec: dict[str, Any]) -> None:
        with self.lock:
            self.f.write(json.dumps(rec, separators=(",", ":")) + "\n")
            self.f.flush()

    def close(self) -> None:
        self.f.close()


def rss_kb(pid: int) -> int | None:
    try:
        for line in Path(f"/proc/{pid}/status").read_text().splitlines():
            if line.startswith("VmRSS:"):
                return int(line.split()[1])
    except OSError:
        return None
    return None


class Phase:
    """The test's current phase (nominal, burst) and whether the first request was sent (the cold one)."""

    def __init__(self) -> None:
        self.name = "load"
        self.lock = threading.Lock()
        self.cold_sent = False

    def first(self) -> bool:
        with self.lock:
            if self.cold_sent:
                return False
            self.cold_sent = True
            return True


class User(threading.Thread):
    def __init__(self, n: int, args: argparse.Namespace, rec: Recorder, stop: threading.Event, tpl: list[dict[str, Any]], phase: Phase | None = None) -> None:
        super().__init__(name=f"user-{n}", daemon=True)
        self.n, self.args, self.rec, self.stop, self.tpl = n, args, rec, stop, tpl
        self.phase = phase or Phase()
        self.rand = random.Random(args.seed + n)
        self.client = httpx.Client(base_url=args.base, timeout=30.0)
        self.run_ids: list[str] = []

    def call(self, kind: str, name: str, method: str, path: str, **kw: Any) -> httpx.Response | None:
        cold = self.phase.first()
        t0 = time.perf_counter()
        status: int | str
        try:
            r = self.client.request(method, path, **kw)
            status = r.status_code
        except httpx.HTTPError as exc:
            r, status = None, type(exc).__name__
        line = {"type": "req", "t": time.time(), "user": self.n, "kind": kind, "name": name, "status": status, "ms": round((time.perf_counter() - t0) * 1000, 2), "phase": self.phase.name, "request_id": r.headers.get("X-Request-Id") if r is not None else None}
        if cold:
            line["cold"] = True
        self.rec.write(line)
        return r

    def sign_in(self) -> None:
        if self.args.auth == "bearer":
            tokens = [t.strip() for t in (os.environ.get("QSTUDIO_LOAD_TOKENS") or "").split(",") if t.strip()]
            if not tokens:
                raise SystemExit("--auth bearer needs QSTUDIO_LOAD_TOKENS (comma list of the test accounts' access tokens)")
            self.client.headers["Authorization"] = f"Bearer {tokens[self.n % len(tokens)]}"
            return
        if self.args.auth != "dev":
            return
        email = SEED_EMAIL.format(self.n) if self.args.scenario == "nominal" else f"load-{self.args.tag}-{self.n}@example.com"
        r = self.call("auth", "POST /auth/dev/login", "POST", "/auth/dev/login", json={"email": email, "name": f"Load {self.n}"})
        if r is None or r.status_code != 200:
            raise SystemExit(f"user {self.n}: dev sign-in failed ({None if r is None else r.status_code}); start the server with QSTUDIO_AUTH=dev")
        body = r.json()
        token = body.get("token") or body.get("access_token")
        self.client.headers["Authorization"] = f"Bearer {token}"

    def run_once(self, poll_s: float = 1.0) -> None:
        t = self.rand.choice(self.tpl)
        r = self.call("start", "POST /runs", "POST", "/runs", json={"graph": t["graph"], "backends": [t["backend"]], "checks": True, "no_cache": self.args.no_cache})
        if r is None or r.status_code != 200:
            self.rec.write({"type": "run", "template": t["id"], "refused": True, "status_code": None if r is None else r.status_code, "detail": None if r is None else r.text[:200], "t": time.time()})
            return
        run_id = r.json()["run_id"]
        deadline = time.time() + self.args.run_timeout
        rec: dict[str, Any] = {}
        while time.time() < deadline and not self.stop.is_set():
            time.sleep(poll_s)
            p = self.call("poll", "GET /runs/{id}", "GET", f"/runs/{run_id}")
            if p is not None and p.status_code == 200:
                rec = p.json()
                if rec.get("status") in TERMINAL:
                    break
        events = rec.get("events") or []
        queued = next((e.get("ts") for e in events if isinstance(e, dict) and e.get("type") == "queued"), None)
        self.rec.write({
            "type": "run", "run_id": run_id, "template": t["id"], "backend": t["backend"], "status": rec.get("status") or "unknown",
            "created": rec.get("created"), "queued": queued, "started": rec.get("started"), "finished": rec.get("finished"),
            "cached": bool(rec.get("cached_from")), "error": (rec.get("error") or "")[:200] or None, "request_id": r.headers.get("X-Request-Id"), "phase": self.phase.name,
        })

    def read_once(self) -> None:
        """One read of the nominal mix (READ_MIX)."""
        name = self.rand.choices([n for n, _ in READ_MIX], weights=[w for _, w in READ_MIX])[0]
        if "{run}" in READ_PATHS[name] and not self.run_ids:
            name = "GET /runs"
        path = READ_PATHS[name].replace("{run}", self.rand.choice(self.run_ids) if self.run_ids else "")
        r = self.call("read", name, "GET", path)
        if name == "GET /runs" and r is not None and r.status_code == 200 and not self.run_ids:
            self.run_ids = [x["id"] for x in r.json() if isinstance(x, dict) and x.get("id")][:20]

    def run(self) -> None:
        try:
            self.sign_in()
        except SystemExit as exc:
            print(exc, file=sys.stderr)
            return
        if self.args.scenario == "nominal":
            # Paced reads: each user waits users/rate seconds on average (all users together make the rate).
            # Open loop: the next read is due a paced interval after the last one was SENT, so a slow answer
            # does not lower the offered rate (it only delays this user's next read until the answer is in).
            while not self.stop.is_set():
                t0 = time.monotonic()
                self.read_once()
                mean = self.args.users / max(0.01, self.args.rate_now())
                self.stop.wait(max(0.0, self.rand.uniform(0.5 * mean, 1.5 * mean) - (time.monotonic() - t0)))
            return
        if self.args.scenario == "throughput":
            while not self.stop.is_set():
                self.run_once(poll_s=0.25)
            return
        think = (2.0, 6.0) if self.args.profile == "soak" else (0.5, 2.0)
        while not self.stop.is_set():
            if self.rand.random() < self.args.run_share:
                self.run_once()
            else:
                name, path = self.rand.choice(READS)
                self.call("read", name, "GET", path)
            self.stop.wait(self.rand.uniform(*think))


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--base", required=True, help="the API, e.g. http://127.0.0.1:8931 (no /api prefix: straight to the API)")
    ap.add_argument("--users", type=int, default=10)
    ap.add_argument("--spawn-rate", type=float, default=2.0, help="users started per second")
    ap.add_argument("--duration", type=float, default=120, help="seconds of load after the last user started")
    ap.add_argument("--profile", choices=("load", "soak"), default="load")
    ap.add_argument("--run-share", type=float, default=None, help="share of actions that start a run (default 0.15 load, 0.10 soak)")
    ap.add_argument("--templates", default="", help="comma list of template ids (default: every template of at most 8 qubits with a simulator)")
    ap.add_argument("--auth", choices=("dev", "off"), default="dev")
    ap.add_argument("--no-cache", action="store_true", help="recompute every run (default: identical runs may be served from the cache)")
    ap.add_argument("--run-timeout", type=float, default=180)
    ap.add_argument("--watch", action="append", default=[], help="name=pid of a process whose RSS to sample (repeatable)")
    ap.add_argument("--sample-s", type=float, default=15)
    ap.add_argument("--seed", type=int, default=7)
    ap.add_argument("--tag", default=str(os.getpid()))
    ap.add_argument("--out", required=True)
    ap.add_argument("--scenario", choices=("mix", "nominal", "throughput"), default="mix")
    ap.add_argument("--config", type=Path, default=ROOT / "config" / "slo.yaml", help="the nominal load's numbers (scenario nominal)")
    ap.add_argument("--quick", action="store_true", help="nominal: shorter phases (config quick:); laptop smoke only, never the measured result")
    ap.add_argument("--auth-bearer", dest="auth", action="store_const", const="bearer", help="sign in with QSTUDIO_LOAD_TOKENS (staging test accounts)")
    args = ap.parse_args(argv)
    if args.scenario == "nominal":
        return nominal(args)
    if args.run_share is None:
        args.run_share = 0.10 if args.profile == "soak" else 0.15
    tpl = templates([x for x in args.templates.split(",") if x] or None)
    if not tpl:
        print("no template workflow with a simulator backend found", file=sys.stderr)
        return 2
    rec = Recorder(Path(args.out))
    stop = threading.Event()
    watch = [(name, int(pid)) for name, pid in (w.split("=", 1) for w in args.watch)]
    t_start = time.time()
    rec.write({"type": "meta", "t": t_start, "scenario": args.scenario, "base": args.base, "users": args.users, "duration": args.duration, "profile": args.profile, "run_share": args.run_share, "templates": [t["id"] for t in tpl], "auth": args.auth, "no_cache": args.no_cache, "nproc": os.cpu_count()})

    def sampler() -> None:
        while not stop.is_set():
            for name, pid in watch:
                rec.write({"type": "rss", "t": time.time(), "name": name, "pid": pid, "rss_kb": rss_kb(pid)})
            stop.wait(args.sample_s)

    if watch:
        threading.Thread(target=sampler, daemon=True).start()
    users = []
    for n in range(args.users):
        u = User(n, args, rec, stop, tpl)
        u.start()
        users.append(u)
        time.sleep(1.0 / max(args.spawn_rate, 0.01))
    time.sleep(args.duration)
    stop.set()
    for u in users:
        u.join(timeout=args.run_timeout + 5)
    if watch:
        for name, pid in watch:
            rec.write({"type": "rss", "t": time.time(), "name": name, "pid": pid, "rss_kb": rss_kb(pid)})
    rec.write({"type": "end", "t": time.time(), "elapsed_s": round(time.time() - t_start, 1)})
    rec.close()
    print(f"wrote {args.out} ({round(time.time() - t_start)} s)")
    return 0


def nominal(args: argparse.Namespace) -> int:
    """The nominal-load test (config/slo.yaml): nominal phase, then the burst, with the run keeper throughout."""
    plan = nominal_plan(args.config, args.quick)
    tpl = templates([x for x in args.templates.split(",") if x] or None)
    if not tpl:
        print("no template workflow with a simulator backend found", file=sys.stderr)
        return 2
    args.users = plan["users"]
    rate = {"now": plan["read_rps"]}
    args.rate_now = lambda: rate["now"]
    phase = Phase()
    phase.name = "nominal"
    rec = Recorder(Path(args.out))
    stop, keeper_stop = threading.Event(), threading.Event()
    t_start = time.time()
    rec.write({"type": "meta", "t": t_start, "scenario": "nominal", "base": args.base, **plan, "templates": [t["id"] for t in tpl], "auth": args.auth, "nproc": os.cpu_count(),
               "config": str(args.config), "label": "QUICK (shortened durations): not the measured result" if plan["quick"] else "full durations"})
    watch = [(name, int(pid)) for name, pid in (w.split("=", 1) for w in args.watch)]

    def sampler() -> None:
        while not stop.is_set():
            for name, pid in watch:
                rec.write({"type": "rss", "t": time.time(), "name": name, "pid": pid, "rss_kb": rss_kb(pid)})
            stop.wait(args.sample_s)

    if watch:
        threading.Thread(target=sampler, daemon=True).start()
    # The keeper: its own account holds runs_in_queue simulator runs queued or running for the whole test.
    keepers = []
    for k in range(plan["runs_in_queue"]):
        # no_cache: a run served from the cache ends at once and would not hold a queue slot.
        kargs = argparse.Namespace(**{**vars(args), "scenario": "keeper", "no_cache": True})
        u = User(10_000 + k, kargs, rec, keeper_stop, tpl, phase)
        u.sign_in = (lambda u=u: _keeper_sign_in(u, args))  # type: ignore[method-assign]
        u.run = (lambda u=u: _keep(u))  # type: ignore[method-assign]
        u.start()
        keepers.append(u)
    users = []
    for n in range(plan["users"]):
        u = User(n, args, rec, stop, tpl, phase)
        u.start()
        users.append(u)
        time.sleep(1.0 / max(args.spawn_rate, 0.01))
    rec.write({"type": "phase", "t": time.time(), "phase": "nominal", "rps": plan["read_rps"]})
    time.sleep(plan["duration_s"])
    phase.name = "burst"
    rate["now"] = plan["burst_rps"]
    rec.write({"type": "phase", "t": time.time(), "phase": "burst", "rps": plan["burst_rps"]})
    time.sleep(plan["burst_s"])
    stop.set()
    keeper_stop.set()
    for u in [*users, *keepers]:
        u.join(timeout=args.run_timeout + 5)
    for name, pid in watch:
        rec.write({"type": "rss", "t": time.time(), "name": name, "pid": pid, "rss_kb": rss_kb(pid)})
    rec.write({"type": "end", "t": time.time(), "elapsed_s": round(time.time() - t_start, 1)})
    rec.close()
    print(f"wrote {args.out} ({round(time.time() - t_start)} s){' QUICK' if plan['quick'] else ''}")
    return 0


def _keeper_sign_in(u: User, args: argparse.Namespace) -> None:
    if args.auth == "dev":
        r = u.call("auth", "POST /auth/dev/login", "POST", "/auth/dev/login", json={"email": f"load-keeper-{u.n}@example.com"})
        if r is None or r.status_code != 200:
            raise SystemExit("keeper: dev sign-in failed")
        u.client.headers["Authorization"] = f"Bearer {r.json().get('token')}"
    elif args.auth == "bearer":
        User.sign_in(u)


def _keep(u: User) -> None:
    try:
        _keeper_sign_in(u, u.args)
    except SystemExit as exc:
        print(exc, file=sys.stderr)
        return
    while not u.stop.is_set():
        u.run_once(poll_s=0.5)


if __name__ == "__main__":
    raise SystemExit(main())
