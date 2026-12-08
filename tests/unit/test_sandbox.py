"""Phase 1.5 M5: user code runs only in the isolated sandbox container.

Skipped when Docker or the sandbox image is not available
(docker build -t qstudio-sandbox:latest deploy/sandbox).
"""

from __future__ import annotations

import time

import pytest
from fastapi.testclient import TestClient

from qstudio_api import sandbox
from qstudio_api.main import app

client = TestClient(app)

needs_sandbox = pytest.mark.skipif(not sandbox.status()["available"], reason=f"sandbox unavailable: {sandbox.status().get('reason')}")

LIBRARY_CODE = """
from qiskit import QuantumCircuit
from qiskit.circuit.library import QFTGate

def build(n):
    qc = QuantumCircuit(n)
    qc.h(range(n))
    qc.append(QFTGate(n), range(n))
    return qc

qc = build(3)
"""


def test_off_switch(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("QSTUDIO_SANDBOX", "off")
    assert sandbox.status() == {"available": False, "reason": "Turned off (QSTUDIO_SANDBOX=off)."}
    r = client.post("/circuits/import", json={"language": "qiskit", "source": LIBRARY_CODE, "sandbox": True})
    assert r.status_code == 503


@needs_sandbox
def test_code_the_parser_rejects_imports_through_the_sandbox() -> None:
    rejected = client.post("/circuits/import", json={"language": "qiskit", "source": LIBRARY_CODE})
    assert rejected.status_code == 422 and rejected.json()["detail"]["sandbox_available"] is True
    r = client.post("/circuits/import", json={"language": "qiskit", "source": LIBRARY_CODE, "sandbox": True})
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["imported_via"] == "sandbox" and body["num_qubits"] == 3
    names = [op["op"] for op in body["ops"]]
    assert names.count("h") >= 3 and "cp" in names


@needs_sandbox
def test_no_network() -> None:
    code = "import socket\nsocket.create_connection(('1.1.1.1', 53), timeout=3)\n"
    with pytest.raises(sandbox.SandboxError, match="OSError|unreachable|Network"):
        sandbox.run_qiskit(code)


@needs_sandbox
def test_read_only_and_unprivileged() -> None:
    with pytest.raises(sandbox.SandboxError, match="Read-only|Permission"):
        sandbox.run_qiskit("open('/opt/qstudio/x', 'w').write('x')\n")
    out = sandbox.run_qiskit("import os\nfrom qiskit import QuantumCircuit\nqc = QuantumCircuit(1)\nprint(os.getuid())\n")
    assert out["stdout"].strip() == "65534"


@needs_sandbox
def test_time_limit(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("QSTUDIO_SANDBOX_TIMEOUT", "3")
    with pytest.raises(sandbox.SandboxError, match="longer than 3 s"):
        sandbox.run_qiskit("while True:\n    pass\n")


@needs_sandbox
def test_memory_limit(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("QSTUDIO_SANDBOX_MEMORY", "128m")
    with pytest.raises(sandbox.SandboxError, match="memory|MemoryError"):
        sandbox.run_qiskit("x = bytearray(1024 * 1024 * 1024)\n")


# -- escape attempts (Phase 1.6 M9) ----------------------------------------------------------------

QC = "\nfrom qiskit import QuantumCircuit\nqc = QuantumCircuit(1)\n"


@needs_sandbox
def test_the_limits_are_enforced_by_the_kernel() -> None:
    """Read from inside: 1 CPU, 128 processes, the memory limit, no capabilities, no privilege gain."""
    code = (
        "import os, json\n"
        "def read(p):\n"
        "    try:\n"
        "        return open(p).read().strip()\n"
        "    except OSError as e:\n"
        "        return 'unreadable: ' + type(e).__name__\n"
        "status = dict(l.split(':', 1) for l in open('/proc/self/status') if ':' in l)\n"
        "print(json.dumps({'cpu': read('/sys/fs/cgroup/cpu.max'), 'pids': read('/sys/fs/cgroup/pids.max'),\n"
        "  'mem': read('/sys/fs/cgroup/memory.max'), 'cap': status['CapEff'].strip(), 'nnp': status['NoNewPrivs'].strip(),\n"
        "  'docker_sock': os.path.exists('/var/run/docker.sock'), 'env': sorted(os.environ)}))\n" + QC
    )
    import json

    seen = json.loads(sandbox.run_qiskit(code)["stdout"].strip().splitlines()[-1])
    assert seen["cpu"] == "100000 100000"  # 1 CPU
    assert seen["pids"] == "128"
    assert seen["mem"] == str(512 * 1024 * 1024)
    assert seen["cap"] == "0000000000000000" and seen["nnp"] == "1"
    assert seen["docker_sock"] is False
    # Nothing of the platform's (keys, database URLs, tokens) reaches user code.
    assert not [k for k in seen["env"] if k.startswith(("QSTUDIO_SECRET", "QSTUDIO_DATABASE", "QISKIT_IBM", "AWS_", "QSTUDIO_S3"))]


@needs_sandbox
def test_a_fork_bomb_is_contained(monkeypatch: pytest.MonkeyPatch) -> None:
    # Bounded: processes beyond the limit are refused.
    code = (
        "import os, time\n"
        "made = 0\n"
        "try:\n"
        "    for _ in range(500):\n"
        "        if os.fork() == 0:\n"
        "            time.sleep(30)\n"
        "            os._exit(0)\n"
        "        made += 1\n"
        "except OSError:\n"
        "    pass\n"
        "print(made)\n" + QC
    )
    monkeypatch.setenv("QSTUDIO_SANDBOX_TIMEOUT", "20")
    made = int(sandbox.run_qiskit(code)["stdout"].strip().splitlines()[-1])
    assert made < 128
    # The real thing: stopped at the time limit, and the sandbox still works afterwards.
    monkeypatch.setenv("QSTUDIO_SANDBOX_TIMEOUT", "4")
    t = time.monotonic()
    with pytest.raises(sandbox.SandboxError, match="longer than 4 s|failed in the sandbox"):
        sandbox.run_qiskit("import os\nwhile True:\n    try:\n        os.fork()\n    except OSError:\n        pass\n")
    assert time.monotonic() - t < 30
    monkeypatch.setenv("QSTUDIO_SANDBOX_TIMEOUT", "20")
    assert sandbox.run_qiskit(QC)["ok"]


@needs_sandbox
def test_cpu_exhaustion_gets_one_cpu() -> None:
    """Four busy processes for 2 s of wall time get about one CPU's worth between them."""
    code = (
        "import multiprocessing as mp, os, time\n"
        "def spin():\n"
        "    end = time.time() + 2\n"
        "    while time.time() < end:\n"
        "        pass\n"
        "ps = [mp.Process(target=spin) for _ in range(4)]\n"
        "t = time.time()\n"
        "[p.start() for p in ps]\n"
        "[p.join() for p in ps]\n"
        "wall = time.time() - t\n"
        "c = os.times()\n"
        "print((c.children_user + c.children_system) / wall)\n" + QC
    )
    ratio = float(sandbox.run_qiskit(code)["stdout"].strip().splitlines()[-1])
    assert ratio < 1.5, ratio  # four processes, one CPU: not four
