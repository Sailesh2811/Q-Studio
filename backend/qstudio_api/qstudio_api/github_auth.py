"""Sign in with GitHub (OAuth web flow), beside the local single-user mode.

Optional: Studio keeps working with no sign-in. When ``QSTUDIO_GITHUB_CLIENT_ID``, ``QSTUDIO_GITHUB_CLIENT_SECRET``
and ``QSTUDIO_GITHUB_REDIRECT_URI`` are all set, the account menu offers "Sign in with GitHub" (like VS Code):

1. ``GET /auth/github/login`` sends the browser to GitHub with a signed ``state`` and sets a nonce cookie.
2. GitHub sends the browser to ``QSTUDIO_GITHUB_REDIRECT_URI`` (``/auth/github/callback``). The state must verify
   AND carry the nonce from the cookie (this stops a login-CSRF: someone else's authorisation code cannot be
   planted in this browser).
3. The server swaps the code for a GitHub access token, reads the profile (id, login, name, verified primary
   email), **discards the access token** (nothing is stored; Studio never calls GitHub on the person's behalf),
   finds or creates the Studio user ``github:<id>`` with a personal org, and issues a Studio session token.
4. The browser is sent back to the app with the session token in the URL *fragment* (never sent to a server,
   so it stays out of access logs and Referer headers).

A session token is an HS256 JWT signed with a per-database secret; it lasts ``SESSION_TTL``. It is stateless,
so signing out drops it in the browser; the token itself stays valid until it expires.
"""

from __future__ import annotations

import hmac
import logging
import qstudio_config
import secrets
import time
from dataclasses import dataclass
from typing import Any
from urllib.parse import urlencode, urlsplit

import httpx
import jwt

from .auth import Accounts

log = logging.getLogger("qstudio.auth")

AUTHORIZE_URL = "https://github.com/login/oauth/authorize"
TOKEN_URL = "https://github.com/login/oauth/access_token"
API_URL = "https://api.github.com"
SCOPE = "read:user user:email"
SESSION_ISS = "qstudio-github"
STATE_ISS = "qstudio-github-state"
SESSION_TTL = 7 * 24 * 3600
STATE_TTL = 600
NONCE_COOKIE = "qs_gh_nonce"
#: The only reasons put in the redirect back to the app (no free text from GitHub or from errors).
ERROR_CODES = ("denied", "state", "exchange", "profile", "not_configured")


class GitHubAuthError(Exception):
    """A sign-in failure; ``code`` is one of ``ERROR_CODES``, ``detail`` is for the server log only."""

    def __init__(self, code: str, detail: str = "") -> None:
        super().__init__(f"{code}: {detail}")
        self.code = code
        self.detail = detail


@dataclass(frozen=True)
class GitHubConfig:
    client_id: str
    client_secret: str
    redirect_uri: str

    @property
    def secure(self) -> bool:
        return urlsplit(self.redirect_uri).scheme == "https"

    @property
    def app_origin(self) -> str:
        """Where the person is sent back to: the origin of the redirect URI (the web edge that serves the app)."""
        parts = urlsplit(self.redirect_uri)
        return f"{parts.scheme}://{parts.netloc}"


def config() -> GitHubConfig | None:
    """The configuration, or ``None`` when GitHub sign-in is not set up (a partial setup is logged and stays off)."""
    env = qstudio_config.environ
    values = [(env.get(k) or "").strip() for k in ("QSTUDIO_GITHUB_CLIENT_ID", "QSTUDIO_GITHUB_CLIENT_SECRET", "QSTUDIO_GITHUB_REDIRECT_URI")]
    if not any(values):
        return None
    if not all(values):
        log.warning("GitHub sign-in is off: QSTUDIO_GITHUB_CLIENT_ID, QSTUDIO_GITHUB_CLIENT_SECRET and QSTUDIO_GITHUB_REDIRECT_URI must all be set")
        return None
    parts = urlsplit(values[2])
    if parts.scheme not in ("http", "https") or not parts.netloc:
        log.warning("GitHub sign-in is off: QSTUDIO_GITHUB_REDIRECT_URI must be an http(s) URL")
        return None
    return GitHubConfig(values[0], values[1], values[2])


def _client() -> httpx.Client:
    """The HTTP client for calls to GitHub (the tests replace this)."""
    return httpx.Client(timeout=10.0, follow_redirects=False)


def _secret(accounts: Accounts) -> str:
    return accounts.store.meta("session_secret") or accounts.store.meta_setdefault("session_secret", secrets.token_urlsafe(48))


def begin(accounts: Accounts, cfg: GitHubConfig) -> tuple[str, str]:
    """``(GitHub URL to send the browser to, nonce for the cookie)``."""
    nonce = secrets.token_urlsafe(24)
    now = int(time.time())
    state = jwt.encode({"nonce": nonce, "iat": now, "exp": now + STATE_TTL, "iss": STATE_ISS}, _secret(accounts), algorithm="HS256")
    query = urlencode({"client_id": cfg.client_id, "redirect_uri": cfg.redirect_uri, "scope": SCOPE, "state": state, "allow_signup": "true"})
    return f"{AUTHORIZE_URL}?{query}", nonce


def check_state(accounts: Accounts, state: str | None, cookie_nonce: str | None) -> None:
    if not state or not cookie_nonce:
        raise GitHubAuthError("state", "missing state or nonce cookie")
    try:
        claims = jwt.decode(state, _secret(accounts), algorithms=["HS256"], issuer=STATE_ISS, options={"require": ["nonce", "exp"]})
    except jwt.PyJWTError as exc:
        raise GitHubAuthError("state", f"bad state: {exc}") from exc
    if not hmac.compare_digest(str(claims["nonce"]), cookie_nonce):
        raise GitHubAuthError("state", "nonce does not match this browser")


def fetch_profile(cfg: GitHubConfig, code: str) -> dict[str, Any]:
    """Swap the code for an access token, read the profile, and forget the token."""
    try:
        with _client() as http:
            tok = http.post(
                TOKEN_URL,
                data={"client_id": cfg.client_id, "client_secret": cfg.client_secret, "code": code, "redirect_uri": cfg.redirect_uri},
                headers={"Accept": "application/json"},
            )
            body = tok.json() if tok.status_code == 200 else {}
            access = body.get("access_token")
            if not access:
                raise GitHubAuthError("exchange", f"GitHub refused the code (HTTP {tok.status_code}, error {body.get('error')!r})")
            headers = {"Authorization": f"Bearer {access}", "Accept": "application/vnd.github+json", "X-GitHub-Api-Version": "2022-11-28"}
            user = http.get(f"{API_URL}/user", headers=headers)
            if user.status_code != 200:
                raise GitHubAuthError("profile", f"GET /user returned HTTP {user.status_code}")
            profile = user.json()
            email = profile.get("email")
            if not email:
                mails = http.get(f"{API_URL}/user/emails", headers=headers)
                if mails.status_code == 200:
                    rows = [m for m in mails.json() if isinstance(m, dict) and m.get("verified")]
                    primary = next((m for m in rows if m.get("primary")), rows[0] if rows else None)
                    email = primary.get("email") if primary else None
    except (httpx.HTTPError, ValueError) as exc:
        raise GitHubAuthError("exchange", f"{type(exc).__name__}: {exc}") from exc
    if not isinstance(profile.get("id"), int) or not profile.get("login"):
        raise GitHubAuthError("profile", "the profile has no id or login")
    return {"id": profile["id"], "login": str(profile["login"]), "name": profile.get("name") or str(profile["login"]), "email": email}


def sign_in(accounts: Accounts, profile: dict[str, Any]) -> str:
    """The Studio user for this GitHub account (created with a personal org on first sign-in) and a session token."""
    user_id = accounts.user_for_subject(f"github:{profile['id']}", profile["email"], profile["name"])
    accounts.store.execute("UPDATE users SET email = ?, name = ? WHERE id = ?", (profile["email"], profile["name"], user_id))
    now = int(time.time())
    return jwt.encode({"sub": user_id, "iat": now, "exp": now + SESSION_TTL, "iss": SESSION_ISS}, _secret(accounts), algorithm="HS256")


def session_user(accounts: Accounts, token: str) -> str | None:
    """The user id of a GitHub session token; ``None`` when the token is not one of ours (another issuer);
    raises ``jwt.PyJWTError`` when it is one of ours but expired or forged."""
    try:
        unverified = jwt.decode(token, options={"verify_signature": False})
    except jwt.PyJWTError:
        return None
    if unverified.get("iss") != SESSION_ISS:
        return None
    claims = jwt.decode(token, _secret(accounts), algorithms=["HS256"], issuer=SESSION_ISS, options={"require": ["sub", "exp"]})
    return str(claims["sub"])
