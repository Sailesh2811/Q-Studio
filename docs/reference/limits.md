# Limits and quotas

> The limits Studio enforces, as shipped. Each is enforced on the server; the configuration file that sets it is
> named for reference.

## Plans (`config/plans.yaml`)

Staff assign plans; there are no payments. New accounts start on Free.

| Limit | Free | Pro | Team |
|---|---|---|---|
| Batteries added each billing month | 10 | 100 | 500 |
| Unused charge carried over, at most | 10 | 200 | 1,000 |
| Included storage (GB; above it is metered) | 1 | 10 | 100 |
| Hard cap on stored datasets and artifacts (GB) | 2 | 50 | 500 |
| Widest circuit on a simulator (qubits) | 20 | 30 | 63 |
| Runs queued or running at once, per organization | 2 | 6 | 20 |
| Private library items | no | yes | yes |
| Real-QPU backends | no | yes | yes |
| Run history (days) | 14 | 180 | 365 |
| Largest single dataset upload (MB) | 200 | 4,096 | 20,480 |
| Members per organization | 1 | 1 | 50 |
| Priority queue | no | no | yes |
| Simulation grid (cells, nx·ny) | 16,384 | 65,536 | 262,144 |
| Solver steps per simulation | 200,000 | 1,000,000 | 5,000,000 |
| Frames kept per simulation | 200 | 1,000 | 1,000 |

Boosts add perks to a team workspace for 30 days ([Batteries](/guide/batteries#gifts-and-boosts)).

## Hardware (`config/hardware.yaml`)

Shots per job 10,000; jobs per run 200; QPU seconds per run 600; QPU seconds per UTC day: 1,200 per user, 3,600
per organization, 14,400 for the platform. An approval lasts 900 s. See [Hardware runs](/guide/hardware#caps).

## Requests (`backend/qstudio_api/qstudio_api/hardening.py`)

Rate limits count per client address and per credential, in fixed windows. Over a limit the server answers 429 with
`Retry-After`.

| Class | Per address | Per credential |
|---|---|---|
| Sign-in | 30 per 60 s | — |
| Failed sign-ins | 60 per 300 s | — |
| CLI sign-in | 60 per 60 s | — |
| Run submission | 600 per 60 s | 300 per 60 s |
| Multiphysics checks and frame exports | 600 per 60 s | 300 per 60 s |

Request bodies: 16 MB for the JSON API (`QSTUDIO_MAX_BODY_MB`), 64 MB for upload parts (`QSTUDIO_MAX_UPLOAD_BODY_MB`);
larger bodies get 413. Datasets larger than one part are uploaded in resumable parts.

## Simulators

| Backend | Limit |
|---|---|
| `aer_statevector` (exact) | 30 qubits |
| `aer_shots` | 63 qubits (matrix-product state above 30) |
| `aer_noisy` | 14 qubits (density matrix) |
| PennyLane | 26 (`default.qubit`) / 30 (lightning) |
| Debug view (statevector step-through) | 20 qubits |
| Composer | 20 qubits; live preview 12 |

MENOS plans each stage and refuses a stage no method can run within its limits, with the reason. The full backend
table is the [Backend reference](/reference/backends).
