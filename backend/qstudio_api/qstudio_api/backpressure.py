"""The platform-wide cap on queued runs, with a fair share per organization (Phase 2.5, owner decision 2).

**The rule** (``config/slo.yaml`` ``queue:``; ``docs/release/SLO_RESULTS.md`` has the derivation of the numbers):

* the whole platform holds at most ``cap`` runs waiting in the queue (status ``queued``);
* one organization may hold at most ``max(per_org_floor, floor(share × (cap − queued by the other orgs)))``
  of them: of the slots the other orgs leave, it may take ``share`` (half, as shipped), never fewer than the floor.

Alone on a quiet platform an org may fill half the queue; two orgs flooding settle at a third each, leaving a third
for everyone else; however many orgs flood, each newcomer finds room (until the platform cap). The per-org floor
lets a small org queue a few runs even on a busy platform, as long as the platform cap has room.

**When full**: HTTP 429 with ``Retry-After`` and the code ``queue_full`` (``scope``: ``platform`` or ``org``), with a
plain message; nothing is queued and no Battery is drained. ``Retry-After`` is ``retry_after_s`` (10 s as shipped:
the cap is sized so the newest waiting run starts within the 10-second run-start target, so a retry after that
long usually finds room).

**Atomic** (BT-10): ``precheck`` answers early (in the request, with the reason); the run's queued row is then
written by ``Batteries.admit_write`` inside one transaction that holds the org's lock and the queue lock
(``LOCK``) and counts again (``check``), so two simultaneous starts cannot both take the last slot.

``QSTUDIO_QUEUE_CAP`` overrides the cap (a number; ``off`` or ``0`` turns the cap off: the unit tests' default).
The alert ``queue-near-full`` fires at 80% of the cap (probe ``queue_fill_ratio``).
"""

from __future__ import annotations

import math
import qstudio_config
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from .batteries import BatteryError

#: The ``SqlStore.atomic`` key every run admission takes after its org's lock while the cap is on.
LOCK = "runs:queue-cap"
CONFIG = "config/slo.yaml"
ROOT = Path(__file__).resolve().parents[3]


@dataclass(frozen=True)
class QueueCap:
    cap: int
    per_org_floor: int
    share: float
    retry_after_s: int
    alert_ratio: float

    def org_limit(self, others: int) -> int:
        """The most queued runs one org may hold while the other orgs hold ``others``."""
        return max(self.per_org_floor, math.floor(self.share * max(0, self.cap - others)))


class QueueFull(BatteryError):
    """429 ``queue_full``: the platform's queue, or this org's share of it, is full right now."""

    def __init__(self, message: str, *, scope: str, retry_after_s: int, **extra: Any) -> None:
        super().__init__(429, "queue_full", message, scope=scope, retry_after_s=retry_after_s, **extra)


def config_path(env: Mapping[str, str] | None = None) -> Path:
    env = qstudio_config.environ if env is None else env
    raw = (env.get("QSTUDIO_SLO_CONFIG") or "").strip()
    if raw:
        return Path(raw)
    for base in (ROOT, Path.cwd(), Path("/app")):
        if (base / CONFIG).exists():
            return base / CONFIG
    return ROOT / CONFIG


_cache: dict[tuple[str, float], dict[str, Any]] = {}


def slo_config(env: Mapping[str, str] | None = None) -> dict[str, Any]:
    """``config/slo.yaml`` (re-read when the file changes)."""
    import yaml

    path = config_path(env)
    key = (str(path), path.stat().st_mtime)
    if key not in _cache:
        _cache.clear()
        _cache[key] = yaml.safe_load(path.read_text()) or {}
    return _cache[key]


def validate(doc: Any) -> list[str]:
    q = (doc or {}).get("queue") if isinstance(doc, dict) else None
    if not isinstance(q, dict):
        return ["no `queue:` section"]
    problems = []
    for key, lo in (("cap", 1), ("per_org_floor", 1), ("retry_after_s", 1)):
        if not isinstance(q.get(key), int) or q[key] < lo:
            problems.append(f"queue.{key} must be a whole number >= {lo}")
    for key in ("share", "alert_ratio"):
        if not isinstance(q.get(key), (int, float)) or not 0 < float(q[key]) <= 1:
            problems.append(f"queue.{key} must be a number in (0, 1]")
    return problems


def load(env: Mapping[str, str] | None = None) -> QueueCap | None:
    """The queue cap in force, or None when it is off (``QSTUDIO_QUEUE_CAP=off`` or ``0``)."""
    env = qstudio_config.environ if env is None else env
    raw = (env.get("QSTUDIO_QUEUE_CAP") or "").strip().lower()
    if raw in ("off", "0", "no", "false"):
        return None
    doc = slo_config(env)
    if problems := validate(doc):
        raise ValueError(f"{config_path(env)}: " + "; ".join(problems))
    q = doc["queue"]
    cap = int(q["cap"])
    if raw:
        if not raw.isdigit():
            raise ValueError(f"QSTUDIO_QUEUE_CAP is {raw!r}: a whole number, or off")
        cap = int(raw)
    return QueueCap(cap=cap, per_org_floor=int(q["per_org_floor"]), share=float(q["share"]), retry_after_s=int(q["retry_after_s"]), alert_ratio=float(q["alert_ratio"]))


def counts(query: Callable[..., list[dict[str, Any]]], org_id: str, exclude_run_id: str | None = None) -> tuple[int, int]:
    """(queued runs on the platform, queued runs of this org), leaving out ``exclude_run_id`` (a run re-queued)."""
    sql = "SELECT org_id, COUNT(*) AS n FROM runs WHERE status = 'queued'"
    args: tuple[Any, ...] = ()
    if exclude_run_id is not None:
        sql += " AND id <> ?"
        args = (exclude_run_id,)
    rows = query(sql + " GROUP BY org_id", args)
    total = sum(int(r["n"]) for r in rows)
    mine = sum(int(r["n"]) for r in rows if r["org_id"] == org_id)
    return total, mine


def decide(c: QueueCap, total: int, mine: int, new_runs: int = 1) -> QueueFull | None:
    """The refusal for ``new_runs`` more queued runs of an org holding ``mine`` of ``total``, or None (admitted)."""
    others = total - mine
    limit = c.org_limit(others)
    wait = c.retry_after_s
    if total + new_runs > c.cap:
        return QueueFull(
            f"Studio's run queue is full right now ({total} runs waiting; the limit is {c.cap}). Nothing was started or charged. Try again in about {wait} s.",
            scope="platform", retry_after_s=wait, limit=c.cap, queued=total,
        )
    if mine + new_runs > limit:
        alone = c.org_limit(0)
        if new_runs > alone:
            message = f"This needs {new_runs} queue slots at once; one organization may hold at most {alone} waiting runs. Start at most {alone} at a time."
        else:
            message = (f"Your organization already has {mine} run(s) waiting, its fair share of the queue while Studio is busy ({limit}). "
                       f"Nothing was started or charged. Try again in about {wait} s, when some have started.")
        return QueueFull(message, scope="org", retry_after_s=wait, limit=limit, queued=mine)
    return None


def precheck(store: Any, org_id: str, new_runs: int = 1) -> None:
    """The early answer, in the request (``_admit``); ``check`` decides again inside the write's transaction."""
    c = load()
    if c is None:
        return
    total, mine = counts(store.query, org_id)
    if refusal := decide(c, total, mine, new_runs):
        raise refusal


def check(tx: Any, org_id: str, run_id: str, c: QueueCap) -> None:
    """Inside ``Batteries.admit_write``'s transaction (``LOCK`` held): may this run take a queue slot?"""
    total, mine = counts(tx.query, org_id, exclude_run_id=run_id)
    if refusal := decide(c, total, mine, 1):
        raise refusal


def fill_ratio(store: Any) -> float | None:
    """Queued runs / cap (the alert ``queue-near-full``), or None when the cap is off."""
    c = load()
    if c is None:
        return None
    total = int(store.query("SELECT COUNT(*) AS n FROM runs WHERE status = 'queued'")[0]["n"])
    return total / c.cap
