# Library and components

> **Status: Shipped.** The Components panel, composites, the library (private, organization or public items) and
> snippets are in this release. Each catalog component has a check; its **Verified** mark is shown only when that
> check passed against the component's current manifest. Node Forge (writing and publishing your own node types)
> does **not** exist in this release.

## Components

**Components** in the left rail lists every block you can put on the canvas, by category. Drag one onto the
canvas, or click it to see its ports, parameters and where it is implemented. Every node type is listed in the
[Node reference](/reference/nodes), generated from the node manifests.

The [Component catalog](/components/CATALOG) describes the algorithm and subroutine components,
each with its sources and the check that verifies it (against an analytic result, an exact simulation or an
independent implementation). The catalog page is generated; its "verified (CI)" column records which components
have a check, and the product shows the **Verified** mark only after that check passed.

## Your own blocks

| What | How | Page |
|---|---|---|
| A circuit you draw | A **Circuit Block**, edited in the composer | [Circuit composer](/guide/composer) |
| A group of blocks that acts as one | Select blocks → **Group as composite** | [Composites](/guide/composites) |
| Code you already have | Import OpenQASM 3, Qiskit or PennyLane source; the code is read, never run | [Circuit composer](/guide/composer#import-code) |
| A small group of nodes to reuse | **Snippets** in the Code view's tool rail | [The Code view](/guide/code-view#snippets) |

## The library

Right-click a circuit block or a composite and choose **Save to library…**. Give it a name, a version (for
example `1.0.0`), tags and a visibility:

| Visibility | Who sees it |
|---|---|
| Private | Only you (needs a plan with private library items) |
| Org | Everyone in your organization |
| Public | Every signed-in user |

Versions cannot be changed: to change an item, save a new version. The Build Factory checks each item when it is
saved. Your library, and what is shared with you, is **My library** at the top of the Components panel; drag an item
onto any canvas.

## What is not in this release

- **Node Forge**: no user-authored node types, no sandbox for them and no publishing channels. The library holds
  circuits and composites made from existing node types.
- New node types cannot be added from Studio in this release; group blocks into a [composite](/guide/composites) instead.
