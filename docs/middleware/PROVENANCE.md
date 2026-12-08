# Provenance bundles

A provenance bundle records what a run was: its spec, workflow and IR, generated code, compiled circuits, the device profile snapshot, recipe and run policy, results and diagnostics, library versions and seeds. Every part is stored by its SHA-256, and the manifest that lists them has a hash of its own. Optionally, the manifest hash is signed with a project Ed25519 key, so anyone holding the public key can check where a bundle came from.

The library is `qstudio_middleware.provenance` (plan: `docs/middleware/PLAN.md` §5 and decision Q11).

## Format

A bundle exported as one file (`.qsbundle`) is a zip archive:

```
manifest.json                 the manifest, in RFC 8785 canonical JSON
objects/<sha256>              one file per distinct entry content, named by its SHA-256 (hex)
```

The archive is deterministic: entries are stored uncompressed, with a fixed timestamp (1980-01-01) and fixed permissions, `manifest.json` first and the objects in sorted order. The same bundle always gives the same bytes, on any platform.

The manifest:

| Key | Meaning |
|---|---|
| `format`, `version` | `"qstudio.provenance"`, `1` |
| `run_id` | the run this bundle records |
| `created` | when the bundle was built (UTC, ISO 8601) |
| `meta` | the run's record, as the caller gives it: spec version, IR hash, policy hash, profile snapshot hash, recipe, library and model versions, seeds, whether checks were off (`checks_off`), and so on |
| `entries` | name → `{sha256, bytes, media_type}` for every entry. A binary entry is stored as given (`application/octet-stream` unless stated); a JSON entry is stored as its canonical JSON (`application/json`) |
| `manifest_hash` | SHA-256 (hex) of the canonical JSON of the manifest **without** `manifest_hash` and `signature` |
| `signature` | `null` (unsigned), or `{alg, key_id, signed_at, value}` |

**Canonical JSON** is [RFC 8785](https://www.rfc-editor.org/rfc/rfc8785) (JCS): object keys sorted by UTF-16 code units, no whitespace, numbers written as ECMAScript writes them (`1.0` → `1`, `-0` → `0`, `1e21` → `1e+21`, `1e-7` → `1e-7`), strings with only the required escapes. NaN and Infinity are refused. So the same content gives the same hash whatever the key order or number spelling.

**No secrets.** Credentials are removed by type before a bundle is built. As a safety net, building refuses (raises `SecretFound`) when the metadata or a JSON entry has a credential-named key with a value (token, API key, secret, password, authorization, private key, and similar), or when any JSON value or text entry looks like a credential (Studio key prefixes, common hosted-API key shapes, JWTs, PEM private keys). The error names where, never the value.

## Signing

The signature is Ed25519 over the canonical JSON of `{alg, key_id, manifest_hash, signed_at}`. Because it covers the manifest hash, it covers every entry; because it covers the key id and time, those cannot be changed either. `value` is the 64-byte signature in base64.

### Make a key

Run once, on a trusted machine (prints the private key: keep it out of shell history and logs):

```
uv run python -c "import base64;from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey as K;from cryptography.hazmat.primitives import serialization as s;k=K.generate();print('private', base64.b64encode(k.private_bytes(s.Encoding.Raw,s.PrivateFormat.Raw,s.NoEncryption())).decode());print('public ', base64.b64encode(k.public_key().public_bytes(s.Encoding.Raw,s.PublicFormat.Raw)).decode())"
```

Both keys are raw 32 bytes, base64. Store the private key in your secret manager. Never commit it, and never put it in a bundle, a project setting or a log.

### Configure

| Variable | Value |
|---|---|
| `QSTUDIO_PROVENANCE_SIGNING_KEY` | the private key (base64 of the raw 32 bytes). Unset: bundles are built unsigned |
| `QSTUDIO_PROVENANCE_SIGNING_KEY_ID` | a name for the key, recorded in each signature (for example `proj-2026-11`). Required when the key is set |
| `QSTUDIO_PROVENANCE_VERIFY_KEYS` | JSON object, key id → public key (base64), for example `{"proj-2026-11": "<public key>"}` |

A set but malformed signing key, or a key without a key id, is an error: Studio never quietly falls back to unsigned when signing was configured.

### Rotate

1. Make a new key pair with a new key id.
2. Add the new public key to `QSTUDIO_PROVENANCE_VERIFY_KEYS`, keeping the old one.
3. Switch `QSTUDIO_PROVENANCE_SIGNING_KEY` and `QSTUDIO_PROVENANCE_SIGNING_KEY_ID` to the new key.

Old bundles keep verifying with the old public key for as long as it stays in `QSTUDIO_PROVENANCE_VERIFY_KEYS`. Removing a public key (for example after a leak) makes every bundle signed with it fail verification.

## Verification results

Verification checks integrity first, then the signature, and fails closed.

| Status | Meaning |
|---|---|
| `verified` | the manifest matches its hash, every entry given matches its listed hash and size, and the signature verifies with the public key named by its key id |
| `unsigned` | intact (as above) but has no signature: nothing proves where it came from. An unsigned bundle is **never** shown as verified |
| `failed` | something does not hold: the manifest or an entry was changed, an entry is missing or extra, the signature is malformed or uses another algorithm, its key id is not in `QSTUDIO_PROVENANCE_VERIFY_KEYS`, no verify keys are configured, or the signature does not verify. The result's `reason` says which |

Reading a `.qsbundle` (`import_bundle`) checks the manifest hash and every object's hash and size as it reads, and refuses the archive on any mismatch; the signature is then checked with `verify`.
