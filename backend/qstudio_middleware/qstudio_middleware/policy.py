"""The run policy (docs/middleware/PLAN.md §2.2): defaults, then project settings, then run options.

Every stage has a mode: ``observe`` (record only), ``warn`` (shown, never blocks)
or ``enforce`` (a failure blocks). The merged policy is content-hashed; the
hash is kept with each run, so a run says exactly which policy it ran under.
"""

from __future__ import annotations

import copy
import qstudio_config
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import yaml  # type: ignore[import-untyped]

from .stage import MODES, STAGE_IDS, Mode, content_hash

#: Top-level keys a policy may have. Anything else is a typo, and refused.
KEYS = ("version", "stages", "backend_classes", "recipes", "cost_weights", "thresholds")


class PolicyError(ValueError):
    """The policy (file, project setting or run option) is not valid."""


@dataclass(frozen=True)
class RunPolicy:
    data: dict[str, Any]

    def mode(self, stage_id: str) -> Mode:
        mode = self.data["stages"].get(stage_id, "observe")
        return mode  # type: ignore[no-any-return]

    @property
    def hash(self) -> str:
        return content_hash(self.data)

    def to_json(self) -> dict[str, Any]:
        return copy.deepcopy(self.data)


def config_path() -> Path:
    """``QSTUDIO_MIDDLEWARE_CONFIG``, else the nearest ``config/middleware.yaml``."""
    if qstudio_config.environ.get("QSTUDIO_MIDDLEWARE_CONFIG"):
        return Path(qstudio_config.environ["QSTUDIO_MIDDLEWARE_CONFIG"])
    for base in (Path.cwd(), *Path(__file__).resolve().parents):
        candidate = base / "config" / "middleware.yaml"
        if candidate.exists():
            return candidate
    raise PolicyError("config/middleware.yaml not found; set QSTUDIO_MIDDLEWARE_CONFIG")


def _merge(base: dict[str, Any], over: dict[str, Any]) -> dict[str, Any]:
    out = copy.deepcopy(base)
    for k, v in over.items():
        out[k] = _merge(out[k], v) if isinstance(v, dict) and isinstance(out.get(k), dict) else copy.deepcopy(v)
    return out


def validate(data: dict[str, Any], where: str) -> None:
    if not isinstance(data, dict):
        raise PolicyError(f"{where}: a policy is a mapping")
    unknown = sorted(set(data) - set(KEYS))
    if unknown:
        raise PolicyError(f"{where}: unknown key(s) {', '.join(unknown)}")
    stages = data.get("stages") or {}
    if not isinstance(stages, dict):
        raise PolicyError(f"{where}: stages is a mapping of stage id to mode")
    for sid, mode in stages.items():
        if sid not in STAGE_IDS:
            raise PolicyError(f"{where}: unknown stage {sid!r} (stages are {', '.join(STAGE_IDS)})")
        if mode not in MODES:
            raise PolicyError(f"{where}: stage {sid} has mode {mode!r}; modes are {', '.join(MODES)}")


def load_policy(path: Path | None = None, *, project: dict[str, Any] | None = None, run: dict[str, Any] | None = None) -> RunPolicy:
    """The defaults file, then the project's settings, then the run's options (each validated)."""
    p = path or config_path()
    try:
        base = yaml.safe_load(p.read_text(encoding="utf-8")) or {}
    except (OSError, yaml.YAMLError) as exc:
        raise PolicyError(f"{p}: {exc}") from exc
    validate(base, str(p))
    if base.get("version") != 1:
        raise PolicyError(f"{p}: version must be 1")
    missing = [s for s in STAGE_IDS if s not in (base.get("stages") or {})]
    if missing:
        raise PolicyError(f"{p}: no mode for {', '.join(missing)} (every stage states its mode)")
    data = base
    for layer, where in ((project, "project settings"), (run, "run options")):
        if layer:
            validate(layer, where)
            if "version" in layer and layer["version"] != data["version"]:
                raise PolicyError(f"{where}: version {layer['version']} does not match {data['version']}")
            data = _merge(data, layer)
    return RunPolicy(data)
