"""The example's service code: runs in its own process, uses only the Qaulium SDK (ctx.sdk)."""


def summarize(ctx, payload):
    """Compile the open workflow (without running it) and say what the compiler did, stage by stage."""
    workflow = (payload or {}).get("workflow") or {}
    graph = workflow.get("graph")
    if not graph:
        raise ValueError("no workflow was sent")
    target = ctx.setting("examples.hello.target", "backend:menos") or "backend:menos"
    qeg = ctx.sdk.qeg.observe(graph, target, snapshots=False)
    stages = []
    for st in qeg["stages"]:
        if st.get("compiled") is None:
            stages.append({"stage": st["id"], "note": st.get("note", "not compiled")})
            continue
        passes = st["compile"]["passes"] or []
        changed = [p["pass"] for p in passes if p.get("added") or p.get("removed")]
        stages.append({
            "stage": st["id"],
            "nodes": st["nodes"],
            "source": st["source"]["metrics"],
            "compiled": st["compiled"]["metrics"],
            "passes": len(passes),
            "passes_that_changed_the_circuit": changed,
            "compile_ms": st["compile"]["compile_ms"],
        })
    ctx.log(f"compiled {workflow.get('name')!r} for {target}: {len(stages)} stage(s)")
    return {"workflow": workflow.get("name"), "target": target, "stages": stages, "unavailable": qeg["unavailable"]}
