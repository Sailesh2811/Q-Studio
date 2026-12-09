"""Reliability Analyzer: noise models simulated on MENOS, error budgets and fault-tolerant resource estimates (every figure
labelled computed, simulated, measured or estimated; every constant cited or supplied by you), verification and
regression testing, a noise model designer, and reliability across runs. The reusable logic is in
``qaulium_sdk.reliability``; this module reads a command's inputs and lays out the report."""

from __future__ import annotations

import json
import re
from typing import Any

import numpy as np

EST = "Estimate under stated assumptions; error contributions are not always additive, and multiplying gate fidelities is not a universally valid prediction."
SIM = "Simulated: a noise model run on MENOS's exact noisy engine (shots are sampled). It shows what the model implies, not what a device does."
FT_MODEL = "Model, not a measurement: published formulas with the constants you supply; the output is an estimate under those assumptions."


def _p(payload: Any, key: str, default: Any = None) -> Any:
    v = (payload or {}).get(key)
    return default if v in (None, "") else v


def _f(payload: Any, key: str) -> float | None:
    v = _p(payload, key)
    return None if v is None else float(v)


def _circuit(ctx: Any, payload: Any) -> tuple[Any, Any, dict[str, Any] | None, str]:
    """The first compiled stage for the target (and its source)."""
    target = _p(payload, "target", "backend:menos")
    w = ctx.sdk.workload.stages(payload, target, optimization_level=int(_p(payload, "level", 1)))
    st = w["stages"][0]
    qtd = ctx.sdk.qtd.get(target)
    return st["source"], st["compiled"], qtd, target


def calibration_model(qtd: dict[str, Any], circuit: Any) -> tuple[list[dict[str, Any]], list[str]]:
    """Noise rules from a target's calibration (see ``qaulium_sdk.reliability.from_calibration``)."""
    from qaulium_sdk import reliability

    return reliability.from_calibration(qtd, circuit)


def _model_from_payload(payload: Any, qtd: dict[str, Any] | None, circuit: Any, rel: Any) -> tuple[list[dict[str, Any]], list[str], str]:
    """The model a noise command uses: an imported document, a target's calibration, or one channel from the form."""
    if _p(payload, "model_json"):
        doc = rel.import_model(_p(payload, "model_json"))
        return doc["rules"], [f"imported model {doc['name']!r}"] + [i["message"] for i in doc["issues"]], f"imported: {doc['name']}"
    source = _p(payload, "model", "calibration")
    if source == "calibration":
        model, notes = rel.from_calibration(qtd, circuit)
        return model, notes, "the target's calibration"
    params: dict[str, Any] = {}
    for k in ("p", "gamma", "lambda", "t1", "t2", "time", "p_excited", "px", "py", "pz", "angle"):
        if _p(payload, k) is not None:
            params[k] = float(_p(payload, k))
    for k in ("axis", "pauli"):
        if _p(payload, k):
            params[k] = str(_p(payload, k))
    if source == "crosstalk" and _p(payload, "coupling"):
        params["coupling"] = _pairs(str(_p(payload, "coupling")))
    rule: dict[str, Any] = {"channel": source, "params": params}
    if _p(payload, "gates"):
        rule["gates"] = [g.strip() for g in str(_p(payload, "gates")).split(",") if g.strip()]
    if _p(payload, "qubits"):
        rule["qubits"] = [int(q) for q in str(_p(payload, "qubits")).split(",") if q.strip()]
    model = [rule]
    if _p(payload, "readout"):
        model.append({"channel": "readout", "p01": float(_p(payload, "readout")), "p10": float(_p(payload, "readout"))})
    return model, [], source


def _pairs(text: str) -> list[list[int]]:
    """'0-1, 1-2' to [[0, 1], [1, 2]]."""
    try:
        return [[int(a), int(b)] for a, b in (s.strip().split("-") for s in text.split(",") if s.strip())]
    except ValueError as exc:
        raise ValueError("a coupling is a list of qubit pairs such as 0-1, 1-2") from exc


def _dist_rows(norm: dict[str, dict[str, float]], outcomes: list[str]) -> list[list[Any]]:
    return [[k, *[norm[n].get(k, 0.0) for n in norm]] for k in outcomes]


# -- noise ---------------------------------------------------------------------------------------------------


def noise(ctx: Any, payload: Any) -> dict[str, Any]:
    sdk = ctx.sdk
    r, rel = sdk.report, sdk.reliability
    _, circuit, qtd, target = _circuit(ctx, payload)
    model, notes, label = _model_from_payload(payload, qtd, circuit, rel)
    v = rel.validate_model(model, circuit.num_qubits)
    if not v["ok"]:
        raise ValueError("; ".join(i["message"] for i in v["issues"] if i["level"] == "error"))
    if not circuit.num_clbits:
        raise ValueError("the stage measures nothing: there is no distribution to compare")
    shots, seed = int(_p(payload, "shots", 8000)), int(_p(payload, "seed", 3))
    noisy = rel.run_model(circuit, v["rules"], shots=shots, seed=seed)
    ideal = rel.run_model(circuit, [], shots=shots, seed=seed)
    pn, pi = sdk.verify.normalise(noisy["counts"]), sdk.verify.normalise(ideal["counts"])
    hell = rel.hellinger_fidelity(pn, pi)
    iv = rel.tvd_interval(noisy["counts"], ideal["counts"], seed=seed)
    rows = [[k, pi.get(k, 0.0), pn.get(k, 0.0)] for k in sorted(set(pn) | set(pi))]
    rules_text = json.dumps(rel.export_model(v["rules"], name=label, source={"kind": "calibration-import", "target": target} if label.startswith("the target") else {"kind": "user-authored"}), indent=1)
    return r.report(f"Noise on {target}", [
        r.kv("Model", [("source", label), ("rules", len(v["rules"])), ("simulated on", f"{noisy['active_qubits']} active qubit(s)"), ("applied", "; ".join(noisy["applied"]))], notes=notes + [i["message"] for i in v["issues"]]),
        r.table(f"Distributions on MENOS ({shots} shots each, exact noisy engine, simulated)", ["outcome", "without noise", "with noise"], rows),
        r.kv("Effect (simulated)", [("total variation distance", iv["tvd"]), (f"{int(iv['confidence'] * 100)}% interval from shot noise", f"{iv['low']:.4g} to {iv['high']:.4g}"), ("Hellinger fidelity of the distributions", hell)],
             notes=[f"Interval: {iv['method']}; it is the spread caused by finite shots only."]),
        r.code("Model (qaulium-noise-model/v1 JSON; reusable)", rules_text[:12000])],
        notes=[SIM, "Leakage to a third level cannot be simulated (two-level qubits); 'leakage_proxy' is a labelled stand-in. Crosstalk is modelled onto the neighbours you list."])


# -- noise model designer ------------------------------------------------------------------------------------


def _safe(name: Any) -> str:
    s = re.sub(r"[^A-Za-z0-9_.-]", "_", str(name or "").strip())[:60].strip("._")
    if not s:
        raise ValueError("give the model a name (letters, digits, - _ .)")
    return s


def _rules_table(r: Any, rules: list[dict[str, Any]], title: str = "Rules") -> dict[str, Any]:
    rows = [[i, x["channel"], json.dumps({k: v for k, v in (x.get("params") or {}).items()} if x["channel"] != "readout" else {"p01": x["p01"], "p10": x["p10"]}), ", ".join(x.get("gates") or []) or "all gates", ", ".join(map(str, x.get("qubits") or [])) or "all qubits"] for i, x in enumerate(rules)]
    return r.table(title, ["#", "channel", "parameters", "after gates", "on qubits"], rows, empty="No rules: the model is the ideal circuit.")


def designer(ctx: Any, payload: Any) -> dict[str, Any]:
    """The Noise Model Designer's service: validate, import a target's calibration, preview a model on the open workflow,
    compare configurations, export (JSON, Qiskit code, Aer NoiseModel when installed) and keep named models."""
    sdk = ctx.sdk
    r, rel = sdk.report, sdk.reliability
    act = str(_p(payload, "action", "validate"))
    folder = ctx.data / "models"
    if act == "channels":
        return r.report("Channels", [r.table("Channels the designer can place", ["channel", "qubits", "parameters", "what it is", "source"], [[k, v["arity"] or "1 or 2", ", ".join(v["params"]), v["doc"], v["ref"]] for k, v in rel.CHANNELS.items()])], data={"channels": rel.CHANNELS})
    if act == "list":
        names = sorted(p.stem for p in folder.glob("*.json")) if folder.is_dir() else []
        return r.report("Saved noise models", [r.items("In this extension's data folder", names or ["none saved yet"])], data={"names": names})
    if act == "load":
        f = folder / f"{_safe(_p(payload, 'name'))}.json"
        if not f.is_file():
            raise ValueError(f"no saved model named {f.stem!r}")
        doc = rel.import_model(f.read_text(encoding="utf-8"))
        return r.report(f"Model {doc['name']}", [_rules_table(r, doc["rules"])], data={"model": doc["rules"], "document": {k: doc[k] for k in ("schema", "name", "description", "source", "assumptions")}})
    if act == "import":
        doc = rel.import_model(_p(payload, "text", ""))
        return r.report(f"Imported {doc['name']}", [_rules_table(r, doc["rules"])], notes=[i["message"] for i in doc["issues"]], data={"model": doc["rules"], "document": {k: doc[k] for k in ("schema", "name", "description", "source", "assumptions")}})
    if act == "validate" and not _p(payload, "workflow"):
        v = rel.validate_model(_p(payload, "model", []))
        return r.report("Validation", [r.table("Issues", ["rule", "level", "message"], [[i["rule"], i["level"], i["message"]] for i in v["issues"]], empty="No issues."), _rules_table(r, v["rules"], "Rules that will be used")], data={"model": v["rules"], "ok": v["ok"], "issues": v["issues"]})
    if act == "export":
        v = rel.validate_model(_p(payload, "model", []))
        if not v["ok"]:
            raise ValueError("; ".join(i["message"] for i in v["issues"] if i["level"] == "error"))
        doc = rel.export_model(v["rules"], name=str(_p(payload, "name", "noise model")), description=str(_p(payload, "description", "")), source=_p(payload, "source"), assumptions=list(_p(payload, "assumptions", [])))
        text = json.dumps(doc, indent=1)
        qm = rel.qiskit_noise_model(v["rules"])
        sections = [r.code("JSON (qaulium-noise-model/v1)", text), r.code("Qiskit code (builds a qiskit_aer NoiseModel)", qm["code"])]
        notes = list(qm["skipped"])
        notes.append("Aer NoiseModel loaded and exported as a dictionary." if qm["available"] else f"Aer NoiseModel dictionary: not available ({qm['reason']}).")
        saved = None
        if _p(payload, "save"):
            folder.mkdir(parents=True, exist_ok=True)
            f = folder / f"{_safe(doc['name'])}.json"
            f.write_text(text, encoding="utf-8")
            saved = str(f)
            notes.append(f"Saved to {saved}")
        return r.report(f"Export: {doc['name']}", sections, notes=notes, data={"document": doc, "json": text, "qiskit_code": qm["code"], "aer": qm.get("model"), "saved": saved})
    # the rest need the open workflow's circuit
    _, circuit, qtd, target = _circuit(ctx, payload)
    if act == "calibration":
        rules, notes = rel.from_calibration(qtd, circuit)
        if not rules:
            raise ValueError(f"{target} has no calibration for this circuit (no errors, durations or readout probabilities): choose a recorded device snapshot")
        src = rel.model_source_of(qtd)
        return r.report(f"Calibration of {target} for this circuit", [_rules_table(r, rules)], notes=notes + [f"Calibration: {src['calibration_date'] or 'no date'} (recorded snapshot; not a live device)."], data={"model": rules, "source": src})
    if act == "validate":
        v = rel.validate_model(_p(payload, "model", []), circuit.num_qubits)
        return r.report("Validation", [r.table("Issues", ["rule", "level", "message"], [[i["rule"], i["level"], i["message"]] for i in v["issues"]], empty="No issues."), _rules_table(r, v["rules"], "Rules that will be used")], data={"model": v["rules"], "ok": v["ok"], "issues": v["issues"]})
    if not circuit.num_clbits:
        raise ValueError("the stage measures nothing: there is no distribution to compare")
    shots, seed = int(_p(payload, "shots", 4000)), int(_p(payload, "seed", 3))
    if act == "preview":
        v = rel.validate_model(_p(payload, "model", []), circuit.num_qubits)
        if not v["ok"]:
            raise ValueError("; ".join(i["message"] for i in v["issues"] if i["level"] == "error"))
        cmp = rel.compare_models(circuit, {"model": v["rules"]}, shots=shots, seed=seed)
        t = cmp["to_ideal"]["model"]
        return r.report("Preview", [
            r.table(f"Distributions ({shots} shots each, simulated)", ["outcome", "ideal", "with the model"], _dist_rows({"ideal": cmp["ideal"], "model": cmp["distributions"]["model"]}, cmp["outcomes"])),
            r.kv("Effect (simulated)", [("total variation distance", t["tvd"]), ("95% interval from shot noise", f"{t['tvd_interval']['low']:.4g} to {t['tvd_interval']['high']:.4g}"), ("Hellinger fidelity", t["hellinger_fidelity"]), ("applied", "; ".join(cmp["applied"]["model"]) or "nothing matched")])],
            notes=[SIM] + [i["message"] for i in v["issues"]], data={"tvd": t["tvd"], "hellinger_fidelity": t["hellinger_fidelity"]})
    if act == "compare":
        configs = _p(payload, "models", [])
        if len(configs) < 1:
            raise ValueError("add at least one configuration to compare")
        models: dict[str, Any] = {}
        for c in configs:
            v = rel.validate_model(c.get("model", []), circuit.num_qubits)
            if not v["ok"]:
                raise ValueError(f"{c.get('name')}: " + "; ".join(i["message"] for i in v["issues"] if i["level"] == "error"))
            models[str(c.get("name"))] = v["rules"]
        cmp = rel.compare_models(circuit, models, shots=shots, seed=seed)
        to_ideal = [[n, t["tvd"], f"{t['tvd_interval']['low']:.4g} to {t['tvd_interval']['high']:.4g}", t["hellinger_fidelity"]] for n, t in cmp["to_ideal"].items()]
        pair = [[p["a"], p["b"], p["tvd"], f"{p['low']:.4g} to {p['high']:.4g}"] for p in cmp["pairwise"]]
        sections = [r.table(f"Distributions ({shots} shots each, simulated)", ["outcome", "ideal", *models], _dist_rows({"ideal": cmp["ideal"], **cmp["distributions"]}, cmp["outcomes"])),
                    r.table("Each configuration against the ideal (simulated)", ["configuration", "TVD", "95% interval (shot noise)", "Hellinger fidelity"], to_ideal)]
        if pair:
            sections.append(r.table("Configurations against each other (simulated)", ["a", "b", "TVD", "95% interval (shot noise)"], pair))
        return r.report("Compare noise configurations", sections, notes=[SIM, "Configurations are compared on the same circuit, shots and seed. A TVD difference smaller than the shot-noise interval is not a difference."])
    raise ValueError(f"unknown action {act!r}")


# -- error budget --------------------------------------------------------------------------------------------


def budget(ctx: Any, payload: Any) -> dict[str, Any]:
    sdk = ctx.sdk
    r, rel = sdk.report, sdk.reliability
    src, comp, qtd, target = _circuit(ctx, payload)
    b = rel.error_budget(src, comp, qtd, crosstalk_error=_f(payload, "crosstalk_error"))
    xt = b["crosstalk"]
    deco_known = b["decoherence"] is not None
    items = [("single-qubit gates (sum of errors)", b["one_qubit"]), ("two-qubit gates (sum of errors)", b["two_qubit"]), ("readout (sum of errors)", b["readout"]),
             ("decoherence over the run (Σ span/T2)" if deco_known else "decoherence (needs durations)", b["decoherence"]),
             ("of the two-qubit term, extra gates from translation and routing", b["routing"]), ("crosstalk", xt.get("estimate") if xt.get("available") else None), ("control", None),
             ("idle-period exposure (Σ idle time / T2)" if b["idle"] is not None else "idle-period exposure (needs durations)", b["idle"])]
    total = sum(v for k, v in items[:4] if v is not None)
    marks = [[i, b["cumulative"][i]] for i in sorted({0, len(b["cumulative"]) // 4, len(b["cumulative"]) // 2, (3 * len(b["cumulative"])) // 4, len(b["cumulative"]) - 1}) if b["cumulative"]]
    sections = [r.bars("Contributions", items, estimate=True, notes=[EST, "Control errors: the target's description gives no data. Crosstalk shows a value only when you give an error per simultaneous pair. The idle-period row is part of the decoherence row, shown separately because it is what the fidelity estimate uses."]),
                r.kv("Totals", [("sum of the contributions above", total), ("product of (1 − error) over rated operations (independent errors assumed)", b["operation_success_product"]),
                                ("estimated fidelity under the assumptions below (gates × readout × idle dephasing)", b["estimated_fidelity"]), ("rated operations", b["rated_operations"]),
                                ("operations without an error rate in the target", b["unrated"] or "none")], estimate=True, notes=[EST]),
                r.items("Assumptions behind the estimated fidelity", b["assumptions"], estimate=True)]
    if xt.get("available"):
        sections.append(r.kv("Crosstalk analysis", [("simultaneous two-qubit gate pairs on coupled neighbours (computed from the schedule)", xt["simultaneous_adjacent_two_qubit_pairs"]), ("error estimate (pairs × your error per pair)", xt["estimate"])], estimate=True, notes=[xt["note"]]))
    else:
        sections.append(r.kv("Crosstalk analysis", [("result", f"not available: {xt['reason']}")], estimate=True))
    sections += [r.table("Error-sensitive regions (windows of consecutive rated operations with the largest summed error)", ["first instruction", "last instruction", "sum of errors", "share of all rated error", "qubits", "gates"],
                         [[g["first_instruction"], g["last_instruction"], g["error_sum"], g["share"], ", ".join(map(str, g["qubits"])), " ".join(g["gates"])] for g in b["regions"]], estimate=True, empty="No rated operations."),
                 r.table("Error exposure along the circuit (cumulative sum of rated errors)", ["operation #", "cumulative"], marks, estimate=True),
                 r.bars("Most error-sensitive qubits (sum of rated errors on each)", sorted(b["per_qubit"].items(), key=lambda kv: -kv[1])[:10], estimate=True)]
    if b["idle_by_qubit"]:
        sections.append(r.bars("Idle-period exposure by qubit (idle time / T2)", sorted(b["idle_by_qubit"].items(), key=lambda kv: -kv[1])[:10], estimate=True))
    if _p(payload, "level2") is not None:
        w2 = sdk.workload.stages(payload, target, optimization_level=int(_p(payload, "level2")))
        alt = w2["stages"][0]["compiled"]
        errs = {(ins["name"], tuple(pq["qubits"])): float(pq["error"]) for ins in qtd.get("instructions") or [] for pq in ins.get("per_qubits") or [] if pq.get("error") is not None}
        a2 = sum(errs.get((i.operation.name, tuple(alt.find_bit(q).index for q in i.qubits)), 0.0) for i in alt.data if i.operation.name not in ("barrier", "measure"))
        sections.append(r.kv(f"Alternative: level {_p(payload, 'level2')}", [("sum of rated gate errors", a2), ("this compile", b["one_qubit"] + b["two_qubit"])], estimate=True))
    return r.report(f"Error budget on {target}", sections, notes=[f"Calibration: {qtd['source'].get('calibration_date') or 'none in this target'} ({qtd['source']['kind']}). Every figure on this page is an estimate from the target's recorded errors; none is a measurement of a run."])


# -- resources -----------------------------------------------------------------------------------------------


def resources(ctx: Any, payload: Any) -> dict[str, Any]:
    sdk = ctx.sdk
    r, rel = sdk.report, sdk.reliability
    src, comp, qtd, target = _circuit(ctx, payload)
    m = sdk.circuit.metrics(src)
    mc = sdk.circuit.metrics(comp)
    items = [("logical qubits (source)", m["qubits"]), ("physical qubits used after compiling", mc["active_qubits"]), ("ancillas added by the compile", max(0, mc["active_qubits"] - m["active_qubits"])),
             ("gates", mc["gates"]), ("single-qubit gates", mc["single_qubit"]), ("two-qubit gates", mc["two_qubit"]), ("measurements", mc["measurements"]), ("depth", mc["depth"]), ("two-qubit depth", mc["two_qubit_depth"])]
    sched = sdk.circuit.schedule(comp, qtd)
    timed = sched["unit"] == "seconds"
    items.append(["execution time (critical path; target's recorded durations)" if timed else "execution time", sched["total"] if timed else None])
    shots = _p(payload, "shots")
    if shots is not None and timed:
        items.append((f"time for {int(shots)} shots (excluding the repetition delay unless you give one)", int(shots) * (sched["total"] + float(_p(payload, "rep_delay_s", 0)))))
    sections = [r.kv("Near-term (this circuit, as compiled for the target)", items, notes=["Counts are exact for the compiled circuit. Durations come from the target's recorded calibration."] + ([sched["note"]] if sched.get("note") else []))]
    tc = rel.t_counts(src)
    sections.append(r.kv("T gates (exact Clifford+T rewrite)", [("T-count", tc["t_count"]), ("T-depth", tc["t_depth"]), ("non-Clifford rotations (need synthesis; not counted in the T-count)", tc["rotations"]), ("why not available", tc["why"])]))
    notes = [f"Surface code: {rel.SURFACE_CODE_FORMULA}.", "Logical operations take d code cycles each here (a common convention; give another with 'cycles per operation').", FT_MODEL]
    preset = _p(payload, "preset")
    have = {k: _f(payload, k) for k in ("p", "p_th", "A", "eps_L", "cycle_s")}
    if preset:
        if preset not in rel.FT_PRESETS:
            raise ValueError(f"unknown preset {preset!r}; known: {', '.join(rel.FT_PRESETS)}")
        notes.append(f"Preset {preset}: A = {rel.FT_PRESETS[preset]['A']}, p_th = {rel.FT_PRESETS[preset]['p_th']} ({rel.FT_PRESETS[preset]['source']}). A model value, not a measurement of any device.")
        have["A"] = have["A"] if have["A"] is not None else rel.FT_PRESETS[preset]["A"]
        have["p_th"] = have["p_th"] if have["p_th"] is not None else rel.FT_PRESETS[preset]["p_th"]
    else:
        notes.append("Every constant is yours; nothing is assumed unless you pick a preset.")
    need = {"p": "physical error rate p", "p_th": "threshold p_th", "A": "prefactor A", "eps_L": "target logical error per logical operation", "cycle_s": "code cycle time (s)"}
    missing = [v for k, v in need.items() if have[k] is None]
    if missing:
        sections.append(r.kv("Fault-tolerant estimate", [("needs", ", ".join(missing))], estimate=True, notes=notes))
        return r.report("Resource estimate", sections, notes=["Near-term counts and fault-tolerant estimates are separate: the first is this circuit on this target, the second a model with your constants."])
    est = rel.ft_estimate(p=have["p"], p_th=have["p_th"], a=have["A"], eps_l=have["eps_L"], cycle_s=have["cycle_s"], logical_qubits=int(_p(payload, "logical_qubits", m["qubits"])), logical_ops=int(_p(payload, "logical_ops", m["gates"])),
                          logical_depth=mc["depth"], cycles_per_op=_f(payload, "cycles_per_op"), distance=int(_p(payload, "distance")) if _p(payload, "distance") else None,
                          t_count=_p_int(payload, "t_count", tc["t_count"]), rotations=tc["rotations"], synth_eps=_f(payload, "synth_eps"), p_t_raw=_f(payload, "p_t_raw"),
                          routing_overhead=float(_p(payload, "routing_overhead", 0)), factory_tiles=_f(payload, "factory_tiles"), factory_cycles_per_round=_f(payload, "factory_cycles"),
                          n_factories=int(_p(payload, "n_factories", 1)), factory_qubits=_f(payload, "factory_qubits"), factory_time_s=_f(payload, "factory_time_s"))
    notes = notes[:1] + [f for f in est["formulas"][1:]] + notes[1:]
    if not est["ok"]:
        sections.append(r.kv("Fault-tolerant estimate", [("result", est["reason"])], estimate=True, notes=notes))
        return r.report("Resource estimate", sections, notes=["Near-term counts and fault-tolerant estimates are separate: the first is this circuit on this target, the second a model with your constants."])
    ft = [("code distance d", est["distance"]), ("logical error per round at d", est["logical_error_per_round"]), ("meets the logical error target", est["meets_target"]), ("logical qubits", est["logical_qubits"]),
          ("physical qubits (data + measurement)", est["data_and_measurement_qubits"]), ("physical qubits per logical qubit", est["physical_per_logical"]), ("routing overhead qubits (your factor)", est["routing_qubits"]),
          ("logical operations", est["logical_ops"]), ("runtime (s) = operations × cycles per operation × cycle time", est["runtime_s"]), ("runtime (s) from the circuit's depth instead of its gate count", est.get("runtime_depth_s")),
          ("probability that some logical operation fails (union bound: operations × logical error)", est["logical_failure_union_bound"])]
    if est.get("warning"):
        notes.append(est["warning"])
    sections.append(r.kv("Fault-tolerant estimate", ft, estimate=True, notes=notes))
    f = est.get("factory")
    if f:
        fi = [("T states needed", f["t_states"]), ("raw T-state error" + (" (assumed equal to p)" if f["raw_t_error_assumed"] else " (yours)"), f["raw_t_error"]), ("target error per T state", f["target_error"]),
              ("15-to-1 distillation levels needed", f["levels"] if f["reached"] else None), ("error after each level", f["errors"]), ("reaches the target", f["reached"]), ("raw states per distilled state", f["raw_states_per_output"]),
              ("raw states in total", f["raw_states_total"]), ("factory physical qubits", f.get("factory_physical_qubits")), ("time per T state (s)", f.get("time_per_t_state_s")), ("T-state production time (s), all factories", f.get("production_time_s")),
              ("total physical qubits (data + routing + factories)", est.get("total_physical_qubits")), ("not available because", f["reason"] or (None if f.get("factory_physical_qubits") else "give the factory's logical size and cycles per round, or its physical qubits and time per T state"))]
        sections.append(r.kv("Magic-state factory (model)", fi, estimate=True, notes=[rel.DISTILLATION_FORMULA, "Footprint and timing need numbers for your factory design; none is assumed."] + ([est["synthesis_note"]] if est.get("synthesis_note") else [])))
    elif tc["t_count"] is None and not _p(payload, "t_count"):
        sections.append(r.kv("Magic-state factory (model)", [("needs", "a T-count: this circuit has no exact Clifford+T form; give one ('T-count override'), or a synthesis precision to count its rotations")], estimate=True))
    elif est.get("synthesis_note"):
        sections.append(r.text("Rotation synthesis", est["synthesis_note"], estimate=True))
    return r.report("Resource estimate", sections, notes=["Near-term counts and fault-tolerant estimates are separate: the first is this circuit on this target, the second a model with your constants."])


def _p_int(payload: Any, key: str, default: Any) -> Any:
    v = _p(payload, key)
    return default if v is None else int(v)


# -- verification --------------------------------------------------------------------------------------------


def _parse_counts(text: Any, name: str) -> dict[str, int]:
    try:
        d = json.loads(text) if isinstance(text, str) else text
        out = {str(k): int(v) for k, v in d.items()}
        if not out or any(v < 0 for v in out.values()) or sum(out.values()) == 0:
            raise ValueError
        return out
    except (ValueError, AttributeError, TypeError) as exc:
        raise ValueError(f"{name} must be JSON counts such as {{\"00\": 510, \"11\": 490}}") from exc


def verify(ctx: Any, payload: Any) -> dict[str, Any]:
    sdk = ctx.sdk
    r, rel = sdk.report, sdk.reliability
    src, comp, qtd, target = _circuit(ctx, payload)
    chk = sdk.verify.compiled_matches(src, comp)
    sections = [r.kv("Compiled against source (Studio's compile check)", [("same operation", chk.get("passed")), ("method", chk.get("method")), ("max difference", chk.get("max_difference")), ("reason", chk.get("reason"))])]
    if src.num_clbits and comp.num_clbits:
        a = rel.run_model(src, [], shots=8000, seed=11)["counts"]
        b = rel.run_model(comp, [], shots=8000, seed=12)["counts"]
        cmpd = rel.distribution_comparison(a, b)
        sections.append(r.kv("Measured distributions, source vs compiled (MENOS, 8000 shots each)", [("total variation distance", cmpd["tvd"]), ("95% interval (bootstrap)", f"{cmpd['low']:.4g} to {cmpd['high']:.4g}"), ("p-value: same distribution", cmpd["p_value"]),
                                                                                                      ("shots for TVD ≤ 0.05 at 95% (sufficient)", sdk.verify.shots_for(0.05, len(set(a) | set(b)), 0.95))],
                             notes=["Both are simulations on MENOS (the same engine), so this checks the compile, not a device."]))
    if _p(payload, "all_levels"):
        rows = []
        for lv in (0, 1, 2, 3):
            st = sdk.workload.stages(payload, target, optimization_level=lv)["stages"][0]
            c = sdk.verify.compiled_matches(st["source"], st["compiled"])
            mm = sdk.circuit.metrics(st["compiled"])
            rows.append([lv, c.get("passed"), c.get("max_difference"), mm["gates"], mm["two_qubit"], mm["depth"], c.get("reason")])
        sections.append(r.table("Compiler transformation validation (every optimisation level, computed)", ["level", "operation preserved", "max difference", "gates", "two-qubit gates", "depth", "reason"], rows,
                                notes=["Each level's compiled circuit is checked against the same source with layout and routing accounted for."]))
    qa, qb = _p(payload, "qasm_a"), _p(payload, "qasm_b")
    if qa and qb:
        eq = sdk.verify.equivalent(qa, qb)
        sections.append(r.kv("Your two circuits", [("equivalent (exact unitary, up to global phase)", eq["equivalent"]), ("max difference", eq.get("max_difference")), ("reason", eq.get("reason"))]))
        try:
            u = rel.unitary_comparison(qa, qb)
            sections.append(r.kv("Unitary comparison (computed)", [("process fidelity |Tr(U†V)|² / d²", u.get("process_fidelity")), ("distance after the best global phase", u.get("max_difference")), ("qubits", u.get("qubits")), ("reason", u.get("reason"))]))
            s = rel.state_equivalence(qa, qb)
            sections.append(r.kv("State equivalence from |0…0⟩ (computed)", [("same state up to global phase", s["equivalent"]), ("fidelity", s.get("fidelity")), ("reason", s.get("reason"))]))
            rd = rel.randomised_equivalence(qa, qb, trials=int(_p(payload, "trials", 24)), seed=int(_p(payload, "seed", 0)))
            sections.append(r.kv("Randomised testing", [("no counterexample found", rd["equivalent"]), ("worst fidelity over the trials", rd.get("worst_fidelity")), ("trials", rd["trials"]), ("reading", rd.get("interpretation"))],
                                 notes=["Random input states, exact simulation. A counterexample proves the circuits differ; agreement is evidence."]))
            pc = rel.pauli_comparison(qa, qb)
            sections.append(r.table("Operator-level check: Pauli expectations on the output state (computed)", ["observable", "circuit A", "circuit B", "difference"], [[x["pauli"], x["a"], x["b"], x["difference"]] for x in pc["rows"]]))
        except (ValueError, RuntimeError, Exception) as exc:  # noqa: BLE001 - a circuit with measurement or control flow
            sections.append(r.text("Exact comparisons", f"not available: {str(exc)[:300]}"))
    if _p(payload, "counts_a") and _p(payload, "counts_b"):
        ca, cb = _parse_counts(_p(payload, "counts_a"), "Counts A"), _parse_counts(_p(payload, "counts_b"), "Counts B")
        d = rel.distribution_comparison(ca, cb)
        sections.append(r.kv("Your two measured distributions", [("shots A, B", d["shots"]), ("total variation distance", d["tvd"]), ("95% interval (bootstrap)", f"{d['low']:.4g} to {d['high']:.4g}"), ("what shot noise alone gives (median, 95th percentile)", f"{d['null_tvd_median']:.4g}, {d['null_tvd_95']:.4g}"),
                                                                           ("p-value: same distribution", d["p_value"]), ("consistent with one distribution at 1%", d["same_distribution_at_1pct"])], notes=[d["method"]]))
    return r.report("Verification", sections)


def regression(ctx: Any, payload: Any) -> dict[str, Any]:
    """Regression testing: keep the open workflow's circuit (and its compile for the target) as a named baseline in this
    extension's data folder, and later compare the workflow with it."""
    sdk = ctx.sdk
    r, rel = sdk.report, sdk.reliability
    act = str(_p(payload, "action", "compare"))
    folder = ctx.data / "baselines"
    if act == "list":
        names = sorted(p.stem for p in folder.glob("*.json")) if folder.is_dir() else []
        return r.report("Baselines", [r.items("Stored in this extension's data folder", names or ["none yet"])])
    f = folder / f"{_safe(_p(payload, 'name'))}.json"
    if act == "delete":
        if not f.is_file():
            raise ValueError(f"no baseline named {f.stem!r}")
        f.unlink()
        return r.report("Baseline deleted", [r.text("Deleted", f.stem)])
    src, comp, qtd, target = _circuit(ctx, payload)
    if act == "save":
        folder.mkdir(parents=True, exist_ok=True)
        doc = {"saved_for": target, "level": int(_p(payload, "level", 1)), "source": rel.baseline_record(src, name=f.stem, note=str(_p(payload, "note", ""))), "compiled": rel.baseline_record(comp, name=f.stem)}
        f.write_text(json.dumps(doc), encoding="utf-8")
        m = doc["source"]["metrics"]
        return r.report(f"Baseline {f.stem} saved", [r.kv("Stored", [("target and level", f"{target}, level {doc['level']}"), ("source circuit hash", doc["source"]["hash"][:16]), ("source gates / two-qubit / depth", f"{m['gates']} / {m['two_qubit']} / {m['depth']}"),
                                                                    ("exact output distribution stored", doc["source"]["probabilities"] is not None), ("file", str(f))])])
    if act != "compare":
        raise ValueError(f"unknown action {act!r}")
    if not f.is_file():
        raise ValueError(f"no baseline named {f.stem!r}: save one first")
    doc = json.loads(f.read_text(encoding="utf-8"))
    out = []
    for key, now in (("source", src), ("compiled", comp)):
        c = rel.baseline_compare(doc[key], now)
        eq = c["equivalence"] or {}
        out.append(r.kv(f"{key.capitalize()} circuit against the baseline", [("verdict", c["verdict"]), ("identical text", c["identical"]), ("operation equivalent", eq.get("equivalent")), ("process fidelity", eq.get("process_fidelity")),
                                                                              ("TVD of exact output distributions", c["probability_tvd"]), ("metric changes (before, after)", c["metric_changes"] or "none")]))
    note = f"Baseline was saved for {doc['saved_for']} at level {doc['level']}; compared with {target} at level {int(_p(payload, 'level', 1))}." + (" The compiled comparison is only meaningful for the same target and level." if (doc["saved_for"], doc["level"]) != (target, int(_p(payload, "level", 1))) else "")
    return r.report(f"Regression against {f.stem}", out, notes=[note, "Output distributions are exact (computed from the statevector), not sampled."])


# -- experiment reliability ----------------------------------------------------------------------------------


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
    """Reliability across runs of the same workflow (counts of runs you pick, or counts you paste)."""
    sdk = ctx.sdk
    r, rel = sdk.report, sdk.reliability
    from qaulium_sdk.reliability import MIN_RUNS_DISPERSION, MIN_RUNS_DRIFT

    runs = []
    for x in (payload or {}).get("runs") or []:
        c = _counts_of(x["qeg"])
        if c:
            runs.append({"id": x.get("id"), "created": x.get("created"), "counts": c, "calibration": rel.find_calibration(x["qeg"])})
    for i, x in enumerate((payload or {}).get("manual") or []):
        runs.append({"id": x.get("id", f"pasted-{i + 1}"), "created": x.get("created", 10**12 + i), "counts": _parse_counts(x.get("counts"), f"pasted run {i + 1}"), "calibration": x.get("calibration")})
    if len(runs) < 2:
        raise ValueError("pick at least two runs with measured counts")
    runs.sort(key=lambda x: x["created"] or 0)
    e = rel.experiment_stats(runs)
    main = e["main_outcome"]
    rows = [[str(p["id"])[-8:], p["created"], p["shots"], p["top"], p["top_frequency"], p["top_low"], p["top_high"]] for p in e["per_run"]]
    sections = [r.table("Runs (oldest first)", ["run", "created", "shots", "most frequent", "frequency", "95% low", "high"], rows, notes=["Measured: counts of the runs, with Wilson 95% intervals (Wilson 1927)."]),
                r.table(f"P({main}) in each run (measured, Wilson 95%)", ["run", "frequency", "95% low", "high", "interval half-width"], [[str(p["id"])[-8:], p["main_frequency"], p["main_low"], p["main_high"], p["halfwidth"]] for p in e["per_run"]])]
    h = e["homogeneity"]
    sections.append(r.kv("Are the runs from the same distribution? (chi-squared test of homogeneity)", [("p-value", h["p_value"] if h else None), ("consistent at 1%", h["consistent_at_1pct"] if h else None), ("runs", len(runs))], notes=["Measured counts, chi-squared test; a failure means the runs differ by more than shot noise."]))
    if len(runs) <= 12:
        sections.append(r.table("Execution against execution (measured)", ["run a", "run b", "TVD", "chi-squared p-value"], [[str(p["a"])[-8:], str(p["b"])[-8:], p["tvd"], p["p_value"]] for p in e["pairs"]]))
    d = e["dispersion"]
    if d:
        sections.append(r.kv(f"Noise variation of P({d['outcome']}) across runs (measured)", [("spread across runs (standard deviation)", d["sd_observed"]), ("spread shot noise alone would give", d["sd_shot_noise"]), ("variance ratio (1 = shot noise only)", d["ratio"]), ("p-value: no excess variation", d["p_value"])],
                             notes=["Dispersion test of the frequency across runs against the binomial; excess variance points to run-to-run changes (drift, calibration, queueing) beyond shot noise."]))
    else:
        sections.append(r.text("Noise variation", f"Not assessed: {len(runs)} runs; excess variation is looked for from {MIN_RUNS_DISPERSION} runs on."))
    dr = e["drift"]
    if dr:
        sections.append(r.kv(f"Drift of P({dr['outcome']}) over the runs", [("slope per run", dr["slope_per_run"]), ("p-value", dr["slope_p_value"]), ("Spearman rank correlation with run order", dr["spearman_rho"]), ("Spearman p-value", dr["spearman_p_value"]), ("drift detected at 1%", dr["drift_detected_at_1pct"])],
                             notes=[f"Needs at least {MIN_RUNS_DRIFT} runs; with {dr['runs']} runs only a large drift is detectable. Run order is the creation time."]))
    else:
        sections.append(r.text("Drift", f"Not assessed: {len(runs)} runs; drift is looked for from {MIN_RUNS_DRIFT} runs on."))
    cal = e["calibration"]
    if cal.get("tvd_between_groups"):
        sections.append(r.table("Calibration-aware comparison (runs grouped by their recorded calibration)", ["calibration", "runs", "shots"], [[g, v["runs"], v["shots"]] for g, v in cal["groups"].items()]))
        sections.append(r.kv("Between calibrations", [(f"TVD {t['a'][:10]} vs {t['b'][:10]}", t["tvd"]) for t in cal["tvd_between_groups"]] + [("chi-squared p-value across calibrations", cal["p_value"]), ("runs without a recorded calibration (left out)", cal["runs_without_calibration"])]))
    else:
        sections.append(r.text("Calibration-aware comparison", f"Not available: {cal['reason']}."))
    s = e["shots"]
    sections.append(r.kv("Shots", [("mean shots per run", s["mean"]), ("half-width of a frequency's 95% interval at that many shots (worst case)", s["halfwidth_worst_case_mean"]), (f"shots for a half-width of {s['target_halfwidth']} (worst case)", s["shots_for_halfwidth_worst_case"]),
                                   ("shots for TVD ≤ 0.05 at 95% (sufficient)", sdk.verify.shots_for(0.05, len(e["outcomes"]), 0.95))], notes=[s["note"]]))
    a = e["assessment"]
    sections.append(r.kv("Reproducibility assessment", [("verdict", a["verdict"]), ("because", "; ".join(a["reasons"])), ("rules", a["rules"])], notes=["A verdict from fixed rules over the measured statistics above; it is not a guarantee."]))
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
