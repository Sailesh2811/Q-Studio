"""Batteries: metered usage, plans and perks, from an append-only ledger.

* **Ledger.** Every recharge, drain, grant, gift, boost and cap is a row in
  ``battery_ledger`` (``delta`` in millionths of a battery). Rows are only
  ever inserted. An org's level is ``SUM(delta)``; nothing else stores it.
* **Billing periods.** Each org has a plan and an anchor; a period runs from
  the anchor's day of month to the next. At the start of each period, once:
  storage over quota is charged, unused charge above the plan's rollover cap
  is removed, and the plan's recharge is added. This happens on first use
  in the period and from a background loop, so it is idempotent across
  processes (``battery_periods`` marks a period done in the same
  transaction as its rows).
* **Drains.** A run drains per stage as it completes: simulator stages by
  wall time (``rates.simulator_second``), real-QPU stages by the vendor's
  price plus the platform fee (``qpu`` in ``batteries.yaml``). A run served
  from cache writes a zero row, so its "0 drained" is in the ledger too. A
  simulator stage that fails is not charged; the QPU work of a stage that
  fails, is cancelled or is paused is (Phase 2.5 M3, BT-02). A run in
  progress is never stopped for lack of charge; the next one is blocked.
  Real-hardware runs are also bounded by the server's caps
  (``config/hardware.yaml``, ``hardware.py``), which stop a loop mid-run.
* **Perks** (``plans.yaml``) are enforced here and in the API: simulator
  qubits, concurrent runs, private library items, QPU access, history
  length, seats, priority queue, and which cosmetics a user may switch on.
  Boosting a team workspace adds to its perks.

Batteries are on unless ``QSTUDIO_BATTERIES=off``. With authentication off,
the single local user starts on ``local_plan`` (plans.yaml) and, as the
platform admin, can change it from the Batteries page.
"""

from __future__ import annotations

import calendar
import json
import math
import qstudio_config
import re
import threading
import time
import weakref
from dataclasses import dataclass
from datetime import UTC, datetime
from functools import lru_cache
from pathlib import Path
from typing import Any

import yaml

from .auth import Principal, auth_mode
from .store import LOCAL_ORG, SqlStore, uuid7

MICRO = 1_000_000
#: Reasons that count as use (alerts, budgets); the rest are recharges and transfers.
USE = ("drain", "storage", "instance_uptime", "platform")
CREDIT = ("recharge", "grant", "gift_in", "boost_in")
PERK_KEYS = ("sim_qubits", "concurrent_runs", "private_library", "qpu", "history_days", "seats", "priority_queue", "cosmetics", "sim_grid_cells", "sim_max_steps", "sim_frames_stored")
#: The simulation perks (Phase 2.0, docs/multiphysics/PLAN.md §18): each narrows a server cap in
#: ``config/multiphysics.yaml`` (``multiphysics``); the effective limit is min(perk, cap) (``qstudio_physics.limits.for_plan``).
SIM_PERKS = ("sim_grid_cells", "sim_max_steps", "sim_frames_stored")
COSMETICS = ("badge", "ring", "canvas_themes", "node_colors", "share_accent")
CANVAS_THEMES = ("default", "aurora", "graphite", "paper")
#: Periods processed at once for an org that has been idle a long time.
MAX_CATCH_UP = 24
#: Anchors are kept to the millisecond; period starts computed through datetime
#: (microseconds) are compared with this tolerance.
EPS = 0.0005


def micro(batteries: float) -> int:
    return int(round(batteries * MICRO))


def batteries(micro_amount: int | float) -> float:
    return round(micro_amount / MICRO, 6)


def would_charge_micro(meta: dict[str, Any] | None) -> int:
    """``meta.would_charge`` in millionths of a battery, the unit it is written in.

    Rows written before 2026-11-10 by Aiden's metering hold batteries as a decimal (0.000664); the ledger is
    append-only, so they stay. An integer (or integer text) is millionths; a decimal (or decimal text) is batteries.
    The admin contract's battery_usage_daily_v1 applies the same rule (admin_contract/pg.py, step 4)."""
    value = (meta or {}).get("would_charge")
    if isinstance(value, bool) or value is None:
        return 0
    if isinstance(value, int):
        return value
    if isinstance(value, float):
        return round(value * MICRO) if math.isfinite(value) else 0
    text = str(value).strip()
    if re.fullmatch(r"-?[0-9]+", text):
        return int(text)
    try:
        number = float(text)
    except ValueError:
        return 0
    return round(number * MICRO) if math.isfinite(number) else 0


class BatteryError(Exception):
    """A refusal with a structured reason the UI can act on."""

    def __init__(self, status: int, code: str, message: str, **extra: Any) -> None:
        super().__init__(message)
        self.status = status
        self.detail = {"code": code, "message": message, **extra}


# -- configuration ---------------------------------------------------------------------------


def _config_path(env: str, name: str) -> Path:
    if qstudio_config.environ.get(env):
        return Path(qstudio_config.environ[env])
    for base in (Path.cwd(), *Path(__file__).resolve().parents):
        candidate = base / "config" / name
        if candidate.exists():
            return candidate
    raise RuntimeError(f"config/{name} not found; set {env}")


@dataclass(frozen=True)
class Config:
    batteries: dict[str, Any]
    plans: dict[str, Any]

    @property
    def plan_order(self) -> list[str]:
        return list(self.plans["plans"])

    def plan(self, key: str) -> dict[str, Any]:
        plans = self.plans["plans"]
        return plans.get(key) or plans[self.plans["default_plan"]]

    def to_json(self) -> dict[str, Any]:
        return {"batteries": self.batteries, "plans": self.plans}


@lru_cache(maxsize=1)
def config() -> Config:
    b = yaml.safe_load(_config_path("QSTUDIO_BATTERIES_CONFIG", "batteries.yaml").read_text(encoding="utf-8"))
    p = yaml.safe_load(_config_path("QSTUDIO_PLANS_CONFIG", "plans.yaml").read_text(encoding="utf-8"))
    if p["default_plan"] not in p["plans"]:
        raise RuntimeError(f"plans.yaml: default_plan {p['default_plan']!r} is not a plan")
    for key, plan in p["plans"].items():
        missing = [k for k in PERK_KEYS if k not in plan.get("perks", {})]
        if missing:
            raise RuntimeError(f"plans.yaml: plan {key!r} lacks perks {missing}")
        bad = [k for k in SIM_PERKS if isinstance(plan["perks"][k], bool) or not isinstance(plan["perks"][k], int) or plan["perks"][k] < 1]
        if bad:
            raise RuntimeError(f"plans.yaml: plan {key!r} perks {bad} must be whole numbers >= 1")
        unknown = set(plan["perks"]["cosmetics"]) - set(COSMETICS)
        if unknown:
            raise RuntimeError(f"plans.yaml: plan {key!r} has unknown cosmetics {sorted(unknown)}")
    return Config(b, p)


def enabled() -> bool:
    flag = qstudio_config.environ.get("QSTUDIO_BATTERIES", "").lower()
    if flag in ("on", "1", "true"):
        return True
    if flag in ("off", "0", "false"):
        return False
    return True


def charging() -> bool:
    """Whether usage takes batteries (decision 1 of Phase 1.12: off while prices are beta).

    ``billing.charge`` in batteries.yaml; ``QSTUDIO_BATTERIES_CHARGE=on|off`` overrides it. Off: usage is
    still metered into the ledger, each usage row with ``delta`` 0 and ``meta.would_charge`` (millionths
    of a battery) holding what the price would have taken.
    """
    flag = qstudio_config.environ.get("QSTUDIO_BATTERIES_CHARGE", "").strip().lower()
    if flag in ("on", "1", "true"):
        return True
    if flag in ("off", "0", "false"):
        return False
    return bool((config().batteries.get("billing") or {}).get("charge", True))


def billing() -> dict[str, Any]:
    """The billing state every price-showing answer carries: beta prices, and whether they are charged."""
    beta = bool((config().batteries.get("billing") or {}).get("beta", False))
    charge = charging()
    if beta and not charge:
        note = "Beta prices: usage is metered, nothing is charged during the beta."
    elif beta:
        note = "Beta prices: usage is charged at these placeholder prices."
    else:
        note = None
    return {"beta": beta, "charging": charge, "note": note}


#: How long a read of ``plan_overrides`` is reused (seconds): an admin's change to a plan's recharge applies to
#: every period opened from at most this long after it (admin contract 2.1.0, ``set_plan_recharge``).
PLAN_OVERRIDE_TTL_S = 30.0
_overrides_lock = threading.Lock()
_overrides_cache: weakref.WeakKeyDictionary[SqlStore, tuple[float, dict[str, dict[str, float]]]] = weakref.WeakKeyDictionary()


def plan_overrides(store: SqlStore, *, fresh: bool = False) -> dict[str, dict[str, float]]:
    """Plan → the newest override's ``recharge`` and ``rollover_cap`` (``plan_overrides``; rows are only inserted).

    Cached per store for ``PLAN_OVERRIDE_TTL_S``. A database without the table yet (not migrated) has none.
    """
    now = time.monotonic()
    key = store
    with _overrides_lock:
        hit = _overrides_cache.get(key)
        if hit is not None and not fresh and now - hit[0] < PLAN_OVERRIDE_TTL_S:
            return hit[1]
    try:
        rows = store.query("SELECT plan, recharge, rollover_cap FROM plan_overrides ORDER BY set_at, id")
    except Exception:  # noqa: BLE001 - no table yet (a database before admin_tables step 2): plans.yaml alone
        rows = []
    out: dict[str, dict[str, float]] = {}
    for r in rows:  # the newest row per plan wins
        out[str(r["plan"])] = {"recharge": float(r["recharge"]), "rollover_cap": float(r["rollover_cap"])}
    with _overrides_lock:
        _overrides_cache[key] = (now, out)
    return out


def _number(v: float) -> float | int:
    """A whole amount as an int (``10``, not ``10.0``), as plans.yaml writes it."""
    return int(v) if float(v).is_integer() else float(v)


def effective_plan(store: SqlStore | None, key: str) -> dict[str, Any]:
    """``config().plan(key)`` with an admin's override of its ``recharge`` and ``rollover_cap`` on top."""
    plan = config().plan(key)
    resolved = key if key in config().plans["plans"] else config().plans["default_plan"]
    over = plan_overrides(store).get(resolved) if store is not None else None
    if not over:
        return plan
    return {**plan, "recharge": _number(over["recharge"]), "rollover_cap": _number(over["rollover_cap"])}


def effective_plans(store: SqlStore | None) -> dict[str, Any]:
    """The whole plans document (plans.yaml) with every plan's override applied (``/batteries/config``)."""
    plans = config().plans
    return {**plans, "plans": {k: effective_plan(store, k) for k in plans["plans"]}}


def merge_perks(base: dict[str, Any], extra: dict[str, Any]) -> dict[str, Any]:
    """Boost perks add to numbers and switch booleans on."""
    out = dict(base)
    for k, v in extra.items():
        if isinstance(v, bool):
            out[k] = bool(out.get(k)) or v
        elif isinstance(v, (int, float)):
            out[k] = out.get(k, 0) + v
        elif isinstance(v, list):
            out[k] = sorted(set(out.get(k, [])) | set(v))
    return out


def add_months(ts: float, n: int) -> float:
    """``ts`` moved ``n`` calendar months on, clamped to the month's last day (UTC)."""
    d = datetime.fromtimestamp(ts, UTC)
    month = d.month - 1 + n
    year, month = d.year + month // 12, month % 12 + 1
    day = min(d.day, calendar.monthrange(year, month)[1])
    return d.replace(year=year, month=month, day=day).timestamp()


def unlocked_by(perk: str, needed: Any) -> str | None:
    """The first plan (in plans.yaml order) whose perk allows ``needed``."""
    cfg = config()
    for key in cfg.plan_order:
        have = cfg.plan(key)["perks"][perk]
        if (isinstance(have, bool) and have) or (isinstance(have, (int, float)) and not isinstance(have, bool) and have >= needed) or (isinstance(have, list) and needed in have):
            return key
    return None


def plan_limit(perk: str, needed: Any, plan_key: str, message: str) -> BatteryError:
    unlock = unlocked_by(perk, needed)
    name = config().plan(unlock)["name"] if unlock else None
    hint = f" {name} unlocks it." if unlock and unlock != plan_key else ""
    return BatteryError(402, "plan_limit", message + hint, perk=perk, needed=needed, plan=plan_key, unlocked_by=unlock)


# -- pricing -------------------------------------------------------------------------------------


def qpu_price(backend: str) -> dict[str, Any] | None:
    """The vendor price for a QPU backend, or None if it is not configured."""
    q = config().batteries.get("qpu") or {}
    vendor = (q.get("vendors") or {}).get(backend) or {}
    if not q.get("usd_per_battery") or not any(vendor.get(k) for k in ("price_per_second_usd", "price_per_shot_usd", "price_per_task_usd")):
        return None
    return {**vendor, "usd_per_battery": float(q["usd_per_battery"]), "platform_fee": float(q.get("platform_fee") or 0)}


def qpu_cost(price: dict[str, Any], tasks: int, shots: int, seconds: float | None) -> tuple[int, str]:
    usd = tasks * float(price.get("price_per_task_usd") or 0) + shots * float(price.get("price_per_shot_usd") or 0)
    parts = [f"{tasks} task(s)", f"{shots} shots"]
    if price.get("price_per_second_usd"):
        if seconds is not None:
            usd += seconds * float(price["price_per_second_usd"])
            parts.append(f"{seconds:g} QPU s")
        else:
            parts.append("QPU seconds not reported")
    total = usd * (1 + price["platform_fee"])
    return micro(total / price["usd_per_battery"]), f"${usd:.4f} vendor ({', '.join(parts)}) + {price['platform_fee'] * 100:g}% fee"


def estimated_seconds(price: dict[str, Any], jobs: int, executions: int) -> tuple[float, str] | None:
    """QPU seconds before a run, from the vendor's published formula in batteries.yaml (``estimate_seconds``), or None."""
    est = price.get("estimate_seconds") or {}
    if not est or est.get("per_job") is None or est.get("per_execution") is None:
        return None
    per_job, per_exec = float(est["per_job"]), float(est["per_execution"])
    seconds = jobs * per_job + executions * per_exec
    return seconds, f"QPU seconds estimated as {jobs} × ({per_job:g} + {per_exec:g} × shots) = {seconds:g} s (the vendor's published formula: {per_job:g} + {per_exec:g} × executions per job)"


def qpu_stage_estimate(price: dict[str, Any], shots: int) -> tuple[int, str, bool]:
    """One quantum stage's drain before it runs: (micro, basis, exact). Per-shot and per-task prices are exact;
    a per-second price is estimated with the vendor's formula (not exact), or unknown (0, not exact)."""
    amount, basis = qpu_cost(price, 1, shots, None)
    if not price.get("price_per_second_usd"):
        return amount, basis, True
    sec = estimated_seconds(price, 1, shots)
    if sec is None:
        return amount, basis, False
    amount, basis = qpu_cost(price, 1, shots, sec[0])
    return amount, f"{basis}; {sec[1]}", False


def stage_cost(stage: dict[str, Any], kind: str | None, usage: dict[str, Any] | None) -> tuple[int, str]:
    """What one finished stage drains, and why."""
    if kind == "qpu" and usage and usage.get("billable"):
        price = qpu_price(str(stage.get("backend")))
        if price is None:
            return 0, "QPU price not configured (run admitted before pricing was removed)"
        tasks, shots, seconds = int(usage.get("tasks", 0)), int(usage.get("shots", 0)), usage.get("seconds")
        if price.get("price_per_second_usd") and tasks and not seconds:
            # The vendor reported no QPU time (IBM's job.usage() can say 0 for a finished job): a real job is
            # never free, so it is charged at the published estimate, and the row says so.
            est = estimated_seconds(price, tasks, shots)
            if est is not None:
                amount, basis = qpu_cost(price, tasks, shots, round(est[0], 3))
                return amount, f"{basis}; the vendor reported {seconds if seconds is not None else 'no'} QPU s, so {est[1]}"
        return qpu_cost(price, tasks, shots, seconds)
    return simulator_cost(float(stage.get("elapsed_ms", 0)) / 1000)


def simulator_cost(seconds: float) -> tuple[int, str]:
    rate = float(config().batteries["rates"]["simulator_second"])
    return micro(seconds * rate), f"{seconds:.3f} s simulator time × {rate:g}/s"


# -- the ledger and everything derived from it ---------------------------------------------------


def org_lock(org_id: str) -> str:
    """The ``SqlStore.atomic`` key that serialises an org's run admissions and battery debits (BT-10)."""
    return f"batteries:{org_id}"


def _level(tx: Any, org_id: str) -> int:
    """The battery level read inside a transaction (``SqlStore.atomic``)."""
    return int(tx.query("SELECT COALESCE(SUM(delta), 0) AS level FROM battery_ledger WHERE org_id = ?", (org_id,))[0]["level"])


class Batteries:
    def __init__(self, store: SqlStore) -> None:
        self.store = store
        self._stop = threading.Event()

    # ledger --------------------------------------------------------------------------------
    @staticmethod
    def _row(org_id: str, delta: int, reason: str, *, user_id: str | None = None, run_id: str | None = None, backend: str | None = None, stage: str | None = None, meta: dict[str, Any] | None = None, ts: float | None = None) -> tuple[str, tuple[Any, ...]]:
        # The one place a usage row is shaped (``write`` and the period's storage charge both come here):
        # with charging off (beta, decision 1) the row is kept with delta 0 and what it would have taken.
        if reason in USE and delta < 0 and not charging():
            meta = {**(meta or {}), "would_charge": -int(delta), "charged": False}
            delta = 0
        return (
            "INSERT INTO battery_ledger (id, org_id, user_id, delta, reason, run_id, backend, stage, ts, meta) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (f"l-{uuid7()}", org_id, user_id, int(delta), reason, run_id, backend, stage, ts if ts is not None else time.time(), json.dumps(meta or {}, separators=(",", ":"))),
        )

    def write(self, org_id: str, delta: int, reason: str, **kw: Any) -> None:
        """The single write point of usage: a row in the ledger (charged or, in the beta, metered at 0; see ``_row``)."""
        self.store.execute(*self._row(org_id, delta, reason, **kw))
        if reason == "drain" and delta < 0:
            from .telemetry import drained, metered

            feature = (kw.get("meta") or {}).get("feature", "simulation")
            # Spend per hour (M7): what was used, charged or (beta, billing.charge false) only metered.
            metered.add(-delta, {"feature": feature, "charged": charging()})
            if charging():
                drained.add(-delta, {"feature": feature, "org": org_id})

    def level(self, org_id: str) -> int:
        rows = self.store.query("SELECT COALESCE(SUM(delta), 0) AS level FROM battery_ledger WHERE org_id = ?", (org_id,))
        return int(rows[0]["level"])

    def ledger(self, org_id: str, limit: int = 100) -> list[dict[str, Any]]:
        rows = self.store.query("SELECT * FROM battery_ledger WHERE org_id = ? ORDER BY ts DESC, id DESC LIMIT ?", (org_id, max(1, min(limit, 1000))))
        for r in rows:
            r["meta"] = json.loads(r.get("meta") or "{}")
            r["batteries"] = batteries(r["delta"])
        return rows

    def drained(self, run_ids: list[str]) -> dict[str, int]:
        """Net ledger amount per run, as a positive drain."""
        if not run_ids:
            return {}
        marks = ", ".join("?" * len(run_ids))
        rows = self.store.query(f"SELECT run_id, SUM(delta) AS d, COUNT(*) AS n FROM battery_ledger WHERE run_id IN ({marks}) GROUP BY run_id", tuple(run_ids))
        return {r["run_id"]: -int(r["d"]) for r in rows}

    # plans and periods -----------------------------------------------------------------------
    def plan_of(self, org_id: str) -> tuple[str, float]:
        rows = self.store.query("SELECT plan, anchor FROM org_plans WHERE org_id = ?", (org_id,))
        if rows:
            return str(rows[0]["plan"]), float(rows[0]["anchor"])
        org = self.store.query("SELECT created FROM orgs WHERE id = ?", (org_id,))
        anchor = round(float(org[0]["created"] if org else time.time()), 3)
        plans = config().plans
        first = plans.get("local_plan", plans["default_plan"]) if org_id == LOCAL_ORG else plans["default_plan"]
        self.store.execute(
            "INSERT INTO org_plans (org_id, plan, anchor, assigned_by, updated) VALUES (?, ?, ?, ?, ?) ON CONFLICT (org_id) DO NOTHING",
            (org_id, first, anchor, None, time.time()),
        )
        return self.plan_of(org_id) if self.store.query("SELECT 1 FROM org_plans WHERE org_id = ?", (org_id,)) else (config().plans["default_plan"], anchor)

    def set_plan(self, org_id: str, plan: str, by: str) -> dict[str, Any]:
        """Assign a plan (admin). It starts a new billing period now, with that plan's recharge."""
        if plan not in config().plans["plans"]:
            raise BatteryError(422, "unknown_plan", f"No plan {plan!r}; plans: {', '.join(config().plan_order)}.")
        now = round(time.time(), 3)
        # A new period must start after the last one, or a second change in the same millisecond finds its
        # period already open and neither recharges nor caps.
        last = self.store.query("SELECT MAX(start) AS s FROM battery_periods WHERE org_id = ?", (org_id,))[0]["s"]
        if last is not None and now <= float(last) + EPS:
            now = round(float(last) + 0.001, 3)
        self.store.execute(
            "INSERT INTO org_plans (org_id, plan, anchor, assigned_by, updated) VALUES (?, ?, ?, ?, ?) "
            "ON CONFLICT (org_id) DO UPDATE SET plan = excluded.plan, anchor = excluded.anchor, assigned_by = excluded.assigned_by, updated = excluded.updated",
            (org_id, plan, now, by, now),
        )
        self.ensure_recharged(org_id, now)
        return {"org_id": org_id, "plan": plan}

    def period(self, org_id: str, now: float | None = None) -> tuple[float, float]:
        """(start, end) of the billing period containing ``now``."""
        now = now if now is not None else time.time()
        _, anchor = self.plan_of(org_id)
        if now < anchor:
            return anchor, add_months(anchor, 1)
        d0, d1 = datetime.fromtimestamp(anchor, UTC), datetime.fromtimestamp(now, UTC)
        n = (d1.year - d0.year) * 12 + d1.month - d0.month
        while n > 0 and add_months(anchor, n) > now:
            n -= 1
        while add_months(anchor, n + 1) <= now:
            n += 1
        return add_months(anchor, n), add_months(anchor, n + 1)

    def ensure_recharged(self, org_id: str, now: float | None = None) -> None:
        """Process every billing period up to now that has not been (idempotent)."""
        now = now if now is not None else time.time()
        plan_key, anchor = self.plan_of(org_id)
        current, _ = self.period(org_id, now)
        done = self.store.query("SELECT MAX(start) AS s FROM battery_periods WHERE org_id = ? AND start >= ?", (org_id, anchor - EPS))
        last = done[0]["s"]
        if last is not None and float(last) >= current - EPS:
            return
        starts: list[float] = []
        if last is None:
            starts = [current]  # a new org (or a new plan) starts with this period's recharge
        else:
            n = 1
            while len(starts) < MAX_CATCH_UP:
                s = add_months(anchor, self._index(anchor, float(last)) + n)
                if s > current + EPS:
                    break
                starts.append(s)
                n += 1
        plan = effective_plan(self.store, plan_key)
        # Only an org's very first period skips the rollover cap. A plan change also opens a period with no
        # earlier one under the new anchor, but the charge it already holds is capped like any month's
        # (without this, switching plans back and forth added a full recharge each time).
        never = last is None and not self.store.query("SELECT 1 FROM battery_periods WHERE org_id = ? LIMIT 1", (org_id,))
        for i, start in enumerate(starts):
            self._open_period(org_id, plan_key, plan, start, never and i == 0, plan_change=last is None and not never and i == 0)

    @staticmethod
    def _index(anchor: float, start: float) -> int:
        n = 0
        while add_months(anchor, n) < start - EPS:
            n += 1
        return n

    def _open_period(self, org_id: str, plan_key: str, plan: dict[str, Any], start: float, first: bool, plan_change: bool = False) -> None:
        if self.store.query("SELECT 1 FROM battery_periods WHERE org_id = ? AND start = ?", (org_id, start)):
            return
        rows: list[tuple[str, tuple[Any, ...]]] = [("INSERT INTO battery_periods (org_id, start, done) VALUES (?, ?, ?)", (org_id, start, time.time()))]
        level = self.level(org_id)
        meta = {"plan": plan_key, "period_start": start}
        if not first:
            gb = 0.0 if plan_change else self.stored_bytes(org_id) / 1e9  # storage is charged at month ends only
            over = max(0.0, gb - float(plan.get("storage_quota_gb") or 0))
            if over > 0:
                rate = float(config().batteries["rates"]["storage_gb_month"])
                cost = micro(over * rate)
                rows.append(self._row(org_id, -cost, "storage", meta={**meta, "gb_over": round(over, 3), "basis": f"{over:.3f} GB over quota × {rate:g}/GB-month"}))
                if charging():
                    level -= cost
            cap = micro(float(plan["rollover_cap"]))
            if level > cap:
                why = f"plan changed to {plan_key}: charge above its {plan['rollover_cap']}-battery rollover cap" if plan_change else f"unused charge above the {plan['rollover_cap']}-battery rollover cap"
                rows.append(self._row(org_id, cap - level, "rollover_cap", meta={**meta, "basis": why}))
        rows.append(self._row(org_id, micro(float(plan["recharge"])), "recharge", meta=meta))
        try:
            self.store.execute_many(rows)
        except Exception:
            # Another process opened this period first (primary key); its rows stand.
            if not self.store.query("SELECT 1 FROM battery_periods WHERE org_id = ? AND start = ?", (org_id, start)):
                raise

    def stored_bytes(self, org_id: str) -> int:
        """Run results, plus the distinct blobs behind dataset versions and artifacts (each stored once)."""
        rows = self.store.query("SELECT COALESCE(SUM(result_bytes), 0) AS b FROM runs WHERE org_id = ? AND cached_from IS NULL", (org_id,))
        datasets = self.store.query(
            "SELECT COALESCE(SUM(b), 0) AS b FROM ("
            "SELECT DISTINCT sha256 AS s, bytes AS b FROM dataset_versions WHERE org_id = ? "
            "UNION SELECT DISTINCT table_sha256 AS s, table_bytes AS b FROM dataset_versions WHERE org_id = ?) AS blobs",
            (org_id, org_id),
        )
        artifacts = self.store.query("SELECT COALESCE(SUM(b), 0) AS b FROM (SELECT DISTINCT sha256 AS s, bytes AS b FROM artifacts WHERE org_id = ?) AS blobs", (org_id,))
        return int(rows[0]["b"]) + int(datasets[0]["b"]) + int(artifacts[0]["b"])

    def storage_limits(self, org_id: str) -> dict[str, int | None]:
        """Upload size cap and hard storage cap from the plan (none while metering is off), and what is stored now."""
        if not enabled():
            return {"max_upload": None, "storage_limit": None, "stored": self.stored_bytes(org_id)}
        perks = self.perks(org_id)
        up = perks.get("max_upload_mb")
        cap = perks.get("storage_limit_gb")
        return {
            "max_upload": int(float(up) * 1024**2) if up is not None else None,
            "storage_limit": int(float(cap) * 1e9) if cap is not None else None,
            "stored": self.stored_bytes(org_id),
        }

    # perks -------------------------------------------------------------------------------------
    def boost_state(self, org_id: str) -> dict[str, Any]:
        cfg = config().plans.get("boosts") or {"levels": []}
        now = time.time()
        rows = self.store.query(
            "SELECT b.from_user, u.email, u.name, SUM(b.amount) AS amount FROM boosts b LEFT JOIN users u ON u.id = b.from_user "
            "WHERE b.to_org = ? AND b.until > ? GROUP BY b.from_user, u.email, u.name ORDER BY amount DESC",
            (org_id, now),
        )
        total = sum(int(r["amount"]) for r in rows)
        level, perks, next_level = 0, {}, None
        for lv in cfg["levels"]:
            if total >= micro(float(lv["batteries"])):
                level, perks = int(lv["level"]), lv.get("perks", {})
            elif next_level is None:
                next_level = {"level": lv["level"], "batteries": lv["batteries"], "missing": batteries(micro(float(lv["batteries"])) - total)}
        return {
            "level": level,
            "total": batteries(total),
            "perks": perks,
            "next": next_level,
            "window_days": cfg.get("window_days", 30),
            "contributors": [{"user_id": r["from_user"], "email": r["email"], "name": r["name"], "batteries": batteries(int(r["amount"]))} for r in rows],
        }

    def perks(self, org_id: str) -> dict[str, Any]:
        """The plan's perks, then any entitlement grant an admin set for this org (admin_contract), then boosts."""
        from .admin_contract import active_grants, apply_grants

        plan_key, _ = self.plan_of(org_id)
        base = apply_grants(dict(config().plan(plan_key)["perks"]), active_grants(self.store, org_id))
        return merge_perks(base, self.boost_state(org_id)["perks"])

    def sim_limits(self, org_id: str) -> dict[str, Any] | None:
        """The org's simulation perks and its plan's name (PLAN.md §18), or None while metering is off (the
        server caps alone then, as for every other perk)."""
        if not enabled():
            return None
        plan_key, _ = self.plan_of(org_id)
        perks = self.perks(org_id)
        return {"plan": config().plan(plan_key)["name"], "plan_key": plan_key, **{k: int(perks[k]) for k in SIM_PERKS}}

    def cosmetics_allowed(self, principal: Principal) -> list[str]:
        if not enabled():
            return list(COSMETICS)
        allowed: set[str] = set()
        for org in principal.orgs:
            allowed |= set(self.perks(org["id"])["cosmetics"])
        return sorted(allowed)

    def history_cutoff(self, org_id: str) -> float | None:
        if not enabled():
            return None
        return time.time() - float(self.perks(org_id)["history_days"]) * 86400

    def simulator_rate(self) -> float:
        """Batteries per second of simulator wall time (``rates.simulator_second``)."""
        return float(config().batteries["rates"]["simulator_second"])

    def priority(self, org_id: str) -> bool:
        return enabled() and bool(self.perks(org_id)["priority_queue"])

    def check_private_library(self, org_id: str) -> None:
        if not enabled():
            return
        plan_key, _ = self.plan_of(org_id)
        if not self.perks(org_id)["private_library"]:
            raise plan_limit("private_library", True, plan_key, f"Private library items are not in the {config().plan(plan_key)['name']} plan; save it with org or public visibility.")

    def check_seat(self, org_id: str, members: int) -> None:
        if not enabled():
            return
        plan_key, _ = self.plan_of(org_id)
        seats = int(self.perks(org_id)["seats"])
        if members >= seats:
            raise plan_limit("seats", members + 1, plan_key, f"This org's plan ({config().plan(plan_key)['name']}) has {seats} seat(s), all taken.")

    # spend -------------------------------------------------------------------------------------
    def would_charge(self, org_id: str, since: float) -> int:
        """Usage metered but not charged since ``since`` (beta): the sum of ``meta.would_charge``."""
        rows = self.store.query(f"SELECT meta FROM battery_ledger WHERE org_id = ? AND ts >= ? AND delta = 0 AND reason IN ({', '.join('?' * len(USE))})", (org_id, since, *USE))
        return sum(would_charge_micro(json.loads(r["meta"] or "{}")) for r in rows)

    def used(self, org_id: str, since: float, user_id: str | None = None) -> int:
        sql = f"SELECT COALESCE(SUM(-delta), 0) AS u FROM battery_ledger WHERE org_id = ? AND ts >= ? AND reason IN ({', '.join('?' * len(USE))})"
        args: tuple[Any, ...] = (org_id, since, *USE)
        if user_id is not None:
            sql += " AND user_id = ?"
            args = (*args, user_id)
        return int(self.store.query(sql, args)[0]["u"])

    def budgets(self, org_id: str) -> dict[str, int]:
        return {r["user_id"]: int(r["monthly_cap"]) for r in self.store.query("SELECT user_id, monthly_cap FROM battery_budgets WHERE org_id = ?", (org_id,))}

    def set_budget(self, org_id: str, user_id: str | None, cap: float | None) -> dict[str, int]:
        key = user_id or ""
        if cap is None:
            self.store.execute("DELETE FROM battery_budgets WHERE org_id = ? AND user_id = ?", (org_id, key))
        else:
            if cap < 0:
                raise BatteryError(422, "invalid", "A budget is zero or more batteries.")
            self.store.execute(
                "INSERT INTO battery_budgets (org_id, user_id, monthly_cap, updated) VALUES (?, ?, ?, ?) "
                "ON CONFLICT (org_id, user_id) DO UPDATE SET monthly_cap = excluded.monthly_cap, updated = excluded.updated",
                (org_id, key, micro(cap), time.time()),
            )
        return self.budgets(org_id)

    def _alerts(self, org_id: str, user_id: str | None) -> None:
        """Record crossed thresholds (50/80/100 %) of this period's charge or budget."""
        start, _ = self.period(org_id)
        thresholds = [int(t) for t in config().batteries["spend"]["alerts"]]
        budgets = self.budgets(org_id)
        checks: list[tuple[str, int, int]] = []
        used = self.used(org_id, start)
        if "" in budgets:
            checks.append(("", used, budgets[""]))
        else:
            checks.append(("", used, used + max(self.level(org_id), 0)))
        if user_id and user_id in budgets:
            checks.append((user_id, self.used(org_id, start, user_id), budgets[user_id]))
        for who, u, base in checks:
            if base <= 0:
                continue
            pct = 100 * u / base
            for t in thresholds:
                if pct >= t:
                    self.store.execute(
                        "INSERT INTO battery_alerts (org_id, user_id, period, threshold, ts) VALUES (?, ?, ?, ?, ?) ON CONFLICT DO NOTHING",
                        (org_id, who, start, t, time.time()),
                    )

    def alerts(self, org_id: str, user_id: str) -> list[dict[str, Any]]:
        start, _ = self.period(org_id)
        rows = self.store.query("SELECT user_id, threshold, ts FROM battery_alerts WHERE org_id = ? AND period = ? AND (user_id = '' OR user_id = ?) ORDER BY ts", (org_id, start, user_id))
        return [{"scope": "you" if r["user_id"] else "org", "threshold": r["threshold"], "ts": r["ts"]} for r in rows]

    def check_start(self, principal: Principal, ir_stages: list[dict[str, Any]], backend_kinds: dict[str, str], shots: dict[str, int], confirm_drain: int | None, new_runs: int = 1, *, qpu: dict[str, Any] | None = None) -> dict[str, Any]:
        """Refuse a run the org's plan, charge or budget does not allow. Returns the QPU drain estimate.

        ``qpu``: the run's priced hardware plan (``qpu_estimate``), every hardware stage on every hardware backend."""
        if not enabled():
            return {}
        org = principal.org_id
        self.ensure_recharged(org)
        plan_key, _ = self.plan_of(org)
        plan_name = config().plan(plan_key)["name"]
        perks = self.perks(org)
        qpus = [b for b, k in backend_kinds.items() if k == "qpu"]
        if qpus and not perks["qpu"]:
            raise plan_limit("qpu", True, plan_key, f"Real-QPU backends ({', '.join(qpus)}) are not in the {plan_name} plan.")
        widths = [int(s["num_qubits"]) for s in ir_stages if s.get("num_qubits")]
        if widths and any(k == "simulator" for k in backend_kinds.values()) and max(widths) > int(perks["sim_qubits"]):
            raise plan_limit("sim_qubits", max(widths), plan_key, f"The {plan_name} plan simulates up to {perks['sim_qubits']} qubits; this run needs {max(widths)}.")
        active = self.store.query("SELECT COUNT(*) AS n FROM runs WHERE org_id = ? AND status IN ('queued', 'running')", (org,))[0]["n"]
        limit = int(perks["concurrent_runs"])
        if new_runs > limit:
            # Waiting can never help: this request alone is over the limit.
            raise BatteryError(429, "concurrency", f"This needs {new_runs} runs at once; the {plan_name} plan allows {limit}. Pick at most {limit}.", limit=limit, unlocked_by=unlocked_by("concurrent_runs", new_runs))
        if int(active) + new_runs > limit:
            raise BatteryError(429, "concurrency", f"{active} run(s) already queued or running and this needs {new_runs} more; the {plan_name} plan allows {limit} at once. Wait for one to finish.", limit=limit, active=int(active), unlocked_by=unlocked_by("concurrent_runs", int(active) + new_runs))
        level = self.level(org)
        if level <= 0:
            raise BatteryError(402, "battery_empty", "Your battery is empty. It recharges on the next billing day; an admin can also grant batteries.", level=batteries(level))
        start, _ = self.period(org)
        budgets = self.budgets(org)
        if "" in budgets and self.used(org, start) >= budgets[""]:
            raise BatteryError(402, "budget_reached", f"This org's monthly budget of {batteries(budgets[''])} batteries is used up.")
        if principal.user_id in budgets and self.used(org, start, principal.user_id) >= budgets[principal.user_id]:
            raise BatteryError(402, "budget_reached", f"Your monthly budget of {batteries(budgets[principal.user_id])} batteries in this org is used up.")
        est = qpu
        if est is not None:
            threshold = micro(float(config().batteries["spend"]["confirm_qpu_above"]))
            if est["micro"] > level:
                raise BatteryError(402, "insufficient", f"This QPU run drains {'~' if not est['exact'] else ''}{batteries(est['micro'])} batteries; {batteries(level)} left.", drain=est)
            # An estimate that is not exact (QPU seconds, hybrid loops) is always confirmed, whatever the threshold:
            # real hardware never starts on a figure the person has not seen.
            if (est["micro"] >= threshold or not est["exact"]) and confirm_drain != est["micro"]:
                what = f"an estimated ~{batteries(est['micro'])} batteries ({est['basis']})" if not est["exact"] else f"{batteries(est['micro'])} batteries"
                raise BatteryError(409, "confirm_drain", f"This QPU run drains {what}. Confirm to run it.", drain=est)
        return {"qpu": est}

    def admit_write(self, org_id: str, run_id: str, statement: tuple[str, tuple[Any, ...]]) -> None:
        """Write a run that takes a concurrency slot (queued), checking the plan's limit and the battery in the
        same transaction, under the org's lock (``atomic``; BT-10). ``check_start`` answers first with the full
        reasons; this re-check closes the gap between it and the write, which two simultaneous starts shared.
        With the platform's queue cap on (``backpressure.py``, owner decision 2) the same transaction also takes the
        queue lock and checks the cap and the org's fair share, whether Batteries are on or off."""
        from . import backpressure

        cap = backpressure.load()
        on = enabled()
        if not on and cap is None:
            self.store.execute(*statement)
            return
        if on:
            plan_key, _ = self.plan_of(org_id)
            plan_name = config().plan(plan_key)["name"]
            limit = int(self.perks(org_id)["concurrent_runs"])
        keys = (org_lock(org_id), backpressure.LOCK) if cap is not None else (org_lock(org_id),)
        with self.store.atomic(*keys) as tx:
            if on:
                active = int(tx.query("SELECT COUNT(*) AS n FROM runs WHERE org_id = ? AND status IN ('queued', 'running') AND id <> ?", (org_id, run_id))[0]["n"])
                if active >= limit:
                    raise BatteryError(429, "concurrency", f"{active} run(s) already queued or running; the {plan_name} plan allows {limit} at once. Wait for one to finish.", limit=limit, active=active, unlocked_by=unlocked_by("concurrent_runs", active + 1))
                level = _level(tx, org_id)
                if level <= 0:
                    raise BatteryError(402, "battery_empty", "Your battery is empty. It recharges on the next billing day; an admin can also grant batteries.", level=batteries(level))
            if cap is not None:
                backpressure.check(tx, org_id, run_id, cap)
            tx.execute(*statement)

    def check_call(self, org_id: str, user_id: str | None = None) -> None:
        """An instance API call: refused on an empty battery or a used-up budget."""
        if not enabled():
            return
        self.ensure_recharged(org_id)
        level = self.level(org_id)
        if level <= 0:
            raise BatteryError(402, "battery_empty", "This instance's workspace battery is empty; calls resume after its recharge or a grant.", level=batteries(level))
        start, _ = self.period(org_id)
        cap = self.budgets(org_id).get("")
        if cap is not None and self.used(org_id, start) >= cap:
            raise BatteryError(402, "budget_reached", "This workspace's monthly budget is used up.")

    @staticmethod
    def qpu_estimate(ir_data: dict[str, Any], config: Any, points: int = 1, hardware: list[str] | None = None) -> dict[str, Any] | None:
        """Vendor-priced drain of the run's real-QPU work, over every hardware stage on every hardware backend
        (BT-11): quantum stages one job each, variational loops max_iters × evaluations × observables jobs,
        capped at the server's per-run caps (BT-01; ``hardware.plan``). Exact only for per-shot/per-task prices
        on quantum stages."""
        from .hardware import plan

        return Batteries.price_plan(plan(ir_data, config, points, hardware))

    @staticmethod
    def price_plan(work: dict[str, Any]) -> dict[str, Any] | None:
        """A hardware plan (``hardware.plan``) in batteries, per backend at its vendor price; None without hardware work."""
        if not work["backends"]:
            return None
        total, parts, exact = 0, [], True
        for name, b in work["backends"].items():
            price = qpu_price(name)
            if price is None:
                raise BatteryError(402, "qpu_unpriced", f"Real-QPU runs on {name} are not priced: set qpu.usd_per_battery and a vendor price in batteries.yaml (from the vendor's price page, with the date).")
            if price.get("price_per_second_usd"):
                sec = estimated_seconds(price, b["jobs"], b["shots"])
                seconds = sec[0] if sec else b["seconds"]
                amount, basis = qpu_cost(price, b["jobs"], b["shots"], seconds)
                basis += f"; {sec[1]}" if sec else f"; QPU seconds estimated as {seconds:g} s"
                exact = False
            else:
                amount, basis = qpu_cost(price, b["jobs"], b["shots"], None)
                exact = exact and bool(b["exact"])
            total += amount
            parts.append(basis if len(work["backends"]) == 1 else f"{name}: {basis}")
        basis = "; ".join(parts)
        if not exact and work.get("basis"):
            basis += f"; {work['basis']}"
        names = list(work["backends"])
        return {"micro": total, "batteries": batteries(total), "exact": exact, "backend": names[0] if len(names) == 1 else ", ".join(names), "backends": names, "basis": basis, "jobs": work["jobs"], "qpu_seconds": work["seconds"]}

    # metering ----------------------------------------------------------------------------------
    def meter(self, org_id: str, user_id: str | None, run_id: str, stage: dict[str, Any], kind: str | None, usage: dict[str, Any] | None) -> dict[str, Any] | None:
        """Write the drain of one finished stage; the event to stream."""
        if not enabled():
            return None
        backend = stage.get("backend")
        amount, basis = stage_cost(stage, kind, usage)
        feature = "sweep" if stage.get("sweep") else "loop" if stage.get("engine") == "hybrid" else "qpu" if kind == "qpu" else "simulation"
        meta: dict[str, Any] = {"engine": stage.get("engine"), "basis": basis, "feature": feature}
        if stage.get("partial"):
            # QPU work of a stage that failed, was cancelled or paused (BT-02), or found by the reconciler.
            meta.update(partial=True, outcome=stage.get("outcome"))
            basis = f"{basis}; the stage {stage.get('outcome')}: only the provider work it did is charged"
            meta["basis"] = basis
        if usage and usage.get("jobs"):
            meta["provider_jobs"] = [j for j in usage["jobs"] if j][:50]
        self.write(org_id, -amount, "drain", user_id=user_id, run_id=run_id, backend=backend, stage=stage.get("id"), meta=meta)
        self._alerts(org_id, user_id)
        total = self.drained([run_id]).get(run_id, 0)
        if not charging():
            return {"type": "drain", "stage": stage.get("id"), "micro": 0, "batteries": 0.0, "would_charge": batteries(amount), "charged": False, "total_micro": total, "total": batteries(total), "message": f"{stage.get('id')}: {batteries(amount)} batteries metered, not charged (beta prices; {basis})"}
        return {"type": "drain", "stage": stage.get("id"), "micro": amount, "batteries": batteries(amount), "charged": True, "total_micro": total, "total": batteries(total), "message": f"{stage.get('id')}: −{batteries(amount)} batteries ({basis})"}

    def record_cache_hit(self, org_id: str, user_id: str | None, run_id: str, cached_from: str) -> None:
        if enabled():
            self.write(org_id, 0, "cache_hit", user_id=user_id, run_id=run_id, meta={"cached_from": cached_from, "basis": "served from cache: nothing computed"})

    # transfers ---------------------------------------------------------------------------------
    def _transfer_check(self, principal: Principal, amount: float) -> int:
        if not enabled():
            raise BatteryError(404, "disabled", "Batteries are off on this server.")
        if principal.role_in(principal.org_id) != "admin":
            raise BatteryError(403, "forbidden", "Only an admin of this org can give its batteries.")
        m = micro(amount)
        if m <= 0:
            raise BatteryError(422, "invalid", "Give a positive number of batteries.")
        self.ensure_recharged(principal.org_id)
        if m > self.level(principal.org_id):
            raise BatteryError(402, "insufficient", f"Only {batteries(self.level(principal.org_id))} batteries left to give.")
        return m

    def _debit(self, org_id: str, m: int, statements: list[tuple[str, tuple[Any, ...]]]) -> None:
        """Take ``m`` from the org's battery with ``statements``, the level checked in the same transaction
        under the org's lock (BT-10): two simultaneous gifts or boosts cannot both spend the same batteries."""
        with self.store.atomic(org_lock(org_id)) as tx:
            level = _level(tx, org_id)
            if m > level:
                raise BatteryError(402, "insufficient", f"Only {batteries(level)} batteries left to give.")
            for sql, args in statements:
                tx.execute(sql, args)

    def gift(self, principal: Principal, to_org: str, to_user: str | None, amount: float, note: str, gift_id: str | None = None) -> dict[str, Any]:
        """``gift_id``: chosen by the caller when the request carries an ``Idempotency-Key`` (main.py)."""
        m = self._transfer_check(principal, amount)
        if to_org == principal.org_id:
            raise BatteryError(422, "invalid", "That is this org's own battery.")
        gift_id, now = gift_id or f"g-{uuid7()}", time.time()
        meta = {"gift_id": gift_id, "note": note[:200]}
        self._debit(
            principal.org_id,
            m,
            [
                self._row(principal.org_id, -m, "gift_out", user_id=principal.user_id, meta={**meta, "to_org": to_org}, ts=now),
                self._row(to_org, m, "gift_in", user_id=principal.user_id, meta={**meta, "from_org": principal.org_id}, ts=now),
                ("INSERT INTO gifts (id, from_user, from_org, to_org, to_user, amount, note, ts) VALUES (?, ?, ?, ?, ?, ?, ?, ?)", (gift_id, principal.user_id, principal.org_id, to_org, to_user, m, note[:200], now)),
            ],
        )
        return {"id": gift_id, "batteries": batteries(m), "to_org": to_org}

    def gifts_for(self, principal: Principal) -> list[dict[str, Any]]:
        """Unseen gifts to this user, or to an org they administer."""
        admin_orgs = [o["id"] for o in principal.orgs if o["role"] == "admin"]
        marks = ", ".join("?" * len(admin_orgs)) or "''"
        rows = self.store.query(
            f"SELECT g.*, u.email AS from_email, u.name AS from_name FROM gifts g LEFT JOIN users u ON u.id = g.from_user "
            f"WHERE g.seen = 0 AND (g.to_user = ? OR (g.to_user IS NULL AND g.to_org IN ({marks}))) ORDER BY g.ts",
            (principal.user_id, *admin_orgs),
        )
        return [{"id": r["id"], "batteries": batteries(r["amount"]), "note": r["note"], "from": r["from_email"] or r["from_name"], "to_org": r["to_org"], "ts": r["ts"]} for r in rows]

    def gift_seen(self, principal: Principal, gift_id: str) -> None:
        if not any(g["id"] == gift_id for g in self.gifts_for(principal)):
            raise BatteryError(404, "unknown", "No such unseen gift.")
        self.store.execute("UPDATE gifts SET seen = 1 WHERE id = ?", (gift_id,))

    def boost(self, principal: Principal, to_org: str, amount: float, boost_id: str | None = None) -> dict[str, Any]:
        if principal.role_in(to_org) is None:
            raise BatteryError(404, "unknown", "You can boost a workspace you belong to.")
        if any(o["id"] == to_org and o["personal"] for o in principal.orgs):
            raise BatteryError(422, "invalid", "Personal workspaces cannot be boosted; boost a team workspace.")
        if to_org == principal.org_id:
            raise BatteryError(422, "invalid", "Boost from your personal workspace (or another org) into this one.")
        m = self._transfer_check(principal, amount)
        boost_id, now = boost_id or f"b-{uuid7()}", time.time()
        window = float((config().plans.get("boosts") or {}).get("window_days", 30))
        self._debit(
            principal.org_id,
            m,
            [
                self._row(principal.org_id, -m, "boost_out", user_id=principal.user_id, meta={"boost_id": boost_id, "to_org": to_org}, ts=now),
                self._row(to_org, m, "boost_in", user_id=principal.user_id, meta={"boost_id": boost_id, "from_org": principal.org_id}, ts=now),
                ("INSERT INTO boosts (id, from_user, from_org, to_org, amount, ts, until) VALUES (?, ?, ?, ?, ?, ?, ?)", (boost_id, principal.user_id, principal.org_id, to_org, m, now, now + window * 86400)),
            ],
        )
        return {"id": boost_id, "batteries": batteries(m), **self.boost_state(to_org)}

    def grant(self, org_id: str, amount: float, note: str, by: str) -> None:
        m = micro(amount)
        if m == 0:
            raise BatteryError(422, "invalid", "Grant a non-zero number of batteries.")
        self.write(org_id, m, "grant", user_id=by, meta={"note": note[:200]})

    # read models -------------------------------------------------------------------------------
    def status(self, principal: Principal) -> dict[str, Any]:
        if not enabled():
            return {"enabled": False}
        org = principal.org_id
        self.ensure_recharged(org)
        plan_key, _ = self.plan_of(org)
        plan = effective_plan(self.store, plan_key)
        level = self.level(org)
        start, end = self.period(org)
        recharge = micro(float(plan["recharge"]))
        budgets = self.budgets(org)
        return {
            "enabled": True,
            "org_id": org,
            "plan": {"key": plan_key, "name": plan["name"], "color": plan["color"], "recharge": plan["recharge"], "rollover_cap": plan["rollover_cap"], "storage_quota_gb": plan["storage_quota_gb"]},
            "perks": self.perks(org),
            "level_micro": level,
            "level": batteries(level),
            "low": level < recharge * float(config().batteries["spend"]["low_fraction"]),
            "period": {"start": start, "end": end},
            "used_this_period": batteries(self.used(org, start)),
            "would_charge_this_period": batteries(self.would_charge(org, start)),
            "billing": billing(),
            "budgets": {("org" if k == "" else k): batteries(v) for k, v in budgets.items()},
            "alerts": self.alerts(org, principal.user_id),
            "gifts": self.gifts_for(principal),
            "boost": self.boost_state(org),
            "stored_gb": round(self.stored_bytes(org) / 1e9, 4),
            "role": principal.role_in(org),
        }

    def usage(self, org_id: str, days: int = 30) -> dict[str, Any]:
        from qstudio_exec import backend_names, get_backend

        days = max(1, min(days, 366))
        since = time.time() - days * 86400
        rows = self.store.query(
            "SELECT l.delta, l.reason, l.backend, l.ts, l.meta, l.run_id, r.workflow_id, r.workflow_name, r.project_id "
            "FROM battery_ledger l LEFT JOIN runs r ON r.id = l.run_id WHERE l.org_id = ? AND l.ts >= ? ORDER BY l.ts",
            (org_id, since),
        )
        daily: dict[str, dict[str, float]] = {}
        by_backend: dict[str, int] = {}
        by_engine: dict[str, int] = {}
        by_project: dict[str, int] = {}
        by_workflow: dict[str, dict[str, Any]] = {}
        for r in rows:
            day = datetime.fromtimestamp(float(r["ts"]), UTC).strftime("%Y-%m-%d")
            d = daily.setdefault(day, {"drained": 0, "recharged": 0, "given": 0})
            delta = int(r["delta"])
            if r["reason"] in USE:
                d["drained"] += -delta
            elif r["reason"] in CREDIT:
                d["recharged"] += delta
            elif delta < 0:
                d["given"] += -delta
            if r["reason"] == "drain":
                meta = json.loads(r.get("meta") or "{}")
                by_backend[r["backend"] or "classical"] = by_backend.get(r["backend"] or "classical", 0) - delta
                by_engine[meta.get("engine") or "?"] = by_engine.get(meta.get("engine") or "?", 0) - delta
                by_project[r["project_id"] or "—"] = by_project.get(r["project_id"] or "—", 0) - delta
                wf = by_workflow.setdefault(r["workflow_id"] or "—", {"workflow_id": r["workflow_id"], "name": r["workflow_name"] or "untitled", "drained": 0, "qpu": 0})
                wf["drained"] -= delta
                if r["backend"] and r["backend"] in backend_names() and get_backend(r["backend"]).kind == "qpu":
                    wf["qpu"] -= delta
        # Cache behaviour per workflow, from the runs themselves.
        kinds = {n: get_backend(n).kind for n in backend_names()}
        runs = self.store.query("SELECT workflow_id, workflow_name, cache_key, cached_from, backends, status, created FROM runs WHERE org_id = ? AND created >= ? ORDER BY created", (org_id, since))
        seen_keys: set[str] = set()
        stats: dict[str, dict[str, int]] = {}
        for run in runs:
            st = stats.setdefault(run["workflow_id"] or "—", {"runs": 0, "cached": 0, "unseeded": 0, "recomputed": 0})
            st["runs"] += 1
            backends = json.loads(run["backends"] or "[]") if isinstance(run["backends"], str) else (run["backends"] or [])
            if run["cached_from"]:
                st["cached"] += 1
            elif run["cache_key"] is None:
                if all(kinds.get(b) == "simulator" for b in backends):
                    st["unseeded"] += 1
            else:
                if run["cache_key"] in seen_keys:
                    st["recomputed"] += 1
                if run["status"] == "succeeded":
                    seen_keys.add(run["cache_key"])
        top = []
        for key, wf in sorted(by_workflow.items(), key=lambda kv: -kv[1]["drained"])[:10]:
            st = stats.get(key, {"runs": 0, "cached": 0, "unseeded": 0, "recomputed": 0})
            hints = []
            if st["unseeded"]:
                hints.append(f"{st['unseeded']} of {st['runs']} runs had no seed, so they could not be served from cache. Pin a seed to reuse identical results for free.")
            if st["recomputed"]:
                hints.append(f"{st['recomputed']} run(s) recomputed a result that was already cached (Re-run or Recompute anyway); a normal Run would have drained 0.")
            if wf["drained"] and wf["qpu"] / wf["drained"] > 0.5:
                hints.append(f"{round(100 * wf['qpu'] / wf['drained'])}% of this workflow's drain is QPU time. Try it on aer_calibrated (a device's noise, simulated) before spending hardware time.")
            top.append(
                {
                    **{k: v for k, v in wf.items() if k != "qpu"},
                    "drained": batteries(wf["drained"]),
                    "runs": st["runs"],
                    "cache_hits": st["cached"],
                    "cache_hit_rate": round(st["cached"] / st["runs"], 3) if st["runs"] else None,
                    "hints": hints,
                }
            )

        def scale(d: dict[str, int]) -> dict[str, float]:
            return {k: batteries(v) for k, v in sorted(d.items(), key=lambda kv: -kv[1])}

        return {
            "days": days,
            "daily": [{"date": k, **{f: batteries(v) for f, v in d.items()}} for k, d in sorted(daily.items())],
            "by_backend": scale(by_backend),
            "by_engine": scale(by_engine),
            "by_project": scale(by_project),
            "top_workflows": top,
        }

    # profiles (cosmetic perks) -----------------------------------------------------------------
    def profile(self, user_id: str) -> dict[str, Any]:
        rows = self.store.query("SELECT cosmetics FROM profiles WHERE user_id = ?", (user_id,))
        return json.loads(rows[0]["cosmetics"]) if rows else {}

    def set_profile(self, principal: Principal, body: dict[str, Any]) -> dict[str, Any]:
        allowed = set(self.cosmetics_allowed(principal))
        out: dict[str, Any] = {}
        need = {"badge": "badge", "ring": "ring", "canvas_theme": "canvas_themes", "node_color": "node_colors", "share_accent": "share_accent"}
        for key, value in body.items():
            if key not in need:
                raise BatteryError(422, "invalid", f"Unknown profile setting {key!r}.")
            off = value in (None, False, "default")
            if not off and need[key] not in allowed:
                raise plan_limit("cosmetics", need[key], self.plan_of(principal.org_id)[0], f"{need[key].replace('_', ' ').capitalize()} is a perk of a paid plan.")
            if key in ("badge", "ring"):
                out[key] = bool(value)
            elif key == "canvas_theme":
                if value not in (None, *CANVAS_THEMES):
                    raise BatteryError(422, "invalid", f"Canvas themes: {', '.join(CANVAS_THEMES)}.")
                out[key] = value or "default"
            else:
                if value is not None and not (isinstance(value, str) and len(value) == 7 and value.startswith("#") and all(c in "0123456789abcdefABCDEF" for c in value[1:])):
                    raise BatteryError(422, "invalid", "Colours are #RRGGBB.")
                out[key] = value
        merged = {**self.profile(principal.user_id), **out}
        self.store.execute(
            "INSERT INTO profiles (user_id, cosmetics, updated) VALUES (?, ?, ?) ON CONFLICT (user_id) DO UPDATE SET cosmetics = excluded.cosmetics, updated = excluded.updated",
            (principal.user_id, json.dumps(merged), time.time()),
        )
        return merged

    def effective_profile(self, principal: Principal) -> dict[str, Any]:
        """Stored settings, with any no longer covered by a plan switched off."""
        allowed = set(self.cosmetics_allowed(principal))
        p = self.profile(principal.user_id)
        return {
            "badge": bool(p.get("badge")) and "badge" in allowed,
            "ring": bool(p.get("ring")) and "ring" in allowed,
            "canvas_theme": p.get("canvas_theme", "default") if "canvas_themes" in allowed else "default",
            "node_color": p.get("node_color") if "node_colors" in allowed else None,
            "share_accent": p.get("share_accent") if "share_accent" in allowed else None,
            "allowed": sorted(allowed),
        }

    # scheduler ---------------------------------------------------------------------------------
    def recharge_all(self) -> int:
        """Open due billing periods for every org. Returns how many orgs were checked."""
        orgs = self.store.query("SELECT id FROM orgs", ())
        for org in orgs:
            self.ensure_recharged(org["id"])
        return len(orgs)

    def start_scheduler(self, interval_s: float) -> None:
        from .lifecycle import draining, loops

        loops.register("recharge", interval_s)

        def loop() -> None:
            while not self._stop.wait(interval_s) and not draining.is_set():
                with loops.tick("recharge", interval_s):
                    try:
                        if enabled():
                            self.recharge_all()
                    except Exception:  # keep the loop alive; the next tick retries
                        import logging

                        logging.getLogger("qstudio.batteries").exception("recharge loop failed")

        threading.Thread(target=loop, name="qstudio-recharge", daemon=True).start()


def is_platform_admin(principal: Principal) -> bool:
    """Assigns plans and grants: the built-in local user with auth off, else emails in ``QSTUDIO_ADMINS``.

    A person signed in with GitHub is NOT the local user even with auth off: on a server several people can
    reach, "everyone is an admin" would hand them the kill switches and plan grants. They are admins only by email."""
    if auth_mode() == "off" and principal.provider == "local":
        return True
    admins = {e.strip().lower() for e in qstudio_config.environ.get("QSTUDIO_ADMINS", "").split(",") if e.strip()}
    return bool(principal.email) and principal.email.lower() in admins


def preview_cost(stages: list[dict[str, Any]], cached: bool) -> dict[str, Any]:
    """Per-stage drain for the pre-run preview: "~" from history, exact for per-shot QPU prices."""
    from qstudio_exec import backend_names, get_backend

    if cached:
        return {"total": 0.0, "estimate": False, "cached": True, "complete": True, "note": "An identical run is cached: this run drains 0.", "billing": billing()}
    total, estimate, complete = 0, False, True
    for st in stages:
        name = st.get("backend")
        backend = get_backend(name) if name and name in backend_names() else None
        cost: dict[str, Any]
        if backend is not None and backend.kind == "qpu" and getattr(backend, "billable", lambda: False)():
            price = qpu_price(name)
            if price is None:
                cost = {"batteries": None, "note": "not priced in batteries.yaml"}
            elif st["engine"] == "quantum" and st.get("shots") and (not price.get("price_per_second_usd") or price.get("estimate_seconds")):
                amount, basis, exact = qpu_stage_estimate(price, int(st["shots"]))
                cost = {"batteries": batteries(amount), "estimate": not exact, "basis": basis}
            else:
                cost = {"batteries": None, "note": "QPU work of this stage is known after the run"}
        elif st.get("runtime_ms"):
            amount, basis = simulator_cost(st["runtime_ms"]["median"] / 1000)
            cost = {"batteries": batteries(amount), "estimate": True, "basis": f"{basis}; median of {st['runtime_ms']['runs']} earlier run(s)"}
        else:
            cost = {"batteries": None, "note": "known after this circuit has run once"}
        st["cost"] = cost
        if cost["batteries"] is None:
            complete = False
        else:
            total += micro(cost["batteries"])
            estimate = estimate or bool(cost.get("estimate"))
    return {"total": batteries(total), "estimate": estimate, "cached": False, "complete": complete, "billing": billing()}
