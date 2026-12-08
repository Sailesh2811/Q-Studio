"""Latency of the store with many extensions (real files, real state)."""

from __future__ import annotations

import json
import time

import pytest
from qstudio_ext.vsx.store import VsxStore
from vsxkit import build_vsix, make_manifest


def test_install_and_list_latency_with_200_extensions(cfg, tmp_path):
    store = VsxStore(cfg)
    p = tmp_path / "e.vsix"
    times = []
    for i in range(200):
        p.write_bytes(build_vsix(make_manifest(f"ext{i}", "perf", "1.0.0", categories=["Linters"]), {"a.txt": "x" * 200}))
        t = time.perf_counter()
        store.install_file(p)
        times.append(time.perf_counter() - t)
    assert len(store.state()) == 200
    assert max(times[-20:]) < 1.0, f"install with 200 in state: {max(times[-20:]):.3f}s"
    t = time.perf_counter()
    rows = store.list()
    t_list = time.perf_counter() - t
    assert len(rows) == 200 and t_list < 0.5, f"list took {t_list:.3f}s"
    t = time.perf_counter()
    store.contributions()
    assert time.perf_counter() - t < 3.0
    t = time.perf_counter()
    assert store.verify("perf.ext100")["ok"]
    assert time.perf_counter() - t < 0.2
    t = time.perf_counter()
    store.disable("perf.ext7")
    store.enable("perf.ext7")
    assert time.perf_counter() - t < 1.0
    size = (cfg / "vsx" / "state.json").stat().st_size
    assert size < 400_000, f"state.json is {size} bytes for 200 extensions"
    json.loads((cfg / "vsx" / "state.json").read_text())
