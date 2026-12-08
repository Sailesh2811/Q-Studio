# Use the HTTP API

> **Status: Shipped.** Routes of features that are not in this release answer 404 `not_in_this_release` or `not_enabled` ([error codes](/reference/errors)). There is no MCP server in this release.

Everything the UI does goes through the backend's HTTP API, so you can script the platform: build graphs as JSON, validate, compile, run, and read results. Endpoint details are in the [API reference](/reference/api); the graph format is in [Graph JSON format](/reference/graph-format).

## Your API address and token

- **Address:** every path in this guide is under `https://studio.qauliumai.com/api` (`GET /me` is
  `https://studio.qauliumai.com/api/me`).
- **Token:** in Studio open your account menu (top right) → **Security…** → **New token for a machine without a
  browser**. Copy it when it is shown (it starts with `qsp_`); it is shown once. It acts as you, lasts 90 days and can
  be revoked in the same place at any time. Keep it secret, like a password.
- Send it on every request: `Authorization: Bearer qsp_…`. To act in a team organization, also send
  `X-Qstudio-Org: <org id>` (the ids are in `GET /me`).

Check it works:

<!-- doctest: skip reason="needs a personal access token for hosted Studio" -->
```bash
curl -s -H "Authorization: Bearer $QSTUDIO_TOKEN" https://studio.qauliumai.com/api/me
```

## The pipeline, step by step

| step | endpoint | gives you |
|---|---|---|
| list what exists | `GET /nodes`, `GET /backends`, `GET /ports/compat` | node manifests, backends with condition sets, the connection rule table |
| check a graph | `POST /graphs/validate` | `ok`, errors/warnings (with node/edge and, where possible, a `fix`), the backend chosen per stage |
| estimate resources | `POST /graphs/estimate` | per stage and per node: qubits, `~depth`, `~2-qubit gates`, gate counts (logical, before transpiling) |
| see the IR | `POST /graphs/build` | the deterministic `qstudio-ir/v0.4` document and its hash |
| see the code | `POST /graphs/compile` | OpenQASM 3 and Python per stage for a backend's SDK |
| see one block | `POST /graphs/node-code` | one block's QASM/Python (what the **Code** pane shows) |
| preview | `POST /graphs/preview` | per stage the compiled qubits, depth, 2-qubit gates, shots (and runtime from earlier runs) |
| run | `POST /runs`, then `GET /runs/{id}` or the log WebSocket | stages, boundaries, results; the record is stored |
| history | `GET /runs?workflow_id=…`, `POST /runs/{id}/rerun`, `GET /runs/{a}/diff/{b}` | past runs, exact re-runs, diffs |
| compare | `POST /compare`, then `GET /compare/{id}` | one run per backend, distributions and TVD |
| debug | `POST /graphs/debug` | the state after each block of one circuit (≤ 20 qubits) |
| export | `POST /graphs/export` | Qiskit / PennyLane scripts, OpenQASM 3, a notebook (`format`; `run_id` for circuits built from earlier results) |
| library | `GET/POST /library`, `GET/PATCH/DELETE /library/{id}` | your saved blocks and composites |
| share | `POST /shares`, `GET /shares/{token}` (no account needed), `POST /shares/{token}/fork` | read-only links and forks |
| account | `GET /me`, `POST /orgs`, `POST /orgs/{id}/members` | who you are and your organisations |


## Example: validate, run, read

Python, standard library only:

<!-- doctest: skip reason="needs a personal access token for hosted Studio (QSTUDIO_TOKEN)" -->
```python
import json, os, time, urllib.request

API = "https://studio.qauliumai.com/api"
TOKEN = os.environ["QSTUDIO_TOKEN"]   # qsp_… from Account → Security…

def call(method, path, body=None):
    req = urllib.request.Request(
        API + path,
        data=None if body is None else json.dumps(body).encode(),
        headers={"content-type": "application/json", "authorization": f"Bearer {TOKEN}"},
        method=method,
    )
    try:
        with urllib.request.urlopen(req) as r:
            return json.load(r)
    except urllib.error.HTTPError as e:      # 4xx carries the reasons
        raise SystemExit(f"{e.code}: {e.read().decode()}")

graph = {
    "schema": "qstudio-graph/v0.3",
    "nodes": [
        {"id": "search", "type": "grover", "params": {"n": 3, "marked": ["101"]}},
        {"id": "readout", "type": "measure"},
    ],
    "edges": [
        {"source": "search", "sourcePort": "out", "target": "readout", "targetPort": "in"}
    ],
}

check = call("POST", "/graphs/validate", {"graph": graph, "backends": ["aer_shots"]})
print("valid:", check["ok"], "routes:", check["routes"], "hash:", check["ir_hash"][:19])

run = call("POST", "/runs", {
    "graph": graph,
    "backends": ["aer_shots"],
    "conditions": {"aer_shots": {"shots": 4096, "seed": 7}},   # per-backend overrides
})
while True:
    rec = call("GET", f"/runs/{run['run_id']}")
    if rec["status"] in ("succeeded", "failed", "cancelled", "blocked"):
        break
    time.sleep(1)

print(rec["status"], rec["error"])
counts = rec["result"]["results"][0]["value"]
print(max(counts, key=counts.get), counts)
```

Expected: `succeeded None` and `101` as the top outcome with about 3,800–3,900 of the 4096 counts.

## A rejected graph

<!-- doctest: skip reason="continues the previous sample (its call helper and a running backend)" -->
```python
bad = {"nodes": [{"id": "a", "type": "state_prep", "params": {"n": 2}},
                 {"id": "m", "type": "measure"}, {"id": "q", "type": "qft"}],
       "edges": [{"id": "e1", "source": "a", "sourcePort": "out", "target": "m", "targetPort": "in"},
                 {"id": "e2", "source": "m", "sourcePort": "counts", "target": "q", "targetPort": "in"}]}
print(call("POST", "/graphs/validate", {"graph": bad})["errors"])
```

returns one error with `code: "incompatible_ports"`, `edge: "e2"` and the message *Counts is a measured classical result; it cannot feed live qubits (QReg)…*.

## Following a run

Poll `GET /runs/{run_id}` as above: `status` moves from `queued` to `running` to `succeeded` (or `failed`,
`cancelled`), and `events` holds the log so far. In Studio itself the Run view streams the same events live.

## Several backends, per-stage control

`backends` is an **ordered preference list**: each stage goes to the first backend that fits. To force a stage, use `stage_backends` (stage ids come from the IR: `s0`, `s1`, …):

```json
{ "graph": { … }, "backends": ["aer_statevector", "aer_shots"],
  "stage_backends": { "s1": "pennylane_default" } }
```

## Conditions

Per-backend overrides are merged over the backend's defaults (see [Backends](/reference/backends)): `shots`, `noise`, `optimization_level`, `seed`, `max_qubits`. Unknown keys are refused.

## Import circuits

`POST /circuits/import {"language": "qasm3" | "qiskit" | "pennylane", "source": "…"}` returns the `num_qubits`, `ops`, `symbols` and `cregs` you can put in a `circuit_block`'s params. Python sources are parsed, never executed.
