# Live IBM smoke test (owner only)

`scripts/live_smoke_ibm.py` checks the real-hardware path against IBM Quantum once, with one Bell circuit at 100
shots. It is the only thing in this repository that talks to IBM, and it is **for the owner, by hand, on a laptop**:
never in CI, never on a deployed service (production refuses its variables). Everything else is tested offline on
recorded jobs (`tests/unit/test_hardware.py`).

## What it costs

One job: a two-qubit Bell circuit, 100 shots. IBM's published quick estimate is 2 + 0.00035 × 100 ≈ 2 QPU seconds.
On the Open (free) plan this comes out of the monthly free minutes; on Pay-As-You-Go it is about 2 s × $1.60/s ≈ $3.20
at the list price read on 2026-11-02. The script refuses to submit more than 1 circuit, 100 shots or 60 QPU seconds,
and the server's caps it configures make anything more impossible (a second submission is refused, not sent).

## Before you start

1. Use **your own** IBM Quantum API key (https://quantum.cloud.ibm.com/, API key). Never a key that belongs to
   anyone else, and never a key from the platform's configuration.
2. Run it from a clean shell in the repository, with nothing pointing at a shared store: `QSTUDIO_DATABASE_URL`,
   `QSTUDIO_REDIS_URL`, `QSTUDIO_S3_ENDPOINT` (and Railway's `DATABASE_URL`, `REDIS_URL`) unset, `QSTUDIO_ENV` unset or
   `development`, `QSTUDIO_IBM_FAKE_BACKEND` unset. The script refuses otherwise.
3. `uv sync` done (the same environment the tests use).

## Run it

```bash
read -rs QISKIT_IBM_TOKEN && export QISKIT_IBM_TOKEN      # paste your key; it is not echoed
QSTUDIO_LIVE_SMOKE_APPROVED=yes \
QSTUDIO_LIVE_SMOKE_MAX_CIRCUITS=1 \
QSTUDIO_LIVE_SMOKE_MAX_SHOTS=100 \
QSTUDIO_LIVE_SMOKE_MAX_SECONDS=60 \
uv run python scripts/live_smoke_ibm.py
unset QISKIT_IBM_TOKEN
```

Options: `--timeout SECONDS` (default 1800): how long to wait for the job, IBM's queue included; after that the job
is cancelled at IBM and the check fails. `--keep` keeps the throwaway directory (its database) for inspection.

It refuses to start, and sends nothing, if `QSTUDIO_LIVE_SMOKE_APPROVED` is not exactly `yes`, if any of the three
caps is missing, not a whole number, or larger than 1 circuit, 100 shots, 60 seconds, or if no key is set.

## What it does

It creates a throwaway local database in a temporary directory (deleted at the end), signs in a local test owner,
stores your key as that throwaway organization's sealed secret (so the run takes the production bring-your-own-key
path; the key is removed from the process environment first), and writes a caps file with your three caps as the
per-run and per-day limits. Then, through the real API in the same process:

| # | Check | Expected |
|---|---|---|
| 1 | Kill switch on, submit the Bell run | refused, 503 (nothing sent) |
| 2 | Submit without an approval | refused, 409 with the estimate |
| 3 | Submit with only the confirmed figure | refused, 409 (a number is not an approval) |
| 4 | Record an approval (the confirm button's request), submit | accepted |
| 5 | The job runs on the least busy IBM device | succeeded, 100 shots |
| 6 | The counts | at least 70 % in `00` and `11` |
| 7 | The job record | one job, its IBM job id stored |
| 8 | The ledger | one metered row for the run |
| 9 | Submit 101 shots | refused, 422 (shot cap) |
| 10 | Submit again with the daily cap used up | refused, 429 (daily cap) |
| 11 | Jobs sent in total | exactly one |

It prints `PASS` or `FAIL` per check and a summary line, and exits 0 only if every check passed (1 on a failed
check, 2 when it refused to start). The key is never printed: every line is redacted.

## If it fails

- **401 / `auth_expired`:** the key was refused; create a new one in the IBM Quantum Platform.
- **`maintenance`:** the device was not operational; run it later (or set `QISKIT_IBM_BACKEND` to another device).
- **`result_timeout`:** IBM's queue was longer than `--timeout`; the job was cancelled at IBM. Try again later or
  with a longer `--timeout`.
- Anything else: run with `--keep` and send the summary (it holds no key) with the `hardware_jobs` rows of the
  throwaway database.
