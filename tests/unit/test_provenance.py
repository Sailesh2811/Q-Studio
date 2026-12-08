"""Phase 2.3 M4: provenance bundles, RFC 8785 canonical JSON, secret scan, Ed25519 signing (PLAN §5, Q11).

Keys are generated at runtime; no key material is in the repo.
"""

from __future__ import annotations

import base64
import io
import json
import random
import struct
import zipfile
from typing import Any

import pytest
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
from cryptography.hazmat.primitives.serialization import Encoding, NoEncryption, PrivateFormat, PublicFormat
from qstudio_middleware.provenance import (
    BundleError,
    CanonicalError,
    ProvenanceError,
    SecretFound,
    build_manifest,
    canonical_hash,
    canonicalize,
    export_bundle,
    hash_manifest,
    import_bundle,
    scan_secrets,
    sign,
    verify,
)

# --- helpers -------------------------------------------------------------------------------


def keypair() -> tuple[str, str]:
    """(base64 raw private key, base64 raw public key), fresh per call."""
    k = Ed25519PrivateKey.generate()
    priv = k.private_bytes(Encoding.Raw, PrivateFormat.Raw, NoEncryption())
    pub = k.public_key().public_bytes(Encoding.Raw, PublicFormat.Raw)
    return base64.b64encode(priv).decode(), base64.b64encode(pub).decode()


def env_for(priv: str, kid: str, verify_keys: dict[str, str]) -> dict[str, str]:
    return {
        "QSTUDIO_PROVENANCE_SIGNING_KEY": priv,
        "QSTUDIO_PROVENANCE_SIGNING_KEY_ID": kid,
        "QSTUDIO_PROVENANCE_VERIFY_KEYS": json.dumps(verify_keys),
    }


ENTRIES: dict[str, Any] = {
    "spec.json": {"version": 3, "tolerance": 0.01, "observables": ["Z0", "Z1"]},
    "circuit.qpy": bytes(range(256)) * 4,
    "counts.json": {"00": 498, "11": 526},
    "code.py": b"from qiskit import QuantumCircuit\nqc = QuantumCircuit(2)\n",
}
META: dict[str, Any] = {
    "spec_version": 3,
    "ir_hash": "a" * 64,
    "policy_hash": "b" * 64,
    "profile_snapshot_hash": "c" * 64,
    "recipe": "default",
    "libraries": {"qiskit": "2.2.0", "qstudio": "0.9.0b1"},
    "seeds": {"simulator": 1234, "transpiler": 7},
    "checks_off": False,
}
CREATED = "2026-11-04T12:00:00Z"


def bundle(**kw: Any) -> dict[str, Any]:
    return build_manifest(ENTRIES, META, run_id="run-1", created=CREATED, **kw)


# --- RFC 8785 ------------------------------------------------------------------------------

# RFC 8785 Appendix B: IEEE 754 bit patterns and their canonical text.
RFC_NUMBERS = [
    ("0000000000000000", "0"),
    ("8000000000000000", "0"),
    ("0000000000000001", "5e-324"),
    ("8000000000000001", "-5e-324"),
    ("7fefffffffffffff", "1.7976931348623157e+308"),
    ("ffefffffffffffff", "-1.7976931348623157e+308"),
    ("4340000000000000", "9007199254740992"),
    ("c340000000000000", "-9007199254740992"),
    ("4430000000000000", "295147905179352830000"),
    ("44b52d02c7e14af5", "9.999999999999997e+22"),
    ("44b52d02c7e14af6", "1e+23"),
    ("44b52d02c7e14af7", "1.0000000000000001e+23"),
    ("444b1ae4d6e2ef4e", "999999999999999700000"),
    ("444b1ae4d6e2ef4f", "999999999999999900000"),
    ("444b1ae4d6e2ef50", "1e+21"),
    ("3eb0c6f7a0b5ed8c", "9.999999999999997e-7"),
    ("3eb0c6f7a0b5ed8d", "0.000001"),
    ("41b3de4355555553", "333333333.3333332"),
    ("41b3de4355555554", "333333333.33333325"),
    ("41b3de4355555555", "333333333.3333333"),
    ("41b3de4355555556", "333333333.3333334"),
    ("41b3de4355555557", "333333333.33333343"),
    ("becbf647612f3696", "-0.0000033333333333333333"),
    ("43143ff3c1cb0959", "1424953923781206.2"),
]


@pytest.mark.parametrize(("bits", "text"), RFC_NUMBERS)
def test_rfc8785_numbers(bits: str, text: str) -> None:
    assert canonicalize(struct.unpack(">d", bytes.fromhex(bits))[0]) == text.encode()


@pytest.mark.parametrize("bad", [float("nan"), float("inf"), float("-inf"), {"a": [float("nan")]}])
def test_nan_and_infinity_are_refused(bad: Any) -> None:
    with pytest.raises(CanonicalError):
        canonicalize(bad)


def test_rfc8785_section_3_2_4_example() -> None:
    src = (
        '{"numbers": [333333333.33333329, 1E30, 4.50, 2e-3, 0.000000000000000000000000001],'
        ' "string": "\\u20ac$\\u000F\\u000aA\'\\u0042\\u0022\\u005c\\\\\\"\\/",'
        ' "literals": [null, true, false]}'
    )
    expected = '{"literals":[null,true,false],"numbers":[333333333.3333333,1e+30,4.5,0.002,1e-27],"string":"€$\\u000f\\nA\'B\\"\\\\\\\\\\"/"}'
    assert canonicalize(json.loads(src)) == expected.encode()


def test_rfc8785_sorting_by_utf16_code_units() -> None:
    src = {"€": "Euro Sign", "\r": "Carriage Return", "דּ": "Hebrew Letter Dalet With Dagesh", "1": "One", "\U0001f600": "Emoji: Grinning Face", "\u0080": "Control", "ö": "Latin Small Letter O With Diaeresis"}
    keys = list(json.loads(canonicalize(src)))
    # U+1F600 is the surrogate pair D83D DE00, which sorts before U+FB33 (code point order would not)
    assert keys == ["\r", "1", "\u0080", "ö", "€", "\U0001f600", "דּ"]


def test_number_forms_and_strings() -> None:
    assert canonicalize([1.0, -0.0, 1e21, 1e-7, 1e20, 0.1, 100, 2**53]) == b"[1,0,1e+21,1e-7,100000000000000000000,0.1,100,9007199254740992]"
    assert canonicalize(10**21) == b"1e+21"  # a big int is a number, like any other
    with pytest.raises(CanonicalError):
        canonicalize(2**53 + 1)  # not exactly representable
    assert canonicalize("\x00\x1f\x7f é  ") == '"\\u0000\\u001f\x7f é  "'.encode()
    with pytest.raises(CanonicalError):
        canonicalize("\ud800")
    with pytest.raises(CanonicalError):
        canonicalize({1: "x"})
    with pytest.raises(CanonicalError):
        canonicalize({"x": object()})


def _shuffled(v: Any, rng: random.Random) -> Any:
    if isinstance(v, dict):
        items = list(v.items())
        rng.shuffle(items)
        return {k: _shuffled(x, rng) for k, x in items}
    if isinstance(v, list):
        return [_shuffled(x, rng) for x in v]
    return v


def _random_json(rng: random.Random, depth: int = 0) -> Any:
    choice = rng.randrange(8 if depth < 3 else 5)
    if choice == 0:
        return rng.choice([None, True, False])
    if choice == 1:
        return rng.randint(-(2**53), 2**53)
    if choice == 2:
        return rng.choice([rng.uniform(-1e30, 1e30), rng.random() * 10 ** rng.randint(-30, 30), -0.0, 5e-324])
    if choice in (3, 4):
        return "".join(chr(rng.choice([rng.randrange(0x20), rng.randrange(0x20, 0xD800), rng.randrange(0xE000, 0x110000)])) for _ in range(rng.randrange(6)))
    if choice in (5, 6):
        return {str(rng.random()) + chr(rng.randrange(0x10000, 0x110000)): _random_json(rng, depth + 1) for _ in range(rng.randrange(5))}
    return [_random_json(rng, depth + 1) for _ in range(rng.randrange(5))]


def test_property_key_order_and_round_trip_stability() -> None:
    rng = random.Random(8785)
    for _ in range(300):
        value = {"v": _random_json(rng)}
        c = canonicalize(value)
        assert canonicalize(_shuffled(value, rng)) == c  # key order never matters
        assert canonicalize(json.loads(c)) == c  # canonical form is a fixed point
        assert canonicalize(json.loads(json.dumps(value))) == c  # any JSON text of the value gives the same form


def test_float_forms_give_same_hash() -> None:
    a = json.loads('{"b": 1.0, "a": [4.50, 1E30, 2e-3]}')
    b = json.loads('{"a": [4.5, 1e+30, 0.002], "b": 1}')
    assert canonical_hash(a) == canonical_hash(b)


# --- manifest ------------------------------------------------------------------------------

#: Pinned so a platform or library change that alters canonical bytes fails here, not in the field.
FIXED_MANIFEST_HASH = "f735ef85ba0363bc50637b49bb5b6e3d9feef0c622879346f99dfa52be41abae"


def test_fixed_manifest_hash() -> None:
    m = bundle()
    assert m["manifest_hash"] == FIXED_MANIFEST_HASH
    assert hash_manifest(m) == FIXED_MANIFEST_HASH


def test_manifest_shape_and_order_independence() -> None:
    m = bundle()
    assert set(m) == {"format", "version", "run_id", "created", "meta", "entries", "manifest_hash", "signature"}
    assert m["signature"] is None and m["created"] == CREATED and m["meta"] == META
    assert m["entries"]["circuit.qpy"] == {"sha256": m["entries"]["circuit.qpy"]["sha256"], "bytes": 1024, "media_type": "application/octet-stream"}
    assert m["entries"]["counts.json"]["media_type"] == "application/json"
    rng = random.Random(1)
    again = build_manifest(_shuffled(ENTRIES, rng), _shuffled(META, rng), run_id="run-1", created=CREATED)
    assert again["manifest_hash"] == m["manifest_hash"]
    floats = build_manifest(ENTRIES, {**META, "spec_version": 3.0}, run_id="run-1", created=CREATED)
    assert floats["manifest_hash"] == m["manifest_hash"]  # 3.0 and 3 are the same JSON number
    custom = bundle(media_types={"code.py": "text/x-python"})
    assert custom["entries"]["code.py"]["media_type"] == "text/x-python"
    assert custom["manifest_hash"] != m["manifest_hash"]


def test_default_created_is_utc_now() -> None:
    m = build_manifest({}, {}, run_id="r")
    assert m["created"].endswith("Z") and len(m["created"]) == 20


# --- secret scan ---------------------------------------------------------------------------

FAKE_PAT = "qsp_" + "Ab3" * 15  # shaped like a Studio token; not a real one
SECRET_CASES: list[Any] = [
    {"api_key": "x1"},
    {"backend": {"Authorization": "Bearer abc"}},
    {"service_role_key": "abc"},
    {"headers": [{"X-Access-Token": "abc"}]},
    {"password": "hunter2"},
    {"note": FAKE_PAT},
    {"note": "key sk-" + "Zz9" * 10},
    {"note": "eyJhbGciOiJIUzI1NiJ9.eyJzdWIiOiIxMjM0NTY3ODkwIn0.c2lnbmF0dXJl"},
    {"note": "-----BEGIN PRIVATE KEY-----\nMC4CAQ...\n-----END PRIVATE KEY-----"},
    {"note": "-----BEGIN OPENSSH PRIVATE KEY-----"},
    {"note": "AKIA" + "ABCDEFGHIJKLMNOP"},
]


@pytest.mark.parametrize("bad", SECRET_CASES)
def test_secret_scan_refuses_meta_and_json_entries(bad: Any) -> None:
    with pytest.raises(SecretFound) as e:
        build_manifest({}, bad, run_id="r", created=CREATED)
    with pytest.raises(SecretFound):
        build_manifest({"x.json": {"deep": [bad]}}, {}, run_id="r", created=CREATED)
    # the message says where, never the value
    for v in ("hunter2", FAKE_PAT, "Bearer abc"):
        assert v not in str(e.value)


def test_secret_scan_text_bytes_and_harmless_lookalikes() -> None:
    with pytest.raises(SecretFound):
        build_manifest({"code.py": f"TOKEN = '{FAKE_PAT}'\n".encode()}, {}, run_id="r", created=CREATED)
    harmless = {
        "max_tokens": 512,
        "usage": {"prompt_tokens": 10, "completion_tokens": 20, "token_count": 3},
        "password": None,
        "api_key": "",
        "fn": "qsp_angles_for_polynomial_of_degree_twelve(coeffs)",
        "skip": "sk_learn_compatible_estimator_names_list",
        "secret_ref_present": True,
        "ir_hash": "f" * 64,
    }
    scan_secrets(harmless)
    build_manifest({"bin": bytes([0xFF, 0xFE]) + FAKE_PAT.encode()}, harmless, run_id="r", created=CREATED)  # binary: not text-scanned


# --- signing -------------------------------------------------------------------------------


def test_missing_key_is_unsigned_never_verified() -> None:
    m = sign(bundle(), env={})
    assert m["signature"] is None
    r = verify(m, ENTRIES, env={})
    assert (r.status, r.ok) == ("unsigned", False)
    _, pub = keypair()
    assert verify(m, ENTRIES, env={"QSTUDIO_PROVENANCE_VERIFY_KEYS": json.dumps({"k": pub})}).status == "unsigned"


def test_sign_and_verify() -> None:
    priv, pub = keypair()
    env = env_for(priv, "proj-2026-11", {"proj-2026-11": pub})
    m = sign(bundle(), env=env, signed_at="2026-11-04T12:00:01Z")
    assert m["signature"]["alg"] == "Ed25519" and m["signature"]["key_id"] == "proj-2026-11"
    assert m["manifest_hash"] == bundle()["manifest_hash"]  # signing does not change the hash
    r = verify(m, ENTRIES, env=env)
    assert (r.status, r.key_id, r.ok) == ("verified", "proj-2026-11", True)
    assert verify(m, env=env).status == "verified"  # manifest-only check
    assert priv not in json.dumps(m)


def test_tampered_manifest_fails() -> None:
    priv, pub = keypair()
    env = env_for(priv, "k1", {"k1": pub})
    m = sign(bundle(), env=env)
    for mutate in (
        lambda x: x["meta"].__setitem__("checks_off", True),
        lambda x: x["entries"]["counts.json"].__setitem__("bytes", 1),
        lambda x: x.__setitem__("run_id", "run-2"),
    ):
        t = json.loads(json.dumps(m))
        mutate(t)
        r = verify(t, env=env)
        assert r.status == "failed" and "hash" in r.reason
    # a recomputed manifest_hash still fails: the signature covers the old one
    t = json.loads(json.dumps(m))
    t["meta"]["checks_off"] = True
    t["manifest_hash"] = hash_manifest(t)
    assert verify(t, env=env).status == "failed"
    # a changed signed_at is caught too
    t = json.loads(json.dumps(m))
    t["signature"]["signed_at"] = "2020-01-01T00:00:00Z"
    assert verify(t, env=env).status == "failed"
    # an unsigned but tampered manifest is failed, not unsigned
    u = bundle()
    u["created"] = "2027-01-01T00:00:00Z"
    assert verify(u, env={}).status == "failed"


def test_tampered_entry_bytes_fail() -> None:
    priv, pub = keypair()
    env = env_for(priv, "k1", {"k1": pub})
    m = sign(bundle(), env=env)
    flipped = bytearray(ENTRIES["circuit.qpy"])
    flipped[100] ^= 0x01
    r = verify(m, {**ENTRIES, "circuit.qpy": bytes(flipped)}, env=env)
    assert r.status == "failed" and "circuit.qpy" in r.reason
    assert verify(m, {**ENTRIES, "counts.json": {"00": 499, "11": 526}}, env=env).status == "failed"
    assert verify(m, {k: v for k, v in ENTRIES.items() if k != "code.py"}, env=env).status == "failed"
    assert verify(m, {**ENTRIES, "extra": b"x"}, env=env).status == "failed"


def test_wrong_key_and_unknown_key_id_fail() -> None:
    priv, pub = keypair()
    _, other_pub = keypair()
    m = sign(bundle(), env=env_for(priv, "k1", {}))
    r = verify(m, ENTRIES, env={"QSTUDIO_PROVENANCE_VERIFY_KEYS": json.dumps({"k1": other_pub})})
    assert r.status == "failed" and "does not verify" in r.reason
    r = verify(m, ENTRIES, env={"QSTUDIO_PROVENANCE_VERIFY_KEYS": json.dumps({"k2": pub})})
    assert r.status == "failed" and "unknown key id" in r.reason
    assert verify(m, ENTRIES, env={}).status == "failed"  # signed but nothing to verify with: fail closed


def test_malformed_signatures_and_keys_fail() -> None:
    priv, pub = keypair()
    env = env_for(priv, "k1", {"k1": pub})
    m = sign(bundle(), env=env)
    for sig in ("x", {}, {**m["signature"], "alg": "RS256"}, {**m["signature"], "value": "!!!"}, {**m["signature"], "value": base64.b64encode(b"short").decode()}, {**m["signature"], "extra": "1"}, {**m["signature"], "key_id": 5}):
        assert verify({**m, "signature": sig}, env=env).status == "failed"
    for keys in ("not json", json.dumps(["k1"]), json.dumps({"k1": "!!"}), json.dumps({"k1": base64.b64encode(b"x" * 31).decode()})):
        assert verify(m, env={"QSTUDIO_PROVENANCE_VERIFY_KEYS": keys}).status == "failed"
    assert verify({"not": "a manifest"}).status == "failed"


def test_key_rotation() -> None:
    old_priv, old_pub = keypair()
    new_priv, new_pub = keypair()
    old = sign(bundle(), env=env_for(old_priv, "2026-a", {"2026-a": old_pub}))
    new = sign(bundle(), env=env_for(new_priv, "2026-b", {}))
    both = {"QSTUDIO_PROVENANCE_VERIFY_KEYS": json.dumps({"2026-a": old_pub, "2026-b": new_pub})}
    assert verify(old, ENTRIES, env=both).status == "verified"
    assert verify(new, ENTRIES, env=both).status == "verified"
    only_new = {"QSTUDIO_PROVENANCE_VERIFY_KEYS": json.dumps({"2026-b": new_pub})}
    assert verify(old, ENTRIES, env=only_new).status == "failed"  # retiring a key retires its bundles


def test_sign_refuses_misconfiguration_and_tampered_input() -> None:
    priv, _ = keypair()
    with pytest.raises(ProvenanceError, match="KEY_ID"):
        sign(bundle(), env={"QSTUDIO_PROVENANCE_SIGNING_KEY": priv})
    with pytest.raises(ProvenanceError, match="base64|bytes"):
        sign(bundle(), env={"QSTUDIO_PROVENANCE_SIGNING_KEY": "abc", "QSTUDIO_PROVENANCE_SIGNING_KEY_ID": "k"})
    t = bundle()
    t["run_id"] = "other"
    with pytest.raises(ProvenanceError, match="refusing"):
        sign(t, env=env_for(priv, "k", {}))


# --- archive -------------------------------------------------------------------------------


def test_export_is_deterministic_and_round_trips() -> None:
    priv, pub = keypair()
    env = env_for(priv, "k1", {"k1": pub})
    m = sign(bundle(), env=env, signed_at="2026-11-04T12:00:01Z")
    a = export_bundle(m, ENTRIES)
    assert export_bundle(m, ENTRIES) == a
    assert export_bundle(json.loads(json.dumps(m)), _shuffled(ENTRIES, random.Random(3))) == a
    names = zipfile.ZipFile(io.BytesIO(a)).namelist()
    assert names[0] == "manifest.json" and names[1:] == sorted(names[1:]) and len(names) == 1 + len(ENTRIES)
    manifest, entries = import_bundle(a)
    assert manifest == json.loads(json.dumps(m))
    assert entries["circuit.qpy"] == ENTRIES["circuit.qpy"] and json.loads(entries["counts.json"]) == ENTRIES["counts.json"]
    assert verify(manifest, entries, env=env).status == "verified"
    dup = build_manifest({"a": b"same", "b": b"same"}, {}, run_id="r", created=CREATED)
    assert import_bundle(export_bundle(dup, {"a": b"same", "b": b"same"}))[1] == {"a": b"same", "b": b"same"}


def _rezip(data: bytes, change: dict[str, bytes | None]) -> bytes:
    src = zipfile.ZipFile(io.BytesIO(data))
    out = io.BytesIO()
    with zipfile.ZipFile(out, "w") as z:
        for name in src.namelist():
            blob = change.get(name, src.read(name))
            if blob is not None:
                z.writestr(name, blob)
        for name, blob in change.items():
            if name not in src.namelist() and blob is not None:
                z.writestr(name, blob)
    return out.getvalue()


def test_import_verifies_every_hash() -> None:
    m = bundle()
    data = export_bundle(m, ENTRIES)
    obj = "objects/" + m["entries"]["circuit.qpy"]["sha256"]
    flipped = bytearray(ENTRIES["circuit.qpy"])
    flipped[0] ^= 0x80
    with pytest.raises(BundleError, match="hash"):
        import_bundle(_rezip(data, {obj: bytes(flipped)}))
    with pytest.raises(BundleError, match="size"):
        import_bundle(_rezip(data, {obj: ENTRIES["circuit.qpy"] + b"x"}))
    with pytest.raises(BundleError, match="differ"):
        import_bundle(_rezip(data, {obj: None}))
    with pytest.raises(BundleError, match="differ"):
        import_bundle(_rezip(data, {"objects/" + "0" * 64: b"x"}))
    raw = zipfile.ZipFile(io.BytesIO(data)).read("manifest.json")
    with pytest.raises(BundleError, match="hash"):
        import_bundle(_rezip(data, {"manifest.json": raw.replace(b'"run-1"', b'"run-2"')}))
    with pytest.raises(BundleError):
        import_bundle(_rezip(data, {"manifest.json": raw.replace(b'"spec_version":3', b'"spec_version":NaN')}))
    with pytest.raises(BundleError):
        import_bundle(b"not a zip")
    with pytest.raises(BundleError, match="expands"):
        import_bundle(data, max_bytes=100)


def test_export_refuses_mismatched_entries() -> None:
    with pytest.raises(BundleError):
        export_bundle(bundle(), {**ENTRIES, "counts.json": {"00": 1}})
