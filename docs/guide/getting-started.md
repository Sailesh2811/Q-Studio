# Getting started

Qaulium Studio runs in your browser at **[studio.qauliumai.com](https://studio.qauliumai.com)**. There is nothing to
install: sign in, create a project and run your first workflow in about two minutes.

## Sign in

1. Open [studio.qauliumai.com](https://studio.qauliumai.com).
2. Sign in with your email and a password (or another sign-in option shown on the page). A new account confirms
   its email address first.
3. Accept the Terms and the Privacy Policy the first time.

[Sign in](/guide/sign-in) has the details (passwords, two-step verification, signing out everywhere).

Every account starts on the **Free** plan with **Batteries**, the units runs are metered in: simulator runs cost very
little, and a run tells you its cost before it starts. See [Batteries](/guide/batteries).

## Your first workflow

1. On the welcome screen click **Create new project**.
2. Give the project a name and press **Enter**. It opens on **Grover Search**, one of the bundled examples.
3. (Any example can be opened later from **Workflows** in the sidebar.)
4. Open the **Run** tab, keep the default simulator, and click **Run workflow**.
5. When the stage turns green click **View results**.

You should see the measurement distribution with `101` at about 94%.

![Results of the Grover workflow](/img/results-grover.png)

That graph is two blocks: *Grover Search* (searching 3 qubits for `101`) wired into a *Measure*. Everything else in the platform is variations on this.

## What to try next

| try | what you learn |
|---|---|
| **Bitstring → Grover Bridge** | a measured result becomes the next stage's oracle (a classical boundary) |
| **VQC → Grover Bridge** | training inside a bounded loop, then bridging into Grover |
| **Shor (N=15)** | an inverse-QFT composite plugged into a slot |
| right-click a block → **Code** | the block's circuit as OpenQASM 3 / Python |
| right-click a Circuit Block → **Edit circuit** | the gate composer |
| drag **Measure → Grover.in** | the canvas refuses, and says why |

The [tutorials](/tutorials/) walk through each of these.


## Use Studio from code

Every workflow is also a Python graph and a readable `.qgraph.yaml` file, and every action has an HTTP API: see
[Code first](/guide/code-first) and [Using the API](/guide/api-usage).
