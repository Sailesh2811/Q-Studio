"""Optimizers for variational loops, run inside one worker next to the backend.

``optimize`` drives COBYLA, L-BFGS-B (SciPy), SPSA or Adam over an objective
and reports every iteration to a ``LoopControl`` (the runner's): that is
where live progress is streamed, where pause, cancel and caps take effect,
and where checkpoints are kept so a stopped loop can resume.

Resuming is exact for SPSA and Adam (their whole state is checkpointed,
random generator included). SciPy's COBYLA and L-BFGS-B keep internal state
they do not expose, so they restart from the checkpointed best parameters,
with the history so far kept; the result says ``restarted_from_checkpoint``.

What counts as an iteration: one objective evaluation for COBYLA (it makes
one per step); one SciPy iteration for L-BFGS-B; one update for SPSA and
Adam. Gradients are central finite differences by default (exact enough on
exact simulators), or the parameter-shift rule, which is exact only when each
parameter enters a single standard rotation (rx, ry, rz, p) with coefficient 1.
"""

from __future__ import annotations

import math
import time
from collections.abc import Callable
from dataclasses import dataclass, field
from typing import Any, Protocol

import numpy as np

Objective = Callable[[np.ndarray], float]

METHODS = ("cobyla", "lbfgsb", "spsa", "adam")
GRADIENTS = ("finite_difference", "parameter_shift")
#: Checkpoint every this many iterations (and always on pause or cancel).
CHECKPOINT_EVERY = 10


class LoopControl(Protocol):
    """What the runner gives a loop. All methods may raise to stop the run (pause, cancel)."""

    def iteration(self, i: int, value: float, x: np.ndarray, best: float, state: Callable[[], dict[str, Any]], final: bool = False) -> None: ...

    def checkpoint(self, state: dict[str, Any]) -> None: ...

    def restored(self) -> dict[str, Any] | None: ...

    def over_budget(self) -> str | None: ...


@dataclass
class OptimizeResult:
    x: list[float]
    value: float
    history: list[float] = field(default_factory=list)
    evaluations: int = 0
    converged: bool = False
    iterations: int = 0
    #: Why it stopped: converged, max_iters, time_cap, battery_cap.
    stopped: str = "max_iters"
    restarted_from_checkpoint: bool = False

    def to_json(self) -> dict[str, Any]:
        return {
            "x": self.x,
            "value": self.value,
            "history": self.history,
            "evaluations": self.evaluations,
            "converged": self.converged,
            "iterations": self.iterations,
            "stopped": self.stopped,
            "restarted_from_checkpoint": self.restarted_from_checkpoint,
        }


class _Stop(Exception):
    def __init__(self, reason: str) -> None:
        super().__init__(reason)
        self.reason = reason


def gradient(f: Objective, x: np.ndarray, rule: str = "finite_difference", h: float = 1e-4) -> np.ndarray:
    """∂f/∂xᵢ by central differences or the parameter-shift rule (2 evaluations per parameter)."""
    g = np.zeros_like(x)
    shift = math.pi / 2 if rule == "parameter_shift" else h
    for i in range(len(x)):
        e = np.zeros_like(x)
        e[i] = shift
        if rule == "parameter_shift":
            g[i] = (f(x + e) - f(x - e)) / 2
        else:
            g[i] = (f(x + e) - f(x - e)) / (2 * h)
    return g


def optimize(
    objective: Objective,
    x0: np.ndarray,
    *,
    method: str = "cobyla",
    maxiter: int = 150,
    tol: float = 1e-6,
    seed: int | None = None,
    log: Callable[[str], None] | None = None,
    log_every: int = 25,
    control: LoopControl | None = None,
    gradient_rule: str = "finite_difference",
    time_cap_s: float | None = None,
    learning_rate: float = 0.1,
) -> OptimizeResult:
    """Minimise ``objective`` within ``maxiter`` iterations (and the caps)."""
    method = method.lower().replace("-", "").replace("_", "")
    if method not in METHODS:
        raise ValueError(f"unknown optimizer {method!r}; use one of {', '.join(METHODS)}")
    if gradient_rule not in GRADIENTS:
        raise ValueError(f"unknown gradient rule {gradient_rule!r}; use {' or '.join(GRADIENTS)}")
    started = time.monotonic()
    restored = control.restored() if control else None
    st: dict[str, Any] = {
        "method": method,
        "x": [float(v) for v in x0],
        "best_x": [float(v) for v in x0],
        "best_v": math.inf,
        "history": [],
        "evaluations": 0,
        "it": 0,
    }
    resumed = False
    if restored and restored.get("method") == method:
        st.update({k: restored[k] for k in ("x", "best_x", "best_v", "history", "evaluations", "it") if k in restored})
        st["extra"] = restored.get("extra", {})
        resumed = True
    st.setdefault("extra", {})

    def f(x: np.ndarray) -> float:
        st["evaluations"] += 1
        return float(objective(np.asarray(x, dtype=float)))

    def snapshot() -> dict[str, Any]:
        return {k: v for k, v in st.items()}

    def step(x: np.ndarray, value: float) -> None:
        """One iteration done: record, report, checkpoint, check the caps."""
        st["it"] += 1
        st["history"].append(float(value))
        st["x"] = [float(v) for v in x]
        if value < st["best_v"]:
            st["best_v"], st["best_x"] = float(value), [float(v) for v in x]
        if log and st["it"] % log_every == 0:
            log(f"iteration {st['it']}: value {value:.6f} (best {st['best_v']:.6f})")
        if control:
            control.iteration(st["it"], float(value), np.asarray(x), st["best_v"], snapshot)
            if st["it"] % CHECKPOINT_EVERY == 0:
                control.checkpoint(snapshot())
        if st["it"] >= maxiter:
            raise _Stop("max_iters")
        if time_cap_s and time.monotonic() - started >= time_cap_s:
            raise _Stop("time_cap")
        reason = control.over_budget() if control else None
        if reason:
            raise _Stop(reason)

    x_start = np.asarray(st["best_x"] if resumed and method in ("cobyla", "lbfgsb") else st["x"], dtype=float)
    stopped = "converged"
    converged = False
    try:
        if st["it"] >= maxiter:
            raise _Stop("max_iters")
        if method == "cobyla":
            from scipy.optimize import minimize

            def tracked(x: np.ndarray) -> float:
                v = f(x)
                step(x, v)
                return v

            res = minimize(tracked, x_start, method="COBYLA", options={"maxiter": int(maxiter - st["it"]) + 1, "rhobeg": 0.5}, tol=tol)
            converged = bool(res.success)
        elif method == "lbfgsb":
            from scipy.optimize import minimize

            last: dict[str, float] = {}

            def fun(x: np.ndarray) -> float:
                v = f(x)
                last["v"] = v
                return v

            def jac(x: np.ndarray) -> np.ndarray:
                return gradient(f, np.asarray(x, dtype=float), gradient_rule)

            res = minimize(fun, x_start, jac=jac, method="L-BFGS-B", callback=lambda xk: step(xk, last.get("v", f(xk))), options={"maxiter": int(maxiter - st["it"]) + 1, "ftol": tol, "gtol": tol})
            converged = bool(res.success)
        elif method == "spsa":
            converged = _spsa(f, step, st, seed, maxiter, tol)
        else:
            converged = _adam(f, step, st, gradient_rule, tol, learning_rate)
        stopped = "converged" if converged else "max_iters"
    except _Stop as stop:
        stopped = stop.reason
        converged = stop.reason == "converged"
    if method == "spsa" and st["history"]:
        # SPSA's per-iteration values are probe estimates: report one exact
        # evaluation at the final parameters instead.
        final = np.asarray(st["x"], dtype=float)
        st["best_x"], st["best_v"] = [float(v) for v in final], f(final)
    result = OptimizeResult(
        x=[float(v) for v in st["best_x"]],
        value=float(st["best_v"]),
        history=list(st["history"]),
        evaluations=int(st["evaluations"]),
        converged=converged,
        iterations=int(st["it"]),
        stopped=stopped,
        restarted_from_checkpoint=resumed and method in ("cobyla", "lbfgsb"),
    )
    if control:
        control.iteration(st["it"], float(st["history"][-1]) if st["history"] else result.value, np.asarray(st["x"]), result.value, snapshot, final=True)
    return result


def _spsa(f: Objective, step: Callable[[np.ndarray, float], None], st: dict[str, Any], seed: int | None, maxiter: int, tol: float) -> bool:
    """Simultaneous perturbation stochastic approximation (standard gains); exact resume."""
    rng = np.random.default_rng(seed)
    if "rng" in st["extra"]:
        rng.bit_generator.state = st["extra"]["rng"]
    a, c, alpha, gamma, big_a = 0.2, 0.1, 0.602, 0.101, maxiter * 0.1
    x = np.asarray(st["x"], dtype=float)
    while True:
        k = st["it"]
        ak = a / (k + 1 + big_a) ** alpha
        ck = c / (k + 1) ** gamma
        delta = rng.choice([-1.0, 1.0], size=x.shape)
        plus, minus = f(x + ck * delta), f(x - ck * delta)
        x = x - ak * (plus - minus) / (2 * ck) * delta
        st["extra"]["rng"] = rng.bit_generator.state
        # The two probes straddle x: their mean is this iteration's cost estimate
        # (the history shows it; the result is an exact evaluation at the end).
        step(x, (plus + minus) / 2)


def _adam(f: Objective, step: Callable[[np.ndarray, float], None], st: dict[str, Any], rule: str, tol: float, lr: float) -> bool:
    """Adam on the exact (or parameter-shift) gradient; exact resume."""
    b1, b2, eps = 0.9, 0.999, 1e-8
    x = np.asarray(st["x"], dtype=float)
    m = np.asarray(st["extra"].get("m", np.zeros_like(x)), dtype=float)
    v = np.asarray(st["extra"].get("v", np.zeros_like(x)), dtype=float)
    while True:
        g = gradient(f, x, rule)
        if float(np.linalg.norm(g)) < tol:
            return True
        t = st["it"] + 1
        m = b1 * m + (1 - b1) * g
        v = b2 * v + (1 - b2) * g * g
        x = x - lr * (m / (1 - b1**t)) / (np.sqrt(v / (1 - b2**t)) + eps)
        st["extra"]["m"], st["extra"]["v"] = m.tolist(), v.tolist()
        step(x, f(x))
