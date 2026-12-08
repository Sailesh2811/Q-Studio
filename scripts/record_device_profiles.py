"""Record the Device Profile fixtures from the SDK's fake backends (docs/middleware/DEVICE_PROFILES.md).

    uv run --offline python scripts/record_device_profiles.py           # (re)write the fixtures
    uv run --offline python scripts/record_device_profiles.py --check   # fail if they are stale

Reads only the calibration snapshots shipped inside the installed
``qiskit-ibm-runtime`` (``fake_provider``). No network, no credentials, no
live backend. One backend is loaded at a time to keep memory low. A fixture
whose content is unchanged keeps its recorded date, so re-running is a no-op.
"""

from __future__ import annotations

import argparse
import gc
import json
import sys
from pathlib import Path
from typing import Any

from qstudio_middleware.profiles import DeviceProfile, from_backend

ROOT = Path(__file__).resolve().parents[1]
FIXTURES = ROOT / "tests" / "fixtures" / "device_profiles"

#: Exactly three: a 127-qubit ECR device, a 133-qubit CZ device and a 5-qubit CX device.
BACKENDS = ("FakeSherbrooke", "FakeTorino", "FakeManilaV2")

SANITIZATION = "none needed: SDK-shipped data contains no account identifiers"
GENERATOR = "scripts/record_device_profiles.py"


def fixture_path(class_name: str) -> Path:
    return FIXTURES / f"{class_name}.json"


def load_fixture(path: Path) -> tuple[dict[str, Any], DeviceProfile]:
    """The fixture's labels and its snapshot (the stored content_hash is verified)."""
    data = json.loads(path.read_text())
    return data, DeviceProfile.from_dict(data["snapshot"])


def _record(class_name: str) -> DeviceProfile:
    from qiskit_ibm_runtime import fake_provider

    backend = getattr(fake_provider, class_name)()
    try:
        return from_backend(backend)
    finally:
        del backend
        gc.collect()


def dumps(fixture: dict[str, Any]) -> str:
    """Stable JSON: sorted keys, one qubit / gate / edge per line, so diffs stay readable and small."""

    def compact(v: Any) -> str:
        return json.dumps(v, sort_keys=True, separators=(",", ":"))

    snap = fixture["snapshot"]
    lines = ["{"]
    for k in sorted(k for k in fixture if k != "snapshot"):
        lines.append(f"  {json.dumps(k)}: {compact(fixture[k])},")
    lines.append('  "snapshot": {')
    keys = sorted(snap)
    for i, k in enumerate(keys):
        end = "," if i < len(keys) - 1 else ""
        v = snap[k]
        if isinstance(v, list) and v and k in ("qubits", "gates", "coupling_map", "unavailable"):
            items = ",\n".join(f"      {compact(x)}" for x in v)
            lines.append(f"    {json.dumps(k)}: [\n{items}\n    ]{end}")
        else:
            lines.append(f"    {json.dumps(k)}: {compact(v)}{end}")
    lines += ["  }", "}", ""]
    return "\n".join(lines)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--check", action="store_true", help="fail if a fixture is missing or stale vs the installed SDK")
    args = parser.parse_args(argv)

    FIXTURES.mkdir(parents=True, exist_ok=True)
    problems: list[str] = []
    for name in BACKENDS:
        path = fixture_path(name)
        fresh = _record(name)
        old: tuple[dict[str, Any], DeviceProfile] | None = None
        if path.exists():
            try:
                old = load_fixture(path)
            except (ValueError, KeyError) as exc:
                problems.append(f"{path.relative_to(ROOT)}: unreadable ({exc})")
        same = old is not None and old[1].content_hash == fresh.content_hash
        if args.check:
            if not same:
                problems.append(f"{path.relative_to(ROOT)}: stale or missing (installed SDK gives {fresh.content_hash[:12]})")
            else:
                print(f"ok   {name}  {fresh.content_hash[:12]}  calibration {fresh.calibration_date}")
            continue
        if same:
            print(f"same {name}  {fresh.content_hash[:12]}")
            continue
        fixture = {
            "recorded_at": fresh.fetched_at,
            "sanitization": SANITIZATION,
            "generator": GENERATOR,
            "snapshot": fresh.to_dict(),
        }
        path.write_text(dumps(fixture))
        print(f"wrote {path.relative_to(ROOT)}  {fresh.content_hash[:12]}  calibration {fresh.calibration_date}")
    for p in problems:
        print(f"FAIL {p}", file=sys.stderr)
    if problems and args.check:
        print("re-record with: uv run --offline python scripts/record_device_profiles.py", file=sys.stderr)
    return 1 if problems else 0


if __name__ == "__main__":
    raise SystemExit(main())
