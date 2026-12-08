"""Phase 1.8 A-M1: dataset uploads, versions, real metadata, security checks,
tenant isolation and plan limits."""

from __future__ import annotations

import hashlib
import io
import json
import pickle
import stat
import time
import zipfile
from pathlib import Path
from typing import Any

import h5py
import numpy as np
import pyarrow as pa
import pyarrow.feather as feather
import pyarrow.parquet as pq
import pytest
from fastapi.testclient import TestClient
from PIL import Image

from qstudio_api.datasets import service as ds_service
from qstudio_api.datasets.metadata import describe
from qstudio_api.datasets.readers import read
from qstudio_api.datasets.security import UploadRejected, ZipLimits, check_zip, sniff
from qstudio_api.main import app

client = TestClient(app)


def upload(content: bytes, filename: str, headers: dict[str, str] | None = None, name: str | None = None, dataset_id: str | None = None, order: list[int] | None = None) -> Any:
    """The whole upload protocol; the response of the complete call."""
    h = headers or {}
    sha = hashlib.sha256(content).hexdigest()
    start = client.post("/v1/uploads", json={"filename": filename, "size": len(content), "sha256": sha}, headers=h)
    if start.status_code != 200:
        return start
    up = start.json()
    chunk = up["chunk_bytes"]
    parts = list(range(up["parts_total"]))
    for n in order or parts:
        r = client.put(f"/v1/uploads/{up['upload_id']}/parts/{n}", content=content[n * chunk : (n + 1) * chunk], headers=h)
        assert r.status_code == 200, r.text
    body: dict[str, Any] = {"name": name or f"{Path(filename).stem}-{time.time_ns()}"}
    if dataset_id:
        body = {"dataset_id": dataset_id}
    return client.post(f"/v1/uploads/{up['upload_id']}/complete", json=body, headers=h)


def ok(resp: Any) -> dict[str, Any]:
    assert resp.status_code == 200, resp.text
    return resp.json()  # type: ignore[no-any-return]


def rejected(resp: Any) -> str:
    assert resp.status_code in (413, 422, 409), resp.text
    detail = resp.json()["detail"]
    return detail["message"] if isinstance(detail, dict) and "message" in detail else json.dumps(detail)


@pytest.fixture
def small_chunks(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(ds_service, "DEFAULT_CHUNK", 1000)


def iris_like(n: int = 120, seed: int = 7) -> pa.Table:
    rng = np.random.default_rng(seed)
    x = rng.normal(size=(n, 3))
    x[3, 1] = np.nan
    label = np.array(["a", "b", "c"])[rng.integers(0, 3, size=n)]
    return pa.table({"f0": x[:, 0], "f1": x[:, 1], "f2": x[:, 2], "label": label})


def csv_bytes(t: pa.Table) -> bytes:
    import pyarrow.csv as pacsv

    buf = io.BytesIO()
    pacsv.write_csv(t, buf)
    return buf.getvalue()


# -- formats and metadata ---------------------------------------------------------------------------


def test_csv_upload_metadata_is_computed_over_every_row() -> None:
    t = iris_like()
    out = ok(upload(csv_bytes(t), "iris.csv"))
    meta = out["version"]["metadata"]
    assert meta["rows"] == 120 and [c["name"] for c in meta["columns"]] == ["f0", "f1", "f2", "label"]
    f1 = next(c for c in meta["columns"] if c["name"] == "f1")
    values = t.column("f1").to_numpy(zero_copy_only=False)
    finite = values[np.isfinite(values)]
    assert f1["missing"] == 1 and f1["kind"] == "number"
    assert f1["mean"] == pytest.approx(finite.mean()) and f1["std"] == pytest.approx(finite.std(ddof=1))
    assert f1["median"] == pytest.approx(np.median(finite)) and sum(f1["histogram"]["counts"]) == finite.size
    assert meta["label_candidates"] == ["label"]
    assert out["version"]["scan"] == "builtin-only" and out["version"]["format"] == "csv"
    ds = out["dataset"]["id"]
    bal = ok(client.get(f"/v1/datasets/{ds}/versions/1/balance", params={"label": "label"}))
    labels = t.column("label").to_pylist()
    assert {c["value"]: c["count"] for c in bal["classes"]} == {k: labels.count(k) for k in "abc"}
    page = ok(client.get(f"/v1/datasets/{ds}/versions/latest/rows", params={"offset": 100, "limit": 50}))
    assert page["total"] == 120 and len(page["rows"]) == 20 and page["rows"][0]["f0"] == pytest.approx(t.column("f0")[100].as_py())


@pytest.mark.parametrize("fmt", ["tsv", "parquet", "feather", "jsonl", "json"])
def test_tabular_formats_read_to_the_same_table(fmt: str, tmp_path: Path) -> None:
    t = pa.table({"x": [1.5, 2.5, None, 4.0], "y": [0, 1, 0, 1], "name": ["p", "q", "r", "s"]})
    path = tmp_path / f"d.{fmt}"
    if fmt == "tsv":
        import pyarrow.csv as pacsv

        pacsv.write_csv(t, path, write_options=pacsv.WriteOptions(delimiter="\t"))
    elif fmt == "parquet":
        pq.write_table(t, path)
    elif fmt == "feather":
        feather.write_feather(t, path)
    elif fmt == "jsonl":
        path.write_text("\n".join(json.dumps(r) for r in t.to_pylist()))
    else:
        path.write_text(json.dumps(t.to_pylist()))
    got = read(path, sniff(path, path.name))
    assert got.num_rows == 4 and got.column("x").to_pylist() == [1.5, 2.5, None, 4.0] and got.column("name").to_pylist() == ["p", "q", "r", "s"]


def test_npy_and_npz_become_columns(tmp_path: Path) -> None:
    x = np.arange(12, dtype=np.float64).reshape(4, 3)
    np.save(tmp_path / "x.npy", x)
    t = read(tmp_path / "x.npy", "npy")
    assert t.column_names == ["x_0", "x_1", "x_2"] and t.column("x_2").to_pylist() == [2.0, 5.0, 8.0, 11.0]
    np.savez_compressed(tmp_path / "d.npz", X=x, y=np.array([0, 1, 0, 1]), img=np.zeros((4, 2, 2)))
    t = read(tmp_path / "d.npz", sniff(tmp_path / "d.npz", "d.npz"))
    assert t.column_names == ["X_0", "X_1", "X_2", "y", "img"]
    meta = describe(t)
    assert next(c for c in meta["columns"] if c["name"] == "img")["shape"] == [2, 2]
    out = ok(upload((tmp_path / "x.npy").read_bytes(), "x.npy"))
    assert out["version"]["metadata"]["rows"] == 4


def test_hdf5_reads_datasets_and_refuses_external_links(tmp_path: Path) -> None:
    good = tmp_path / "g.h5"
    with h5py.File(good, "w") as f:
        f["features"] = np.ones((5, 2))
        f.create_dataset("labels", data=np.array([0, 1, 1, 0, 1]), compression="gzip")
    t = read(good, sniff(good, "g.h5"))
    assert t.num_rows == 5 and "labels" in t.column_names
    bad = tmp_path / "b.h5"
    with h5py.File(bad, "w") as f:
        f["x"] = np.ones(3)
        f["elsewhere"] = h5py.ExternalLink("g.h5", "/features")
    with pytest.raises(UploadRejected, match="external link"):
        read(bad, "hdf5")


def image_bytes(color: tuple[int, int, int], size: tuple[int, int] = (4, 3), fmt: str = "PNG") -> bytes:
    buf = io.BytesIO()
    Image.new("RGB", size, color).save(buf, fmt)
    return buf.getvalue()


def test_image_folder_zip_loads_arrays_with_folder_labels(tmp_path: Path) -> None:
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as z:
        z.writestr("cats/1.png", image_bytes((255, 0, 0)))
        z.writestr("cats/2.png", image_bytes((250, 0, 0)))
        z.writestr("dogs/1.jpg", image_bytes((0, 0, 255), fmt="JPEG"))
        z.writestr("__MACOSX/cats/._1.png", b"junk")
    out = ok(upload(buf.getvalue(), "pets.zip"))
    meta = out["version"]["metadata"]
    assert meta["rows"] == 3 and "label" in meta["label_candidates"]
    ds = out["dataset"]["id"]
    bal = ok(client.get(f"/v1/datasets/{ds}/versions/1/balance", params={"label": "label"}))
    assert {c["value"]: c["count"] for c in bal["classes"]} == {"cats": 2, "dogs": 1}
    pixels = next(c for c in meta["columns"] if c["name"] == "pixels")
    assert pixels["kind"] == "array" and pixels["length"] == {"min": 36, "max": 36}
    single = ok(upload(image_bytes((1, 2, 3)), "one.png"))
    assert single["version"]["metadata"]["rows"] == 1


# -- rejections --------------------------------------------------------------------------------------


def test_pickle_is_rejected_by_name_and_by_content() -> None:
    blob = pickle.dumps({"x": [1, 2, 3]})
    assert "can run code" in rejected(upload(blob, "model.pkl"))
    assert "pickle" in rejected(upload(blob, "data.npy"))
    assert "pickle" in rejected(upload(blob, "data.csv"))
    buf = io.BytesIO()
    np.save(buf, np.array([{"a": 1}], dtype=object), allow_pickle=True)
    assert "pickle" in rejected(upload(buf.getvalue(), "objects.npy"))


def test_content_must_match_the_extension(tmp_path: Path) -> None:
    assert "don't match" in rejected(upload(b"a,b\n1,2\n", "data.parquet"))
    assert "unsupported" in rejected(client.post("/v1/uploads", json={"filename": "data.xlsx", "size": 3, "sha256": "0" * 64}))
    assert "binary" in rejected(upload(b"a,b\x00\n", "data.csv"))


def zip_with(entries: list[tuple[zipfile.ZipInfo | str, bytes]]) -> Path:
    import tempfile

    path = Path(tempfile.mkdtemp()) / "a.zip"
    with zipfile.ZipFile(path, "w", zipfile.ZIP_DEFLATED) as z:
        for info, data in entries:
            z.writestr(info, data)
    return path


def test_zip_bombs_and_unsafe_entries_are_refused() -> None:
    with pytest.raises(UploadRejected, match="compresses"):
        check_zip(zip_with([("a/x.png", b"\0" * 20_000_000)]))
    with pytest.raises(UploadRejected, match="entries"):
        check_zip(zip_with([(f"a/{i}.png", b"x") for i in range(30)]), ZipLimits(max_entries=10))
    with pytest.raises(UploadRejected, match="outside"):
        check_zip(zip_with([("../evil.png", b"x")]))
    link = zipfile.ZipInfo("a/link.png")
    link.external_attr = (stat.S_IFLNK | 0o777) << 16
    with pytest.raises(UploadRejected, match="symbolic link"):
        check_zip(zip_with([(link, b"/etc/passwd")]))
    with pytest.raises(UploadRejected, match="nested"):
        check_zip(zip_with([("a/inner.zip", b"PK")]))
    with pytest.raises(UploadRejected, match="can run code"):
        check_zip(zip_with([("a/run.py", b"print(1)")]))
    with pytest.raises(UploadRejected, match="expands"):
        check_zip(zip_with([("a/big.png", np.random.default_rng(0).bytes(5000))]), ZipLimits(max_total=1000))
    # zipfile can't write encrypted entries: set the "encrypted" flag bit in the headers by hand.
    enc = zip_with([("a/secret.png", b"x")])
    raw = bytearray(enc.read_bytes())
    for sig, at in ((b"PK\x03\x04", 6), (b"PK\x01\x02", 8)):
        i = raw.index(sig)
        raw[i + at] |= 0x1
    enc.write_bytes(bytes(raw))
    with pytest.raises(UploadRejected, match="encrypted"):
        check_zip(enc)


def test_image_decompression_bomb_is_refused(monkeypatch: pytest.MonkeyPatch) -> None:
    from qstudio_api.datasets import readers

    from PIL import Image

    before = Image.MAX_IMAGE_PIXELS
    monkeypatch.setattr(readers, "IMAGE_MAX_PIXELS", 100)
    assert "pixels" in rejected(upload(image_bytes((0, 0, 0), size=(30, 30)), "big.png"))
    # PIL's process-wide limit is untouched: it once leaked and capped every later image (a frame export's PNG).
    assert Image.MAX_IMAGE_PIXELS == before


# -- uploads, versions, dedup -------------------------------------------------------------------------


def test_chunked_upload_resumes_and_verifies_the_checksum(small_chunks: None) -> None:
    content = csv_bytes(iris_like(200))
    sha = hashlib.sha256(content).hexdigest()
    up = ok(client.post("/v1/uploads", json={"filename": "big.csv", "size": len(content), "sha256": sha}))
    total = up["parts_total"]
    assert total > 3
    # Send half the parts in reverse order, then "reconnect" and ask what is missing.
    for n in reversed(range(0, total, 2)):
        ok(client.put(f"/v1/uploads/{up['upload_id']}/parts/{n}", content=content[n * 1000 : (n + 1) * 1000]))
    status = ok(client.get(f"/v1/uploads/{up['upload_id']}"))
    missing = sorted(set(range(total)) - set(status["parts_received"]))
    early = client.post(f"/v1/uploads/{up['upload_id']}/complete", json={"name": f"big-{time.time_ns()}"})
    assert early.status_code == 409 and early.json()["detail"]["missing"] == missing
    assert client.put(f"/v1/uploads/{up['upload_id']}/parts/0", content=b"short").status_code == 422
    for n in missing:
        ok(client.put(f"/v1/uploads/{up['upload_id']}/parts/{n}", content=content[n * 1000 : (n + 1) * 1000]))
    out = ok(client.post(f"/v1/uploads/{up['upload_id']}/complete", json={"name": f"big-{time.time_ns()}"}))
    assert out["version"]["sha256"] == sha and out["version"]["metadata"]["rows"] == 200
    # A wrong declared checksum is caught and the upload discarded.
    bad = ok(client.post("/v1/uploads", json={"filename": "x.csv", "size": len(content), "sha256": "a" * 64}))
    for n in range(bad["parts_total"]):
        ok(client.put(f"/v1/uploads/{bad['upload_id']}/parts/{n}", content=content[n * 1000 : (n + 1) * 1000]))
    r = client.post(f"/v1/uploads/{bad['upload_id']}/complete", json={"name": "x"})
    assert r.status_code == 422 and r.json()["detail"]["reason"] == "checksum_mismatch"
    assert client.get(f"/v1/uploads/{bad['upload_id']}").status_code == 404


def test_same_bytes_dedupe_and_changed_bytes_make_a_new_version() -> None:
    a = csv_bytes(iris_like(50, seed=1))
    first = ok(upload(a, "d.csv"))
    ds = first["dataset"]["id"]
    again = ok(upload(a, "d.csv", dataset_id=ds))
    assert again["deduplicated"] and again["version"]["version"] == 1
    changed = ok(upload(csv_bytes(iris_like(50, seed=2)), "d.csv", dataset_id=ds))
    assert not changed["deduplicated"] and changed["version"]["version"] == 2
    versions = ok(client.get(f"/v1/datasets/{ds}/versions"))
    assert [v["version"] for v in versions] == [2, 1]
    # The same bytes under another dataset: a new version that shares the stored blob.
    from qstudio_api.main import batteries

    before = batteries.stored_bytes("local")
    twin = ok(upload(a, "copy.csv"))
    assert twin["deduplicated"] and twin["version"]["sha256"] == first["version"]["sha256"]
    assert batteries.stored_bytes("local") == before


def test_download_is_a_signed_time_limited_url() -> None:
    content = csv_bytes(iris_like(10))
    out = ok(upload(content, "dl.csv"))
    ds = out["dataset"]["id"]
    link = ok(client.get(f"/v1/datasets/{ds}/versions/1/download"))
    got = client.get(link["url"])
    assert got.status_code == 200 and got.content == content and "attachment" in got.headers["content-disposition"]
    parquet = ok(client.get(f"/v1/datasets/{ds}/versions/1/download", params={"form": "parquet"}))
    assert pq.read_table(io.BytesIO(client.get(parquet["url"]).content)).num_rows == 10
    body, mac = link["url"].rsplit("/", 1)[1].split(".")
    assert client.get(f"/v1/blobs/{body}.{mac[:-2]}xx").status_code == 404
    expired = ok(client.get(f"/v1/datasets/{ds}/versions/1/download", params={"ttl": 1}))
    time.sleep(2.1)
    assert client.get(expired["url"]).status_code == 404


def test_delete_shows_which_workflows_use_the_dataset_first() -> None:
    out = ok(upload(csv_bytes(iris_like(10, seed=3)), "used.csv"))
    ds = out["dataset"]["id"]
    doc = {"format": "qstudio-workflow/v1", "name": "Uses it", "description": "", "savedAt": "2026-10-24T00:00:00Z", "graph": {"schema": "qstudio-graph/v0.2", "nodes": [{"id": "d", "type": "dataset", "params": {"dataset_id": ds}}], "edges": []}, "layout": {}}
    ok(client.post("/workflows", json={"doc": doc}))
    r = client.delete(f"/v1/datasets/{ds}")
    assert r.status_code == 409 and r.json()["detail"]["workflows"][0]["name"] == "Uses it"
    gone = ok(client.delete(f"/v1/datasets/{ds}", params={"confirm": True}))
    assert gone["freed_bytes"] > 0 and client.get(f"/v1/datasets/{ds}").status_code == 404


# -- tenancy and limits --------------------------------------------------------------------------------


@pytest.fixture
def dev(monkeypatch: pytest.MonkeyPatch) -> Any:
    monkeypatch.setenv("QSTUDIO_AUTH", "dev")

    def login(email: str) -> dict[str, str]:
        body = client.post("/auth/dev/login", json={"email": email}).json()
        return {"Authorization": f"Bearer {body['token']}"}

    return login


def test_tenant_isolation_for_datasets_uploads_and_downloads(dev: Any) -> None:
    a, b = dev(f"a-{time.time_ns()}@example.com"), dev(f"b-{time.time_ns()}@example.com")
    content = csv_bytes(iris_like(20, seed=9))
    out = ok(upload(content, "private.csv", headers=a))
    ds = out["dataset"]["id"]
    for path in (f"/v1/datasets/{ds}", f"/v1/datasets/{ds}/versions", f"/v1/datasets/{ds}/versions/1", f"/v1/datasets/{ds}/versions/1/rows", f"/v1/datasets/{ds}/versions/1/download", f"/v1/datasets/{ds}/usage"):
        assert client.get(path, headers=b).status_code == 404, path
    assert client.delete(f"/v1/datasets/{ds}", params={"confirm": True}, headers=b).status_code == 404
    assert ds not in [d["id"] for d in ok(client.get("/v1/datasets", headers=b))]
    # B uploading the same bytes gets its own copy, not a reference into A's org.
    mine = ok(upload(content, "private.csv", headers=b))
    assert mine["dataset"]["id"] != ds and not mine["deduplicated"]
    # An upload session is the org's own.
    sha = hashlib.sha256(content).hexdigest()
    up = ok(client.post("/v1/uploads", json={"filename": "x.csv", "size": len(content), "sha256": sha}, headers=a))
    assert client.get(f"/v1/uploads/{up['upload_id']}", headers=b).status_code == 404
    assert client.put(f"/v1/uploads/{up['upload_id']}/parts/0", content=content, headers=b).status_code == 404
    assert client.get(f"/v1/datasets/{ds}", headers={}).status_code == 401


def test_plan_limits_refuse_oversized_uploads(monkeypatch: pytest.MonkeyPatch) -> None:
    from qstudio_api.main import datasets

    monkeypatch.setattr(datasets, "limits", lambda org: {"max_upload": 100, "storage_limit": None, "stored": 0})
    r = client.post("/v1/uploads", json={"filename": "x.csv", "size": 1000, "sha256": "0" * 64})
    assert r.status_code == 413 and r.json()["detail"]["reason"] == "upload_too_large"
    monkeypatch.setattr(datasets, "limits", lambda org: {"max_upload": None, "storage_limit": 5000, "stored": 4500})
    r = client.post("/v1/uploads", json={"filename": "x.csv", "size": 1000, "sha256": "0" * 64})
    assert r.status_code == 413 and r.json()["detail"]["reason"] == "storage_limit"


def test_plans_define_upload_and_storage_limits() -> None:
    from qstudio_api.batteries import config

    for key, plan in config().plans["plans"].items():
        assert plan["perks"]["max_upload_mb"] > 0 and plan["perks"]["storage_limit_gb"] >= plan["storage_quota_gb"], key


def fake_clamd(tmp_path: Path, reply: bytes) -> tuple[str, list[bytes]]:
    """A one-shot clamd on a unix socket that records what it was sent."""
    import socket
    import threading

    path = str(tmp_path / "clamd.sock")
    srv = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
    srv.bind(path)
    srv.listen(1)
    got: list[bytes] = []

    def serve() -> None:
        conn, _ = srv.accept()
        with conn:
            data = b""
            while not data.endswith(b"\0\0\0\0"):
                part = conn.recv(65536)
                if not part:
                    break
                data += part
            got.append(data)
            conn.sendall(reply)
        srv.close()

    threading.Thread(target=serve, daemon=True).start()
    return path, got


def test_clamav_scans_when_configured_and_fails_closed(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    import socket

    if not hasattr(socket, "AF_UNIX"):
        pytest.skip("Unix sockets (AF_UNIX) are not supported on Windows")
    content = csv_bytes(iris_like(5, seed=11))
    sock, got = fake_clamd(tmp_path, b"stream: OK\0")
    monkeypatch.setenv("QSTUDIO_CLAMD", sock)
    out = ok(upload(content, "scanned.csv"))
    assert out["version"]["scan"] == "clamav" and got[0].startswith(b"zINSTREAM\0") and content in got[0]
    infected = tmp_path / "x"
    infected.mkdir()
    sock, _ = fake_clamd(infected, b"stream: Eicar-Test-Signature FOUND\0")
    monkeypatch.setenv("QSTUDIO_CLAMD", sock)
    assert "flagged" in rejected(upload(csv_bytes(iris_like(6, seed=12)), "bad.csv"))
    monkeypatch.setenv("QSTUDIO_CLAMD", str(tmp_path / "nobody-listens.sock"))
    r = upload(csv_bytes(iris_like(7, seed=13)), "unscanned.csv")
    assert r.status_code == 503 and "unreachable" in r.json()["detail"]["message"]


def test_the_upload_picker_offers_exactly_the_formats_the_server_reads() -> None:
    import re

    from conftest import ROOT
    from qstudio_api.datasets.security import FORMATS

    source = (ROOT / "frontend" / "src" / "lib" / "datasets" / "upload.ts").read_text()
    block = source.split("export const DATASET_EXTENSIONS = [", 1)[1].split("];", 1)[0]
    assert sorted(re.findall(r'"(\.[a-z0-9]+)"', block)) == sorted(FORMATS)


def test_same_bytes_again_restore_a_lost_blob_instead_of_pointing_at_it() -> None:
    """Regression (Phase 2.5): a second upload of the same bytes reused the first dataset's blobs because a row
    said they were stored, without looking. With the blob lost (a database restored without its bucket, a
    purge), the new dataset pointed at nothing and could never be read, even though its bytes had just been
    sent. Now the upload stores them again."""
    from qstudio_api.main import datasets as svc

    content = csv_bytes(iris_like(16, seed=41))
    first = ok(upload(content, "lost.csv", name=f"lost-{time.time_ns()}"))
    org = first["dataset"]["org_id"] if "org_id" in first["dataset"] else "local"
    sha = hashlib.sha256(content).hexdigest()
    table_sha = svc._version_row(org, first["dataset"]["id"], 1)["table_sha256"]
    svc.blobs.delete(org, sha)
    svc.blobs.delete(org, table_sha)
    again = ok(upload(content, "again.csv", name=f"again-{time.time_ns()}"))
    assert svc.blobs.exists(org, sha) and svc.blobs.exists(org, table_sha)
    rows = ok(client.get(f"/v1/datasets/{again['dataset']['id']}/versions/1/rows"))
    assert rows["rows"] and len(rows["rows"]) > 0
