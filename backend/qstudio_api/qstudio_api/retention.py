"""Retention and deletion jobs (Phase 2.5 M6), run by the scheduler leader; each writes an audit entry.

Defaults keep today's behaviour: the owner has not approved any new period (``docs/release/LEGAL_INPUTS.md`` §4
lists them as proposals), so every new job is **off** (keep) until its setting gives a number of days.

=====================  =====================================================  ==========================================
Job                    What it removes                                        Setting (default)
=====================  =====================================================  ==========================================
``trash``              projects and workflows in the Trash longer than N days ``QSTUDIO_TRASH_DAYS`` (30, as before)
``artifacts``          artifacts outside each workflow's retention policy     the policies (``/v1/retention``; as before)
``runs``               finished runs older than N days, their stored result   ``QSTUDIO_RETAIN_RUNS_DAYS`` (keep)
                       object (unless another run still points at it), their
                       result-cache and provenance rows
``run_logs``           the event log of finished runs older than N days       ``QSTUDIO_RETAIN_RUN_LOGS_DAYS`` (keep)
``caches``             result, stage and middleware cache rows older than N   ``QSTUDIO_RETAIN_CACHE_DAYS`` (keep)
=====================  =====================================================  ==========================================

Scheduled account deletions are purged by ``account_enforcer.purge_due`` (its own loop), which writes its own
audit entry (``account.purge``). The Batteries ledger, its periods and checkpoints and the audit trails are never
removed by any job.

Every job that removed something (or failed) writes one ``platform_audit`` row (actor ``scheduler:retention``,
action ``retention.<job>``, the counts in ``detail``) and adds to the ``qstudio.retention.deleted`` metric.
``qstudio retention run [--dry-run]`` runs them by hand.

Backups: a removed row or object stays in the backups taken before, until those age out under the backup
retention (``backup.py``; at most 8 weeks and a few days with the defaults). Nothing is removed from a backup.
"""

from __future__ import annotations

import argparse
import json
import logging
import qstudio_config
import sys
import threading
import time
from collections.abc import Callable
from typing import Any

log = logging.getLogger("qstudio.retention")

DAY = 86400.0
ACTOR = "scheduler:retention"
PLATFORM_ORG = "_platform"
#: Run statuses a retention job may remove (never a queued, running or paused run).
FINISHED = ("succeeded", "failed", "cancelled", "blocked")


def days(name: str, default: float | None = None) -> float | None:
    """A retention period in days from the environment; None (keep) when unset, empty, 0 or ``keep``."""
    raw = (qstudio_config.environ.get(name) or "").strip().lower()
    if not raw:
        return default
    if raw in ("keep", "0", "off", "never"):
        return None
    value = float(raw)
    if value <= 0:
        return None
    return value


def trash_days() -> float:
    got = days("QSTUDIO_TRASH_DAYS", 30.0)
    return 30.0 if got is None else got


def _audit(store: Any, job: str, detail: dict[str, Any], result: str = "ok", org_id: str = PLATFORM_ORG) -> None:
    from . import audit

    audit.ensure(store)
    audit.record(store, actor=ACTOR, org_id=org_id, action=f"retention.{job}", result=result, detail=detail)


def _count(store: Any, sql: str, args: tuple[Any, ...]) -> int:
    return int(store.query(sql, args)[0]["n"])


def _has_table(store: Any, table: str) -> bool:
    try:
        store.query(f'SELECT 1 FROM "{table}" LIMIT 1')  # noqa: S608 - fixed names
        return True
    except Exception:  # noqa: BLE001
        return False


# -- the jobs ------------------------------------------------------------------------------------------------


def job_trash(store: Any, ctx: dict[str, Any], now: float, dry_run: bool) -> dict[str, Any]:
    cutoff = now - trash_days() * DAY
    if dry_run:
        wfs = _count(store, "SELECT COUNT(*) AS n FROM project_workflows WHERE deleted_at IS NOT NULL AND deleted_at < ?", (cutoff,))
        projects = _count(store, "SELECT COUNT(*) AS n FROM projects WHERE deleted_at IS NOT NULL AND deleted_at < ?", (cutoff,))
        return {"days": trash_days(), "workflows": wfs, "projects": projects}
    if ctx.get("projects") is None:
        return {"skipped": "no projects service"}
    got = ctx["projects"].purge_expired(now=now)
    return {"days": trash_days(), **got}


def job_artifacts(store: Any, ctx: dict[str, Any], now: float, dry_run: bool) -> dict[str, Any]:
    arts = ctx.get("artifacts")
    if arts is None:
        return {"skipped": "no artifact service"}
    deleted = freed = kept = 0
    orgs = [r["org_id"] for r in store.query("SELECT DISTINCT org_id FROM retention_policies", ())]
    if dry_run:
        return {"orgs_with_policies": len(orgs)}
    for org in orgs:
        res = arts.enforce(org, now=now)
        deleted += len(res["deleted"])
        freed += int(res["freed_bytes"])
        kept += len(res["kept"])
    return {"orgs": len(orgs), "artifacts": deleted, "freed_bytes": freed, "kept_for_dependents": kept}


def job_runs(store: Any, ctx: dict[str, Any], now: float, dry_run: bool) -> dict[str, Any]:
    d = days("QSTUDIO_RETAIN_RUNS_DAYS")
    if d is None:
        return {"skipped": "keep (QSTUDIO_RETAIN_RUNS_DAYS unset)"}
    cutoff = now - d * DAY
    marks = ", ".join("?" * len(FINISHED))
    doomed = store.query(f"SELECT id, org_id, result_ref FROM runs WHERE created < ? AND status IN ({marks})", (cutoff, *FINISHED))
    if dry_run:
        return {"days": d, "runs": len(doomed)}
    objects = ctx.get("objects")
    removed_objects = 0
    by_org: dict[str, int] = {}
    for i in range(0, len(doomed), 200):
        batch = doomed[i : i + 200]
        ids = [r["id"] for r in batch]
        q = ", ".join("?" * len(ids))
        stmts: list[tuple[str, tuple[Any, ...]]] = [(f"DELETE FROM result_cache WHERE run_id IN ({q})", tuple(ids))]
        if _has_table(store, "provenance"):
            stmts.append((f"DELETE FROM provenance WHERE run_id IN ({q})", tuple(ids)))
        stmts.append((f"DELETE FROM runs WHERE id IN ({q})", tuple(ids)))
        store.execute_many(stmts)
        for r in batch:
            by_org[r["org_id"]] = by_org.get(r["org_id"], 0) + 1
            ref = r.get("result_ref")
            # A cached run may point at the same stored result: the object goes only when no run refers to it.
            if objects is not None and ref and not store.query("SELECT 1 FROM runs WHERE result_ref = ? LIMIT 1", (ref,)):
                try:
                    objects.delete(ref)
                    removed_objects += 1
                except Exception:  # noqa: BLE001 - an object already gone is fine
                    log.warning("retention: could not delete %s", ref)
    return {"days": d, "runs": len(doomed), "result_objects": removed_objects, "orgs": by_org}


def job_run_logs(store: Any, ctx: dict[str, Any], now: float, dry_run: bool) -> dict[str, Any]:
    d = days("QSTUDIO_RETAIN_RUN_LOGS_DAYS")
    if d is None:
        return {"skipped": "keep (QSTUDIO_RETAIN_RUN_LOGS_DAYS unset)"}
    marks = ", ".join("?" * len(FINISHED))
    args = (now - d * DAY, *FINISHED)
    where = f"created < ? AND status IN ({marks}) AND events IS NOT NULL"
    if dry_run:
        return {"days": d, "runs": _count(store, f"SELECT COUNT(*) AS n FROM runs WHERE {where}", args)}
    return {"days": d, "runs": store.count(f"UPDATE runs SET events = NULL WHERE {where}", args)}


def job_caches(store: Any, ctx: dict[str, Any], now: float, dry_run: bool) -> dict[str, Any]:
    d = days("QSTUDIO_RETAIN_CACHE_DAYS")
    if d is None:
        return {"skipped": "keep (QSTUDIO_RETAIN_CACHE_DAYS unset)"}
    cutoff = now - d * DAY
    out: dict[str, Any] = {"days": d}
    for table in ("result_cache", "stage_cache", "middleware_cache"):
        if not _has_table(store, table):
            continue
        if dry_run:
            out[table] = _count(store, f"SELECT COUNT(*) AS n FROM {table} WHERE created < ?", (cutoff,))  # noqa: S608 - fixed names
        else:
            out[table] = store.count(f"DELETE FROM {table} WHERE created < ?", (cutoff,))  # noqa: S608
    return out


#: name → job; ``trash`` also runs on its own interval (``QSTUDIO_TRASH_INTERVAL``).
JOBS: dict[str, Callable[[Any, dict[str, Any], float, bool], dict[str, Any]]] = {
    "artifacts": job_artifacts,
    "runs": job_runs,
    "run_logs": job_run_logs,
    "caches": job_caches,
    "trash": job_trash,
}


def _removed(res: dict[str, Any]) -> int:
    n = 0
    for k, v in res.items():
        if k in ("days", "orgs", "kept_for_dependents", "freed_bytes", "orgs_with_policies"):
            continue
        if isinstance(v, int) and not isinstance(v, bool):
            n += v
    return n


def run_job(name: str, store: Any, ctx: dict[str, Any], *, now: float | None = None, dry_run: bool = False) -> dict[str, Any]:
    """Run one job; audit it when it removed something or failed. Its result."""
    from .telemetry import retention_deleted

    now = time.time() if now is None else now
    try:
        res = JOBS[name](store, ctx, now, dry_run)
    except Exception as exc:  # noqa: BLE001 - recorded and audited; the other jobs go on
        log.exception("retention job %s failed", name)
        res = {"error": f"{type(exc).__name__}: {exc}"}
        if not dry_run:
            _audit(store, name, res, result="error")
        return res
    n = _removed(res)
    res["removed"] = 0 if dry_run else n
    if dry_run:
        res["would_remove"] = n
        res.pop("removed")
    elif n:
        _audit(store, name, res)
        retention_deleted.add(n, {"job": name})
        log.info("retention %s: removed %d (%s)", name, n, json.dumps(res, default=str))
    return res


def run_all(store: Any, ctx: dict[str, Any], *, names: tuple[str, ...] | None = None, now: float | None = None, dry_run: bool = False) -> dict[str, Any]:
    return {name: run_job(name, store, ctx, now=now, dry_run=dry_run) for name in (names or tuple(JOBS))}


def start(store: Any, ctx: dict[str, Any], interval_s: float = 3600.0, trash_interval_s: float = 3600.0) -> list[threading.Thread]:
    """Two loops: the trash job every ``trash_interval_s``, every other job every ``interval_s``."""

    from .lifecycle import draining, loops

    def beat_name(names: tuple[str, ...]) -> str:
        return "trash-purge" if names == ("trash",) else "retention"

    def loop(names: tuple[str, ...], every: float) -> None:
        while True:
            time.sleep(every)
            if draining.is_set():
                return
            with loops.tick(beat_name(names), every):
                try:
                    run_all(store, ctx, names=names)
                except Exception:  # noqa: BLE001 - the next round retries
                    log.exception("retention pass failed")

    others = tuple(n for n in JOBS if n != "trash")
    loops.register("retention", interval_s)
    loops.register("trash-purge", trash_interval_s)
    threads = [
        threading.Thread(target=loop, args=(others, interval_s), name="qstudio-retention", daemon=True),
        threading.Thread(target=loop, args=(("trash",), trash_interval_s), name="trash-purge", daemon=True),
    ]
    for t in threads:
        t.start()
    return threads


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="qstudio retention", description="Retention and deletion jobs (each audited).")
    sub = ap.add_subparsers(dest="cmd", required=True)
    p = sub.add_parser("run", help="run the jobs now")
    p.add_argument("--dry-run", action="store_true", help="count what would go; remove nothing")
    p.add_argument("--job", action="append", choices=sorted(JOBS), help="only this job (repeatable)")
    ap.add_argument("--json", action="store_true")
    args, rest = ap.parse_known_args(argv)
    from .artifacts import Artifacts
    from .blobs import Blobs
    from .migrate import open_unmigrated
    from .objects import open_objects
    from .projects import Projects

    from .ledger_check import behind_problem

    store = open_unmigrated()
    if problem := behind_problem(store):
        print(f"qstudio retention: {problem}", file=sys.stderr)
        return 2
    objects = open_objects()
    ctx = {"projects": Projects(store), "artifacts": Artifacts(store, Blobs(objects, store), lambda _org: {}), "objects": objects}
    res = run_all(store, ctx, names=tuple(args.job) if args.job else None, dry_run=args.dry_run)
    if args.json or "--json" in rest:
        print(json.dumps(res, indent=1, default=str))
    else:
        for name, r in res.items():
            print(f"{name:<15} " + json.dumps(r, default=str))
    return 1 if any("error" in r for r in res.values()) else 0


if __name__ == "__main__":
    sys.exit(main())
