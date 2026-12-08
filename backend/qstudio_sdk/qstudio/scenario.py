"""Multiphysics scenarios in Python: the scenario builder's blocks, drawn in code (Phase 2.0 M6).

    from qstudio import Scenario

    s = Scenario("flow", nx=96, ny=34, length=(0.15, "m"))
    s.wall(0, 0, 95, 0).wall(0, 33, 95, 33)                 # rectangles, corners inclusive
    s.inlet(0, 1, 0, 32, velocity=(0.01, "m/s"), direction="+x", profile="parabolic")
    s.outlet(95, 1, 95, 32)
    s.wall(24, 13, 31, 20)                                   # an obstacle
    s.set(Re=20, reference_length=(0.05, "m"), max_steps=20000)
    report = s.validate()                                    # guards: refuse/warn with reason and fix
    print(s.text())                                          # the block map, top row first
    g = s.graph("Channel")                                   # a Graph with one lbm_flow node
    result = s.run()                                         # run it here (validated first)

The scenario is a ``record`` (no IR change): ``record()`` is what an ``lbm_*`` node takes as its
``scenario`` parameter, with the geometry as a **block map** (rows of characters, a legend per
block; ``qstudio_physics.scenario_map``), so a ``.qgraph.yaml`` diff shows the cells that changed.
Quantities are ``(value, unit)`` pairs or ``{"value": …, "unit": …}``; units are checked with pint
by ``validate()``.

**3D (Phase 2.1):** ``Scenario("flow", nx, ny, nz=24, ...)``. Every drawing method takes ``z=(k0, k1)`` (default: all
layers), the footprint extruded over those layers; ``box()`` walls the four sides over the inner layers and
``close_depth()`` adds the front and back walls. A block stacked in z over a drawn cell is kept as a plain block
beside the map (``scenario_map``), so ``record()`` and ``from_record`` round-trip. In Jupyter a scenario shows itself as a picture with its validation, and a run's
result as its metrics and the final field.
"""

from __future__ import annotations

import copy
import html
from typing import Any

from qstudio_physics.builder import NODE_OF, estimate_run, template, validate_scenario
from qstudio_physics.limits import Limits, load_limits
from qstudio_physics.scenario import BLOCK_TYPES, MODULES
from qstudio_physics.scenario_map import FALLBACK, FLUID, PREFERRED, expand, to_map

#: Colours of the picture (``_repr_html_``) per block type; fluid is the background.
COLOURS = {"solid": "#3b3b3b", "inlet": "#2f7fd1", "outlet": "#7aa6d6", "moving_wall": "#7b5cc4", "heater": "#d1462f", "cooler": "#2fb3c4", "emitter": "#3a9b4f"}


def _quantity(q: Any, name: str) -> dict[str, Any]:
    if isinstance(q, dict) and set(q) == {"value", "unit"}:
        return dict(q)
    if isinstance(q, (tuple, list)) and len(q) == 2 and isinstance(q[1], str):
        return {"value": q[0], "unit": q[1]}
    raise TypeError(f"{name}: give a quantity as (value, unit), e.g. (0.01, 'm/s')")


def _param(name: str, value: Any) -> Any:
    """Dimensionless parameters stay numbers; (value, unit) pairs become quantities."""
    if isinstance(value, (tuple, list)) and len(value) == 2 and isinstance(value[1], str):
        return {"value": value[0], "unit": value[1]}
    return value


class Validation(dict[str, Any]):
    """``validate_scenario``'s report: ``valid``, ``errors``, ``warnings``, ``guards``, ``mapping``, ``fields``."""

    @property
    def valid(self) -> bool:
        return bool(self.get("valid"))

    @property
    def errors(self) -> list[dict[str, Any]]:
        return list(self.get("errors") or [])

    @property
    def warnings(self) -> list[dict[str, Any]]:
        return list(self.get("warnings") or [])

    def __str__(self) -> str:
        if self.valid and not self.warnings:
            return "valid: every guard passed"
        lines = ["valid" if self.valid else "refused"]
        for kind, rows in (("error", self.errors), ("warning", self.warnings)):
            for e in rows:
                lines.append(f"  {kind}: {e.get('path')}: {e.get('message')}" + (f" Fix: {e['fix']}" if e.get("fix") else ""))
        return "\n".join(lines)

    def _repr_html_(self) -> str:
        return _validation_html(self)


class Scenario:
    """A 2D scenario on an ``nx`` × ``ny`` grid, or 3D with ``nz`` layers (see the module docstring)."""

    def __init__(self, module: str = "flow", nx: int = 64, ny: int = 32, length: Any = (0.1, "m"), *, periodic: dict[str, bool] | None = None, nz: int = 1) -> None:
        if module not in MODULES:
            raise ValueError(f"unknown module {module!r}; use one of {', '.join(MODULES)}")
        self.module = module
        self.nx, self.ny, self.nz = int(nx), int(ny), int(nz)
        #: 3D blocks stacked in z over mapped cells (``rect`` + ``z``), kept beside the map.
        self._extra: list[dict[str, Any]] = []
        self.length = _quantity(length, "length")
        self.periodic = dict(periodic or {})
        self.parameters: dict[str, Any] = {}
        #: ``grid[j][i]``: the legend key of cell (i, j), or "." for fluid.
        self._grid = [[FLUID] * self.nx for _ in range(self.ny)]
        self._legend: dict[str, dict[str, Any]] = {}

    # -- loading -----------------------------------------------------------------------------------
    @classmethod
    def from_record(cls, record: dict[str, Any]) -> Scenario:
        """A scenario from a record (map or blocks), e.g. an ``lbm_*`` node's ``scenario`` parameter."""
        mapped = to_map(copy.deepcopy(record))
        grid = mapped["grid"]
        s = cls(mapped.get("module", "flow"), grid["nx"], grid["ny"], grid["length"], periodic=mapped.get("periodic"), nz=int(grid.get("nz", 1)))
        s.parameters = dict(mapped.get("parameters") or {})
        s._extra = copy.deepcopy(list(mapped.get("blocks") or []))
        s._legend = dict(mapped["map"]["legend"])
        for r, row in enumerate(mapped["map"]["rows"]):
            s._grid[s.ny - 1 - r] = list(row)
        return s

    @classmethod
    def template(cls, name: str) -> Scenario:
        """A starting point: channel, obstacle, lid_cavity, heated_cavity, floor_heater, mixing_channel."""
        return cls.from_record(template(name)["scenario"])

    # -- drawing -----------------------------------------------------------------------------------
    def _key(self, spec: dict[str, Any]) -> str:
        if spec == {"type": "solid"}:
            for k, v in self._legend.items():
                if v == spec:
                    return k
        used = {ch for row in self._grid for ch in row} | set(self._legend)
        for ch in PREFERRED.get(spec["type"], "") + FALLBACK:
            if ch not in used:
                self._legend[ch] = spec
                return ch
        raise ValueError("too many distinct blocks")

    def _paint(self, i0: int, j0: int, i1: int | None, j1: int | None, ch: str) -> Scenario:
        i1 = i0 if i1 is None else i1
        j1 = j0 if j1 is None else j1
        if not (0 <= i0 <= i1 < self.nx and 0 <= j0 <= j1 < self.ny):
            raise ValueError(f"rectangle ({i0}, {j0})–({i1}, {j1}) is not inside the {self.nx} x {self.ny} grid (corners inclusive, i0 <= i1, j0 <= j1)")
        for j in range(j0, j1 + 1):
            for i in range(i0, i1 + 1):
                self._grid[j][i] = ch
        self._prune()
        return self

    def _prune(self) -> None:
        used = {ch for row in self._grid for ch in row}
        self._legend = {k: v for k, v in self._legend.items() if k in used}

    def _block(self, btype: str, rect: tuple[int, int, int | None, int | None], z: tuple[int, int] | None = None, **props: Any) -> Scenario:
        if btype not in BLOCK_TYPES[self.module]:
            raise ValueError(f"a {btype} block is not available in module {self.module!r}; use one of {', '.join(BLOCK_TYPES[self.module])}")
        spec = {"type": btype, **{k: v for k, v in props.items() if v is not None}}
        if z is not None:
            if self.nz == 1:
                raise ValueError("z applies to 3D scenarios (nz > 1)")
            spec["z"] = [int(z[0]), int(z[1])]
        if self.nz > 1:
            i0, j0, i1, j1 = rect
            i1 = i0 if i1 is None else i1
            j1 = j0 if j1 is None else j1
            zr = spec.get("z") or [0, self.nz - 1]
            taken = {self._grid[j][i] for j in range(max(0, j0), min(self.ny, j1 + 1)) for i in range(max(0, i0), min(self.nx, i1 + 1))} - {FLUID}
            ranges = [self._legend[k].get("z") or [0, self.nz - 1] for k in taken if k in self._legend]
            if ranges and all(r[1] < zr[0] or zr[1] < r[0] for r in ranges):
                self._extra.append({**spec, "rect": [i0, j0, i1, j1]})  # stacked in z over drawn cells (disjoint layers)
                return self
        ch = self._key(spec)
        return self._paint(*rect, ch)

    def wall(self, i0: int, j0: int, i1: int | None = None, j1: int | None = None, *, z: tuple[int, int] | None = None) -> Scenario:
        """Solid cells (no-slip walls, adiabatic): a rectangle, corners inclusive (one cell without i1, j1); 3D: over
        the layers ``z`` (default all)."""
        return self._block("solid", (i0, j0, i1, j1), z)

    solid = wall

    def box(self) -> Scenario:
        """Walls on all four edges (3D: over the inner layers, plus ``close_depth()``)."""
        z = (1, self.nz - 2) if self.nz > 1 else None
        self.wall(0, 0, self.nx - 1, 0, z=z).wall(0, self.ny - 1, self.nx - 1, self.ny - 1, z=z).wall(0, 1, 0, self.ny - 2, z=z).wall(self.nx - 1, 1, self.nx - 1, self.ny - 2, z=z)
        return self.close_depth() if self.nz > 1 else self

    def close_depth(self) -> Scenario:
        """3D: solid front and back walls (layers 0 and nz − 1, the whole face)."""
        if self.nz == 1:
            raise ValueError("close_depth applies to 3D scenarios (nz > 1)")
        for k in (0, self.nz - 1):
            self._extra.append({"type": "solid", "rect": [0, 0, self.nx - 1, self.ny - 1], "z": [k, k]})
        return self

    def inlet(self, i0: int, j0: int, i1: int | None = None, j1: int | None = None, *, velocity: Any, direction: str, profile: str = "uniform", concentration: Any = None, profile_span: list[int] | None = None) -> Scenario:
        """A velocity inlet on one domain edge; ``direction`` is the inward normal (``+x`` on the left edge)."""
        return self._block("inlet", (i0, j0, i1, j1), velocity=_quantity(velocity, "velocity"), direction=direction, profile=profile, concentration=None if concentration is None else _quantity(concentration, "concentration"), profile_span=profile_span)

    def outlet(self, i0: int, j0: int, i1: int | None = None, j1: int | None = None) -> Scenario:
        """A pressure outlet on one domain edge."""
        return self._block("outlet", (i0, j0, i1, j1))

    def moving_wall(self, i0: int, j0: int, i1: int | None = None, j1: int | None = None, *, velocity: Any, direction: str, z: tuple[int, int] | None = None) -> Scenario:
        """A wall on a domain edge sliding along it (a lid); 3D: on one face, over the layers ``z``."""
        return self._block("moving_wall", (i0, j0, i1, j1), z, velocity=_quantity(velocity, "velocity"), direction=direction)

    def heater(self, i0: int, j0: int, i1: int | None = None, j1: int | None = None, *, temperature: Any = None, theta: float | None = None, z: tuple[int, int] | None = None) -> Scenario:
        """A solid at a fixed temperature: physical ``temperature`` or dimensionless ``theta``."""
        return self._block("heater", (i0, j0, i1, j1), z, temperature=None if temperature is None else _quantity(temperature, "temperature"), theta=theta)

    def cooler(self, i0: int, j0: int, i1: int | None = None, j1: int | None = None, *, temperature: Any = None, theta: float | None = None, z: tuple[int, int] | None = None) -> Scenario:
        return self._block("cooler", (i0, j0, i1, j1), z, temperature=None if temperature is None else _quantity(temperature, "temperature"), theta=theta)

    def emitter(self, i0: int, j0: int, i1: int | None = None, j1: int | None = None, *, concentration: Any) -> Scenario:
        """A solid holding the species at a fixed concentration (``species`` module)."""
        return self._block("emitter", (i0, j0, i1, j1), concentration=_quantity(concentration, "concentration"))

    def erase(self, i0: int, j0: int, i1: int | None = None, j1: int | None = None) -> Scenario:
        """Back to fluid."""
        return self._paint(i0, j0, i1, j1, FLUID)

    def set(self, **parameters: Any) -> Scenario:
        """Parameters: dimensionless ones as numbers (``Re=100``), the rest as ``(value, unit)``."""
        for k, v in parameters.items():
            if v is None:
                self.parameters.pop(k, None)
            else:
                self.parameters[k] = _param(k, v)
        return self

    # -- reading -----------------------------------------------------------------------------------
    def record(self) -> dict[str, Any]:
        """The scenario record (map form), as an ``lbm_*`` node's ``scenario`` parameter."""
        self._prune()
        grid: dict[str, Any] = {"nx": self.nx, "ny": self.ny, "length": dict(self.length)}
        if self.nz > 1:
            grid = {"nx": self.nx, "ny": self.ny, "nz": self.nz, "length": dict(self.length)}
        out: dict[str, Any] = {"module": self.module, "grid": grid}
        if self.periodic:
            out["periodic"] = dict(self.periodic)
        out["map"] = {"legend": copy.deepcopy(self._legend), "rows": ["".join(self._grid[j]) for j in range(self.ny - 1, -1, -1)]}
        if self._extra:
            out["blocks"] = copy.deepcopy(self._extra)
        out["parameters"] = copy.deepcopy(self.parameters)
        return out

    def text(self) -> str:
        """The block map as text, top row first, with its legend."""
        rec = self.record()
        legend = "\n".join(f"  {k}: {v}" for k, v in rec["map"]["legend"].items())
        return "\n".join(rec["map"]["rows"]) + ("\n" + legend if legend else "")

    def cell(self, i: int, j: int) -> dict[str, Any] | None:
        """The block at cell (i, j), or None for fluid."""
        ch = self._grid[j][i]
        return None if ch == FLUID else dict(self._legend[ch])

    def blocks(self) -> list[dict[str, Any]]:
        """The scenario's blocks with their cells listed."""
        return [b for _, b in expand(self.record())]

    @property
    def node_type(self) -> str:
        return NODE_OF[self.module]

    # -- checking and running -------------------------------------------------------------------------
    def validate(self, limits: Limits | None = None) -> Validation:
        """Every guard (refuse/warn with reason and fix), the units (pint), the lattice mapping."""
        return Validation(validate_scenario(self.record(), limits=limits or load_limits()))

    def estimate(self, limits: Limits | None = None, battery_rate: float | None = None) -> dict[str, Any]:
        """CPU seconds (an upper bound at max_steps), from a timing run of the solver on this machine."""
        return estimate_run(self.record(), limits=limits or load_limits(), battery_rate=battery_rate)

    def node(self, id: str = "sim") -> Any:  # noqa: A002
        """The ``lbm_*`` node that runs this scenario."""
        from .nodes import by_type

        return by_type(self.node_type)(id=id, scenario=self.record())

    def graph(self, name: str = "Simulation", id: str = "sim") -> Any:  # noqa: A002
        """A graph holding this scenario's node (save it as .qgraph.yaml, run it, open it in the Studio)."""
        from .graph import Graph

        g = Graph(name)
        g.add(self.node(id), id)
        return g

    def run(self, limits: Limits | None = None) -> SimulationResult:
        """Validate, then run here (NumPy). A refused scenario raises with every reason; nothing runs."""
        from qstudio_physics import GuardRefused, run_flow, run_species, run_thermal_flow
        from qstudio_physics.frames import MemoryFieldStore

        limits = limits or load_limits()
        report = self.validate(limits)
        if not report.valid:
            raise ValueError("the scenario is refused:\n" + str(report))
        store = MemoryFieldStore()
        runner = {"flow": run_flow, "thermal_flow": run_thermal_flow, "species": run_species}[self.module]
        try:
            out = runner(self.record(), limits=limits, store=store)
        except GuardRefused as exc:  # the worker's own check (same guards)
            raise ValueError(str(exc)) from exc
        return SimulationResult(out, store, report)

    # -- Jupyter --------------------------------------------------------------------------------------
    def _svg(self, cell: int = 0) -> str:
        cell = cell or max(2, min(12, 480 // max(self.nx, self.ny)))
        w, h = self.nx * cell, self.ny * cell
        parts = [f'<svg xmlns="http://www.w3.org/2000/svg" width="{w}" height="{h}" viewBox="0 0 {w} {h}" role="img" aria-label="Scenario {self.nx} by {self.ny}">', f'<rect width="{w}" height="{h}" fill="#f4f1e8"/>']
        for j in range(self.ny):
            y = (self.ny - 1 - j) * cell
            i = 0
            while i < self.nx:  # one rect per run of equal cells
                ch = self._grid[j][i]
                k = i
                while k < self.nx and self._grid[j][k] == ch:
                    k += 1
                if ch != FLUID:
                    colour = COLOURS.get(str(self._legend.get(ch, {}).get("type")), "#000")
                    parts.append(f'<rect x="{i * cell}" y="{y}" width="{(k - i) * cell}" height="{cell}" fill="{colour}"/>')
                i = k
        parts.append("</svg>")
        return "".join(parts)

    def _repr_html_(self) -> str:
        try:
            report: Validation | None = self.validate()
            why = ""
        except Exception as exc:  # no platform config here: say so instead of guessing
            report, why = None, f"not validated: {html.escape(str(exc))}"
        legend = "".join(f'<li><span style="display:inline-block;width:10px;height:10px;background:{COLOURS.get(str(v.get("type")), "#000")}"></span> <code>{html.escape(k)}</code> {html.escape(str(v))}</li>' for k, v in self._legend.items())
        head = f"<b>Scenario</b> · {html.escape(self.module)} · {self.nx} × {self.ny} · length {html.escape(str(self.length['value']))} {html.escape(self.length['unit'])}"
        body = _validation_html(report) if report is not None else f"<p>{why}</p>"
        return f"<div>{head}<div>{self._svg()}</div><ul style='list-style:none;padding:0'>{legend}</ul>{body}</div>"

    def __repr__(self) -> str:
        if self.nz > 1:
            return f"Scenario({self.module!r}, nx={self.nx}, ny={self.ny}, nz={self.nz}, blocks={len(self._legend) + len(self._extra)}, parameters={self.parameters!r})"
        return f"Scenario({self.module!r}, nx={self.nx}, ny={self.ny}, blocks={len(self._legend)}, parameters={self.parameters!r})"


def _validation_html(report: dict[str, Any]) -> str:
    ok = bool(report.get("valid"))
    rows = []
    for kind, items in (("refused", report.get("errors") or []), ("warning", report.get("warnings") or [])):
        for e in items:
            fix = f" <i>Fix: {html.escape(str(e['fix']))}</i>" if e.get("fix") else ""
            rows.append(f"<li><b>{kind}</b> <code>{html.escape(str(e.get('path')))}</code>: {html.escape(str(e.get('message')))}{fix}</li>")
    status = "valid: every guard passed" if ok and not rows else ("valid" if ok else "refused: it will not run")
    return f"<p><b>{status}</b></p>" + (f"<ul>{''.join(rows)}</ul>" if rows else "")


class SimulationResult:
    """A local run: ``metrics``, ``diagnostics``, ``fields`` (summary), ``field_ref`` and the final fields."""

    def __init__(self, out: dict[str, Any], store: Any, report: Validation) -> None:
        self.outputs = out
        self.metrics: dict[str, Any] = out["metrics"]
        self.diagnostics: dict[str, Any] = out["diagnostics"]
        self.fields: dict[str, Any] = out["fields"]
        self.field_ref: dict[str, Any] | None = out.get("field_ref")
        self.validation = report
        self._store = store

    def final(self) -> dict[str, Any]:
        """The final fields as ``(ny, nx)`` arrays (and ``solid``)."""
        from qstudio_physics.frames import read_final, read_manifest

        if not self.field_ref or not self.field_ref.get("stored"):
            raise ValueError("this run stored no fields")
        return read_final(self._store, read_manifest(self._store, self.field_ref))

    def _repr_html_(self) -> str:
        rows = []
        for k, v in self.metrics.items():
            if isinstance(v, dict) and "value" in v:
                unit = v.get("unit") or "–"
                rows.append(f"<tr><td>{html.escape(k)}</td><td>{v['value']:.6g}</td><td>{html.escape(str(unit))}</td></tr>" if isinstance(v["value"], (int, float)) else "")
        d = self.diagnostics
        conv = "converged" if d.get("converged") else "not converged"
        img = ""
        try:
            img = _field_svg(self.final(), self.field_ref or {})
        except ValueError:
            pass
        return f"<div><b>Simulation result</b> · {d.get('steps')} steps · {conv}<table>{''.join(rows)}</table>{img}</div>"


def _field_svg(final: dict[str, Any], ref: dict[str, Any]) -> str:
    """The final scalar (or ux) field as a small grey picture, light = high, solid cells dark."""
    import numpy as np

    name = next((n for n in ("T", "theta", "c", "ux") if n in final), None)
    if name is None:
        return ""
    v = np.asarray(final[name], dtype=float)
    solid = np.asarray(final["solid"], dtype=bool)
    ny, nx = v.shape
    step = max(1, -(-max(nx, ny) // 96))
    fluid = v[~solid]
    lo, hi = (float(fluid.min()), float(fluid.max())) if fluid.size else (0.0, 1.0)
    span = hi - lo or 1.0
    cell = 4
    parts = [f'<svg xmlns="http://www.w3.org/2000/svg" width="{(nx // step) * cell}" height="{(ny // step) * cell}" role="img" aria-label="final {name} field">']
    for j in range(0, ny - ny % step, step):
        for i in range(0, nx - nx % step, step):
            if solid[j, i]:
                g = 40
            else:
                g = int(60 + 190 * (v[j, i] - lo) / span)
            parts.append(f'<rect x="{(i // step) * cell}" y="{((ny - 1 - j) // step) * cell}" width="{cell}" height="{cell}" fill="rgb({g},{g},{g})"/>')
    parts.append("</svg>")
    unit = (ref.get("units") or {}).get(name)
    return f"<div>final {html.escape(name)} [{html.escape(unit or '–')}]: {lo:.4g} … {hi:.4g}</div>" + "".join(parts)
