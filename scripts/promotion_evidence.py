"""Evidence for promoting a stage from observe (PLAN.md §15 C2): would it have warned or blocked a good run?

    uv run python scripts/promotion_evidence.py [--calibrated] [--run-timeout 300]

Every bundled template (the physics templates left out: slow classical solves) is
run once with checks under the middleware host, on its first backend, on a
throwaway database (no network, no credentials, no hardware). ``--calibrated``
also runs each circuit template on ``aer_calibrated``, where S5 and S6 apply.
The templates are known-good, so for a stage in ``observe``:

* ``failed`` (or a failed item) is what promoting it to ``enforce`` would block:
  a **false positive** unless the finding is real (each one is listed to judge);
* ``warned`` is what promoting it to ``warn`` would show.

Writes ``bench/middleware/promotion.json`` and ``docs/middleware/PROMOTION.md``.
It promotes nothing: promotion is a change to ``config/middleware.yaml`` that needs
approval and zero false positives.
"""

from __future__ import annotations

import argparse
import json
import os
import tempfile
import time
from collections import Counter, defaultdict
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
tmp = tempfile.mkdtemp(prefix="qstudio-promotion-")
os.environ.update(QSTUDIO_DB=os.path.join(tmp, "runs.db"), QSTUDIO_OBJECTS_DIR=os.path.join(tmp, "objects"), QSTUDIO_AUTH="off", QSTUDIO_BATTERIES="off", QSTUDIO_SEED_CATALOG="off", QSTUDIO_PLATFORM_LOOPS="off", QSTUDIO_RATE_LIMITS="off", QSTUDIO_PIPELINE="middleware")

OUT_JSON = ROOT / "bench" / "middleware" / "promotion.json"
OUT_DOC = ROOT / "docs" / "middleware" / "PROMOTION.md"


def templates() -> list[tuple[str, dict[str, Any], str]]:
    out = []
    for p in sorted((ROOT / "templates" / "workflows").glob("*.qstudio.json")):
        name = p.name.removesuffix(".qstudio.json")
        if name.startswith("mp-"):
            continue
        doc = json.loads(p.read_text())
        backends = doc.get("backends") or (doc.get("run") or {}).get("backends") or ["menos"]
        out.append((name, doc["graph"], backends[0]))
    return out


def run_one(graph: dict[str, Any], backend: str, timeout: float) -> dict[str, Any]:
    from qstudio_api.auth import Principal
    from qstudio_api.main import pipeline, runs
    from qstudio_api.pipeline import Request
    from qstudio_api.runs import STOPPED

    who = Principal(user_id="local", email=None, name=None, org_id="local")
    run_id = pipeline.start(Request(graph=json.loads(json.dumps(graph)), backends=[backend], no_cache=True, conditions={backend: {"seed": 7}}), who, wait=True)
    rec = runs.wait(run_id, timeout)
    if rec is None or rec.get("status") not in STOPPED:
        runs.cancel(run_id)
        runs.wait(run_id, 60)
        return {"status": "timed_out"}
    for _ in range(100):  # S8 is written by the finish hook
        full = runs.store.get(run_id) or rec
        if full.get("middleware_post") is not None or rec.get("status") != "succeeded":
            return full
        time.sleep(0.1)
    return runs.store.get(run_id) or rec


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--calibrated", action="store_true", help="also run circuit templates on aer_calibrated")
    ap.add_argument("--run-timeout", type=float, default=300.0)
    args = ap.parse_args()
    from qstudio_middleware.policy import load_policy

    modes = load_policy().data["stages"]
    jobs = [(n, g, b) for n, g, b in templates()]
    if args.calibrated:
        jobs += [(n, g, "aer_calibrated") for n, g, b in templates() if b.startswith("aer_")]
    counts: dict[str, Counter[str]] = defaultdict(Counter)
    findings: list[dict[str, Any]] = []
    runs_out = []
    t0 = time.time()
    for i, (name, graph, backend) in enumerate(jobs, 1):
        rec = run_one(graph, backend, args.run_timeout)
        mw = rec.get("middleware") or {}
        row = {"template": name, "backend": backend, "status": rec.get("status"), "stages": {}}
        stages = list(mw.get("stages") or [])
        post = rec.get("middleware_post")
        if post:
            stages.append({"id": "s8_post (after the run)", "status": post.get("status"), "items": post.get("items") or [], "mode": modes.get("s8_post")})
        for st in stages:
            sid, status = st["id"], st.get("status") or "unknown"
            counts[sid][status] += 1
            row["stages"][sid] = status
            bad = [it for it in st.get("items") or [] if it.get("status") in ("error", "failed", "warning", "warned")]
            if status in ("failed", "warned") or bad:
                for it in bad or [{"status": status, "message": st.get("summary") or st.get("reason") or ""}]:
                    findings.append({"template": name, "backend": backend, "stage": sid, "mode": st.get("mode") or modes.get(sid.split(" ")[0]), "status": it.get("status"), "check": it.get("check"), "message": str(it.get("message") or "")[:240]})
        runs_out.append(row)
        print(f"[{i}/{len(jobs)}] {name} on {backend}: {rec.get('status')}", flush=True)
    data = {"measured": time.strftime("%Y-%m-%d"), "seconds": round(time.time() - t0), "modes": modes, "runs": runs_out, "counts": {k: dict(v) for k, v in sorted(counts.items())}, "findings": findings}
    OUT_JSON.write_text(json.dumps(data, indent=1, sort_keys=True) + "\n")
    OUT_DOC.write_text(render(data))
    print(f"wrote {OUT_JSON.relative_to(ROOT)} and {OUT_DOC.relative_to(ROOT)}; {len(findings)} finding(s)")
    return 0


def render(d: dict[str, Any]) -> str:
    statuses = sorted({s for c in d["counts"].values() for s in c})
    lines = [
        "# Stage promotion evidence",
        "",
        f"Measured {d['measured']} by `scripts/promotion_evidence.py` (generated; do not edit) on {len(d['runs'])} checked run(s) of the",
        "bundled templates under the middleware host (physics templates left out). Nothing was promoted: promotion",
        "changes `config/middleware.yaml` and needs approval and zero false positives (PLAN.md §15 C2).",
        "",
        "The templates are known-good. In an `observe` stage, `failed` is what `enforce` would have blocked and",
        "`warned` is what `warn` would have shown. Each finding is listed below to judge: a real problem in a",
        "template is a fix to the template; anything else is a false positive that rules promotion out.",
        "",
        "## Per stage",
        "",
        "| stage | mode now | " + " | ".join(statuses) + " |",
        "|---|---|" + "---|" * len(statuses),
    ]
    for sid, c in d["counts"].items():
        lines.append(f"| {sid} | {d['modes'].get(sid.split(' ')[0], '')} | " + " | ".join(str(c.get(s, 0)) for s in statuses) + " |")
    lines += ["", "## Runs that did not succeed", ""]
    bad_runs = [r for r in d["runs"] if r["status"] != "succeeded"]
    lines += [f"- {r['template']} on {r['backend']}: {r['status']}" for r in bad_runs] or ["None."]
    lines += ["", "## Findings (failed or warned, by stage)", ""]
    if not d["findings"]:
        lines.append("None.")
    else:
        lines += ["| stage | mode | template | backend | status | check | message |", "|---|---|---|---|---|---|---|"]
        for f in sorted(d["findings"], key=lambda f: (f["stage"], f["template"], f["backend"])):
            msg = f["message"].replace("|", "\\|").replace("\n", " ")
            lines.append(f"| {f['stage']} | {f['mode']} | {f['template']} | {f['backend']} | {f['status']} | {f.get('check') or ''} | {msg} |")
    return "\n".join(lines) + "\n"


if __name__ == "__main__":
    raise SystemExit(main())
