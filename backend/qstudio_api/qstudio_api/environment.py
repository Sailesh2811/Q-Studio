"""Which environment this deployment is: ``QSTUDIO_ENV`` = development (default), staging or production.

Production refuses development-only actions (demo data: ``qstudio seed-dev``)
and the UI shows no environment chip there.
"""

from __future__ import annotations

import qstudio_config

ENVIRONMENTS = ("development", "staging", "production")


class EnvironmentConfigError(RuntimeError):
    pass


def current() -> str:
    value = qstudio_config.environ.get("QSTUDIO_ENV", "development").strip().lower() or "development"
    if value not in ENVIRONMENTS:
        raise EnvironmentConfigError(f"QSTUDIO_ENV must be one of {', '.join(ENVIRONMENTS)} (got {value!r})")
    return value


def is_production() -> bool:
    return current() == "production"
