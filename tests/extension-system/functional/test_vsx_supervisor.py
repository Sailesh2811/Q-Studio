"""Supervisor tests: a tiny real Node script speaking the NDJSON protocol, plus the real host when it exists."""

from __future__ import annotations

import json
import shutil
import sys
import time
from pathlib import Path

import pytest
from qstudio_ext.vsx.supervisor import HostError, HostSupervisor, build_node_args, default_host_js, find_node
from vsxkit import JS_OK, build_vsix, make_manifest

REPO = Path(__file__).resolve().parents[3]
NODE = shutil.which("node")
pytestmark = pytest.mark.skipif(NODE is None, reason="node is not installed")

TINY = r"""
const rl = require('readline').createInterface({ input: process.stdin });
const out = (o) => process.stdout.write(JSON.stringify(o) + '\n');
let started = Date.now();
rl.on('line', (line) => {
  const m = JSON.parse(line);
  if (m.method === 'init') return out({ id: m.id, result: { hostVersion: 'tiny', apiVersion: '1', pid: process.pid, argv: process.execArgv } });
  if (m.method === 'ping') return out({ id: m.id, result: { pong: true, params: m.params } });
  if (m.method === 'notifyMe') { out({ method: 'log', params: { extension: 'x.y', level: 'info', text: 'hello' } }); return out({ id: m.id, result: {} }); }
  if (m.method === 'fail') return out({ id: m.id, error: { code: 'BAD_REQUEST', message: 'nope' } });
  if (m.method === 'slow') return;
  if (m.method === 'crash') process.exit(3);
  if (m.method === 'loadExtension') return out({ id: m.id, result: { id: m.params.id, activationEvents: [] } });
  if (m.method === 'shutdown') { out({ id: m.id, result: { ok: true } }); setTimeout(() => process.exit(0), 10); return; }
  out({ id: m.id, error: { code: 'BAD_REQUEST', message: 'unknown ' + m.method } });
});
"""


@pytest.fixture
def tiny(tmp_path):
    host_dir = tmp_path / "host"
    host_dir.mkdir()
    js = host_dir / "host.js"
    js.write_text(TINY)
    return js


def sup(tiny, tmp_path, **kw):
    kw.setdefault("workspace_root", tmp_path / "ws")
    kw.setdefault("storage_path", tmp_path / "store")
    (tmp_path / "ws").mkdir(exist_ok=True)
    (tmp_path / "store").mkdir(exist_ok=True)
    return HostSupervisor(host_js=tiny, node=NODE, backoff_base=0.01, request_timeout=5, **kw)


def test_start_ping_notifications_stop(tiny, tmp_path):
    notes = []
    s = sup(tiny, tmp_path, on_notification=lambda m, p: notes.append((m, p)))
    assert s.state == "stopped"
    r = s.start()
    assert r["hostVersion"] == "tiny" and s.state == "running" and s.pid
    assert "--permission" in r["argv"] and any(a.startswith("--max-old-space-size=") for a in r["argv"])
    assert s.request("ping", {"a": 1}) == {"pong": True, "params": {"a": 1}}
    s.request("notifyMe")
    deadline = time.time() + 3
    while not notes and time.time() < deadline:
        time.sleep(0.01)
    assert notes == [("log", {"extension": "x.y", "level": "info", "text": "hello"})]
    st = s.status()
    assert st["state"] == "running" and st["restarts"] == 0 and (st["memoryMb"] is None or st["memoryMb"] > 0)
    s.stop()
    assert s.state == "stopped" and s.pid is None


def test_error_response_and_timeout(tiny, tmp_path):
    s = sup(tiny, tmp_path)
    s.start()
    with pytest.raises(HostError) as ei:
        s.request("fail")
    assert ei.value.code == "BAD_REQUEST" and ei.value.message == "nope"
    t0 = time.time()
    with pytest.raises(HostError) as ei:
        s.request("slow", timeout=0.3)
    assert ei.value.code == "TIMEOUT" and time.time() - t0 < 3
    assert s.request("ping")["pong"], "the host is still usable after a timeout"
    s.stop()


def test_concurrent_requests_are_matched_by_id(tiny, tmp_path):
    from concurrent.futures import ThreadPoolExecutor
    s = sup(tiny, tmp_path)
    s.start()
    with ThreadPoolExecutor(8) as ex:
        res = list(ex.map(lambda i: s.request("ping", {"i": i})["params"]["i"], range(40)))
    assert res == list(range(40))
    s.stop()


def test_crash_then_restart_with_backoff_and_reload(tiny, tmp_path):
    s = sup(tiny, tmp_path)
    s.start()
    s.load_extension("a.b", tmp_path / "ext" / "a.b" / "1.0.0", {"name": "b"}, [])
    with pytest.raises(HostError) as ei:
        s.request("crash")
    assert ei.value.code in ("HOST_CRASHED", "HOST_STOPPED")
    deadline = time.time() + 3
    while s.state != "crashed" and time.time() < deadline:
        time.sleep(0.01)
    assert s.state == "crashed"
    assert s.request("ping")["pong"] and s.restarts == 1 and s.state == "running"
    assert s.loaded == ["a.b"]
    s.stop()


def test_restart_budget_exhausted(tiny, tmp_path):
    s = sup(tiny, tmp_path, restart_budget=2)
    s.start()
    for _ in range(5):
        try:
            s.request("crash")
        except HostError as exc:
            if exc.code == "RESTART_BUDGET_EXCEEDED":
                break
        deadline = time.time() + 3
        while s.state == "running" and time.time() < deadline:
            time.sleep(0.01)
    with pytest.raises(HostError) as ei:
        s.request("ping")
    assert ei.value.code == "RESTART_BUDGET_EXCEEDED" and s.state == "crashed"
    s.reset_budget()
    assert s.request("ping")["pong"]
    s.stop()


def test_request_without_start_starts_lazily_and_explicit_restart(tiny, tmp_path):
    s = sup(tiny, tmp_path)
    assert s.request("ping")["pong"]
    pid = s.pid
    s.restart()
    assert s.pid != pid and s.request("ping")["pong"]
    s.stop()


def test_missing_host_file_and_node(tmp_path, monkeypatch):
    s = HostSupervisor(host_js=tmp_path / "nope.js", node=NODE)
    with pytest.raises(HostError) as ei:
        s.start()
    assert ei.value.code == "HOST_MISSING"
    monkeypatch.setenv("PATH", str(tmp_path))
    monkeypatch.delenv("QSTUDIO_NODE", raising=False)
    with pytest.raises(HostError) as ei:
        find_node()
    assert ei.value.code == "NODE_MISSING" and "QSTUDIO_NODE" in ei.value.message
    monkeypatch.setenv("QSTUDIO_NODE", str(tmp_path / "missing-node.exe"))
    with pytest.raises(HostError) as ei:
        find_node()
    assert ei.value.code == "NODE_MISSING"
    monkeypatch.setenv("QSTUDIO_NODE", sys.executable)
    assert find_node() == sys.executable


def test_flags_follow_grants(tmp_path):
    host = tmp_path / "host" / "host.js"
    ws, st, ex = tmp_path / "ws", tmp_path / "st", tmp_path / "ext"
    base = build_node_args(host, extension_roots=[ex], workspace_root=ws, storage_path=st, permissions=set(), max_heap_mb=256)
    assert base[0] == "--permission" and "--max-old-space-size=256" in base and base[-1] == str(host)
    assert f"--allow-fs-write={st.resolve()}" in base
    assert not any(a.startswith("--allow-fs-write=") and str(ws.resolve()) in a for a in base), "workspace read-only by default"
    assert f"--allow-fs-read={ws.resolve()}" in base and f"--allow-fs-read={ex.resolve()}" in base
    assert "--allow-child-process" not in base and "--allow-addons" not in base and "--allow-net" not in base
    wide = build_node_args(host, extension_roots=[ex], workspace_root=ws, storage_path=st,
                           permissions={"process", "workspace.write", "network"})
    assert "--allow-child-process" in wide and f"--allow-fs-write={ws.resolve()}" in wide


def test_permission_flags_really_enforced_by_node(tiny, tmp_path):
    """Spawn a real node with our flags: reading outside the allowed roots must fail, child processes too."""
    probe = tiny.parent / "host.js"
    probe.write_text(r"""
const fs = require('fs'); const cp = require('child_process');
const rl = require('readline').createInterface({ input: process.stdin });
rl.on('line', (l) => { const m = JSON.parse(l);
  const o = (r) => process.stdout.write(JSON.stringify({ id: m.id, result: r }) + '\n');
  if (m.method === 'init') return o({});
  if (m.method === 'probe') {
    const res = {};
    for (const [k, f] of Object.entries({ readOutside: () => fs.readFileSync(m.params.outside, 'utf8'),
        readWs: () => fs.readFileSync(m.params.inside, 'utf8'), writeWs: () => fs.writeFileSync(m.params.inside, 'x'),
        writeStore: () => fs.writeFileSync(m.params.store, 'x'), spawn: () => cp.execFileSync(process.execPath, ['-v']) })) {
      try { f(); res[k] = 'ok'; } catch (e) { res[k] = e.code || e.message; } }
    return o(res); }
  if (m.method === 'shutdown') { o({ok:true}); setTimeout(() => process.exit(0), 10); } });
""")
    outside = tmp_path / "secret.txt"
    outside.write_text("s")
    ws = tmp_path / "ws"
    inside = ws / "f.txt"
    store = tmp_path / "store" / "s.txt"
    params = {"outside": str(outside), "inside": str(inside), "store": str(store)}
    s = sup(tiny, tmp_path)
    ws.mkdir(exist_ok=True)
    inside.write_text("in")
    s.start()
    r = s.request("probe", params)
    s.stop()
    assert r["readOutside"] == "ERR_ACCESS_DENIED" and r["readWs"] == "ok"
    assert r["writeWs"] == "ERR_ACCESS_DENIED" and r["writeStore"] == "ok" and r["spawn"] == "ERR_ACCESS_DENIED"
    s2 = sup(tiny, tmp_path)
    s2._granted_union = {"process", "workspace.write"}
    s2.start()
    r2 = s2.request("probe", params)
    s2.stop()
    assert r2["writeWs"] == "ok" and r2["spawn"] == "ok" and r2["readOutside"] == "ERR_ACCESS_DENIED"


def test_widening_grants_restarts_with_wider_flags(tiny, tmp_path):
    s = sup(tiny, tmp_path)
    s.start()
    first = s.pid
    s.load_extension("a.b", tmp_path / "e" / "a.b" / "1", {}, ["process"])
    assert s.pid != first and "process" in s._granted_union and s.request("ping")["pong"]
    s.stop()


# ---------------------------------------------------------------- the real host

HOST = default_host_js()


@pytest.mark.skipif(not HOST.is_file(), reason="vscode-host/host.js not present")
def test_real_host_end_to_end(tmp_path):
    from qstudio_ext.vsx.store import VsxStore
    store = VsxStore(tmp_path / "cfg")
    js = ("const vscode = require('vscode');\nexports.activate = (c) => {\n"
          " vscode.commands.registerCommand('demo.add', (a, b) => a + b);\n};\n")
    p = tmp_path / "d.vsix"
    p.write_bytes(build_vsix(make_manifest(activationEvents=["onStartupFinished"],
                                           contributes={"commands": [{"command": "demo.add", "title": "Add"}]}), js=js))
    store.install_file(p)
    ws = tmp_path / "ws"
    ws.mkdir()
    s = HostSupervisor(host_js=HOST, workspace_root=ws, storage_path=store.root / "storage",
                       extension_roots=[store.root / "extensions"], start_timeout=30, request_timeout=30)
    try:
        init = s.start()
        assert "hostVersion" in init and s.state == "running"
        e = store.state()["acme.demo"]
        mf = store.manifest("acme.demo")
        res = s.load_extension("acme.demo", store.ext_dir("acme.demo", e["version"]), mf.raw, [])
        assert res["id"] == "acme.demo"
        act = s.request("activate", {"id": "acme.demo", "reason": "test"})
        assert act["activated"] is True
        assert s.request("executeCommand", {"command": "demo.add", "args": [2, 3]})["value"] == 5
        assert s.status()["loaded"] == ["acme.demo"]
        with pytest.raises(HostError) as ei:
            s.request("executeCommand", {"command": "no.such.command", "args": []})
        assert ei.value.code in ("BAD_REQUEST", "INTERNAL", "NOT_LOADED")
    finally:
        s.stop()
    assert s.state == "stopped"
    json.dumps(s.status())
