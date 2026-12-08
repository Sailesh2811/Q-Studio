# The extension registry

A registry is a folder of static files. Put it on any web server (https), or use it from disk (`file://`)
or from `scripts/serve_registry.py` on this computer. Its address is the same setting as for Studio updates
(Settings → Network → *Update and extension registry address*); there is no default address.

```text
<address>/
  stable/studio.json        Studio's latest release (UPDATES.md)
  stable/index.json         the extensions of the stable channel
  preview/...               the same for the preview channel
  studio/<installer files>
  extensions/<id>-<version>.qext
```

## `<channel>/index.json`

```json
{
  "signed": {
    "kind": "qaulium-extension-index/v1",
    "channel": "stable",
    "generated": "…",
    "extensions": [
      {
        "id": "qaulium.quantum-architect",
        "displayName": "Quantum Architect",
        "description": "…",
        "publisher": "Qaulium AI",
        "categories": ["Design"],
        "versions": [
          {"version": "1.0.0", "engines": ">=0.9.0-beta.1 <1", "url": "extensions/qaulium.quantum-architect-1.0.0.qext",
           "size": 123456, "sha256": "…", "permissions": ["workflow.read"], "released": "…", "notes": "…"}
        ]
      }
    ]
  },
  "signature": {"alg": "ed25519", "key_id": "…", "signature": "…"}
}
```

The index is signed the same way as the Studio manifest. Each `.qext` is also signed itself, and is
checked twice: against the size and sha256 in the signed index, then as a package (every file's hash and
its own signature). Old versions stay listed, so people can install them or roll back to them.

## In the app

- **Extensions → Registry** lists the index, with search, and installs through the same consent dialog as
  a file.
- **Extensions → Updates** lists what the last check found.
- With no address set, the Registry tab says so and contacts nothing.

## Publishing extensions

```text
uv run python scripts/publish.py --key /secure/publisher.pem --out out/registry --channel stable \
  --extension extensions/quantum-architect --extension extensions/compiler-observatory --extension-notes "…"
```

This builds and signs each `.qext` and adds it to the index, keeping the versions already listed. The key is
read only from the path given. `scripts/build_qext.py` builds one package without publishing it.
