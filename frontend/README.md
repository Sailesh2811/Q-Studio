# Qaulium Studio — frontend shell

A production-quality **UI shell** for Qaulium Studio: the visual language and
user flow for a quantum development environment. There is no product logic —
no quantum execution, AI calls, backend, persistence or auth. Every data source
is a static module under `src/data/`, and the editor is read-only.

```bash
npm install
npm run dev      # http://localhost:3000
npm run build    # typecheck + production build
npm run lint     # biome
```

## The flow

```
WELCOME  ──Create a Project──▶  PROJECT INTENT  ──Enter──▶  WORKSPACE
```

State lives in one hook, `src/hooks/use-studio-session.ts`. No router, no store
library, nothing persisted.

## Where the design comes from

The workspace is built to match `targets/Pasted image.png`. The palette and
geometry below are **measured** from it (modal colour per region, to see past
the JPEG noise), not eyeballed:

| Token | Value | Used for |
|---|---|---|
| `--background` | `#242424` | window, top bar, editor, rail, status bar |
| `--panel` | `#333333` | sidebar, AI card, pills |
| `--panel-raised` | `#3D3D3D` | hover |
| `--tab-active` | `#484848` | the active tab pill |

Geometry: 40px top bar, 40px rail (30×30 items, 9px radius), 292px sidebar,
20px tree rows, 32px tab strip, 30px status bar, 19px editor line pitch.

**Structure is communicated by tonal steps, not borders.** The target has almost
no visible 1px lines — reach for a `--panel` step before reaching for a border.
Typography and the semantic type scale still come from the previous Studio
(`Studio_betav2/DESIGN.md`).

## Navigation

The rail carries a **Project explorer** (active by default, as in the target)
followed by the five Studio pillars. The explorer shows the project tree; a
pillar shows that pillar's items. Everything is declared in `src/data/pillars.ts`
and `src/data/project-tree.ts`, so the product architecture is editable in one
place.

```
DISCOVER      Explore · Templates · Documentation
BUILD         Circuit · Workflow · Code · Components
INTELLIGENCE  AI Assistant · Optimization · Analysis
FUSION        Hybrid Workflows · Quantum + AI · Hardware
COMPUTE       Simulator · Resources · QPU
```

## The product model

The Studio is workflow-first. The user thinks:

```
PROJECT → WORKFLOWS → NODES → EXECUTION → RESULTS
```

and not `PROJECT → FILES → PYTHON → CRYSTAL`. The rail's **Project** panel is
the front door and lists product objects — Workflows, Components, Resources,
Runs, Results. A workflow appears as "Portfolio Optimization", never as
`workflow.crystal`.

The filesystem still exists and still works; it moved to the rail's **Files**
item. `src/` holds the implementation and is deliberately not the navigation
experience.

```
visual graph  →  workflow model  →  .crystal  →  components  →  src/  →  runtime
```

Opening a workflow gives it four views:

| View | What it is |
|---|---|
| Build | the node canvas — the source of truth |
| Code | the `.crystal` document, **generated from the live graph** |
| Run | staged execution (simulated in the browser) |
| Results | measurements and artifacts from the last run |

Code regenerates on every render via `src/lib/serialize-crystal.ts`, so dragging
a node visibly changes the document. That is the architecture demonstrated
rather than asserted.

Components carry both a `category` (graph role — drives port colours) and a
`domain` (Quantum / AI / Optimization / Data — the product grouping). These are
different axes and are deliberately not merged.

## The node builder

`.crystal` files open as ordinary editor tabs and render a React Flow canvas
instead of code. A flow is just another open file — same tabs, same breadcrumb,
same close behaviour.

**On the extension**: CRYSTAL is the Qaulium Executor, the CLI that runs flows
(`Studio_betav2/src/crystal`). The previous Studio stored flows as plain JSON;
naming the file after the runtime that executes it is a convention this Studio
introduces, not one inherited.

- `src/data/node-catalog.ts` — one array drives the palette, the node renderer
  and the seeded graphs. Adding a node type is a single edit.
- `src/data/crystal-flows.ts` — seeded graphs per path. Columns and rows are
  spaced so a graph never opens with nodes overlapping.
- `src/components/flow/` — canvas, node, zoom controls.

Node design is deliberately calm: 220px wide, 12px radius, one accent per node
(its category, carried by the icon chip and the handles), one hairline, one soft
shadow. Handles are a 32px invisible hit target over a 9px dot — dragging a 9px
circle is miserable.

React Flow's attribution is kept and moved bottom-left (the prompt card sits
bottom-right); hiding it needs their paid tier.

The palette lives under **Discover → Components**; **Build → Bundles** lists
installable packs (Qiskit, Cirq, PennyLane…) that expand inline to bordered
component cards. Both drag onto an open canvas via a single
`application/qaulium-node` dataTransfer key.

## The editor

`src/lib/tokenize.ts` is a ~150-line tokenizer covering the four languages in
the mock project. The files shown are fixtures in `src/data/editor-content.ts`,
not user input, so a real highlighter would be a dependency bought for nothing.
Every file in the tree has content behind it.

## QPU design & validation

`Intelligence → QPU Design` opens a chip designer. It starts as a chat — describe
a processor ("Design a photonic chip with a ring resonator") and the stack is
laid out and animated into place.

The designer opens on a **launch screen** (`qpu-launch-screen.tsx`): a composer,
the six things the crew can be asked to do, and the library — thirty worked
devices behind a section filter and a text filter.

**It uses the app's own system rather than sizes picked per element.** The type
scale in `tailwind.config.mjs` carries a comment saying to use it instead of
ad-hoc `text-[NNpx]`; the first version of this screen used eleven different
pixel sizes and one scale token, which is why nothing on it shared a rhythm. It
also hand-rolled a composer when `intent/chat-composer.tsx` is the app's
canonical one and the screen immediately before this one uses it — so the
primary action looked weaker here than on the screen it follows. It is the same
composer now.

Everything sits on **one left axis**: the headline, the composer, the tasks, the
filter bar and the first card in the grid share a left edge, asserted to within
a pixel. The screen used to centre its hero and left-align its library, which
reads as two pages stapled together.

The page is **monochrome except where colour carries meaning** — which is the
rule `styles/index.css` already states for itself ("structure is communicated by
TONAL STEPS, not borders"). The only colour is the die drawings' silicon blue
and oxide gold, and the five agent colours.

**Each task shows which specialists it puts to work**, as coloured dots read off
`planFor(label).steps` — five for "Design a 4-qubit cell", three for
"Characterise the mesh". That is the real dependency graph, and it teaches the
crew where the knowledge is useful instead of stranding a colour legend above
the fold. The tasks themselves had no route to them at all before this screen:
the only thing that rendered `PLAN_EXAMPLES` was the dock's empty state, and the
dock never mounts empty. The toolbar's **Library** button is the way back;
before it, the launch screen was reachable only by closing and reopening the
tab.

The mock disclosure is **one sentence at the foot of the page**, in prose. It
was a monospace pill in the hero's eyebrow slot — the first thing read on the
screen, and the thing that looked most like a debug artefact.

**Each device is a different device.** A card carries a component id and loads
that component directly; it does not route a prompt through a classifier,
because a classifier that only answers "photonic or not" is what once made every
card open one of two devices. A processor card builds through its *machine*
rather than the component default, since the scale lives on the machine — that
is what separates Sycamore from Ankaa-3. Card thumbnails are inline SVG drawn
from each entry's own shape rather than shipped images, so a card cannot
advertise geometry the library does not contain.

**And each card has to draw a different device too.** Three superconducting
processors shared one `shape: "array"` and two mesh processors shared
`shape: "mesh"`, so five cards drew two pictures. The drawings now take the
machine's own record: Heron's heavy-hex lattice drops every other site on
alternate rows — the trade that gives its interior qubits three neighbours
instead of four — Sycamore is a 5×5 square and Ankaa a 4×4, and the mesh rail
count and depth follow the mode count, so an 8-mode X8 and a 20-mode QuiX are
visibly different meshes.

Two drawing bugs surfaced the moment the thumbnails were large enough to see.
`METAL` was `#c9d2dd` and the silicon die was `#c8d2dc` — one point apart — so
**every superconducting device drawn as metal on its die was invisible**, and
those cards rendered as blank slabs. The die is the darker tone now, which is
also what it is: a wafer with a brighter film patterned on top. Separately the
meander and the mesh were drawn in flat SVG coordinates rather than the die's
isometric projection, so they ran off the edges of the diamond and appeared to
float beside the chip rather than sit on it.

The assistant is a **column beside the CAD**, not a card floating over its
corner. As an overlay it cost the device a corner of its own pane and forced the
maths overlay to reserve a 340px gutter it could never use; as a column it has
room for the crew strip, the running plan, and a palette of every one of the
sixteen mock commands and six plans, filtered by whatever is typed in the
composer. Three of those commands used to be visible, in an empty state that
never rendered.

The designer itself has a Structures/Mediums panel, a toolbar with
**3D | Schematic**, **Cross-Section**, a **device preset** menu and
**Validate**, the viewport, and a docked assistant. Sixteen commands drive it —
eight that mutate the design and eight that run the solver:

```
DESIGN   optimise the design · raise fidelity to 99.5% · accommodate a
         monolithic 3D stack · reduce crosstalk · scale to 16 qubits · thin the
         dielectric to 200nm · add a TiN heater · switch to photonic

SOLVER   run the simulation · solve the modes · find the resonance · compute the
         transmission · sweep the coupling gap · optimise for critical coupling ·
         run a convergence check · estimate the T1 budget
```

The solver commands come **first** in the table on purpose. `runCommand` takes
the first regex that matches, and the design commands are greedy — `/thin/`
catches "something" and `/\d+\s*nm/` catches any prompt with a wavelength in
it, so a simulation request would otherwise be answered by a geometry edit.

Numbers are read out of the prompt, so "raise fidelity to 99.2%" and "scale to
32 qubits" work too. Anything unmatched says so and lists what is supported.

**Validation is causal.** `chip-validation.ts` derives results from the current
design rather than randomising them — crosstalk margin *fails* until you run
"reduce crosstalk", then passes. A wall of green checkmarks would look the same
and mean nothing.

### Processors

A **Processors** section in the library, and a menu in the toolbar. These are
whole machines rather than devices, and the distinction is load-bearing on the
photonic side: a photonic processor is not a bigger ring resonator.

- **Superconducting** — IBM Heron r2 and Eagle r3 (heavy-hex), Google Sycamore,
  Rigetti Ankaa-3, IQM Garnet. Full dies through `chip/layout.ts`, so a Heron
  really is drawn heavy-hex and a Sycamore really is drawn square.
- **Photonic** — Xanadu X8, Quandela Ascella, QuiX 20-mode as **Clements meshes**;
  Xanadu Borealis and ORCA PT-2 as **time-bin loops**.

A Clements mesh is N waveguides crossed by N(N−1)/2 Mach–Zehnder
interferometers, each a coupler, a phase, a coupler and a phase. That count is
not a layout choice — it is exactly the number of Givens rotations needed to
triangularise an N×N unitary, which is why such a mesh can realise **any** of
them. The 8-mode mesh builds 28 MZIs because 8·7/2 = 28.

A time-bin machine is the opposite trick: Borealis reports 216 modes and contains
one squeezer and three fibre delay loops. The mode count is a property of the
pulse train, not the hardware, so the hardware is small — and drawing the loops
is drawing the point.

Mesh guides are drawn wider than their true 500 nm, and the code says so. At
true width a 300 µm mesh renders as a bare die; the subject of that component is
the topology, not the cross-section. `components/photonic.ts` draws guides at
true width, because there the cross-section *is* the subject.

### Live telemetry

A **Device** tab carrying per-qubit T₁, T₂, readout error and frequency, or
per-mode transmission and phase, on a map laid out on the processor's own
connectivity — a heavy-hex machine's calibration map is heavy-hex.

Values move as a **mean-reverting random walk**, not white noise. Real
calibration data drifts and is pulled back toward a set point; independent
samples every tick would read as a broken instrument rather than a working one,
and the difference shows immediately in a sparkline.

Mock, and labelled mock.

### The crew

Five named specialists — Layout, Device, RF & Routing, Verification, Solver —
defined in `lib/qpu/agent/crew.ts`, each with a colour it uses consistently in
three places at once: the swatch in the crew strip, the lane in the plan, and
the pulse on the part it has claimed in the viewport.

**The parallelism is real.** Every `PlanStep` carries an `owner` and an `after`
list, and the runner in `qpu-workbench.tsx` is a dependency scheduler: a step
starts when its dependencies have finished, so steps owned by different agents
that need nothing from each other genuinely overlap. The graph is the honest
one — the junction waits on the capacitor because E_J/E_C is what puts the cell
in the transmon regime; meshing the domain waits on nothing, so the Solver works
across the whole plan. `Design a 4-qubit cell` has a 6.7s critical path against
14s of serial work, with three agents in flight at once.

That claim is tested rather than asserted: the suite samples step states through
a run and fails if no two owners are ever running together, or if any step
starts before something it declares a dependency on has finished. A crew that
never overlaps is a serial runner with colours on it.

**Attention, without one camera chasing five agents.** Each working agent pins a
labelled badge to its part through `screenPosition`, pulses that part in its own
colour via `claimPart`, and the camera *leans* toward whoever is active with
`orbitNudge` rather than being seized by each claim in turn — measured at ~21°
of drift across a plan. Before settling, an agent pulses two or three candidates
from its own parts; the badge says "evaluating candidates" while it does,
because no decision has been made yet.

**Equations follow their owner.** A step can name formulae, and the cards that
appear over the device are tinted and captioned with the agent that brought them
up. The card layout is derived from the pane width rather than fixed, so the
same overlay works in the ~480px viewport a 1280px window leaves and the ~950px
one a 1920px window does.

**Optimisation that converges.** Golden-section search over one parameter
against a cost computed from `chip/physics.ts`. It converges because it is a
search — the bracket provably shrinks by φ each iteration — and the cost curve in
the dock is the iterations it actually took.

**Calibration.** Randomised benchmarking fits `F = A·p^m + B` by **weighted**
least squares over ten sequence lengths and reports the error per Clifford. The
fit is real: SPAM error absorbs into A and B, which is the whole reason RB
isolates the gate error, and a number that was assigned rather than fitted could
not be checked.

The weighting is not a detail. Taking a log turns constant measurement noise
into noise that grows as the signal decays, so an unweighted fit lets the points
nearest the depolarising floor — carrying almost no information and the most
leverage on the slope — dominate. Unweighted, a 1% error per Clifford came back
as 0.51% with six digits of false confidence. Weighting each point by `(F − B)²`,
the first-order variance of the log transform, tracks the real rate across three
decades. The test injects a known rate and asserts the fit recovers it, which is
what caught this.

A mesh task also has to land on a device that *has* a mesh. Mode counts are
declared per component (`MESH_MODES`), not inferred from the domain size — the
inferred version answered for any device at all, and cheerfully reported a
90-mode mesh with 4005 MZIs for a superconducting die with no interferometer
anywhere on it.

**Programming the processor.** The **Clements decomposition**, implemented.
Given a target unitary it produces θ and φ for every MZI by nulling the lower
triangle with Givens rotations, and the residual's diagonality is measured, not
asserted — it comes out at 1.0 for DFT-4, DFT-8, DFT-12 and Hadamard-8. If the
algebra were wrong, the mesh would be lit from meaningless numbers and that
figure is the only thing that would say so. It caught exactly that during
development: the first implementation nulled the upper row of each pair instead
of the lower, and scored 0.03–0.17.

### Device presets

A menu of **mock** configurations — IBM Heron r2 and Eagle r3, Google Sycamore,
Rigetti Ankaa-3, IQM Garnet, Xanadu X8. The names are real machines and the
shapes of the numbers follow what those vendors publish, but the values are
illustrative and nothing here talks to a provider. The menu says so in its own
footer.

What the presets genuinely carry is **topology**. A square grid gives every
interior qubit four neighbours; heavy-hex gives it three, which is the trade real
devices make to keep frequency collisions manageable as the array grows. They lay
out visibly differently, and `chip/layout.ts` builds both.

Each preset reports two qubit counts — the device's and the die's. A 156-site
array at this die size is a grey smear, so the view builds a representative
block, and the UI always says both numbers rather than showing one and labelling
it the other.

### One device per entry

`ChipDesign.component` is the dispatch key for geometry, construction order,
physics and monitors. It replaced `design.kind`, which has two values — so
keying off it gave two of everything no matter how many entries the library had.
Each component in `lib/qpu/components/` owns all five, and nothing is shared
unless it is genuinely shared.

**Each device has its own domain, in µm.** A strip waveguide is 0.22 µm tall and
a die is 900 µm across; one shared scale cannot serve both, and float32 depth
precision gives out long before that ratio. So every component is authored at its
true size in its own box — exactly as a solver treats each simulation — and the
viewer scales the finished group to fill a standard span. The axis ticks then
report that device's real scale rather than inheriting a die's.

The split runs through the library: **device-level** parts (ring, coupler, MMI,
junction, SQUID, resonator) live in domains of a few to a few hundred microns;
**die-level** parts (heavy-hex, surface code, flip-chip) keep the
`chip/layout.ts` floorplan, which is already the right tool for them.

### The geometry is the device

**Waveguides are swept rectangular cores, not boxes and not tubes.** The repo's
only prior sweeping used `TubeGeometry`, which gives a round cross-section — that
is an optical fibre. A silicon strip waveguide is a 500 × 220 nm rectangle, and
the rectangle is the point: the aspect ratio is what makes the mode birefringent
and what makes TE and TM see different effective indices.

`geometry/sweep.ts` writes the sweep out rather than using `ExtrudeGeometry` with
an `extrudePath`, which transports the cross-section along Frenet frames and
rolls the rectangle about the tangent through a bend. Planar routing must not
roll — the core's top stays parallel to the wafer everywhere. Fixing "up" to +Y
guarantees that.

**The Josephson junction is a shadow-evaporated overlap.** Aluminium is
evaporated at one angle for the bottom electrode, oxidised in place to grow one
to two nanometres of AlOx, then evaporated again at a second angle for the top
electrode crossing it. Where the two films overlap, separated only by that oxide,
*is* the junction — and its **area** sets the critical current. So the two
electrodes physically cross on different levels with the barrier in the crossing,
and `overlap` is a real parameter that `physics.ts` reads I_c from.

Only the barrier's *thickness* is exaggerated. At 2 nm against a 200 nm electrode
it would be a hundredth of a pixel; its lateral extent — the junction area, the
part that carries meaning — is drawn true.

**CPW is a coplanar waveguide, not a wire.** A centre conductor with a gap either
side cut from the ground plane, because impedance is set by the ratio of centre
width to gap. A bare trace loses the one dimension that decides whether it is
50 Ω.

Periodic structures take their period as a parameter: a grating coupler's 630 nm
pitch comes from phase matching, an MMI's length from the self-imaging condition
`3Lπ/4`, a Bragg stack's layers from λ/4n. Change the MMI width and its length
follows, or it stops splitting evenly.

### Simulation

Runs produce **field monitors**: colour-mapped planes inside the domain, with a
colorbar per monitor and a spectrum beneath. Superconducting records lattice
crosstalk, junction current density, the resonator standing wave and SQUID flux;
photonic records the ring field, the waveguide mode and the grating coupler.

**The solver is a mock and the UI says "analytic".** It does not discretise
Maxwell's equations and it does not time-step anything — it reports the stages a
real run goes through on a plausible clock, then hands back closed-form fields.
Those fields are not textures that resemble physics: a ring resonance is a radial
mode profile times an azimuthal standing wave whose order is the same `m` the
maths overlay prints, an MMI self-images where the mode beat lengths rephase, a
λ/4 resonator is a cosine with its node at the shorted end. Plot and figure come
from the same relations in `chip/physics.ts`, so they cannot disagree.

**Monitors animate where the quantity does.** A ring resonance and a resonator
standing wave oscillate in time, so their textures are rewritten per frame — the
`Uint8Array` backs the `DataTexture` directly, so it is a rewrite in place with
no reallocation. A current-density map does not animate, because animating it
would assert a time dependence the quantity does not have. All of it stops when
`prefers-reduced-motion` is set; the stylesheet cannot reach a WebGL loop, so the
viewer checks the query itself.

Colormap choice belongs to the monitor, not to a display option, because it is
determined by the quantity. **Magma** is sequential — for |E|² and current
density, where zero must read as zero. **RdBu** is diverging and scaled
symmetrically about zero — for Ez and flux, where the sign is the feature and a
sequential map would hide the crossing.

### Two views of one chip

The toolbar toggles between the CAD solid and the mask layout. They are peers,
not a render and a screenshot of it: both read `chip/layout.ts`, which derives
the whole floorplan — seal ring, corner fiducials, pad ring, the transmon
lattice, its routing and the CMP dummy fill — from the `ChipDesign` alone. Ask
the assistant to scale to 16 qubits and the die genuinely grows in both.

Both views run the same stage table, honour the same per-stage accent colouring,
implement the same `ChipViewHandle`, and obey the Structures panel's layer
switches. The maths overlay and the solver columns therefore live in the
workbench rather than inside either view, and keep anchoring to the right
structure across the swap.

**Detail resolves as you zoom.** Every rectangle carries a tier: the die, seal
ring and pads are always drawn; routing, lattice and most fill appear at the
resting framing; the fine striped banks and the hero cell's junction only once
you push in. Level of detail is suspended while the construction sequence is
running — the sequence reveals parts by scale, and a tier toggling visibility
mid-run could hide something a stage had just built.

### On the 3D

The viewport follows Tidy3D: a white ground, a thin wireframe **simulation
domain** with µm tick labels along its near edges, pale per-medium colours, and
drawn edges on every patterned solid.

The domain replaced a ground grid, which had replaced a contact shadow. Each
step was the same correction: a shadow says "this rests on a floor", a grid says
the same thing more politely, and a domain says "this is the volume being
solved, and here is its scale" — which is the true statement, and the one the
tick labels depend on. Ticks sit on the **near** edges; on the far ones they
project across the middle of the frame and land on top of the structure they are
measuring.

Tick labels, axis captions and dimension callouts are DOM, projected from the
scene each frame. Text inside the WebGL scene at this size is never as crisp,
and this way it costs no draw calls.

The substrate and the ground plane keep tones of their own rather than their
legend colours. Si in the legend is a mid blue-grey and Nb a saturated blue;
drawn at full strength across a whole die they leave the patterned metal nothing
to read against, and the chip becomes one blue square.

### Seeing the micro detail

Two mechanisms, because zooming alone was not enough.

**Cross-section** cuts the scene open on an axis. A die is a stack of films a few
hundred nanometres thick under a pad that hides them — from outside, the
interesting layers are simply not visible. The plane is applied to the renderer
globally rather than per material, because the registry hands out shared
instances and setting `clippingPlanes` on one would section every part that uses
it. It cuts through the middle of the structure's bounds, not through the world
origin: a die sits a little above y = 0, so a plane at the origin does not
section it, it deletes it.

**Dimension callouts** appear on the hero cell once the camera is close enough
for tier 2 — staggered, with leader lines, because the features are microns
apart and at that zoom they all project to nearly the same pixel.

Geometry is lifted from `hardware_anatomy` ("Cryostat"), a digital twin of a
superconducting quantum computer on the same stack — parametric, authored from
dimensioned specs. `src/lib/qpu/chip/` carries its material registry,
primitives, specs and the junction / transmon / die builders, with its
`PartRegistry` coupling inlined as `parts.ts`.

**Why the earlier version looked plastic:** its `materials.ts` says it outright —
"The Anatomy reference forces `metalness = 0` on every material, which is right
for tissue and wrong here." This project had inherited exactly that from an
earlier `anatomy` port. Real metalness, a baked PMREM environment and Khronos
PBR Neutral tone mapping (not ACES — Cryostat rejected ACES for desaturating)
are what make the metals read as metal.

Cryostat has **no** ground plane, airbridge, TSV or photonic geometry, so those
are written fresh in `build-photonic.ts` and the viewer.

**Parts are revealed by scale, never opacity** — the material registry hands out
shared instances, so fading one part would fade every other part using the same
material.

### The build sequence

```
prompt → mission control (4.5s) → construction + maths → settled device
                                   11s, every device
```

Between submitting and seeing a device there is **mission control** — a task
panel, a mesh preview, a falling residual and a stage checklist — which at 45%
of its run collapses into the viewport corner while the device assembles behind
it. The viewport is mounted the whole time; the panel overlays it rather than
replacing it, so there is never a blank pane.

**One clock.** Mission control mounts the task panel twice, full-pane and then
docked, and each mounted copy used to run its own `performance.now()` timer — so
the second started from zero and the two ran back to back. The loader held the
viewport for `COLLAPSE_AT + FAB_DURATION_MS` ≈ 8.5s rather than the 5.5s the
constant said. Mission control owns the clock now and passes `progress` down;
the panel times itself only when nobody else is driving it, and its elapsed
readout is derived from that progress rather than mirrored into state through an
effect — which is setState-in-useEffect on a dependency that changes every
frame, and produced intermittent update-depth warnings.

**The device is primed, not rebuilt.** `setDesign` takes `{ collapsed }` and
zeroes the parts the sequence will grow *before the first frame is drawn*.
Without it, the viewer built every part at full scale as soon as it was ready,
so the finished chip sat on screen behind the loader and was then collapsed by
`play()` so it could grow back: the chip appeared at ~1s, was plainly visible
from 3s, vanished at 8.5s and took until 21.7s to return. Twenty-three and a
half seconds from prompt to device, with a disappearance in the middle. It is
now ~14s with the part count climbing monotonically, and the test that proves it
asserts no part ever goes from grown back to zero — that transition *is* the
defect.

**A rebuild must not lose the run.** A plan step that changes the design lands in
`setDesign` mid-construction. The geometry genuinely has to be rebuilt, but
rebuilding re-primes the parts the timeline was in the middle of growing, so the
viewer notes `timeline.time()` and seeks back to it — `seek` suppresses callbacks,
so stages already passed do not re-fire. Without this the parts stayed at zero
permanently. Equally, `play()` is bound to the rising edge of `autoPlay` and not
to `design`: with `design` in the dependencies, every layer toggle and every
command result replayed the whole construction from nothing and snapped the
camera home.

**Reduced motion is honoured by more than the stylesheet.** The CSS block can
neuter CSS animation and nothing else — not a rAF loop, not GSAP, not WebGL. The
viewer checks it and settles straight onto the finished device, still firing
every stage so the dock narrates what was built and the equations still arrive;
the candidate scan and the camera nudge stand down.

The panel itself is a task, not an animation. Two animations occupied that slot before — a fabrication stack and a
mesh refinement — and both were wrong for the same reason: they were pictures of
something that was not happening. What is happening is a job, so the panel shows
a task id, a status moving Uploading → Queued → Running → Downloading → Success,
an elapsed clock, a grid size scaled from the device's own domain, and a
timestamped log. Its footer says *analytic solve · not an FDTD run*.

The same panel docks in the viewport corner while a solve runs, and unmounts
when results land.

`chip/sequence.ts` orders stages micro-detail first: tunnel barrier before the
junction, junction before the pads it bridges, pads before the lattice they tile
into. The viewer reveals parts strictly in that order, so "micro to whole" is a
property of the data rather than something the animation suggests.

**A stage must never name a group that contains another revealed part.** Both
the viewer and the schematic guard against it, but the rule belongs in the stage
table: a parent held at zero scale takes its children down with it, and naming
the die's own root group in the final stage once left the chip invisible for the
first thirteen seconds.

The dashed bounding box lives only in the fab loader. The finished chip has no
box around it.

`chip/physics.ts` computes the real relations — E_J, E_C, f₀₁, α, χ, Q for
superconducting; n_eff, λ_res, FSR, ring transmission and thermo-optic tuning
for photonic — and the overlay types each one in with KaTeX, buffers on
"solving", then resolves to the computed value.

Cards position on an outer element and animate on an inner one. `animate-rise-in`
animates `transform` with a `both` fill mode, so sharing one element let the
animation permanently overwrite the `translate(-50%, -100%)` that centres a card
on its part — every card sat half a card-width off and slid under the dock.

three.js and katex are lazy-loaded behind `import()`, so neither enters the
entry bundle.

## The chat screen

State B is a real thread, not a form. Sending puts your message in a bubble and
streams a canned assistant reply before the workspace opens (~2s, skippable with
Enter or Escape). No model, no network — `src/hooks/use-chat-thread.ts` reveals a
fixed string a couple of words at a time.

## Deviations from the original brief

Three points reverse the first specification, at the user's direction:

- §8 said not to use a file tree — the project tree is now the left panel.
- §11 said the agent UI must disappear — the AI prompt card is now permanent.
- §7 said not to reproduce a VS Code-like UI — close replication is the goal.

The assistant gradient survives in exactly two places: the project intent
screen, and the AI card's border.
