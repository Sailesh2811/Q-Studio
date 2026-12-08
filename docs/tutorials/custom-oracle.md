# 2 · Your own oracle

> **Status: Shipped.** Runs on the simulators in Studio.

**Goal:** draw a circuit and use it as Grover's oracle. **Workflow:** *Custom Oracle → Grover*.

## The idea

Grover needs an **oracle**: a circuit that flips the sign of the item you are looking for. Instead of listing the item in a parameter, you build the circuit yourself in a **Circuit Block** and plug its **Unitary** output into Grover's **oracle slot**.

![Custom oracle workflow](/img/composer.png)

## Open the composer

Right-click the Circuit Block → **Edit circuit**. It already holds a 4-qubit oracle for `1011`:

```
X on q2          ← flips the one 0-bit so "1011" becomes "1111"
Z with 3 controls on q0 q1 q2 → q3     ← flips the sign of |1111⟩
X on q2          ← undo
```

(Bit order: `1011` has q0 = 1, q1 = 1, q2 = 0, q3 = 1, so only q2 needs flipping.)

## Change the target by editing the QASM

In the right-hand **OpenQASM 3** panel replace the gate lines with an oracle for `0110` (q0 = 0, q3 = 0 need flipping):

```c
OPENQASM 3.0;
include "stdgates.inc";
qubit[4] q;
x q[0];
x q[3];
ctrl(3) @ z q[0], q[1], q[2], q[3];
x q[0];
x q[3];
```

After a moment the circuit above redraws with the new gates. Click **Save to block**.

## Run

**Run → Run workflow → View results**: `0110` now holds ~96% of the shots.

## Build it by dragging instead

Delete the gates, then: drag **X** onto wires q0 and q3, open the **Controlled** builder in the palette, choose **Z** with **3** controls and drag it onto q3, then add two more X gates. The preview on the right shows the probability amplitudes as you go.

## What just happened

The block's **Unitary** output is a circuit used *as a gate*. Grover calls it twice, between Hadamard layers. Because it fills a slot, the block is no longer placed on a qubit wire — that is why the Circuit Block has no connection into the Measure.

**Next:** [Measure, then bridge](/tutorials/bridge).
