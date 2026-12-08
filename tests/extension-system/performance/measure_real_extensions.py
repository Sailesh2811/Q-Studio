"""Measure the real thing: real Open VSX packages in the real sandboxed Node host. Writes
tests/extension-system/test-results/real-extension-performance.json. Run:

    python tests/extension-system/performance/measure_real_extensions.py

(needs network and node; uses a throwaway config dir, never the real profile.)
"""

from __future__ import annotations

import json
import os
import statistics
import sys
import tempfile
import time
from pathlib import Path

SCRATCH = Path(tempfile.mkdtemp(prefix="vsx-perf-"))
for sub in ("AppData/Roaming", "AppData/Local", "home", "db"):
    (SCRATCH / sub).mkdir(parents=True, exist_ok=True)
os.environ.update({"QSTUDIO_HOME": str(SCRATCH / "home"), "QSTUDIO_DB": str(SCRATCH / "db" / "r.db"), "HOME": str(SCRATCH / "home"),
                   "USERPROFILE": str(SCRATCH / "home"), "APPDATA": str(SCRATCH / "AppData/Roaming"), "LOCALAPPDATA": str(SCRATCH / "AppData/Local")})

from fastapi import FastAPI  # noqa: E402
from fastapi.testclient import TestClient  # noqa: E402

from qstudio_api.vsx_api import make_router  # noqa: E402

REPO = Path(__file__).resolve().parents[3]
IDS = ["DavidAnson.vscode-markdownlint", "dbaeumer.vscode-eslint", "christian-kohler.npm-intellisense",
       "ms-dotnettools.vscode-dotnet-runtime", "firefox-devtools.vscode-firefox-debug", "ms-vscode.cpptools-themes"]
GRANTS = ["network", "process", "workspace.write"]
MD = "# Title\n\n\n\nSome text with trailing spaces   \n## Skipped heading level\n\n* item\n- other marker\n\n[empty link]()\n"


def ms(t0: float) -> float:
    return round((time.perf_counter() - t0) * 1000, 1)


def main() -> int:
    cfg = SCRATCH / "cfg"
    cfg.mkdir()
    app = FastAPI()
    app.include_router(make_router(cfg), prefix="/v1/vsx")
    c = TestClient(app)
    out: dict = {"node": os.popen("node --version").read().strip(), "cpus": os.cpu_count(), "platform": sys.platform}

    t0 = time.perf_counter()
    sr = c.get("/v1/vsx/search?q=markdownlint&size=20")
    out["searchMs"] = ms(t0)
    out["searchResults"] = sr.json()["total"]

    t0 = time.perf_counter()
    c.get(f"/v1/vsx/extensions/{IDS[0]}")
    out["detailsMs"] = ms(t0)

    installs = {}
    for ext in IDS:
        t0 = time.perf_counter()
        r = c.post("/v1/vsx/install", json={"id": ext, "granted": GRANTS, "allowUnsigned": True})
        installs[ext] = {"ms": ms(t0), "status": r.status_code}
    out["installMs"] = installs

    t0 = time.perf_counter()
    c.post("/v1/vsx/host/start")
    out["hostStartWithSixExtensionsMs"] = ms(t0)

    first = []
    t0 = time.perf_counter()
    c.post("/v1/vsx/language/diagnostics", json={"uri": "file:///w/a.md", "languageId": "markdown", "text": MD})
    out["markdownlintFirstDiagnosticsMs"] = ms(t0)  # includes activation on first use
    reps = []
    for i in range(40):
        t0 = time.perf_counter()
        c.post("/v1/vsx/language/diagnostics", json={"uri": f"file:///w/b{i}.md", "languageId": "markdown", "text": MD + f"\ntext {i}\n"})
        reps.append(ms(t0))
    reps_sorted = sorted(reps)
    out["markdownlintRepeatDiagnosticsMs"] = {"n": len(reps), "median": statistics.median(reps), "p95": reps_sorted[int(len(reps) * 0.95) - 1], "max": max(reps)}
    time.sleep(2.5)
    st = c.get("/v1/vsx/host").json()
    out["hostWithSixRealExtensions"] = {"state": st["state"], "memoryMb": st["memoryMb"], "loaded": len(st["loaded"]), "restarts": st["restarts"]}

    t0 = time.perf_counter()
    c.post(f"/v1/vsx/extensions/{IDS[0].lower()}/disable")
    out["disableMs"] = ms(t0)
    t0 = time.perf_counter()
    c.post(f"/v1/vsx/extensions/{IDS[0].lower()}/enable")
    out["enableMs"] = ms(t0)
    t0 = time.perf_counter()
    c.post(f"/v1/vsx/extensions/{IDS[0].lower()}/uninstall")
    out["uninstallMs"] = ms(t0)
    c.post("/v1/vsx/host/stop")

    dest = REPO / "tests" / "extension-system" / "test-results" / "real-extension-performance.json"
    dest.write_text(json.dumps(out, indent=2), encoding="utf-8")
    print(json.dumps(out, indent=2))
    return 0


if __name__ == "__main__":
    sys.exit(main())
