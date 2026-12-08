"""Reliability Analyzer: noise models simulated on MENOS, error budgets and resource estimates (every figure
labelled an estimate, every constant cited or supplied by you), verification, and reliability across runs."""

from __future__ import annotations

import math
from typing import Any

import numpy as np

EST = "Estimate under stated assumptions; error contributions are not always additive, and multiplying gate fidelities is not a universally valid prediction."


def _p(payload: Any, key: str, default: Any = None) -> Any:
    v = (payload or {}).get(key)
    return default if v in (None, "") else v


def _circuit(ctx: Any, payload: Any) -> tuple[Any, Any, dict[str, Any] | None, str]:
    """The first compiled stage for the target (and its source)."""
    target = _p(payload, "target", "backend:menos")
    w = ctx.sdk.workload.stages(payload, target, optimization_level=int(_p(payload, "level", 1)))
    st = w["stages"][0]
    qtd = ctx.sdk.qtd.get(target)
    return st["source"], st["compiled"], qtd, target


def calibration_model(qtd: dict[str, Any], circuit: Any) -> tuple[list[dict[str, Any]], list[str]]:
    """Noise rules from a target's calibration: per gate and qubit, depolarizing from the reported error and
    thermal relaxation over the reported duration with that qubit's T1/T2; readout error from P(1|0), P(0|1)."""
    rules: list[dict[str, Any]] = []
    notes = []
    props = {p["index"]: p for p in qtd["qubits"].get("properties") or []}
    used = {(inst.operation.name, tuple(circuit.find_bit(q).index for q in inst.qubits)) for inst in circuit.data}
    for ins in qtd.get("instructions") or []:
        for pq in ins.get("per_qubits") or []:
            qs = tuple(pq["qubits"])
            if (ins["name"], qs) not in used or ins["name"] == "measure":
                continue
            if pq.get("error") is not None and len(qs) == 1:
                rules.append({"channel": "depolarizing", "params": {"p": min(1.0, float(pq["error"]) * 2)}, "gates": [ins["name"]], "qubits": list(qs)})
            elif pq.get("error") is not None and len(qs) == 2:
                rules.append({"channel": "depolarizing2", "params": {"p": min(1.0, float(pq["error"]) * 16 / 15)}, "gates": [ins["name"]], "qubits": list(qs)})
            if pq.get("duration_s"):
                for q in qs:
                    p = props.get(q, {})
                    if p.get("t1_s") and p.get("t2_s") and p["t2_s"] <= 2 * p["t1_s"]:
                        rules.append({"channel": "thermal_relaxation", "params": {"t1": p["t1_s"], "t2": p["t2_s"], "time": pq["duration_s"]}, "gates": [ins["name"]], "qubits": [q]})
    for q, p in props.items():
        if p.get("prob_meas1_prep0") is not None and p.get("prob_meas0_prep1") is not None:
            rules.append({"channel": "readout", "p01": p["prob_meas1_prep0"], "p10": p["prob_meas0_prep1"], "qubits": [q]})
    notes.append("Depolarizing strength chosen so the channel's average gate infidelity equals the reported error (1q: p = 2ε, 2q: p = 16ε/15); thermal relaxation over the reported gate duration.")
    if not rules:
        notes.append("The target reports no errors, durations or readout probabilities: the model is empty.")
    return rules, notes


def noise(ctx: Any, payload: Any) -> dict[str, Any]:
    sdk = ctx.sdk
    r = sdk.report
    src, comp, qtd, target = _circuit(ctx, payload)
    source = _p(payload, "model", "calibration")
    circuit = comp
    if source == "calibration":
        model, notes = calibration_model(qtd, comp)
    else:
        params: dict[str, float] = {}
        for k in ("p", "gamma", "lambda", "t1", "t2", "time"):
            if _p(payload, k) is not None:
                params[k] = float(_p(payload, k))
        rule: dict[str, Any] = {"channel": source, "params": params}
        if _p(payload, "gates"):
            rule["gates"] = [g.strip() for g in str(_p(payload, "gates")).split(",") if g.strip()]
        if _p(payload, "qubits"):
            rule["qubits"] = [int(q) for q in str(_p(payload, "qubits")).split(",") if q.strip()]
        model = [rule]
        if _p(payload, "readout"):
            model.append({"channel": "readout", "p01": float(_p(payload, "readout")), "p10": float(_p(payload, "readout"))})
        notes = []
    if not circuit.num_clbits:
        raise ValueError("the stage measures nothing: there is no distribution to compare")
    shots = int(_p(payload, "shots", 8000))
    noisy = sdk.noise.run(circuit, model, shots=shots, seed=int(_p(payload, "seed", 3)))
    ideal = sdk.noise.run(circuit, [], shots=shots, seed=int(_p(payload, "seed", 3)))
    pn, pi = sdk.verify.normalise(noisy["counts"]), sdk.verify.normalise(ideal["counts"])
    hell = sum(math.sqrt(pn.get(k, 0) * pi.get(k, 0)) for k in set(pn) | set(pi)) ** 2
    rows = [[k, pi.get(k, 0.0), pn.get(k, 0.0)] for k in sorted(set(pn) | set(pi))]
    return r.report(f"Noise on {target}", [
        r.kv("Model", [("source", "the target's calibration" if source == "calibration" else source), ("rules", len(model)), ("applied", "; ".join(noisy["applied"]))], notes=notes),
        r.table(f"Distributions on MENOS ({shots} shots each, exact noisy engine)", ["outcome", "without noise", "with noise"], rows),
        r.kv("Effect", [("total variation distance", sdk.verify.tvd(pn, pi)), ("Hellinger fidelity of the distributions", hell)]),
        r.code("Model (JSON; reusable)", __import__("json").dumps(model, indent=1)[:8000])],
        notes=["MENOS simulates the channels exactly (density-matrix engine). Leakage and crosstalk to qubits a gate does not act on are not representable."])


def budget(ctx: Any, payload: Any) -> dict[str, Any]:
    sdk = ctx.sdk
    r = sdk.report
    src, comp, qtd, target = _circuit(ctx, payload)
    errs: dict[tuple[str, tuple[int, ...]], float] = {}
    for ins in qtd.get("instructions") or []:
        for pq in ins.get("per_qubits") or []:
            if pq.get("error") is not None:
                errs[(ins["name"], tuple(pq["qubits"]))] = float(pq["error"])
    props = {p["index"]: p for p in qtd["qubits"].get("properties") or []}
    one = two = ro = 0.0
    unrated: dict[str, int] = {}
    per_qubit: dict[int, float] = {}
    layer_err: list[float] = []
    for inst in comp.data:
        name = inst.operation.name
        qs = tuple(comp.find_bit(q).index for q in inst.qubits)
        if name == "barrier":
            continue
        if name == "measure":
            e = props.get(qs[0], {}).get("readout_error")
            if e is None:
                unrated["measure"] = unrated.get("measure", 0) + 1
                continue
            ro += e
        else:
            e = errs.get((name, qs))
            if e is None:
                unrated[name] = unrated.get(name, 0) + 1
                continue
            if len(qs) == 1:
                one += e
            else:
                two += e
        for q in qs:
            per_qubit[q] = per_qubit.get(q, 0.0) + e
        layer_err.append(e)
    sched = sdk.circuit.schedule(comp, qtd)
    deco = 0.0
    deco_known = sched["unit"] == "seconds"
    if deco_known:
        for q, v in sched["per_qubit"].items():
            t2 = props.get(q, {}).get("t2_s")
            if t2 and v["first"] is not None:
                deco += (v["last"] - v["first"]) / t2
    swaps_cx = 3 * sum(1 for inst in comp.data if inst.operation.name == "swap")
    mean2 = float(np.mean([v for (n, q), v in errs.items() if len(q) == 2])) if any(len(q) == 2 for (_, q) in errs) else None
    routing = None
    if src is not None and mean2 is not None:
        extra2 = sdk.circuit.metrics(comp)["two_qubit"] - sdk.circuit.metrics(src)["two_qubit"]
        routing = max(0, extra2) * mean2
    items = [("single-qubit gates (sum of errors)", one), ("two-qubit gates (sum of errors)", two), ("readout (sum of errors)", ro),
             ("decoherence over the run (Σ span/T2)" if deco_known else "decoherence (needs durations)", deco if deco_known else None),
             ("of the two-qubit term, extra gates from translation and routing", routing), ("crosstalk", None), ("control", None)]
    total = sum(v for k, v in items[:4] if v is not None)
    success = math.prod(1 - e for e in layer_err) if layer_err else None
    cum = np.cumsum(layer_err).tolist() if layer_err else []
    marks = [[i, cum[i]] for i in sorted({0, len(cum) // 4, len(cum) // 2, (3 * len(cum)) // 4, len(cum) - 1}) if cum]
    sections = [r.bars("Contributions", items, estimate=True, notes=[EST, "Crosstalk and control errors: the target's description gives no data for them."]),
                r.kv("Totals", [("sum of the contributions above", total), ("product of (1 − error) over rated operations (independent errors assumed)", success),
                                ("operations without an error rate in the target", unrated or "none")], estimate=True, notes=[EST]),
                r.table("Error exposure along the circuit (cumulative sum of rated errors)", ["operation #", "cumulative"], marks, estimate=True),
                r.bars("Most error-sensitive qubits (sum of rated errors on each)", sorted(per_qubit.items(), key=lambda kv: -kv[1])[:10], estimate=True)]
    if _p(payload, "level2") is not None:
        w2 = sdk.workload.stages(payload, target, optimization_level=int(_p(payload, "level2")))
        alt = w2["stages"][0]["compiled"]
        a2 = sum(errs.get((i.operation.name, tuple(alt.find_bit(q).index for q in i.qubits)), 0.0) for i in alt.data if i.operation.name not in ("barrier", "measure"))
        sections.append(r.kv(f"Alternative: level {_p(payload, 'level2')}", [("sum of rated gate errors", a2), ("this compile", one + two)], estimate=True))
    return r.report(f"Error budget on {target}", sections, notes=[f"Calibration: {qtd['source'].get('calibration_date') or 'none in this target'} ({qtd['source']['kind']})."])


CLIFFORD_T = ["h", "s", "sdg", "t", "tdg", "x", "y", "z", "cx", "cz", "swap"]
#: Gates whose Clifford+T form is exact (used without the unitary check above EXACT_CHECK_MAX qubits).
EXACT_CLIFFORD_T = set(CLIFFORD_T) | {"id", "ccx", "cswap", "sx", "sxdg"}
EXACT_CHECK_MAX = 12


def resources(ctx: Any, payload: Any) -> dict[str, Any]:
    sdk = ctx.sdk
    r = sdk.report
    src, comp, qtd, target = _circuit(ctx, payload)
    m = sdk.circuit.metrics(src)
    mc = sdk.circuit.metrics(comp)
    sections = [r.kv("Near-term (this circuit, as compiled for the target)", [("logical qubits (source)", m["qubits"]), ("physical qubits used after compiling", mc["active_qubits"]), ("ancillas added by the compile", max(0, mc["active_qubits"] - m["active_qubits"])),
                                                                              ("gates", mc["gates"]), ("two-qubit gates", mc["two_qubit"]), ("measurements", mc["measurements"]), ("depth", mc["depth"])])]
    sched = sdk.circuit.schedule(comp, qtd)
    sections[0]["items"].append(["execution time (critical path)" if sched["unit"] == "seconds" else "execution time", sched["total"] if sched["unit"] == "seconds" else None])
    # T-count and T-depth: only where the circuit is exactly Clifford+T.
    from qiskit import transpile

    tcount = tdepth = None
    why = None
    body = src.remove_final_measurements(inplace=False)
    body.data = [i for i in body.data if i.operation.name != "barrier"]
    names = {i.operation.name for i in body.data}
    if src.num_qubits > EXACT_CHECK_MAX and not names <= EXACT_CLIFFORD_T:
        why = f"above {EXACT_CHECK_MAX} qubits an exact rewrite is only taken from gates with a known exact Clifford+T form; this circuit also has {sorted(names - EXACT_CLIFFORD_T)}"
    else:
        try:
            ct = transpile(body, basis_gates=CLIFFORD_T, optimization_level=0)
            if src.num_qubits <= EXACT_CHECK_MAX and not sdk.verify.equivalent(body, ct)["equivalent"]:
                raise ValueError("the compiler's rewrite is an approximation (general rotation angles)")
            tcount = sum(1 for i in ct.data if i.operation.name in ("t", "tdg"))
            tdepth = int(ct.depth(lambda i: i.operation.name in ("t", "tdg")))
        except Exception as exc:  # noqa: BLE001 - not exactly Clifford+T
            why = f"no exact Clifford+T form: {str(exc)[:200]}"
    sections.append(r.kv("T gates (exact Clifford+T rewrite)", [("T-count", tcount), ("T-depth", tdepth), ("why not available", why)]))
    # Fault tolerance: every constant from you; the formula cited.
    need = {"p": "physical error rate p", "p_th": "threshold p_th", "A": "prefactor A", "eps_L": "target logical error per logical operation", "cycle_s": "code cycle time (s)"}
    have = {k: _p(payload, k) for k in need}
    missing = [v for k, v in need.items() if have[k] is None]
    ft_notes = ["Surface code: logical error per round ≈ A·(p/p_th)^((d+1)/2) (Fowler, Mariantoni, Martinis & Cleland, Phys. Rev. A 86, 032324, 2012). Rotated surface code: 2d²−1 physical qubits per logical qubit (d² data, d²−1 measurement).",
                "Every constant is yours; nothing is assumed. Logical operations take d code cycles each here (a common convention; give another with 'cycles per operation')."]
    if missing:
        sections.append(r.kv("Fault-tolerant estimate", [("needs", ", ".join(missing))], estimate=True, notes=ft_notes))
    else:
        p, pth, A, eps, cyc = (float(have[k]) for k in ("p", "p_th", "A", "eps_L", "cycle_s"))
        if p >= pth:
            sections.append(r.kv("Fault-tolerant estimate", [("result", "p ≥ p_th: below threshold is required for the surface code to suppress errors")], estimate=True, notes=ft_notes))
        else:
            d = 3
            while A * (p / pth) ** ((d + 1) / 2) > eps * (1 + 1e-9) and d < 199:  # tolerance: rounding at the boundary
                d += 2
            if A * (p / pth) ** ((d + 1) / 2) > eps * (1 + 1e-9):
                sections.append(r.kv("Fault-tolerant estimate", [("result", "the target logical error needs a code distance above 199 with these constants")], estimate=True, notes=ft_notes))
                return r.report("Resource estimate", sections)
            nlog = int(_p(payload, "logical_qubits", m["qubits"]))
            ops = int(_p(payload, "logical_ops", m["gates"]))
            cpo = float(_p(payload, "cycles_per_op", d))
            items = [("code distance d", d), ("logical error per round at d", A * (p / pth) ** ((d + 1) / 2)), ("logical qubits", nlog), ("physical qubits (data + measurement)", nlog * (2 * d * d - 1)),
                     ("logical operations", ops), ("runtime (s) = operations × cycles per operation × cycle time", ops * cpo * cyc)]
            fq, ft = _p(payload, "factory_qubits"), _p(payload, "factory_time_s")
            if tcount is not None and fq is not None and ft is not None:
                items += [("magic states (T-count)", tcount), ("factory qubits (yours)", float(fq)), ("T-state production time (s), one factory", tcount * float(ft))]
            else:
                items += [("magic-state factories", "needs the T-count (exact Clifford+T) and your factory size and time")]
            sections.append(r.kv("Fault-tolerant estimate", items, estimate=True, notes=ft_notes))
    return r.report("Resource estimate", sections, notes=["Near-term counts and fault-tolerant estimates are separate: the first is this circuit on this target, the second a model with your constants."])


def verify(ctx: Any, payload: Any) -> dict[str, Any]:
    sdk = ctx.sdk
    r = sdk.report
    src, comp, qtd, target = _circuit(ctx, payload)
    chk = sdk.verify.compiled_matches(src, comp)
    sections = [r.kv("Compiled against source (Studio's compile check)", [("same operation", chk.get("passed")), ("method", chk.get("method")), ("max difference", chk.get("max_difference")), ("reason", chk.get("reason"))])]
    if src.num_clbits and comp.num_clbits:
        a = sdk.noise.run(src, [], shots=8000, seed=11)["counts"]
        b = sdk.noise.run(comp, [], shots=8000, seed=12)["counts"]
        sections.append(r.kv("Measured distributions, source vs compiled (MENOS, 8000 shots each)", [("total variation distance", sdk.verify.tvd(sdk.verify.normalise(a), sdk.verify.normalise(b))),
                                                                                                      ("shots for TVD ≤ 0.05 at 95% (sufficient)", sdk.verify.shots_for(0.05, len(set(a) | set(b)), 0.95))]))
    qa, qb = _p(payload, "qasm_a"), _p(payload, "qasm_b")
    if qa and qb:
        eq = sdk.verify.equivalent(qa, qb)
        sections.append(r.kv("Your two circuits", [("equivalent (exact unitary, up to global phase)", eq["equivalent"]), ("max difference", eq.get("max_difference")), ("reason", eq.get("reason"))]))
    return r.report("Verification", sections)


def _counts_of(qeg: dict[str, Any]) -> dict[str, int] | None:
    def find(v: Any) -> dict[str, int] | None:
        if isinstance(v, dict):
            if v and all(isinstance(k, str) and set(k) <= {"0", "1"} for k in v) and all(isinstance(x, int) for x in v.values()):
                return v
            for x in v.values():
                f = find(x)
                if f:
                    return f
        if isinstance(v, list):
            for x in v:
                f = find(x)
                if f:
                    return f
        return None

    for st in qeg.get("stages") or []:
        c = find((st.get("results") or {}).get("outputs"))
        if c:
            return c
    return None


def experiment(ctx: Any, payload: Any) -> dict[str, Any]:
    """Reliability across runs of the same workflow: per-outcome frequencies and intervals, homogeneity, drift."""
    from scipy.stats import chi2_contingency, linregress

    sdk = ctx.sdk
    r = sdk.report
    runs = [(x.get("id"), x.get("created"), _counts_of(x["qeg"])) for x in (payload or {}).get("runs") or []]
    runs = [x for x in runs if x[2]]
    if len(runs) < 2:
        raise ValueError("pick at least two runs with measured counts")
    runs.sort(key=lambda x: x[1] or 0)
    outcomes = sorted({k for _, _, c in runs for k in c})
    rows, table = [], []
    for rid, created, c in runs:
        n = sum(c.values())
        table.append([c.get(k, 0) for k in outcomes])
        top = max(c, key=c.get)
        lo, hi = sdk.verify.wilson(c[top], n, 0.95)
        rows.append([str(rid)[-8:], created, n, top, c[top] / n, lo, hi])
    sections = [r.table("Runs (oldest first)", ["run", "created", "shots", "most frequent", "frequency", "95% low", "high"], rows)]
    arr = np.array(table)
    arr = arr[:, arr.sum(axis=0) > 0]
    chi = chi2_contingency(arr)
    sections.append(r.kv("Are the runs from the same distribution? (chi-squared test of homogeneity)", [("p-value", float(chi.pvalue)), ("consistent at 1%", bool(chi.pvalue >= 0.01)), ("runs", len(runs))]))
    if len(runs) >= 5:
        main = outcomes[int(np.argmax(arr.sum(axis=0)))] if len(outcomes) == arr.shape[1] else outcomes[0]
        freqs = [c.get(main, 0) / sum(c.values()) for _, _, c in runs]
        lr = linregress(range(len(freqs)), freqs)
        sections.append(r.kv(f"Drift of P({main}) over the runs", [("slope per run", float(lr.slope)), ("p-value", float(lr.pvalue)), ("drift detected at 1%", bool(lr.pvalue < 0.01))]))
    else:
        sections.append(r.text("Drift", f"Not assessed: {len(runs)} runs; drift is looked for from 5 runs on."))
    n_mean = int(np.mean([sum(c.values()) for _, _, c in runs]))
    sections.append(r.kv("Shots", [("mean shots per run", n_mean), ("shots for TVD ≤ 0.05 at 95% (sufficient)", sdk.verify.shots_for(0.05, len(outcomes), 0.95))]))
    return r.report("Experiment reliability", sections)


def recommend(ctx: Any, payload: Any) -> dict[str, Any]:
    sdk = ctx.sdk
    r = sdk.report
    b = budget(ctx, payload)
    contrib = {i["label"]: i["value"] for i in b["sections"][0]["items"]}
    src, comp, qtd, target = _circuit(ctx, payload)
    recs = []
    two, one, ro = contrib.get("two-qubit gates (sum of errors)") or 0, contrib.get("single-qubit gates (sum of errors)") or 0, contrib.get("readout (sum of errors)") or 0
    deco = next((v for k, v in contrib.items() if k.startswith("decoherence") and v is not None), 0) or 0
    routing = contrib.get("of the two-qubit term, extra gates from translation and routing")
    total = two + one + ro + deco
    if total and two / total >= 0.4:
        recs.append(["reduce two-qubit count or depth", f"two-qubit errors are {two / total * 100:.0f}% of the budget ({two:.3g})", "compare levels and compilers in the Compiler Observatory's lab"])
    if routing and two and routing / two >= 0.3:
        recs.append(["choose a better-connected region", f"extra two-qubit gates from routing account for {routing:.3g} of {two:.3g}", "a layout on qubits that are directly coupled"])
    props = qtd["qubits"].get("properties") or []
    used = {comp.find_bit(q).index for i in comp.data for q in i.qubits}
    ros = [p.get("readout_error") for p in props if p.get("readout_error") is not None]
    if ros:
        med = float(np.median(ros))
        bad = [p["index"] for p in props if p["index"] in used and p.get("readout_error") and p["readout_error"] > 2 * med]
        if bad:
            recs.append(["avoid unfavourable calibration", f"qubits {bad} have readout error over twice the median ({med:.3g})", "map onto other qubits"])
    if total and deco / total >= 0.3:
        recs.append(["reduce idle intervals", f"decoherence over the run is {deco / total * 100:.0f}% of the budget", "shorter schedules; dynamical decoupling where the target supports it"])
    if total and ro / total >= 0.3:
        recs.append(["readout mitigation", f"readout is {ro / total * 100:.0f}% of the budget", "MENOS's readout-mitigated runs (calibration circuits) can correct it statistically"])
    return r.report("Recommendations", [r.table("From the budget's numbers", ["recommendation", "evidence", "what could help"], recs, empty="No rule fired.", estimate=True)],
                    notes=["Rules on the error budget (an estimate). Thresholds: 40% two-qubit share, 30% routing / decoherence / readout share, 2× median readout error."])


def report(ctx: Any, payload: Any) -> dict[str, Any]:
    """Budget, resources and verification in one report, saved as HTML and JSON in the extension's folder."""
    r = ctx.sdk.report
    parts = [budget(ctx, payload), resources(ctx, payload), verify(ctx, payload)]
    rep = r.report("Reliability report", [dict(sec, title=f"{p['title']}: {sec.get('title', '')}") for p in parts for sec in p["sections"]],
                   notes=[n for p in parts for n in p["notes"]])
    rep["saved"] = ctx.sdk.report.save(rep, ctx.data / "reports", "reliability")
    return rep
