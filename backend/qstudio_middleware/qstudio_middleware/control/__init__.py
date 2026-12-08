"""Error-aware compile and error control, circuit level (Phase 2.3 M6; docs/middleware/ERROR_CONTROL.md).

A pure library: readout mitigation, zero-noise extrapolation, Pauli twirling, dynamical decoupling,
the error-aware layout cost, and the capability matrix. ZNE and twirling are off by default.
"""

from __future__ import annotations

from .capability import (
    BACKEND_CLASSES,
    BENEFIT_NOT_MEASURED,
    CAPABILITY_MATRIX,
    TECHNIQUES,
    Capability,
    defaults_for,
    get_capability,
    matrix_markdown,
    release_excluded,
    verify_provider_option_paths,
)
from .dd import UNSUPPORTED_NO_TIMING, DDResult, apply_dd, build_dd_pass_manager
from .layout import LayoutChoice, LayoutCost, choose_layout, layout_cost
from .readout import (
    CorrelationReport,
    ExpectationResult,
    MitigationResult,
    QubitConfusion,
    ReadoutCalibration,
    ReadoutMitigationError,
    calibration_from_all_states,
    calibration_from_prep_counts,
    detect_correlated_readout,
    joint_preparations,
    mitigate_counts,
    mitigated_expectation,
)
from .twirling import TwirlConfig, TwirlResult, maybe_twirl, twirl
from .zne import ZNEConfig, ZNEError, ZNEResult, extrapolate, fold, fold_global, fold_local, maybe_zne, zne_estimate

__all__ = [
    "BACKEND_CLASSES",
    "BENEFIT_NOT_MEASURED",
    "CAPABILITY_MATRIX",
    "TECHNIQUES",
    "UNSUPPORTED_NO_TIMING",
    "Capability",
    "CorrelationReport",
    "DDResult",
    "ExpectationResult",
    "LayoutChoice",
    "LayoutCost",
    "MitigationResult",
    "QubitConfusion",
    "ReadoutCalibration",
    "ReadoutMitigationError",
    "TwirlConfig",
    "TwirlResult",
    "ZNEConfig",
    "ZNEError",
    "ZNEResult",
    "apply_dd",
    "build_dd_pass_manager",
    "calibration_from_all_states",
    "calibration_from_prep_counts",
    "choose_layout",
    "defaults_for",
    "detect_correlated_readout",
    "extrapolate",
    "fold",
    "fold_global",
    "fold_local",
    "get_capability",
    "joint_preparations",
    "layout_cost",
    "matrix_markdown",
    "maybe_twirl",
    "maybe_zne",
    "mitigate_counts",
    "mitigated_expectation",
    "release_excluded",
    "twirl",
    "verify_provider_option_paths",
    "zne_estimate",
]
