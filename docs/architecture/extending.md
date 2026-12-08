# Add your own node

A node is a **manifest** (JSON: ports, parameters, metadata) and a **class** (what it builds). Adding one needs no change to the Build Factory or the compilers.

## 1 · Write the class

<!-- doctest: skip reason="part of a plugin package, not a standalone program" -->
```python
# my_nodes.py
from qstudio_nodes import ExpandContext, Fragment, NodeImpl


class Ghz(NodeImpl):
    def expand(self, ctx: ExpandContext) -> Fragment:
        n = ctx.widths["out"]                    # resolved width of the output port
        frag = Fragment(n).g("h", 0)
        for q in range(n - 1):
            frag.g("cx", q, q + 1)
        return frag
```

`expand` returns a fragment on the node's **local** qubits. The local layout is: its qubit inputs (in port order), then fresh qubit outputs that aren't pass-throughs, then its own `registers`.

## 2 · Describe it

<!-- doctest: skip reason="part of a plugin package, not a standalone program" -->
```python
def manifests():
    return [{
        "id": "ghz", "version": "0.1.0", "kind": "state_prep", "engine": "quantum",
        "label": "GHZ State", "category": "input",
        "description": "Prepares (|0…0⟩ + |1…1⟩)/√2 on n qubits.",
        "inputs": [],
        "outputs": [{"name": "out", "kind": "QReg", "arity": "n"}],
        "params": {"type": "object", "required": ["n"],
                   "properties": {"n": {"type": "integer", "minimum": 2, "maximum": 30, "default": 3}}},
        "implementations": {"python": "my_nodes:Ghz"},
    }]
```

- `arity: "n"` means "the width comes from parameter `n`, or is inferred from what you connect".
- A *slot* is an input with `"kind": "Unitary"` or `"Oracle"` and `"slot": true`; its circuit arrives in `ctx.operands["<port name>"]`.
- `"passthrough": "in"` on a `QReg` output means "the same qubits as input `in`".

## 3 · Register it

In your package's `pyproject.toml`:

```toml
[project.entry-points."qstudio.nodes"]
mine = "my_nodes:manifests"
```

Install it into the backend's environment and restart the backend. (Built-in nodes are just manifests in `qstudio_nodes/manifests/` and classes in `qstudio_nodes/library/`.)

This exact example is exercised by the project's tests: a 4-qubit GHZ node measured gives `0000` and `1111`, about half each.

## 4 · See it on the canvas

Regenerate the frontend's node catalogue and reference pages:

<!-- doctest: skip reason="regenerates files in the repository" -->
```bash
uv run python scripts/export_schemas.py     # frontend/src/data/generated/*
uv run python scripts/gen_docs.py           # docs/reference/*.md
```

The block appears under **Components → Quantum nodes**, with a generic glyph. To give it its own, add an SVG to `GLYPHS` in `frontend/src/components/flow/node-glyphs.tsx` keyed by the node id.

## Other hooks

| hook | when |
|---|---|
| `postprocess(ctx, counts)` | turn the node's measured registers into output values (Shor's `factors`, QPE's `phase`) — see `library/algorithms.py` |
| `run_hybrid(ctx)` | for `"engine": "hybrid"` nodes: drive an optimizer with `ctx.evaluate(fragment, bindings, observables)` and `ctx.sample(...)` — see `library/hybrid.py` |
| `validate_params(params)` | extra checks beyond the JSON Schema |
| `ports(params)` | ports that depend on parameters (a circuit block's θ inputs) |
| `"dynamic": "source" \| "sink"` | take part in in-circuit feed-forward |
