"""Sample datasets: real, well-known datasets that ship with the product.

A Dataset node may name one (``params.sample``) instead of an uploaded
dataset: the first time a workspace uses it, it is imported as an ordinary
dataset version (the same checks, statistics and storage as an upload), with
its source and license in the description. Nothing is downloaded: the data is
scikit-learn's bundled copy, or a curated seed in ``templates/datasets``
(checked against the SHA-256 in its card). Templates use these so they run
anywhere, including CI, on real data.
"""

from __future__ import annotations

import csv
import hashlib
import json
import qstudio_config
import re
import shutil
from collections.abc import Callable
from pathlib import Path
from typing import Any

SAMPLES: dict[str, dict[str, Any]] = {
    "iris": {
        "name": "Iris (sample)",
        "loader": "load_iris",
        "label": "species",
        "description": "Iris flowers: 150 rows, 4 measurements (cm), 3 species. R. A. Fisher (1936), via the UCI Machine Learning Repository (CC BY 4.0, doi:10.24432/C56C76); the copy bundled with scikit-learn.",
    },
    "breast_cancer": {
        "name": "Breast Cancer Wisconsin (sample)",
        "loader": "load_breast_cancer",
        "label": "diagnosis",
        "description": "Breast Cancer Wisconsin (Diagnostic): 569 rows, 30 cell-nucleus features, malignant or benign. W. H. Wolberg, W. N. Street, O. L. Mangasarian (1995), UCI (CC BY 4.0); the copy bundled with scikit-learn.",
    },
    "wine": {
        "name": "Wine (sample)",
        "loader": "load_wine",
        "label": "cultivar",
        "description": "Wine: 178 rows, 13 chemical measurements, 3 cultivars. M. Forina et al. (1991), UCI (CC BY 4.0); the copy bundled with scikit-learn.",
    },
    "penguins": {
        "name": "Palmer Penguins (sample)",
        "seed": "palmer-penguins",
        "label": "species",
        "description": "Palmer Penguins: 344 penguins of three species near Palmer Station, Antarctica (2007 to 2009): bill length and depth, flipper length, body mass, sex, island and year, with real missing values. Collected by K. B. Gorman with the Palmer Station LTER; packaged as palmerpenguins by A. M. Horst, A. P. Hill and K. B. Gorman (CC0 1.0).",
    },
    "diabetes": {
        "name": "Diabetes (sample)",
        "loader": "load_diabetes",
        "label": "progression",
        "description": "Diabetes: 442 patients, 10 baseline variables (age, sex, BMI, blood pressure, six serum measurements; mean-centred and scaled as published), and disease progression one year later (a regression target). Efron, Hastie, Johnstone, Tibshirani (2004); the copy bundled with scikit-learn (BSD-3-Clause).",
    },
}


def _column(name: str) -> str:
    return re.sub(r"[^0-9a-zA-Z]+", "_", str(name)).strip("_").lower()


def _seed_file(seed: str) -> Path:
    """A curated seed's data file, checked against the checksum in its card."""
    for candidate in (qstudio_config.environ.get("QSTUDIO_SEEDS_DIR"), "templates/datasets", Path(__file__).resolve().parents[4] / "templates" / "datasets"):
        if candidate and (Path(candidate) / seed / "data.csv").is_file():
            folder = Path(candidate) / seed
            want = json.loads((folder / "card.json").read_text(encoding="utf-8"))["sha256"]
            data = folder / "data.csv"
            raw = data.read_bytes()
            if hashlib.sha256(raw).hexdigest() != want:
                if hashlib.sha256(raw.replace(b"\r\n", b"\n")).hexdigest() == want:
                    data.write_bytes(raw.replace(b"\r\n", b"\n"))
                else:
                    raise ValueError(f"the {seed} seed does not match the checksum in its card")
            return data
    raise FileNotFoundError(f"the {seed} seed is not installed (templates/datasets/{seed})")


def write_csv(key: str, path: Path) -> None:
    """The sample as a CSV file: its features, then its label (class names for classifiers)."""
    spec = SAMPLES[key]
    if "seed" in spec:
        shutil.copyfile(_seed_file(spec["seed"]), path)
        return
    from sklearn import datasets

    bunch = getattr(datasets, spec["loader"])()
    names = [_column(n) for n in bunch.feature_names]
    target_names = list(getattr(bunch, "target_names", [])) if key != "diabetes" else []
    with path.open("w", newline="") as f:
        w = csv.writer(f)
        w.writerow([*names, spec["label"]])
        for row, t in zip(bunch.data.tolist(), bunch.target.tolist(), strict=True):
            label = target_names[int(t)] if target_names else t
            w.writerow([*(repr(float(v)) for v in row), label])


def ensure(org_id: str, find: Callable[[str], str | None], ingest: Callable[[Path, str, str], str], key: str, tmpdir: Path) -> str:
    """The workspace's copy of a sample dataset (imported on first use): its dataset id."""
    if key not in SAMPLES:
        raise KeyError(f"unknown sample dataset {key!r}; samples: {', '.join(SAMPLES)}")
    spec = SAMPLES[key]
    existing = find(spec["name"])
    if existing:
        return existing
    path = tmpdir / f"{key}.csv"
    write_csv(key, path)
    return ingest(path, spec["name"], spec["description"])
