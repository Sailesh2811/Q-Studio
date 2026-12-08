"""Operations alerts and queue status (Phase 2.5 M7): ``config/alerts.yaml`` as code.

**The catalogue** (``config/alerts.yaml``): every alert has an id, a severity (critical, warning, info), a
source, a condition (``probe`` or MetricsQL ``expr`` compared with ``threshold``), how long it must hold
(``for_s``) and a runbook under ``docs/operations/runbooks/``. ``external`` alerts (the uptime check, the TLS
certificate, Railway volumes) are listed so they have an id and a runbook; the owner sets them up outside.

**Evaluation.** On the scheduler's leader, the ``ops-alerts`` loop evaluates every ``probe`` and ``metrics``
alert every ``QSTUDIO_ALERT_EVAL_S`` seconds (default 60). Probes read the database and the queue directly (no
metrics store needed); ``metrics`` alerts query ``QSTUDIO_METRICS_URL`` (VictoriaMetrics) and report ``no_data``
without it. An alert that breaches is ``pending``; when it has held for ``for_s`` it is ``firing``: one ERROR log
line (``event=alert.firing``, ``alert=<id>``) and one signed webhook to ``QSTUDIO_ALERT_WEBHOOK_URL``. When it
stops breaching it is resolved (``event=alert.resolved``, a second webhook). Missing data never resolves a firing
alert. The states live in ``meta`` (``ops:alerts``), so a standby that takes over does not page again; the loop
writes ``ops:alerts:last_eval`` each pass, which ``/health`` checks (``data_safety.scheduler``).

**Delivery.** ``POST`` JSON (``id``, ``alert``, ``severity``, ``state`` firing|resolved, ``value``,
``threshold``, ``summary``, ``runbook``, ``text``, ``environment``), signed like Monitor's alarm webhooks:
``X-Qstudio-Signature: t=<unix>,v1=<hex HMAC-SHA256 of "<t>.<body>">`` with ``QSTUDIO_ALERT_WEBHOOK_SECRET``.
``text`` makes a Slack-compatible incoming webhook show the message as it is. A failed delivery is logged
(``event=alert.delivery_failed``) and tried again at the next pass. Alarm email is not in this release.

**CLI** (``qstudio alerts …``, ``qstudio queue …``)::

    qstudio alerts list [--json]                       # the catalogue
    qstudio alerts check [--json] [--only ID] [--deliver]   # evaluate once here; exit 1 if any breaches
    qstudio alerts test                                # one signed test notification to the webhook
    qstudio alerts verify-metrics --metrics-url URL [--warmup-s N]   # staging: do the metrics alerts' series exist?
    qstudio queue status [--json]                      # depth and oldest job per queue, workers, dead letters
    qstudio queue dead [--limit N] [--json]            # the dead letters
"""

from __future__ import annotations

import argparse
import contextlib
import json
import logging
import os
import qstudio_config
import re
import sys
import time
from collections.abc import Callable, Mapping
from dataclasses import dataclass, field
from datetime import date, datetime, timezone
from pathlib import Path
from typing import Any

log = logging.getLogger("qstudio.ops")

ROOT = Path(__file__).resolve().parents[3]
CATALOGUE = "config/alerts.yaml"
SOURCES = ("probe", "metrics", "external")
SEVERITIES = ("critical", "warning", "info")
COMPARISONS = (">", ">=", "<", "<=")
META_STATE = "ops:alerts"
META_LAST_EVAL = "ops:alerts:last_eval"
#: What the scheduler's leader found at start: is there a webhook, is the no-alerts override on (owner decision 1).
META_DELIVERY = "ops:alerts:delivery"
OVERRIDE_ENV = "QSTUDIO_ALLOW_NO_ALERTS"
#: The last ``qstudio alerts verify-metrics`` (owner decision 4): per metrics alert, did its series exist.
META_METRICS_VERIFIED = "ops:alerts:metrics_verified"
SIM_KINDS = ("sim", "loop", "sweep")


# -- the catalogue -------------------------------------------------------------------------------------------


@dataclass(frozen=True)
class Alert:
    id: str
    severity: str
    summary: str
    source: str
    comparison: str
    threshold: float
    for_s: float
    runbook: str
    probe: str | None = None
    expr: str | None = None
    check: str | None = None

    def view(self) -> dict[str, Any]:
        return {k: v for k, v in self.__dict__.items() if v is not None}


def catalogue_path() -> Path:
    raw = (qstudio_config.environ.get("QSTUDIO_ALERTS_CONFIG") or "").strip()
    if raw:
        return Path(raw)
    for base in (ROOT, Path.cwd(), Path("/app")):
        p = base / CATALOGUE
        if p.exists():
            return p
    return ROOT / CATALOGUE


def overrides(env: Mapping[str, str] | None = None) -> dict[str, float]:
    """``QSTUDIO_ALERT_THRESHOLDS=id=value,...``: thresholds the operator changed (unknown ids are refused by ``load``)."""
    env = qstudio_config.environ if env is None else env
    out: dict[str, float] = {}
    for part in (env.get("QSTUDIO_ALERT_THRESHOLDS") or "").split(","):
        if not part.strip():
            continue
        name, _, value = part.partition("=")
        try:
            out[name.strip()] = float(value)
        except ValueError as exc:
            raise ValueError(f"QSTUDIO_ALERT_THRESHOLDS: {part.strip()!r} is not id=number") from exc
    return out


def validate(doc: Any) -> list[str]:
    """Every problem with a catalogue document (empty when it is good)."""
    problems: list[str] = []
    alerts = (doc or {}).get("alerts") if isinstance(doc, dict) else None
    if not isinstance(alerts, list) or not alerts:
        return ["no `alerts:` list"]
    seen: set[str] = set()
    for i, a in enumerate(alerts):
        where = f"alerts[{i}]"
        if not isinstance(a, dict):
            problems.append(f"{where} is not a mapping")
            continue
        aid = str(a.get("id") or "")
        where = f"alert {aid or i}"
        if not aid:
            problems.append(f"{where}: no id")
        elif aid in seen:
            problems.append(f"{where}: id used twice")
        seen.add(aid)
        if a.get("severity") not in SEVERITIES:
            problems.append(f"{where}: severity must be one of {', '.join(SEVERITIES)}")
        if a.get("source") not in SOURCES:
            problems.append(f"{where}: source must be one of {', '.join(SOURCES)}")
        if a.get("comparison") not in COMPARISONS:
            problems.append(f"{where}: comparison must be one of {' '.join(COMPARISONS)}")
        for key in ("threshold", "for_s"):
            if not isinstance(a.get(key), (int, float)):
                problems.append(f"{where}: {key} must be a number")
        if not str(a.get("summary") or "").strip():
            problems.append(f"{where}: no summary")
        rb = str(a.get("runbook") or "")
        if not rb.startswith("docs/operations/runbooks/") or not rb.endswith(".md"):
            problems.append(f"{where}: runbook must be docs/operations/runbooks/<name>.md")
        if a.get("source") == "probe" and a.get("probe") not in PROBES:
            problems.append(f"{where}: unknown probe {a.get('probe')!r} (known: {', '.join(sorted(PROBES))})")
        if a.get("source") == "metrics" and not str(a.get("expr") or "").strip():
            problems.append(f"{where}: a metrics alert needs expr")
        if a.get("source") == "external" and not str(a.get("check") or "").strip():
            problems.append(f"{where}: an external alert needs check (what the owner sets up)")
    return problems


def load(path: Path | None = None, env: Mapping[str, str] | None = None) -> list[Alert]:
    import yaml

    doc = yaml.safe_load((path or catalogue_path()).read_text())
    if problems := validate(doc):
        raise ValueError("alert catalogue: " + "; ".join(problems))
    over = overrides(env)
    unknown = sorted(set(over) - {str(a["id"]) for a in doc["alerts"]})
    if unknown:
        raise ValueError(f"QSTUDIO_ALERT_THRESHOLDS names unknown alert(s): {', '.join(unknown)}")
    return [
        Alert(
            id=str(a["id"]), severity=a["severity"], summary=str(a["summary"]).strip(), source=a["source"], comparison=a["comparison"],
            threshold=float(over.get(str(a["id"]), a["threshold"])), for_s=float(a["for_s"]), runbook=str(a["runbook"]),
            probe=a.get("probe"), expr=a.get("expr"), check=a.get("check"),
        )
        for a in doc["alerts"]
    ]


def breaches(value: float, comparison: str, threshold: float) -> bool:
    return {">": value > threshold, ">=": value >= threshold, "<": value < threshold, "<=": value <= threshold}[comparison]


# -- what the probes read ------------------------------------------------------------------------------------


@dataclass
class Sources:
    """What a probe may read: the database, the queue (``RedisJobs`` or None), the scheduler's loop registry."""

    store: Any
    jobs: Any = None
    loops: Any = None
    now: Callable[[], float] = time.time
    detail: dict[str, Any] = field(default_factory=dict)


def _redis(src: Sources) -> Any:
    jobs = src.jobs
    return jobs.redis if jobs is not None and getattr(jobs, "kind", None) == "redis" else None


def queue_snapshot(src: Sources) -> dict[str, Any]:
    """Depth and oldest job age per queue, live workers, dead letters (Redis); the database's queued rows otherwise."""
    from .jobs import DEAD_KEY, KINDS, WORKERS_KEY

    now = src.now()
    r = _redis(src)
    out: dict[str, Any] = {"queues": {}, "workers": [], "dead_letters": None, "source": "redis" if r is not None else "database"}
    if r is None:
        rows = src.store.query("SELECT created FROM runs WHERE status = 'queued'")
        ages = [now - float(x["created"]) for x in rows if x.get("created")]
        out["queues"]["all"] = {"depth": len(rows), "oldest_age_s": round(max(ages), 1) if ages else None}
        return out
    for kind in KINDS:
        for priority in (False, True):
            key = f"qstudio:queue:{kind}" + (":priority" if priority else "")
            depth = int(r.llen(key))
            oldest = None
            if depth:
                tail = r.lrange(key, -1, -1)  # workers take from the right: the oldest job is the last element
                with contextlib.suppress(ValueError, IndexError, TypeError):
                    job = json.loads(tail[0])
                    oldest = round(max(0.0, now - float(job.get("requeued") or job.get("enqueued") or now)), 1)
            out["queues"][kind + (":priority" if priority else "")] = {"depth": depth, "oldest_age_s": oldest}
    for wid in sorted(r.smembers(WORKERS_KEY)):
        raw = r.get(f"qstudio:worker:{wid}")
        if not raw:
            continue  # its liveness record expired: dead (the reaper takes its jobs back)
        with contextlib.suppress(ValueError):
            rec = json.loads(raw)
            out["workers"].append({"id": wid, "kinds": rec.get("kinds") or [], "run_id": rec.get("run_id"), "beat_age_s": round(max(0.0, now - float(rec.get("beat") or now)), 1), "host": rec.get("host"), "pid": rec.get("pid")})
    dead = r.lrange(DEAD_KEY, 0, 999)
    out["dead_letters"] = len(dead)
    out["dead_24h"] = 0
    for raw in dead:
        with contextlib.suppress(ValueError, TypeError):
            if now - float(json.loads(raw).get("dead") or 0) <= 86400:
                out["dead_24h"] += 1
    return out


def dead_letters(src: Sources, limit: int = 50) -> list[dict[str, Any]]:
    from .jobs import DEAD_KEY

    r = _redis(src)
    if r is None:
        return []
    out = []
    for raw in r.lrange(DEAD_KEY, 0, max(0, limit - 1)):
        with contextlib.suppress(ValueError):
            j = json.loads(raw)
            out.append({k: j.get(k) for k in ("run_id", "kind", "attempt", "reason", "dead", "enqueued")})
    return out


def _since(src: Sources, seconds: float) -> float:
    return src.now() - seconds


def _scalar(src: Sources, sql: str, params: tuple[Any, ...] = ()) -> float | None:
    try:
        rows = src.store.query(sql, params)
    except Exception:  # noqa: BLE001 - a table this deployment does not have (yet): no data
        return None
    if not rows:
        return 0.0
    value = next(iter(rows[0].values()))
    return float(value or 0)


def p_queue_depth_max(src: Sources) -> float | None:
    snap = queue_snapshot(src)
    src.detail["queues"] = snap["queues"]
    depths: dict[str, int] = {}
    for name, q in snap["queues"].items():
        kind = name.split(":")[0]
        depths[kind] = depths.get(kind, 0) + int(q["depth"])
    return float(max(depths.values(), default=0))


def p_queue_oldest_age_s(src: Sources) -> float | None:
    snap = queue_snapshot(src)
    ages = [q["oldest_age_s"] for name, q in snap["queues"].items() if q["oldest_age_s"] is not None and (name == "all" or name.split(":")[0] in SIM_KINDS)]
    return float(max(ages)) if ages else 0.0


def p_queue_fill_ratio(src: Sources) -> float | None:
    """Queued runs over the platform's queue cap (owner decision 2; ``backpressure.py``); None when the cap is off."""
    from . import backpressure

    ratio = backpressure.fill_ratio(src.store)
    if ratio is not None:
        c = backpressure.load()
        src.detail["cap"] = c.cap if c else None
    return None if ratio is None else round(ratio, 4)


def p_sim_workers_missing(src: Sources) -> float | None:
    snap = queue_snapshot(src)
    if snap["source"] != "redis":
        return None  # the in-process thread pool (laptop): no separate workers
    live = [w for w in snap["workers"] if "sim" in (w.get("kinds") or [])]
    src.detail["sim_workers"] = len(live)
    return 0.0 if live else 1.0


def p_dead_letters_24h(src: Sources) -> float | None:
    snap = queue_snapshot(src)
    return float(snap["dead_24h"]) if snap["source"] == "redis" else None


def p_scheduler_loops_stalled(src: Sources) -> float | None:
    loops = src.loops
    if loops is None or not getattr(loops, "_loops", None):
        return None  # not the scheduler's leader (a CLI shell): its /readyz answers this
    stale = loops.stale()
    src.detail["stalled"] = stale
    return float(len(stale))


def p_backup_age_h(src: Sources) -> float | None:
    from . import backup

    st = backup.status(src.store, src.now())
    if not st["enabled"] and not st["stale"]:
        return None  # no destination configured (development)
    if st["age_s"] is None and not st["stale"]:
        src.detail["waiting_for_first_backup_until"] = st.get("grace_until")
        return None  # a fresh deploy inside the startup grace (owner decision 6)
    return 9999.0 if st["age_s"] is None else round(float(st["age_s"]) / 3600, 2)


def p_backup_last_failed(src: Sources) -> float | None:
    from . import backup

    st = backup.status(src.store, src.now())
    attempt = st.get("last_attempt")
    if not attempt:
        return None
    if not attempt.get("ok"):
        src.detail["error"] = attempt.get("error")
    return 0.0 if attempt.get("ok") else 1.0


def p_ledger_drift_findings(src: Sources) -> float | None:
    from . import ledger_check

    h = ledger_check.health(src.store, src.now())
    if h.get("last_check") is None:
        return None
    return float(h.get("findings") or 0) if h.get("alert") == "ledger_drift" else 0.0


def p_ledger_check_stale(src: Sources) -> float | None:
    from . import ledger_check

    h = ledger_check.health(src.store, src.now())
    if h.get("last_check") is None:
        return None
    return 1.0 if h.get("alert") == "ledger_check_stale" else 0.0


def p_database_gb(src: Sources) -> float | None:
    from .store import PostgresStore

    if isinstance(src.store, PostgresStore):
        v = _scalar(src, "SELECT pg_database_size(current_database()) AS n")
        return None if v is None else round(v / 1e9, 3)
    path = getattr(src.store, "path", None)
    if path and os.path.exists(str(path)):
        return round(os.path.getsize(str(path)) / 1e9, 3)
    return None


def p_qpu_seconds_1h(src: Sources) -> float | None:
    return _scalar(src, "SELECT COALESCE(SUM(seconds), 0) AS n FROM hardware_jobs WHERE finished > ?", (_since(src, 3600),))


def p_batteries_drained_1h(src: Sources) -> float | None:
    from .batteries import would_charge_micro

    try:
        rows = src.store.query("SELECT delta, meta FROM battery_ledger WHERE reason = 'drain' AND ts > ? LIMIT 200000", (_since(src, 3600),))
    except Exception:  # noqa: BLE001
        return None
    total = 0
    for r in rows:
        total += max(0, -int(r["delta"] or 0))
        with contextlib.suppress(ValueError, TypeError):
            total += would_charge_micro(json.loads(r.get("meta") or "{}") or {})
    return float(total)


def p_hardware_jobs_failed_1h(src: Sources) -> float | None:
    return _scalar(src, "SELECT COUNT(*) AS n FROM hardware_jobs WHERE finished > ? AND status IN ('error', 'submit_failed')", (_since(src, 3600),))


def rotation_dates(env: Mapping[str, str] | None = None) -> dict[str, date]:
    """``QSTUDIO_KEY_ROTATED_ON=NAME=YYYY-MM-DD,...``: when each key or provider token was last rotated."""
    env = qstudio_config.environ if env is None else env
    out: dict[str, date] = {}
    for part in (env.get("QSTUDIO_KEY_ROTATED_ON") or "").split(","):
        if not part.strip():
            continue
        name, _, value = part.partition("=")
        out[name.strip()] = date.fromisoformat(value.strip())
    return out


def p_key_rotation_age_days(src: Sources) -> float | None:
    try:
        dates = rotation_dates()
    except ValueError:
        return None
    if not dates:
        return None  # no dates recorded: nothing to compare (an owner decision, CLOUD_CONFIG_CHECKLIST.md)
    today = datetime.fromtimestamp(src.now(), tz=timezone.utc).date()
    ages = {name: (today - d).days for name, d in dates.items()}
    src.detail["oldest"] = max(ages, key=lambda n: ages[n])
    return float(max(ages.values()))


PROBES: dict[str, Callable[[Sources], float | None]] = {
    "queue_depth_max": p_queue_depth_max,
    "queue_oldest_age_s": p_queue_oldest_age_s,
    "queue_fill_ratio": p_queue_fill_ratio,
    "sim_workers_missing": p_sim_workers_missing,
    "dead_letters_24h": p_dead_letters_24h,
    "scheduler_loops_stalled": p_scheduler_loops_stalled,
    "backup_age_h": p_backup_age_h,
    "backup_last_failed": p_backup_last_failed,
    "ledger_drift_findings": p_ledger_drift_findings,
    "ledger_check_stale": p_ledger_check_stale,
    "database_gb": p_database_gb,
    "qpu_seconds_1h": p_qpu_seconds_1h,
    "batteries_drained_1h": p_batteries_drained_1h,
    "hardware_jobs_failed_1h": p_hardware_jobs_failed_1h,
    "key_rotation_age_days": p_key_rotation_age_days,
}


def metrics_query(expr: str, url: str | None = None, client: Any = None) -> float | None:
    """The largest value of a MetricsQL instant query, or None (no store, no series, or the store failed)."""
    url = (url if url is not None else qstudio_config.environ.get("QSTUDIO_METRICS_URL") or "").rstrip("/")
    if not url:
        return None
    import httpx

    get = client.get if client is not None else httpx.get
    r = get(f"{url}/api/v1/query", params={"query": expr}, timeout=10)
    r.raise_for_status()
    values = []
    for series in (r.json().get("data") or {}).get("result") or []:
        with contextlib.suppress(ValueError, TypeError, IndexError):
            v = float(series["value"][1])
            if v == v:  # not NaN
                values.append(v)
    return max(values) if values else None


# -- evaluation ----------------------------------------------------------------------------------------------


@dataclass
class Result:
    alert: Alert
    state: str  # ok | breaching | no_data | error | external | unverified (a metrics alert not yet verified)
    value: float | None
    detail: dict[str, Any] = field(default_factory=dict)

    def view(self) -> dict[str, Any]:
        return {"id": self.alert.id, "severity": self.alert.severity, "source": self.alert.source, "state": self.state, "value": self.value, "comparison": self.alert.comparison, "threshold": self.alert.threshold, "for_s": self.alert.for_s, "runbook": self.alert.runbook, **({"detail": self.detail} if self.detail else {})}


def evaluate(alert: Alert, src: Sources, metrics: Callable[[str], float | None] = metrics_query, verified: set[str] | None = None) -> Result:
    """One alert now. A ``metrics`` alert not in ``verified`` (``qstudio alerts verify-metrics`` has not seen its
    series in the metrics store) is ``unverified`` instead of ``ok`` or ``no_data``: a query on a misspelt series
    name answers nothing and would look healthy for ever. A breach still breaches (marked ``unverified``)."""
    res = _evaluate(alert, src, metrics)
    if alert.source == "metrics" and alert.id not in (verified if verified is not None else verified_alerts(src.store)):
        if res.state in ("ok", "no_data"):
            return Result(alert, "unverified", res.value, {**res.detail, "why": "its series were never confirmed in the metrics store: run `qstudio alerts verify-metrics` on staging"})
        res.detail["unverified"] = True
    return res


def _evaluate(alert: Alert, src: Sources, metrics: Callable[[str], float | None]) -> Result:
    if alert.source == "external":
        return Result(alert, "external", None)
    detail: dict[str, Any] = {}
    try:
        if alert.source == "probe":
            src.detail = detail
            value = PROBES[str(alert.probe)](src)
        else:
            value = metrics(str(alert.expr))
    except Exception as exc:  # noqa: BLE001 - a probe that fails is reported, never raised
        return Result(alert, "error", None, {"error": f"{type(exc).__name__}: {str(exc)[:200]}"})
    if value is None:
        return Result(alert, "no_data", None, detail)
    return Result(alert, "breaching" if breaches(value, alert.comparison, alert.threshold) else "ok", round(float(value), 4), detail)


def evaluate_all(src: Sources, alerts: list[Alert] | None = None, metrics: Callable[[str], float | None] = metrics_query, only: str | None = None) -> list[Result]:
    verified = verified_alerts(src.store)
    return [evaluate(a, src, metrics, verified) for a in (alerts if alerts is not None else load()) if only is None or a.id == only]


# -- verifying the metrics alerts' series (owner decision 4) -------------------------------------------------


def verification(store: Any) -> dict[str, Any]:
    """The last ``verify-metrics`` record: ``{"ts", "url", "alerts": {id: {"ok", "detail", "checked"}}}``."""
    with contextlib.suppress(Exception):
        raw = store.meta(META_METRICS_VERIFIED)
        if raw:
            return dict(json.loads(raw))
    return {}


def verified_alerts(store: Any) -> set[str]:
    return {aid for aid, r in (verification(store).get("alerts") or {}).items() if isinstance(r, dict) and r.get("ok")}


def record_verification(store: Any, results: Mapping[str, Mapping[str, Any]], *, url: str, now: float | None = None) -> dict[str, Any]:
    """Keep each alert's latest result (an alert not checked this time keeps its earlier one)."""
    rec = verification(store)
    alerts = dict(rec.get("alerts") or {})
    ts = time.time() if now is None else now
    for aid, r in results.items():
        alerts[aid] = {**dict(r), "checked": ts}
    rec = {"ts": ts, "url": url, "alerts": alerts}
    store.set_meta(META_METRICS_VERIFIED, json.dumps(rec, separators=(",", ":"), default=str))
    return rec


def unverified_count(store: Any, alerts: list[Alert] | None = None) -> int:
    """``data_safety.alerts_unverified`` of ``/health``: metrics alerts not (yet) verified against the store."""
    alerts = alerts if alerts is not None else load()
    ok = verified_alerts(store)
    return sum(1 for a in alerts if a.source == "metrics" and a.id not in ok)


_SELECTOR = re.compile(r'\{__name__="([^"]+)"([^}]*)\}')
_LABEL = re.compile(r'([A-Za-z_][A-Za-z0-9_]*)\s*(?:=~|!~|!=|=)')
_BY = re.compile(r'\bby\s*\(([^)]*)\)')


def series_in(expr: str) -> list[tuple[str, set[str]]]:
    """The series an expression reads: ``(name, label names)`` per ``{__name__="..."}`` selector. Labels a ``by
    (...)`` groups on are expected on every series of the expression (``le`` of a histogram)."""
    by = {x.strip() for m in _BY.finditer(expr) for x in m[1].split(",") if x.strip()}
    out: dict[str, set[str]] = {}
    for m in _SELECTOR.finditer(expr):
        labels = {lm[1] for lm in _LABEL.finditer(m[2])} | by
        out.setdefault(m[1], set()).update(labels)
    return list(out.items())


def verify_metrics(alerts: list[Alert], url: str, client: Any = None) -> dict[str, dict[str, Any]]:
    """Per metrics alert: every series it reads exists in the store, with every label it filters or groups on, and
    the expression itself runs. ``{id: {"ok", "detail", "series"}}``."""
    import httpx

    get = client.get if client is not None else httpx.get
    base = url.rstrip("/")

    def query(q: str) -> list[Any]:
        r = get(f"{base}/api/v1/query", params={"query": q}, timeout=15)
        r.raise_for_status()
        body = r.json()
        if body.get("status", "success") != "success":
            raise ValueError(str(body.get("error") or body)[:200])
        return list((body.get("data") or {}).get("result") or [])

    out: dict[str, dict[str, Any]] = {}
    for a in alerts:
        if a.source != "metrics":
            continue
        problems: list[str] = []
        found: dict[str, list[str]] = {}
        try:
            for name, labels in series_in(str(a.expr)):
                if not query(f'count({{__name__="{name}"}})'):
                    problems.append(f"no series {name}")
                    continue
                found[name] = []
                for label in sorted(labels):
                    if query(f'count({{__name__="{name}", {label}!=""}})'):
                        found[name].append(label)
                    else:
                        problems.append(f"{name} has no label {label}")
            query(str(a.expr))
        except Exception as exc:  # noqa: BLE001 - one alert's failure is its result
            problems.append(f"{type(exc).__name__}: {str(exc)[:200]}")
        if not series_in(str(a.expr)):
            problems.append("the expression names no {__name__=...} series")
        out[a.id] = {"ok": not problems, "detail": "; ".join(problems) or "every series and label exists; the query runs", "series": found}
    return out


# -- state and delivery --------------------------------------------------------------------------------------


def webhook_settings(env: Mapping[str, str] | None = None) -> tuple[str, str]:
    env = qstudio_config.environ if env is None else env
    return (env.get("QSTUDIO_ALERT_WEBHOOK_URL") or "").strip(), (env.get("QSTUDIO_ALERT_WEBHOOK_SECRET") or "").strip()


def payload(result: Result, state: str, now: float) -> dict[str, Any]:
    a = result.alert
    env = qstudio_config.environ.get("QSTUDIO_ENV") or "development"
    value = "no data" if result.value is None else f"{result.value:g}"
    verb = "FIRING" if state == "firing" else "RESOLVED" if state == "resolved" else state.upper()
    return {
        "id": f"{a.id}:{state}:{int(now)}",
        "alert": a.id,
        "severity": a.severity,
        "state": state,
        "value": result.value,
        "comparison": a.comparison,
        "threshold": a.threshold,
        "summary": a.summary,
        "runbook": a.runbook,
        "environment": env,
        "time": now,
        "text": f"[{verb}] [{a.severity}] {a.id} ({env}): {a.summary} Value {value} {a.comparison} {a.threshold:g}. Runbook: {a.runbook}",
    }


def _sign(secret: str, body: str, ts: int | None = None) -> str:
    """``t=<unix>,v1=<hex HMAC-SHA256 of "t.body">``: the receiver recomputes it with the shared secret."""
    import hashlib
    import hmac
    import time

    t = str(int(ts if ts is not None else time.time()))
    return f"t={t},v1={hmac.new(secret.encode(), f'{t}.{body}'.encode(), hashlib.sha256).hexdigest()}"


def deliver(body: dict[str, Any], *, url: str | None = None, secret: str | None = None, post: Callable[..., Any] | None = None) -> tuple[bool, str]:
    """POST one notification; ``(delivered, detail)``. Never raises."""
    env_url, env_secret = webhook_settings()
    url = env_url if url is None else url
    secret = env_secret if secret is None else secret
    if not url:
        return False, "QSTUDIO_ALERT_WEBHOOK_URL is not set: the alert is only in the logs"
    text = json.dumps(body, separators=(",", ":"), default=str)
    headers = {"content-type": "application/json", "X-Qstudio-Event-Id": str(body.get("id")), "X-Qstudio-Event-Type": "ops.alert"}
    if secret:
        headers["X-Qstudio-Signature"] = _sign(secret, text)
    try:
        if post is None:
            import httpx

            post = httpx.post
        r = post(url, content=text, headers=headers, timeout=10)
    except Exception as exc:  # noqa: BLE001
        return False, f"{type(exc).__name__}: {str(exc)[:200]}"
    code = int(getattr(r, "status_code", 0))
    return 200 <= code < 300, f"answered {code}"


class Evaluator:
    """The ``ops-alerts`` loop's state machine: ok → pending → firing (notified) → resolved (notified) → ok."""

    def __init__(self, store: Any, jobs: Any = None, loops: Any = None, *, alerts: list[Alert] | None = None, now: Callable[[], float] = time.time,
                 metrics: Callable[[str], float | None] = metrics_query, send: Callable[[dict[str, Any]], tuple[bool, str]] | None = None) -> None:
        self.store, self.jobs, self.loops = store, jobs, loops
        self.alerts = alerts
        self.now = now
        self.metrics = metrics
        self.send = send or (lambda body: deliver(body))

    def _state(self) -> dict[str, Any]:
        with contextlib.suppress(Exception):
            raw = self.store.meta(META_STATE)
            if raw:
                return dict(json.loads(raw))
        return {}

    def tick(self) -> list[dict[str, Any]]:
        """One pass: every alert evaluated, states moved, notifications sent. Returns the notifications sent or due."""
        now = self.now()
        alerts = self.alerts if self.alerts is not None else load()
        state = self._state()
        sent: list[dict[str, Any]] = []
        src = Sources(self.store, self.jobs, self.loops, now=lambda: now)
        for res in evaluate_all(src, alerts, self.metrics):
            if res.state == "external":
                continue
            a = res.alert
            st = state.get(a.id) or {"state": "ok"}
            if res.state == "error":
                log.warning("alert %s could not be evaluated: %s", a.id, res.detail.get("error"), extra={"event": "alert.error", "alert": a.id})
            if res.state == "breaching":
                if st["state"] == "ok":
                    st = {"state": "pending", "since": now}
                if st["state"] == "pending" and now - float(st.get("since") or now) >= a.for_s:
                    st = {"state": "firing", "since": st.get("since", now), "fired": now, "notified": False}
                    log.error("ALERT %s firing (%s): %s value %s %s %g; runbook %s", a.id, a.severity, a.summary, res.value, a.comparison, a.threshold, a.runbook, extra={"event": "alert.firing", "alert": a.id})
                st["value"] = res.value
            elif res.state == "ok":
                if st["state"] == "firing":
                    log.warning("ALERT %s resolved: value %s", a.id, res.value, extra={"event": "alert.resolved", "alert": a.id})
                    body = payload(res, "resolved", now)
                    ok, why = self.send(body)
                    sent.append({**body, "delivered": ok, "detail": why})
                    if not ok:
                        log.warning("alert %s: resolution not delivered: %s", a.id, why, extra={"event": "alert.delivery_failed", "alert": a.id})
                st = {"state": "ok", "value": res.value}
            # no_data / error / unverified: a firing alert stays firing; a pending one waits.
            if st["state"] == "firing" and not st.get("notified"):
                body = payload(res, "firing", now)
                ok, why = self.send(body)
                sent.append({**body, "delivered": ok, "detail": why})
                if ok:
                    st["notified"] = True
                else:
                    log.error("alert %s: notification not delivered: %s", a.id, why, extra={"event": "alert.delivery_failed", "alert": a.id})
            state[a.id] = st
        with contextlib.suppress(Exception):
            self.store.set_meta(META_STATE, json.dumps(state, separators=(",", ":"), default=str))
            self.store.set_meta(META_LAST_EVAL, json.dumps({"ts": now}))
        return sent


def interval_s() -> float:
    try:
        return max(5.0, float(qstudio_config.environ.get("QSTUDIO_ALERT_EVAL_S") or 60))
    except ValueError:
        return 60.0


def enabled(env: Mapping[str, str] | None = None) -> bool:
    env = qstudio_config.environ if env is None else env
    return (env.get("QSTUDIO_ALERTS") or "on").strip().lower() not in ("0", "off", "false", "no")


def no_alerts_override(env: Mapping[str, str] | None = None) -> bool:
    """``QSTUDIO_ALLOW_NO_ALERTS=yes``: start without anywhere to deliver alerts (staging, one-off use only)."""
    env = qstudio_config.environ if env is None else env
    return (env.get(OVERRIDE_ENV) or "").strip().lower() == "yes"


def _env_name(env: Mapping[str, str]) -> str:
    return (env.get("QSTUDIO_ENV") or "development").strip().lower() or "development"


def record_delivery(store: Any, env: Mapping[str, str] | None = None, now: float | None = None) -> dict[str, Any]:
    """At the scheduler's start: whether alerts can reach anyone, kept in ``meta`` for ``/health`` (every API replica
    reads it there; the webhook is a scheduler variable). The override is logged as an error at every start."""
    env = qstudio_config.environ if env is None else env
    url, _ = webhook_settings(env)
    rec = {"webhook": bool(url), "override": no_alerts_override(env), "alerts": enabled(env), "env": _env_name(env), "ts": time.time() if now is None else now}
    if rec["override"]:
        log.error("%s=yes: operations alerts may reach nobody (webhook %s, alerts %s). Staging and one-off use only: /api/health shows the critical alert "
                  "alerts_not_delivered until QSTUDIO_ALERT_WEBHOOK_URL is set and the override removed", OVERRIDE_ENV, "set" if rec["webhook"] else "NOT set",
                  "on" if rec["alerts"] else "OFF", extra={"event": "alert.override", "alert": "alerts_not_delivered"})
    with contextlib.suppress(Exception):
        store.set_meta(META_DELIVERY, json.dumps(rec, separators=(",", ":")))
    return rec


def delivery_health(store: Any, env: Mapping[str, str] | None = None) -> dict[str, Any]:
    """``data_safety.alert_delivery`` of ``/health``: ``alert: alerts_not_delivered`` (severity critical) when the
    override is on (this process's variable, or the scheduler's record), or when a staging or production scheduler
    recorded no webhook or alerts off. Development without a scheduler record: nothing to say."""
    env = qstudio_config.environ if env is None else env
    rec: dict[str, Any] | None = None
    with contextlib.suppress(Exception):
        raw = store.meta(META_DELIVERY)
        rec = dict(json.loads(raw)) if raw else None
    out: dict[str, Any] = {"override": no_alerts_override(env) or bool(rec and rec.get("override"))}
    if rec is not None:
        out.update(webhook=bool(rec.get("webhook")), alerts_on=bool(rec.get("alerts", True)), recorded=rec.get("ts"))
    unreachable = rec is not None and rec.get("env") in ("staging", "production") and not (rec.get("webhook") and rec.get("alerts", True))
    if out["override"] or unreachable:
        out["alert"] = "alerts_not_delivered"
        out["severity"] = "critical"
    return out


def start(store: Any, jobs: Any = None) -> Any:
    """The scheduler's ``ops-alerts`` loop (leader only), and the queue gauges for the metrics store."""
    import threading

    from . import telemetry
    from .lifecycle import draining, loops

    def queue_points() -> list[tuple[float, dict[str, Any]]]:
        snap = queue_snapshot(Sources(store, jobs))
        return [(float(q["depth"]), {"queue": name}) for name, q in snap["queues"].items()]

    def oldest_points() -> list[tuple[float, dict[str, Any]]]:
        snap = queue_snapshot(Sources(store, jobs))
        return [(float(q["oldest_age_s"] or 0.0), {"queue": name}) for name, q in snap["queues"].items()]

    def dead_points() -> list[tuple[float, dict[str, Any]]]:
        snap = queue_snapshot(Sources(store, jobs))
        return [] if snap["dead_letters"] is None else [(float(snap["dead_letters"]), {})]

    def worker_points() -> list[tuple[float, dict[str, Any]]]:
        snap = queue_snapshot(Sources(store, jobs))
        counts: dict[tuple[str, str], int] = {}
        for w in snap["workers"]:
            for kind in w["kinds"] or ["none"]:
                key = (kind, "busy" if w["run_id"] else "idle")
                counts[key] = counts.get(key, 0) + 1
        return [(float(n), {"kind": k, "state": s}) for (k, s), n in sorted(counts.items())]

    def loop_points() -> list[tuple[float, dict[str, Any]]]:
        return [(age, {"loop": name}) for name, age in loops.ages().items()]

    telemetry.register_gauge_source("qstudio.queue.depth", queue_points)
    telemetry.register_gauge_source("qstudio.queue.oldest_age", oldest_points)
    telemetry.register_gauge_source("qstudio.queue.dead_letters", dead_points)
    telemetry.register_gauge_source("qstudio.workers", worker_points)
    telemetry.register_gauge_source("qstudio.scheduler.loop_age", loop_points)
    record_delivery(store)
    if not enabled():
        log.warning("operations alerts are off (QSTUDIO_ALERTS=off): nothing is evaluated or delivered")
        return None
    try:
        alerts = load()
    except Exception:  # noqa: BLE001 - a broken catalogue must not stop the scheduler; it is logged every start
        log.exception("operations alerts: the catalogue could not be loaded; no alert is evaluated", extra={"event": "alert.catalogue_invalid"})
        return None
    url, _ = webhook_settings()
    if not url:
        log.warning("operations alerts: QSTUDIO_ALERT_WEBHOOK_URL is not set; firing alerts are only logged (event=alert.firing)")
    every = interval_s()
    ev = Evaluator(store, jobs, loops, alerts=alerts)
    loops.register("ops-alerts", every)

    def loop() -> None:
        while not draining.is_set():
            with loops.tick("ops-alerts", every):
                try:
                    ev.tick()
                except Exception:  # noqa: BLE001 - the next pass retries
                    log.exception("operations alerts pass failed")
            time.sleep(every)

    t = threading.Thread(target=loop, name="qstudio-ops-alerts", daemon=True)
    t.start()
    return t


# -- outside checks (owner decision 3) ------------------------------------------------------------------------

#: What only the owner can set up outside Studio (docs/release/OWNER_ACTIONS.md). Once one is set up and seen
#: working, the owner adds its id to QSTUDIO_OUTSIDE_CHECKS_CONFIRMED on the api service; `/health` lists the rest
#: under ``outside_checks.unconfirmed`` and ``qstudio verify-deploy`` warns about them.
OUTSIDE_CHECKS: dict[str, str] = {
    "uptime": "an outside uptime check on /api/readyz (alert api-down)",
    "health-keyword": "an outside keyword check that /api/health reports no alerts (alert health-alerts-present)",
    "tls": "a certificate-expiry check on the public domain (alert tls-certificate-expiry)",
    "railway-usage": "Railway usage alerts and volume graphs (alert volume-usage)",
    "on-call-webhook": "the on-call webhook receives `qstudio alerts test` (a person sees it)",
    "key-rotation": "QSTUDIO_KEY_ROTATED_ON holds the date of every key (alert key-rotation-due)",
}


def outside_checks(env: Mapping[str, str] | None = None) -> dict[str, list[str]]:
    """``QSTUDIO_OUTSIDE_CHECKS_CONFIRMED=id,...``: the outside checks the owner confirmed working; the rest unconfirmed."""
    env = qstudio_config.environ if env is None else env
    named = [x.strip() for x in (env.get("QSTUDIO_OUTSIDE_CHECKS_CONFIRMED") or "").split(",") if x.strip()]
    return {"confirmed": [x for x in named if x in OUTSIDE_CHECKS], "unconfirmed": [c for c in OUTSIDE_CHECKS if c not in named], "unknown": [x for x in named if x not in OUTSIDE_CHECKS]}


# -- /health: is the scheduler alive? ------------------------------------------------------------------------


def scheduler_health(store: Any, now: float | None = None) -> dict[str, Any]:
    """``data_safety.scheduler`` of ``/health``: the leader lock and the alerts loop's last pass. ``alert:
    scheduler_down`` when the lock expired more than 60 s ago, or the loop has not evaluated for 5 minutes
    (both only once a scheduler has run against this database, so a fresh one does not alert)."""
    now = time.time() if now is None else now
    out: dict[str, Any] = {"leader": None, "alerts_last_eval_age_s": None}
    with contextlib.suppress(Exception):
        raw = store.meta("leader:scheduler")
        if raw:
            held = json.loads(raw)
            expires = float(held.get("expires") or 0)
            out["leader"] = "held" if expires > now else "expired"
            out["leader_expired_s"] = round(max(0.0, now - expires), 1)
    with contextlib.suppress(Exception):
        raw = store.meta(META_LAST_EVAL)
        if raw:
            out["alerts_last_eval_age_s"] = round(max(0.0, now - float(json.loads(raw)["ts"])), 1)
    late_eval = out["alerts_last_eval_age_s"] is not None and out["alerts_last_eval_age_s"] > max(300.0, 3 * interval_s()) and enabled()
    if (out["leader"] == "expired" and out.get("leader_expired_s", 0) > 60) or late_eval:
        out["alert"] = "scheduler_down"
    return out


# -- CLI -----------------------------------------------------------------------------------------------------


def _open() -> Sources:
    from .store import open_store

    store = open_store()
    jobs = None
    url = qstudio_config.environ.get("QSTUDIO_REDIS_URL")
    if url:
        from .jobs import RedisJobs

        jobs = RedisJobs(url, worker_id="qstudio-cli")
    return Sources(store, jobs)


def _table(rows: list[list[str]]) -> str:
    widths = [max(len(r[i]) for r in rows) for i in range(len(rows[0]))]
    return "\n".join("  ".join(c.ljust(widths[i]) for i, c in enumerate(r)).rstrip() for r in rows)


def main(argv: list[str] | None = None, *, sources: Sources | None = None, client: Any = None) -> int:
    parser = argparse.ArgumentParser(prog="qstudio", description="Operations alerts and queue status (Phase 2.5 M7).")
    top = parser.add_subparsers(dest="area", required=True)
    al = top.add_parser("alerts", help="the alert catalogue (config/alerts.yaml)")
    asub = al.add_subparsers(dest="cmd", required=True)
    p = asub.add_parser("list", help="every alert: id, severity, source, condition, runbook")
    p.add_argument("--json", action="store_true")
    p = asub.add_parser("check", help="evaluate the probe and metrics alerts once with this shell's settings; exit 1 if any breaches")
    p.add_argument("--json", action="store_true")
    p.add_argument("--only", help="one alert id")
    p.add_argument("--deliver", action="store_true", help="also send a notification for each breaching alert to QSTUDIO_ALERT_WEBHOOK_URL")
    asub.add_parser("test", help="send one signed test notification to QSTUDIO_ALERT_WEBHOOK_URL")
    p = asub.add_parser("verify-metrics", help="staging, after warm-up: confirm every metrics alert's series and labels exist in the metrics store; recorded per alert in meta")
    p.add_argument("--metrics-url", help="VictoriaMetrics URL (default QSTUDIO_METRICS_URL)")
    p.add_argument("--warmup-s", type=float, default=0.0, help="wait this long first (the services must have exported their metrics)")
    p.add_argument("--only", help="one alert id")
    p.add_argument("--json", action="store_true")
    q = top.add_parser("queue", help="the run queues (Redis)")
    qsub = q.add_subparsers(dest="cmd", required=True)
    p = qsub.add_parser("status", help="depth and oldest job per queue, live workers, dead letters")
    p.add_argument("--json", action="store_true")
    p = qsub.add_parser("dead", help="the dead letters (jobs delivered QSTUDIO_QUEUE_MAX_ATTEMPTS times)")
    p.add_argument("--limit", type=int, default=50)
    p.add_argument("--json", action="store_true")
    args = parser.parse_args(argv)

    if args.area == "alerts" and args.cmd == "list":
        alerts = load()
        if args.json:
            print(json.dumps([a.view() for a in alerts], indent=2))
        else:
            rows = [["ID", "SEVERITY", "SOURCE", "CONDITION", "FOR", "RUNBOOK"]]
            rows += [[a.id, a.severity, a.source, f"{a.probe or ('query' if a.expr else 'outside check')} {a.comparison} {a.threshold:g}", f"{a.for_s:g}s", a.runbook] for a in alerts]
            print(_table(rows))
        return 0
    if args.area == "alerts" and args.cmd == "test":
        now = time.time()
        sample = Alert("test-notification", "info", "A test notification from `qstudio alerts test`; nothing is wrong.", "probe", ">=", 1, 0, "docs/operations/runbooks/README.md", probe="queue_depth_max")
        ok, why = deliver(payload(Result(sample, "breaching", 1.0), "test", now))
        print(("delivered: " if ok else "NOT delivered: ") + why)
        return 0 if ok else 1

    if args.area == "alerts" and args.cmd == "verify-metrics":
        url = (args.metrics_url or qstudio_config.environ.get("QSTUDIO_METRICS_URL") or "").strip()
        if not url:
            print("verify-metrics needs --metrics-url (or QSTUDIO_METRICS_URL): the staging metrics store", file=sys.stderr)
            return 2
        if args.warmup_s > 0:
            print(f"waiting {args.warmup_s:g} s for the services to export their metrics ...", file=sys.stderr)
            time.sleep(args.warmup_s)
        alerts = [a for a in load() if a.source == "metrics" and (args.only is None or a.id == args.only)]
        results = verify_metrics(alerts, url, client)
        src = sources or _open()
        record_verification(src.store, results, url=url)
        if args.json:
            print(json.dumps([{"id": aid, **r} for aid, r in results.items()], indent=2, default=str))
        else:
            print(_table([["ID", "RESULT", "DETAIL"]] + [[aid, "pass" if r["ok"] else "FAIL", r["detail"]] for aid, r in results.items()]))
            print(f"\nrecorded in meta {META_METRICS_VERIFIED}; unverified metrics alerts now: {unverified_count(src.store)}")
        return 0 if all(r["ok"] for r in results.values()) else 1

    src = sources or _open()
    if args.area == "alerts":
        results = evaluate_all(src, only=args.only)
        if args.only and not results:
            print(f"no alert {args.only!r}", file=sys.stderr)
            return 2
        if args.deliver:
            now = time.time()
            for r in results:
                if r.state == "breaching":
                    ok, why = deliver(payload(r, "firing", now))
                    r.detail["delivery"] = ("delivered, " if ok else "not delivered, ") + why
        if args.json:
            print(json.dumps([r.view() for r in results], indent=2, default=str))
        else:
            rows = [["ID", "SEVERITY", "STATE", "VALUE", "THRESHOLD", "RUNBOOK"]]
            for r in results:
                rows.append([r.alert.id, r.alert.severity, r.state, "-" if r.value is None else f"{r.value:g}", "-" if r.alert.source == "external" else f"{r.alert.comparison} {r.alert.threshold:g}", r.alert.runbook])
            print(_table(rows))
            for r in results:
                if r.detail:
                    print(f"  {r.alert.id}: {json.dumps(r.detail, default=str)}")
        return 1 if any(r.state == "breaching" for r in results) else 0
    if args.cmd == "status":
        snap = queue_snapshot(src)
        if args.json:
            print(json.dumps(snap, indent=2, default=str))
            return 0
        print(f"source: {snap['source']}")
        rows = [["QUEUE", "DEPTH", "OLDEST (s)"]] + [[n, str(q["depth"]), "-" if q["oldest_age_s"] is None else f"{q['oldest_age_s']:g}"] for n, q in snap["queues"].items()]
        print(_table(rows))
        if snap["source"] == "redis":
            print(f"\nworkers: {len(snap['workers'])} live")
            if snap["workers"]:
                print(_table([["WORKER", "KINDS", "RUN IN HAND", "BEAT AGE (s)", "HOST", "PID"]] + [[w["id"], ",".join(w["kinds"]), w["run_id"] or "-", f"{w['beat_age_s']:g}", str(w["host"]), str(w["pid"])] for w in snap["workers"]]))
            print(f"\ndead letters: {snap['dead_letters']} ({snap['dead_24h']} in the last 24 h)")
        return 0
    rows_d = dead_letters(src, args.limit)
    if args.json:
        print(json.dumps(rows_d, indent=2, default=str))
    elif not rows_d:
        print("no dead letters" + ("" if _redis(src) is not None else " (no Redis queue configured)"))
    else:
        print(_table([["RUN", "KIND", "ATTEMPT", "DEAD AT (UTC)", "REASON"]] + [[str(d["run_id"]), str(d["kind"]), str(d["attempt"]), datetime.fromtimestamp(float(d["dead"] or 0), tz=timezone.utc).strftime("%Y-%m-%d %H:%M:%S"), str(d["reason"])[:100]] for d in rows_d]))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
