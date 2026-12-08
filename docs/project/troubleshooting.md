# Troubleshooting

> Organized by what you see. Every typed error code and what to do about it is in [Error codes](/reference/errors).

## I cannot sign in or create an account

| You see | Do this |
|---|---|
| "verify your email first" | Open the link in the verification email; check spam. Contact support if no email arrives within a few minutes |
| **Accept the terms to continue** | Tick the box for the Terms of Service and Privacy Policy |
| **Sign-ups are closed** | New accounts are off on this server; sign in with an existing account |
| **Your access is waiting for approval** | The server admits new accounts by approval or invitation; wait for an administrator |
| A request for a code after your password | Two-step sign-in is on: enter the code from your authenticator app |
| Signed out on every device | Signing out on hosted Studio ends every session of your account; sign in again |

More: [Sign in](/guide/sign-in).

## A feature from the docs is missing, or answers "not in this release"

Hosted (production) Studio leaves out what is not in this release: deploying instances, Compute, Functions,
Databases, Storage, the code sandbox, experimental templates and Amazon Braket. Their API answers 404
`not_in_this_release` or `not_enabled`. See [What is in this release](/guide/status).

## My run is refused before it starts

| You see | Do this |
|---|---|
| **Confirm and run** with a cost | The run drains at least your confirmation threshold: check the figure and confirm |
| `battery_empty`, `insufficient`, `budget_reached` | Wait for the monthly recharge, or ask an org admin (budget) or Qaulium AI support (plan, gift) |
| `plan_limit` | Your plan does not include it (more qubits, real QPUs…); the message names the plan that does |
| `concurrency` | Your organization has as many runs going as its plan allows; wait for one to finish |
| 429 "too many requests" | Wait for the seconds in `Retry-After` |
| The run is **blocked** with a check | Read the checks report; it names the node and offers a fix ([Checks before every run](/guide/running#checks-before-every-run)) |

## IBM hardware is unavailable or refuses

| You see | Do this |
|---|---|
| `ibm_runtime` unavailable, or `hardware_disabled` | Hardware is not enabled for your organization yet; use a simulator, or contact support to enable it |
| `byok_required` | An org admin stores your organization's IBM key as the org secret `QISKIT_IBM_TOKEN` |
| `kill_switch`, `kill_switch_org` | Hardware was switched off by the platform; use a simulator |
| `approval_expired`, `approval_mismatch` | Confirm the run again (an approval lasts 15 minutes and covers one exact estimate) |
| `cap_*` | A shots or QPU-seconds cap was reached; lower the shots or wait for the next UTC day |

More: [Hardware runs](/guide/hardware).

## A pipeline stage says "skipped" or "observe"

That is expected in this release. S2, S3 and S5 only record, and are skipped when they do not apply (no Data loader
block, no compression tolerance in the spec, an ideal simulator). See [the pipeline](/guide/pipeline).

## My connection is refused

The message says why. The common ones:

| message starts with | meaning | fix |
|---|---|---|
| *Counts is a measured classical result…* | measured data can't feed live qubits | measure in an earlier stage and use a bridge (Bitstrings → Oracle), or re-encode with State Prep |
| *Width mismatch* | `QReg[3]` into `QReg[2]` | change one block's size |
| *…already has a connection* | an input takes one | remove the old connection |
| *These qubits are already wired elsewhere* | no cloning | route the qubits to one place |
| *This connection would create a cycle* | feedback | use the Variational Loop for iteration |

## Validation / build error codes

These appear as cards in the Run view and in API responses (`errors[].code`).

| code | meaning |
|---|---|
| `incompatible_ports` | the two port types can't connect (message explains) |
| `width_mismatch` | a gate in a slot (or other sized ports) disagree on width; `ctrl` modifiers count |
| `qubit_mismatch` | qubits wired into a register of another width without a qubit map — **Map qubits** |
| `bad_qubit_map` | the map has the wrong length, names a source qubit that doesn't exist, or uses one twice |
| `not_unitary` | a block that measures/resets is invoked as a gate, or given modifiers |
| `modifiers_not_allowed`, `bad_modifiers`, `qubit_map_not_allowed` | modifiers off an invoke edge, invalid modifier values, a map off a compose edge |
| `edge_kind_mismatch` | the graph declares an edge `kind` that its ports don't make |
| `coherent_boundary` | qubits wired into or out of a hybrid/classical stage — **Insert Measure** |
| `cycle` | the graph has a cycle (message lists the nodes) |
| `stage_cycle` | stages would depend on each other cyclically |
| `feedforward` | a classical result feeds back into the circuit it came from, other than the supported mid-circuit-measure → conditional pattern |
| `mixed_use` | a block used *only* as a gate also has classical outputs connected — wire it on qubits, or use a second block |
| `no_cloning` | one qubit output goes to several places |
| `multiple_inputs` | one input has several connections |
| `missing_input` | a required input isn't connected |
| `unknown_node_type`, `unknown_port`, `dangling_edge` | the graph names something that doesn't exist (for example a file saved by a newer build) |
| `bad_params` | a parameter breaks its schema (message gives the path) |
| `unknown_width` | a width can't be inferred — set it on a block |
| `bad_export`, `unknown_composite`, `recursive_composite`, `nesting_too_deep` | composite definition problems |
| `version_mismatch` | a node's pinned version differs from the installed one |
| `bad_schema` | unsupported graph schema string |
| `no_target` | no selected backend fits a stage (reasons listed) |
| `unmeasured_stage` *(warning)* | a stage has no Measure: simulators return probabilities, QPUs would refuse |
| `late_bound` *(warning)* | a stage depends on earlier results; its gates are checked at run time |

## A run fails at a stage

| message | cause |
|---|---|
| *Stage sN fits no target: …* | the chosen backend can't run it — more qubits than its limit, no measurement on a QPU, or dynamic circuits on PennyLane |
| *…is unavailable: Set QISKIT_IBM_TOKEN…* | IBM isn't configured — see [Backends](/guide/backends#ibm-quantum) |
| *…not in this release* | Amazon Braket, which is a stub |
| *QPU runs use the device's own noise* / *…runs noiseless* | you set a noise model on a backend that can't use one |
| *the loop body must use the symbol 'theta'* | a Loop/VQE ansatz circuit has no `theta[i]` parameters |
| *the feature_map slot must use the symbol 'x'* | a VQC feature-map circuit needs `x[i]` |
| *parameter … is unbound* | a block uses a θ symbol with no value — connect a `Params` output or set `bindings` |

## A saved file won't open

**File → Open file…** refuses files whose node types this Studio doesn't have, edges that point at missing nodes, or duplicate node ids, and says which. Edges whose ports no longer exist are dropped and counted.

## Results look wrong

- **Bit order**: the rightmost bit is qubit 0.
- **Noise** is off unless you enable it; with it on, deep circuits (many CNOTs) lose peak height quickly.
- **Few shots** give ragged distributions — raise `shots`.
- A `Measure` after only some qubits reports only those bits.
