"""Migration of an existing installation to the current extension line-up.

Until 0.9.0b1 Studio shipped thirteen first-party extensions under ids that are now retired (the five
flagship ones were rebuilt under new ids; the others were removed). An installation that has any of them
installed is cleaned up once, at start: the retired extension is uninstalled, its own data folder and its
settings section are removed, and the step is recorded in ``state.json`` so it never repeats.

Only extension state is touched. Projects, workflows, circuits, run history and every other part of the
person's data live outside the extension store and are never opened here.
"""

from __future__ import annotations

import logging
import shutil
import time
from typing import Any

from .store import Store, _atomic_json

log = logging.getLogger("qstudio.extensions.migrate")

MIGRATION_ID = "2026-12-retire-legacy-first-party-extensions"

#: Ids of the retired first-party extensions (never reused for a new extension).
RETIRED_IDS: tuple[str, ...] = (
    "qaulium.quantum-architect",
    "qaulium.compiler-observatory",
    "qaulium.quantum-profiler",
    "qaulium.quantum-debugger",
    "qaulium.reliability-analyzer",
    "qaulium.openqasm",
    "qaulium.tket",
    "qaulium.themes",
    "qaulium.editor-tools",
    "qaulium.git",
    "qaulium.cpp-tools",
    "qaulium.cpp-pack",
    "qaulium.sdk-manager",
)


def retire_legacy(store: Store, *, purge_settings: Any = None) -> list[str]:
    """Remove every retired extension from ``store``; returns what was done (for the log). Idempotent."""
    done: list[str] = []
    with store.locked():
        state = store.state()
        applied = state.setdefault("migrations", [])
        present = [i for i in RETIRED_IDS if i in state["extensions"]]
        leftovers = [i for i in RETIRED_IDS if (store.root / "packages" / i).exists() or (store.root / "data" / i).exists()]
        if MIGRATION_ID in applied and not present and not leftovers:
            return done
        # Dependents first would matter between retired extensions; all of them go, so drop the entries together.
        for ext_id in present:
            del state["extensions"][ext_id]
            done.append(f"removed retired extension {ext_id}")
        for ext_id in RETIRED_IDS:
            for sub in ("packages", "data"):
                p = store.root / sub / ext_id
                if p.exists():
                    shutil.rmtree(p, ignore_errors=True)
                    if ext_id not in present:
                        done.append(f"removed leftover {sub}/{ext_id}")
        if MIGRATION_ID not in applied:
            applied.append(MIGRATION_ID)
            state.setdefault("migration_log", []).append({"id": MIGRATION_ID, "at": time.time(), "removed": present})
        _atomic_json(store.root / "state.json", state)
    if purge_settings is not None:
        try:
            gone = purge_settings([i.split(".", 1)[1] for i in RETIRED_IDS])
            if gone:
                done.append(f"removed settings of retired extensions: {', '.join(gone)}")
        except Exception as exc:  # noqa: BLE001 - an unreadable settings file must not stop Studio starting
            log.warning("extensions: settings of retired extensions not cleaned: %s", exc)
    for line in done:
        log.info("extensions: %s", line)
    return done
