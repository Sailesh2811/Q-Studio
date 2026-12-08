"""Regression: Qiskit first-imported on a worker thread segfaulted later threads.

Mirrors the API: build on the main thread (no Qiskit import), then compile on a
series of short-lived worker threads. Runs in fresh processes so the import
order is real.
"""

from __future__ import annotations

import subprocess
import sys

from conftest import GRAPHS

SCRIPT = f"""
import json, threading
from qstudio_build import get_build_factory
from qstudio_compile import CompileOptions, compile_stage
ir = get_build_factory().build(json.load(open({str(GRAPHS / 'two_stage_bridge.json')!r})))
def work():
    compile_stage(ir.data, ir.stages[0], options=CompileOptions())
for _ in range(15):
    t = threading.Thread(target=work); t.start(); t.join()
print("ok")
"""


def test_compile_on_worker_threads_does_not_crash() -> None:
    for _ in range(3):
        proc = subprocess.run([sys.executable, "-c", SCRIPT], capture_output=True, text=True, timeout=120)
        assert proc.returncode == 0 and proc.stdout.strip() == "ok", proc.stderr[-2000:]
