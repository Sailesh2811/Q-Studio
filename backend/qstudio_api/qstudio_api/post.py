"""Stage S8 after a run: Tier-4 checks on its results (docs/middleware/PLAN.md §4).

Written to ``runs.middleware_post`` when the run ends (the runner's finish
hook). Before the run is handed to the runner, S7 records what S8 needs there
(the exact references and the spec's tolerances), so the result is never
compared with something that was written later.

* **Shot noise:** for every distribution, the shots and a 95 % Wilson interval
  for its most likely outcome (binomial).
* **Reference:** a variational energy against the exact ground energy (Tier 3),
  within the spec's ``tolerances.energy_abs`` when it states one; without a
  tolerance the difference is reported, not judged.

Nothing here changes a run's outcome: S8 records, and its mode decides how it
is shown. Mitigation and its sanity check arrive with error control (M6).
"""

from __future__ import annotations

import logging
import math
import time
from collections.abc import Callable
from typing import Any

log = logging.getLogger("qstudio.middleware")
Z95 = 1.959963984540054


def wilson(k: int, n: int, z: float = Z95) -> tuple[float, float]:
    if n <= 0:
        return 0.0, 1.0
    p = k / n
    d = 1 + z * z / n
    c = (p + z * z / (2 * n)) / d
    h = z * math.sqrt(p * (1 - p) / n + z * z / (4 * n * n)) / d
    return max(0.0, c - h), min(1.0, c + h)


def _counts(value: Any) -> dict[str, int] | None:
    if isinstance(value, dict) and value and all(isinstance(k, str) and isinstance(v, int) and not isinstance(v, bool) for k, v in value.items()) and all(set(k) <= {"0", "1", " "} for k in value):
        return value
    return None


def _energy(value: Any) -> float | None:
    if isinstance(value, (int, float)) and not isinstance(value, bool):
        return float(value)
    if isinstance(value, dict) and isinstance(value.get("value"), (int, float)):
        return float(value["value"])
    return None


def tier4(result: dict[str, Any] | None, pending: dict[str, Any] | None) -> dict[str, Any]:
    items: list[dict[str, Any]] = []
    for term in (result or {}).get("results") or []:
        node, port, value = term.get("node"), term.get("port"), term.get("value")
        counts = _counts(value)
        if counts:
            shots = sum(counts.values())
            top, k = max(counts.items(), key=lambda kv: kv[1])
            lo, hi = wilson(k, shots)
            items.append({"check": "shot_noise", "tier": 4, "status": "passed", "node": node, "port": port, "message": f"{node}.{port}: {shots} shots; P({top}) = {k / shots:.4f}, 95% interval [{lo:.4f}, {hi:.4f}] (Wilson)", "shots": shots, "top": top, "interval": [lo, hi]})
    refs = (pending or {}).get("references") or {}
    tol = (pending or {}).get("energy_abs")
    for node, ref in refs.items():
        got = next((_energy(t.get("value")) for t in (result or {}).get("results") or [] if t.get("node") == node and t.get("port") == "energy"), None)
        if got is None:
            items.append({"check": "reference", "tier": 4, "status": "info", "node": node, "message": f"{node}: no energy result to compare with the exact reference"})
            continue
        diff = got - float(ref["energy"])
        if tol is None:
            items.append({"check": "reference", "tier": 4, "status": "info", "node": node, "message": f"{node}: E = {got:.8f}, exact {ref['energy']:.8f} ({ref['method']}): off by {diff:+.2e}; the spec states no tolerance, so this is not judged", "difference": diff})
        else:
            ok = abs(diff) <= float(tol)
            items.append({"check": "reference", "tier": 4, "status": "passed" if ok else "error", "node": node, "field": "tolerances.energy_abs", "expected": f"|ΔE| ≤ {tol}", "actual": diff, "message": f"{node}: E = {got:.8f}, exact {ref['energy']:.8f} ({ref['method']}): |ΔE| = {abs(diff):.2e} {'within' if ok else 'outside'} the spec's tolerance {tol}"})
    errors = [i for i in items if i["status"] == "error"]
    status = "failed" if errors else ("passed" if items else "skipped")
    reason = (f"{len(errors)} result check(s) failed: " + "; ".join(i["message"] for i in errors[:2])) if errors else (None if items else "No result to check (no distribution and no reference).")
    return {"status": status, "reason": reason, "items": items, "checked": time.time()}


def with_post(hook: Callable[..., list[dict[str, Any]]] | None, store: Any) -> Callable[..., list[dict[str, Any]]]:
    """Wrap the runner's finish hook: S8 runs on a succeeded run's result and is saved with it."""

    def on_finished(rec: dict[str, Any], result: dict[str, Any] | None, status: str) -> list[dict[str, Any]]:
        out = hook(rec, result, status) if hook is not None else []
        if status != "succeeded":
            return out
        try:
            pending = (store.get(rec["id"]) or {}).get("middleware_post") or {}
            post = tier4(result, pending)
            from .control_host import readout_rehearsal

            mitigated = readout_rehearsal(rec, result)
            if mitigated:
                post["items"] = [*post["items"], *mitigated]
                if post["status"] == "skipped":
                    post["status"], post["reason"] = "passed", None
            store.update(rec["id"], middleware_post={**pending, **post})
        except Exception:  # S8 never changes a run's outcome; it is logged
            log.exception("stage S8 could not check run %s", rec.get("id"))
        return out

    return on_finished
