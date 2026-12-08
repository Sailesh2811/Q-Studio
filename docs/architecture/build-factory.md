# Build Factory

The Build Factory turns a canvas graph into the [IR](/reference/ir) and checks it. It is its own package behind a stable interface:

<!-- doctest: skip reason="an interface excerpt, not a program" -->
```python
class BuildFactory(Protocol):
    def build(self, graph: dict) -> IRDocument: ...
    def validate(self, ir: IRDocument, targets: list[TargetSpec]) -> ValidationReport: ...
```

## Passes

1. **Normalise** — drop canvas-only fields, sort nodes and edges (this is what makes the hash order-independent).
2. **Expand composites** — recursively inline them, prefixing ids (`outer/inner/node`) and rewiring boundary edges through the declared ports. Recursion and nesting beyond 256 levels are rejected.
3. **Resolve nodes and ports** — look up manifests; validate each node's params against its JSON Schema (validators are compiled once per manifest and results memoised).
4. **Type-check edges** — against the shared rule table; width mismatches, duplicate inputs and no-cloning violations are reported with the node and edge.
5. **Infer widths** — symbolic `QReg[n]` sizes propagate across edges (worklist, linear in graph size).
6. **Detect cycles** — Tarjan's strongly-connected components; the message lists the nodes in the cycle.
7. **Order** — deterministic topological sort (lexicographic tie-break).
8. **Partition into stages** — coherent edges form one stage per connected circuit; each classical edge becomes a boundary; hybrid and classical nodes get their own stages. In-circuit feed-forward between a *dynamic source* and *dynamic sink* is kept inside the stage.
9. **Allocate qubits** — per stage, each node's local layout is mapped to global indices.
10. **Emit** the canonical IR and hash it.

**Validate / route** then checks each stage against each candidate target: qubit fit, measurement vs statevector, dynamic-circuit support, availability, gate support and connectivity notes. It picks the first target that fits.

## Choosing the implementation

<!-- doctest: skip reason="two alternative settings, not a script" -->
```bash
QSTUDIO_BUILD_FACTORY=python    # default: the pure-Python reference
QSTUDIO_BUILD_FACTORY=native    # mypyc-compiled build of the same source
```

or `[qstudio] build_factory` in `qstudio.toml`. Both are discovered through the `qstudio.build_factory` entry-point group.

## Performance and the native build

After removing a hotspot (the JSON-schema library re-checked each node type's *schema* on every call), the Python implementation builds 10,000 nodes in about 0.4 s. A mypyc-compiled build of the **same source** is only about 1.2× faster — below the 2× bar the project set — so it is opt-in:

<!-- doctest: skip reason="the native build needs a C compiler and the benchmark takes minutes; the native Build Factory is not in this release on hosted Studio" -->
```bash
uv sync --extra native
uv run python bench/run.py                # regenerates docs/build_factory_benchmarks.md
```

Numbers and the decision: [Benchmarks](/build_factory_benchmarks). Both implementations must pass the same golden-IR conformance suite, and the swap test checks that switching changes no output.
