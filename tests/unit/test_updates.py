"""Studio updates and the extension registry against a real registry made by scripts/publish.py (spec §1.5.1, §2)."""

from __future__ import annotations

import functools
import http.server
import json
import sys
import threading
from pathlib import Path
from typing import Any

import pytest
from extkit import folder, make_key

from qstudio_ext import trust
from qstudio_ext.registry import RegistryError, download, extension_index, studio_release
from qstudio_ext.store import Store
from qstudio_ext.updates import Updater, platform_key

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "scripts"))
import publish  # noqa: E402
import serve_registry  # noqa: E402


@pytest.fixture
def key(tmp_path: Path) -> Any:
    pem, k = make_key(tmp_path)
    trust.use_keys([k])
    (tmp_path / "pub.pem").write_bytes(pem)
    yield tmp_path / "pub.pem"
    trust.use_keys(None)


def installer(tmp: Path, version: str, size: int = 300_000) -> Path:
    p = tmp / f"qaulium-studio_{version}_amd64.deb"
    p.write_bytes(bytes((i * 7 + len(version)) % 251 for i in range(size)))
    return p


def publish_release(tmp: Path, key: Path, version: str, *, channel: str = "stable", extensions: list[Path] | None = None, minimum: str | None = None) -> Path:
    out = tmp / "registry"
    notes = tmp / "notes.md"
    notes.write_text(f"## {version}\n- better things\n")
    args = ["--key", str(key), "--out", str(out), "--channel", channel, "--version", version, "--notes", str(notes), "--installer", str(installer(tmp, version))]
    if minimum:
        args += ["--minimum-supported", minimum]
    for e in extensions or []:
        args += ["--extension", str(e)]
    assert publish.main(args) == 0
    return out


class Registry:
    def __init__(self, root: Path) -> None:
        self.requests: list[dict[str, str]] = []
        owner = self

        class H(serve_registry.Handler):
            def send_head(self):  # type: ignore[no-untyped-def]
                owner.requests.append({"path": self.path, **{k.lower(): v for k, v in self.headers.items()}})
                return super().send_head()

            def log_message(self, *a: object) -> None:
                pass

        self.srv = http.server.ThreadingHTTPServer(("127.0.0.1", 0), functools.partial(H, directory=str(root)))
        self.url = f"http://127.0.0.1:{self.srv.server_address[1]}/"
        threading.Thread(target=self.srv.serve_forever, daemon=True).start()

    def close(self) -> None:
        self.srv.shutdown()


def settings(url: str, **over: Any) -> Any:
    v = {"network.update_url": url, "network.update_checks": True, "network.registry_browsing": True, "updates.channel": "stable", "updates.check_interval_hours": 24, "updates.skipped_version": "", **over}
    return lambda: v


def test_a_newer_release_is_found_with_its_verified_installer(tmp_path: Path, key: Path) -> None:
    reg = publish_release(tmp_path, key, "0.9.1", minimum="0.9.0")
    up = Updater(tmp_path / "updates", settings(reg.as_uri()), studio_version="0.9.0-beta.1")
    out = up.check()
    s = out["studio"]
    assert s["newer"] and s["version"] == "0.9.1" and s["below_minimum"] and "better things" in s["notes"] and not out["errors"]
    if platform_key() == "linux-x64-deb":
        path = up.download_studio()
        assert path.read_bytes() == installer(tmp_path, "0.9.1").read_bytes() and up.progress["state"] == "verified"


def test_skipping_and_being_up_to_date(tmp_path: Path, key: Path) -> None:
    reg = publish_release(tmp_path, key, "0.9.1")
    assert Updater(tmp_path / "u1", settings(reg.as_uri(), **{"updates.skipped_version": "0.9.1"}), studio_version="0.9.0").check()["studio"]["skipped"] is True
    assert Updater(tmp_path / "u2", settings(reg.as_uri()), studio_version="0.9.1").check()["studio"]["newer"] is False
    assert Updater(tmp_path / "u3", settings(reg.as_uri()), studio_version="1.0.0").check()["studio"]["newer"] is False


def test_off_without_an_address_or_with_checks_off(tmp_path: Path) -> None:
    up = Updater(tmp_path / "u", settings(""))
    assert "no update address" in up.status()["off"] and not up.due()
    with pytest.raises(RegistryError) as e:
        up.check()
    assert e.value.code == "off"
    assert "switched off" in Updater(tmp_path / "v", settings("https://x.example", **{"network.update_checks": False})).status()["off"]
    with pytest.raises(RegistryError) as e:
        Updater(tmp_path / "w", settings("http://updates.example.org/")).check()
    assert e.value.code == "address"


def test_tampered_or_foreign_documents_are_refused(tmp_path: Path, key: Path) -> None:
    reg = publish_release(tmp_path, key, "0.9.1")
    doc = json.loads((reg / "stable" / "studio.json").read_text())
    doc["signed"]["latest"]["version"] = "9.9.9"
    (reg / "stable" / "studio.json").write_text(json.dumps(doc))
    with pytest.raises(RegistryError, match="does not match the document"):
        studio_release(reg.as_uri(), "stable")
    other, _ = make_key(tmp_path / "other" if (tmp_path / "other").mkdir() is None else tmp_path)
    reg2 = publish_release(tmp_path / "b" if (tmp_path / "b").mkdir() is None else tmp_path, tmp_path / "pub.pem", "0.9.2")
    (tmp_path / "evil.pem").write_bytes(other)
    publish.main(["--key", str(tmp_path / "evil.pem"), "--out", str(reg2), "--version", "0.9.3", "--installer", str(installer(tmp_path, "0.9.3"))])
    with pytest.raises(RegistryError, match="does not trust"):
        studio_release(reg2.as_uri(), "stable")
    up = Updater(tmp_path / "u", settings(reg2.as_uri()))
    out = up.check()
    assert out["studio"] is None and out["errors"][0]["code"] == "signature"


def test_downloads_resume_check_their_hash_and_space(tmp_path: Path, key: Path) -> None:
    reg = publish_release(tmp_path, key, "0.9.1")
    srv = Registry(reg)
    try:
        art = studio_release(srv.url, "stable")["latest"]["artifacts"][0]
        url = srv.url + art["url"]
        dest = tmp_path / "dl" / "x.deb"
        full = (reg / art["url"]).read_bytes()
        # Interrupted: a third arrived; the next attempt asks for the rest only.
        dest.parent.mkdir()
        (dest.parent / "x.deb.part").write_bytes(full[: len(full) // 3])
        download(url, dest, size=art["size"], sha256=art["sha256"])
        assert dest.read_bytes() == full
        assert any(r.get("range") == f"bytes={len(full) // 3}-" for r in srv.requests)
        # No request says who or where the person is.
        for r in srv.requests:
            assert r["user-agent"] == "QauliumStudio-Updater" and "cookie" not in r and "authorization" not in r
        # A wrong hash: nothing kept.
        bad = tmp_path / "dl" / "bad.deb"
        with pytest.raises(RegistryError) as e:
            download(url, bad, size=art["size"], sha256="0" * 64)
        assert e.value.code == "hash" and not bad.exists() and not (tmp_path / "dl" / "bad.deb.part").exists()
        # Not enough space: refused before downloading.
        with pytest.raises(RegistryError) as e:
            download(url, tmp_path / "dl" / "y.deb", size=art["size"], sha256=art["sha256"], free_bytes=lambda p: 1000)
        assert e.value.code == "space"
        # A server that sends more than the manifest says: refused.
        with pytest.raises(RegistryError) as e:
            download(url, tmp_path / "dl" / "z.deb", size=art["size"] - 10, sha256=art["sha256"])
        assert e.value.code == "size"
    finally:
        srv.close()


def test_extension_updates_and_compatibility_with_the_new_studio(tmp_path: Path, key: Path) -> None:
    pem = key.read_bytes()
    store = Store(tmp_path / "exts")
    from qstudio_ext import package

    old = package.read(package.build(folder(tmp_path / "v1", ext_id="acme.tools", version="1.0.0", python=False, extra={"engines": {"qaulium-studio": ">=0.9.0-beta.1 <0.10"}}), private_key_pem=pem))
    store.install(old, granted=old.manifest.permissions)
    v11 = folder(tmp_path / "v11", ext_id="acme.tools", version="1.1.0", python=False, extra={"engines": {"qaulium-studio": ">=0.9.0-beta.1 <0.10"}})
    v20 = folder(tmp_path / "v20", ext_id="acme.tools", version="2.0.0", python=False, extra={"engines": {"qaulium-studio": ">=1.0.0"}})
    reg = publish_release(tmp_path, key, "1.0.0", extensions=[v11, v20])
    index = extension_index(reg.as_uri(), "stable")
    assert [v["version"] for v in index["extensions"][0]["versions"]] == ["1.1.0", "2.0.0"]
    up = Updater(tmp_path / "u", settings(reg.as_uri()), store, studio_version="0.9.0-beta.1")
    row = up.check()["extensions"][0]
    assert row["update"]["version"] == "1.1.0"  # 2.0.0 needs Studio 1.0
    assert row["incompatible_with_new_studio"] is True and row["update_for_new_studio"]["version"] == "2.0.0"


def test_install_goes_to_the_system_and_defers_to_apt(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    from qstudio_ext import updates

    up = Updater(tmp_path / "u", settings(""))
    deb = tmp_path / "s.deb"
    deb.write_bytes(b"x")
    monkeypatch.setattr(updates, "apt_origin", lambda: "500 https://apt.example stable/main amd64 Packages")
    cmd, why = up.install_command(deb)
    assert cmd is None and "system's updater" in why
    monkeypatch.setattr(updates, "apt_origin", lambda: None)
    monkeypatch.setattr(updates.os, "geteuid", lambda: 1000)
    monkeypatch.setattr(updates.shutil, "which", lambda n: "/usr/bin/pkexec" if n == "pkexec" else None)
    cmd, _ = up.install_command(deb)
    assert cmd == ["pkexec", "apt-get", "install", "-y", "--allow-downgrades", str(deb)]
    ran: list[list[str]] = []

    class R:
        returncode = 0
        stdout = stderr = ""

    out = up.install(deb, run=lambda c, **k: ran.append(c) or R())
    assert out["installed"] is True and ran == [cmd]
    monkeypatch.setattr(updates.shutil, "which", lambda n: None)
    cmd, why = up.install_command(deb)
    assert cmd is None and "sudo apt install" in why
