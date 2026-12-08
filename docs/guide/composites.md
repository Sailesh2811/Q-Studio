# Composites

> **Status: Shipped.**

A **composite** is a saved sub-graph that behaves like one block. Use it to tidy a graph, to reuse a sub-circuit, or to plug a multi-block construction into a slot. Composites nest to any depth.

## Group blocks

1. Select the blocks (drag a box on empty canvas, or **Ctrl/⌘-click**).
2. Right-click one of them → **Group as composite**.

![A grouped composite](/img/composite-open.png)

The selected blocks move inside the new composite. Every connection that crossed the selection boundary becomes a **port** on the composite — with the type and width of the inner port, and the same name — and your outer wiring is re-attached to it. Any block can be grouped; a node this build doesn't know (for example from a file saved by a newer build) is refused with a reason.

## Open and edit

Right-click a composite → **Open**. The canvas now shows the inside, and a **breadcrumb** at the top (`Workflow › Composite`) shows where you are; click any part to go back up. Edit it like any graph: add blocks, connect, change parameters, edit circuits. Your edits are written back to the parent immediately, at any depth. If you delete a block that a port pointed to, that port and its outer connections are removed.

**Code** works inside a composite, and on a composite it lists every block within.

## Ungroup

Right-click → **Ungroup** puts the blocks back in the parent graph, re-attaching connections.

## Using a composite in a slot

Give the composite a `Unitary` (or `Oracle`) output port — for example by grouping a block whose Unitary output is connected to something outside — and connect that port to a slot. [Tutorial 6](/tutorials/composite) and the **Shor (N=15)** seed show it.

## Good to know

- Each composite carries its **own copy** of its definition. Two groups made from the same blocks are independent. (The backend also accepts shared definitions by reference; the canvas does not create those.)
- Canvas positions inside composites are stored but ignored when building, so moving blocks never changes the IR hash.
- A composite whose definition is recursive, or nested more than 256 levels, is rejected with a clear error.
