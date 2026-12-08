"""Marketplace datasets (Phase 2.2 Part D): complete cards, hosted subsets, link-outs, imports, generated data.

* every card is complete (licence read at the source with URL and date, citation, files with sha256);
* hosted files match their checksums, stay under ``seed_max_bytes`` and have ``qubits`` equal to the value
  computed from the data;
* link-out listings carry no data: rows, download and add refuse; an import fetches only the declared
  subset, from a local HTTP server here (no internet), size-capped and checksum-verified, through
  ``Datasets.ingest``;
* each original Qaulium AI dataset is regenerated and compared byte for byte (sha256), and its rows agree
  with their exact references.
"""

from __future__ import annotations

import hashlib
import http.server
import json
import math
import sys
import threading
import uuid
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import numpy as np
import pyarrow.csv as pacsv
import pytest
from fastapi.testclient import TestClient

from qstudio_api.datasets import metadata, readers, security
from qstudio_api.main import app, datasets, marketplace, store
from qstudio_api.marketplace import cards
from qstudio_api.marketplace.service import CURATED_ORG, config, download_capped, seeds_dir

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "scripts"))
import generate_qaulium_datasets as gen  # noqa: E402

client = TestClient(app)
SEED_DIR = seeds_dir() or ROOT / "templates" / "datasets"
CARDS = {p.parent.name: json.loads(p.read_text(encoding="utf-8")) for p in sorted(SEED_DIR.glob("*/card.json"))}
HOSTED = sorted(k for k, c in CARDS.items() if c["kind"] == "hosted")
LINK_OUT = sorted(k for k, c in CARDS.items() if c["kind"] == "link_out")


@pytest.fixture(scope="module", autouse=True)
def catalog() -> dict[str, Any]:
    return marketplace.sync_seeds()


@pytest.fixture
def h(monkeypatch: pytest.MonkeyPatch) -> dict[str, str]:
    monkeypatch.setenv("QSTUDIO_AUTH", "dev")
    token = client.post("/auth/dev/login", json={"email": f"d-{uuid.uuid4().hex[:8]}@example.com"}).json()["token"]
    return {"Authorization": f"Bearer {token}"}


def ok(r: Any, code: int = 200) -> Any:
    assert r.status_code == code, r.text
    return r.json()


def listing(seed: str) -> dict[str, Any]:
    return dict(store.query("SELECT * FROM listings WHERE seed = ? AND curated = 1", (seed,))[0])


# -- cards --------------------------------------------------------------------------------------------------


def test_the_catalog_has_hosted_generated_and_link_out_cards_and_syncs_all(catalog: dict[str, Any]) -> None:
    assert catalog["skipped"] == [], catalog["skipped"]
    assert {"wine-quality", "heart-disease", "fashion-mnist-subset", "qm9-subset", "qplib-qubo-subset"} <= set(HOSTED)
    assert set(gen.GENERATORS) <= set(HOSTED)
    assert {"hamlib", "mqt-bench", "pennylane-molecules", "the-well", "pdebench", "qdataset", "tsplib", "qasmbench"} <= set(LINK_OUT)
    # Omitted: never listed in any form (docs/datasets/CATALOG.md).
    assert not {"mnist", "gset"} & set(CARDS)
    assert marketplace.sync_seeds()["synced"] == 0  # idempotent


@pytest.mark.parametrize("seed", sorted(CARDS))
def test_every_card_is_complete(seed: str) -> None:
    card = CARDS[seed]
    assert cards.problems(card, config()["public_licenses"]) == []
    assert card["license_checked"]["date"] >= "2026-11-03"
    assert "@" in card["citation_bibtex"] and card["authors"]
    if card["kind"] == "hosted":
        assert card["license_spdx"] in config()["public_licenses"]


@pytest.mark.parametrize("seed", HOSTED)
def test_hosted_files_match_checksums_size_cap_schema_and_qubits(seed: str) -> None:
    card = CARDS[seed]
    cap = int(config()["seed_max_bytes"])
    for f in card["files"]:
        raw = (SEED_DIR / seed / f["path"]).read_bytes()
        assert hashlib.sha256(raw).hexdigest() == f["sha256"] and len(raw) == f["bytes"], f["path"]
        assert len(raw) <= cap
    data = next(f["path"] for f in card["files"] if f["role"] == "data")
    filename = f"{seed}.{card['format']}"
    meta = metadata.describe(readers.read(SEED_DIR / seed / data, security.sniff(SEED_DIR / seed / data, filename), filename))
    assert card["qubits"] == cards.computed_qubits(card["task"], meta, card.get("label"))
    assert card["schema"]["rows"] == meta["rows"]
    assert card["schema"]["columns"] == cards.schema_of(meta)[: len(card["schema"]["columns"])]
    row = listing(seed)
    assert row["kind"] == "hosted" and row["qubits"] == card["qubits"] and row["license_url"] == card["license_url"]


def test_mit_licensed_fashion_mnist_ships_its_licence_text() -> None:
    card = CARDS["fashion-mnist-subset"]
    lic = next(f for f in card["files"] if f["role"] == "license")
    assert "Copyright © 2017 Zalando SE" in (SEED_DIR / "fashion-mnist-subset" / lic["path"]).read_text(encoding="utf-8")


def test_qplib_published_solutions_reproduce_their_best_known_objectives() -> None:
    """Exact reference: the objective rebuilt from the hosted term table, at each published solution."""
    terms = json.loads((SEED_DIR / "qplib-qubo-subset" / "data.json").read_text())
    sols = json.loads((SEED_DIR / "qplib-qubo-subset" / "solutions.json").read_text())
    for inst, s in sols.items():
        x = s["x"]
        obj = s["constant"]
        for k, name in enumerate(terms["instance"]):
            if name != inst:
                continue
            i, j, c = terms["i"][k], terms["j"][k], terms["objective_coefficient"][k]
            obj += c * x[i - 1] * (x[j - 1] if terms["term"][k] == "quadratic" else 1)
        assert obj == pytest.approx(s["best_known_objective"], abs=1e-9), inst
        assert len(x) == s["n_qubits"]


def test_fits_qubits_uses_the_computed_qubits_including_circuit_and_hamiltonian_sets(h: dict[str, str]) -> None:
    fits4 = {i["title"] for i in ok(client.get("/v1/marketplace", params={"fits_qubits": 4, "limit": 200}, headers=h))["items"] if i["curated"]}
    assert CARDS["h2-vqe-energy-curve"]["title"] in fits4 and CARDS["quantum-kernel-gram"]["title"] in fits4
    assert CARDS["qplib-qubo-subset"]["title"] not in fits4 and CARDS["qaoa-maxcut-benchmark"]["title"] not in fits4
    tasks = ok(client.get("/v1/marketplace/meta", headers=h))["tasks"]
    assert "circuit-benchmark" in tasks and "hamiltonian" in tasks


# -- link-outs ---------------------------------------------------------------------------------------------


@pytest.mark.parametrize("seed", LINK_OUT)
def test_a_link_out_is_listed_honestly_with_no_data(seed: str, h: dict[str, str]) -> None:
    row = listing(seed)
    assert row["kind"] == "link_out" and row["dataset_id"] is None
    assert row["downloads"] == 0 and row["uses"] == 0 and not row["verified"]
    d = ok(client.get(f"/v1/marketplace/{row['id']}", headers=h))
    assert d["kind"] == "link_out" and d["versions"] == [] and d["stats"] is None
    lo = d["link_out"]
    assert lo["source_url"] == CARDS[seed]["source_url"] and lo["license_checked"]["url"] and lo["size_note"]
    assert "**Hosted:** no." in d["card_markdown"] and CARDS[seed]["license_spdx"] in d["card_markdown"]
    for method, path in (("get", "rows"), ("post", "download"), ("post", "add")):
        r = getattr(client, method)(f"/v1/marketplace/{row['id']}/{path}", headers=h, **({"json": {}} if method == "post" else {}))
        assert r.status_code == 409 and r.json()["detail"]["reason"] == "link_out", (path, r.text)
    if not lo["importable"]:
        r = client.post(f"/v1/marketplace/{row['id']}/import", headers=h)
        assert r.status_code == 409 and r.json()["detail"]["reason"] == "no_subset"


def test_a_hosted_listing_refuses_an_import(h: dict[str, str]) -> None:
    r = client.post(f"/v1/marketplace/{listing('iris')['id']}/import", headers=h)
    assert r.status_code == 409 and r.json()["detail"]["reason"] == "hosted"


class _Files(http.server.BaseHTTPRequestHandler):
    files: dict[str, bytes] = {}
    lie_about_length = False

    def do_GET(self) -> None:  # noqa: N802 - http.server API
        body = self.files.get(self.path)
        if body is None:
            self.send_error(404)
            return
        self.send_response(200)
        self.send_header("Content-Type", "application/octet-stream")
        if not self.lie_about_length:
            self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, *args: Any) -> None:
        pass


@pytest.fixture
def server() -> Iterator[str]:
    srv = http.server.ThreadingHTTPServer(("127.0.0.1", 0), _Files)
    t = threading.Thread(target=srv.serve_forever, daemon=True)
    t.start()
    try:
        yield f"http://127.0.0.1:{srv.server_address[1]}"
    finally:
        srv.shutdown()
        srv.server_close()
        _Files.files = {}
        _Files.lie_about_length = False


SMALL = b"x,y,label\n" + b"".join(f"{i},{i * 0.5},{'a' if i % 2 else 'b'}\n".encode() for i in range(50))


def link_out(base: str, *, body: bytes = SMALL, declared: bytes | None = None, max_bytes: int = 10_000, path: str = "/subset.csv") -> str:
    """A link-out listing whose subset is served by the local server (the shipped cards are https only)."""
    sid = f"test-link-{uuid.uuid4().hex[:8]}"
    _Files.files[path] = body
    ref = declared if declared is not None else body
    card = {
        "card_format": cards.CARD_FORMAT, "kind": "link_out", "id": sid, "version": "source", "title": f"Test source {sid}",
        "publisher": "A test", "task": "classification", "summary": "A small table served locally.", "intended_use": "Tests.",
        "limitations": "Synthetic.", "provenance": "Generated by a test.", "source_url": f"{base}/", "authors": ["Test"],
        "citation_bibtex": "@misc{t, title={t}}", "license_spdx": "CC0-1.0", "license_url": "https://creativecommons.org/publicdomain/zero/1.0/",
        "license_checked": {"url": f"{base}/", "date": "2026-11-04", "statement": "test"}, "size_note": "tiny", "max_bytes": max_bytes,
        "fetch_subset": {"url": f"{base}{path}", "filename": "subset.csv", "format": "csv", "bytes": len(ref), "sha256": hashlib.sha256(ref).hexdigest()},
    }  # fmt: skip
    assert marketplace._sync_link_out(card) == "synced"
    return listing(sid)["id"]


def test_import_from_source_fetches_the_declared_subset_into_the_callers_workspace(server: str, h: dict[str, str]) -> None:
    lid = link_out(server)
    d = ok(client.get(f"/v1/marketplace/{lid}", headers=h))
    assert d["link_out"]["importable"] and d["link_out"]["fetch_subset"]["bytes"] == len(SMALL) and d["link_out"]["max_bytes"] == 10_000
    started = ok(client.post(f"/v1/marketplace/{lid}/import", headers=h), 202)
    assert started["status"] in ("queued", "running", "done")
    for _ in range(200):
        st = ok(client.get(f"/v1/marketplace/imports/{started['id']}", headers=h))
        if st["status"] in ("done", "failed"):
            break
        threading.Event().wait(0.05)
    assert st["status"] == "done", st
    assert st["sha256"] == hashlib.sha256(SMALL).hexdigest() and st["bytes"] == len(SMALL)
    org = client.get("/me", headers=h).json()["org_id"]
    ds = datasets.get(org, st["dataset_id"])
    v = datasets.version(org, st["dataset_id"], st["dataset_version"])
    assert v["sha256"] == st["sha256"] and "imported" in ds["tags"]
    assert f"sha256 {st['sha256']}" in ds["description"] and lid in ds["description"]  # lineage: source, checksum, listing
    assert listing_row(lid)["adds"] == 1 and listing_row(lid)["downloads"] == 0
    # Another user cannot read this import.
    other = TestClient(app).post("/auth/dev/login", json={"email": f"o-{uuid.uuid4().hex[:8]}@example.com"}).json()["token"]
    assert client.get(f"/v1/marketplace/imports/{started['id']}", headers={"Authorization": f"Bearer {other}"}).status_code == 404


def listing_row(lid: str) -> dict[str, Any]:
    return dict(store.query("SELECT * FROM listings WHERE id = ?", (lid,))[0])


def _import(lid: str, h: dict[str, str]) -> dict[str, Any]:
    me = client.get("/me", headers=h).json()
    from qstudio_api.auth import Principal

    who = Principal(user_id=me["user"]["id"], email=None, name=None, org_id=me["org_id"])
    return marketplace.import_from_source(who, lid, wait=True)


def test_an_import_whose_bytes_differ_from_the_declared_checksum_fails_and_stores_nothing(server: str, h: dict[str, str]) -> None:
    lid = link_out(server, declared=SMALL.replace(b"a", b"c"))
    st = _import(lid, h)
    assert st["status"] == "failed" and "sha256" in st["error"] and st["dataset_id"] is None


def test_an_import_stops_at_the_size_cap_even_when_the_source_lies(server: str, h: dict[str, str], monkeypatch: pytest.MonkeyPatch) -> None:
    big = SMALL * 40
    # Declared small, served large without a Content-Length: the stream is cut at the cap.
    _Files.lie_about_length = True
    lid = link_out(server, body=big, declared=SMALL, max_bytes=len(SMALL) + 10)
    st = _import(lid, h)
    assert st["status"] == "failed" and "limit" in st["error"]
    # Declared larger than the platform cap (QSTUDIO_DATASET_FETCH_MAX_BYTES): refused before any request.
    monkeypatch.setenv("QSTUDIO_DATASET_FETCH_MAX_BYTES", "100")
    lid2 = link_out(server, max_bytes=10_000)
    r = client.post(f"/v1/marketplace/{lid2}/import", headers=h)
    assert r.status_code == 413 and r.json()["detail"]["max_bytes"] == 100


def test_download_capped_refuses_other_schemes_and_remote_plain_http(tmp_path: Path) -> None:
    for url in ("file:///etc/passwd", "ftp://example.org/x", "http://example.org/x.csv", "http://10.0.0.1/x.csv"):
        with pytest.raises(ValueError, match="only https"):
            download_capped(url, 1000, None)


def test_the_fetch_cap_is_a_declared_setting_with_its_default() -> None:
    from qstudio_api.settings import SETTINGS

    assert any(s.name == "QSTUDIO_DATASET_FETCH_MAX_BYTES" for s in SETTINGS)
    assert "QSTUDIO_DATASET_FETCH_MAX_BYTES=" in (ROOT / ".env.example").read_text()
    from qstudio_api.marketplace.service import FETCH_MAX_BYTES_DEFAULT

    assert FETCH_MAX_BYTES_DEFAULT == 200_000_000


def test_link_out_listings_belong_to_the_curated_org_and_are_not_mirrored() -> None:
    for seed in LINK_OUT:
        row = listing(seed)
        assert row["org_id"] == CURATED_ORG and row["bytes"] in (None, (CARDS[seed].get("fetch_subset") or {}).get("bytes"))
        assert [p.name for p in (SEED_DIR / seed).iterdir()] == ["card.json"]  # only the card ships


# -- original Qaulium AI datasets: byte-for-byte reproduction and exact references ------------------------------

#: Regenerated in full here; the multiphysics set takes ~14 s in full (three LBM cases), so CI reruns its
#: reduced configuration (the lid-driven cavity only, ~2 s) and checks it against the committed rows.
FULL = sorted(set(gen.GENERATORS) - {"multiphysics-coarse-benchmarks"})


@pytest.mark.parametrize("dataset", FULL)
def test_a_generated_dataset_reproduces_byte_for_byte(dataset: str) -> None:
    assert gen.check(dataset) == []


@pytest.mark.parametrize("dataset", sorted(gen.GENERATORS))
def test_the_reduced_configuration_reproduces_its_recorded_checksum(dataset: str) -> None:
    assert gen.check(dataset, reduced=True) == []


def test_the_reduced_multiphysics_rows_are_the_committed_rows() -> None:
    reduced = gen.generate("multiphysics-coarse-benchmarks", reduced=True)["files"]["data.csv"].decode().splitlines()
    committed = (SEED_DIR / "multiphysics-coarse-benchmarks" / "data.csv").read_text().splitlines()
    assert reduced[0] == committed[0] and set(reduced[1:]) <= set(committed[1:]) and len(reduced) > 10


def table(dataset: str) -> dict[str, list[Any]]:
    return pacsv.read_csv(SEED_DIR / dataset / "data.csv").to_pydict()


def test_h2_vqe_equals_exact_diagonalisation_and_the_curve_has_its_minimum_near_0_74() -> None:
    t = table("h2-vqe-energy-curve")
    assert max(abs(v) for v in t["vqe_minus_exact"]) <= 1e-9
    assert all(e <= hf + 1e-12 for e, hf in zip(t["e_exact"], t["e_hartree_fock"], strict=True))  # variational
    r = t["bond_length_angstrom"][int(np.argmin(t["e_exact"]))]
    assert r == pytest.approx(0.7414) or 0.7 <= r <= 0.75
    i = t["bond_length_angstrom"].index(0.7414)
    assert t["e_hartree_fock"][i] == pytest.approx(-1.116684387, abs=2e-9)  # published RHF/STO-3G value
    hams = json.loads((SEED_DIR / "h2-vqe-energy-curve" / "hamiltonians.json").read_text())["hamiltonians"]
    assert len(hams) == len(t["e_exact"]) and all(h["n_qubits"] == 4 for h in hams)


def test_qaoa_rows_agree_with_brute_force_and_the_p1_closed_form() -> None:
    t = table("qaoa-maxcut-benchmark")
    for k in range(len(t["graph"])):
        assert 0 < t["approximation_ratio"][k] <= 1 + 1e-9
        assert t["qaoa_expected_cut"][k] == pytest.approx(t["approximation_ratio"][k] * t["max_cut"][k], abs=1e-6 * t["max_cut"][k] + 1e-6)  # both rounded to 1e-6
        edges = [tuple(map(int, e.split("-"))) for e in t["edges"][k].split()]
        n = t["n_qubits"][k]
        assert gen.cut_values(n, edges).max() == t["max_cut"][k]
        if t["p"][k] == 1:
            g, b = float(t["gammas"][k]), float(t["betas"][k])
            assert t["analytic_p1_expected_cut"][k] == pytest.approx(t["qaoa_expected_cut"][k], abs=2e-6)
            assert gen.analytic_p1(n, edges, g, b) == pytest.approx(gen.qaoa_expectation(n, gen.cut_values(n, edges), np.array([g, b])), abs=1e-9)
        if t["family"][k] == "ring" and t["p"][k] == 1:
            assert t["approximation_ratio"][k] == pytest.approx(0.75, abs=1e-6)  # Farhi et al. 2014: even rings, p = 1
    # Deeper circuits never do worse (INTERP starts from the previous optimum).
    by = {(g, p): r for g, p, r in zip(t["graph"], t["p"], t["approximation_ratio"], strict=True)}
    assert all(by[(g, p)] >= by[(g, p - 1)] - 1e-6 for g, p in by if p > 1)


def test_grover_qpe_and_amplitude_estimation_match_their_analytic_laws() -> None:
    g = table("grover-success-sweep")
    assert max(abs(v) for v in g["difference"]) <= 1e-9
    for n, k, p in zip(g["n_qubits"], g["iterations"], g["success_probability"], strict=True):
        assert p == pytest.approx(math.sin((2 * k + 1) * math.asin(2 ** (-n / 2))) ** 2, abs=1e-9)
    q = table("qpe-precision-sweep")
    assert all(abs(a - b) <= 1e-9 for a, b in zip(q["p_most_likely"], q["analytic_p_most_likely"], strict=True))
    assert all(e <= h + 1e-12 for e, h in zip(q["abs_error"], q["half_resolution"], strict=True))
    assert all(p >= 8 / math.pi**2 - 1e-9 for p in q["p_within_one_step"])
    a = table("amplitude-estimation-sweep")
    assert all(abs(x - y) <= 1e-9 for x, y in zip(a["p_most_likely"], a["analytic_p_most_likely"], strict=True))
    assert all(e <= b + 1e-12 for e, b in zip(a["abs_error"], a["error_bound"], strict=True))
    assert all(c == 2**m - 1 for c, m in zip(a["oracle_calls"], a["evaluation_qubits"], strict=True))


def test_kernel_gram_entries_equal_their_independent_references() -> None:
    t = table("quantum-kernel-gram")
    assert max(abs(v) for v in t["difference"]) <= 1e-9
    assert all(k == pytest.approx(1.0, abs=1e-9) for k, i, j in zip(t["kernel"], t["row_i"], t["row_j"], strict=True) if i == j)
    assert all(-1e-12 <= k <= 1 + 1e-9 for k in t["kernel"])


def test_multiphysics_rows_reproduce_the_frozen_study_within_its_tolerance() -> None:
    t = table("multiphysics-coarse-benchmarks")
    assert set(t["study"]) == {"p1-template", "p2-template", "p3-template"}
    assert all(t["within_tolerance"])
    assert all(v == pytest.approx(f, rel=1e-6, abs=1e-8) for v, f in zip(t["value"], t["frozen_study_value"], strict=True))
