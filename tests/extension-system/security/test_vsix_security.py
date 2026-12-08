"""VSIX validation: malformed archives and the classic zip attacks, against the real validator/extractor."""

from __future__ import annotations

import io
import json
import struct
import zipfile
from pathlib import Path

import pytest
from qstudio_ext.vsx.manifest import ManifestError
from qstudio_ext.vsx.vsix import (Limits, VsixError, check_entry_name, export_vsix, extract_to_staging, inspect_vsix,
                                  sha256_file)
from vsxkit import build_vsix, make_manifest


def write(tmp: Path, data: bytes, name: str = "x.vsix") -> Path:
    p = tmp / name
    p.write_bytes(data)
    return p


def zip_with(entries: list[tuple[str, bytes]], *, base: bool = True, symlink: set[str] = frozenset(),
             compress: int = zipfile.ZIP_DEFLATED) -> bytes:
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", compress) as zf:
        if base:
            zf.writestr("extension.vsixmanifest", "<x/>")
            zf.writestr("extension/package.json", json.dumps(make_manifest()))
        for name, data in entries:
            zi = zipfile.ZipInfo(name)
            zi.compress_type = compress
            if name in symlink:
                zi.external_attr = (0o120777) << 16
            zf.writestr(zi, data)
    return buf.getvalue()


def test_valid_roundtrip_info(tmp_path):
    p = write(tmp_path, build_vsix(make_manifest()))
    info = inspect_vsix(p)
    assert info.manifest.id == "acme.demo" and info.sha256 == sha256_file(p) and "extension.js" in info.files


@pytest.mark.parametrize("data", [b"", b"not a zip at all", b"PK\x03\x04" + b"\x00" * 10])
def test_malformed_zip(tmp_path, data):
    with pytest.raises(VsixError) as ei:
        inspect_vsix(write(tmp_path, data))
    assert ei.value.code == "bad_zip"


def test_empty_zip_has_no_manifest(tmp_path):
    with pytest.raises(VsixError) as ei:
        inspect_vsix(write(tmp_path, b"PK\x05\x06" + b"\x00" * 18))
    assert ei.value.code == "missing_manifest"


def test_truncated_zip(tmp_path):
    good = build_vsix(make_manifest())
    with pytest.raises(VsixError) as ei:
        inspect_vsix(write(tmp_path, good[: len(good) // 2]))
    assert ei.value.code == "bad_zip"


def test_missing_file(tmp_path):
    with pytest.raises(VsixError):
        inspect_vsix(tmp_path / "nope.vsix")


def test_corrupt_member_crc(tmp_path):
    data = bytearray(zip_with([("extension/big.bin", b"abcdefgh" * 2000)], compress=zipfile.ZIP_STORED))
    i = data.find(b"abcdefgh")
    data[i + 3] ^= 0xFF
    p = write(tmp_path, bytes(data))
    with pytest.raises(VsixError) as ei:
        extract_to_staging(p, tmp_path / "stage")
    assert ei.value.code == "bad_zip"
    assert not list((tmp_path / "stage").glob("*"))  # nothing left behind


def test_missing_manifest_variants(tmp_path):
    no_pkg = zip_with([("extension/readme.md", b"x")], base=False)
    with pytest.raises(VsixError) as ei:
        inspect_vsix(write(tmp_path, no_pkg))
    assert ei.value.code == "missing_manifest"
    only_pkg = build_vsix(make_manifest(), vsixmanifest=False, content_types=False)
    with pytest.raises(VsixError) as ei:
        inspect_vsix(write(tmp_path, only_pkg, "b.vsix"))
    assert ei.value.code == "missing_manifest"


def test_content_types_alone_is_tolerated(tmp_path):
    info = inspect_vsix(write(tmp_path, build_vsix(make_manifest(), vsixmanifest=False)))
    assert info.manifest.name == "demo"


def test_bad_package_json_is_manifest_error(tmp_path):
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as zf:
        zf.writestr("extension.vsixmanifest", "<x/>")
        zf.writestr("extension/package.json", "{not json")
    with pytest.raises(ManifestError):
        inspect_vsix(write(tmp_path, buf.getvalue()))


@pytest.mark.parametrize("name", [
    "../evil.txt", "extension/../../evil.txt", "extension/a/../../../evil", "/abs/evil", "C:/evil.txt", "C:evil.txt",
    "extension\\..\\evil.txt", "extension\\evil.txt", "extension/a\x00b", "extension/./a", "extension//a",
    "extension/CON", "extension/con.txt", "extension/NUL.js", "extension/COM1", "extension/lpt9.log",
    "extension/aux", "extension/file.txt:stream", "extension/file::$DATA", "extension/trail.", "extension/space ",
    "extension/a\x01b", "", "extension/CONIN$",
])
def test_bad_entry_names(name):
    with pytest.raises(VsixError) as ei:
        check_entry_name(name)
    assert ei.value.code == "bad_name"


@pytest.mark.parametrize("name", ["extension/ok.js", "extension/a/b/c.txt", "extension/.hidden", "extension/dir/",
                                  "extension/console.js", "extension/auxiliary.js", "extension/node_modules/x/index.js"])
def test_good_entry_names(name):
    check_entry_name(name)


@pytest.mark.parametrize("name", ["../evil.txt", "extension/../evil.txt", "extension/C:/evil", "extension/CON.txt",
                                  "extension/a:b"])
def test_traversal_archives_rejected_and_nothing_written(tmp_path, name):
    p = write(tmp_path, zip_with([(name, b"pwned")]))
    stage = tmp_path / "stage"
    with pytest.raises(VsixError) as ei:
        extract_to_staging(p, stage)
    assert ei.value.code == "bad_name"
    assert not (tmp_path / "evil.txt").exists() and not list(stage.glob("*"))
    with pytest.raises(VsixError):
        inspect_vsix(p)


def test_symlink_entry_rejected(tmp_path):
    p = write(tmp_path, zip_with([("extension/link", b"/etc/passwd")], symlink={"extension/link"}))
    with pytest.raises(VsixError) as ei:
        inspect_vsix(p)
    assert ei.value.code == "symlink"
    with pytest.raises(VsixError):
        extract_to_staging(p, tmp_path / "stage")


def test_duplicate_names_by_case(tmp_path):
    p = write(tmp_path, zip_with([("extension/Readme.md", b"a"), ("extension/README.md", b"b")]))
    with pytest.raises(VsixError) as ei:
        inspect_vsix(p)
    assert ei.value.code == "duplicate"


def test_exact_duplicate_names(tmp_path):
    buf = io.BytesIO()
    import warnings
    with warnings.catch_warnings():
        warnings.simplefilter("ignore")
        with zipfile.ZipFile(buf, "w") as zf:
            zf.writestr("extension.vsixmanifest", "<x/>")
            zf.writestr("extension/package.json", json.dumps(make_manifest()))
            zf.writestr("extension/a.js", "1")
            zf.writestr("extension/a.js", "2")
    with pytest.raises(VsixError) as ei:
        inspect_vsix(write(tmp_path, buf.getvalue()))
    assert ei.value.code == "duplicate"


def test_per_file_cap(tmp_path):
    p = write(tmp_path, zip_with([("extension/big.bin", b"x" * 5000)], compress=zipfile.ZIP_STORED))
    with pytest.raises(VsixError) as ei:
        inspect_vsix(p, Limits(max_file_bytes=1000))
    assert ei.value.code == "too_large"


def test_total_cap(tmp_path):
    import os
    entries = [(f"extension/f{i}.bin", os.urandom(4000)) for i in range(5)]
    p = write(tmp_path, zip_with(entries))
    with pytest.raises(VsixError) as ei:
        inspect_vsix(p, Limits(max_total_bytes=10000))
    assert ei.value.code == "too_large"


def test_too_many_entries(tmp_path):
    p = write(tmp_path, zip_with([(f"extension/f{i}.txt", b"") for i in range(60)]))
    with pytest.raises(VsixError) as ei:
        inspect_vsix(p, Limits(max_entries=50))
    assert ei.value.code == "too_many"


def test_zip_bomb_ratio_single_entry(tmp_path):
    p = write(tmp_path, zip_with([("extension/zeros.bin", b"\x00" * (20 * 1024 * 1024))]))
    assert p.stat().st_size < 100 * 1024
    with pytest.raises(VsixError) as ei:
        inspect_vsix(p)
    assert ei.value.code == "zip_bomb"
    with pytest.raises(VsixError):
        extract_to_staging(p, tmp_path / "stage")
    assert not list((tmp_path / "stage").glob("*"))


def test_zip_bomb_many_files_total_ratio(tmp_path):
    # each entry is below the per-entry threshold; the archive as a whole expands far past 100x
    entries = [(f"extension/z{i}.bin", b"\x00" * 60000) for i in range(300)]
    p = write(tmp_path, zip_with(entries))
    with pytest.raises(VsixError) as ei:
        inspect_vsix(p)
    assert ei.value.code == "zip_bomb"


def test_lying_header_size_is_caught_while_extracting(tmp_path):
    """A header that understates the size must not let more bytes through than the caps allow."""
    data = bytearray(zip_with([("extension/lie.bin", b"A" * 3000)], compress=zipfile.ZIP_STORED))
    # shrink file_size / compress_size in the central directory and local header to 10
    for sig in (b"PK\x03\x04", b"PK\x01\x02"):
        idx = data.rfind(sig) if sig == b"PK\x01\x02" else None
        pos = 0
        while True:
            pos = data.find(sig, pos)
            if pos < 0:
                break
            name_off = pos + (30 if sig == b"PK\x03\x04" else 46)
            if data[name_off:name_off + 17] == b"extension/lie.bin":
                off = pos + (18 if sig == b"PK\x03\x04" else 20)
                data[off:off + 8] = struct.pack("<II", 10, 10)
            pos += 4
    p = write(tmp_path, bytes(data))
    with pytest.raises(VsixError):
        extract_to_staging(p, tmp_path / "stage")
    assert not list((tmp_path / "stage").glob("*"))


def test_encrypted_entry_rejected(tmp_path):
    raw = bytearray(build_vsix(make_manifest()))
    # set the "encrypted" general-purpose flag bit in every central directory header
    pos = 0
    while (pos := raw.find(b"PK\x01\x02", pos)) >= 0:
        raw[pos + 8] |= 1
        pos += 4
    with pytest.raises(VsixError) as ei:
        inspect_vsix(write(tmp_path, bytes(raw)))
    assert ei.value.code == "encrypted"


def test_unsupported_compression(tmp_path):
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_LZMA) as zf:
        zf.writestr("extension.vsixmanifest", "<x/>")
        zf.writestr("extension/package.json", json.dumps(make_manifest()))
    with pytest.raises(VsixError) as ei:
        inspect_vsix(write(tmp_path, buf.getvalue()))
    assert ei.value.code == "unsupported_compression"


def test_package_size_cap(tmp_path):
    p = write(tmp_path, build_vsix(make_manifest()))
    with pytest.raises(VsixError) as ei:
        inspect_vsix(p, Limits(max_package_bytes=100))
    assert ei.value.code == "too_large"


def test_extract_hashes_and_export_roundtrip(tmp_path):
    files = {"a/b.txt": "hello", "bin.dat": bytes(range(256))}
    p = write(tmp_path, build_vsix(make_manifest(), files))
    ex = extract_to_staging(p, tmp_path / "stage")
    assert (ex.root / "a" / "b.txt").read_text() == "hello"
    assert set(ex.files) == {"package.json", "extension.js", "a/b.txt", "bin.dat"}
    out = tmp_path / "out" / "re.vsix"
    digest = export_vsix(ex.root, out)
    assert digest == sha256_file(out)
    info = inspect_vsix(out)
    assert info.manifest.id == "acme.demo" and set(info.files) == set(ex.files)
    ex2 = extract_to_staging(out, tmp_path / "stage2")
    assert ex2.files == ex.files  # byte-identical content after the round trip


def test_export_refuses_symlink(tmp_path):
    d = tmp_path / "ext"
    d.mkdir()
    (d / "package.json").write_text(json.dumps(make_manifest()))
    try:
        (d / "l").symlink_to(d / "package.json")
    except OSError:
        pytest.skip("symlinks not permitted for this user")
    with pytest.raises(VsixError):
        export_vsix(d, tmp_path / "o.vsix")
