"""Fetch the marketplace's curated seed datasets from their original sources, and complete their cards.

Each hosted seed is one data file (CSV, Parquet, NPZ or JSON) beside a data card
(``qstudio-datacard/v2``, see backend/qstudio_api/qstudio_api/marketplace/cards.py) in
templates/datasets/<id>/. Only datasets whose licence allows redistribution are here, each re-read on
its source page when imported (the card's ``license_checked``: URL, date, statement). Anything with a
missing, ambiguous, non-commercial or no-redistribution licence is not hosted (docs/datasets/CATALOG.md).
Large collections are never mirrored: the hosted files are small subsets, under ``seed_max_bytes``
(config/marketplace.yaml).

    uv run python scripts/fetch_seed_datasets.py                 # fetch, (re)write the files, complete the cards
    uv run python scripts/fetch_seed_datasets.py --only qm9-subset --source-dir /tmp/qm9
    uv run python scripts/fetch_seed_datasets.py --cards         # offline: recompute checksums, schema, qubits
    uv run python scripts/fetch_seed_datasets.py --check         # the files match their recorded checksums

The files are committed, so CI and installs never need the network; this script is how they were
made, and how to make them again. Downloads are read as data only (no pickle; archives are read entry
by entry, never extracted to disk). The generated Qaulium AI datasets are made by
scripts/generate_qaulium_datasets.py instead.
"""

from __future__ import annotations

import argparse
import bz2
import csv
import gzip
import hashlib
import io
import json
import re
import sys
import tarfile
import tempfile
import urllib.request
import zipfile
from collections.abc import Callable
from pathlib import Path
from typing import Any

import numpy as np

ROOT_DIR = Path(__file__).resolve().parents[1]
ROOT = ROOT_DIR / "templates" / "datasets"
UCI = "https://archive.ics.uci.edu/static/public"
sys.path.insert(0, str(ROOT_DIR / "backend" / "qstudio_api"))

SOURCE_DIR: Path | None = None
#: sha256 of each downloaded source file, recorded on the card as lineage.
_SOURCES: dict[str, list[dict[str, Any]]] = {}


def get(url: str, seed: str | None = None) -> bytes:
    name = url.rsplit("/", 1)[-1]
    local = SOURCE_DIR / name if SOURCE_DIR else None
    if local and local.is_file():
        data = local.read_bytes()
    else:
        with urllib.request.urlopen(url, timeout=300) as r:  # noqa: S310 - fixed https sources
            data = r.read()
    if seed:
        _SOURCES.setdefault(seed, []).append({"url": url, "sha256": hashlib.sha256(data).hexdigest(), "bytes": len(data)})
    return data


def zip_member(url: str, name: str, seed: str | None = None) -> str:
    with zipfile.ZipFile(io.BytesIO(get(url, seed))) as z:
        return z.read(name).decode()


def rows(text: str, delimiter: str = ",") -> list[list[str]]:
    return [r for r in csv.reader(io.StringIO(text), delimiter=delimiter) if r and any(c.strip() for c in r)]


def csv_bytes(header: list[str], data: list[list[str]]) -> bytes:
    buf = io.StringIO()
    w = csv.writer(buf, lineterminator="\n")
    w.writerow(header)
    w.writerows(data)
    return buf.getvalue().encode()


# -- the CSV seeds (Phase 1.9) ---------------------------------------------------------------------------------


def iris() -> tuple[list[str], list[list[str]]]:
    data = rows(zip_member(f"{UCI}/53/iris.zip", "iris.data", "iris"))
    return ["sepal_length_cm", "sepal_width_cm", "petal_length_cm", "petal_width_cm", "species"], [[*r[:4], r[4].removeprefix("Iris-")] for r in data]


def wine() -> tuple[list[str], list[list[str]]]:
    data = rows(zip_member(f"{UCI}/109/wine.zip", "wine.data", "wine"))
    cols = ["alcohol", "malic_acid", "ash", "alcalinity_of_ash", "magnesium", "total_phenols", "flavanoids", "nonflavanoid_phenols", "proanthocyanins", "color_intensity", "hue", "od280_od315", "proline"]
    return [*cols, "cultivar"], [[*r[1:], r[0]] for r in data]


def breast_cancer() -> tuple[list[str], list[list[str]]]:
    data = rows(zip_member(f"{UCI}/17/breast+cancer+wisconsin+diagnostic.zip", "wdbc.data", "breast-cancer-wisconsin"))
    feats = ["radius", "texture", "perimeter", "area", "smoothness", "compactness", "concavity", "concave_points", "symmetry", "fractal_dimension"]
    cols = [f"{f}_{s}" for s in ("mean", "se", "worst") for f in feats]
    return [*cols, "diagnosis"], [[*r[2:], {"M": "malignant", "B": "benign"}[r[1]]] for r in data]


def digits() -> tuple[list[str], list[list[str]]]:
    url = f"{UCI}/80/optical+recognition+of+handwritten+digits.zip"
    data = rows(zip_member(url, "optdigits.tra", "optical-digits")) + rows(zip_member(url, "optdigits.tes"))
    return [*(f"pixel_{i}" for i in range(64)), "digit"], data


def banknote() -> tuple[list[str], list[list[str]]]:
    data = rows(zip_member(f"{UCI}/267/banknote+authentication.zip", "data_banknote_authentication.txt", "banknote-authentication"))
    return ["variance", "skewness", "curtosis", "entropy", "class"], data


def ionosphere() -> tuple[list[str], list[list[str]]]:
    data = rows(zip_member(f"{UCI}/52/ionosphere.zip", "ionosphere.data", "ionosphere"))
    return [*(f"pulse_{i}" for i in range(34)), "radar_return"], [[*r[:34], {"g": "good", "b": "bad"}[r[34]]] for r in data]


def sonar() -> tuple[list[str], list[list[str]]]:
    data = rows(zip_member(f"{UCI}/151/connectionist+bench+sonar+mines+vs+rocks.zip", "sonar.all-data", "sonar"))
    return [*(f"band_{i}" for i in range(60)), "object"], [[*r[:60], {"R": "rock", "M": "mine"}[r[60]]] for r in data]


def penguins() -> tuple[list[str], list[list[str]]]:
    data = rows(get("https://raw.githubusercontent.com/allisonhorst/palmerpenguins/main/inst/extdata/penguins.csv", "palmer-penguins").decode())
    return data[0], [["" if c == "NA" else c for c in r] for r in data[1:]]


# -- Phase 2.2 D2: new hosted subsets ----------------------------------------------------------------------------


def wine_quality() -> tuple[list[str], list[list[str]]]:
    url = f"{UCI}/186/wine+quality.zip"
    out: list[list[str]] = []
    header: list[str] = []
    for color in ("red", "white"):
        data = rows(zip_member(url, f"winequality-{color}.csv", "wine-quality" if color == "red" else None), delimiter=";")
        header = [re.sub(r"\W+", "_", h.strip().strip('"')).strip("_") for h in data[0]]
        out += [[*r[:-1], color, r[-1]] for r in data[1:]]
    return [*header[:-1], "color", header[-1]], out


def heart_disease() -> tuple[list[str], list[list[str]]]:
    data = rows(zip_member(f"{UCI}/45/heart+disease.zip", "processed.cleveland.data", "heart-disease"))
    cols = ["age", "sex", "cp", "trestbps", "chol", "fbs", "restecg", "thalach", "exang", "oldpeak", "slope", "ca", "thal", "num"]
    return cols, [["" if c.strip() == "?" else c.strip() for c in r] for r in data]


FETCH: dict[str, Callable[[], tuple[list[str], list[list[str]]]]] = {
    "iris": iris, "wine": wine, "breast-cancer-wisconsin": breast_cancer, "optical-digits": digits,
    "banknote-authentication": banknote, "ionosphere": ionosphere, "sonar": sonar, "palmer-penguins": penguins,
    "wine-quality": wine_quality, "heart-disease": heart_disease,
}  # fmt: skip

FASHION = "https://raw.githubusercontent.com/zalandoresearch/fashion-mnist/master/data/fashion"
FASHION_CLASSES = ("T-shirt/top", "Trouser", "Pullover", "Dress", "Coat", "Sandal", "Shirt", "Sneaker", "Bag", "Ankle boot")
FASHION_PER_CLASS = 100


def npz_bytes(arrays: dict[str, np.ndarray]) -> bytes:
    """An .npz with fixed zip timestamps, so the same arrays always give the same bytes."""
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", compression=zipfile.ZIP_DEFLATED) as z:
        for name, a in arrays.items():
            info = zipfile.ZipInfo(f"{name}.npy", date_time=(1980, 1, 1, 0, 0, 0))
            info.compress_type = zipfile.ZIP_DEFLATED
            body = io.BytesIO()
            np.lib.format.write_array(body, np.ascontiguousarray(a), allow_pickle=False)
            z.writestr(info, body.getvalue())
    return buf.getvalue()


def fashion_mnist() -> dict[str, bytes]:
    """The first 100 test images of each class (1,000 of the 10,000-image test set), pixels in row-major order."""
    images = gzip.decompress(get(f"{FASHION}/t10k-images-idx3-ubyte.gz", "fashion-mnist-subset"))
    labels = gzip.decompress(get(f"{FASHION}/t10k-labels-idx1-ubyte.gz", "fashion-mnist-subset"))
    assert int.from_bytes(images[:4], "big") == 2051 and int.from_bytes(labels[:4], "big") == 2049
    X = np.frombuffer(images, dtype=np.uint8, offset=16).reshape(-1, 784)
    y = np.frombuffer(labels, dtype=np.uint8, offset=8)
    pick = np.concatenate([np.flatnonzero(y == c)[:FASHION_PER_CLASS] for c in range(10)])
    pick.sort()
    names = np.array([FASHION_CLASSES[c] for c in y[pick]])
    lic = (ROOT / "fashion-mnist-subset" / "LICENSE.txt").read_bytes() if (ROOT / "fashion-mnist-subset" / "LICENSE.txt").is_file() else get("https://raw.githubusercontent.com/zalandoresearch/fashion-mnist/master/LICENSE")
    return {"data.npz": npz_bytes({"pixel": X[pick], "label": y[pick].astype(np.int8), "class_name": names}), "LICENSE.txt": lic}


QM9 = "https://ndownloader.figshare.com/files/3195389"
QM9_PROPS = ("A", "B", "C", "mu", "alpha", "homo", "lumo", "gap", "r2", "zpve", "U0", "U", "H", "G", "Cv")
QM9_SAMPLE, QM9_SEED, QM9_TOTAL = 2000, 2026, 133885


def qm9() -> dict[str, bytes]:
    """2,000 molecules drawn uniformly (seed 2026) from the 133,885 of dsgdb9nsd; properties of line 2, SMILES, atom counts."""
    import pyarrow as pa
    import pyarrow.parquet as pq

    want = set((np.sort(np.random.default_rng(QM9_SEED).choice(QM9_TOTAL, QM9_SAMPLE, replace=False)) + 1).tolist())
    raw = get(QM9, "qm9-subset")
    records: dict[int, dict[str, Any]] = {}
    with tarfile.open(fileobj=io.BytesIO(bz2.decompress(raw)), mode="r:") as tar:
        for m in tar:
            if not m.isfile():
                continue
            found = re.search(r"_(\d+)\.xyz$", m.name)
            if not found:
                continue
            idx = int(found.group(1))
            if idx not in want:
                continue
            fh = tar.extractfile(m)
            assert fh is not None
            lines = fh.read().decode().splitlines()
            na = int(lines[0])
            props = lines[1].split()
            assert props[0] == "gdb" and int(props[1]) == idx, m.name
            elements = [ln.split()[0] for ln in lines[2 : 2 + na]]
            smiles = lines[na + 3].split()[0]
            rec: dict[str, Any] = {"gdb_id": f"gdb_{idx}", "smiles": smiles, "n_atoms": na}
            for el in ("C", "H", "N", "O", "F"):
                rec[f"n_{el}"] = elements.count(el)
            for name, v in zip(QM9_PROPS, props[2:17], strict=True):
                rec[name] = float(v.replace("*^", "e"))
            records[idx] = rec
    assert len(records) == QM9_SAMPLE, len(records)
    table = pa.Table.from_pylist([records[i] for i in sorted(records)])
    buf = io.BytesIO()
    pq.write_table(table, buf, compression="zstd")
    return {"data.parquet": buf.getvalue()}


QPLIB_INSTANCES = ("QPLIB_5881", "QPLIB_5882", "QPLIB_5875")


def _qplib_parse(text: str) -> dict[str, Any]:
    lines = [ln.split("#")[0].split() for ln in text.splitlines()]
    lines = [x for x in lines if x]
    name, kind, sense = lines[0][0], lines[1][0], lines[2][0]
    assert kind == "QBN", kind  # quadratic objective, binary variables, no constraints
    n, nq = int(lines[3][0]), int(lines[4][0])
    k = 5
    quad = [(int(a), int(b), float(v)) for a, b, v in lines[k : k + nq]]
    k += nq
    default, nl = float(lines[k][0]), int(lines[k + 1][0])
    lin = {i: default for i in range(1, n + 1)}
    for a, v in lines[k + 2 : k + 2 + nl]:
        lin[int(a)] = float(v)
    const = float(lines[k + 2 + nl][0])
    return {"name": name, "sense": sense, "n": n, "quad": quad, "lin": lin, "const": const}


def qplib() -> dict[str, bytes]:
    """Three QUBO instances (QBN: quadratic objective, binary variables, no constraints), smallest first, as one term table."""
    cols: dict[str, list[Any]] = {k: [] for k in ("instance", "n_qubits", "term", "i", "j", "coefficient_as_listed", "objective_coefficient")}
    solutions: dict[str, Any] = {}
    solu = get("https://qplib.zib.de/qplib.solu", "qplib-qubo-subset").decode()
    for inst in QPLIB_INSTANCES:
        p = _qplib_parse(get(f"https://qplib.zib.de/qplib/{inst}.qplib", "qplib-qubo-subset").decode())
        best = float(re.search(rf"^=best=\s+{inst}\s+(\S+)", solu, re.M).group(1))  # type: ignore[union-attr]
        x = [0] * p["n"]
        for ln in get(f"https://qplib.zib.de/sol/{inst}.sol", "qplib-qubo-subset").decode().splitlines():
            parts = ln.split()
            if parts and parts[0].startswith("b"):
                # GAMS names: objvar is variable 1, so b2..b(n+1) are the n binaries.
                x[int(parts[0][1:]) - 2] = int(round(float(parts[1])))
        terms = [("quadratic", i, j, v, v / 2 if i != j else v / 2) for i, j, v in p["quad"]] + [("linear", i, i, v, v) for i, v in sorted(p["lin"].items()) if v != 0]
        obj = p["const"] + sum(c * x[i - 1] * x[j - 1] for t, i, j, _, c in terms if t == "quadratic") + sum(c * x[i - 1] for t, i, _, _, c in terms if t == "linear")
        assert abs(obj - best) < 1e-6, (inst, obj, best)  # the published solution reproduces the published optimum
        for t, i, j, v, c in terms:
            for key, val in zip(cols, (inst, p["n"], t, i, j, v, c), strict=True):
                cols[key].append(val)
        solutions[inst] = {"best_known_objective": best, "sense": p["sense"], "constant": p["const"], "n_qubits": p["n"], "x": x}
    data = (json.dumps(cols, separators=(",", ":")) + "\n").encode()
    return {"data.json": data, "solutions.json": (json.dumps(solutions, indent=1, sort_keys=True) + "\n").encode()}


BUILD: dict[str, Callable[[], dict[str, bytes]]] = {"fashion-mnist-subset": fashion_mnist, "qm9-subset": qm9, "qplib-qubo-subset": qplib}


# -- cards --------------------------------------------------------------------------------------------------------


def _describe(path: Path, filename: str) -> dict[str, Any]:
    from qstudio_api.datasets import metadata, readers, security

    return metadata.describe(readers.read(path, security.sniff(path, filename), filename))


def seed_max_bytes() -> int:
    from qstudio_api.marketplace.service import config

    return int(config().get("seed_max_bytes", 2_000_000))


def complete_card(seed: str) -> dict[str, Any]:
    """Recompute a hosted card's files (sha256, bytes), schema and qubits from the committed files."""
    from qstudio_api.marketplace import cards

    folder = ROOT / seed
    card = json.loads((folder / "card.json").read_text(encoding="utf-8"))
    if card.get("kind") != "hosted":
        return card
    roles = {f["path"]: f.get("role", "data") for f in card.get("files", [])}
    data_name = next((p for p, r in roles.items() if r == "data"), f"data.{card.get('format', 'csv')}")
    files = []
    for p in sorted(folder.iterdir()):
        if p.name == "card.json":
            continue
        raw = p.read_bytes()
        if len(raw) > seed_max_bytes():
            raise SystemExit(f"{seed}/{p.name}: {len(raw)} bytes is above seed_max_bytes ({seed_max_bytes()}); host a smaller subset")
        role = "data" if p.name == data_name else roles.get(p.name, "license" if p.name.upper().startswith("LICENSE") else "supplement")
        files.append({"path": p.name, "role": role, "sha256": hashlib.sha256(raw).hexdigest(), "bytes": len(raw)})
    files.sort(key=lambda f: (f["role"] != "data", f["path"]))
    meta = _describe(folder / data_name, data_name)
    card["format"] = data_name.rsplit(".", 1)[-1]
    card["files"] = files
    card["sha256"] = files[0]["sha256"]
    card["schema"] = {"rows": meta["rows"], "columns": cards.schema_of(meta)} if len(meta["columns"]) <= 64 else {"rows": meta["rows"], "columns": cards.schema_of(meta)[:64], "more_columns": len(meta["columns"]) - 64}
    card["qubits"] = cards.computed_qubits(card["task"], meta, card.get("label"))
    if seed in _SOURCES:
        card["source_files"] = _SOURCES[seed]
    (folder / "card.json").write_text(json.dumps(card, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    return card


def write(seed: str) -> None:
    folder = ROOT / seed
    if seed in FETCH:
        header, data = FETCH[seed]()
        (folder / "data.csv").write_bytes(csv_bytes(header, data))
    else:
        for name, raw in BUILD[seed]().items():
            with tempfile.NamedTemporaryFile(dir=folder, delete=False) as tmp:
                tmp.write(raw)
            Path(tmp.name).chmod(0o644)
            Path(tmp.name).replace(folder / name)


def main(argv: list[str] | None = None) -> int:
    global SOURCE_DIR
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--check", action="store_true", help="the files match their cards' checksums (offline)")
    ap.add_argument("--cards", action="store_true", help="recompute the cards from the committed files (offline)")
    ap.add_argument("--only", action="append", choices=sorted([*FETCH, *BUILD]))
    ap.add_argument("--source-dir", type=Path, help="read downloads from this folder when present (by file name)")
    args = ap.parse_args(argv)
    SOURCE_DIR = args.source_dir
    bad = 0
    for seed in args.only or [*FETCH, *BUILD]:
        card = json.loads((ROOT / seed / "card.json").read_text(encoding="utf-8"))
        if args.check:
            for f in card["files"]:
                if hashlib.sha256((ROOT / seed / f["path"]).read_bytes()).hexdigest() != f["sha256"]:
                    print(f"{seed}: {f['path']} does not match its card's sha256")
                    bad += 1
            continue
        if not args.cards:
            write(seed)
        card = complete_card(seed)
        print(f"{seed}: {card['sha256'][:12]} {card['format']} qubits={card['qubits']}")
    return 1 if bad else 0


if __name__ == "__main__":
    raise SystemExit(main())
