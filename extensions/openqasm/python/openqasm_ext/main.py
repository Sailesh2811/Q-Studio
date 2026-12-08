"""OpenQASM: export the open workflow's circuits as OpenQASM 2 or 3 with what the export loses, and check
OpenQASM text with both Qiskit's reader and MENOS's own."""

from __future__ import annotations

from typing import Any

EXACT_MAX = 12


def _p(payload: Any, key: str, default: Any = None) -> Any:
    v = (payload or {}).get(key)
    return default if v in (None, "") else v


def export(ctx: Any, payload: Any) -> dict[str, Any]:
    sdk = ctx.sdk
    r = sdk.report
    version = int(_p(payload, "version", 3))
    which = _p(payload, "circuit", "source")
    target = _p(payload, "target", "backend:menos")
    w = sdk.workload.stages(payload, target, optimization_level=int(_p(payload, "level", 1)))
    sections, files = [], {}
    for st in w["stages"]:
        qc = st["source"] if which == "source" else st["compiled"]
        if qc is None:
            sections.append(r.text(f"Stage {st['id']}", "no source circuit recorded for this stage"))
            continue
        text, why = sdk.interop.write_qasm(qc, version)
        losses = []
        if which == "compiled" and qc.layout is not None:
            init = list(qc.layout.initial_index_layout(filter_ancillas=True))
            losses.append(f"the compile's qubit placement (virtual → physical {init}) is not part of OpenQASM; the program uses physical qubits")
        if text is None:
            sections.append(r.kv(f"Stage {st['id']}: OpenQASM {version}", [("written", False), ("why not", why)]))
            continue
        back = sdk.interop.read_qasm(text)
        if back.num_qubits < qc.num_qubits:  # OpenQASM 3 names only the physical qubits a program uses
            from qiskit.circuit import Qubit

            back.add_bits([Qubit() for _ in range(qc.num_qubits - back.num_qubits)])
        check: Any = None
        a, b = qc.remove_final_measurements(inplace=False), back.remove_final_measurements(inplace=False)
        if qc.num_qubits <= EXACT_MAX and not any(i.operation.name in ("measure", "reset") for i in a.data):
            a.data = [i for i in a.data if i.operation.name != "barrier"]
            b.data = [i for i in b.data if i.operation.name != "barrier"]
            check = sdk.verify.equivalent(a, b)["equivalent"]
        else:
            losses.append(f"round trip not checked: more than {EXACT_MAX} qubits or measurements in the middle")
        if qc.count_ops().get("measure", 0) != back.count_ops().get("measure", 0):
            losses.append("the number of measurements changed when read back")
        sections.append(r.kv(f"Stage {st['id']}: OpenQASM {version}", [("qubits", qc.num_qubits), ("instructions", len(qc.data)), ("read back to the same operation (exact unitary)", check),
                                                                        ("lost", "; ".join(losses) or "nothing found")]))
        sections.append(r.code(f"Stage {st['id']}", text))
        files[f"{st['id']}.qasm"] = text
    not_quantum = [s["id"] for s in w["qeg"]["stages"] if s.get("compiled") is None]
    notes = ["OpenQASM holds circuits only: the workflow's nodes, classical stages, parameters bound at run time and run settings are not in it."]
    if not_quantum:
        notes.append(f"Stages without a circuit, not exported: {', '.join(not_quantum)}.")
    rep = r.report(f"OpenQASM {version} export ({which}{'' if which == 'source' else ' for ' + target})", sections, notes=notes)
    folder = ctx.data / "exports"
    folder.mkdir(parents=True, exist_ok=True)
    for name, text in files.items():
        (folder / name).write_text(text, encoding="utf-8")
    rep["saved"] = {"folder": str(folder), "files": sorted(files)}
    return rep


def check(ctx: Any, payload: Any) -> dict[str, Any]:
    sdk = ctx.sdk
    r = sdk.report
    text = str(_p(payload, "qasm", ""))
    if not text.strip():
        raise ValueError("paste OpenQASM 2 or 3 text first")
    version = sdk.interop.qasm_version(text)
    qc = sdk.interop.read_qasm(text)
    m = sdk.circuit.metrics(qc)
    sections = [r.kv("Qiskit's reader", [("OpenQASM version", version), ("qubits", m["qubits"]), ("classical bits", qc.num_clbits), ("gates", m["gates"]), ("depth", m["depth"]),
                                         ("instructions used", ", ".join(f"{k}×{v}" for k, v in sorted(qc.count_ops().items())))])]
    q3 = text if version == 3 else sdk.interop.write_qasm(qc, 3)[0]
    why = sdk.interop.menos_reads(q3) if q3 else "it cannot be written as OpenQASM 3"
    sections.append(r.kv("MENOS's own reader (OpenQASM 3)", [("accepted", why is None), ("why not", why), ("read from", "your text" if version == 3 else "Qiskit's OpenQASM 3 form of it")]))
    if why is None and qc.num_clbits and qc.num_qubits <= 20:
        pre = sdk.engine.preflight(qc)
        if pre is None:
            body = qc.remove_final_measurements(inplace=False)
            psi = sdk.circuit.statevector(body)
            exact_q = sdk.circuit.probabilities(psi)
            meas = {qc.find_bit(i.qubits[0]).index: qc.find_bit(i.clbits[0]).index for i in qc.data if i.operation.name == "measure"}
            exact: dict[str, float] = {}
            for key, p in exact_q.items():
                bits = ["0"] * qc.num_clbits
                for q, c in meas.items():
                    bits[qc.num_clbits - 1 - c] = key[qc.num_qubits - 1 - q]
                k = "".join(bits)
                exact[k] = exact.get(k, 0.0) + p
            got = sdk.interop.menos_run_qasm3(q3, shots=4000, seed=int(_p(payload, "seed", 5)))
            cmp = sdk.verify.compare_counts(got["counts"], exact)
            sections.append(r.kv("Do both readers mean the same circuit? (MENOS's reading, run; against Qiskit's reading, exact)", [("chi-squared test passed (99%)", cmp.get("passed")), ("p-value", cmp.get("p_value")), ("total variation distance", cmp["tvd"]), ("shots", 4000)]))
        else:
            sections.append(r.text("Same circuit in both readers?", f"not run: {pre}"))
    sections.append(r.text("Putting it on the canvas", "Use the Composer's Import (OpenQASM). This extension cannot change the open workflow: Studio does not offer extensions that yet."))
    return r.report("OpenQASM check", sections)
