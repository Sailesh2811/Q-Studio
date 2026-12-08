"""Sign-up rules: whether new accounts may be created, and the consent they must record (Phase 2.5, answer Q11).

New accounts are created on the first sign-in of a confirmed identity (``auth.py``). When ``TERMS_URL`` and
``PRIVACY_URL`` are set, that identity must carry the person's consent in its Supabase user metadata::

    user_metadata.terms_accepted = {"terms_url": TERMS_URL, "privacy_url": PRIVACY_URL, "at": "<ISO time>"}

The sign-up form writes it with the account; a social sign-up writes it from the consent screen after the
provider returns. The URLs must match the current ones, so consent always refers to the documents in force.
Production refuses to start with sign-up on unless both URLs are set (``settings.validate``), so a launch
cannot happen without them. Existing accounts are not asked again.
"""

from __future__ import annotations

import qstudio_config
from collections.abc import Iterator, Mapping
from typing import Any

#: Social sign-in providers the sign-in screen knows (each must also be enabled in the Supabase project).
SOCIAL_PROVIDERS = frozenset({"google", "github", "gitlab", "azure", "apple", "bitbucket"})


def _env(env: Mapping[str, str] | None, name: str) -> str:
    return ((env if env is not None else qstudio_config.environ).get(name) or "").strip()


def signup_enabled(env: Mapping[str, str] | None = None) -> bool:
    return _env(env, "QSTUDIO_SIGNUP_ENABLED").lower() not in ("off", "false", "0", "no")


def documents(env: Mapping[str, str] | None = None) -> tuple[str, str] | None:
    """(terms URL, privacy URL) when both are configured, else None (no consent is asked)."""
    terms, privacy = _env(env, "TERMS_URL"), _env(env, "PRIVACY_URL")
    return (terms, privacy) if terms and privacy else None


def consent_given(claims: Mapping[str, Any], env: Mapping[str, str] | None = None) -> bool:
    """True when no documents are configured, or the token's user metadata accepted the current ones."""
    docs = documents(env)
    if docs is None:
        return True
    meta = claims.get("user_metadata")
    accepted = meta.get("terms_accepted") if isinstance(meta, dict) else None
    if not isinstance(accepted, dict):
        return False
    return accepted.get("terms_url") == docs[0] and accepted.get("privacy_url") == docs[1] and bool(accepted.get("at"))


def signup_problems(env: Mapping[str, str]) -> Iterator[tuple[str, str, str]]:
    """Production rules for sign-up: (setting, problem, fix)."""
    from .settings import _url_problem

    for name in ("TERMS_URL", "PRIVACY_URL"):
        value = _env(env, name)
        if value and (msg := _url_problem(value, https=True)):
            yield name, msg, f"Set {name} to the published page's https URL."
    if signup_enabled(env) and documents(env) is None:
        yield (
            "QSTUDIO_SIGNUP_ENABLED",
            "is on, but TERMS_URL and PRIVACY_URL are not both set",
            "Publish the Terms of Service and Privacy Policy and set both URLs, or set QSTUDIO_SIGNUP_ENABLED=off.",
        )


def public_config(env: Mapping[str, str] | None = None) -> dict[str, Any]:
    """What the sign-in screen needs: whether sign-up is open and the documents to accept."""
    docs = documents(env)
    return {
        "signup_enabled": signup_enabled(env),
        "terms_url": docs[0] if docs else None,
        "privacy_url": docs[1] if docs else None,
    }
