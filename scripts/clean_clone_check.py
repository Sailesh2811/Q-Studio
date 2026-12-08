"""The user path on a running platform, through its HTTP API (used by scripts/clean_clone_test.sh).

    uv run python scripts/clean_clone_check.py http://localhost:8080

account → project → a workflow built from nodes → run it → deploy that workflow →
call the instance's API with a key → deploy a second version → roll back to the
first → destroy. Every step prints what it did and how long it took; the first
failing step stops the script with exit status 1. Everything it creates is removed
at the end (the project is moved to the trash, the instance destroyed).

CLEAN_CLONE_INSTANCES (optional): a file to which each created instance id is
appended, so the shell wrapper can remove leftover containers after a failure.
"""

from __future__ import annotations

import json
import os
import sys
import time
import uuid
from collections.abc import Iterator
from contextlib import contextmanager
from typing import Any

import httpx

#: A workflow built from nodes (not a template): a 3-qubit GHZ circuit block and a readout.
GRAPH: dict[str, Any] = {
    "schema": "qstudio-graph/v0.3",
    "name": "Clean-clone GHZ",
    "nodes": [
        {
            "id": "ghz",
            "type": "circuit_block",
            "params": {"num_qubits": 3, "ops": [{"op": "h", "q": [0]}, {"op": "cx", "q": [0, 1]}, {"op": "cx", "q": [1, 2]}]},
            "position": {"x": 100, "y": 120},
        },
        {"id": "m", "type": "measure", "params": {"shots": 512}, "position": {"x": 420, "y": 120}},
    ],
    "edges": [{"id": "ghz.out->m.in", "source": "ghz", "sourcePort": "out", "target": "m", "targetPort": "in"}],
}

results: list[tuple[str, float]] = []


@contextmanager
def step(name: str) -> Iterator[None]:
    t0 = time.perf_counter()
    print(f"-- {name}", flush=True)
    try:
        yield
    except Exception as exc:
        print(f"FAILED at '{name}': {exc}", flush=True)
        raise
    dt = time.perf_counter() - t0
    results.append((name, dt))
    print(f"   ok ({dt:.1f} s)", flush=True)


def ok(r: httpx.Response, *codes: int) -> Any:
    if r.status_code not in (codes or (200, 201)):
        raise AssertionError(f"{r.request.method} {r.request.url.path} → {r.status_code}: {r.text[:500]}")
    return r.json() if r.content else None


def follow(api: httpx.Client, inst_id: str, dep_id: str) -> tuple[str, list[Any], dict[str, Any]]:
    """The deployment's build log as it streams, until it is live or failed."""
    log: list[Any] = []
    with api.stream("GET", f"/v1/instances/{inst_id}/deployments/{dep_id}/events", timeout=900) as r:
        event = "log"
        for line in r.iter_lines():
            if line.startswith("event: "):
                event = line[7:]
            elif line.startswith("data: "):
                data = json.loads(line[6:])
                if event == "status":
                    return data["status"], log, data
                log.append(data)
    raise AssertionError(f"the build stream ended without a status: {log[-20:]}")


def main(base: str) -> int:
    base = base.rstrip("/")
    api = httpx.Client(base_url=f"{base}/api", timeout=180)
    record = os.environ.get("CLEAN_CLONE_INSTANCES")
    project_id = inst_id = None
    try:
        with step("account"):
            mode = ok(api.get("/auth/config"))["mode"]
            if mode == "dev":
                login = ok(api.post("/auth/dev/login", json={"email": f"clean-clone-{uuid.uuid4().hex[:6]}@example.com"}))
                api.headers["Authorization"] = f"Bearer {login['token']}"
                print(f"   QSTUDIO_AUTH=dev: signed in as {login.get('email')}")
            elif mode == "off":
                print("   QSTUDIO_AUTH=off (the .env.example default): the single local user, no account to create")
            else:
                raise AssertionError(f"QSTUDIO_AUTH={mode}: needs an identity provider, not scriptable here")
            me = ok(api.get("/me"))
            print(f"   user {me.get('user_id')} in org {me.get('org_id')}")

        with step("create a project"):
            project = ok(api.post("/v1/projects", json={"name": f"Clean clone {time.strftime('%H%M%S')}"}), 200, 201)
            project_id = project["id"]

        with step("build a workflow from nodes and save it"):
            wf = ok(api.post(f"/v1/projects/{project_id}/workflows", json={"name": GRAPH["name"], "doc": {"graph": GRAPH}}), 200, 201)
            stored = ok(api.get(f"/v1/projects/{project_id}/workflows/{wf['id']}"))
            assert [n["type"] for n in stored["doc"]["graph"]["nodes"]] == ["circuit_block", "measure"], stored

        with step("run it (MENOS, with the automated checks)"):
            run = ok(api.post("/runs", json={"graph": GRAPH, "backends": ["menos"], "conditions": {"menos": {"seed": 7}}, "workflow": {"id": wf["id"], "name": GRAPH["name"], "project_id": project_id}, "checks": True}))
            run_id = run["run_id"]
            rec: dict[str, Any] = {}
            for _ in range(300):
                rec = ok(api.get(f"/runs/{run_id}"))
                if rec["status"] in ("succeeded", "failed", "cancelled", "blocked"):
                    break
                time.sleep(0.5)
            assert rec["status"] == "succeeded", f"run {run_id}: {rec['status']} {rec.get('error')}"
            counts = json.dumps({k: v for k, v in rec.items() if k not in ("graph", "ir", "events")})
            assert "000" in counts and "111" in counts, f"a GHZ state measures 000 and 111 only: {counts[:300]}"

        with step("deploy that workflow as an instance"):
            inst = ok(api.post("/v1/instances", json={"graph": GRAPH, "name": "clean-clone", "workflow_name": GRAPH["name"], "backend": "menos"}))
            inst_id = inst["id"]
            if record:
                with open(record, "a", encoding="utf-8") as f:
                    f.write(inst_id + "\n")
            v1 = ok(api.get(f"/v1/instances/{inst_id}/deployments"))[0]
            status, log, final = follow(api, inst_id, v1["id"])
            assert status == "live", f"{final.get('error')}\nfix: {final.get('hint')}\n" + "\n".join(map(str, log[-30:]))

        url = f"{base}/i/{inst_id}"
        with step("call its API with a key"):
            key = ok(api.post(f"/v1/instances/{inst_id}/keys", json={"name": "clean-clone"}))["key"]
            call = httpx.post(f"{url}/v1/run", json={"seed": 7}, headers={"Authorization": f"Bearer {key}"}, timeout=180)
            assert call.status_code == 200 and call.json()["status"] == "succeeded", call.text[:500]
            assert httpx.post(f"{url}/v1/run", json={"seed": 7}, timeout=30).status_code == 401, "a call without a key must be refused"

        with step("deploy a second version, then roll back to the first"):
            r2 = ok(api.post(f"/v1/instances/{inst_id}/deployments", json={}))
            status, log, final = follow(api, inst_id, r2["id"])
            assert status == "live", f"{final.get('error')}\n" + "\n".join(map(str, log[-20:]))
            rb = ok(api.post(f"/v1/instances/{inst_id}/rollback", json={"deployment_id": v1["id"]}))
            status, log, final = follow(api, inst_id, rb["id"])
            assert status == "live", f"{final.get('error')}\n" + "\n".join(map(str, log[-20:]))
            assert httpx.get(f"{url}/v1/health", timeout=30).json()["version"] == 1, "the rollback serves version 1"
            again = httpx.post(f"{url}/v1/run", json={"seed": 7}, headers={"Authorization": f"Bearer {key}"}, timeout=180)
            assert again.status_code == 200, again.text[:300]

        with step("destroy the instance"):
            ok(api.delete(f"/v1/instances/{inst_id}"))
            inst_id = None
    except Exception:
        return 1
    finally:
        if inst_id:
            api.delete(f"/v1/instances/{inst_id}")
        if project_id:
            api.delete(f"/v1/projects/{project_id}")
    total = sum(dt for _, dt in results)
    print(f"\nclean-clone user path: {len(results)} steps passed in {total:.1f} s")
    for name, dt in results:
        print(f"  {dt:7.1f} s  {name}")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1] if len(sys.argv) > 1 else "http://localhost:8080"))
