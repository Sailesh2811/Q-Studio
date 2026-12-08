"""extensions/qaulium-git runs the real git program in temporary folders: export, commit, log, branches, refusals, push to a local bare repo."""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest

ROOT = Path(__file__).resolve().parents[2]
EXT = ROOT / "extensions" / "qaulium-git"
sys.path.insert(0, str(EXT / "python"))

pytestmark = pytest.mark.skipif(shutil.which("git") is None, reason="git is not installed")

from git_ext import main as g  # noqa: E402

GHZ = json.loads((ROOT / "templates" / "workflows" / "ghz-state.qstudio.json").read_text())["graph"]
WF = {"id": "w1", "name": "GHZ state", "graph": GHZ}


@pytest.fixture(autouse=True)
def home(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    h = tmp_path / "home"
    h.mkdir()
    for k in ("HOME", "USERPROFILE"):
        monkeypatch.setenv(k, str(h))
    monkeypatch.setenv("XDG_CONFIG_HOME", str(h / "xdg"))
    monkeypatch.setenv("APPDATA", str(h / "appdata"))
    for k in [k for k in os.environ if k.startswith("GIT_")]:
        monkeypatch.delenv(k)
    return h


@pytest.fixture
def data(tmp_path: Path) -> Path:
    d = tmp_path / "data"
    d.mkdir()
    return d


def identify(data: Path, repo: str = "r") -> None:
    p = g.repo_path(data, repo)
    for k, v in (("user.name", "Test Person"), ("user.email", "t@example.com")):
        subprocess.run(["git", "config", k, v], cwd=p, check=True)


def test_flow_init_export_commit_log_branches(data: Path) -> None:
    g.repo_init(data, "r")
    identify(data)
    out = g.export_workflow(data, "r", WF)
    assert "workflows/ghz-state-w1.json" in out["sections"][1]["text"]
    assert out["sections"][2]["text"] != "(nothing staged)"
    c = g.commit(data, "r", "first export")
    assert "first export" in c["sections"][0]["items"][0][1] and "Test Person" in c["sections"][0]["items"][1][1]
    assert g.log(data, "r", 5)["data"]["commits"][0][3] == "first export"
    with pytest.raises(g.GitError, match="nothing to commit"):
        g.commit(data, "r", "again")
    assert g.branch_create(data, "r", "feature/x")["data"]["current"] == "feature/x"
    assert g.branch_switch(data, "r", "main")["data"]["current"] == "main"
    assert set(g.branches(data, "r")["data"]["branches"]) == {"main", "feature/x"}
    assert g.log(data, "r", 10_000)["title"].startswith("Log (last 100")


def test_empty_log_and_export_is_deterministic(data: Path) -> None:
    g.repo_init(data, "r")
    assert g.log(data, "r")["data"]["commits"] == []
    g.export_workflow(data, "r", WF)
    f = g.repos_root(data) / "r" / "workflows" / "ghz-state-w1.json"
    first = f.read_bytes()
    g.export_workflow(data, "r", {**WF, "graph": json.loads(json.dumps(GHZ))})
    assert f.read_bytes() == first and first.endswith(b"\n") and b"\r" not in first
    text = first.decode()
    assert text == json.dumps(json.loads(text), sort_keys=True, indent=2, ensure_ascii=False) + "\n"


def test_missing_identity_gives_an_actionable_message(data: Path) -> None:
    g.repo_init(data, "r")
    g.export_workflow(data, "r", WF)
    with pytest.raises(g.GitError, match="git config --global user.name"):
        g.commit(data, "r", "msg")


@pytest.mark.parametrize("name", ["..", "../x", "a/b", "a\\b", "C:\\evil", "/abs", "C:/evil", "-x", ".hidden/..", "x..y", "a" * 80])
def test_repo_name_escapes_are_refused(data: Path, name: str) -> None:
    with pytest.raises(g.GitError):
        g.repo_init(data, name)


def _link(link: Path, target: Path) -> None:
    try:
        link.symlink_to(target, target_is_directory=True)
    except OSError:
        if os.name != "nt":
            raise
        subprocess.run(["cmd", "/c", "mklink", "/J", str(link), str(target)], check=True, capture_output=True)


def test_links_out_are_refused(data: Path, tmp_path: Path) -> None:
    outside = tmp_path / "outside"
    outside.mkdir()
    g.repos_root(data).mkdir(parents=True)
    _link(g.repos_root(data) / "evil", outside)
    with pytest.raises(g.GitError, match="link"):
        g.repo_init(data, "evil")
    g.repo_init(data, "r")
    _link(g.repos_root(data) / "r" / "workflows", outside)
    with pytest.raises(g.GitError, match="link"):
        g.export_workflow(data, "r", WF)
    assert list(outside.iterdir()) == []


@pytest.mark.parametrize("ref", ["-x", "--upload-pack=x", "a..b", "a b", "x.lock", "@{-1}", "a~1", "a^", "a:b", "a\\b", "", "/a", "a/", "a//b", "-c", "feat*"])
def test_malicious_refs_are_refused(data: Path, ref: str) -> None:
    g.repo_init(data, "r")
    with pytest.raises(g.GitError):
        g.branch_create(data, "r", ref)
    with pytest.raises(g.GitError):
        g.branch_switch(data, "r", ref)


@pytest.mark.parametrize("url", [
    "file:///etc/passwd", "ext::sh -c id", "fd::3", "git://h/r", "http://h/r.git", "/tmp/x", "C:\\x\\y", "../x", "-oProxyCommand=x", "ssh://-oProxyCommand=x/r",
    "https://user:tok@h/r.git", "https://tok@h/r.git", "ssh://u:pw@h/r", "git@-bad:r", "https://h/../x", "https://h/r with space", "https://h/r\nx", "transport::x",
])
def test_dangerous_remotes_are_refused(data: Path, url: str) -> None:
    g.repo_init(data, "r")
    with pytest.raises(g.GitError):
        g.remote_set(data, "r", url)


def test_good_remotes_and_credential_stripping(data: Path) -> None:
    g.repo_init(data, "r")
    for u in ("https://github.com/o/r.git", "git@github.com:o/r.git", "ssh://git@host:2222/o/r.git"):
        assert g.remote_set(data, "r", u)["sections"][0]["items"][0][1] == u
    assert g.strip_credentials("fatal: https://me:secret@h/x.git failed") == "fatal: https://h/x.git failed"
    assert "secret" not in g.strip_credentials("https://secret@h/x") and g.strip_credentials("ssh://git:pw@h/x") == "ssh://git@h/x"


def test_push_needs_network_and_a_remote_and_refuses_a_tampered_url(data: Path) -> None:
    g.repo_init(data, "r")
    with pytest.raises(PermissionError):
        g.push(data, "r", granted=set())
    with pytest.raises(g.GitError, match="no remote"):
        g.push(data, "r", granted={"network"})
    subprocess.run(["git", "remote", "add", "origin", "ext::sh -c touch pwned"], cwd=g.repo_path(data, "r"), check=True)
    with pytest.raises(g.GitError, match="spaces or control"):
        g.push(data, "r", granted={"network"})
    assert not (g.repo_path(data, "r") / "pwned").exists()


def test_push_to_a_local_bare_repo_only_with_the_test_switch(data: Path, tmp_path: Path) -> None:
    bare = tmp_path / "remotes" / "bare.git"
    bare.parent.mkdir()
    subprocess.run(["git", "init", "--bare", "-q", str(bare)], check=True)
    g.repo_init(data, "r")
    identify(data)
    g.export_workflow(data, "r", WF)
    g.commit(data, "r", "to push")
    with pytest.raises(g.GitError, match="only https"):  # production: a local path is refused
        g.remote_set(data, "r", str(bare))
    with pytest.raises(g.GitError, match="only allowed inside"):  # test switch: only inside the named folder
        g.remote_set(data, "r", str(bare), allow_local_under=tmp_path / "elsewhere")
    g.remote_set(data, "r", str(bare), allow_local_under=bare.parent)
    with pytest.raises(g.GitError, match="only https"):  # the commands never pass the switch
        g.push(data, "r", granted={"network"})
    out = g.push(data, "r", granted={"network"}, allow_local_under=bare.parent)
    assert out["title"] == "Pushed"
    shown = subprocess.run(["git", "log", "-1", "--format=%s", "main"], cwd=bare, capture_output=True, text=True, check=True).stdout
    assert "to push" in shown


def test_hooks_do_not_run(data: Path) -> None:
    g.repo_init(data, "r")
    identify(data)
    hook = g.repo_path(data, "r") / ".git" / "hooks" / "pre-commit"
    hook.parent.mkdir(exist_ok=True)
    hook.write_text("#!/bin/sh\necho x > hook-ran\nexit 1\n")
    hook.chmod(0o755)
    g.export_workflow(data, "r", WF)
    g.commit(data, "r", "m")
    assert not (g.repo_path(data, "r") / "hook-ran").exists()


def test_a_missing_git_is_explained(data: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(g.shutil, "which", lambda _n: None)
    with pytest.raises(g.GitError, match="Git is not installed"):
        g.repo_init(data, "r")


def test_command_permissions(data: Path) -> None:
    ctx = SimpleNamespace(data=data, granted={"workflow.read"})
    with pytest.raises(PermissionError):
        g.init(ctx, {})
    with pytest.raises(PermissionError):
        g.push_cmd(SimpleNamespace(data=data, granted={"project.files.write"}), {})


def test_manifest_is_clean_and_ui_in_sync() -> None:
    from qstudio_ext.manifest import parse

    files = {p.relative_to(EXT).as_posix() for p in EXT.rglob("*") if p.is_file() and "__pycache__" not in p.parts}
    m = parse(json.loads((EXT / "extension.json").read_text()), files=files)
    assert m.rejected == [] and m.warnings == []
    for f in ("client.js", "kit.js", "style.css"):
        assert (EXT / "ui" / f).read_bytes() == (ROOT / "extensions" / "_shared" / "ui" / f).read_bytes()


def test_installs_and_runs_through_the_supervisor(tmp_path: Path) -> None:
    from extkit import make_key

    from qstudio_ext import package, trust
    from qstudio_ext.service import Supervisor
    from qstudio_ext.store import Activation, Store

    pem, key = make_key(tmp_path)
    trust.use_keys([key])
    store = Store(tmp_path / "exts")
    sup = Supervisor(store)
    try:
        pkg = package.read(package.build(EXT, private_key_pem=pem))
        store.install(pkg, granted=pkg.manifest.permissions, activation=Activation(check=lambda i, f, m: sup.activate_check(i, f, m)))
        v: Any = sup.call("qaulium.git", "git_ext.main:init", {"repo": "e2e"})["value"]
        assert v["title"] == "Repository ready"
        v = sup.call("qaulium.git", "git_ext.main:export", {"repo": "e2e", "workflow": WF})["value"]
        assert v["data"]["file"] == "workflows/ghz-state-w1.json"
        assert sup.call("qaulium.git", "git_ext.main:log_cmd", {"repo": "e2e"})["value"]["data"]["commits"] == []
    finally:
        sup.stop_all()
        trust.use_keys(None)

@pytest.mark.parametrize("name", ["CON", "nul", "aux.txt", "lpt1", "COM1.x", "Prn"])
def test_windows_device_names_are_not_repository_names(tmp_path: Path, name: str) -> None:
    with pytest.raises(g.GitError):
        g.repo_path(tmp_path, name)


@pytest.mark.parametrize("url", ["https://example.com:99999/a/b.git", "ssh://git@example.com:0/a/b.git", "https://example.com:65536/a.git"])
def test_a_port_outside_the_range_is_refused(url: str) -> None:
    with pytest.raises(g.GitError):
        g.validate_remote(url)


def test_the_highest_valid_port_is_accepted() -> None:
    assert g.validate_remote("https://example.com:65535/a/b.git")[0].startswith("https://")

