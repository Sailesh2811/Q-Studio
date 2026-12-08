"""Phase 2.5 "Close": what this release does not offer in production, and the one answer for it.

Owner rule S3: a Closed feature is off by default in production, absent from navigation, settings, docs and CLI
help, and its API answers a typed 404 ``{"code": "not_in_this_release", "message", "hint"}``. **The code stays**:
a laptop (``QSTUDIO_ENV`` development) and a staging server keep everything they had.

What is closed, and where (docs/release/FEATURE_DISPOSITION.md):

* instances (Phase 1.5 deployments): ``QSTUDIO_INSTANCES`` (``instances_enabled``), off unless set in production;
* the code-import sandbox, Kubernetes drivers, the native Build Factory, alarm email (SMTP), ClamAV scanning:
  refused at start-up in production (``settings.py``), and answered here where they have a route;
* Amazon Braket (a stub): never listed (``qstudio_exec.base.CLOSED_BACKENDS``);
* experimental multiphysics templates: not listed in production (``listed_template``).
"""

from __future__ import annotations

import qstudio_config
from collections.abc import Mapping
from typing import Any

from fastapi import HTTPException

CODE = "not_in_this_release"


def production(env: Mapping[str, str] | None = None) -> bool:
    e = qstudio_config.environ if env is None else env
    return (e.get("QSTUDIO_ENV") or "").strip().lower() == "production"


def detail(what: str, hint: str) -> dict[str, str]:
    """The typed body of a closed feature's answer."""
    return {"code": CODE, "message": f"{what} is not in this release.", "hint": hint}


def not_in_this_release(what: str, hint: str) -> HTTPException:
    return HTTPException(404, detail(what, hint))


# -- instances ---------------------------------------------------------------------------------------------------

INSTANCES_HINT = (
    "Instances open on this server only after `verify-deploy` passes on staging with the railway driver; "
    "an operator then sets QSTUDIO_INSTANCES=on (docs/release/FEATURE_FLAGS.md)."
)


def instances_enabled(env: Mapping[str, str] | None = None) -> bool:
    """Whether deployed instances (Phase 1.5) are offered: always on a laptop or staging; in production only with
    ``QSTUDIO_INSTANCES=on`` (closed by default until the railway driver is verified on staging)."""
    e = qstudio_config.environ if env is None else env
    value = (e.get("QSTUDIO_INSTANCES") or "").strip().lower()
    if production(e):
        return value in ("1", "on", "true", "yes")
    return value not in ("0", "off", "false", "no")


def require_instances() -> None:
    """A FastAPI dependency: 404 ``not_in_this_release`` while instances are closed."""
    if not instances_enabled():
        raise not_in_this_release("Deploying workflows as instances", INSTANCES_HINT)


# -- templates ---------------------------------------------------------------------------------------------------


def listed_template(doc: Mapping[str, Any], env: Mapping[str, str] | None = None) -> bool:
    """A workflow template shown in listings: in production, not one marked ``experimental`` (never Verified)."""
    return not (production(env) and doc.get("experimental"))
