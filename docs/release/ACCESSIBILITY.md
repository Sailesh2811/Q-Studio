# Accessibility (Phase 2.5 M9)

Qaulium Studio's web app aims at WCAG 2.1 AA. This page records what was checked automatically for the release,
what was found and fixed, and the manual checks: which were done and which need a person. Measured on
2026-11-09, branch `rh-polish`, production build (`vite build` + `vite preview`) against a local API.

## Automated: axe (`frontend/e2e-prod/a11y.spec.ts`)

`@axe-core/playwright` 4.13 with the tags `wcag2a`, `wcag2aa`, `wcag21aa`, on each screen once it has settled
(no animation running), in the **dark and light** themes, with reduced motion. The test fails on any
**serious or critical** violation.

Screens: sign-in; welcome; create project; workspace with an empty project; templates gallery; workspace Flow
view; Code view and its six side panels (Find and replace, Snippets, Variables, Secrets, Files, Data); the
workspace chrome (top bar, rail, status bar, tabs); the Components, Files and Datasets panels; Results; History;
Aiden's panel (no model key); the Marketplace and a listing; Artifacts; Deployments; Batteries; Plans and perks;
the chat with Aiden.

| | Serious / critical violations |
|---|---|
| Before M9 | **colour contrast** (serious): template category counts 3.2:1 (light) and 3.8:1 (dark); a workflow row's meta line on the open/selected row 3.95:1 (dark; on 9 screens); History's run status 1.9:1 (light). **label** (critical): the run view's shots and optimisation-level fields had no accessible name. **aria-prohibited-attr** (BT-19, serious): ten `div`/`span` elements named with `aria-label` and no role; axe met none of them on the screens above, a source scan found them |
| After M9 | **0** on every screen above, in both themes |

Regression guards: `a11y.spec.ts` (CI's e2e job) and `frontend/src/lib/__tests__/aria-roles.test.ts`, which
parses every component and refuses an `aria-label` on a role-less `div`/`span` (BT-19).

## Automated: keyboard and motion (`a11y.spec.ts`)

- **Visible focus.** Tab through the sign-in screen, the welcome screen and the workspace (40 stops each); every
  focused element must show an outline or ring (on itself, or on the field box that wraps it).
  Before M9 the base stylesheet removed every default focus outline (`:focus-visible { outline: none }`), so
  controls without their own ring showed nothing: canvas nodes and edges, the Edges legend, and others. The base
  rule now draws a 2 px outline in the ring colour; components with their own ring keep it; React Flow's own
  "no outline" rule is overridden for nodes and edges.
- **Reachability.** The dead-control matrix (`dead-controls.spec.ts`, see `DEAD_CONTROLS.md`) lists every
  control by its accessible name: a control with no name fails it ("unnamed"). Below 640 px the chat screen's
  Memory and New chat buttons hid their text with `display: none`, which also removed their names; they now use
  `sr-only` (as do the top bar's Aiden, Deploy and account buttons, which show icons only below 768 px).
- **Reduced motion.** With `prefers-reduced-motion: reduce`, no CSS animation is running on the sign-in or
  welcome screen once settled (the base stylesheet shortens all animations and transitions; the pixel planets,
  the fleet and Little Fire honour the setting in their own code).

## Manual checklist

| Check | Status | Notes |
|---|---|---|
| Keyboard only: sign in, create a project from a template, run it, open Results, switch to Code, open the Marketplace | **Done (automated)** | `fresh-account`, `notebook-matrix` and the matrix drive these by role and name; focus visibility as above |
| Every control has an accessible name | **Done (automated)** | The matrix finds none without one (the node picker's "Field metrics" row has a name; Playwright's snapshot does not print it, see `DEAD_CONTROLS.md`) |
| Colour contrast, both themes | **Done (automated)** on the screens above | Charts, the 3D simulation view and the pixel-art panels are images with text alternatives; their internal colours were not measured |
| Zoom 200% (browser zoom, 1280 px window = 640 CSS px) | **Partly (automated proxy)** | `responsive.spec.ts` at 360 and 768 px wide finds no sideways scroll and no unreachable control on the main screens. A person should still zoom the real browser to 200% and 400% on the editor and the Code view |
| Screen reader smoke test (NVDA + Firefox on Windows, VoiceOver + Safari on macOS) | **Needs a human** | Not available on this host. Suggested script: sign in; land on the welcome screen (heading "Qaulium Studio"); open a template; hear the run bar ("Run" toolbar) and the Flow / Code switch; run; hear the run's status ("Done: Run succeeded"); open Aiden's panel |
| Text spacing / reflow (WCAG 1.4.12) | **Needs a human** | |
| Captions / audio | n/a | No audio or video in the app |
| Forms: errors announced | **Partly** | Error notes use `role="alert"`; API errors now say what, why and the fix (`lib/errors.ts`). Not checked with a screen reader |

## Known gaps

- The canvas (React Flow) is operable by keyboard (Tab to a node, Enter to open it) but moving nodes needs a
  pointer; the Code view is the keyboard-first way to edit a workflow.
- The 3D simulation window is announced frame by frame (`aria-live`), but its picture is not described.
