"""The .qext format and extension.json: what is accepted, what is refused and why (spec §1.3, §9 security)."""

from __future__ import annotations

import io
import json
import zipfile
from pathlib import Path

import pytest
from extkit import folder, make_key, qext, signing  # noqa: F401

from qstudio_ext import manifest, package, semver, trust
from qstudio_ext.package import PackageError


def test_a_signed_package_reads_back_with_its_manifest(tmp_path: Path, signing: bytes) -> None:
    data = qext(tmp_path, signing)
    pkg = package.read(data)
    assert pkg.manifest.id == "acme.tools" and pkg.signed_by is not None and pkg.signature_problem is None
    assert {"ui/index.html", "python/acme_svc/main.py", "README.md"} <= set(pkg.files)
    assert [c["id"] for c in pkg.manifest.contributes["commands"]] == ["acme.tools.hello", "acme.tools.open"]


def test_builds_are_deterministic(tmp_path: Path, signing: bytes) -> None:
    d = folder(tmp_path)
    assert package.build(d, private_key_pem=signing) == package.build(d, private_key_pem=signing)


def test_unsigned_and_unknown_keys_are_reported(tmp_path: Path, signing: bytes) -> None:
    assert package.read(qext(tmp_path / "a", None)).signature_problem == "unsigned"
    other_pem, _ = make_key(tmp_path)
    assert package.read(qext(tmp_path / "b", other_pem)).signature_problem == "signed with an unknown key"


def _rezip(data: bytes, change: dict[str, bytes | None], extra: list[tuple[zipfile.ZipInfo, bytes]] | None = None) -> bytes:
    src = zipfile.ZipFile(io.BytesIO(data))
    out = io.BytesIO()
    with zipfile.ZipFile(out, "w") as zf:
        for info in src.infolist():
            if info.filename in change:
                if change[info.filename] is not None:
                    zf.writestr(info, change[info.filename])
            else:
                zf.writestr(info, src.read(info.filename))
        for info, body in extra or []:
            zf.writestr(info, body)
    return out.getvalue()


def test_a_changed_file_is_caught_by_its_hash(tmp_path: Path, signing: bytes) -> None:
    data = _rezip(qext(tmp_path, signing), {"ui/index.html": b"<script>evil()</script>"})
    with pytest.raises(PackageError) as e:
        package.read(data)
    assert e.value.code == "hash"


def test_a_relisted_package_fails_its_signature(tmp_path: Path, signing: bytes) -> None:
    import hashlib

    data = qext(tmp_path, signing)
    body = b"<p>changed</p>"
    listing = zipfile.ZipFile(io.BytesIO(data)).read("CONTENTS.sha256").decode()
    lines = [f"{hashlib.sha256(body).hexdigest()}  ui/index.html" if line.endswith("  ui/index.html") else line for line in listing.splitlines()]
    tampered = _rezip(data, {"ui/index.html": body, "CONTENTS.sha256": ("\n".join(lines) + "\n").encode()})
    assert package.read(tampered).signature_problem == "the signature does not match the contents"


def test_an_added_file_is_refused(tmp_path: Path, signing: bytes) -> None:
    data = _rezip(qext(tmp_path, signing), {}, [(zipfile.ZipInfo("ui/extra.js"), b"1")])
    with pytest.raises(PackageError, match="not listed"):
        package.read(data)


@pytest.mark.parametrize("name", ["../evil.py", "/etc/passwd", "ui/../../x", "C:/x", "ui\\x.js"])
def test_paths_outside_the_folder_are_refused(tmp_path: Path, signing: bytes, name: str) -> None:
    data = _rezip(qext(tmp_path, signing), {}, [(zipfile.ZipInfo(name), b"x")])
    with pytest.raises(PackageError) as e:
        package.read(data)
    assert e.value.code == "path"


def test_links_are_refused(tmp_path: Path, signing: bytes) -> None:
    link = zipfile.ZipInfo("ui/link")
    link.external_attr = (0o120777) << 16
    with pytest.raises(PackageError) as e:
        package.read(_rezip(qext(tmp_path, signing), {}, [(link, b"/etc/passwd")]))
    assert e.value.code == "link"


def test_oversized_packages_are_refused(tmp_path: Path, signing: bytes, monkeypatch: pytest.MonkeyPatch) -> None:
    data = qext(tmp_path, signing)
    monkeypatch.setattr(package, "MAX_PACKAGE_BYTES", len(data) - 1)
    with pytest.raises(PackageError, match="limit"):
        package.read(data)
    monkeypatch.setattr(package, "MAX_PACKAGE_BYTES", 10**9)
    monkeypatch.setattr(package, "MAX_UNPACKED_BYTES", 10)
    with pytest.raises(PackageError, match="unpacks"):
        package.read(data)


def test_not_a_zip(tmp_path: Path) -> None:
    with pytest.raises(PackageError) as e:
        package.read(b"hello")
    assert e.value.code == "format"


# -- the manifest -------------------------------------------------------------------------------------------


def base(**over: object) -> dict:
    m = {"apiVersion": 1, "id": "acme.tools", "version": "1.0.0", "engines": {"qaulium-studio": "^0.9.0-beta.1"}, "displayName": "Acme", "publisher": "Acme"}
    m.update(over)
    return m


def test_malformed_manifests_are_refused_with_the_place() -> None:
    for bad, where in [({"id": "NoDot"}, "id"), ({"version": "1.0"}, "version"), ({"engines": {}}, "engines"), ({"apiVersion": 2}, "apiVersion")]:
        with pytest.raises(manifest.ManifestError, match=where):
            manifest.parse(base(**bad))


def test_incompatible_engines_are_refused() -> None:
    with pytest.raises(manifest.ManifestError, match="incompatible: needs qaulium-studio >=2"):
        manifest.parse(base(engines={"qaulium-studio": ">=2"}))
    with pytest.raises(manifest.ManifestError, match="incompatible: needs qaulium-sdk"):
        manifest.parse(base(engines={"qaulium-studio": "*", "qaulium-sdk": "^2"}))


def test_unknown_keys_warn_and_an_invalid_contribution_is_refused_alone() -> None:
    m = manifest.parse(base(
        future_key=1,
        contributes={
            "commands": [
                {"id": "acme.tools.ok", "title": "Fine", "run": {"kind": "openView", "view": "acme.tools.v"}},
                {"id": "other.tools.steal", "title": "Not mine", "run": {"kind": "openView", "view": "acme.tools.v"}},
                {"id": "acme.tools.svc", "title": "No python", "run": {"kind": "service", "function": "m:f"}},
            ],
            "menus": {"view": [{"command": "acme.tools.ok"}, {"command": "acme.tools.svc"}], "nowhere": [{"command": "acme.tools.ok"}]},
            "keybindings": [{"command": "acme.tools.ok", "key": "Mod+Shift+A"}, {"command": "acme.tools.ok", "key": "Hyper+Q"}],
            "laser": [{"id": "acme.tools.x"}],
        },
    ))
    assert [c["id"] for c in m.contributes["commands"]] == ["acme.tools.ok"]
    assert m.contributes["menus"] == [{"place": "view", "command": "acme.tools.ok"}]
    assert m.contributes["keybindings"] == [{"command": "acme.tools.ok", "key": "Mod+Shift+A"}]
    reasons = " | ".join(r["reason"] for r in m.rejected)
    assert "must start with the extension id" in reasons and "needs the extension's python package" in reasons
    assert "names a command this extension does not declare" in reasons and "menu place 'nowhere'" in reasons and "is not a chord" in reasons
    assert any("future_key" in w for w in m.warnings) and any("laser" in w for w in m.warnings)


def test_duplicate_ids_in_one_manifest_are_refused() -> None:
    cmd = {"id": "acme.tools.a", "title": "A", "run": {"kind": "openView", "view": "acme.tools.v"}}
    m = manifest.parse(base(contributes={"commands": [cmd, cmd]}))
    assert len(m.contributes["commands"]) == 1 and m.rejected[0]["reason"] == "declared twice in this manifest"


def test_unknown_permissions_are_refused() -> None:
    with pytest.raises(manifest.ManifestError, match="unknown permission"):
        manifest.parse(base(permissions=["root"]))


@pytest.mark.parametrize(
    ("version", "range_", "ok"),
    [
        ("0.9.0-beta.1", ">=0.9.0-beta.1 <1", True),
        ("0.9.0-beta.1", "^0.9.0", False),  # a pre-release only matches a range naming one
        ("0.9.1", "^0.9.0", True),
        ("0.10.0", "^0.9.0", False),
        ("1.4.2", "^1.2", True),
        ("2.0.0", "^1.2", False),
        ("1.2.9", "~1.2.3", True),
        ("1.3.0", "~1.2.3", False),
        ("1.7.0", "1.x", True),
        ("3.0.0", "1.x || >=3", True),
        ("1.0.0", "*", True),
    ],
)
def test_semver_ranges(version: str, range_: str, ok: bool) -> None:
    assert semver.satisfies(version, range_) is ok


def test_semver_order() -> None:
    order = ["1.0.0-alpha", "1.0.0-alpha.1", "1.0.0-beta", "1.0.0-beta.2", "1.0.0-rc.1", "1.0.0", "1.0.1", "1.10.0"]
    assert sorted(order, key=semver.Version) == order


def test_the_shipped_key_file_is_empty_and_valid() -> None:
    trust.use_keys(None)
    assert trust.trusted() == []
    assert json.loads(trust.KEYS_FILE.read_text()) == []
