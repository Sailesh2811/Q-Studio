"""Typed errors: every refusal names its reason and a fix (PLAN.md §7)."""

from __future__ import annotations

from typing import Any

#: The most cells an error names (the builder highlights them; more would only grow the response).
MAX_ERROR_CELLS = 512


class PhysicsError(ValueError):
    """Base class: a scenario or run the solver will not accept or could not finish."""

    code = "physics_error"

    def to_json(self) -> dict[str, Any]:
        return {"code": self.code, "message": str(self)}


class ScenarioError(PhysicsError):
    """The scenario is malformed: a missing field, a bad unit, a block off the grid."""

    code = "invalid_scenario"

    def __init__(self, path: str, message: str, fix: str | None = None, *, cells: list[tuple[int, int]] | None = None) -> None:
        self.path, self.message, self.fix = path, message, fix
        #: The grid cells ``(i, j)`` the problem is about, when there are some (the builder highlights them).
        self.cells = cells
        super().__init__(f"{path}: {message}" + (f" Fix: {fix}" if fix else ""))

    def to_json(self) -> dict[str, Any]:
        out: dict[str, Any] = {"code": self.code, "path": self.path, "message": self.message, "fix": self.fix}
        if self.cells:
            out["cells"] = [[int(i), int(j)] for i, j in self.cells[:MAX_ERROR_CELLS]]
        return out


class UnitError(ScenarioError):
    """A quantity has the wrong dimension or an unknown unit."""

    code = "unit_error"


class GuardRefused(PhysicsError):
    """One or more refuse-level guards failed; the run does not start."""

    code = "guard_refused"

    def __init__(self, results: list[Any]) -> None:
        self.results = results
        refused = [r for r in results if r.level == "refuse"]
        super().__init__("; ".join(f"{r.name}: {r.reason} Fix: {r.fix}" for r in refused))

    def to_json(self) -> dict[str, Any]:
        return {"code": self.code, "message": str(self), "guards": [r.to_json() for r in self.results]}


class Diverged(PhysicsError):
    """NaN or Inf appeared in ρ or u: the run stopped (PLAN.md §7, "At run time")."""

    code = "diverged"

    def __init__(self, step: int, cell: tuple[int, int, int], field: str, report: dict[str, Any]) -> None:
        self.step, self.cell, self.field, self.report = step, cell, field, report
        #: Outputs worth keeping although the run failed (``{"field_ref": …}``: the frames written before the
        #: stop, PLAN.md §7). The runner records them on the failed stage.
        self.partial_outputs: dict[str, Any] | None = None
        k, j, i = cell
        super().__init__(
            f"diverged: NaN/Inf in {field} at step {step}, cell (i={i}, j={j}, k={k}). "
            "Fix: raise the resolution, lower the lattice velocity or the Reynolds number, or use the regularized collision."
        )

    def to_json(self) -> dict[str, Any]:
        return {"code": self.code, "message": str(self), "step": self.step, "cell": list(self.cell), "field": self.field, "report": self.report}
