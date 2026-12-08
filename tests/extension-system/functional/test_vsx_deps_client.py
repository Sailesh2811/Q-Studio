"""Dependency resolution (pure logic over real candidate data) and the Open VSX client against a real local HTTP server."""

from __future__ import annotations

import pytest
from qstudio_ext.vsx import deps as D
from qstudio_ext.vsx.openvsx import (BadRequest, IntegrityError, NetworkError, NotFound, OpenVsxClient, TooLarge, split_id)
from vsxkit import build_vsix, make_manifest


def fetcher(table):
    from qstudio_ext.vsx.openvsx import NotFound as NF

    def fetch(eid, version=None):
        if eid not in table:
            raise NF(eid)
        v = table[eid]
        return D.Candidate(eid, v.get("version", "1.0.0"), v.get("engines", "*"), v.get("deps", []), v.get("pack", []),
                           v.get("alts", []))
    return fetch


def test_chain_order_dependencies_first():
    t = {"a.a": {"deps": ["b.b"]}, "b.b": {"deps": ["c.c"]}, "c.c": {}}
    plan = D.resolve_plan([("a.a", None)], {}, fetcher(t))
    assert plan.ids() == ["c.c", "b.b", "a.a"] and all(i.action == "install" for i in plan.items)
    assert plan.items[0].kind == "dependency" and plan.items[-1].kind == "root"


def test_diamond_installs_shared_once():
    t = {"top.t": {"deps": ["l.l", "r.r"]}, "l.l": {"deps": ["base.b"]}, "r.r": {"deps": ["base.b"]}, "base.b": {}}
    plan = D.resolve_plan([("top.t", None)], {}, fetcher(t))
    assert plan.ids().count("base.b") == 1 and plan.ids().index("base.b") < plan.ids().index("l.l")
    assert set(next(i for i in plan.items if i.id == "base.b").required_by) == {"l.l", "r.r"}


def test_installed_dependencies_are_skipped_or_enabled():
    t = {"a.a": {"deps": ["b.b", "c.c"]}}
    inst = {"b.b": {"version": "1.0.0", "enabled": True, "requires": []},
            "c.c": {"version": "1.0.0", "enabled": False, "requires": []}}
    plan = D.resolve_plan([("a.a", None)], inst, fetcher(t))
    acts = {i.id: i.action for i in plan.items}
    assert acts == {"b.b": "present", "c.c": "enable", "a.a": "install"}


def test_cycles_detected():
    t = {"a.a": {"deps": ["b.b"]}, "b.b": {"deps": ["c.c"]}, "c.c": {"deps": ["a.a"]}}
    with pytest.raises(D.DependencyCycle) as ei:
        D.resolve_plan([("a.a", None)], {}, fetcher(t))
    assert ei.value.extra["cycle"] == ["a.a", "b.b", "c.c", "a.a"]


def test_pack_cycle_detected():
    t = {"p.p": {"pack": ["q.q"]}, "q.q": {"pack": ["p.p"]}}
    with pytest.raises(D.DependencyCycle):
        D.resolve_plan([("p.p", None)], {}, fetcher(t))


def test_missing_dependency_names_requirer():
    with pytest.raises(D.DependencyMissing) as ei:
        D.resolve_plan([("a.a", None)], {}, fetcher({"a.a": {"deps": ["gone.x"]}}))
    assert ei.value.extra == {"id": "gone.x", "required_by": "a.a"}


def test_missing_root():
    with pytest.raises(D.DependencyMissing):
        D.resolve_plan([("nope.x", None)], {}, fetcher({}))


def test_conflicting_root_versions_and_engine_conflict():
    with pytest.raises(D.DependencyConflict):
        D.resolve_plan([("a.a", "1.0.0"), ("a.a", "2.0.0")], {}, fetcher({"a.a": {}}))
    with pytest.raises(D.DependencyConflict):
        D.resolve_plan([("a.a", None)], {}, fetcher({"a.a": {"engines": "^9.0.0"}}), "1.100.0")
    plan = D.resolve_plan([("a.a", None)], {}, fetcher({"a.a": {"version": "3.0.0", "engines": "^9.0.0",
                                                               "alts": [("2.0.0", "^9.0.0"), ("1.5.0", "^1.50.0")]}}), "1.100.0")
    assert plan.items[0].version == "1.5.0"


def test_pack_members_and_deps_together():
    t = {"pack.p": {"pack": ["m.one", "m.two"], "deps": ["core.c"]}, "m.one": {"deps": ["core.c"]}, "m.two": {}, "core.c": {}}
    plan = D.resolve_plan([("pack.p", None)], {}, fetcher(t))
    assert set(plan.ids()) == {"pack.p", "m.one", "m.two", "core.c"} and plan.ids()[-1] == "pack.p"
    assert next(i for i in plan.items if i.id == "m.two").kind == "pack"


STATE = {"base.b": {"enabled": True, "requires": []}, "mid.m": {"enabled": True, "requires": ["base.b"]},
         "top.t": {"enabled": False, "requires": ["mid.m"]}, "solo.s": {"enabled": True, "requires": []}}


def test_dependents_transitive_and_enabled_only():
    assert D.dependents_of("base.b", STATE) == ["mid.m", "top.t"]
    assert D.dependents_of("base.b", STATE, only_enabled=True) == ["mid.m"]
    assert D.dependents_of("solo.s", STATE) == [] and D.direct_dependents("base.b", STATE) == ["mid.m"]


def test_disable_uninstall_checks():
    with pytest.raises(D.HasDependents):
        D.disable_cascade("base.b", STATE, False)
    assert D.disable_cascade("base.b", STATE, True) == ["mid.m"]
    with pytest.raises(D.HasDependents) as ei:
        D.uninstall_check("base.b", STATE, False)
    assert ei.value.extra["dependents"] == ["mid.m", "top.t"]
    assert D.uninstall_check("solo.s", STATE, False) == []


def test_enable_closure_and_cycle_in_state():
    assert D.enable_closure("top.t", STATE) == ["top.t"]
    with pytest.raises(D.DependencyMissing):
        D.enable_closure("x.x", {"x.x": {"requires": ["y.y"]}})
    with pytest.raises(D.DependencyCycle):
        D.enable_closure("a.a", {"a.a": {"requires": ["b.b"]}, "b.b": {"requires": ["a.a"]}})
    assert D.newest(["1.0.0", "1.10.0", "1.2.0", "2.0.0-beta.1", "junk"]) == "1.10.0"


# ---------------------------------------------------------------- Open VSX client (real HTTP, local server)

def pub(reg, name="demo", version="1.0.0", **kw):
    return reg.add(build_vsix(make_manifest(name, "acme", version, **kw)))


def test_search_details_versions(registry, client):
    pub(registry, "markdownlint", categories=["Linters"], keywords=["markdown"])
    pub(registry, "other")
    r = client.search("markdown", sort_by="downloads", size=5)
    assert r["total"] == 1 and r["items"][0]["id"] == "acme.markdownlint"
    assert r["items"][0]["downloads"] == 10 and "Markdown" in r["items"][0]["studioCategories"]
    assert "sortBy=downloadCount" in registry.requests[-1]
    pub(registry, "markdownlint", "1.1.0")
    assert client.get_extension("acme.markdownlint")["version"] == "1.1.0"
    assert client.get_extension("Acme.MarkdownLint", "1.0.0")["version"] == "1.0.0"
    assert {v["version"] for v in client.versions("acme.markdownlint")} == {"1.0.0", "1.1.0"}
    d = client.get_extension("acme.markdownlint")
    assert client.readme(d).startswith("# readme.md") and client.changelog(d).startswith("# changelog")
    assert client.package_json(d)["name"] == "markdownlint"


def test_not_found_and_validation(registry, client):
    with pytest.raises(NotFound):
        client.get_extension("acme.ghost")
    for bad in ("nodot", "a.b/c", "../x.y", "a..b/../c", ""):
        with pytest.raises(BadRequest):
            split_id(bad)
    with pytest.raises(BadRequest):
        client.get_extension("acme.demo", "1.0/../../x")
    with pytest.raises(BadRequest):
        client.search("x", size=0)
    with pytest.raises(BadRequest):
        client.search("x", sort_by="nope")


def test_retries_on_5xx_and_429_then_succeeds(registry, client):
    pub(registry)
    registry.fail_next(503, 429, 500)
    d = client.get_extension("acme.demo")
    assert d["version"] == "1.0.0" and len(registry.requests) == 4


def test_gives_up_after_retries(registry):
    pub(registry)
    c = OpenVsxClient(registry.base, allow_insecure_loopback=True, backoff=0.0, retries=2)
    registry.fail_next(503, 503, 503, 503)
    with pytest.raises(NetworkError):
        c.get_extension("acme.demo")
    assert len(registry.requests) == 3
    c.close()


def test_connection_refused_is_network_error():
    c = OpenVsxClient("http://127.0.0.1:9/api", allow_insecure_loopback=True, backoff=0.0, retries=1, timeout=1)
    with pytest.raises(NetworkError):
        c.get_extension("a.b")


def test_download_streams_hash_and_atomic(registry, client, tmp_path):
    vs = build_vsix(make_manifest())
    registry.add(vs)
    d = client.get_extension("acme.demo")
    dl = client.download(d, tmp_path / "x" / "a.vsix")
    assert dl.path.read_bytes() == vs and dl.hash_verified and dl.size == len(vs)
    import hashlib
    assert dl.sha256 == hashlib.sha256(vs).hexdigest()
    assert not list((tmp_path / "x").glob("*.part"))


def test_download_follows_redirect_within_registry(registry, client, tmp_path):
    registry.add(build_vsix(make_manifest()))
    registry.redirect_files = True
    dl = client.download(client.get_extension("acme.demo"), tmp_path / "a.vsix")
    assert any("redir=1" in r for r in registry.requests) and dl.size > 0


def test_download_size_cap_and_hash_mismatch(registry, tmp_path):
    registry.add(build_vsix(make_manifest(), {"big.bin": b"0123456789" * 2000}))
    c = OpenVsxClient(registry.base, allow_insecure_loopback=True, max_download_bytes=500)
    with pytest.raises(TooLarge):
        c.download(c.get_extension("acme.demo"), tmp_path / "a.vsix")
    assert not list(tmp_path.glob("a.vsix*"))
    registry.corrupt_hash = True
    c2 = OpenVsxClient(registry.base, allow_insecure_loopback=True)
    with pytest.raises(IntegrityError):
        c2.download(c2.get_extension("acme.demo"), tmp_path / "b.vsix")
    assert not list(tmp_path.glob("b.vsix*"))


def test_only_https_and_registry_hosts(registry):
    with pytest.raises(NetworkError):
        OpenVsxClient("http://open-vsx.org/api")
    with pytest.raises(NetworkError):
        OpenVsxClient("https://evil.example.com/api")
    c = OpenVsxClient("https://open-vsx.org/api")
    for url in ("http://open-vsx.org/x", "https://evil.example.com/x", "ftp://open-vsx.org/x", "https://open-vsx.org.evil.com/x",
                "file:///etc/passwd"):
        with pytest.raises(NetworkError):
            c._check_url(url)
    c._check_url("https://openvsx.eclipsecontent.org/a/b.vsix")
    with pytest.raises(NetworkError):  # plain http to loopback is refused unless explicitly allowed
        OpenVsxClient(registry.base)


def test_redirect_to_foreign_host_refused(registry, client):
    import http.server
    import threading

    class H(http.server.BaseHTTPRequestHandler):
        def do_GET(self):
            self.send_response(302)
            self.send_header("Location", "https://evil.example.com/steal")
            self.send_header("Content-Length", "0")
            self.end_headers()

        def log_message(self, *a):
            pass

    srv = http.server.ThreadingHTTPServer(("127.0.0.1", 0), H)
    threading.Thread(target=lambda: srv.serve_forever(poll_interval=0.02), daemon=True).start()
    try:
        c = OpenVsxClient(f"http://127.0.0.1:{srv.server_address[1]}/api", allow_insecure_loopback=True)
        with pytest.raises(NetworkError):
            c.get_extension("a.b")
    finally:
        srv.shutdown()
        srv.server_close()
