#!/usr/bin/env python3
"""The owner's targets (SLOs) as a Markdown table, from a load run or from the metrics store (Phase 2.5 M7).

    # from a load or soak run (tests/load/driver.py, or locustfile.py's run file + its CSV):
    python scripts/slo_report.py --load load.jsonl [--uptime uptime.jsonl] > SLO.md
    # from staging's metrics store (VictoriaMetrics, QSTUDIO_METRICS_URL) over the last 30 days:
    python scripts/slo_report.py --metrics-url http://metrics.railway.internal:8428 --window 30d [--uptime uptime.jsonl]

Targets (internal, measured on staging; docs/release/SERVICES.md): availability 99.5% a month (from the uptime
check's records), reads p95 < 300 ms (API GETs, file downloads excluded, at nominal load), simulator run start p95
<= 10 s from Run to the execution starting, cold and warm reported separately with the queue wait on its own,
run success rate (reported, no target). RPO 6 h and RTO 4 h are measured by ``qstudio backup status`` and the
drill (docs/release/BACKUP_RESTORE.md), not here.

``--uptime``: JSON lines ``{"t": <unix>, "ok": true|false}``, one per check (export them from the uptime service).
Without it availability is "no data": a load run's request success rate is printed, but it is not availability.

From a load file: run start = ``started - created`` per run (created when Run is clicked; the checks run before
it is queued), queue wait = ``started - queued``; the run that started first is "cold" (the worker's first run
after start), the rest "warm". The file says on which machine it ran: a laptop number is not evidence for an SLO.

The nominal-load test (owner decision 5; ``tests/load/driver.py --scenario nominal``):

    python scripts/slo_report.py --load nominal.jsonl --config config/slo.yaml --label "laptop, not staging"

judges the file against ``config/slo.yaml``: nominal phase reads p95 < ``nominal_load.pass.read_p95_ms``, error
rate <= ``error_pct``, run start p95 <= ``run_start_p95_s``; burst phase p95 < ``burst.pass.p95_ms`` with at most
``burst.pass.errors`` errors (5xx, connection errors and 429s). The first request after a cold start (``cold``) and
file downloads are excluded. Prints PASS/FAIL per line and overall; exit 1 on FAIL.

Worker throughput and the queue cap it implies (owner decision 2; ``driver.py --scenario throughput``):

    python scripts/slo_report.py --load thr.jsonl --throughput [--wait-s 10]
"""

from __future__ import annotations

import argparse
import json
import math
import sys
from pathlib import Path
from typing import Any

TARGETS = {"availability": 99.5, "read_p95_ms": 300.0, "run_start_p95_s": 10.0}
#: GET routes that are file downloads (excluded from the read target).
DOWNLOADS = ("/download", "/export", "/frames", "sweep.", "/artifacts/", "/blobs/", ".csv", ".zip")


def pct(values: list[float], q: float) -> float | None:
    """Nearest-rank percentile (``q`` in 0..100)."""
    if not values:
        return None
    s = sorted(values)
    k = max(1, math.ceil(q / 100 * len(s)))
    return s[k - 1]


def availability(path: Path | None) -> tuple[float | None, int]:
    if path is None:
        return None, 0
    checks = [json.loads(x) for x in path.read_text().splitlines() if x.strip()]
    if not checks:
        return None, 0
    return 100.0 * sum(1 for c in checks if c.get("ok")) / len(checks), len(checks)


def from_load(path: Path) -> dict[str, Any]:
    recs = [json.loads(x) for x in path.read_text().splitlines() if x.strip()]
    meta = next((r for r in recs if r.get("type") == "meta"), {})
    all_reqs = [r for r in recs if r.get("type") == "req"]
    reqs = [r for r in all_reqs if not r.get("cold")]  # the first request after a cold start is excluded
    reads = [r for r in reqs if r["kind"] == "read" and not any(d in r["name"] for d in DOWNLOADS)]
    ok_reads = [r["ms"] for r in reads if isinstance(r["status"], int) and r["status"] < 400]
    runs = [r for r in recs if r.get("type") == "run" and not r.get("refused") and r.get("started") and r.get("created")]
    refused = [r for r in recs if r.get("type") == "run" and r.get("refused")]
    runs.sort(key=lambda r: r["started"])
    starts = [(r["started"] - r["created"]) for r in runs if not r.get("cached")]
    waits = [(r["started"] - r["queued"]) for r in runs if r.get("queued") and not r.get("cached")]
    checks = [(r["queued"] - r["created"]) for r in runs if r.get("queued")]
    finished = [r for r in recs if r.get("type") == "run" and not r.get("refused")]
    errors_5xx = sum(1 for r in reqs if (isinstance(r["status"], int) and r["status"] >= 500) or isinstance(r["status"], str))
    rss: dict[str, list[tuple[float, int]]] = {}
    for r in recs:
        if r.get("type") == "rss" and r.get("rss_kb"):
            rss.setdefault(r["name"], []).append((r["t"], r["rss_kb"]))
    statuses: dict[str, int] = {}
    for r in finished:
        statuses[r["status"]] = statuses.get(r["status"], 0) + 1
    by_status_code: dict[str, int] = {}
    for r in reqs:
        by_status_code[str(r["status"])] = by_status_code.get(str(r["status"]), 0) + 1
    end = next((r for r in recs if r.get("type") == "end"), {})
    phases: dict[str, dict[str, Any]] = {}
    for ph in sorted({r.get("phase") for r in reqs if r.get("phase")}):
        pr = [r for r in reqs if r.get("phase") == ph]
        rd = [r for r in pr if r["kind"] == "read" and not any(d in r["name"] for d in DOWNLOADS)]
        ok_ms = [r["ms"] for r in rd if isinstance(r["status"], int) and r["status"] < 400]
        errors = [r for r in pr if isinstance(r["status"], str) or (isinstance(r["status"], int) and (r["status"] >= 500 or r["status"] == 429))]
        span = (max(r["t"] for r in pr) - min(r["t"] for r in pr)) if len(pr) > 1 else 0.0
        phases[ph] = {"requests": len(pr), "reads": len(rd), "read_p50_ms": pct(ok_ms, 50), "read_p95_ms": pct(ok_ms, 95), "read_p99_ms": pct(ok_ms, 99),
                      "errors": len(errors), "error_pct": 100.0 * len(errors) / len(pr) if pr else None, "read_rps": len(rd) / span if span else None}
    return {
        "phases": phases, "cold_excluded": len(all_reqs) - len(reqs), "finished_runs": [r for r in finished if r.get("finished")],
        "meta": meta, "elapsed_s": end.get("elapsed_s"), "requests": len(reqs), "status_codes": by_status_code,
        "request_success_pct": 100.0 * (len(reqs) - errors_5xx) / len(reqs) if reqs else None,
        "reads": len(reads), "read_p50_ms": pct(ok_reads, 50), "read_p95_ms": pct(ok_reads, 95), "read_p99_ms": pct(ok_reads, 99),
        "runs": len(finished), "runs_refused": len(refused), "refused_codes": sorted({r.get("status_code") for r in refused}, key=str), "run_status": statuses,
        "cold_start_s": starts[0] if starts else None, "warm_start_p95_s": pct(starts[1:], 95), "warm_start_p50_s": pct(starts[1:], 50),
        "start_p95_s": pct(starts, 95), "queue_wait_p95_s": pct(waits, 95), "queue_wait_p50_s": pct(waits, 50), "checks_p95_s": pct(checks, 95),
        "success_pct": 100.0 * statuses.get("succeeded", 0) / len(finished) if finished else None,
        "rss": {name: {"first_mb": pts[0][1] / 1024, "last_mb": pts[-1][1] / 1024, "max_mb": max(p[1] for p in pts) / 1024, "minutes": (pts[-1][0] - pts[0][0]) / 60,
                       "slope_mb_per_h": _slope(pts)} for name, pts in rss.items()},
    }


def _slope(pts: list[tuple[float, int]]) -> float | None:
    """Least-squares RSS growth in MB per hour."""
    if len(pts) < 3:
        return None
    xs = [(t - pts[0][0]) / 3600 for t, _ in pts]
    ys = [kb / 1024 for _, kb in pts]
    mx, my = sum(xs) / len(xs), sum(ys) / len(ys)
    den = sum((x - mx) ** 2 for x in xs)
    return None if den == 0 else sum((x - mx) * (y - my) for x, y in zip(xs, ys)) / den


def from_metrics(url: str, window: str) -> dict[str, Any]:
    """The same numbers from VictoriaMetrics (series names as OTLP stores them; unverified until staging)."""
    import httpx

    def q(expr: str) -> list[dict[str, Any]]:
        r = httpx.get(url.rstrip("/") + "/api/v1/query", params={"query": expr}, timeout=30)
        r.raise_for_status()
        return r.json()["data"]["result"]

    def one(expr: str) -> float | None:
        res = q(expr)
        vals = [float(x["value"][1]) for x in res if x["value"][1] not in ("NaN", "+Inf")]
        return max(vals) if vals else None

    dl = "|".join(d.replace(".", "\\\\.") for d in DOWNLOADS)
    out: dict[str, Any] = {
        "read_p95_ms": one(f'histogram_quantile(0.95, sum by (le) (increase({{__name__="qstudio.http.duration_bucket", http_request_method="GET", http_route!~".*({dl}).*"}}[{window}])))'),
        "error_pct": None,
        "cold_start_p95_s": None, "warm_start_p95_s": None, "queue_wait_p95_s": None,
    }
    err = one(f'100 * sum(increase({{__name__="qstudio.http.duration_count", http_response_status_code=~"5.."}}[{window}])) / sum(increase({{__name__="qstudio.http.duration_count"}}[{window}]))')
    out["error_pct"] = err
    for start in ("cold", "warm"):
        v = one(f'histogram_quantile(0.95, sum by (le) (increase({{__name__="qstudio.run.start_latency_bucket", start="{start}", pool="sim"}}[{window}])))')
        out[f"{start}_start_p95_s"] = None if v is None else v / 1000
    v = one(f'histogram_quantile(0.95, sum by (le) (increase({{__name__="qstudio.queue.wait_bucket", pool="sim"}}[{window}])))')
    out["queue_wait_p95_s"] = None if v is None else v / 1000
    res = q(f'sum by (status, cause) (increase({{__name__="qstudio.runs", cached="false"}}[{window}]))')
    statuses: dict[str, float] = {}
    for x in res:
        key = f"{x['metric'].get('status')}/{x['metric'].get('cause', '-')}"
        statuses[key] = float(x["value"][1])
    total = sum(statuses.values())
    out["run_status"] = statuses
    out["success_pct"] = 100 * sum(v for k, v in statuses.items() if k.startswith("succeeded")) / total if total else None
    return out


def _fmt(v: Any, unit: str = "", nd: int = 1) -> str:
    if v is None:
        return "no data"
    if isinstance(v, float):
        return f"{v:.{nd}f}{unit}"
    return f"{v}{unit}"


def verdict(value: float | None, target: float, rule: str) -> str:
    """``rule``: ``>=`` (availability), ``<`` (reads), ``<=`` (run start)."""
    if value is None:
        return "NO DATA"
    ok = {">=": value >= target, "<": value < target, "<=": value <= target}[rule]
    return "MET" if ok else "MISSED"


def load_config(path: Path) -> dict[str, Any]:
    import yaml

    return yaml.safe_load(Path(path).read_text()) or {}


def _v(value: float | None, ok: bool | None) -> str:
    return "NO DATA" if value is None or ok is None else "PASS" if ok else "FAIL"


def judge(data: dict[str, Any], cfg: dict[str, Any]) -> dict[str, dict[str, Any]]:
    """PASS/FAIL per criterion of the nominal-load test (config/slo.yaml)."""
    npass, bpass = cfg["nominal_load"]["pass"], cfg["burst"]["pass"]
    nom, bur = data.get("phases", {}).get("nominal", {}), data.get("phases", {}).get("burst", {})
    out: dict[str, dict[str, Any]] = {}

    def add(key: str, label: str, value: float | None, rule: str, target: float) -> None:
        ok = None if value is None else {"<": value < target, "<=": value <= target}[rule]
        out[key] = {"label": label, "value": value, "target": f"{rule} {target:g}", "verdict": _v(value, ok)}

    add("nominal_read_p95", "Nominal: reads p95 (ms)", nom.get("read_p95_ms"), "<", float(npass["read_p95_ms"]))
    add("nominal_errors", "Nominal: errors (% of requests: 5xx, 429, connection)", nom.get("error_pct"), "<=", float(npass["error_pct"]))
    add("run_start_p95", "Nominal: run start p95 (s)", data.get("start_p95_s"), "<=", float(npass["run_start_p95_s"]))
    add("burst_p95", f"Burst {cfg['burst']['multiplier']}x: reads p95 (ms)", bur.get("read_p95_ms"), "<", float(bpass["p95_ms"]))
    add("burst_errors", f"Burst {cfg['burst']['multiplier']}x: errors (count)", None if not bur else float(bur.get("errors", 0)), "<=", float(bpass["errors"]))
    return out


def overall(verdicts: dict[str, dict[str, Any]]) -> str:
    vs = [v["verdict"] for v in verdicts.values()]
    return "FAIL" if "FAIL" in vs else "NO DATA" if "NO DATA" in vs else "PASS"


def nominal_report(data: dict[str, Any], verdicts: dict[str, dict[str, Any]], label: str) -> str:
    meta = data.get("meta") or {}
    lines = [f"# Nominal load test: {overall(verdicts)}", "", f"**{label}**", ""]
    if meta.get("quick"):
        lines += ["**QUICK run (`--quick`): shortened durations; not the measured result.**", ""]
    lines += [f"Users {meta.get('users')}, reads {meta.get('read_rps')} req/s for {meta.get('duration_s')} s, runs kept in the queue {meta.get('runs_in_queue')}, "
              f"burst {meta.get('burst_rps')} req/s for {meta.get('burst_s')} s; first request after the cold start excluded ({data.get('cold_excluded', 0)}).", ""]
    lines += ["| Criterion | Target | Measured | Verdict |", "|---|---|---|---|"]
    for v in verdicts.values():
        lines.append(f"| {v['label']} | {v['target']} | {_fmt(v['value'], '', 2)} | {v['verdict']} |")
    lines += ["", "| Phase | Requests | Reads | Reads/s | p50 ms | p95 ms | p99 ms | Errors |", "|---|---|---|---|---|---|---|---|"]
    for name, ph in data.get("phases", {}).items():
        lines.append(f"| {name} | {ph['requests']} | {ph['reads']} | {_fmt(ph['read_rps'], '', 1)} | {_fmt(ph['read_p50_ms'])} | {_fmt(ph['read_p95_ms'])} | {_fmt(ph['read_p99_ms'])} | {ph['errors']} |")
    lines += ["", f"Runs: {data.get('runs')} ended {json.dumps(data.get('run_status'), sort_keys=True)}; start p95 {_fmt(data.get('start_p95_s'), ' s', 2)}, queue wait p95 {_fmt(data.get('queue_wait_p95_s'), ' s', 2)}", ""]
    return "\n".join(lines)


def throughput(data: dict[str, Any]) -> dict[str, Any]:
    """Worker throughput from a saturated run (``driver.py --scenario throughput``): finished runs per minute
    between the first and the last finish (the queue never empty in between)."""
    fins = sorted(float(r["finished"]) for r in data.get("finished_runs", []) if r.get("status") == "succeeded")
    if len(fins) < 2 or fins[-1] <= fins[0]:
        return {"runs": len(fins), "runs_per_min": None, "window_s": None}
    window = fins[-1] - fins[0]
    return {"runs": len(fins), "runs_per_min": 60.0 * (len(fins) - 1) / window, "window_s": window}


def derive_cap(runs_per_min: float, wait_s: float) -> int:
    """Queue cap = throughput x the accepted p95 queue wait, rounded up (Little's law: the newest of ``cap`` waiting
    runs starts after about cap / throughput)."""
    return max(1, math.ceil(runs_per_min / 60.0 * wait_s))


def report(data: dict[str, Any], avail: tuple[float | None, int], source: str, label: str) -> str:
    a, n = avail
    lines = [f"# SLO report ({source})", "", f"**{label}**", ""]
    lines += ["| Target | Owner target | Measured | Verdict |", "|---|---|---|---|"]
    lines.append(f"| Availability (uptime checks) | ≥ {TARGETS['availability']}% / month | {_fmt(a, '%', 3)} ({n} checks) | {verdict(a, TARGETS['availability'], '>=')} |")
    lines.append(f"| Reads p95 (API GETs, no downloads) | < {TARGETS['read_p95_ms']:g} ms | {_fmt(data.get('read_p95_ms'), ' ms')} | {verdict(data.get('read_p95_ms'), TARGETS['read_p95_ms'], '<')} |")
    cold = data.get("cold_start_p95_s", data.get("cold_start_s"))
    lines.append(f"| Run start p95, cold (Run → execution starts) | ≤ {TARGETS['run_start_p95_s']:g} s | {_fmt(cold, ' s', 2)} | {verdict(cold, TARGETS['run_start_p95_s'], '<=')} |")
    lines.append(f"| Run start p95, warm | ≤ {TARGETS['run_start_p95_s']:g} s | {_fmt(data.get('warm_start_p95_s'), ' s', 2)} | {verdict(data.get('warm_start_p95_s'), TARGETS['run_start_p95_s'], '<=')} |")
    lines.append(f"| Queue wait p95 (queued → taken; part of run start) | reported | {_fmt(data.get('queue_wait_p95_s'), ' s', 2)} | — |")
    if "checks_p95_s" in data:
        lines.append(f"| Checks p95 (created → queued; part of run start) | reported | {_fmt(data.get('checks_p95_s'), ' s', 2)} | — |")
    lines.append(f"| Run success rate | reported | {_fmt(data.get('success_pct'), '%')} | — |")
    lines.append("| RPO 6 h / RTO 4 h | backups every 6 h; restore in 4 h | `qstudio backup status`; the drill (BACKUP_RESTORE.md §5) | not measured here |")
    lines.append("")
    if "requests" in data:
        lines += ["## Load run details", "", f"- Requests: {data['requests']} in {data.get('elapsed_s')} s; status codes {json.dumps(data['status_codes'], sort_keys=True)}",
                  f"- Request success (no 5xx, no connection error): {_fmt(data.get('request_success_pct'), '%', 2)} (not availability)",
                  f"- Reads: {data['reads']}; p50 {_fmt(data.get('read_p50_ms'), ' ms')}, p95 {_fmt(data.get('read_p95_ms'), ' ms')}, p99 {_fmt(data.get('read_p99_ms'), ' ms')}",
                  f"- Runs: {data['runs']} ended {json.dumps(data['run_status'], sort_keys=True)}; refused at start: {data['runs_refused']} (codes {data['refused_codes']})",
                  f"- Run start: cold {_fmt(data.get('cold_start_s'), ' s', 2)}; warm p50 {_fmt(data.get('warm_start_p50_s'), ' s', 2)}, p95 {_fmt(data.get('warm_start_p95_s'), ' s', 2)}; queue wait p50 {_fmt(data.get('queue_wait_p50_s'), ' s', 2)}, p95 {_fmt(data.get('queue_wait_p95_s'), ' s', 2)}"]
        for name, r in sorted((data.get("rss") or {}).items()):
            lines.append(f"- RSS `{name}`: {r['first_mb']:.0f} → {r['last_mb']:.0f} MB (max {r['max_mb']:.0f}) over {r['minutes']:.1f} min; trend {_fmt(r['slope_mb_per_h'], ' MB/h')}")
        lines.append("")
    elif data.get("run_status"):
        lines += ["## Runs by status/cause", "", *[f"- {k}: {v:.0f}" for k, v in sorted(data["run_status"].items())], ""]
    return "\n".join(lines)


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    src = ap.add_mutually_exclusive_group(required=True)
    src.add_argument("--load", type=Path, help="a load or soak result file (JSON lines from tests/load/driver.py)")
    src.add_argument("--metrics-url", help="VictoriaMetrics URL (staging's QSTUDIO_METRICS_URL)")
    ap.add_argument("--window", default="30d", help="metrics window (default 30d)")
    ap.add_argument("--uptime", type=Path, help="uptime check records, JSON lines {t, ok}")
    ap.add_argument("--label", default="", help="where and how it was measured (printed under the title)")
    ap.add_argument("--config", type=Path, help="judge a nominal-load file against config/slo.yaml (PASS/FAIL; exit 1 on FAIL)")
    ap.add_argument("--throughput", action="store_true", help="worker throughput of a throughput run and the queue cap it implies")
    ap.add_argument("--wait-s", type=float, default=None, help="accepted p95 queue wait for the cap (default: targets.run_start_p95_s of config/slo.yaml)")
    args = ap.parse_args(argv)
    if args.load and args.throughput:
        data = from_load(args.load)
        thr = throughput(data)
        wait = args.wait_s if args.wait_s is not None else float(load_config(args.config or Path(__file__).resolve().parents[1] / "config" / "slo.yaml")["targets"]["run_start_p95_s"])
        cap = derive_cap(thr["runs_per_min"], wait) if thr["runs_per_min"] else None
        sys.stdout.write(json.dumps({**thr, "wait_s": wait, "queue_cap": cap, "label": args.label or "where measured: say it (laptop is not staging)"}, indent=2) + "\n")
        return 0
    if args.load and args.config:
        data = from_load(args.load)
        verdicts = judge(data, load_config(args.config))
        sys.stdout.write(nominal_report(data, verdicts, args.label or "say where it ran (laptop is not staging)") + "\n")
        return 0 if overall(verdicts) == "PASS" else 1
    if args.load:
        data = from_load(args.load)
        meta = data["meta"]
        label = args.label or f"Load file {args.load.name}: {meta.get('users')} users, {meta.get('profile')} profile, base {meta.get('base')}, {meta.get('nproc')} CPUs"
        source = "load run"
    else:
        data = from_metrics(args.metrics_url, args.window)
        label = args.label or f"Metrics store {args.metrics_url}, window {args.window}"
        source = "metrics store"
    sys.stdout.write(report(data, availability(args.uptime), source, label) + "\n")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
