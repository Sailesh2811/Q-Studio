"""Cloud mode (Phase 1.12 M3): the production settings check, one rule per test (settings.py)."""

from __future__ import annotations

import base64
import json
import logging
import os
import re
import secrets
import subprocess
import sys
from pathlib import Path
from typing import Any

import pytest

from qstudio_api import settings
from qstudio_api.settings import ERROR, WARNING, SettingsError, enforce, validate

ROOT = Path(__file__).resolve().parents[2]


@pytest.fixture
def prod(tmp_path: Path) -> dict[str, str]:
    """A complete, valid production environment (generated values, never real ones)."""
    return {
        "QSTUDIO_ENV": "production",
        "QSTUDIO_DATABASE_URL": f"postgresql://qstudio:{secrets.token_urlsafe(24)}@postgres.railway.internal:5432/railway",
        "QSTUDIO_REDIS_URL": f"redis://default:{secrets.token_urlsafe(24)}@redis.railway.internal:6379",
        "QSTUDIO_S3_ENDPOINT": "https://t3.storageapi.dev",
        "QSTUDIO_S3_BUCKET": "studio-objects-x1",
        "QSTUDIO_S3_ACCESS_KEY": "tid_" + secrets.token_hex(8),
        "QSTUDIO_S3_SECRET_KEY": "tsec_" + secrets.token_urlsafe(30),
        "QSTUDIO_SECRET_KEY": base64.urlsafe_b64encode(secrets.token_bytes(32)).decode(),
        "QSTUDIO_WORKLOAD_SECRET": secrets.token_urlsafe(48),
        "QSTUDIO_AUTH": "supabase",
        "QSTUDIO_SUPABASE_URL": "https://abcdefghijklmnop.supabase.co",
        "QSTUDIO_SUPABASE_PUBLISHABLE_KEY": "sb_publishable_" + secrets.token_urlsafe(16),
        "QSTUDIO_SIGNUP_ENABLED": "off",
        "QSTUDIO_PUBLIC_URL": "https://studio.qauliumai.test",
        "QSTUDIO_CORS_ORIGINS": "https://studio.qauliumai.test",
        "QSTUDIO_SUPPORT_EMAIL": "support@qauliumai.test",
        "QSTUDIO_SECURITY_CONTACT_EMAIL": "security@qauliumai.test",
        "QSTUDIO_INSTANCES_DRIVER": "none",
        "QSTUDIO_SANDBOX": "off",
    }


def names(problems: list[settings.Problem], severity: str = ERROR) -> set[str]:
    return {p.name for p in problems if p.severity == severity}


def test_valid_production_environment_passes(prod: dict[str, str]) -> None:
    assert validate(prod) == []


def test_contact_addresses_come_from_configuration_only(prod: dict[str, str]) -> None:
    assert settings.contacts({}) == {"support": None, "security": None}  # no address is built in
    assert settings.contacts(prod) == {"support": "support@qauliumai.test", "security": "security@qauliumai.test"}
    assert settings.contacts({"QSTUDIO_SUPPORT_EMAIL": "not an address"})["support"] is None
    unset = {k: v for k, v in prod.items() if k not in ("QSTUDIO_SUPPORT_EMAIL", "QSTUDIO_SECURITY_CONTACT_EMAIL")}
    assert names(validate(unset), WARNING) >= {"QSTUDIO_SUPPORT_EMAIL", "QSTUDIO_SECURITY_CONTACT_EMAIL"}
    assert names(validate(unset)) == set()  # a warning, not a refusal: the mailbox must exist before launch
    assert names(validate({**prod, "QSTUDIO_SECURITY_CONTACT_EMAIL": "security at example"})) == {"QSTUDIO_SECURITY_CONTACT_EMAIL"}


def test_blocked_account_messages_name_the_configured_support_address(monkeypatch: pytest.MonkeyPatch) -> None:
    from qstudio_api import auth

    monkeypatch.delenv("QSTUDIO_SUPPORT_EMAIL", raising=False)
    assert auth._support() == ""
    monkeypatch.setenv("QSTUDIO_SUPPORT_EMAIL", "support@qauliumai.test")
    assert auth._support() == " at support@qauliumai.test"


def test_development_checks_nothing() -> None:
    assert validate({}) == []
    assert validate({"QSTUDIO_ENV": "development", "QSTUDIO_AUTH": "off"}) == []


def test_staging_reports_the_same_problems_as_warnings(prod: dict[str, str]) -> None:
    env = {**prod, "QSTUDIO_ENV": "staging", "QSTUDIO_AUTH": "dev"}
    problems = validate(env)
    assert problems and all(p.severity == WARNING for p in problems)
    assert enforce(env=dict(env))  # logs, does not raise


def test_one_message_lists_every_problem_with_its_fix() -> None:
    with pytest.raises(SettingsError) as info:
        enforce(env={"QSTUDIO_ENV": "production", "QSTUDIO_AUTH": "dev"})
    msg = str(info.value)
    assert msg.startswith("Qaulium Studio refuses to start with QSTUDIO_ENV=production")
    for n in ("QSTUDIO_DATABASE_URL", "QSTUDIO_REDIS_URL", "QSTUDIO_S3_ENDPOINT", "QSTUDIO_SECRET_KEY", "QSTUDIO_WORKLOAD_SECRET", "QSTUDIO_AUTH", "QSTUDIO_PUBLIC_URL", "QSTUDIO_CORS_ORIGINS", "QSTUDIO_SANDBOX"):
        assert f"- {n}" in msg
    assert msg.count("fix:") == len(info.value.problems)


# -- each rule -----------------------------------------------------------------------------------------


@pytest.mark.parametrize(
    "change, expect",
    [
        ({"QSTUDIO_DATABASE_URL": ""}, "QSTUDIO_DATABASE_URL"),
        ({"QSTUDIO_DATABASE_URL": "sqlite:////data/runs.db"}, "QSTUDIO_DATABASE_URL"),
        ({"QSTUDIO_DATABASE_URL": "mysql://u:averylongpassword123@db/x"}, "QSTUDIO_DATABASE_URL"),
        ({"QSTUDIO_DATABASE_URL": "postgresql://qstudio:changeme@db:5432/q"}, "QSTUDIO_DATABASE_URL"),
        ({"QSTUDIO_DATABASE_URL": "postgresql://qstudio:short@db:5432/q"}, "QSTUDIO_DATABASE_URL"),
        ({"QSTUDIO_DB": "/tmp/runs.db"}, "QSTUDIO_DB"),
        ({"QSTUDIO_REDIS_URL": ""}, "QSTUDIO_REDIS_URL"),
        ({"QSTUDIO_REDIS_URL": "http://redis:6379"}, "QSTUDIO_REDIS_URL"),
        ({"QSTUDIO_REDIS_URL": "redis://:password@redis:6379"}, "QSTUDIO_REDIS_URL"),
        ({"QSTUDIO_S3_ENDPOINT": ""}, "QSTUDIO_S3_ENDPOINT"),
        ({"QSTUDIO_S3_BUCKET": ""}, "QSTUDIO_S3_BUCKET"),
        ({"QSTUDIO_S3_ACCESS_KEY": ""}, "QSTUDIO_S3_ACCESS_KEY"),
        ({"QSTUDIO_S3_SECRET_KEY": ""}, "QSTUDIO_S3_SECRET_KEY"),
        ({"QSTUDIO_S3_SECRET_KEY": "rustfsadmin"}, "QSTUDIO_S3_SECRET_KEY"),
        ({"QSTUDIO_S3_ENDPOINT": "http://localhost:9000"}, "QSTUDIO_S3_ENDPOINT"),
        ({"QSTUDIO_S3_ADDRESSING": "sideways"}, "QSTUDIO_S3_ADDRESSING"),
        ({"QSTUDIO_OBJECTS_DIR": "/tmp/objects"}, "QSTUDIO_OBJECTS_DIR"),
        ({"QSTUDIO_SECRET_KEY": ""}, "QSTUDIO_SECRET_KEY"),
        ({"QSTUDIO_SECRET_KEY": "not base64 at all!!"}, "QSTUDIO_SECRET_KEY"),
        ({"QSTUDIO_SECRET_KEY": base64.b64encode(b"x" * 16).decode()}, "QSTUDIO_SECRET_KEY"),
        # The e2e suite's old hand-made key (32 bytes, all 7s): well-formed, not random.
        ({"QSTUDIO_SECRET_KEY": base64.b64encode(bytes([7] * 32)).decode()}, "QSTUDIO_SECRET_KEY"),
        ({"QSTUDIO_SECRET_KEY_PREVIOUS": "short"}, "QSTUDIO_SECRET_KEY_PREVIOUS"),
        ({"QSTUDIO_WORKLOAD_SECRET": ""}, "QSTUDIO_WORKLOAD_SECRET"),
        ({"QSTUDIO_WORKLOAD_SECRET": "secret"}, "QSTUDIO_WORKLOAD_SECRET"),
        ({"QSTUDIO_AUTH": ""}, "QSTUDIO_AUTH"),
        ({"QSTUDIO_AUTH": "off"}, "QSTUDIO_AUTH"),
        ({"QSTUDIO_AUTH": "dev"}, "QSTUDIO_AUTH"),
        ({"QSTUDIO_DEV_AUTH_SECRET": "anything-at-all-here"}, "QSTUDIO_DEV_AUTH_SECRET"),
        # Generic OIDC is not in this release for production (Phase 2.5), even fully configured.
        ({"QSTUDIO_AUTH": "oidc", "QSTUDIO_OIDC_ISSUER": "https://login.qauliumai.test/realms/studio", "QSTUDIO_OIDC_AUDIENCE": "qstudio"}, "QSTUDIO_AUTH"),
        ({"QSTUDIO_SUPABASE_URL": ""}, "QSTUDIO_SUPABASE_URL"),
        ({"QSTUDIO_SUPABASE_URL": "http://abcdefghijklmnop.supabase.co"}, "QSTUDIO_SUPABASE_URL"),
        ({"QSTUDIO_SUPABASE_URL": "https://localhost:54321"}, "QSTUDIO_SUPABASE_URL"),
        ({"QSTUDIO_SUPABASE_PUBLISHABLE_KEY": ""}, "QSTUDIO_SUPABASE_PUBLISHABLE_KEY"),
        ({"QSTUDIO_SUPABASE_PUBLISHABLE_KEY": "sb_secret_" + "x" * 24}, "QSTUDIO_SUPABASE_PUBLISHABLE_KEY"),
        ({"QSTUDIO_ADMINS": "admin@example.com"}, "QSTUDIO_ADMINS"),
        ({"QSTUDIO_PUBLIC_URL": ""}, "QSTUDIO_PUBLIC_URL"),
        ({"QSTUDIO_PUBLIC_URL": "http://studio.qauliumai.test"}, "QSTUDIO_PUBLIC_URL"),
        ({"QSTUDIO_PUBLIC_URL": "http://localhost:8080"}, "QSTUDIO_PUBLIC_URL"),
        ({"QSTUDIO_PUBLIC_URL": "https://127.0.0.1"}, "QSTUDIO_PUBLIC_URL"),
        ({"QSTUDIO_API_PUBLIC_URL": "http://localhost:8000"}, "QSTUDIO_API_PUBLIC_URL"),
        ({"QSTUDIO_CORS_ORIGINS": ""}, "QSTUDIO_CORS_ORIGINS"),
        ({"QSTUDIO_CORS_ORIGINS": "*"}, "QSTUDIO_CORS_ORIGINS"),
        ({"QSTUDIO_CORS_ORIGINS": "https://studio.qauliumai.test,http://localhost:3000"}, "QSTUDIO_CORS_ORIGINS"),
        ({"QSTUDIO_CORS_ORIGINS": "https://studio.qauliumai.test/app"}, "QSTUDIO_CORS_ORIGINS"),
        # Alarm email is not in this release (Phase 2.5): any SMTP setting is refused.
        ({"QSTUDIO_SMTP_URL": "smtps://alerts:pw@smtp.mailer.test:465"}, "QSTUDIO_SMTP_URL"),
        ({"QSTUDIO_SMTP_FROM": "alerts@qauliumai.test"}, "QSTUDIO_SMTP_FROM"),
        ({"QSTUDIO_ERROR_TRACKING_DSN": "http://localhost:9000/1"}, "QSTUDIO_ERROR_TRACKING_DSN"),
        ({"QSTUDIO_ALLOW_DOCKER_IN_PRODUCTION": "1"}, "QSTUDIO_ALLOW_DOCKER_IN_PRODUCTION"),
        ({"QSTUDIO_ALLOW_DOCKER_IN_PRODUCTION": "1", "QSTUDIO_DOCKER_SOCKET_ACK": settings.DOCKER_ACK}, "QSTUDIO_ALLOW_DOCKER_IN_PRODUCTION"),
        # Deploying workflows is not part of the desktop edition.
        ({"QSTUDIO_INSTANCES": "on"}, "QSTUDIO_INSTANCES"),
        # Closed in production (Phase 2.5).
        ({"QSTUDIO_CLAMD": "tcp://clamd.railway.internal:3310"}, "QSTUDIO_CLAMD"),
        ({"QSTUDIO_BUILD_FACTORY": "native"}, "QSTUDIO_BUILD_FACTORY"),
        # Safeguards that must not be switched off silently (Phase 2.5, item 6).
        ({"QSTUDIO_RATE_LIMITS": "off"}, "QSTUDIO_RATE_LIMITS"),
        ({"QSTUDIO_RATE_LIMIT_STORE": "memory"}, "QSTUDIO_RATE_LIMIT_STORE"),
        ({"QSTUDIO_RATE_LIMIT_AUTH": "ip=lots"}, "QSTUDIO_RATE_LIMIT_AUTH"),
        ({"QSTUDIO_HSTS_MAX_AGE": "0"}, "QSTUDIO_HSTS_MAX_AGE"),
        ({"QSTUDIO_BATTERIES": "off"}, "QSTUDIO_BATTERIES"),
        ({"QSTUDIO_PLATFORM_LOOPS": "off"}, "QSTUDIO_PLATFORM_LOOPS"),
        ({"QSTUDIO_PIPELINE": "fast"}, "QSTUDIO_PIPELINE"),
        ({"QSTUDIO_PROVENANCE_SIGNING_KEY": "not-a-key"}, "QSTUDIO_PROVENANCE_SIGNING_KEY"),
        ({"QSTUDIO_PROVENANCE_SIGNING_KEY": base64.b64encode(secrets.token_bytes(32)).decode()}, "QSTUDIO_PROVENANCE_SIGNING_KEY_ID"),
        ({"QSTUDIO_IBM_FAKE_BACKEND": "FakeBrisbane"}, "QSTUDIO_IBM_FAKE_BACKEND"),
        ({"QSTUDIO_SANDBOX": ""}, "QSTUDIO_SANDBOX"),
        ({"QSTUDIO_SANDBOX": "auto"}, "QSTUDIO_SANDBOX"),
        ({"QSTUDIO_ROLE": "everything"}, "QSTUDIO_ROLE"),
        ({"PORT": "http"}, "PORT"),
        ({"RAILWAY_DEPLOYMENT_DRAINING_SECONDS": "-5"}, "RAILWAY_DEPLOYMENT_DRAINING_SECONDS"),
    ],
)
def test_production_refuses(prod: dict[str, str], change: dict[str, str], expect: str) -> None:
    problems = validate({**prod, **change})
    assert expect in names(problems), problems
    with pytest.raises(SettingsError, match=re.escape(expect)):
        enforce(env={**prod, **change})


def test_a_private_network_supabase_stand_in_may_use_http(prod: dict[str, str]) -> None:
    """The production-like profile's Supabase stand-in runs on the private network (as the OIDC issuer did)."""
    assert validate({**prod, "QSTUDIO_SUPABASE_URL": "http://supabase.railway.internal:8080"}) == []


def test_oidc_stays_for_development_and_staging_only_warns(prod: dict[str, str]) -> None:
    """Closing OIDC in production does not delete it: development checks nothing, staging warns."""
    oidc = {"QSTUDIO_AUTH": "oidc", "QSTUDIO_OIDC_ISSUER": "https://login.qauliumai.test/realms/studio", "QSTUDIO_OIDC_AUDIENCE": "qstudio"}
    assert validate({"QSTUDIO_ENV": "development", **oidc}) == []
    staging = validate({**prod, **oidc, "QSTUDIO_ENV": "staging"})
    assert names(staging, WARNING) == {"QSTUDIO_AUTH"} and names(staging) == set()




def test_railway_variable_names_are_accepted(prod: dict[str, str]) -> None:
    env = {**prod, "DATABASE_URL": prod["QSTUDIO_DATABASE_URL"], "REDIS_URL": prod["QSTUDIO_REDIS_URL"], "QSTUDIO_DATABASE_URL": "", "QSTUDIO_REDIS_URL": ""}
    assert validate(env) == []
    filled = dict(env)
    assert settings.apply_aliases(filled) == ["QSTUDIO_DATABASE_URL", "QSTUDIO_REDIS_URL"]
    assert filled["QSTUDIO_DATABASE_URL"] == prod["QSTUDIO_DATABASE_URL"]


def test_railway_names_never_move_development_off_sqlite() -> None:
    env = {"DATABASE_URL": "postgresql://someone:else@db/x"}
    assert settings.apply_aliases(env) == []
    assert "QSTUDIO_DATABASE_URL" not in env


def test_docker_socket_is_refused_even_with_the_old_acknowledgement(prod: dict[str, str]) -> None:
    """Phase 2.5: nothing in production may use the Docker socket; the old override is refused, not honoured."""
    env = {**prod, "QSTUDIO_ALLOW_DOCKER_IN_PRODUCTION": "1", "QSTUDIO_DOCKER_SOCKET_ACK": settings.DOCKER_ACK, "QSTUDIO_INSTANCES_DRIVER": "local-docker"}
    assert {"QSTUDIO_ALLOW_DOCKER_IN_PRODUCTION"} <= names(validate(env))


def test_production_profile_files_pass(prod: dict[str, str]) -> None:
    """The committed production configs (instances) satisfy the rules."""
    env = {**prod, "QSTUDIO_INSTANCES_CONFIG": str(ROOT / "config/instances.production.yaml")}
    assert names(validate(env)) == set()


def test_optional_settings_are_warnings(prod: dict[str, str]) -> None:
    problems = validate({**prod, "QSTUDIO_ERROR_TRACKING_DSN": "https://key@errors.qauliumai.test/1", "QSTUDIO_LOG_JSON": "0"})
    assert names(problems) == set()
    assert names(problems, WARNING) == {"QSTUDIO_ERROR_TRACKING_DSN", "QSTUDIO_LOG_JSON"}
    dsn = next(p for p in problems if p.name == "QSTUDIO_ERROR_TRACKING_DSN")
    assert "no error-tracking SDK" in dsn.message


def test_key_strength() -> None:
    assert settings.key_strength_problem(base64.urlsafe_b64encode(secrets.token_bytes(32)).decode()) is None
    assert settings.key_strength_problem(base64.b64encode(secrets.token_bytes(32)).decode()) is None  # standard alphabet too
    assert "32" in (settings.key_strength_problem(base64.b64encode(secrets.token_bytes(24)).decode()) or "")


def test_seed_rows_refuse_production(monkeypatch: pytest.MonkeyPatch) -> None:
    class Store:
        def __init__(self, n: int) -> None:
            self.n = n

        def query(self, sql: str, args: tuple[Any, ...] = ()) -> list[dict[str, Any]]:
            assert args == ("seed-dev",)
            return [{"n": self.n if "projects" in sql else 0}]

    monkeypatch.setenv("QSTUDIO_ENV", "production")
    [p] = settings.check_database(Store(2))
    assert "seed-dev" in p.message and "2 projects" in p.message
    assert settings.check_database(Store(0)) == []
    monkeypatch.setenv("QSTUDIO_ENV", "development")
    assert settings.check_database(Store(5)) == []


def test_api_refuses_to_start_with_development_settings() -> None:
    """Importing the API (as uvicorn does) with QSTUDIO_ENV=production and dev settings exits with the one message."""
    env = {k: v for k, v in os.environ.items() if not k.startswith("QSTUDIO_")}
    env.update({"QSTUDIO_ENV": "production", "QSTUDIO_AUTH": "dev", "QSTUDIO_DB": os.environ["QSTUDIO_DB"]})
    res = subprocess.run([sys.executable, "-c", "import qstudio_api.main"], env=env, capture_output=True, text=True, timeout=300, cwd=ROOT)
    assert res.returncode != 0
    assert "refuses to start with QSTUDIO_ENV=production" in res.stderr
    assert "QSTUDIO_AUTH: is 'dev'" in res.stderr and "QSTUDIO_DB:" in res.stderr
    assert "Traceback" not in res.stderr


# -- every setting is declared -------------------------------------------------------------------------


def test_every_qstudio_variable_the_backend_reads_is_declared() -> None:
    found: dict[str, str] = {}
    for path in (ROOT / "backend").rglob("*.py"):
        if "/tests/" in path.as_posix():
            continue
        for name in re.findall(r"\bQSTUDIO_[A-Z0-9_]*[A-Z0-9]\b", path.read_text(encoding="utf-8")):
            found.setdefault(name, path.relative_to(ROOT).as_posix())
    missing = {n: f for n, f in found.items() if n not in settings.BY_NAME}
    assert not missing, f"declare these in backend/qstudio_api/qstudio_api/settings.py SETTINGS: {missing}"




# -- logs ----------------------------------------------------------------------------------------------


def test_json_logs_are_the_production_default_and_redact_secrets(monkeypatch: pytest.MonkeyPatch) -> None:
    from qstudio_api import telemetry

    monkeypatch.delenv("QSTUDIO_LOG_JSON", raising=False)
    monkeypatch.setenv("QSTUDIO_ENV", "production")
    assert telemetry.json_logs_on()
    monkeypatch.setenv("QSTUDIO_LOG_JSON", "0")
    assert not telemetry.json_logs_on()
    monkeypatch.setenv("QSTUDIO_ENV", "development")
    monkeypatch.delenv("QSTUDIO_LOG_JSON")
    assert not telemetry.json_logs_on()

    secret = "s3cr3t-" + secrets.token_hex(12)
    monkeypatch.setenv("QSTUDIO_S3_SECRET_KEY", secret)
    monkeypatch.setattr(telemetry, "_secrets", None)
    lines = [
        f"bucket call failed with key {secret}",
        'GET /api/v1/runs/1/log?token=eyJabc.def.ghi&x=1 HTTP/1.1" 200',
        "headers: Authorization: Bearer eyJhbGciOiJSUzI1NiJ9.payload.sig",
        "railway: Project-Access-Token: 0b5c3a71-aaaa-bbbb-cccc-000000000000",
        "connect postgresql://qstudio:hunter2hunter2hunter2@postgres:5432/q",
        "download ?X-Amz-Signature=abcdef0123456789&X-Amz-Credential=AKIA/xyz",
    ]
    fmt = telemetry.JsonFormatter()
    for line in lines:
        out = json.loads(fmt.format(logging.LogRecord("t", logging.INFO, __file__, 1, line, None, None)))["msg"]
        assert "[redacted]" in out
        for leaked in (secret, "eyJabc", "payload.sig", "0b5c3a71", "hunter2", "abcdef0123456789", "AKIA/xyz"):
            assert leaked not in out




def test_production_refuses_real_prices_without_a_payment_provider(prod: dict[str, str], monkeypatch: pytest.MonkeyPatch) -> None:
    """Phase 2.5 (answer Q9): batteries are spent, no money is charged; billing.beta false would claim real
    prices, and no payment provider is integrated."""
    from types import SimpleNamespace

    from qstudio_api import batteries

    assert "config/batteries.yaml billing.beta" not in names(validate(prod))  # the shipped file: beta prices
    monkeypatch.setattr(batteries, "config", lambda: SimpleNamespace(batteries={"billing": {"beta": False, "charge": True}}))
    assert "config/batteries.yaml billing.beta" in names(validate(prod))
