"""The five flagship extensions: each installs as a signed .qext, its service runs in its own process, and
every command answers on the GHZ workflow (smoke), with key answers checked against exact computation."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import numpy as np
import pytest
from extkit import make_key

from qstudio_ext import package, trust
from qstudio_ext.service import Supervisor
from qstudio_ext.store import Activation, Store

ROOT = Path(__file__).resolve().parents[2]
EXT = ROOT / "extensions"
NAMES = ["architect", "observatory", "profiler", "debugger", "reliability"]
GHZ = json.loads((ROOT / "templates" / "workflows" / "ghz-state.qstudio.json").read_text())["graph"]
WF = {"workflow": {"id": "w1", "name": "GHZ state", "graph": GHZ}}

# Commands whose input is not the open workflow, or that need inputs beyond it.
SPECIAL = {
    "qaulium.observatory.pass-harness", "qaulium.profiler.runtime", "qaulium.debugger.trace",
    "qaulium.reliability.experiment", "qaulium.architect.validate-circuit", "qaulium.observatory.register-pass", "qaulium.observatory.remove-pass",
    "qaulium.debugger.run-to", "qaulium.debugger.reproduce", "qaulium.reliability.regression",
}


def manifest(name: str) -> dict[str, Any]:
    return json.loads((EXT / name / "extension.json").read_text())


def services(name: str) -> list[tuple[str, str]]:
    return [(c["id"], c["run"]["function"]) for c in manifest(name)["contributes"]["commands"] if c["run"]["kind"] == "service"]


@pytest.fixture(scope="module")
def installed(tmp_path_factory: pytest.TempPathFactory) -> Any:
    tmp = tmp_path_factory.mktemp("fp")
    mp = pytest.MonkeyPatch()
    mp.setenv("HOME", str(tmp / "home"))
    mp.setenv("USERPROFILE", str(tmp / "home"))  # Windows ignores HOME
    pem, key = make_key(tmp)
    trust.use_keys([key])
    store = Store(tmp / "exts")
    sup = Supervisor(store)
    for n in NAMES:
        pkg = package.read(package.build(EXT / n, private_key_pem=pem))
        store.install(pkg, granted=pkg.manifest.permissions, activation=Activation(check=lambda i, f, m: sup.activate_check(i, f, m)))
    yield sup
    sup.stop_all()
    trust.use_keys(None)
    mp.undo()


def call(sup: Supervisor, cmd: str, fn: str, payload: dict[str, Any]) -> Any:
    ext = ".".join(cmd.split(".")[:2])
    return sup.call(ext, fn, payload)["value"]


@pytest.mark.parametrize("name", NAMES)
def test_the_manifest_is_clean_and_the_ui_is_in_sync(name: str) -> None:
    from qstudio_ext.manifest import parse

    root = EXT / name
    files = {p.relative_to(root).as_posix() for p in root.rglob("*") if p.is_file() and "__pycache__" not in p.parts}
    m = parse(manifest(name), files=files)
    assert m.rejected == [] and m.warnings == []
    for f in ("client.js", "kit.js", "style.css"):
        assert (root / "ui" / f).read_bytes() == (EXT / "_shared" / "ui" / f).read_bytes(), f"{name}/ui/{f}: run scripts/sync_extension_ui.py"
    assert (root / "README.md").is_file() and (root / "CHANGELOG.md").is_file()


ALL = [(n, c, f) for n in NAMES for c, f in services(n) if c not in SPECIAL]


@pytest.mark.parametrize(("name", "cmd", "fn"), ALL, ids=[c for _, c, _ in ALL])
def test_every_command_answers_on_the_ghz_workflow(installed: Supervisor, name: str, cmd: str, fn: str) -> None:
    rep = call(installed, cmd, fn, {**WF, "target": "sdk:fake_manila"})
    assert isinstance(rep, dict) and rep.get("title") and isinstance(rep.get("sections"), list) and rep["sections"]


# -- answers checked against exact computation ----------------------------------------------------------------


def section(rep: dict[str, Any], start: str) -> dict[str, Any]:
    return next(s for s in rep["sections"] if s.get("title", "").startswith(start))


def kv(rep: dict[str, Any], start: str) -> dict[str, Any]:
    return dict(section(rep, start)["items"])


def compiled(level: int = 1) -> tuple[Any, Any]:
    from qaulium_sdk import workload

    st = workload.stages(WF, "sdk:fake_manila", optimization_level=level)["stages"][0]
    return st["source"], st["compiled"]




def test_debugger_shots_pass_against_the_exact_distribution(installed: Supervisor) -> None:
    rep = call(installed, "qaulium.debugger.shots", "debugger.main:shots", {**WF, "shots": 4000, "seed": 7})
    rows = section(rep, "Outcomes")["rows"]
    assert {r[0] for r in rows} == {"0000", "1111"} and sum(r[1] for r in rows) == 4000
    assert kv(rep, "Against the exact distribution")["chi-squared test passed (99%)"] is True


def exact_noisy(qc: Any, p: float) -> dict[str, float]:
    """The measured distribution of ``qc`` with depolarizing(p) after every gate on each of its qubits, by exact
    density-matrix evolution (Qiskit quantum_info), independent of MENOS."""
    from qiskit.quantum_info import DensityMatrix, Kraus, Operator

    from qaulium_sdk import noise

    ch = Kraus([np.asarray(k) for k in noise.kraus("depolarizing", {"p": p})])
    rho = DensityMatrix.from_label("0" * qc.num_qubits)
    meas = {}
    for inst in qc.data:
        qs = [qc.find_bit(q).index for q in inst.qubits]
        if inst.operation.name == "barrier":
            continue
        if inst.operation.name == "measure":
            meas[qs[0]] = qc.find_bit(inst.clbits[0]).index
            continue
        rho = rho.evolve(Operator(inst.operation), qargs=qs)
        for q in qs:
            rho = rho.evolve(ch, qargs=[q])
    probs = rho.probabilities_dict()
    out: dict[str, float] = {}
    for key, v in probs.items():
        bits = ["0"] * qc.num_clbits
        for q, c in meas.items():
            bits[qc.num_clbits - 1 - c] = key[qc.num_qubits - 1 - q]
        k = "".join(bits)
        out[k] = out.get(k, 0.0) + float(v)
    return out


def test_noise_on_menos_matches_exact_density_matrix_evolution(installed: Supervisor) -> None:
    rep = call(installed, "qaulium.reliability.noise", "reliability.main:noise", {**WF, "target": "sdk:fake_manila", "model": "depolarizing", "p": 0.05, "shots": 20000})
    got = {r[0]: r[2] for r in section(rep, "Distributions")["rows"]}
    _, comp = compiled(1)
    want = exact_noisy(comp, 0.05)
    tvd = 0.5 * sum(abs(got.get(k, 0) - want.get(k, 0)) for k in set(got) | set(want))
    assert tvd < 0.03, tvd  # sampling error of 20000 shots over 16 outcomes is well below this
    assert 0.05 < kv(rep, "Effect")["total variation distance"] < 0.5


def test_error_budget_sums_the_targets_own_errors(installed: Supervisor) -> None:
    from qaulium_sdk import qtd as qtd_mod

    rep = call(installed, "qaulium.reliability.budget", "reliability.main:budget", {**WF, "target": "sdk:fake_manila"})
    contrib = {i["label"]: i["value"] for i in section(rep, "Contributions")["items"]}
    t = qtd_mod.get("sdk:fake_manila")
    errs = {(ins["name"], tuple(pq["qubits"])): pq["error"] for ins in t["instructions"] for pq in ins.get("per_qubits") or [] if pq.get("error") is not None}
    _, comp = compiled(1)
    two = sum(errs[(i.operation.name, tuple(comp.find_bit(q).index for q in i.qubits))] for i in comp.data if len(i.qubits) == 2)
    ro = sum(p["readout_error"] for p in t["qubits"]["properties"] if p["index"] in {comp.find_bit(i.qubits[0]).index for i in comp.data if i.operation.name == "measure"})
    assert contrib["two-qubit gates (sum of errors)"] == pytest.approx(two, rel=1e-12)
    assert contrib["readout (sum of errors)"] == pytest.approx(ro, rel=1e-12)
    assert contrib["crosstalk"] is None and contrib["control"] is None
    assert all(s.get("estimate") for s in rep["sections"])


def test_resources_t_count_and_the_cited_surface_code_formula(installed: Supervisor) -> None:
    consts = {"p": 1e-3, "p_th": 1e-2, "A": 0.1, "eps_L": 1e-9, "cycle_s": 1e-6}
    rep = call(installed, "qaulium.reliability.resources", "reliability.main:resources", {**WF, "target": "sdk:fake_manila", **consts})
    t = kv(rep, "T gates")
    assert t["T-count"] == 0 and t["T-depth"] == 0  # H and CX are Clifford
    ft = kv(rep, "Fault-tolerant estimate")
    # A·(p/p_th)^((d+1)/2) ≤ ε: 0.1·0.1^8 = 1e-9 at d = 15
    assert ft["code distance d"] == 15 and ft["physical qubits (data + measurement)"] == 4 * (2 * 15 * 15 - 1)
    none = call(installed, "qaulium.reliability.resources", "reliability.main:resources", {**WF, "target": "sdk:fake_manila"})
    assert "needs" in kv(none, "Fault-tolerant estimate")  # nothing is assumed


def test_profiler_metrics_are_the_compiled_circuits(installed: Supervisor) -> None:
    rep = call(installed, "qaulium.profiler.profile", "profiler.main:profile", {**WF, "target": "sdk:fake_manila", "level": "1"})
    m = kv(rep, "Stage s0: circuit metrics")
    _, comp = compiled(1)
    assert m["depth"] == comp.depth() and m["two-qubit"] == sum(1 for i in comp.data if len(i.qubits) == 2)
    assert m["measurements"] == comp.count_ops().get("measure", 0)




def test_reliability_across_runs_on_real_menos_counts(installed: Supervisor) -> None:
    from qaulium_sdk import noise

    _, comp = compiled(1)
    runs = []
    for i in range(5):
        c = noise.run(comp, [], shots=2000, seed=100 + i)["counts"]
        runs.append({"id": f"run-{i}", "created": 1000 + i, "qeg": {"stages": [{"results": {"outputs": {"counts": c}}}]}})
    rep = call(installed, "qaulium.reliability.experiment", "reliability.main:experiment", {"runs": runs})
    assert len(section(rep, "Runs")["rows"]) == 5
    assert kv(rep, "Are the runs from the same distribution?")["consistent at 1%"] is True
    assert "drift detected at 1%" in kv(rep, "Drift")
    with pytest.raises(Exception, match="at least two"):
        call(installed, "qaulium.reliability.experiment", "reliability.main:experiment", {"runs": runs[:1]})




def test_profiler_menos_run_reads_menos_and_the_operating_system(installed: Supervisor) -> None:
    rep = call(installed, "qaulium.profiler.measure", "profiler.main:measure", {**WF, "shots": 2000})
    menos = kv(rep, "Stage s0: MENOS")
    assert menos["engine"] and menos["execute (s)"] is not None and menos["execute (s)"] >= 0
    proc = kv(rep, "Stage s0: this process")
    assert proc["wall time (s)"] > 0 and proc["CPU time (s, all threads)"] >= 0 and proc["resident memory after (bytes)"] > 0
    assert proc["peak resident memory of the process so far (bytes)"] >= proc["resident memory after (bytes)"] * 0.5

