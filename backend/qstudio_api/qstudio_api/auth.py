"""Accounts, organisations and request authentication.

Qaulium Studio runs on one machine for one person: there is no sign-in. Every
request acts as the single local user and their personal org (mode ``off``).

``dev`` exists only for the test suite: HS256 tokens from ``POST /auth/dev/login``
(any email, no password) so tests can act as several users and check that
organisations stay separate. The application cannot be switched to it: the
mode is not a user setting.

Every user has a personal org; teams are orgs with several members. The
active org is the personal one unless ``X-Qstudio-Org`` names another org
the user belongs to. Rows carry ``org_id`` and every read checks it.
"""

from __future__ import annotations

import qstudio_config
import secrets
import time
from dataclasses import dataclass, field
from typing import Any

import jwt
from fastapi import HTTPException, Request, WebSocket

from .store import LOCAL_ORG, LOCAL_USER, SqlStore, uuid7

DEV_TOKEN_TTL = 7 * 24 * 3600
MODES = ("off", "dev")
ACCOUNT_STATUSES = ("active", "pending", "suspended", "deletion_scheduled")
_status_cache: dict[str, tuple[float, dict[str, Any]]] = {}
#: At most this many users' statuses are kept (Phase 2.5 M5: the cache used to keep one entry per user who ever
#: signed in, for the life of the process). Expired entries go first; if all are live the cache starts over.
STATUS_CACHE_MAX = 10_000


def _remember_status(user_id: str, entry: tuple[float, dict[str, Any]], now: float) -> None:
    if len(_status_cache) >= STATUS_CACHE_MAX and user_id not in _status_cache:
        for uid in [u for u, (exp, _st) in _status_cache.items() if exp <= now]:
            _status_cache.pop(uid, None)
        if len(_status_cache) >= STATUS_CACHE_MAX:
            _status_cache.clear()
    _status_cache[user_id] = entry


def status_ttl() -> float:
    try:
        return max(0.0, float(qstudio_config.environ.get("QSTUDIO_AUTH_STATUS_TTL", "5")))
    except ValueError:
        return 5.0


def _support() -> str:
    """`` at <address>`` when QSTUDIO_SUPPORT_EMAIL is set, else nothing (no address is built in)."""
    from .settings import contacts

    address = contacts()["support"]
    return f" at {address}" if address else ""


def _blocked(code: str, message: str) -> HTTPException:
    return HTTPException(403, {"code": code, "message": message})


def auth_mode() -> str:
    mode = qstudio_config.environ.get("QSTUDIO_AUTH", "off").lower()
    if mode not in MODES:
        raise RuntimeError(f"QSTUDIO_AUTH must be off or dev (got {mode!r})")
    return mode


@dataclass
class Principal:
    user_id: str
    email: str | None
    name: str | None
    org_id: str
    orgs: list[dict[str, Any]] = field(default_factory=list)
    #: How the request signed in: "session" (a browser or identity-provider token) or "pat" (a personal access token).
    via: str = "session"
    #: Who vouched for the person: "local" (the built-in single user) or "github" (Sign in with GitHub).
    provider: str = "local"

    def role_in(self, org_id: str) -> str | None:
        return next((o["role"] for o in self.orgs if o["id"] == org_id), None)

    def to_json(self) -> dict[str, Any]:
        return {"user": {"id": self.user_id, "email": self.email, "name": self.name}, "org_id": self.org_id, "orgs": self.orgs}


class Accounts:
    def __init__(self, store: SqlStore) -> None:
        self.store = store

    # -- users and orgs ------------------------------------------------------------------------
    def user_for_subject(self, subject: str, email: str | None, name: str | None) -> str:
        """The user with this identity-provider subject, created (with a personal org) if new."""
        rows = self.store.query("SELECT id FROM users WHERE subject = ?", (subject,))
        if rows:
            return str(rows[0]["id"])
        user_id = LOCAL_USER if subject == LOCAL_USER else f"u-{uuid7()}"
        now = time.time()
        org_id = LOCAL_ORG if subject == LOCAL_USER else f"o-{uuid7()}"
        self.store.execute("INSERT INTO users (id, subject, email, name, created) VALUES (?, ?, ?, ?, ?) ON CONFLICT DO NOTHING", (user_id, subject, email, name, now))
        self.store.execute("INSERT INTO orgs (id, name, personal, created) VALUES (?, ?, 1, ?) ON CONFLICT DO NOTHING", (org_id, f"{name or email or 'Personal'}", now))
        self.store.execute("INSERT INTO memberships (org_id, user_id, role, created) VALUES (?, ?, 'admin', ?) ON CONFLICT DO NOTHING", (org_id, user_id, now))
        return user_id

    def user(self, user_id: str) -> dict[str, Any] | None:
        rows = self.store.query("SELECT id, email, name, subject FROM users WHERE id = ?", (user_id,))
        return rows[0] if rows else None

    def user_by_email(self, email: str) -> dict[str, Any] | None:
        rows = self.store.query("SELECT id, email, name FROM users WHERE lower(email) = lower(?)", (email,))
        return rows[0] if rows else None

    def orgs_of(self, user_id: str) -> list[dict[str, Any]]:
        return self.store.query(
            "SELECT o.id, o.name, o.personal, m.role FROM memberships m JOIN orgs o ON o.id = m.org_id WHERE m.user_id = ? ORDER BY o.personal DESC, o.created",
            (user_id,),
        )

    def create_org(self, name: str, admin_id: str) -> dict[str, Any]:
        org_id, now = f"o-{uuid7()}", time.time()
        self.store.execute("INSERT INTO orgs (id, name, personal, created) VALUES (?, ?, 0, ?)", (org_id, name, now))
        self.store.execute("INSERT INTO memberships (org_id, user_id, role, created) VALUES (?, ?, 'admin', ?)", (org_id, admin_id, now))
        return {"id": org_id, "name": name, "personal": 0, "role": "admin"}

    def add_member(self, org_id: str, user_id: str, role: str) -> None:
        self.store.execute(
            "INSERT INTO memberships (org_id, user_id, role, created) VALUES (?, ?, ?, ?) ON CONFLICT(org_id, user_id) DO UPDATE SET role = excluded.role",
            (org_id, user_id, role, time.time()),
        )

    def members(self, org_id: str) -> list[dict[str, Any]]:
        return self.store.query(
            "SELECT u.id, u.email, u.name, m.role FROM memberships m JOIN users u ON u.id = m.user_id WHERE m.org_id = ? ORDER BY m.created",
            (org_id,),
        )

    def principal(self, user_id: str, requested_org: str | None) -> Principal:
        user = self.user(user_id)
        if user is None:
            raise HTTPException(401, "unknown user")
        # Who vouched for the person comes from the account itself, so every way in (a header, a socket ticket)
        # agrees: a GitHub account is never mistaken for the built-in local user.
        provider = "github" if str(user.get("subject") or "").startswith("github:") else "local"
        self.require_active(user_id, github=provider == "github")
        orgs = [{"id": o["id"], "name": o["name"], "personal": bool(o["personal"]), "role": o["role"]} for o in self.orgs_of(user_id)]
        if not orgs:
            raise HTTPException(403, "this user belongs to no organisation")
        org_id = orgs[0]["id"]
        if requested_org:
            if not any(o["id"] == requested_org for o in orgs):
                raise HTTPException(403, f"not a member of org {requested_org!r}")
            org_id = requested_org
        return Principal(user_id, user.get("email"), user.get("name"), org_id, orgs, provider=provider)

    # -- account status (Phase 2.2 A3) ---------------------------------------------------------------
    def status_of(self, user_id: str) -> dict[str, Any]:
        """``{"status": active|pending|suspended|deletion_scheduled, …}``; no row means active."""
        rows = self.store.query("SELECT status, reason, changed, purge_after FROM account_status WHERE user_id = ?", (user_id,))
        return dict(rows[0]) if rows else {"status": "active", "reason": None, "changed": None, "purge_after": None}

    def require_active(self, user_id: str, *, github: bool = False) -> None:
        """Refuse a pending, suspended or deleted account (403 with a typed code). Cached per process for
        ``QSTUDIO_AUTH_STATUS_TTL`` seconds (default 5), so a change takes effect within that window.
        With sign-in off the local user is never blocked, but a GitHub account is: its token lasts days, and a
        suspension must not wait for it to expire."""
        if auth_mode() == "off" and not github:
            return
        now = time.monotonic()
        hit = _status_cache.get(user_id)
        if hit and hit[0] > now:
            st = hit[1]
        else:
            st = self.status_of(user_id)
            _remember_status(user_id, (now + status_ttl(), st), now)
        status = st["status"]
        if status == "active":
            return
        if status == "pending":
            raise _blocked("account_pending", "your access is waiting for approval")
        support = _support()
        if status == "suspended":
            raise _blocked("account_suspended", f"your account is suspended; contact support{support}")
        when = time.strftime("%Y-%m-%d", time.gmtime(st["purge_after"])) if st.get("purge_after") else None
        raise _blocked("account_deleted", f"your account is scheduled for deletion{f' on {when}' if when else ''}; contact support{support} if this is a mistake")

    def set_status(self, user_id: str, status: str, *, reason: str | None, by: str, purge_after: float | None = None) -> None:
        if status not in ACCOUNT_STATUSES:
            raise ValueError(f"unknown account status {status!r}")
        self.store.execute(
            "INSERT INTO account_status (user_id, status, reason, changed, changed_by, purge_after) VALUES (?, ?, ?, ?, ?, ?) "
            "ON CONFLICT(user_id) DO UPDATE SET status = excluded.status, reason = excluded.reason, changed = excluded.changed, "
            "changed_by = excluded.changed_by, purge_after = excluded.purge_after",
            (user_id, status, reason, time.time(), by, purge_after),
        )
        _status_cache.pop(user_id, None)

    # -- dev tokens ----------------------------------------------------------------------------
    def dev_secret(self) -> str:
        secret = qstudio_config.environ.get("QSTUDIO_DEV_AUTH_SECRET") or self.store.meta("dev_auth_secret")
        if not secret:
            # Concurrent first sign-ins (or API processes) must agree on one key.
            secret = self.store.meta_setdefault("dev_auth_secret", secrets.token_urlsafe(48))
        return secret

    def dev_login(self, email: str | None, name: str | None, *, local: bool = False) -> dict[str, Any]:
        """A dev token for an email's account, or (``local``) for the built-in local user that sign-in
        "off" uses, so the projects made with sign-in off stay reachable behind the sign-in screen."""
        if local:
            user_id = self.user_for_subject(LOCAL_USER, None, "Local user")
        else:
            assert email
            user_id = self.user_for_subject(f"dev:{email.lower()}", email, name or email.split("@")[0])
        now = int(time.time())
        token = jwt.encode({"sub": user_id, "iat": now, "exp": now + DEV_TOKEN_TTL, "iss": "qstudio-dev"}, self.dev_secret(), algorithm="HS256")
        return {"token": token, "user_id": user_id, "expires": now + DEV_TOKEN_TTL}

    def verify(self, token: str) -> str:
        """User id for a bearer token in the current mode; 401 otherwise."""
        mode = auth_mode()
        try:
            if mode == "dev":
                claims = jwt.decode(token, self.dev_secret(), algorithms=["HS256"], issuer="qstudio-dev", options={"require": ["sub", "exp"]})
                return str(claims["sub"])
        except jwt.PyJWTError as exc:
            raise HTTPException(401, f"invalid token: {exc}") from exc
        raise HTTPException(401, "authentication is off")


def _token_from(headers: Any, query: Any) -> str | None:
    auth = headers.get("authorization") or ""
    if auth.lower().startswith("bearer "):
        return auth[7:].strip()
    # WebSockets cannot set headers from a browser: the token rides in the query.
    return query.get("token")


def resolve(accounts: Accounts, headers: Any, query: Any) -> Principal:
    org = headers.get("x-qstudio-org")
    if auth_mode() == "off":
        # Optional GitHub sign-in: a valid GitHub session token picks that person; with none, the local user.
        token = _token_from(headers, query)
        if token:
            from . import github_auth

            try:
                github_user = github_auth.session_user(accounts, token)
            except jwt.PyJWTError as exc:
                raise HTTPException(401, {"code": "session_expired", "message": f"your GitHub sign-in is no longer valid ({exc}); sign in again"}) from exc
            if github_user:
                return accounts.principal(github_user, org)
        accounts.user_for_subject(LOCAL_USER, None, "Local user")
        return accounts.principal(LOCAL_USER, org)
    token = _token_from(headers, query)
    if not token:
        raise HTTPException(401, "sign in first (missing bearer token)")
    return accounts.principal(accounts.verify(token), org)


def principal_dependency(accounts: Accounts):  # noqa: ANN201 - FastAPI dependency factory
    def dependency(request: Request) -> Principal:
        # HTTP calls authenticate with the header only: a ?token= would end up in access logs, browser
        # history and Referer headers. Only WebSockets (no headers from a browser) read it (below).
        who = resolve(accounts, request.headers, {})
        from .telemetry import tag_org

        tag_org(who.org_id)  # Monitor shows a request's trace to the org it served
        return who

    return dependency


#: How long a WebSocket ticket is good for, and the socket paths one may be issued for.
WS_TICKET_TTL = 30.0
WS_PATHS = ("/runs/", "/workflows/", "/v1/platform/compute/")


def _ws_path(path: str) -> str:
    """The API path a socket was opened on, without the web edge's /api prefix."""
    return path[4:] if path.startswith("/api/") else path


def issue_ws_ticket(accounts: Accounts, who: Principal, path: str) -> dict[str, Any]:
    """A single-use ticket for one WebSocket path, valid ``WS_TICKET_TTL`` seconds (Phase 2.2 A3).

    Browsers cannot set headers on a WebSocket, so the token used to ride in ``?token=``, where proxies and logs
    keep it. A ticket in the URL is worth nothing after one use or 30 seconds, and only for that path."""
    import hashlib

    path = _ws_path(path.split("?", 1)[0])
    if not path.startswith(WS_PATHS) or ".." in path:
        raise HTTPException(422, {"code": "bad_path", "message": "tickets are for Studio's run, workflow and compute sockets only"})
    raw = secrets.token_urlsafe(32)
    now = time.time()
    accounts.store.execute("DELETE FROM ws_tickets WHERE expires < ?", (now - 60,))
    accounts.store.execute(
        "INSERT INTO ws_tickets (hash, user_id, org_id, path, expires) VALUES (?, ?, ?, ?, ?)",
        (hashlib.sha256(raw.encode()).hexdigest(), who.user_id, who.org_id, path, now + WS_TICKET_TTL),
    )
    return {"ticket": raw, "expires_in": WS_TICKET_TTL, "path": path}


def principal_for_websocket(accounts: Accounts, ws: WebSocket) -> Principal:
    ticket = ws.query_params.get("ticket")
    if ticket:
        import hashlib

        h = hashlib.sha256(ticket.encode()).hexdigest()
        rows = accounts.store.query("SELECT user_id, org_id, path, expires FROM ws_tickets WHERE hash = ?", (h,))
        # Single use: the row goes before anything else, so a replay finds nothing.
        claimed = accounts.store.count("DELETE FROM ws_tickets WHERE hash = ?", (h,)) if rows else 0
        if not rows or not claimed or float(rows[0]["expires"]) < time.time() or rows[0]["path"] != _ws_path(ws.url.path):
            raise HTTPException(401, {"code": "ticket_invalid", "message": "the socket ticket is unknown, used, expired or for another path"})
        return accounts.principal(str(rows[0]["user_id"]), rows[0]["org_id"])
    if ws.query_params.get("token") and auth_mode() not in ("off", "dev"):
        import logging

        logging.getLogger("qstudio.auth").info("a WebSocket used ?token= (deprecated; use a ticket from POST /auth/ws-ticket)")
    return resolve(accounts, ws.headers, ws.query_params)
