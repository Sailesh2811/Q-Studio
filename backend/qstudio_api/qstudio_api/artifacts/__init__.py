"""Artifacts: everything a run produces, saved automatically with lineage (Phase 1.8 Part A)."""

from __future__ import annotations

from collections.abc import Callable
from typing import Any

from . import recorder
from .service import ArtifactError, Artifacts, ArtifactStore, NewArtifact, RunContext

__all__ = ["ArtifactError", "ArtifactStore", "Artifacts", "NewArtifact", "RunContext", "hooks"]


def hooks(artifacts: Artifacts, drained: Callable[[str], int | None] | None = None) -> tuple[Callable[..., list[dict[str, Any]]], Callable[[dict[str, Any], str], None]]:
    """The run service's ``on_finished`` and ``on_cached`` callbacks for this store."""

    def on_finished(rec: dict[str, Any], result: dict[str, Any] | None, status: str) -> list[dict[str, Any]]:
        micro = drained(rec["id"]) if drained else None
        cost = {"micro_batteries": micro, "batteries": micro / 1_000_000} if micro is not None else None
        checkpoint = rec.get("checkpoint") if status != "succeeded" else None
        items = recorder.build({**rec, "result": result}, result, status, cost, checkpoint)
        out = artifacts.save(recorder.context(rec, result), items, complete=status == "succeeded")
        if out["skipped"] and not out["saved"]:
            return [{"type": "warning", "message": out["skipped"]}]
        events = [{"type": "warning", "message": out["skipped"] + " The simulation's stored frames and fields were kept."}] if out["skipped"] else []
        events += [{"type": "log", "message": f"Saved {len(out['saved'])} artifact{'s' if len(out['saved']) != 1 else ''}" + ("" if status == "succeeded" else f" (incomplete: the run {status})"), "artifacts": len(out["saved"])}]
        report = artifacts.enforce(rec["org_id"], rec.get("workflow_id"))
        if report["deleted"]:
            events.append({"type": "log", "message": f"Retention: deleted {len(report['deleted'])} older artifact(s) under this workflow's policy"})
        return events

    def on_cached(rec: dict[str, Any], cached_from: str) -> None:
        artifacts.link_cached(recorder.context(rec, rec.get("result")), cached_from)

    return on_finished, on_cached
