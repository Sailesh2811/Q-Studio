"""The error-control capability matrix (PLAN §7.1, §15 C4 and Q10) as data.

One :class:`Capability` per (technique, backend class). The matrix is a **static** table: it is not
chosen or ranked from calibration data (that automation is a legal-review item, ledger §4, and is
not implemented). Evidence ids refer to ``docs/middleware/EVIDENCE_LEDGER.md``.

The IBM provider-native option paths are for ``qiskit-ibm-runtime`` 0.50.0 and are checked against
the installed option classes by :func:`verify_provider_option_paths` (a contract test runs it).
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Literal

#: PLAN §15, C4: shown wherever the simulator cannot demonstrate a benefit. No number is shown with it.
BENEFIT_NOT_MEASURED = "benefit not measured in Studio; supported by published literature"

Status = Literal["supported_ours", "supported_provider", "unsupported", "out_of_scope", "needs_legal_review"]
BackendClass = Literal["simulator_ideal", "simulator_noisy", "ibm_hardware"]
STATUSES: tuple[Status, ...] = ("supported_ours", "supported_provider", "unsupported", "out_of_scope", "needs_legal_review")
BACKEND_CLASSES: tuple[BackendClass, ...] = ("simulator_ideal", "simulator_noisy", "ibm_hardware")

#: Estimator (``EstimatorOptions``) option paths used by Studio, runtime 0.50.0 (ledger §2 row 9).
IBM_ESTIMATOR_OPTIONS: dict[str, tuple[str, ...]] = {
    "readout_mitigation_expectations": ("resilience.measure_mitigation",),
    "zne": (
        "resilience.zne_mitigation",
        "resilience.zne.amplifier",
        "resilience.zne.noise_factors",
        "resilience.zne.extrapolator",
    ),
    "dynamical_decoupling": (
        "dynamical_decoupling.enable",
        "dynamical_decoupling.sequence_type",
        "dynamical_decoupling.extra_slack_distribution",
        "dynamical_decoupling.scheduling_method",
        "dynamical_decoupling.skip_reset_qubits",
    ),
    "pauli_twirling": (
        "twirling.enable_gates",
        "twirling.enable_measure",
        "twirling.num_randomizations",
        "twirling.shots_per_randomization",
        "twirling.strategy",
    ),
}
#: Sampler (``SamplerOptions``): DD and twirling only; **SamplerV2 has no resilience options**.
IBM_SAMPLER_OPTIONS: dict[str, tuple[str, ...]] = {
    "dynamical_decoupling": IBM_ESTIMATOR_OPTIONS["dynamical_decoupling"],
    "pauli_twirling": IBM_ESTIMATOR_OPTIONS["pauli_twirling"],
}
SAMPLER_ABSENT_OPTIONS: tuple[str, ...] = ("resilience", "resilience_level")


@dataclass(frozen=True)
class Capability:
    technique: str
    backend_class: BackendClass
    status: Status
    reason: str
    evidence: tuple[str, ...]
    default_on: bool
    benefit_label: str | None = None
    provider_options: tuple[str, ...] = ()
    implemented_in: str | None = None  # Studio module, when ours
    release_excluded: bool = False


@dataclass(frozen=True)
class Technique:
    id: str
    title: str


TECHNIQUES: tuple[Technique, ...] = (
    Technique("error_aware_layout", "Error-aware layout"),
    Technique("dynamical_decoupling", "Dynamical decoupling"),
    Technique("readout_mitigation_distributions", "Readout mitigation: distributions"),
    Technique("readout_mitigation_expectations", "Readout mitigation: expectation values"),
    Technique("pauli_twirling", "Pauli twirling"),
    Technique("zne", "Zero-noise extrapolation"),
    Technique("pulse_level_control", "Pulse-level control"),
    Technique("automated_recipe_selection", "Automated per-backend recipe selection or ranking"),
    Technique("context_aware_dd", "Context-aware DD sequence selection"),
    Technique("constant_cost_readout_mitigation", "Constant-cost calibration readout mitigation"),
)

_NA_IDEAL = "not applicable: the ideal simulator has no noise to suppress or mitigate"
_LEGAL = "needs legal review before it can be enabled (ledger §4; PLAN §15, Q10); not implemented"


def _est(t: str) -> tuple[str, ...]:
    return tuple(f"EstimatorOptions.{p}" for p in IBM_ESTIMATOR_OPTIONS[t])


def _both(t: str) -> tuple[str, ...]:
    return _est(t) + tuple(f"SamplerOptions.{p}" for p in IBM_SAMPLER_OPTIONS[t])


def _build() -> tuple[Capability, ...]:
    C = Capability
    rows: list[Capability] = [
        # error-aware layout
        C("error_aware_layout", "simulator_ideal", "unsupported", _NA_IDEAL, ("ledger §2 row 3",), False),
        C("error_aware_layout", "simulator_noisy", "supported_ours",
          "our cost (Σ readout error on measured qubits + Σ 2q error on mapped edges + routing SWAPs × 2q error), "
          "compared across SABRE and VF2PostLayout candidates", ("ledger §2 row 3",), True,
          implemented_in="qstudio_middleware.control.layout"),
        C("error_aware_layout", "ibm_hardware", "supported_ours",
          "same cost on the backend's Target, transpiled before submit", ("ledger §2 row 3", "ledger §2 row 10"), True,
          implemented_in="qstudio_middleware.control.layout"),
        # DD
        C("dynamical_decoupling", "simulator_ideal", "unsupported", _NA_IDEAL, ("ledger §2 row 2",), False,
          BENEFIT_NOT_MEASURED),
        C("dynamical_decoupling", "simulator_noisy", "unsupported",
          "no benefit is modelled: the noise model lacks coherent and ZZ idle noise (ledger §2 row 11); "
          "correctness of our pass is still tested", ("ledger §2 row 2", "ledger §2 row 2a", "ledger §2 row 11"), False,
          BENEFIT_NOT_MEASURED, implemented_in="qstudio_middleware.control.dd"),
        C("dynamical_decoupling", "ibm_hardware", "supported_provider",
          "provider-native options.dynamical_decoupling; our PadDynamicalDecoupling pass as a cross-check when "
          "durations exist; on by default only when timing data exist", ("ledger §2 row 2", "ledger §2 row 2a", "ledger §2 row 9"),
          True, BENEFIT_NOT_MEASURED, _both("dynamical_decoupling"), "qstudio_middleware.control.dd"),
        # readout, distributions
        C("readout_mitigation_distributions", "simulator_ideal", "unsupported", _NA_IDEAL, ("ledger §2 row 5",), False),
        C("readout_mitigation_distributions", "simulator_noisy", "supported_ours",
          "tensored per-qubit calibration; constrained least squares, full space ≤ 12 qubits, M3-style subspace above",
          ("ledger §2 row 5",), True, implemented_in="qstudio_middleware.control.readout"),
        C("readout_mitigation_distributions", "ibm_hardware", "supported_ours",
          "ours: SamplerV2 has no resilience options; calibration shots are metered", ("ledger §2 row 5", "ledger §2 row 9"),
          True, implemented_in="qstudio_middleware.control.readout"),
        # readout, expectation values
        C("readout_mitigation_expectations", "simulator_ideal", "unsupported", _NA_IDEAL, ("ledger §2 row 6",), False),
        C("readout_mitigation_expectations", "simulator_noisy", "supported_ours",
          "mitigated ⟨Z…Z⟩ from our mitigated distribution, with bootstrap uncertainty", ("ledger §2 row 5",), True,
          implemented_in="qstudio_middleware.control.readout"),
        C("readout_mitigation_expectations", "ibm_hardware", "supported_provider",
          "provider TREX via Estimator resilience.measure_mitigation", ("ledger §2 row 6", "ledger §2 row 9"), True,
          provider_options=_est("readout_mitigation_expectations")),
        # twirling
        C("pauli_twirling", "simulator_ideal", "unsupported", _NA_IDEAL, ("ledger §2 row 8",), False, BENEFIT_NOT_MEASURED),
        C("pauli_twirling", "simulator_noisy", "supported_ours",
          "seeded pauli_twirl_2q_gates; optional, off by default; the depolarizing noise model shows no gain",
          ("ledger §2 row 8", "ledger §2 row 11"), False, BENEFIT_NOT_MEASURED,
          implemented_in="qstudio_middleware.control.twirling"),
        C("pauli_twirling", "ibm_hardware", "supported_provider", "provider options.twirling; optional, off by default",
          ("ledger §2 row 8", "ledger §2 row 9"), False, BENEFIT_NOT_MEASURED, _both("pauli_twirling")),
        # ZNE
        C("zne", "simulator_ideal", "unsupported", _NA_IDEAL, ("ledger §2 row 7",), False),
        C("zne", "simulator_noisy", "supported_ours",
          "our global/local gate folding with linear, Richardson or exponential extrapolation; optional, off by default; "
          "measured on the simulator (docs/middleware/ERROR_CONTROL.md)", ("ledger §2 row 7",), False,
          implemented_in="qstudio_middleware.control.zne"),
        C("zne", "ibm_hardware", "supported_provider", "provider Estimator resilience.zne; optional, off by default",
          ("ledger §2 row 7", "ledger §2 row 9"), False, provider_options=_est("zne")),
    ]
    for bc in BACKEND_CLASSES:
        rows.append(C("pulse_level_control", bc, "out_of_scope",
                      "no pulse access on cloud providers; Qiskit Pulse is removed in Qiskit 2.x", ("ledger §2 row 1a", "ledger §3"), False))
    for t in ("automated_recipe_selection", "context_aware_dd", "constant_cost_readout_mitigation"):
        for bc in BACKEND_CLASSES:
            ev = ("ledger §4",) + (("ledger §2 row 2b",) if t == "context_aware_dd" else ())
            rows.append(C(t, bc, "needs_legal_review", _LEGAL, ev, False,
                          BENEFIT_NOT_MEASURED if t == "context_aware_dd" else None, release_excluded=True))
    return tuple(rows)


CAPABILITY_MATRIX: tuple[Capability, ...] = _build()


def get_capability(technique: str, backend_class: str) -> Capability:
    for c in CAPABILITY_MATRIX:
        if c.technique == technique and c.backend_class == backend_class:
            return c
    raise KeyError(f"no capability for {technique!r} on {backend_class!r}")


def defaults_for(backend_class: str) -> tuple[str, ...]:
    """Techniques on by default for a backend class (a static table, not a calibration-based choice)."""
    return tuple(c.technique for c in CAPABILITY_MATRIX if c.backend_class == backend_class and c.default_on)


def release_excluded() -> tuple[str, ...]:
    return tuple(dict.fromkeys(c.technique for c in CAPABILITY_MATRIX if c.release_excluded))


def verify_provider_option_paths() -> dict[str, bool]:
    """Resolve every provider option path on fresh ``EstimatorOptions()``/``SamplerOptions()`` instances.

    Returns ``{"EstimatorOptions.resilience.measure_mitigation": True, …}``, plus
    ``"SamplerOptions.<absent> (absent)"`` entries that are True when the Sampler lacks that option."""
    from qiskit_ibm_runtime.options import EstimatorOptions, SamplerOptions

    out: dict[str, bool] = {}
    for cls, table in ((EstimatorOptions, IBM_ESTIMATOR_OPTIONS), (SamplerOptions, IBM_SAMPLER_OPTIONS)):
        for paths in table.values():
            for path in paths:
                obj: object = cls()
                ok = True
                for part in path.split("."):
                    if not hasattr(obj, part):
                        ok = False
                        break
                    obj = getattr(obj, part)
                out[f"{cls.__name__}.{path}"] = ok
    s = SamplerOptions()
    for name in SAMPLER_ABSENT_OPTIONS:
        out[f"SamplerOptions.{name} (absent)"] = not hasattr(s, name)
    return out


def matrix_markdown() -> str:
    """The matrix as a Markdown table (one row per technique, one column per backend class)."""
    short = {"supported_ours": "ours", "supported_provider": "provider", "unsupported": "unsupported",
             "out_of_scope": "out of scope", "needs_legal_review": "needs legal review"}
    lines = [
        "| Technique | Simulator (ideal) | Simulator (noisy) | IBM hardware | Default on | Benefit label | Release |",
        "|---|---|---|---|---|---|---|",
    ]
    for t in TECHNIQUES:
        cells = [get_capability(t.id, bc) for bc in BACKEND_CLASSES]
        default = ", ".join(bc.replace("_", " ") for bc, c in zip(BACKEND_CLASSES, cells, strict=True) if c.default_on) or "off"
        label = next((c.benefit_label for c in cells if c.benefit_label), None) or ""
        if any(c.release_excluded for c in cells):
            rel = "excluded"
        elif all(c.status == "out_of_scope" for c in cells):
            rel = "n/a"
        else:
            rel = "included"
        lines.append(f"| {t.title} | " + " | ".join(short[c.status] for c in cells) + f" | {default} | {label} | {rel} |")
    return "\n".join(lines)
