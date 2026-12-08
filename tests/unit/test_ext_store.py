"""Installing, updating, rolling back and removing extensions, and their service processes (spec §1.2, §1.5, §9)."""

from __future__ import annotations

import json
import subprocess
import sys
import textwrap
import threading
import time
from pathlib import Path

import pytest
from extkit import folder, qext, signing  # noqa: F401

from qstudio_ext import package
from qstudio_ext.service import ServiceError, Supervisor
from qstudio_ext.store import Activation, Store, StoreError

ROOT = Path(__file__).resolve().parents[2]


@pytest.fixture
def store(tmp_path: Path) -> Store:
    return Store(tmp_path / "exts")


def install(store: Store, data: bytes, granted: list[str] | None = None, **kw: object) -> dict:
    handle, pkg = store.receive(data)
    return store.install(store.incoming(handle), granted=granted if granted is not None else pkg.manifest.permissions, **kw)  # type: ignore[arg-type]


def test_install_needs_consent_and_a_trusted_signature(tmp_path: Path, store: Store, signing: bytes) -> None:
    data = qext(tmp_path / "p", signing, permissions=["workflow.read", "engine.run"])
    _, pkg = store.receive(data)
    assert store.plan(pkg)["new_permissions"] == ["workflow.read", "engine.run"]
    with pytest.raises(StoreError) as e:
        store.install(pkg, granted=["workflow.read"])
    assert e.value.code == "consent" and "engine.run" in str(e.value)
    entry = store.install(pkg, granted=["workflow.read", "engine.run"])
    assert entry["version"] == "1.0.0" and entry["signed_by"] and entry["granted"] == ["engine.run", "workflow.read"]
    unsigned = package.read(qext(tmp_path / "u", None, ext_id="acme.other"))
    with pytest.raises(StoreError, match="unsigned; only signed extensions"):
        store.install(unsigned, granted=["workflow.read"])
    assert store.install(unsigned, granted=["workflow.read"], developer_mode=True)["signed_by"] is None


def test_update_keeps_the_previous_version_and_the_data(tmp_path: Path, store: Store, signing: bytes) -> None:
    install(store, qext(tmp_path / "1", signing, version="1.0.0"))
    (store.data_folder("acme.tools") / "notes.txt").write_text("mine")
    new_cmds = [{"id": "acme.tools.hello", "title": "Say hello again", "run": {"kind": "service", "function": "acme_svc.main:hello"}},
                {"id": "acme.tools.open", "title": "Open the panel", "run": {"kind": "openView", "view": "acme.tools.main"}},
                {"id": "acme.tools.extra", "title": "New in 1.1", "run": {"kind": "openView", "view": "acme.tools.main"}}]
    entry = install(store, qext(tmp_path / "2", signing, version="1.1.0", commands=new_cmds))
    assert (entry["version"], entry["previous"]) == ("1.1.0", "1.0.0")
    assert sorted(p.name for p in (store.root / "packages" / "acme.tools").iterdir()) == ["1.0.0", "1.1.0"]
    assert (store.data_folder("acme.tools") / "notes.txt").read_text() == "mine"
    assert [c["title"] for c in store.manifest("acme.tools").contributes["commands"]] == ["Say hello again", "Open the panel", "New in 1.1"]
    # A third version drops the oldest from disk.
    install(store, qext(tmp_path / "3", signing, version="1.2.0"))
    assert sorted(p.name for p in (store.root / "packages" / "acme.tools").iterdir()) == ["1.1.0", "1.2.0"]
    assert store.rollback("acme.tools")["version"] == "1.1.0"


def test_downgrade_and_same_version_need_saying_so(tmp_path: Path, store: Store, signing: bytes) -> None:
    install(store, qext(tmp_path / "2", signing, version="2.0.0"))
    with pytest.raises(StoreError) as e:
        install(store, qext(tmp_path / "1", signing, version="1.0.0"))
    assert e.value.code == "downgrade"
    with pytest.raises(StoreError) as e:
        install(store, qext(tmp_path / "2b", signing, version="2.0.0"))
    assert e.value.code == "same_version"
    assert install(store, qext(tmp_path / "1b", signing, version="1.0.0"), allow_downgrade=True)["version"] == "1.0.0"


def test_dependencies_are_resolved_and_protected(tmp_path: Path, store: Store, signing: bytes) -> None:
    needs = {"dependencies": {"extensions": {"acme.base": "^1.2"}}}
    b = qext(tmp_path / "b", signing, ext_id="acme.user", extra=needs)
    with pytest.raises(StoreError, match="needs acme.base \\^1.2: install it first"):
        install(store, b)
    install(store, qext(tmp_path / "a1", signing, ext_id="acme.base", version="1.1.0"))
    with pytest.raises(StoreError, match="1.1.0 is installed"):
        install(store, b)
    install(store, qext(tmp_path / "a2", signing, ext_id="acme.base", version="1.3.0"))
    install(store, b)
    with pytest.raises(StoreError, match="acme.user need"):
        store.uninstall("acme.base")
    with pytest.raises(StoreError, match="acme.user need"):
        store.set_enabled("acme.base", False)


def test_a_failed_activation_keeps_the_previous_version(tmp_path: Path, store: Store, signing: bytes) -> None:
    sup = Supervisor(store)
    act = Activation(check=lambda i, f, m: sup.activate_check(i, f, m))
    install(store, qext(tmp_path / "1", signing, version="1.0.0"), activation=act)
    with pytest.raises(StoreError) as e:
        install(store, qext(tmp_path / "2", signing, version="1.1.0", activate_fails=True), activation=act)
    assert e.value.code == "activation" and "missing calibration file" in str(e.value) and "1.0.0 stays installed" in str(e.value)
    assert store.installed()["acme.tools"]["version"] == "1.0.0"
    assert sorted(p.name for p in (store.root / "packages" / "acme.tools").iterdir()) == ["1.0.0"]


def test_uninstall_removes_contributions_and_keeps_data_unless_asked(tmp_path: Path, store: Store, signing: bytes) -> None:
    install(store, qext(tmp_path / "1", signing))
    (store.data_folder("acme.tools") / "x").write_text("1")
    store.uninstall("acme.tools")
    assert "acme.tools" not in store.installed() and not (store.root / "packages" / "acme.tools").exists()
    assert (store.root / "data" / "acme.tools" / "x").exists()
    install(store, qext(tmp_path / "2", signing))
    store.uninstall("acme.tools", remove_data=True)
    assert not (store.root / "data" / "acme.tools").exists()


def test_killing_the_process_mid_install_leaves_the_previous_state(tmp_path: Path, store: Store, signing: bytes) -> None:
    install(store, qext(tmp_path / "1", signing, version="1.0.0"))
    before = json.loads((store.root / "state.json").read_text())
    handle, _ = store.receive(qext(tmp_path / "2", signing, version="2.0.0"))
    keys = [{"key_id": k.key_id, "publisher": k.publisher, "public_key": __import__("base64").b64encode(k.public_key).decode()} for k in __import__("qstudio_ext.trust", fromlist=["trusted"]).trusted()]
    script = textwrap.dedent(f"""
        import os, base64
        from pathlib import Path
        from qstudio_ext import trust
        from qstudio_ext.store import Store, Activation
        trust.use_keys([trust.Key(k["key_id"], k["publisher"], base64.b64decode(k["public_key"])) for k in {keys!r}])
        s = Store(Path({str(store.root)!r}))
        # The process is killed after the new version is unpacked and moved into place, before the switch.
        s.install(s.incoming({handle!r}), granted=["workflow.read"], activation=Activation(check=lambda *a: os._exit(9)))
    """)
    res = subprocess.run([sys.executable, "-c", script], capture_output=True, text=True, timeout=120)
    assert res.returncode == 9, res.stderr
    assert (store.root / "journal.json").exists() and (store.root / "packages" / "acme.tools" / "2.0.0").exists()
    done = Store(store.root).recover()
    assert any("undid an interrupted update" in d for d in done)
    assert json.loads((store.root / "state.json").read_text()) == before
    assert sorted(p.name for p in (store.root / "packages" / "acme.tools").iterdir()) == ["1.0.0"]
    assert not (store.root / "journal.json").exists()


def test_two_installs_at_once_run_one_after_the_other(tmp_path: Path, store: Store, signing: bytes) -> None:
    pkgs = [store.incoming(store.receive(qext(tmp_path / str(i), signing, ext_id=f"acme.t{i}"))[0]) for i in range(2)]
    inside: list[str] = []
    overlap: list[bool] = []

    def slow(ext_id: str, *_: object) -> None:
        overlap.append(bool(inside))
        inside.append(ext_id)
        time.sleep(0.3)
        inside.remove(ext_id)

    threads = [threading.Thread(target=store.install, args=(p,), kwargs={"granted": ["workflow.read"], "activation": Activation(check=slow)}) for p in pkgs]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    assert overlap == [False, False]
    assert set(store.installed()) == {"acme.t0", "acme.t1"}  # neither write lost the other


def test_a_second_process_waits_for_the_lock(tmp_path: Path, store: Store) -> None:
    script = f"import time\nfrom pathlib import Path\nfrom qstudio_ext.store import Store\ns = Store(Path({str(store.root)!r}))\nwith s.locked():\n    print('held', flush=True)\n    time.sleep(1.5)\n"
    proc = subprocess.Popen([sys.executable, "-c", script], stdout=subprocess.PIPE, text=True)
    assert proc.stdout.readline().strip() == "held"
    t = time.monotonic()
    with store.locked():
        waited = time.monotonic() - t
    proc.wait(30)
    assert waited > 0.5
    with pytest.raises(StoreError) as e:
        proc2 = subprocess.Popen([sys.executable, "-c", script], stdout=subprocess.PIPE, text=True)
        proc2.stdout.readline()
        with store.locked(timeout_s=0.2):
            pass
    proc2.wait(30)
    assert e.value.code == "busy"


# -- the service processes ---------------------------------------------------------------------------------


def test_a_service_call_runs_in_its_own_process_and_returns_its_logs(tmp_path: Path, store: Store, signing: bytes) -> None:
    import os

    install(store, qext(tmp_path / "1", signing))
    sup = Supervisor(store)
    try:
        out = sup.call("acme.tools", "acme_svc.main:hello", {"x": 1})
        assert out["value"]["echo"] == {"x": 1} and out["value"]["pid"] != os.getpid()
        assert out["logs"][0]["text"] == "hello from acme.tools"
        with pytest.raises(ServiceError) as e:
            sup.call("acme.tools", "acme_svc.main:nope", None)
        assert e.value.code == "error" and "nope" in str(e.value)
        assert sup.call("acme.tools", "acme_svc.main:hello", 2)["value"]["pid"] == out["value"]["pid"]  # the error did not end it
    finally:
        sup.stop_all()


def test_a_crashing_extension_is_restarted_then_stopped(tmp_path: Path, store: Store, signing: bytes) -> None:
    install(store, qext(tmp_path / "1", signing))
    sup = Supervisor(store)
    try:
        for _ in range(2):
            with pytest.raises(ServiceError) as e:
                sup.call("acme.tools", "acme_svc.main:crash", None)
            assert e.value.code == "stopped" and "exit code 3" in str(e.value)
            assert sup.call("acme.tools", "acme_svc.main:hello", None)["value"]["echo"] is None  # restarted
        with pytest.raises(ServiceError):
            sup.call("acme.tools", "acme_svc.main:crash", None)
        deadline = time.time() + 5
        while store.installed()["acme.tools"]["status"] != "crashed" and time.time() < deadline:
            time.sleep(0.05)
        assert store.installed()["acme.tools"]["status"] == "crashed"
        with pytest.raises(ServiceError) as e:
            sup.call("acme.tools", "acme_svc.main:hello", None)
        assert e.value.code == "crashed"
    finally:
        sup.stop_all()


def test_a_hanging_call_is_stopped(tmp_path: Path, store: Store, signing: bytes) -> None:
    install(store, qext(tmp_path / "1", signing))
    sup = Supervisor(store)
    try:
        with pytest.raises(ServiceError) as e:
            sup.call("acme.tools", "acme_svc.main:hang", None, timeout_s=1)
        assert e.value.code == "timeout"
        assert sup.call("acme.tools", "acme_svc.main:hello", None)["value"]["echo"] is None
    finally:
        sup.stop_all()


def test_sdk_calls_need_their_permission(tmp_path: Path, store: Store, signing: bytes) -> None:
    install(store, qext(tmp_path / "1", signing, ext_id="acme.noperm", permissions=["workflow.read"]))
    install(store, qext(tmp_path / "2", signing, ext_id="acme.perm", permissions=["engine.run"]))
    sup = Supervisor(store)
    try:
        with pytest.raises(ServiceError, match="engine.run needs the permission 'engine.run'"):
            sup.call("acme.noperm", "acme_svc.main:ghz_counts", None)
        counts = sup.call("acme.perm", "acme_svc.main:ghz_counts", None)["value"]
        assert set(counts) <= {"00", "11"} and sum(counts.values()) == 200  # a real MENOS run: Bell outcomes only
    finally:
        sup.stop_all()


def test_extension_data_survives_an_update_through_the_service(tmp_path: Path, store: Store, signing: bytes) -> None:
    install(store, qext(tmp_path / "1", signing, version="1.0.0"))
    sup = Supervisor(store)
    try:
        sup.call("acme.tools", "acme_svc.main:write_data", "kept across updates")
        install(store, qext(tmp_path / "2", signing, version="1.1.0"))
        sup.stop("acme.tools")
        out = sup.call("acme.tools", "acme_svc.main:hello", None)
        assert out["value"]["version"] == "1.1.0"
        assert sup.call("acme.tools", "acme_svc.main:read_data", None)["value"] == "kept across updates"
    finally:
        sup.stop_all()
