# Design: Qaulium Studio (desktop edition)

The interface is the old qstudio's, kept as it was (owner decision, 2026-11-22). This page records the
tokens it already uses, so new surfaces match them, and the rules for the surfaces the extension work
adds: Settings, About, the bottom panel, the Extensions view, the update prompt and the splash screen.

Tokens live in `frontend/src/styles/index.css` (CSS variables, dark first, the light theme under `data-theme`, set by `lib/theme.ts`) and are
exposed to Tailwind in `frontend/tailwind.config.mjs`. Never write a raw colour in a component.

## What exists (measured from the code)

| Token | Dark | Light | Used for |
|---|---|---|---|
| `--background` | `#242424` | 98 % grey | window, top bar, editor, rail, status bar |
| `--panel` | `#333333` | 94 % grey | sidebar, capsules, menus, setting groups |
| `--panel-raised` | `#3D3D3D` | 90 % grey | hover |
| `--tab-active` | `#484848` | 86 % grey | the active tab or tab-like pill |
| `--divider` | `#333333` | 86 % grey | the few hairlines |
| `--foreground` / `--muted-foreground` / `--faint-foreground` | 87 / 70 / 61 % | 11 / 35 / 39 % | text, secondary text, hints |
| `--accent-run` | = `--accent` | = `--accent` | the Run button (was its own green; now the accent, so the workspace has one colour that means "go") |
| `--status-ok` / `-warn` / `-error` | green / amber / red | darker | results, problems, refusals |
| `--ring` | blue | blue | the keyboard focus ring |
| `--accent` | teal `183.5 56% 52%` | teal `183.5 70% 30%` | **new**: see below |

Type: Inter (UI, 12-13 px in the shell), JetBrains Mono (keys, code, numbers that line up), Chivo (the
product name on the start screen). The fonts are bundled; nothing loads from the network.

Geometry: top bar 40 px, rail 40 px, tab strip 32 px, status bar 30 px; radius 8 px (`--radius`); menus
and dialogs float with `--shadow-overlay`, nothing else has a shadow.

## Rules for the new surfaces

1. **One accent.** `--accent` (the teal of qubit ports and the orb) marks what is on, selected, in progress
   or focused on the new surfaces: a switch that is on, the update progress bar, the splash bar, the
   installed badge, and the Run button. Red, amber and green stay status colours.
2. **Colour never carries meaning alone.** A switch also says On/Off to screen readers; a refusal says
   "Not saved:" in words; a status has a word next to its colour.
3. **Every number has its source.** A value comes from the running app or the user's data. When it is
   missing the screen says "not available" and why. No sample numbers, no placeholders that look real.
4. **Group with panels, not cards.** Settings and lists are rows on one `--panel` surface separated by
   `--divider`; section labels are 12 px upper-case `--faint-foreground`.
5. **Motion.** Menus and dialogs use the existing fade/rise. No looping animation on the new surfaces;
   `prefers-reduced-motion` turns transitions off (`motion-reduce:`), and progress still advances.
6. **Text.** Sentence case; the label says what the thing is ("Update channel"), the description says
   what it does and when it does nothing ("Only with an update address set").
7. **Keyboard.** Everything reachable by Tab; menus by arrow keys (Radix); new commands are in the
   command palette with their chord (registry key bindings, `lib/commands.tsx`).

## Motion (2026-12-10)

The workspace moves a little, never for its own sake, and never at the CPU's expense. Everything is in
`frontend/src/styles/index.css` under "Motion layer" and in the Tailwind keyframes; the rules:

1. **Transforms and opacity only.** Nothing animates layout, colour fills or shadows; the compositor draws every
   move and the main thread stays idle. One exception: the dashes travelling along an edge of the running stage
   (`.qs-edge-live`, an SVG stroke offset) run on at most the few edges of that stage, and only while it runs.
2. **One-shot on arrival, looping only while something is really happening.** Panels slide in from their side
   (`.qs-panel-in`, `.qs-panel-in-left`), tabs and views fade in, results and stage rows rise in, lists stagger
   (`.qs-stagger`, the first twelve rows), canvas nodes draw themselves in (`qs-pop` on the card, never on the
   node, which React Flow positions with its own transform). The loops: the band of light on a live run's status
   card and on the Checks chip (`.qs-live`), the breathing ring on the executing node (`.qs-node-live`), the
   travelling dashes, the shimmer of rows still loading (`.qs-skeleton`, `ui/skeleton-rows.tsx`), the pulse of a
   running run's dot, and Aiden's mark (`.qs-aiden-mark`) while Aiden is a placeholder.
3. **The rails' active square slides** between the views (one square for the group, `transition-transform`);
   the buttons only recolour (`floating` on `RailButton`).
4. **Pressed controls give a little** (`.qs-press`: scale 0.97 while active), the example tiles lift under the
   pointer by 2 px, and a changed chip word or save time fades in (`key` on the text).
5. **Reduced motion turns all of it off** (`prefers-reduced-motion`): the global rule in `index.css` plus the
   per-class overrides; progress and state still show in words and icons.

## The emblem

The company logo: the Q mark of the app icon (`desktop/build/icons/*`, copied to
`frontend/src/assets/brand/qaulium-q-256.png`) and the "Qaulium" wordmark
(`Landing-Page/public/brand/qaulium-wordmark*.png`). Both are raster files; an SVG of the Q mark is wanted
for the splash and About at high DPI (not drawn here: the brief forbids inventing the emblem).
