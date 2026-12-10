"""One extension's service process: ``python -m qstudio_ext.host --dir <folder> --id <id> --data <folder> --granted a,b``.

It speaks JSON lines on its standard input and output with the supervisor (``service.py``) and nothing
else; whatever the extension prints goes to standard error, so it cannot break the channel.

Requests: ``{"id", "method": "activate" | "call" | "ping", "function": "module:function", "payload": ...}``.
Replies: ``{"id", "ok": true, "value", "logs"}`` or ``{"id", "ok": false, "error", "logs"}``.

The extension's function is called as ``function(ctx, payload)``. ``ctx.sdk`` is the Qaulium SDK with the
calls its manifest did not ask permission for refused (``PermissionError``). This is a check on the SDK
calls, not a sandbox: the code is ordinary Python running as the person (docs/extensions/SECURITY.md).
"""

from __future__ import annotations

import argparse
import importlib
import json
import sys
import time
import traceback
from pathlib import Path
from typing import Any

#: SDK calls and the permission each needs (calls not listed need none: pure functions on data given).
GATES: dict[str, str] = {
    "compiler.compile": "compiler.compile",
    "qeg.observe": "compiler.compile",
    "engine.run": "engine.run",
    "qtd.register": "targets.write",
    "qtd.remove": "targets.write",
    "workload.stages": "compiler.compile",
    "noise.run": "engine.run",
    "circuit.statevector": "engine.run",
    "interop.menos_run_qasm3": "engine.run",
    "debugging.DebugSession": "engine.run",
    "debugging.compare_engines": "engine.run",
    "debugging.hardware_view": "engine.run",
    "debugging.verify_position": "engine.run",
    "debugging.reproduce": "engine.run",
    "reliability.run_model": "engine.run",
    "reliability.state_equivalence": "engine.run",
    "reliability.randomised_equivalence": "engine.run",
    "reliability.pauli_comparison": "engine.run",
    "reliability.baseline_record": "engine.run",
}


class Context:
    def __init__(self, ext_id: str, folder: Path, data: Path, granted: set[str]) -> None:
        self.id = ext_id
        self.folder = folder
        self.data = data
        self.granted = granted
        self.logs: list[dict[str, Any]] = []
        self.sdk = _GatedSDK(granted)

    def setting(self, key: str, default: Any = None) -> Any:
        """One of this extension's own settings (Settings → its section), or ``default``."""
        if not key.startswith(self.id + "."):
            raise PermissionError(f"an extension reads only its own settings ({self.id}.*), not {key}")
        from qstudio_config.app_settings import _lookup, _read, settings_path

        value = _lookup(_read(settings_path()), key)
        return default if value is None else value

    def log(self, text: str, level: str = "info") -> None:
        """A line for this extension's Output channel."""
        self.logs.append({"t": time.time(), "level": level if level in ("info", "warn", "error") else "info", "text": str(text)[:4000]})


class _GatedModule:
    def __init__(self, name: str, module: Any, granted: set[str]) -> None:
        self._name, self._module, self._granted = name, module, granted

    def __getattr__(self, attr: str) -> Any:
        need = GATES.get(f"{self._name}.{attr}")
        if need and need not in self._granted:
            raise PermissionError(f"{self._name}.{attr} needs the permission {need!r}, which this extension did not declare or was not granted")
        return getattr(self._module, attr)


class _GatedSDK:
    def __init__(self, granted: set[str]) -> None:
        import qaulium_sdk

        self._sdk = qaulium_sdk
        self._granted = granted
        self.VERSION = qaulium_sdk.VERSION
        self.API_VERSION = qaulium_sdk.API_VERSION

    def __getattr__(self, name: str) -> Any:
        module = getattr(self._sdk, name)
        return _GatedModule(name, module, self._granted)


def _resolve(spec: str) -> Any:
    module, _, fn = spec.partition(":")
    return getattr(importlib.import_module(module), fn)


def _jsonable(v: Any) -> Any:
    try:
        json.dumps(v)
        return v
    except TypeError:
        if isinstance(v, complex):
            return {"re": v.real, "im": v.imag}
        if isinstance(v, dict):
            return {str(k): _jsonable(x) for k, x in v.items()}
        if isinstance(v, (list, tuple)):
            return [_jsonable(x) for x in v]
        if hasattr(v, "tolist"):
            return _jsonable(v.tolist())
        return repr(v)


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--dir", required=True)
    ap.add_argument("--id", required=True)
    ap.add_argument("--data", required=True)
    ap.add_argument("--python", default="")
    ap.add_argument("--granted", default="")
    a = ap.parse_args(argv)
    channel = sys.stdout
    sys.stdout = sys.stderr  # the extension's prints must not reach the channel
    folder = Path(a.dir)
    if a.python:
        sys.path.insert(0, str(folder / a.python))
    ctx = Context(a.id, folder, Path(a.data), {g for g in a.granted.split(",") if g})
    for line in sys.stdin:
        if not line.strip():
            continue
        try:
            req = json.loads(line)
        except ValueError:
            continue
        ctx.logs = []
        reply: dict[str, Any] = {"id": req.get("id")}
        try:
            method = req.get("method")
            if method == "ping":
                value: Any = {"pid": __import__("os").getpid()}
            elif method == "activate":
                for spec in req.get("modules") or []:
                    importlib.import_module(spec.partition(":")[0])
                value = _resolve(req["function"])(ctx) if req.get("function") else None
            elif method == "call":
                value = _resolve(req["function"])(ctx, req.get("payload"))
            else:
                raise ValueError(f"unknown method {method!r}")
            reply.update(ok=True, value=_jsonable(value))
        except Exception as exc:  # noqa: BLE001 - reported to the supervisor, the process stays up
            reply.update(ok=False, error=f"{type(exc).__name__}: {exc}", trace=traceback.format_exc(limit=6))
        reply["logs"] = ctx.logs
        channel.write(json.dumps(reply) + "\n")
        channel.flush()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
