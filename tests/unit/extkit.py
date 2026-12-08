"""Real extension folders and .qext files for tests, signed with a throwaway key made in the test's own
temporary folder (never a production key; none exists)."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import pytest
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey

from qstudio_ext import package, trust


def make_key(tmp: Path, publisher: str = "test publisher") -> tuple[bytes, trust.Key]:
    priv = Ed25519PrivateKey.generate()
    pem = priv.private_bytes(serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8, serialization.NoEncryption())
    (tmp / "throwaway-test-key.pem").write_bytes(pem)
    raw = priv.public_key().public_bytes(serialization.Encoding.Raw, serialization.PublicFormat.Raw)
    return pem, trust.Key(trust.key_id(raw), publisher, raw)


@pytest.fixture
def signing(tmp_path: Path) -> Any:
    pem, key = make_key(tmp_path)
    trust.use_keys([key])
    yield pem
    trust.use_keys(None)


SERVICE = '''
import os

def hello(ctx, payload):
    ctx.log("hello from " + ctx.id)
    return {"echo": payload, "pid": os.getpid(), "version": VERSION}

def crash(ctx, payload):
    os._exit(3)

def hang(ctx, payload):
    import time
    time.sleep(60)

def ghz_counts(ctx, payload):
    from qiskit import QuantumCircuit
    qc = QuantumCircuit(2, 2); qc.h(0); qc.cx(0, 1); qc.measure([0, 1], [0, 1])
    return ctx.sdk.engine.run(qc, shots=200, seed=1)["counts"]

def write_data(ctx, payload):
    (ctx.data / "kept.txt").write_text(payload)
    return "ok"

def read_data(ctx, payload):
    p = ctx.data / "kept.txt"
    return p.read_text() if p.exists() else None

VERSION = "{version}"
'''


def folder(root: Path, ext_id: str = "acme.tools", version: str = "1.0.0", *, commands: list[dict[str, Any]] | None = None, permissions: list[str] | None = None,
           python: bool = True, extra: dict[str, Any] | None = None, contributes: dict[str, Any] | None = None, activate_fails: bool = False) -> Path:
    d = root / f"{ext_id}-{version}"
    d.mkdir(parents=True, exist_ok=True)
    cmds = commands if commands is not None else [
        {"id": f"{ext_id}.hello", "title": "Say hello", "run": {"kind": "service", "function": "acme_svc.main:hello"}},
        {"id": f"{ext_id}.open", "title": "Open the panel", "run": {"kind": "openView", "view": f"{ext_id}.main"}},
    ]
    manifest: dict[str, Any] = {
        "apiVersion": 1, "id": ext_id, "version": version, "engines": {"qaulium-studio": ">=0.9.0-beta.1 <1"},
        "displayName": f"Acme {ext_id}", "publisher": "Acme", "description": "test extension",
        "permissions": permissions if permissions is not None else ["workflow.read"],
        "activationEvents": [f"onCommand:{ext_id}.hello"],
        "contributes": contributes if contributes is not None else {
            "commands": cmds,
            "views": [{"id": f"{ext_id}.main", "title": "Acme", "entry": "ui/index.html"}],
            "menus": {"view": [{"command": f"{ext_id}.open"}], "sendTo": [{"command": f"{ext_id}.hello"}]},
            "settings": [{"key": f"{ext_id}.depth", "type": "integer", "default": 3, "title": "Depth"}],
        },
        **(extra or {}),
    }
    if python:
        manifest["python"] = {"path": "python", **({"activate": "acme_svc.main:boom"} if activate_fails else {})}
        pkg = d / "python" / "acme_svc"
        pkg.mkdir(parents=True, exist_ok=True)
        (pkg / "__init__.py").write_text("")
        src = SERVICE.replace("{version}", version)
        if activate_fails:
            src += "\ndef boom(ctx):\n    raise RuntimeError('cannot start: missing calibration file')\n"
        (pkg / "main.py").write_text(src)
    (d / "ui").mkdir(exist_ok=True)
    (d / "ui" / "index.html").write_text("<!doctype html><title>Acme</title><p>Acme view</p>")
    (d / "README.md").write_text(f"# {ext_id}\n\nVersion {version}.\n")
    (d / "CHANGELOG.md").write_text(f"## {version}\n- built for a test\n")
    (d / "extension.json").write_text(json.dumps(manifest, indent=2))
    return d


def qext(root: Path, pem: bytes | None, **kw: Any) -> bytes:
    return package.build(folder(root, **kw), private_key_pem=pem)
