"""Daily reconciliation of the Batteries ledger (Phase 2.5 M6): append-only checkpoints and drift alerts.

The ledger (``battery_ledger``) is append-only by design and an org's level is ``SUM(delta)`` (batteries.py).
Nothing in the database enforces that, so once a day the scheduler leader checks it:

* **Append-only.** Each org gets a checkpoint row in ``ledger_checkpoints`` (this module's migration namespace,
  ``ledger``; rows are only inserted): the row count, the sum and a sha256 over every ledger row with
  ``ts <= upto`` in (ts, id) order. The next check recomputes the same three over the same range of the last
  checkpoint; any difference means a row in that range was updated, deleted or inserted with a past time
  (``tampered``). A new checkpoint is then written up to ``now - SETTLE_S`` (rows are written with the current
  time, so a transaction still in flight is not cut in half).
* **Levels.** What the code reports for each org (``Batteries.level``) equals the sum of its rows added up here
  (``level_mismatch``), and so does the use it reports for each billing period (``Batteries.used``).
* **Periods.** Every opened billing period (``battery_periods``) has its recharge row (``period_without_recharge``):
  both are written in one transaction.

Any finding is logged as an error with ``event=ledger.drift``, counted in the ``qstudio.ledger.drift`` metric and
kept in ``meta`` (``ledger:last_check``), which ``/health`` shows under ``data_safety.ledger`` (``alert:
ledger_drift``). ``qstudio ledger check`` runs it by hand (exit 1 on drift).

Cost: a full read of the ledger once a day (the checkpoint must cover old rows to notice an edit to one).
"""

from __future__ import annotations

import argparse
import hashlib
import json
import logging
import qstudio_config
import sys
import threading
import time
from collections.abc import Callable
from typing import Any

from .migrations_ns import migrate
from .store import uuid7

log = logging.getLogger("qstudio.ledger_check")

NAMESPACE = "ledger"
STEPS: list[list[str]] = [
    [
        """CREATE TABLE IF NOT EXISTS ledger_checkpoints (
            id TEXT PRIMARY KEY, org_id TEXT NOT NULL, upto {FLOAT} NOT NULL, row_count BIGINT NOT NULL,
            total BIGINT NOT NULL, digest TEXT NOT NULL, created {FLOAT} NOT NULL)""",
        "CREATE INDEX IF NOT EXISTS ledger_checkpoints_org ON ledger_checkpoints (org_id, upto)",
    ],
]
#: Rows newer than this many seconds are left to the next checkpoint.
SETTLE_S = 600.0
META_LAST = "ledger:last_check"
_COLS = ("id", "org_id", "user_id", "delta", "reason", "run_id", "backend", "stage", "ts", "meta")
PAGE = 5000


def ensure(store: Any) -> None:
    migrate(store, NAMESPACE, STEPS)


def interval_s() -> float:
    raw = (qstudio_config.environ.get("QSTUDIO_LEDGER_CHECK_INTERVAL_HOURS") or "24").strip()
    return float(raw) * 3600


def _row_bytes(r: dict[str, Any]) -> bytes:
    return json.dumps([r[c] if c != "ts" else repr(float(r[c])) for c in _COLS], separators=(",", ":"), default=str).encode()


def summarize(store: Any, org_id: str, upto: float) -> dict[str, Any]:
    """Row count, sum and sha256 of an org's ledger rows with ``ts <= upto``, in (ts, id) order (paged)."""
    h, n, total = hashlib.sha256(), 0, 0
    last: tuple[float, str] | None = None
    while True:
        if last is None:
            rows = store.query(f"SELECT {', '.join(_COLS)} FROM battery_ledger WHERE org_id = ? AND ts <= ? ORDER BY ts, id LIMIT {PAGE}", (org_id, upto))
        else:
            rows = store.query(
                f"SELECT {', '.join(_COLS)} FROM battery_ledger WHERE org_id = ? AND ts <= ? AND (ts > ? OR (ts = ? AND id > ?)) ORDER BY ts, id LIMIT {PAGE}",
                (org_id, upto, last[0], last[0], last[1]),
            )
        for r in rows:
            h.update(_row_bytes(r))
            n += 1
            total += int(r["delta"])
        if len(rows) < PAGE:
            break
        last = (float(rows[-1]["ts"]), str(rows[-1]["id"]))
    return {"rows": n, "total": total, "digest": h.hexdigest()}


def _orgs(store: Any, cols_ok: bool) -> list[str]:
    orgs = {r["org_id"] for r in store.query("SELECT DISTINCT org_id FROM battery_ledger")}
    if cols_ok:
        orgs |= {r["org_id"] for r in store.query("SELECT DISTINCT org_id FROM ledger_checkpoints")}
    return sorted(orgs)


def _has_table(store: Any, table: str) -> bool:
    try:
        store.query(f"SELECT 1 FROM {table} LIMIT 1")  # noqa: S608 - fixed names
        return True
    except Exception:  # noqa: BLE001 - a restored, older or never-migrated database without the table
        return False


def _has_checkpoints(store: Any) -> bool:
    return _has_table(store, "ledger_checkpoints")


def reconcile(store: Any, *, write: bool = True, now: float | None = None, accept: tuple[str, ...] = (), reason: str = "", actor: str = "cli") -> dict[str, Any]:
    """One reconciliation pass; ``write`` records new checkpoints and the result (False: read-only, e.g. on a restore).

    ``accept``: orgs whose ``tampered`` finding was investigated and corrected (``reason`` required): they get a new
    checkpoint anyway, and a ``ledger.checkpoint.accept`` audit row records who accepted what.
    """
    if accept and not reason.strip():
        raise ValueError("accepting a ledger finding needs a reason")
    from .batteries import USE, Batteries

    now = time.time() if now is None else now
    if not _has_table(store, "battery_ledger"):
        return {"ok": True, "ts": now, "orgs": 0, "drift": [], "note": "no battery_ledger table: the database was never migrated"}
    if write:
        ensure(store)
    has_cp = _has_checkpoints(store)
    bat = Batteries(store)
    drift: list[dict[str, Any]] = []
    new_cps: list[tuple[str, tuple[Any, ...]]] = []
    upto = now - SETTLE_S
    orgs = _orgs(store, has_cp)
    for org in orgs:
        # 1. Append-only: the last checkpoint's range is unchanged.
        if has_cp:
            cp = store.query("SELECT upto, row_count, total, digest FROM ledger_checkpoints WHERE org_id = ? ORDER BY upto DESC, created DESC LIMIT 1", (org,))
            if cp:
                again = summarize(store, org, float(cp[0]["upto"]))
                if (again["rows"], again["total"], again["digest"]) != (int(cp[0]["row_count"]), int(cp[0]["total"]), cp[0]["digest"]):
                    drift.append({"org_id": org, "kind": "tampered", "checkpoint_upto": float(cp[0]["upto"]), "checkpoint": {"rows": int(cp[0]["row_count"]), "total": int(cp[0]["total"])}, "now": {"rows": again["rows"], "total": again["total"]}})
        # 2. Levels: what the code reports equals the rows added up here.
        rows = store.query("SELECT delta, reason, ts FROM battery_ledger WHERE org_id = ?", (org,))
        mine = sum(int(r["delta"]) for r in rows)
        reported = bat.level(org)
        if reported != mine:
            drift.append({"org_id": org, "kind": "level_mismatch", "reported": reported, "rows_sum": mine})
        starts = sorted(float(p["start"]) for p in store.query("SELECT start FROM battery_periods WHERE org_id = ?", (org,)))
        for i, start in enumerate(starts):
            end = starts[i + 1] if i + 1 < len(starts) else None
            used_rows = sum(-int(r["delta"]) for r in rows if r["reason"] in USE and float(r["ts"]) >= start and (end is None or float(r["ts"]) < end))
            used_code = bat.used(org, start) - (bat.used(org, end) if end is not None else 0)
            if used_rows != used_code:
                drift.append({"org_id": org, "kind": "period_use_mismatch", "period_start": start, "reported": used_code, "rows_sum": used_rows})
        # 3. Periods: each opened period has its recharge row.
        recharged = set()
        for r in store.query("SELECT meta FROM battery_ledger WHERE org_id = ? AND reason = 'recharge'", (org,)):
            try:
                recharged.add(round(float(json.loads(r["meta"] or "{}").get("period_start")), 3))
            except (TypeError, ValueError):
                continue
        for start in starts:
            if round(start, 3) not in recharged:
                drift.append({"org_id": org, "kind": "period_without_recharge", "period_start": start})
        if write:
            s = summarize(store, org, upto)
            new_cps.append((
                "INSERT INTO ledger_checkpoints (id, org_id, upto, row_count, total, digest, created) VALUES (?, ?, ?, ?, ?, ?, ?)",
                (f"lc-{uuid7()}", org, upto, s["rows"], s["total"], s["digest"], now),
            ))
    result = {"ok": not drift, "ts": now, "orgs": len(orgs), "drift": drift}
    if drift:
        from .telemetry import ledger_drift

        for d in drift:
            ledger_drift.add(1, {"kind": d["kind"]})
            log.error("ledger drift: %s for org %s: %s", d["kind"], d["org_id"], json.dumps(d, default=str), extra={"event": "ledger.drift", "alert": "ledger_drift", "org": d["org_id"], "kind": d["kind"]})
    if write:
        # A drifted org keeps its old checkpoint (so the finding repeats until someone looks); the others move on.
        bad = {d["org_id"] for d in drift if d["kind"] == "tampered"} - set(accept)
        if accept:
            from . import audit

            audit.ensure(store)
            for org in accept:
                found = [d for d in drift if d["org_id"] == org]
                audit.record(store, actor=f"{actor}:ledger-check", org_id=org, action="ledger.checkpoint.accept", detail={"reason": reason.strip()[:500], "findings": found})
        stmts = [s for s in new_cps if s[1][1] not in bad]
        if stmts:
            store.execute_many([(sql + " ON CONFLICT (id) DO NOTHING", args) for sql, args in stmts])
        store.set_meta(META_LAST, json.dumps({"ok": result["ok"], "ts": now, "orgs": len(orgs), "drift": drift[:50]}, separators=(",", ":"), default=str))
    return result


def last(store: Any) -> dict[str, Any] | None:
    try:
        raw = store.meta(META_LAST)
        return json.loads(raw) if raw else None
    except Exception:  # noqa: BLE001
        return None


def health(store: Any, now: float | None = None) -> dict[str, Any]:
    now = time.time() if now is None else now
    got = last(store)
    out: dict[str, Any] = {"last_check": got.get("ts") if got else None, "ok": got.get("ok") if got else None, "findings": len(got.get("drift") or []) if got else 0}
    if got and not got.get("ok"):
        out["alert"] = "ledger_drift"
    elif got and now - float(got["ts"]) > 2 * interval_s():
        out["alert"] = "ledger_check_stale"
    return out


def due(store: Any, now: float) -> bool:
    got = last(store)
    return got is None or now - float(got.get("ts") or 0) >= interval_s()


def start(store: Any, look_s: float = 600.0, clock: Callable[[], float] = time.time) -> threading.Thread:
    from .lifecycle import draining, loops

    loops.register("ledger-check", look_s)

    def loop() -> None:
        while not draining.is_set():
            with loops.tick("ledger-check", look_s):
                try:
                    if due(store, clock()):
                        reconcile(store)
                except Exception:  # noqa: BLE001 - the next look retries
                    log.exception("ledger reconciliation failed")
            time.sleep(look_s)

    t = threading.Thread(target=loop, name="qstudio-ledger-check", daemon=True)
    t.start()
    return t


def behind_problem(store: Any) -> str | None:
    """A CLI job refuses a database that is not at this code's schema (it would fail table by table)."""
    from .migrate import status

    st = status(store)
    # The jobs read the product's (core) tables; a platform namespace behind does not matter to them.
    bad = st["ahead"] or (["core"] if "core" in st["behind"] else [])
    if not bad:
        return None
    parts = ", ".join(f"{k} {st['schema'][k]['applied']}/{st['schema'][k]['head']}" for k in bad)
    return f"the database is not at this code's schema ({'newer' if st['ahead'] else 'behind'}: {parts}); run `qstudio migrate` first (or use the matching release)"


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="qstudio ledger", description="The Batteries ledger: reconcile it (append-only checkpoints, levels, periods).")
    sub = ap.add_subparsers(dest="cmd", required=True)
    p = sub.add_parser("check", help="reconcile now; exit 1 on drift")
    p.add_argument("--read-only", action="store_true", help="write no checkpoint")
    p.add_argument("--accept", action="append", default=[], metavar="ORG", help="after investigating and correcting a 'tampered' finding: checkpoint this org anyway (audited; needs --reason)")
    p.add_argument("--reason", default="", help="why the finding is accepted (stored in the audit row)")
    ap.add_argument("--json", action="store_true")
    args, rest = ap.parse_known_args(argv)
    from .migrate import open_unmigrated

    store = open_unmigrated()
    if problem := behind_problem(store):
        print(f"qstudio ledger: {problem}", file=sys.stderr)
        return 2
    try:
        res = reconcile(store, write=not args.read_only, accept=tuple(args.accept), reason=args.reason, actor=qstudio_config.environ.get("USER") or "cli")
    except ValueError as exc:
        print(f"qstudio ledger: {exc}", file=sys.stderr)
        return 2
    if args.json or "--json" in rest:
        print(json.dumps(res, indent=1, default=str))
    else:
        print(f"ledger: {res['orgs']} org(s), " + ("no drift" if res["ok"] else f"{len(res['drift'])} finding(s):"))
        for d in res["drift"]:
            print(f"  {d['kind']}: org {d['org_id']}: {json.dumps({k: v for k, v in d.items() if k not in ('kind', 'org_id')}, default=str)}")
    return 0 if res["ok"] else 1


if __name__ == "__main__":
    sys.exit(main())
