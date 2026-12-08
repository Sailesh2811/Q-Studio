"""Locust load and soak profiles for Qaulium Studio (Phase 2.5 M7). Locust is MIT-licensed; not a dependency of
the repository (install it where you run the load: ``uv tool install locust`` or ``pipx install locust``).

    # load: 20 users for 2 minutes against staging (the API's private URL or the public /api)
    locust -f tests/load/locustfile.py --host https://studio-staging.example/api --headless -u 20 -r 2 -t 2m \\
        --csv load --html load.html
    # soak: few users for an hour, longer think times
    QSTUDIO_LOAD_PROFILE=soak locust -f tests/load/locustfile.py --host ... --headless -u 5 -r 1 -t 60m --csv soak

Same mix as ``tests/load/driver.py`` (the stdlib fallback used on the laptop, docs/release/LOAD_AND_SOAK.md):
reads (projects, the template catalogue, recent runs, backends, me), simulator runs of template workflows (POST
/runs with checks, then GET /runs/{id} every second until the run ends). Sign-in: ``QSTUDIO_LOAD_AUTH=dev``
(default; the server runs QSTUDIO_AUTH=dev, staging only) gives each user its own account; ``bearer`` uses
``QSTUDIO_LOAD_TOKEN`` (a Supabase access token of a test account on staging); ``off`` sends no credential.

Run timelines (created, queued, started, finished) are appended as JSON lines to ``QSTUDIO_LOAD_RUNS``
(default ``load-runs.jsonl``), so ``scripts/slo_report.py --load load-runs.jsonl --locust-csv load_stats.csv``
can compute run start p95 (cold and warm) and the queue wait.
"""

from __future__ import annotations

import json
import os
import random
import sys
import threading
import time
from pathlib import Path

from locust import HttpUser, between, events, task  # type: ignore[import-not-found]

sys.path.insert(0, str(Path(__file__).resolve().parent))
from driver import READS, TERMINAL, templates  # noqa: E402

PROFILE = os.environ.get("QSTUDIO_LOAD_PROFILE", "load")
AUTH = os.environ.get("QSTUDIO_LOAD_AUTH", "dev")
TEMPLATES = templates([x for x in os.environ.get("QSTUDIO_LOAD_TEMPLATES", "").split(",") if x] or None)
RUNS_OUT = Path(os.environ.get("QSTUDIO_LOAD_RUNS", "load-runs.jsonl"))
_lock = threading.Lock()


def _record(rec: dict) -> None:
    with _lock, RUNS_OUT.open("a") as f:
        f.write(json.dumps(rec, separators=(",", ":")) + "\n")


@events.test_start.add_listener
def _meta(environment, **_kw):  # noqa: ANN001, ANN202
    _record({"type": "meta", "t": time.time(), "base": environment.host, "profile": PROFILE, "templates": [t["id"] for t in TEMPLATES], "tool": "locust"})


class StudioUser(HttpUser):
    wait_time = between(2, 6) if PROFILE == "soak" else between(0.5, 2)

    def on_start(self) -> None:
        if AUTH == "dev":
            r = self.client.post("/auth/dev/login", json={"email": f"locust-{random.getrandbits(40):x}@example.com"}, name="POST /auth/dev/login")
            body = r.json()
            self.client.headers["Authorization"] = f"Bearer {body.get('token') or body.get('access_token')}"
        elif AUTH == "bearer":
            self.client.headers["Authorization"] = f"Bearer {os.environ['QSTUDIO_LOAD_TOKEN']}"

    @task(70)
    def browse(self) -> None:
        name, path = random.choice(READS)
        self.client.get(path, name=name)

    @task(15 if PROFILE == "load" else 10)
    def start_and_poll(self) -> None:
        t = random.choice(TEMPLATES)
        r = self.client.post("/runs", json={"graph": t["graph"], "backends": [t["backend"]], "checks": True}, name="POST /runs")
        if r.status_code != 200:
            _record({"type": "run", "template": t["id"], "refused": True, "status_code": r.status_code, "t": time.time()})
            return
        run_id = r.json()["run_id"]
        rec: dict = {}
        deadline = time.time() + 180
        while time.time() < deadline:
            time.sleep(1.0)
            p = self.client.get(f"/runs/{run_id}", name="GET /runs/{id}")
            if p.status_code == 200:
                rec = p.json()
                if rec.get("status") in TERMINAL:
                    break
        queued = next((e.get("ts") for e in rec.get("events") or [] if isinstance(e, dict) and e.get("type") == "queued"), None)
        _record({"type": "run", "run_id": run_id, "template": t["id"], "status": rec.get("status") or "unknown", "created": rec.get("created"), "queued": queued,
                 "started": rec.get("started"), "finished": rec.get("finished"), "cached": bool(rec.get("cached_from")), "error": (rec.get("error") or "")[:200] or None})
