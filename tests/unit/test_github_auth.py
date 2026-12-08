"""Optional Sign in with GitHub: the OAuth flow against a fake GitHub (no network), state/CSRF checks,
failure paths, token handling, and that the local single-user mode is untouched."""

from __future__ import annotations

import time
import uuid
from typing import Any
from urllib.parse import parse_qs, urlsplit

import httpx
import jwt
import pytest
from fastapi.testclient import TestClient

from qstudio_api import github_auth
from qstudio_api.main import accounts, app

REDIRECT = "http://localhost:3000/api/auth/github/callback"


class FakeGitHub:
    """What github.com and api.github.com answer; tests change the fields to break a step."""

    def __init__(self) -> None:
        self.token_status = 200
        self.token_body: dict[str, Any] = {"access_token": "gho_secret_access_token"}
        self.user: dict[str, Any] = {"id": 4242, "login": "octocat", "name": "The Octocat", "email": "octo@example.com"}
        self.emails: list[dict[str, Any]] = []
        self.calls: list[str] = []

    def handler(self, request: httpx.Request) -> httpx.Response:
        self.calls.append(f"{request.method} {request.url.host}{request.url.path}")
        if request.url.host == "github.com" and request.url.path == "/login/oauth/access_token":
            return httpx.Response(self.token_status, json=self.token_body)
        assert request.headers.get("authorization") == "Bearer gho_secret_access_token"
        if request.url.path == "/user":
            return httpx.Response(200, json=self.user)
        if request.url.path == "/user/emails":
            return httpx.Response(200, json=self.emails)
        return httpx.Response(404)


@pytest.fixture
def gh(monkeypatch: pytest.MonkeyPatch) -> FakeGitHub:
    fake = FakeGitHub()
    monkeypatch.setenv("QSTUDIO_GITHUB_CLIENT_ID", "client-id-123")
    monkeypatch.setenv("QSTUDIO_GITHUB_CLIENT_SECRET", "client-secret-456")
    monkeypatch.setenv("QSTUDIO_GITHUB_REDIRECT_URI", REDIRECT)
    monkeypatch.setattr(github_auth, "_client", lambda: httpx.Client(transport=httpx.MockTransport(fake.handler)))
    return fake


@pytest.fixture
def web() -> TestClient:
    return TestClient(app, follow_redirects=False)


def start(web: TestClient) -> str:
    """Run step 1 and return the state GitHub would hand back."""
    r = web.get("/auth/github/login")
    assert r.status_code == 303
    return parse_qs(urlsplit(r.headers["location"]).query)["state"][0]


def fragment(r: Any) -> dict[str, str]:
    return {k: v[0] for k, v in parse_qs(urlsplit(r.headers["location"]).fragment).items()}


def sign_in(web: TestClient) -> str:
    r = web.get("/auth/github/callback", params={"code": "good-code", "state": start(web)})
    assert r.status_code == 303 and r.headers["location"].startswith("http://localhost:3000/#"), r.headers
    return fragment(r)["github_session"]


def bearer(token: str) -> dict[str, str]:
    return {"Authorization": f"Bearer {token}"}


def test_off_when_not_configured(web: TestClient, monkeypatch: pytest.MonkeyPatch) -> None:
    for k in ("QSTUDIO_GITHUB_CLIENT_ID", "QSTUDIO_GITHUB_CLIENT_SECRET", "QSTUDIO_GITHUB_REDIRECT_URI"):
        monkeypatch.delenv(k, raising=False)
    assert "github" not in web.get("/auth/config").json()
    r = web.get("/auth/github/login")
    assert r.status_code == 404 and r.json()["detail"]["code"] == "not_configured"
    assert web.get("/auth/github/callback", params={"code": "x", "state": "y"}).status_code == 404


def test_a_partial_setup_stays_off(web: TestClient, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("QSTUDIO_GITHUB_CLIENT_ID", "only-an-id")
    monkeypatch.delenv("QSTUDIO_GITHUB_CLIENT_SECRET", raising=False)
    monkeypatch.delenv("QSTUDIO_GITHUB_REDIRECT_URI", raising=False)
    assert github_auth.config() is None
    monkeypatch.setenv("QSTUDIO_GITHUB_CLIENT_SECRET", "s")
    monkeypatch.setenv("QSTUDIO_GITHUB_REDIRECT_URI", "javascript:alert(1)")
    assert github_auth.config() is None


def test_config_advertises_github_and_login_redirects_to_github(web: TestClient, gh: FakeGitHub) -> None:
    assert web.get("/auth/config").json() == {"mode": "off", "github": True}
    r = web.get("/auth/github/login")
    assert r.status_code == 303
    target = urlsplit(r.headers["location"])
    assert (target.scheme, target.netloc, target.path) == ("https", "github.com", "/login/oauth/authorize")
    q = parse_qs(target.query)
    assert q["client_id"] == ["client-id-123"] and q["redirect_uri"] == [REDIRECT] and "client_secret" not in q
    assert q["scope"] == ["read:user user:email"]
    cookie = r.headers["set-cookie"].lower()
    assert "qs_gh_nonce=" in cookie and "httponly" in cookie and "samesite=lax" in cookie
    assert r.headers["cache-control"] == "no-store"


def test_the_full_flow_signs_the_person_in_beside_the_local_user(web: TestClient, gh: FakeGitHub) -> None:
    local = web.get("/me").json()
    assert local["provider"] == "local" and local["user"]["name"] == "Local user"

    token = sign_in(web)
    me = web.get("/me", headers=bearer(token)).json()
    assert me["provider"] == "github" and me["auth"] == "off"
    assert me["user"]["email"] == "octo@example.com" and me["user"]["name"] == "The Octocat"
    assert me["user"]["id"] != local["user"]["id"] and me["org_id"] != local["org_id"]
    assert me["orgs"][0]["personal"] is True

    # No header: still the local user (optional sign-in changes nothing for people who do not use it).
    assert web.get("/me").json()["user"]["id"] == local["user"]["id"]
    # The access token was used for the profile only; nothing of it is kept or passed on.
    assert gh.calls == ["POST github.com/login/oauth/access_token", "GET api.github.com/user"]
    assert "gho_secret_access_token" not in token


def test_signing_in_twice_is_the_same_account(web: TestClient, gh: FakeGitHub) -> None:
    a = web.get("/me", headers=bearer(sign_in(web))).json()
    gh.user = {**gh.user, "name": "Renamed"}
    b = web.get("/me", headers=bearer(sign_in(web))).json()
    assert a["user"]["id"] == b["user"]["id"] and a["org_id"] == b["org_id"]
    assert b["user"]["name"] == "Renamed"


def test_a_private_email_comes_from_the_verified_primary(web: TestClient, gh: FakeGitHub) -> None:
    gh.user = {"id": 7, "login": "quiet", "name": None, "email": None}
    gh.emails = [
        {"email": "unverified@example.com", "verified": False, "primary": True},
        {"email": "other@example.com", "verified": True, "primary": False},
        {"email": "main@example.com", "verified": True, "primary": True},
    ]
    me = web.get("/me", headers=bearer(sign_in(web))).json()
    assert me["user"]["email"] == "main@example.com" and me["user"]["name"] == "quiet"  # no name: the login


def test_no_email_at_all_still_signs_in(web: TestClient, gh: FakeGitHub) -> None:
    gh.user = {"id": 8, "login": "noemail", "name": "No Email", "email": None}
    me = web.get("/me", headers=bearer(sign_in(web))).json()
    assert me["user"]["email"] is None and me["user"]["name"] == "No Email"


def test_a_callback_without_this_browsers_nonce_is_refused(web: TestClient, gh: FakeGitHub) -> None:
    """Login CSRF: a state minted for another browser (or none) must not sign this one in."""
    state = start(web)
    other = TestClient(app, follow_redirects=False)  # no cookie
    r = other.get("/auth/github/callback", params={"code": "good-code", "state": state})
    assert fragment(r) == {"github_error": "state"}
    web.cookies.set("qs_gh_nonce", "a-different-nonce")
    r = web.get("/auth/github/callback", params={"code": "good-code", "state": state})
    assert fragment(r) == {"github_error": "state"}
    assert gh.calls == []  # GitHub was never contacted


@pytest.mark.parametrize("state", [None, "", "garbage", "a.b.c"])
def test_a_missing_or_forged_state_is_refused(web: TestClient, gh: FakeGitHub, state: str | None) -> None:
    start(web)
    params = {"code": "good-code", **({"state": state} if state is not None else {})}
    assert fragment(web.get("/auth/github/callback", params=params)) == {"github_error": "state"}


def test_an_expired_state_is_refused(web: TestClient, gh: FakeGitHub) -> None:
    start(web)
    nonce = web.cookies.get("qs_gh_nonce")
    old = int(time.time()) - 3600
    expired = jwt.encode({"nonce": nonce, "iat": old, "exp": old + 600, "iss": github_auth.STATE_ISS}, github_auth._secret(accounts), algorithm="HS256")
    assert fragment(web.get("/auth/github/callback", params={"code": "c", "state": expired})) == {"github_error": "state"}


def test_a_session_token_is_not_accepted_as_a_state(web: TestClient, gh: FakeGitHub) -> None:
    token = sign_in(web)
    start(web)
    assert fragment(web.get("/auth/github/callback", params={"code": "c", "state": token})) == {"github_error": "state"}


def test_a_state_cannot_be_replayed_after_a_sign_in(web: TestClient, gh: FakeGitHub) -> None:
    state = start(web)
    assert "github_session" in fragment(web.get("/auth/github/callback", params={"code": "c", "state": state}))
    # The nonce cookie was deleted by the callback, so the same state no longer matches this browser.
    assert fragment(web.get("/auth/github/callback", params={"code": "c", "state": state})) == {"github_error": "state"}


def test_the_person_declining_on_github_is_a_denial(web: TestClient, gh: FakeGitHub) -> None:
    r = web.get("/auth/github/callback", params={"error": "access_denied", "state": start(web)})
    assert fragment(r) == {"github_error": "denied"}
    r = web.get("/auth/github/callback", params={"state": start(web)})  # no code either
    assert fragment(r) == {"github_error": "denied"}


def test_github_refusing_the_code_is_an_exchange_error_without_leaking_detail(web: TestClient, gh: FakeGitHub) -> None:
    gh.token_body = {"error": "bad_verification_code"}
    r = web.get("/auth/github/callback", params={"code": "stale", "state": start(web)})
    assert fragment(r) == {"github_error": "exchange"} and "bad_verification_code" not in r.headers["location"]
    gh.token_status = 503
    assert fragment(web.get("/auth/github/callback", params={"code": "c", "state": start(web)})) == {"github_error": "exchange"}


def test_github_unreachable_is_an_exchange_error(web: TestClient, gh: FakeGitHub, monkeypatch: pytest.MonkeyPatch) -> None:
    def down(request: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError("no route", request=request)

    monkeypatch.setattr(github_auth, "_client", lambda: httpx.Client(transport=httpx.MockTransport(down)))
    assert fragment(web.get("/auth/github/callback", params={"code": "c", "state": start(web)})) == {"github_error": "exchange"}


def test_a_profile_without_an_id_is_refused(web: TestClient, gh: FakeGitHub) -> None:
    gh.user = {"login": "x"}
    assert fragment(web.get("/auth/github/callback", params={"code": "c", "state": start(web)})) == {"github_error": "profile"}


def test_expired_and_forged_session_tokens_are_401_not_the_local_user(web: TestClient, gh: FakeGitHub) -> None:
    uid = web.get("/me", headers=bearer(sign_in(web))).json()["user"]["id"]
    old = int(time.time()) - 10
    expired = jwt.encode({"sub": uid, "iat": old - 100, "exp": old, "iss": github_auth.SESSION_ISS}, github_auth._secret(accounts), algorithm="HS256")
    forged = jwt.encode({"sub": uid, "iat": old, "exp": old + 3600, "iss": github_auth.SESSION_ISS}, "not-the-secret", algorithm="HS256")
    for bad in (expired, forged):
        r = web.get("/me", headers=bearer(bad))
        assert r.status_code == 401 and r.json()["detail"]["code"] == "session_expired"


def test_a_token_from_another_issuer_is_ignored_in_local_mode(web: TestClient, gh: FakeGitHub) -> None:
    other = jwt.encode({"sub": "u-x", "exp": int(time.time()) + 60, "iss": "someone-else"}, "k", algorithm="HS256")
    assert web.get("/me", headers=bearer(other)).json()["provider"] == "local"
    assert web.get("/me", headers=bearer("not-a-jwt")).json()["provider"] == "local"


def test_a_token_for_a_user_that_no_longer_exists_is_401(web: TestClient, gh: FakeGitHub) -> None:
    now = int(time.time())
    ghost = jwt.encode({"sub": "u-ghost", "iat": now, "exp": now + 60, "iss": github_auth.SESSION_ISS}, github_auth._secret(accounts), algorithm="HS256")
    assert web.get("/me", headers=bearer(ghost)).status_code == 401


def test_each_person_sees_only_their_own_data(web: TestClient, gh: FakeGitHub) -> None:
    mine = bearer(sign_in(web))
    gh.user = {"id": 9999, "login": "other", "name": "Other", "email": "other@example.com"}
    theirs = bearer(sign_in(web))
    name = f"Mine only {uuid.uuid4().hex[:8]}"  # unique: the database may outlive this test
    p = web.post("/v1/projects", headers=mine, json={"name": name})
    assert p.status_code in (200, 201), p.text
    names = lambda h: [x["name"] for x in web.get("/v1/projects", headers=h).json()]  # noqa: E731
    assert name in names(mine)
    assert name not in names(theirs)
    assert name not in names({})  # nor the local user


def test_a_socket_ticket_works_for_a_github_session(web: TestClient, gh: FakeGitHub) -> None:
    h = bearer(sign_in(web))
    r = web.post("/auth/ws-ticket", headers=h, json={"path": "/runs/r1/log"})
    assert r.status_code == 200 and r.json()["path"] == "/runs/r1/log"


def test_a_state_signed_for_another_database_secret_is_refused(web: TestClient, gh: FakeGitHub) -> None:
    start(web)
    nonce = web.cookies.get("qs_gh_nonce")
    now = int(time.time())
    foreign = jwt.encode({"nonce": nonce, "iat": now, "exp": now + 600, "iss": github_auth.STATE_ISS}, "other-secret", algorithm="HS256")
    assert fragment(web.get("/auth/github/callback", params={"code": "c", "state": foreign})) == {"github_error": "state"}


def test_a_github_user_is_not_a_platform_admin_just_because_auth_is_off(web: TestClient, gh: FakeGitHub, monkeypatch: pytest.MonkeyPatch) -> None:
    """With auth off the built-in local user is the admin; a GitHub account must not inherit that."""
    monkeypatch.delenv("QSTUDIO_ADMINS", raising=False)
    assert web.get("/me").json()["platform_admin"] is True  # the local user, as before
    h = bearer(sign_in(web))
    assert web.get("/me", headers=h).json()["platform_admin"] is False
    assert web.put("/admin/hardware/kill-switch", headers=h, json={"on": True}).status_code == 403
    assert web.put("/admin/orgs/o-x/hardware/kill-switch", headers=h, json={"on": True, "reason": "x"}).status_code == 403
    # Listed in QSTUDIO_ADMINS by email, the same rule as every signed-in mode.
    monkeypatch.setenv("QSTUDIO_ADMINS", "OCTO@example.com")
    assert web.get("/me", headers=h).json()["platform_admin"] is True


def test_a_suspended_github_account_is_blocked_even_with_a_live_token(web: TestClient, gh: FakeGitHub) -> None:
    token = sign_in(web)
    uid = web.get("/me", headers=bearer(token)).json()["user"]["id"]
    accounts.set_status(uid, "suspended", reason="test", by="test")
    r = web.get("/me", headers=bearer(token))
    assert r.status_code == 403 and r.json()["detail"]["code"] == "account_suspended"
    assert web.get("/me").status_code == 200  # the local user is unaffected
    accounts.set_status(uid, "active", reason=None, by="test")
    assert web.get("/me", headers=bearer(token)).status_code == 200


def test_a_socket_ticket_keeps_the_github_provider(web: TestClient, gh: FakeGitHub) -> None:
    """The ticket path rebuilt the principal as 'local', which would have made a GitHub user a platform admin."""
    h = bearer(sign_in(web))
    ticket = web.post("/auth/ws-ticket", headers=h, json={"path": "/runs/r1/log"}).json()["ticket"]
    import hashlib

    row = accounts.store.query("SELECT user_id, org_id FROM ws_tickets WHERE hash = ?", (hashlib.sha256(ticket.encode()).hexdigest(),))[0]
    assert accounts.principal(str(row["user_id"]), row["org_id"]).provider == "github"
