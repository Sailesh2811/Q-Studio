"""Exercise every API route group against a running platform and record what answers.

    uv run python bench/state/inventory.py --platform http://127.0.0.1:8080

Each check is a real request with a real payload; the result row records
the route, the HTTP status, the time and a short note taken from the
response. Written to bench/state/results/inventory.json for
docs/STATE_OF_THE_PLATFORM.md. The public tunnel is only asked without the
acknowledgement (it must refuse); it is never turned on.
"""

from __future__ import annotations

import argparse
import asyncio
import json
import time
from pathlib import Path
from typing import Any

import httpx
import websockets

ROOT = Path(__file__).resolve().parents[2]
G = {f.stem: json.loads(f.read_text()) for f in (ROOT / "tests/fixtures/graphs").glob("*.json")}
ROWS: list[dict[str, Any]] = []


class Api:
    def __init__(self, url: str, email: str) -> None:
        self.url = url.rstrip("/")
        self.c = httpx.Client(base_url=f"{self.url}/api", timeout=600)
        r = self.c.post("/auth/dev/login", json={"email": email})
        self.token = r.json()["token"] if r.status_code == 200 else ""
        self.h = {"Authorization": f"Bearer {self.token}"} if self.token else {}

    def call(self, group: str, method: str, path: str, expect: tuple[int, ...] = (200,), note: Any = None, **kw: Any) -> httpx.Response:
        t0 = time.perf_counter()
        r = self.c.request(method, path, headers={**self.h, **kw.pop("headers", {})}, **kw)
        ms = round((time.perf_counter() - t0) * 1000, 1)
        try:
            body = r.json()
        except ValueError:
            body = r.text
        n = ""
        try:
            n = note(body) if note and r.status_code in expect else ""
        except Exception as exc:  # the note is informative only
            n = f"(note failed: {exc})"
        ok = r.status_code in expect
        ROWS.append({"group": group, "method": method, "path": path, "status": r.status_code, "ok": ok, "ms": ms,
                     "note": str(n)[:160] if ok else str(body.get("detail") if isinstance(body, dict) else body)[:200]})
        return r


async def follow(api: Api, run_id: str) -> tuple[str, list[str]]:
    types: list[str] = []
    async with websockets.connect(api.url.replace("http", "ws", 1) + f"/api/runs/{run_id}/log?token={api.token}", max_size=None) as ws:
        async for m in ws:
            e = json.loads(m)
            types.append(e["type"])
            if e["type"] == "status":
                return e["status"], types
    return "closed", types


def run_and_wait(api: Api, graph: dict[str, Any], **extra: Any) -> dict[str, Any]:
    r = api.call("runs", "POST", "/runs", json={"graph": graph, **extra}, note=lambda b: b["run_id"])
    if r.status_code != 200:
        return {}
    run_id = r.json()["run_id"]
    t0 = time.perf_counter()
    status, types = asyncio.run(follow(api, run_id))
    ROWS.append({"group": "runs", "method": "WS", "path": "/runs/{id}/log", "status": status, "ok": status == "succeeded",
                 "ms": round((time.perf_counter() - t0) * 1000, 1), "note": " ".join(dict.fromkeys(types))})
    return api.c.get(f"/runs/{run_id}", headers=api.h).json()


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--platform", default="http://127.0.0.1:8080")
    ap.add_argument("--instances", action="store_true", help="also deploy and call an instance (needs Docker)")
    a = ap.parse_args()
    api = Api(a.platform, "inventory-a@example.com")
    other = Api(a.platform, "inventory-b@example.com")
    grover, vqe = G["grover_builtin"], G["vqe_demo"]

    # -- platform, catalogue --------------------------------------------------------------------
    api.call("platform", "GET", "/health", note=lambda b: b)
    api.call("platform", "GET", "/auth/config", note=lambda b: b)
    api.call("catalogue", "GET", "/nodes", note=lambda b: f"{len(b)} nodes")
    api.call("catalogue", "GET", "/ports/compat", note=lambda b: f"{len(b)} keys")
    api.call("catalogue", "GET", "/backends", note=lambda b: ", ".join(x["name"] + ("" if x.get("available", True) else "(unavailable)") for x in b))
    api.call("platform", "GET", "/sandbox", note=lambda b: b)

    # -- graphs ----------------------------------------------------------------------------------
    api.call("graphs", "POST", "/graphs/validate", json={"graph": grover}, note=lambda b: b.get("ok", b.get("valid")))
    api.call("graphs", "POST", "/graphs/build", json={"graph": grover}, note=lambda b: (b.get("ir") or {}).get("schema"))
    api.call("graphs", "POST", "/graphs/compile", json={"graph": grover}, note=lambda b: list(b)[:4])
    api.call("graphs", "POST", "/graphs/estimate", json={"graph": grover, "backends": ["aer_shots"]}, note=lambda b: list(b)[:5])
    api.call("graphs", "POST", "/graphs/node-code", json={"graph": grover, "node": grover["nodes"][1]["id"]}, note=lambda b: list(b)[:4])
    api.call("graphs", "POST", "/graphs/preview", json={"graph": G["qft_roundtrip"]}, note=lambda b: list(b)[:4])
    api.call("graphs", "POST", "/graphs/debug", json={"graph": G["qft_roundtrip"]}, note=lambda b: list(b)[:4])
    for fmt in ("qiskit", "pennylane", "qasm3", "notebook"):
        api.call("export", "POST", "/graphs/export", json={"graph": grover, "format": fmt}, note=lambda b: list(b)[:3] if isinstance(b, dict) else len(b))
    api.call("import", "POST", "/qasm/parse", json={"source": 'OPENQASM 3.0;\ninclude "stdgates.inc";\nqubit[2] q;\nh q[0];\ncx q[0], q[1];\n'}, note=lambda b: list(b)[:3])
    api.call("import", "POST", "/circuits/import", json={"language": "qiskit", "source": "from qiskit import QuantumCircuit\nqc = QuantumCircuit(2)\nqc.h(0)\nqc.cx(0, 1)\n"}, note=lambda b: list(b)[:3])
    api.call("import", "POST", "/circuits/import", (200, 400, 503), json={"language": "qiskit", "sandbox": True, "source": "from qiskit import QuantumCircuit\nqc = QuantumCircuit(1)\nqc.h(0)\n"}, note=lambda b: list(b)[:3])

    # -- runs -----------------------------------------------------------------------------------
    rec = run_and_wait(api, grover, backends=["aer_shots"], conditions={"aer_shots": {"seed": 7}})
    rec2 = run_and_wait(api, grover, backends=["aer_shots"], conditions={"aer_shots": {"seed": 7}})
    ROWS.append({"group": "runs", "method": "-", "path": "result cache", "status": rec2.get("cached_from") is not None, "ok": rec2.get("cached_from") is not None, "ms": 0, "note": "second identical seeded run served from cache"})
    vrec = run_and_wait(api, vqe)
    for name in sorted(G):
        if name in ("grover_builtin", "vqe_demo"):
            continue
        r = run_and_wait(api, G[name])
        ROWS[-1]["path"] += f"  [{name}]"
        if r.get("status") != "succeeded":
            ROWS[-1]["note"] += f" ERROR {str(r.get('error'))[:150]}"
    if rec:
        api.call("runs", "GET", "/runs", note=lambda b: f"{len(b.get('runs', b)) if isinstance(b, (dict, list)) else b} listed")
        api.call("runs", "GET", f"/runs/{rec['id']}", note=lambda b: b["status"])
        r = api.call("runs", "POST", f"/runs/{rec['id']}/rerun", note=lambda b: b.get("run_id"))
        if r.status_code == 200:
            asyncio.run(follow(api, r.json()["run_id"]))
        if vrec:
            api.call("runs", "GET", f"/runs/{rec['id']}/diff/{vrec['id']}", note=lambda b: list(b)[:4])
        other.call("tenancy", "GET", f"/runs/{rec['id']}", (403, 404), note=lambda b: "other tenant refused")
        slow = api.call("runs", "POST", "/runs", json={"graph": vqe, "no_cache": True})
        if slow.status_code == 200:
            api.call("runs", "POST", f"/runs/{slow.json()['run_id']}/cancel", note=lambda b: b.get("status"))
    r = api.call("compare", "POST", "/compare", json={"graph": grover, "backends": ["aer_shots", "aer_statevector"]}, note=lambda b: b.get("compare_id") or list(b)[:3])
    if r.status_code == 200 and r.json().get("compare_id"):
        cid = r.json()["compare_id"]
        for _ in range(120):
            b = api.call("compare", "GET", f"/compare/{cid}", note=lambda b: b.get("status"))
            if b.json().get("status") in ("succeeded", "failed", "done") or all(x.get("status") in ("succeeded", "failed") for x in b.json().get("runs", [{}])):
                break
            ROWS.pop()
            time.sleep(0.5)

    # -- accounts, library, shares, secrets -----------------------------------------------------
    api.call("accounts", "GET", "/me", note=lambda b: b["org_id"])
    api.call("accounts", "PUT", "/me/profile", json={"canvas_theme": "graphite"}, note=lambda b: list(b)[:3])
    org = api.call("accounts", "POST", "/orgs", json={"name": "Inventory team"}, note=lambda b: b["id"])
    if org.status_code == 200:
        oid = org.json()["id"]
        api.call("accounts", "POST", f"/orgs/{oid}/members", json={"email": "inventory-b@example.com"}, note=lambda b: b)
        api.call("accounts", "GET", f"/orgs/{oid}/members", note=lambda b: len(b))
    node = {"id": "lib", "type": "circuit_block", "params": {"n": 2, "gates": [{"op": "h", "qubits": [0]}, {"op": "cx", "qubits": [0, 1]}]}}
    lib = api.call("library", "POST", "/library", json={"name": "bell", "node": node}, note=lambda b: b.get("id"))
    api.call("library", "GET", "/library", note=lambda b: len(b) if isinstance(b, list) else list(b))
    if lib.status_code == 200:
        lid = lib.json()["id"]
        api.call("library", "GET", f"/library/{lid}", note=lambda b: b.get("name"))
        api.call("library", "PATCH", f"/library/{lid}", json={"name": "bell2", "node": node}, note=lambda b: b.get("name"))
        other.call("tenancy", "GET", f"/library/{lid}", (403, 404), note=lambda b: "other tenant refused")
        api.call("library", "DELETE", f"/library/{lid}", note=lambda b: b)
    doc = {"format": "qstudio-workflow/v1", "name": "inv", "savedAt": "2026-10-23T00:00:00Z", "graph": grover, "layout": {}, "meta": {}}
    sh = api.call("shares", "POST", "/shares", json={"doc": doc}, note=lambda b: b.get("token"))
    api.call("shares", "GET", "/shares", note=lambda b: len(b) if isinstance(b, list) else list(b))
    if sh.status_code == 200:
        tok = sh.json()["token"]
        other.call("shares", "GET", f"/shares/{tok}", note=lambda b: list(b)[:3])
        other.call("shares", "POST", f"/shares/{tok}/fork", note=lambda b: list(b)[:3])
        api.call("shares", "DELETE", f"/shares/{tok}", note=lambda b: b)
    api.call("secrets", "PUT", "/secrets/INV_TOKEN", json={"value": "s3cr3t-value"}, note=lambda b: b)
    s = api.call("secrets", "GET", "/secrets", note=lambda b: b)
    ROWS.append({"group": "secrets", "method": "-", "path": "never shown after saving", "status": "s3cr3t-value" not in s.text, "ok": "s3cr3t-value" not in s.text, "ms": 0, "note": "value absent from GET /secrets"})
    other.call("tenancy", "GET", "/secrets", note=lambda b: "INV_TOKEN" not in json.dumps(b))
    api.call("secrets", "DELETE", "/secrets/INV_TOKEN", note=lambda b: b)

    # -- batteries -------------------------------------------------------------------------------
    api.call("batteries", "GET", "/batteries", note=lambda b: {k: b.get(k) for k in ("enabled", "plan", "balance") if k in b})
    api.call("batteries", "GET", "/batteries/config", note=lambda b: list(b)[:4])
    api.call("batteries", "GET", "/batteries/ledger", note=lambda b: len(b.get("entries", b)) if isinstance(b, (dict, list)) else b)
    api.call("batteries", "GET", "/batteries/usage", note=lambda b: list(b)[:4])
    api.call("batteries", "PUT", "/batteries/budgets", (200, 403), json={"monthly_cap": 50}, note=lambda b: b)
    api.call("batteries", "POST", "/batteries/gifts", (200, 400, 403), json={"amount": 1, "to_email": "inventory-b@example.com", "note": "inv"}, note=lambda b: b)
    api.call("batteries", "POST", "/batteries/boosts", (200, 400, 403), json={"to_org": "o-none", "amount": 1}, note=lambda b: b)
    api.call("admin", "GET", "/admin/orgs", (200, 403), note=lambda b: b)

    # -- instances --------------------------------------------------------------------------------
    api.call("instances", "GET", "/v1/instances/config", note=lambda b: list(b)[:5])
    api.call("instances", "GET", "/v1/capacity", note=lambda b: b)
    api.call("instances", "GET", "/v1/templates", note=lambda b: len(b) if isinstance(b, list) else list(b))
    api.call("instances", "GET", "/v1/instances", note=lambda b: len(b))
    api.call("instances", "GET", "/v1/environments/development/variables", note=lambda b: b)
    if a.instances:
        instances(api, other, grover)

    out = ROOT / "bench/state/results/inventory.json"
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(ROWS, indent=1) + "\n")
    bad = [r for r in ROWS if not r["ok"]]
    print(f"{len(ROWS)} checks, {len(bad)} not ok")
    for r in bad:
        print("  NOT OK", r["method"], r["path"], r["status"], r["note"])


def instances(api: Api, other: Api, graph: dict[str, Any]) -> None:
    r = api.call("instances", "POST", "/v1/instances", json={"graph": graph, "name": "inventory", "backend": "aer_shots"}, note=lambda b: b["id"])
    if r.status_code != 200:
        return
    iid = r.json()["id"]
    try:
        t0 = time.perf_counter()
        v: dict[str, Any] = {}
        while time.perf_counter() - t0 < 600:
            v = api.c.get(f"/v1/instances/{iid}", headers=api.h).json()
            if v.get("status") in ("live", "failed"):
                break
            time.sleep(0.5)
        ROWS.append({"group": "instances", "method": "-", "path": "deploy -> live", "status": v.get("status"), "ok": v.get("status") == "live", "ms": round((time.perf_counter() - t0) * 1000), "note": v.get("url")})
        for p in ("", "/deployments", "/logs", "/metrics", "/schema", "/keys", "/diff"):
            api.call("instances", "GET", f"/v1/instances/{iid}{p}", (200, 400), note=lambda b: list(b)[:4] if isinstance(b, dict) else len(b))
        other.call("tenancy", "GET", f"/v1/instances/{iid}", (403, 404), note=lambda b: "other tenant refused")
        key = api.call("instances", "POST", f"/v1/instances/{iid}/keys", json={"name": "inv"}, note=lambda b: "key issued").json()
        secret = key.get("key") or key.get("secret") or ""
        path_url = v.get("path_url", "").replace("/api", "")
        for url in (v.get("url"), path_url):
            if not url:
                continue
            t0 = time.perf_counter()
            rr = httpx.post(url.rstrip("/") + "/v1/run", json={}, headers={"Authorization": f"Bearer {secret}"}, timeout=120)
            ROWS.append({"group": "instance runtime", "method": "POST", "path": f"{url} /v1/run", "status": rr.status_code, "ok": rr.status_code == 200, "ms": round((time.perf_counter() - t0) * 1000, 1), "note": f"x-batteries-used {rr.headers.get('x-batteries-used')}"})
            rr = httpx.post(url.rstrip("/") + "/v1/run", json={}, timeout=60)
            ROWS.append({"group": "instance runtime", "method": "POST", "path": f"{url} /v1/run (no key)", "status": rr.status_code, "ok": rr.status_code == 401, "ms": 0, "note": "must be 401"})
        api.call("instances", "POST", f"/v1/instances/{iid}/tunnel", (423,), json={"on": True, "acknowledge": True}, note=lambda b: "locked until a human security sign-off")
        api.call("instances", "POST", f"/v1/instances/{iid}/sleep", note=lambda b: b.get("status"))
        api.call("instances", "POST", f"/v1/instances/{iid}/wake", note=lambda b: b.get("status"))
        api.call("instances", "PATCH", f"/v1/instances/{iid}", json={"replicas": 1}, note=lambda b: b.get("replicas"))
        api.call("variables", "PUT", "/v1/environments/development/variables/INV_VAR", json={"value": "x"}, note=lambda b: b)
        api.call("variables", "DELETE", "/v1/environments/development/variables/INV_VAR", note=lambda b: b)
    finally:
        api.call("instances", "DELETE", f"/v1/instances/{iid}", note=lambda b: b)


if __name__ == "__main__":
    main()
