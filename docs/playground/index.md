# API playground

Run the platform's real API from this page: pick a workflow, then validate
it, preview what it will cost and compile to, run it with the live log, or
export it to Qiskit. Every request goes to an actual Qaulium Studio API —
nothing here is simulated or canned.

<ServerPanel />

**No server yet?** Start one in another terminal and press *Recheck*:

```bash
uv run uvicorn qstudio_api.main:app --port 8000   # what `npm run dev` proxies /api to
```

Docs hosted by the platform itself (`http://localhost:8080/docs/`) reach its
API at `/api` with nothing to set up. To use another server, change the
address above (it must allow this origin in `QSTUDIO_CORS_ORIGINS`).

## Run a workflow

<ApiPlayground template="grover-search" />

Open **Graph JSON** to change a parameter — for example the `marked`
bitstring of the Grover node — and run it again. The same seeded run twice
is served from cache (`X-Cache: hit`).

## Preview before running

<ApiPlayground template="vqc-grover" actions="preview,validate" />

The preview compiles each stage exactly as the run will (qubits, depth,
2-qubit gates, shots) and shows the expected battery drain once the circuit
has run before.

## Export

<ApiPlayground template="qpe-t-gate" actions="export" />

The exported script runs without Qaulium Studio (`pip install qiskit qiskit-aer`).

The full list of endpoints is in the [HTTP API reference](/reference/api);
your server also serves its interactive OpenAPI page at `/docs` on the API
port (e.g. <http://localhost:8000/docs>).
