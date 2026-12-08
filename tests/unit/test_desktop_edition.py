"""The desktop edition: settings come from settings.toml (never the environment), and the desktop server serves
the interface and the API on one loopback address."""

from __future__ import annotations

import re
import subprocess
import sys
from pathlib import Path

import pytest
import qstudio_config
from fastapi import Request
from fastapi.testclient import TestClient

ROOT = Path(__file__).resolve().parents[2]

#: The only backend files that touch the process environment, and why.
ENVIRONMENT_ALLOWED = {
    "backend/qstudio_config/qstudio_config/__init__.py": "use_process_environment(): the test suite only",
    "backend/qstudio_exec/qstudio_gomp_preload.py": "GLIBC_TUNABLES is read by glibc itself, before Python starts",
    "backend/qstudio_build_native/setup.py": "build tooling (mypyc), not the application",
    "backend/qstudio_api/qstudio_api/backup.py": "copies the environment for pg_dump's child process, without PGPASSWORD",
    "backend/qstudio_api/qstudio_api/migrate.py": "copies the environment for pg_dump's child process, without PGPASSWORD",
}


def test_the_backend_reads_no_environment_variables() -> None:
    files = subprocess.run(["git", "ls-files", "backend"], cwd=ROOT, capture_output=True, text=True, check=True).stdout.split()
    offenders = []
    for rel in files:
        if not rel.endswith(".py") or rel in ENVIRONMENT_ALLOWED:
            continue
        text = (ROOT / rel).read_text(encoding="utf-8")
        for n, line in enumerate(text.splitlines(), 1):
            if re.search(r"\bos\.(environ|getenv|putenv)\b|\bload_dotenv\b", line):
                offenders.append(f"{rel}:{n}: {line.strip()}")
    assert not offenders, "read settings with qstudio_config.environ instead:\n" + "\n".join(offenders)


def test_the_allowed_files_only_copy_or_pass_the_environment() -> None:
    for rel in ("backend/qstudio_api/qstudio_api/backup.py", "backend/qstudio_api/qstudio_api/migrate.py"):
        lines = [line for line in (ROOT / rel).read_text().splitlines() if "os.environ" in line]
        assert lines and all('if k != "PGPASSWORD"' in line for line in lines), rel


#: Functions that exist only on Linux/macOS; the desktop app also runs on Windows.
POSIX_ONLY = re.compile(r"\bos\.(uname|getuid|geteuid|getgid|getegid|fork|setsid|killpg|getpgid|sched_getaffinity|getloadavg|statvfs|sysconf)\b")
#: Code that never runs on Windows (none left since the platform's Linux-container runtime went).
POSIX_ALLOWED: set[str] = set()


def test_the_backend_uses_no_posix_only_os_functions() -> None:
    """Windows has no os.uname (the 0.9.0-beta.1 .exe stopped at start-up on it); use platform.node() and the like."""
    files = subprocess.run(["git", "ls-files", "backend"], cwd=ROOT, capture_output=True, text=True, check=True).stdout.split()
    offenders = []
    for rel in files:
        if not rel.endswith(".py") or rel in POSIX_ALLOWED or "/tests/" in rel:
            continue
        for n, line in enumerate((ROOT / rel).read_text(encoding="utf-8").splitlines(), 1):
            if POSIX_ONLY.search(line) and "hasattr(os" not in line:
                offenders.append(f"{rel}:{n}: {line.strip()}")
    assert not offenders, "these do not exist on Windows:\n" + "\n".join(offenders)


def test_no_dotenv_files_or_dependency() -> None:
    tracked = subprocess.run(["git", "ls-files"], cwd=ROOT, capture_output=True, text=True, check=True).stdout.split()
    assert not [f for f in tracked if Path(f).name.startswith(".env")]
    for pyproject in [ROOT / "pyproject.toml", *(ROOT / "backend").glob("*/pyproject.toml")]:
        assert "dotenv" not in pyproject.read_text(), pyproject


def test_settings_file_values_and_fixed_settings(tmp_path: Path) -> None:
    f = tmp_path / "settings.toml"
    f.write_text('QSTUDIO_MENOS_THREADS = 4\nQSTUDIO_AUTH = "dev"\nQSTUDIO_ENV = "production"\nQSTUDIO_SANDBOX = false\ntheme = "x"\n[components]\nmenos = true\n')
    values = qstudio_config.load_file(f)
    assert values == {"QSTUDIO_MENOS_THREADS": "4", "QSTUDIO_SANDBOX": "false"}
    assert qstudio_config.load_file(tmp_path / "missing.toml") == {}


def test_a_broken_settings_file_says_which_file(tmp_path: Path) -> None:
    f = tmp_path / "settings.toml"
    f.write_text("QSTUDIO_X = \n")
    with pytest.raises(qstudio_config.SettingsFileError, match=str(f).replace("\\", "\\\\")):
        qstudio_config.load_file(f)


def test_the_application_mapping_ignores_the_environment(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """Outside the test suite the mapping holds the file's values and the fixed ones; the environment is not read."""
    f = tmp_path / "settings.toml"
    f.write_text('QSTUDIO_MENOS_THREADS = "3"\n')
    monkeypatch.setenv("QSTUDIO_MENOS_THREADS", "99")
    monkeypatch.setenv("QSTUDIO_AUTH", "dev")
    app_settings = qstudio_config._Settings()  # noqa: SLF001 - a fresh, non-test instance
    app_settings.reload(f)
    assert app_settings.get("QSTUDIO_MENOS_THREADS") == "3"
    assert app_settings.get("QSTUDIO_AUTH") == "off" and app_settings.get("QSTUDIO_ENV") == "development"


def test_settings_path_per_platform(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(sys, "platform", "win32")
    assert qstudio_config.settings_path().parts[-4:] == ("AppData", "Roaming", "Qaulium Studio", "settings.toml")
    monkeypatch.setattr(sys, "platform", "linux")
    assert qstudio_config.settings_path().parts[-3:] == (".config", "qaulium-studio", "settings.toml")


# -- the desktop server ---------------------------------------------------------------------------------------


@pytest.fixture
def desktop(tmp_path: Path) -> TestClient:
    from qstudio_api.desktop import DesktopApp
    from qstudio_api.main import app

    (tmp_path / "assets").mkdir()
    (tmp_path / "index.html").write_text("<!doctype html><title>Qaulium Studio</title>")
    (tmp_path / "assets" / "app-1a2b.js").write_text("console.log(1)")
    return TestClient(DesktopApp(app, tmp_path))


def test_api_requests_lose_the_prefix(desktop: TestClient) -> None:
    r = desktop.get("/api/auth/config")
    assert r.status_code == 200 and r.json() == {"mode": "off"}
    me = desktop.get("/api/me").json()
    assert me["user"]["id"] == "local" and me["auth"] == "off"


def test_the_interface_and_its_routes_come_from_the_build(desktop: TestClient) -> None:
    assert "Qaulium Studio" in desktop.get("/").text
    assert "Qaulium Studio" in desktop.get("/projects/some/workflow").text  # the interface's own route
    asset = desktop.get("/assets/app-1a2b.js")
    assert asset.status_code == 200 and "immutable" in asset.headers["cache-control"]
    assert desktop.get("/../../etc/passwd").text.startswith("<!doctype html>")  # never outside the build


def test_every_response_carries_the_offline_policy(desktop: TestClient) -> None:
    from qstudio_api.desktop import CSP

    directives = dict(d.strip().split(" ", 1) for d in CSP.split(";") if d.strip())
    assert directives["default-src"] == "'self'" and directives["connect-src"] == "'self'" and directives["script-src"] == "'self'"
    assert "http" not in CSP  # no outside origin anywhere
    assert desktop.get("/").headers["content-security-policy"] == CSP


def test_the_ai_sign_in_and_deploy_routes_are_gone(desktop: TestClient) -> None:
    for method, path in [("POST", "/api/v1/assistant/chat"), ("GET", "/api/v1/aiden/settings"), ("GET", "/api/v1/instances"), ("POST", "/api/cli/device"), ("POST", "/api/auth/sign-out-everywhere"),
                         ("GET", "/api/v1/platform/config"), ("GET", "/api/v1/platform/resources"), ("GET", "/api/v1/platform/compute/services"), ("GET", "/api/s3/")]:
        assert desktop.request(method, path).status_code in (404, 405), path


def test_extension_views_name_the_address_the_browser_uses(tmp_path: Path) -> None:
    """Behind the desktop server (which strips /api), a view's content policy must still allow its own scripts."""
    from fastapi import FastAPI

    from qstudio_api.desktop import DesktopApp

    inner = FastAPI()

    @inner.get("/v1/echo")
    def echo(request: Request) -> dict[str, str]:
        return {"prefix": request.scope.get("qaulium_prefix", "")}

    (tmp_path / "index.html").write_text("<!doctype html>")
    assert TestClient(DesktopApp(inner, tmp_path)).get("/api/v1/echo").json() == {"prefix": "/api"}

